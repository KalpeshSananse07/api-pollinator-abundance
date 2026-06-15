"""
Country-wise in-memory LULC raster cache.

Caches the clipped + remapped + UTM-reprojected raster array per field,
keyed by (region, geometry_hash). On a cache hit the ESA COG HTTP fetch
and all raster processing are skipped entirely — the cached array is
written directly to the output GeoTIFF.

This module is intentionally separate from geo_processing.py so it can
be enabled/disabled without touching the core pipeline.

Cache structure:
    _CACHE[region][geom_hash] = {
        "array":     np.ndarray,   # remapped UTM raster (int16)
        "meta":      dict,         # rasterio metadata for writing
        "hits":      int,          # number of times this entry was served
    }

Cache is scoped by region because the same field geometry with a different
region still produces an identical raster (ESA data doesn't change per
region) — but we scope by region anyway so cache keys are intuitive and
future region-specific raster logic can be added without a key collision.
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

# country → { geom_hash → cached entry }
_CACHE: dict[str, dict[str, dict]] = {}

# Stats
_stats = {"hits": 0, "misses": 0}


def _geometry_hash(geojson: dict) -> str:
    """Stable SHA-1 hash of the field geometry — independent of properties."""
    geometries = [f["geometry"] for f in geojson.get("features", [])]
    payload = json.dumps(geometries, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(payload.encode()).hexdigest()[:16]


def get(geojson: dict, region: str | None) -> dict | None:
    """
    Return cached entry for this field+region, or None on miss.
    Entry contains: {"array": np.ndarray, "meta": dict}
    """
    region_key = (region or "global").upper()
    geom_hash = _geometry_hash(geojson)
    entry = _CACHE.get(region_key, {}).get(geom_hash)
    if entry:
        entry["hits"] += 1
        _stats["hits"] += 1
        logger.debug("LULC cache HIT  region=%s hash=%s hits=%d", region_key, geom_hash, entry["hits"])
        return entry
    _stats["misses"] += 1
    logger.debug("LULC cache MISS region=%s hash=%s", region_key, geom_hash)
    return None


def put(geojson: dict, region: str | None, array: np.ndarray, meta: dict) -> None:
    """Store a raster result in the cache."""
    region_key = (region or "global").upper()
    geom_hash = _geometry_hash(geojson)
    if region_key not in _CACHE:
        _CACHE[region_key] = {}
    _CACHE[region_key][geom_hash] = {
        "array": array.copy(),
        "meta":  meta.copy(),
        "hits":  0,
    }
    logger.debug("LULC cache PUT  region=%s hash=%s", region_key, geom_hash)


def clear(region: str | None = None) -> None:
    """
    Clear cache entries.
    If region is given, clear only that country's cache.
    If region is None, clear everything.
    """
    global _stats
    if region:
        region_key = region.upper()
        count = len(_CACHE.pop(region_key, {}))
        logger.info("LULC cache cleared: region=%s (%d entries removed)", region_key, count)
    else:
        total = sum(len(v) for v in _CACHE.values())
        _CACHE.clear()
        _stats = {"hits": 0, "misses": 0}
        logger.info("LULC cache cleared: all regions (%d entries removed)", total)


def stats() -> dict:
    """Return cache statistics."""
    total_entries = sum(len(v) for v in _CACHE.values())
    total_hits_served = sum(
        e["hits"] for region in _CACHE.values() for e in region.values()
    )
    return {
        "regions_cached": list(_CACHE.keys()),
        "total_entries": total_entries,
        "total_hits": _stats["hits"],
        "total_misses": _stats["misses"],
        "hit_rate": round(_stats["hits"] / max(_stats["hits"] + _stats["misses"], 1) * 100, 1),
        "entries_by_region": {r: len(entries) for r, entries in _CACHE.items()},
        "hits_served_from_cache": total_hits_served,
    }
