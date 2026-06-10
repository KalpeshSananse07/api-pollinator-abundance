from __future__ import annotations

import glob
import logging
import os
import re

import numpy as np
import rasterio

logger = logging.getLogger(__name__)

# ESA WorldCover lucode → human-readable label (matches landcover_biophysical_table.csv)
LUCODE_LABELS = {
    1: "Tree cover",
    2: "Shrubland",
    3: "Grassland",
    4: "Cropland",
    5: "Built-up",
    6: "Bare or sparse vegetation",
    7: "Snow and ice",
    8: "Permanent water bodies",
    9: "Herbaceous wetland",
    10: "Mangroves",
    11: "Moss and lichen",
}


def _read_valid_pixels(raster_path: str) -> np.ndarray:
    """Return non-nodata, non-NaN pixels from a single-band raster as a float array.

    Uses the raster's nodata tag when present; otherwise excludes NaN only.
    Never drops pixels solely because their value is zero — zero is a valid
    abundance reading (e.g. bare soil, built-up area).
    """
    with rasterio.open(raster_path) as src:
        data = src.read(1).astype(np.float64)
        nodata = src.nodata

    mask = np.isnan(data)
    if nodata is not None:
        mask |= np.isclose(data, nodata)
    return data[~mask]


_SEASON_RE = re.compile(r'_(spring|summer|fall|autumn|winter)(?:_|$)', re.IGNORECASE)
_SPECIES_PREFIX = "pollinator_abundance_"


def _find_output(workspace_dir: str, pattern: str, suffix: str) -> str | None:
    """Locate an InVEST output file by name pattern and run suffix."""
    candidates = glob.glob(os.path.join(workspace_dir, f"*{pattern}*{suffix}*.tif"))
    if candidates:
        return candidates[0]
    candidates = glob.glob(os.path.join(workspace_dir, f"*{pattern}*.tif"))
    return candidates[0] if candidates else None


def _extract_season(basename: str, suffix: str) -> str | None:
    """Pull the season token from an InVEST output filename."""
    stem = basename.replace(f"_{suffix}", "").replace(".tif", "")
    m = _SEASON_RE.search(stem)
    return m.group(1).lower() if m else None


def _extract_species_label(basename: str, suffix: str) -> str | None:
    """Return '<species>_<season>' from a per-species InVEST output filename."""
    stem = basename.replace(f"_{suffix}", "").replace(".tif", "")
    if not stem.startswith(_SPECIES_PREFIX):
        return None
    return stem[len(_SPECIES_PREFIX):]


def _aggregate_pixels(pixel_lists: list[np.ndarray]) -> tuple[float, float, float]:
    """Return (mean, max, min) across a list of pixel arrays."""
    if not pixel_lists:
        return 0.0, 0.0, 0.0
    combined = np.concatenate(pixel_lists)
    if combined.size == 0:
        return 0.0, 0.0, 0.0
    return float(np.mean(combined)), float(np.max(combined)), float(np.min(combined))


def extract_lulc_breakdown(lulc_raster_path: str) -> dict:
    """
    Read the clipped LULC raster and compute per-class pixel coverage.

    Returns a dict of land cover class name → percentage of total valid pixels.
    """
    with rasterio.open(lulc_raster_path) as src:
        data = src.read(1)
        nodata = src.nodata or 0

    valid = data[data != nodata]
    total = valid.size
    if total == 0:
        return {}

    breakdown = {}
    for lucode, label in LUCODE_LABELS.items():
        count = int(np.sum(valid == lucode))
        if count > 0:
            breakdown[label] = round((count / total) * 100, 2)

    # sort descending by coverage
    return dict(sorted(breakdown.items(), key=lambda x: x[1], reverse=True))


