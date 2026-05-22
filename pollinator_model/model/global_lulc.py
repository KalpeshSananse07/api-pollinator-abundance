import math
import os
import tempfile
import boto3
import numpy as np
import rasterio
from rasterio.merge import merge
from rasterio.mask import mask
from rasterio.warp import calculate_default_transform, reproject, Resampling
import geopandas as gpd
from botocore import UNSIGNED
from botocore.config import Config

ESA_BUCKET = "esa-worldcover"
ESA_PREFIX = "v200/2021/map"
CACHE_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "esa_cache")

# ESA WorldCover 2021 class values → pollinator scores
ESA_LULC_LOOKUP = {
    10: {"floral": 0.7, "nesting": 0.6},   # Tree cover
    20: {"floral": 0.8, "nesting": 0.7},   # Shrubland
    30: {"floral": 0.9, "nesting": 0.8},   # Grassland
    40: {"floral": 0.4, "nesting": 0.3},   # Cropland
    50: {"floral": 0.1, "nesting": 0.1},   # Built-up
    60: {"floral": 0.0, "nesting": 0.0},   # Bare / sparse vegetation
    70: {"floral": 0.0, "nesting": 0.0},   # Snow and ice
    80: {"floral": 0.0, "nesting": 0.0},   # Permanent water bodies
    90: {"floral": 0.5, "nesting": 0.3},   # Herbaceous wetland
    95: {"floral": 0.6, "nesting": 0.4},   # Mangroves
    100: {"floral": 0.7, "nesting": 0.5},  # Moss and lichen
}


def _tile_name(lat: int, lon: int) -> str:
    lat_tag = f"N{abs(lat):02d}" if lat >= 0 else f"S{abs(lat):02d}"
    lon_tag = f"E{abs(lon):03d}" if lon >= 0 else f"W{abs(lon):03d}"
    return f"ESA_WorldCover_10m_2021_v200_{lat_tag}{lon_tag}_Map.tif"


def _tile_origin(lat: float, lon: float):
    """Return bottom-left corner of the 3x3 tile containing (lat, lon)."""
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


def _download_tile(lat: int, lon: int):
    os.makedirs(CACHE_DIR, exist_ok=True)
    tile_name = _tile_name(lat, lon)
    local_path = os.path.join(CACHE_DIR, tile_name)
    if os.path.exists(local_path):
        return local_path
    s3 = boto3.client("s3", config=Config(signature_version=UNSIGNED), region_name="eu-central-1")
    key = f"{ESA_PREFIX}/{tile_name}"
    try:
        s3.download_file(ESA_BUCKET, key, local_path)
        return local_path
    except Exception:
        # Tile doesn't exist (ocean / no land cover data for this area)
        return None


def fetch_lulc_for_geojson(geojson: dict) -> np.ndarray:
    gdf = gpd.GeoDataFrame.from_features(geojson["features"], crs="EPSG:4326")
    bounds = gdf.total_bounds  # (west, south, east, north)

    tiles = _required_tiles(bounds)
    tile_paths = [p for p in (_download_tile(lat, lon) for lat, lon in tiles) if p is not None]

    if not tile_paths:
        raise ValueError("No land cover data available for the given location (area may be ocean or outside coverage).")

    if len(tile_paths) == 1:
        src_path = tile_paths[0]
        with rasterio.open(src_path) as src:
            gdf_proj = gdf.to_crs(src.crs)
            out_image, _ = mask(src, gdf_proj.geometry, crop=True)
        return out_image[0]

    # Merge multiple tiles then clip
    datasets = [rasterio.open(p) for p in tile_paths]
    merged, merged_transform = merge(datasets)
    for ds in datasets:
        ds.close()

    with tempfile.NamedTemporaryFile(suffix=".tif", delete=False) as tmp:
        tmp_path = tmp.name

    with rasterio.open(
        tmp_path, "w",
        driver="GTiff",
        height=merged.shape[1],
        width=merged.shape[2],
        count=1,
        dtype=merged.dtype,
        crs="EPSG:4326",
        transform=merged_transform,
    ) as tmp_src:
        tmp_src.write(merged[0], 1)

    with rasterio.open(tmp_path) as src:
        gdf_proj = gdf.to_crs(src.crs)
        out_image, _ = mask(src, gdf_proj.geometry, crop=True)

    os.unlink(tmp_path)
    return out_image[0]


def map_esa_to_scores(lulc_array: np.ndarray):
    floral = np.zeros_like(lulc_array, dtype=float)
    nesting = np.zeros_like(lulc_array, dtype=float)
    for value, scores in ESA_LULC_LOOKUP.items():
        pixel_mask = lulc_array == value
        floral[pixel_mask] = scores["floral"]
        nesting[pixel_mask] = scores["nesting"]
    return floral, nesting
