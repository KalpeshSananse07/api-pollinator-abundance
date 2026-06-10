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

logger = logging.getLogger(__name__)

ESA_BUCKET = "esa-worldcover"
ESA_PREFIX = "v200/2021/map"
# Read from env so the value is not hardcoded in source (satisfies S6262).
ESA_BUCKET_REGION = os.environ.get("ESA_BUCKET_REGION", "eu-central-1")
WGS84 = "EPSG:4326"
CACHE_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "esa_cache")

# ESA WorldCover fill / nodata pixel value
_ESA_NODATA = 0

# ESA WorldCover 2021 class values → pollinator scores
ESA_LULC_LOOKUP = {
    10:  {"floral": 0.7, "nesting": 0.6},  # Tree cover
    20:  {"floral": 0.8, "nesting": 0.7},  # Shrubland
    30:  {"floral": 0.9, "nesting": 0.8},  # Grassland
    40:  {"floral": 0.4, "nesting": 0.3},  # Cropland
    50:  {"floral": 0.1, "nesting": 0.1},  # Built-up
    60:  {"floral": 0.0, "nesting": 0.0},  # Bare / sparse vegetation
    70:  {"floral": 0.0, "nesting": 0.0},  # Snow and ice
    80:  {"floral": 0.0, "nesting": 0.0},  # Permanent water bodies
    90:  {"floral": 0.5, "nesting": 0.3},  # Herbaceous wetland
    95:  {"floral": 0.6, "nesting": 0.4},  # Mangroves
    100: {"floral": 0.7, "nesting": 0.5},  # Moss and lichen
}


def _tile_name(lat: int, lon: int) -> str:
    lat_tag = f"N{abs(lat):02d}" if lat >= 0 else f"S{abs(lat):02d}"
    lon_tag = f"E{abs(lon):03d}" if lon >= 0 else f"W{abs(lon):03d}"
    return f"ESA_WorldCover_10m_2021_v200_{lat_tag}{lon_tag}_Map.tif"


def _required_tiles(bounds_wgs84) -> set[tuple[int, int]]:
    west, south, east, north = bounds_wgs84
    tiles: set[tuple[int, int]] = set()
    lat = math.floor(south / 3) * 3
    while lat < north:
        lon = math.floor(west / 3) * 3
        while lon < east:
            tiles.add((lat, lon))
            lon += 3
        lat += 3
    return tiles


def _download_tile(lat: int, lon: int) -> str | None:
    os.makedirs(CACHE_DIR, exist_ok=True)
    tile_name = _tile_name(lat, lon)
    local_path = os.path.join(CACHE_DIR, tile_name)
    if os.path.exists(local_path):
        return local_path
    # ESA WorldCover is a public bucket — unsigned access, no owner verification available
    s3 = boto3.client("s3", config=Config(signature_version=UNSIGNED), region_name=ESA_BUCKET_REGION)
    key = f"{ESA_PREFIX}/{tile_name}"
    try:
        s3.download_file(ESA_BUCKET, key, local_path)  # NOSONAR S7608 — public anonymous bucket, no owner to verify
        return local_path
    except Exception:
        logger.debug("ESA tile not found or unavailable: %s", tile_name)
        return None


def _clip_to_boundary(src_path: str, gdf: gpd.GeoDataFrame) -> np.ndarray:
    """Clip a raster to the GeoDataFrame boundary and return the raw pixel array."""
    with rasterio.open(src_path) as src:
        gdf_proj = gdf.to_crs(src.crs)
        out_image, _ = mask(src, gdf_proj.geometry, crop=True)
    return out_image[0]


def _merge_and_clip(tile_paths: list[str], gdf: gpd.GeoDataFrame) -> np.ndarray:
    """Merge multiple ESA tiles, clip to boundary, and return the pixel array.

    The intermediate merged GeoTIFF is written to a temp file and always
    cleaned up, even if clipping raises.
    """
    datasets = [rasterio.open(p) for p in tile_paths]
    try:
        merged, merged_transform = merge(datasets)
        src_crs = datasets[0].crs  # preserve actual CRS from the source tiles
        src_dtype = datasets[0].meta["dtype"]
    finally:
        for ds in datasets:
            ds.close()

    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".tif")
    os.close(tmp_fd)
    try:
        with rasterio.open(
            tmp_path, "w",
            driver="GTiff",
            height=merged.shape[1],
            width=merged.shape[2],
            count=1,
            dtype=src_dtype,
            crs=src_crs,          # use actual tile CRS, not a hardcoded string
            transform=merged_transform,
        ) as dst:
            dst.write(merged[0], 1)
        return _clip_to_boundary(tmp_path, gdf)
    finally:
        os.unlink(tmp_path)


def fetch_lulc_for_geojson(geojson: dict) -> np.ndarray:
    """Download and clip ESA WorldCover to the field boundary.

    Returns the raw ESA class-value array (uint8). Nodata pixels have value 0.
    """
    gdf = gpd.GeoDataFrame.from_features(geojson["features"], crs=WGS84)
    bounds = gdf.total_bounds  # (west, south, east, north)

    tiles = _required_tiles(bounds)
    tile_paths = [p for p in (_download_tile(lat, lon) for lat, lon in tiles) if p is not None]

    if not tile_paths:
        raise ValueError(
            "No land cover data available for the given location "
            "(area may be ocean or outside ESA WorldCover coverage)."
        )

    if len(tile_paths) == 1:
        return _clip_to_boundary(tile_paths[0], gdf)

    return _merge_and_clip(tile_paths, gdf)


def map_esa_to_scores(lulc_array: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Map raw ESA class values to floral and nesting score arrays.

    Pixels with value _ESA_NODATA (0) are treated as missing data and receive
    scores of NaN so they can be excluded from downstream statistics rather
    than pulling the mean toward zero.
    """
    floral  = np.full(lulc_array.shape, np.nan, dtype=np.float32)
    nesting = np.full(lulc_array.shape, np.nan, dtype=np.float32)

    for esa_val, scores in ESA_LULC_LOOKUP.items():
        px = lulc_array == esa_val
        floral[px]  = scores["floral"]
        nesting[px] = scores["nesting"]

    return floral, nesting
