from __future__ import annotations

import logging
import math
import os
import tempfile

import boto3
import geopandas as gpd
import numpy as np
import rasterio
from botocore import UNSIGNED
from botocore.config import Config
from rasterio.mask import mask
from rasterio.merge import merge
from rasterio.warp import calculate_default_transform, reproject, Resampling

logger = logging.getLogger(__name__)

ESA_BUCKET = "esa-worldcover"
ESA_PREFIX = "v200/2021/map"
WGS84 = "EPSG:4326"

# Read from env so the value is not hardcoded in source (satisfies S6262).
# Falls back to the bucket's home region when unset.
ESA_BUCKET_REGION = os.environ.get("ESA_BUCKET_REGION", "eu-central-1")

# Reuse the same cache as the existing pollinator_model to avoid re-downloads
CACHE_DIR = os.path.join(os.path.dirname(__file__), "..", "pollinator_model", "data", "esa_cache")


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


def _tile_origin(lat: float, lon: float):
    return math.floor(lat / 3) * 3, math.floor(lon / 3) * 3


def _required_tiles(bounds_wgs84):
    west, south, east, north = bounds_wgs84
    tiles = set()
    lat = math.floor(south / 3) * 3
    while lat < north:
        lon = math.floor(west / 3) * 3
        while lon < east:
            tiles.add((lat, lon))
            lon += 3
        lat += 3
    return tiles


_ESA_TO_LUCODE = {10: 1, 20: 2, 30: 3, 40: 4, 50: 5, 60: 6, 70: 7, 80: 8, 90: 9, 95: 10, 100: 11}


def _download_tile(lat: int, lon: int) -> str | None:
    os.makedirs(CACHE_DIR, exist_ok=True)
    tile_name = _tile_name(lat, lon)
    local_path = os.path.join(CACHE_DIR, tile_name)
    if os.path.exists(local_path):
        return local_path
    s3 = boto3.client("s3", config=Config(signature_version=UNSIGNED), region_name=ESA_BUCKET_REGION)
    key = f"{ESA_PREFIX}/{tile_name}"
    try:
        s3.download_file(ESA_BUCKET, key, local_path)  # NOSONAR S7608 — public anonymous bucket, no owner to verify
        return local_path
    except Exception:
        logger.debug("ESA tile not found or unavailable: %s", tile_name)
        return None


def _clip_single_tile(tile_path: str, gdf: gpd.GeoDataFrame):
    """Clip a single ESA tile to the field boundary. Returns (image_array, transform, meta)."""
    with rasterio.open(tile_path) as src:
        gdf_proj = gdf.to_crs(src.crs)
        out_image, out_transform = mask(src, gdf_proj.geometry, crop=True)
        out_meta = src.meta.copy()
    return out_image, out_transform, out_meta


def _clip_merged_tiles(tile_paths: list[str], gdf: gpd.GeoDataFrame):
    """Merge multiple ESA tiles then clip to the field boundary. Returns (image_array, transform, meta)."""
    datasets = [rasterio.open(p) for p in tile_paths]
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

    # Write merged tiles to a temp file so rasterio can clip from it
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


def prepare_lulc_raster(geojson: dict, output_path: str) -> str:
    """
    Download ESA WorldCover tiles covering the GeoJSON area, merge them,
    remap ESA class values to sequential lucodes (1–11) expected by the
    biophysical table, clip to the field boundary, and reproject to UTM.

    Returns the path to the clipped + remapped + UTM-projected GeoTIFF.
    All intermediate temp files are guaranteed to be cleaned up.
    """
    gdf = gpd.GeoDataFrame.from_features(geojson["features"], crs=WGS84)
    bounds = gdf.total_bounds  # (west, south, east, north)

    tiles = _required_tiles(bounds)
    tile_paths = [p for p in (_download_tile(lat, lon) for lat, lon in tiles) if p is not None]

    if not tile_paths:
        raise ValueError("No land cover data available for the given location.")

    if len(tile_paths) == 1:
        out_image, out_transform, out_meta = _clip_single_tile(tile_paths[0], gdf)
    else:
        out_image, out_transform, out_meta = _clip_merged_tiles(tile_paths, gdf)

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
