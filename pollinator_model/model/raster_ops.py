import rasterio
from rasterio.mask import mask
import geopandas as gpd


def clip_raster_with_geojson(raster_path, geojson):
    # GeoJSON spec requires WGS84 (EPSG:4326)
    gdf = gpd.GeoDataFrame.from_features(geojson["features"], crs="EPSG:4326")
    with rasterio.open(raster_path) as src:
        gdf = gdf.to_crs(src.crs)
        out_image, out_transform = mask(src, gdf.geometry, crop=True)
        out_meta = src.meta.copy()
    out_meta.update({
        "height": out_image.shape[1],
        "width": out_image.shape[2],
        "transform": out_transform
    })
    return out_image[0], out_meta
