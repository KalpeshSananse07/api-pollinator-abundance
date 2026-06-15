from __future__ import annotations

import logging
import math
import os
import tempfile

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.env import Env as RasterioEnv
from rasterio.mask import mask
from rasterio.merge import merge
from rasterio.warp import calculate_default_transform, reproject, Resampling

import lulc_cache

logger = logging.getLogger(__name__)

ESA_BUCKET_URL = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map"
WGS84 = "EPSG:4326"

# Rasterio environment for reading COG tiles directly from S3 via HTTPS
_RASTERIO_COG_ENV = {
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif",
    "GDAL_HTTP_MERGE_CONSECUTIVE_RANGES": "YES",
    "GDAL_HTTP_MULTIPLEX": "YES",
}


def geojson_to_gpkg(geojson: dict, output_path: str, target_crs: str = WGS84) -> str:
    """
    Convert a GeoJSON FeatureCollection to a GeoPackage with the mandatory
    InVEST farm vector attributes, reprojected to target_crs.

    Required by natcap.invest.pollination:
      season, crop_type, half_sat, p_dep, p_managed,
      fr_spring, fr_summer, n_ground, n_cavity
    """
    gdf = gpd.GeoDataFrame.from_features(geojson["features"], crs=WGS84)

    if target_crs != WGS84:
        gdf = gdf.to_crs(target_crs)

    # InVEST required farm attributes — use generic defaults
    gdf["season"]     = "summer"
    gdf["crop_type"]  = "generic_crop"
    gdf["half_sat"]   = 0.125   # 50% yield at 12.5% wild pollinator abundance
    gdf["p_dep"]      = 0.4     # 40% yield depends on pollinators
    gdf["p_managed"]  = 0.0     # no managed hives assumed
    gdf["fr_spring"]  = -1.0    # -1 = use landcover value (don't override)
    gdf["fr_summer"]  = -1.0
    gdf["n_ground"]   = -1.0
    gdf["n_cavity"]   = -1.0

    gdf.to_file(output_path, driver="GPKG")
    return output_path


def _tile_name(lat: int, lon: int) -> str:
    lat_tag = f"N{abs(lat):02d}" if lat >= 0 else f"S{abs(lat):02d}"
    lon_tag = f"E{abs(lon):03d}" if lon >= 0 else f"W{abs(lon):03d}"
    return f"ESA_WorldCover_10m_2021_v200_{lat_tag}{lon_tag}_Map.tif"


def _required_tile_urls(bounds_wgs84: tuple, tile_index: dict[str, list[dict]], region: str | None) -> list[str]:
    """
    Return S3 HTTPS URLs for tiles covering the field bounds.

    If region is provided and present in tile_index, filter candidate tiles
    from that country's pre-mapped list (fast in-memory lookup).
    Falls back to computing tile URLs directly from bounds when region is
    unknown or not in the index.
    """
    west, south, east, north = bounds_wgs84

    if region and region.upper() in tile_index:
        country_tiles = tile_index[region.upper()]
        urls = []
        for tile in country_tiles:
            tw, ts, te, tn = tile["bbox"]
            # tile overlaps field bounds
            if tw < east and te > west and ts < north and tn > south:
                urls.append(tile["url"])
        if urls:
            return urls

    # Fallback — build URLs directly from tile grid (no index needed)
    urls = []
    lat = math.floor(south / 3) * 3
    while lat < north:
        lon = math.floor(west / 3) * 3
        while lon < east:
            name = _tile_name(lat, lon)
            urls.append(f"{ESA_BUCKET_URL}/{name}")
            lon += 3
        lat += 3
    return urls


_ESA_TO_LUCODE = {10: 1, 20: 2, 30: 3, 40: 4, 50: 5, 60: 6, 70: 7, 80: 8, 90: 9, 95: 10, 100: 11}


def _clip_cog(url: str, gdf: gpd.GeoDataFrame):
    """Read only the field bbox pixels from a COG tile via HTTP range request."""
    with RasterioEnv(**_RASTERIO_COG_ENV):
        with rasterio.open(url) as src:
            gdf_proj = gdf.to_crs(src.crs)
            out_image, out_transform = mask(src, gdf_proj.geometry, crop=True)
            out_meta = src.meta.copy()
    return out_image, out_transform, out_meta


def _clip_merged_cogs(urls: list[str], gdf: gpd.GeoDataFrame):
    """Read and merge multiple COG tiles via HTTP, then clip to field boundary."""
    with RasterioEnv(**_RASTERIO_COG_ENV):
        datasets = [rasterio.open(u) for u in urls]
        try:
            merged, merged_transform = merge(datasets)
            base_meta = datasets[0].meta.copy()
        finally:
            for ds in datasets:
                ds.close()

    base_meta.update({
        "height": merged.shape[1],
        "width": merged.shape[2],
        "transform": merged_transform,
    })

    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".tif")
    os.close(tmp_fd)
    try:
        with rasterio.open(tmp_path, "w", **base_meta) as tmp_src:
            tmp_src.write(merged[0], 1)
        with rasterio.open(tmp_path) as src:
            gdf_proj = gdf.to_crs(src.crs)
            out_image, out_transform = mask(src, gdf_proj.geometry, crop=True)
            out_meta = src.meta.copy()
    finally:
        os.unlink(tmp_path)

    return out_image, out_transform, out_meta