def _parse_seasonal_abundance(workspace_dir: str, suffix: str) -> tuple[dict, list[np.ndarray]]:
    """Read all total_pollinator_abundance_<season> rasters, return scores and raw pixels."""
    seasonal_files = glob.glob(
        os.path.join(workspace_dir, f"total_pollinator_abundance_*{suffix}*.tif")
    )
    if not seasonal_files:
        raise FileNotFoundError(
            f"InVEST abundance output not found in {workspace_dir}. "
            "Check that natcap.invest ran successfully."
        )

    seasonal_scores: dict[str, float] = {}
    all_pixels: list[np.ndarray] = []
    for f in sorted(seasonal_files):
        season = _extract_season(os.path.basename(f), suffix)
        if season is None:
            logger.warning("Could not parse season from filename: %s — skipping", f)
            continue
        pixels = _read_valid_pixels(f)
        if pixels.size:
            seasonal_scores[season] = round(float(np.mean(pixels)), 4)
            all_pixels.append(pixels)

    return dict(sorted(seasonal_scores.items())), all_pixels


def _parse_species_breakdown(workspace_dir: str, suffix: str) -> dict[str, float]:
    """Read per-species rasters and return a label → mean score mapping."""
    species_files = glob.glob(
        os.path.join(workspace_dir, f"{_SPECIES_PREFIX}*{suffix}*.tif")
    )
    scores: dict[str, float] = {}
    for f in species_files:
        label = _extract_species_label(os.path.basename(f), suffix)
        if label is None:
            logger.warning("Could not parse species label from filename: %s — skipping", f)
            continue
        pixels = _read_valid_pixels(f)
        if pixels.size:
            scores[label] = round(float(np.mean(pixels)), 4)
    return dict(sorted(scores.items()))


def parse_invest_outputs(workspace_dir: str, lulc_raster_path: str, suffix: str = "run1") -> dict:
    """
    Parse InVEST Crop Pollination outputs + LULC raster into a clean JSON-ready dict.

    InVEST writes seasonal abundance rasters:
      total_pollinator_abundance_spring_<suffix>.tif
      total_pollinator_abundance_summer_<suffix>.tif

    Output structure:
    {
        "pollinator_abundance_score": float,   # mean across all seasons + pixels [0-1]
        "pollinator_abundance_max":  float,
        "pollinator_abundance_min":  float,
        "seasonal_scores":   {"spring": 0.52, "summer": 0.61},
        "pollinator_yield_score": float,       # only when farm vector was supplied
        "species_breakdown": {"apis_mellifera_spring": 0.62, ...},
        "land_cover_breakdown": {"Grassland": 54.3, "Cropland": 30.1, ...}
    }
    """
    results: dict = {}

    # ── 1. Total abundance across all seasons ─────────────────────────────────
    seasonal_scores, all_pixels = _parse_seasonal_abundance(workspace_dir, suffix)
    mean, hi, lo = _aggregate_pixels(all_pixels)
    results["pollinator_abundance_score"] = round(mean, 4)
    results["pollinator_abundance_max"]   = round(hi,   4)
    results["pollinator_abundance_min"]   = round(lo,   4)
    if seasonal_scores:
        results["seasonal_scores"] = seasonal_scores

    # ── 2. On-farm yield (only present when farm vector was supplied) ──────────
    yield_path = _find_output(workspace_dir, "total_pollinator_yield", suffix)
    if yield_path and os.path.exists(yield_path):
        pixels = _read_valid_pixels(yield_path)
        results["pollinator_yield_score"] = round(float(np.mean(pixels)), 4) if pixels.size else 0.0

    # ── 3. Per-species breakdown ───────────────────────────────────────────────
    species_scores = _parse_species_breakdown(workspace_dir, suffix)
    if species_scores:
        results["species_breakdown"] = species_scores

    # ── 4. Land cover breakdown from input LULC raster ────────────────────────
    if lulc_raster_path and os.path.exists(lulc_raster_path):
        results["land_cover_breakdown"] = extract_lulc_breakdown(lulc_raster_path)

    return results
