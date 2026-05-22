import glob
import os

import numpy as np
import rasterio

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
    """Return non-nodata pixels from a single-band raster as float array."""
    with rasterio.open(raster_path) as src:
        data = src.read(1).astype(float)
        nodata = src.nodata
    if nodata is not None:
        data = data[data != nodata]
    else:
        data = data[data > 0]
    return data


def _find_output(workspace_dir: str, pattern: str, suffix: str) -> str | None:
    """Locate an InVEST output file by name pattern and run suffix."""
    candidates = glob.glob(os.path.join(workspace_dir, f"*{pattern}*{suffix}*.tif"))
    if candidates:
        return candidates[0]
    candidates = glob.glob(os.path.join(workspace_dir, f"*{pattern}*.tif"))
    return candidates[0] if candidates else None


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


def parse_invest_outputs(workspace_dir: str, lulc_raster_path: str, suffix: str = "run1") -> dict:
    """
    Parse InVEST Crop Pollination outputs + LULC raster into a clean JSON-ready dict.

    InVEST writes seasonal abundance rasters:
      total_pollinator_abundance_spring_<suffix>.tif
      total_pollinator_abundance_summer_<suffix>.tif

    We average across all seasons to produce one final score.

    Output structure:
    {
        "pollinator_abundance_score": float,     # mean across seasons and field pixels [0-1]
        "pollinator_abundance_max":  float,
        "pollinator_abundance_min":  float,
        "seasonal_scores": {                     # per-season mean
            "spring": 0.52,
            "summer": 0.61
        },
        "pollinator_yield_score": float,         # on-farm yield (if farm vector used)
        "species_breakdown": {                   # per-species mean abundance
            "apis_mellifera_spring": 0.62,
            ...
        },
        "land_cover_breakdown": {                # % of each ESA class inside field
            "Grassland": 54.3,
            "Cropland": 30.1,
            ...
        }
    }
    """
    results = {}

    # ── 1. Total pollinator abundance — average across all seasons ────────────
    # InVEST outputs: total_pollinator_abundance_<season>_<suffix>.tif
    seasonal_files = glob.glob(
        os.path.join(workspace_dir, f"total_pollinator_abundance_*{suffix}*.tif")
    )
    if not seasonal_files:
        raise FileNotFoundError(
            f"InVEST abundance output not found in {workspace_dir}. "
            "Check that natcap.invest ran successfully."
        )

    seasonal_scores = {}
    all_pixels = []
    for f in sorted(seasonal_files):
        basename = os.path.basename(f).replace(".tif", "")
        # extract season name: total_pollinator_abundance_<season>_<suffix>
        parts = basename.replace(f"_{suffix}", "").split("_")
        season = parts[-1]  # last part after stripping suffix
        pixels = _read_valid_pixels(f)
        if pixels.size:
            seasonal_scores[season] = round(float(np.mean(pixels)), 4)
            all_pixels.append(pixels)

    if all_pixels:
        combined = np.concatenate(all_pixels)
        results["pollinator_abundance_score"] = round(float(np.mean(combined)), 4)
        results["pollinator_abundance_max"]   = round(float(np.max(combined)),  4)
        results["pollinator_abundance_min"]   = round(float(np.min(combined)),  4)
    else:
        results["pollinator_abundance_score"] = 0.0
        results["pollinator_abundance_max"]   = 0.0
        results["pollinator_abundance_min"]   = 0.0

    if seasonal_scores:
        results["seasonal_scores"] = dict(sorted(seasonal_scores.items()))

    # ── 2. On-farm pollinator yield (only when farm vector supplied) ───────────
    yield_path = _find_output(workspace_dir, "total_pollinator_yield", suffix)
    if yield_path and os.path.exists(yield_path):
        pixels = _read_valid_pixels(yield_path)
        results["pollinator_yield_score"] = round(float(np.mean(pixels)), 4) if pixels.size else 0.0

    # ── 3. Per-species abundance breakdown ────────────────────────────────────
    species_files = glob.glob(os.path.join(workspace_dir, f"pollinator_abundance_*{suffix}*.tif"))
    species_scores = {}
    for f in species_files:
        basename = os.path.basename(f).replace(".tif", "").replace(f"_{suffix}", "")
        # strip "pollinator_abundance_" prefix → leaves "<species>_<season>"
        label = "_".join(basename.split("_")[2:])
        pixels = _read_valid_pixels(f)
        if pixels.size:
            species_scores[label] = round(float(np.mean(pixels)), 4)
    if species_scores:
        results["species_breakdown"] = dict(sorted(species_scores.items()))

    # ── 4. ESA WorldCover land cover breakdown (from input LULC raster) ───────
    if lulc_raster_path and os.path.exists(lulc_raster_path):
        results["land_cover_breakdown"] = extract_lulc_breakdown(lulc_raster_path)

    return results