def _remap_esa_to_lucodes(image: np.ndarray) -> np.ndarray:
    """Map ESA class values (10,20,…,100) to sequential lucodes (1–11)."""
    remapped = np.zeros_like(image[0], dtype=np.int16)
    for esa_val, lucode in _ESA_TO_LUCODE.items():
        remapped[image[0] == esa_val] = lucode
    return remapped


def _utm_epsg_for(centroid_lon: float, centroid_lat: float) -> str:
    """Return the EPSG code string for the UTM zone containing the given centroid."""
    zone = int((centroid_lon + 180) / 6) + 1
    base = 32600 if centroid_lat >= 0 else 32700
    return f"EPSG:{base + zone}"


def prepare_lulc_raster(
    geojson: dict,
    output_path: str,
    tile_index: dict[str, list[dict]] | None = None,
    region: str | None = None,
) -> str:
    """
    Fetch ESA WorldCover pixels for the GeoJSON area via direct COG HTTP read,
    remap ESA class values to sequential lucodes (1–11) expected by the
    biophysical table, clip to the field boundary, and reproject to UTM.

    tile_index: in-memory country → tile URL mapping loaded at startup.
                When provided with a region code, tile lookup is O(1) in-memory.
                Falls back to computing tile URLs from the tile grid when absent.
    region:     ISO 3166-1 alpha-2 country code — used to filter tile_index.

    Returns the path to the clipped + remapped + UTM-projected GeoTIFF.
    All intermediate temp files are guaranteed to be cleaned up.
    """
    gdf = gpd.GeoDataFrame.from_features(geojson["features"], crs=WGS84)
    bounds = gdf.total_bounds  # (west, south, east, north)

    urls = _required_tile_urls(bounds, tile_index or {}, region)

    if not urls:
        raise ValueError("No land cover data available for the given location.")

    if len(urls) == 1:
        out_image, out_transform, out_meta = _clip_cog(urls[0], gdf)
    else:
        out_image, out_transform, out_meta = _clip_merged_cogs(urls, gdf)

    remapped = _remap_esa_to_lucodes(out_image)

    # Determine UTM CRS from field centroid so InVEST alpha (metres) is correct
    centroid_lon = (bounds[0] + bounds[2]) / 2
    centroid_lat = (bounds[1] + bounds[3]) / 2
    utm_crs = _utm_epsg_for(centroid_lon, centroid_lat)

    # Write WGS84 intermediate to a temp file, then reproject to UTM as final output
    wgs84_meta = {
        **out_meta,
        "driver": "GTiff",
        "dtype": "int16",
        "count": 1,
        "height": out_image.shape[1],
        "width": out_image.shape[2],
        "transform": out_transform,
        "nodata": 0,
        "crs": WGS84,
    }

    tmp_fd, wgs84_path = tempfile.mkstemp(suffix=".tif")
    os.close(tmp_fd)
    try:
        with rasterio.open(wgs84_path, "w", **wgs84_meta) as dst:
            dst.write(remapped, 1)

        with rasterio.open(wgs84_path) as src:
            transform, width, height = calculate_default_transform(
                src.crs, utm_crs, src.width, src.height, *src.bounds
            )
            utm_meta = {
                **src.meta,
                "crs": utm_crs,
                "transform": transform,
                "width": width,
                "height": height,
                "dtype": "int16",
                "nodata": 0,
            }
            with rasterio.open(output_path, "w", **utm_meta) as dst:
                reproject(
                    source=rasterio.band(src, 1),
                    destination=rasterio.band(dst, 1),
                    src_transform=src.transform,
                    src_crs=src.crs,
                    dst_transform=transform,
                    dst_crs=utm_crs,
                    resampling=Resampling.nearest,
                )
    finally:
        os.unlink(wgs84_path)

    return output_path


def prepare_lulc_raster_cached(
    geojson: dict,
    output_path: str,
    tile_index: dict[str, list[dict]] | None = None,
    region: str | None = None,
) -> tuple[str, bool]:
    """
    Cache-aware wrapper around prepare_lulc_raster.

    On a cache HIT:  writes the cached array directly to output_path — no
                     HTTP fetch, no raster processing.
    On a cache MISS: runs the full COG pipeline, stores result in cache,
                     then returns.

    Returns (output_path, cache_hit: bool).
    """
    entry = lulc_cache.get(geojson, region)
    if entry:
        with rasterio.open(output_path, "w", **entry["meta"]) as dst:
            dst.write(entry["array"], 1)
        return output_path, True

    # Cache miss — run full pipeline then store result
    prepare_lulc_raster(geojson, output_path, tile_index=tile_index, region=region)

    with rasterio.open(output_path) as src:
        array = src.read(1)
        meta  = src.meta.copy()
    lulc_cache.put(geojson, region, array, meta)

    return output_path, False
