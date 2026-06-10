from __future__ import annotations

import json
import os

import numpy as np

from model.global_lulc import fetch_lulc_for_geojson
from model.pollination import (
    DEFAULT_FLIGHT_DISTANCE_M,
    aggregate_total_abundance,
    compute_species_abundance,
    mean_score,
)

_DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
_REGIONAL_GUILDS_PATH = os.path.join(_DATA_DIR, "regional_guilds.json")
_REGIONAL_BIOPHYSICAL_PATH = os.path.join(_DATA_DIR, "regional_biophysical.json")

# ESA WorldCover raw class value → human-readable label
_ESA_LABELS = {
    10: "Tree cover", 20: "Shrubland", 30: "Grassland", 40: "Cropland",
    50: "Built-up", 60: "Bare or sparse vegetation", 70: "Snow and ice",
    80: "Permanent water bodies", 90: "Herbaceous wetland",
    95: "Mangroves", 100: "Moss and lichen",
}

# Lucode (1-11 from biophysical table) → ESA raw class value
_LUCODE_TO_ESA = {
    1: 10, 2: 20, 3: 30, 4: 40, 5: 50, 6: 60,
    7: 70, 8: 80, 9: 90, 10: 95, 11: 100,
}


def _load_regional_guilds() -> dict:
    with open(_REGIONAL_GUILDS_PATH) as f:
        data = json.load(f)
    return {k: v for k, v in data.items() if not k.startswith("_")}


def _load_regional_biophysical() -> dict:
    with open(_REGIONAL_BIOPHYSICAL_PATH) as f:
        data = json.load(f)
    return {k: v for k, v in data.items() if not k.startswith("_")}


def available_regions() -> list[str]:
    return sorted(_load_regional_guilds().keys())


def _resolve_guild(region: str | None) -> list[dict]:
    guilds = _load_regional_guilds()
    if region and region.upper() in guilds:
        return guilds[region.upper()]
    return guilds.get("global_default", [])


def _resolve_biophysical(region: str | None) -> dict[int, dict]:
    """Return lucode → {floral_spring, floral_summer, nesting_cavity, nesting_ground} mapping."""
    all_bp = _load_regional_biophysical()
    key = region.upper() if region and region.upper() in all_bp else "global_default"
    rows = all_bp[key]
    return {
        int(r["lucode"]): {
            "floral_spring":   float(r["floral_resources_spring_index"]),
            "floral_summer":   float(r["floral_resources_summer_index"]),
            "nesting_cavity":  float(r["nesting_cavity_availability_index"]),
            "nesting_ground":  float(r["nesting_ground_availability_index"]),
        }
        for r in rows
    }


def _land_cover_breakdown(lulc_array: np.ndarray) -> dict[str, float]:
    valid = lulc_array[lulc_array != 0]
    total = valid.size
    if total == 0:
        return {}
    breakdown = {}
    for esa_val, label in _ESA_LABELS.items():
        count = int(np.sum(valid == esa_val))
        if count > 0:
            breakdown[label] = round(count / total * 100, 2)
    return dict(sorted(breakdown.items(), key=lambda x: x[1], reverse=True))


def run_pollination_model(
    geojson: dict,
    region: str | None = None,
    flight_distance_m: float | None = None,
) -> dict:
    """
    Lightweight pollinator abundance model.

    Pipeline:
      1. Fetch ESA WorldCover LULC raster clipped to field boundary.
      2. Map LULC → per-season floral + nesting arrays (region-specific biophysical table).
      3. For each species in the regional guild, compute per-season abundance via
         Gaussian foraging kernel (approximates InVEST exponential kernel).
      4. Sum across species → seasonal totals → mean overall score.

    Returns structured dict matching the InVEST model response schema.
    """
    lulc_array = fetch_lulc_for_geojson(geojson)
    bp = _resolve_biophysical(region)

    # Build per-season, per-pixel arrays from biophysical table
    shape = lulc_array.shape
    floral_spring  = np.full(shape, np.nan, dtype=np.float32)
    floral_summer  = np.full(shape, np.nan, dtype=np.float32)
    nesting_cavity = np.full(shape, np.nan, dtype=np.float32)
    nesting_ground = np.full(shape, np.nan, dtype=np.float32)

    for lucode, vals in bp.items():
        esa_val = _LUCODE_TO_ESA.get(lucode, lucode * 10)
        px = lulc_array == esa_val
        floral_spring[px]  = vals["floral_spring"]
        floral_summer[px]  = vals["floral_summer"]
        nesting_cavity[px] = vals["nesting_cavity"]
        nesting_ground[px] = vals["nesting_ground"]

    # Valid pixels are those that received a biophysical value (non-NaN)
    valid_mask = ~np.isnan(floral_spring)

    guild = _resolve_guild(region)
    species_results: list[dict] = []
    species_scores: dict[str, dict[str, float]] = {}

    for sp in guild:
        name       = sp["species"]
        alpha_raw  = flight_distance_m if flight_distance_m is not None else sp.get("alpha", DEFAULT_FLIGHT_DISTANCE_M)
        alpha      = float(alpha_raw)
        cav_ns     = float(sp["nesting_suitability_cavity_index"])
        grd_ns     = float(sp["nesting_suitability_ground_index"])
        sp_act     = float(sp["foraging_activity_spring_index"])
        su_act     = float(sp["foraging_activity_summer_index"])
        rel_abund  = float(sp["relative_abundance"])

        result = compute_species_abundance(
            floral=floral_spring,
            alpha_m=alpha,
            cavity_ns=cav_ns,
            ground_ns=grd_ns,
            spring_activity=sp_act,
            summer_activity=su_act,
            floral_spring=floral_spring,
            floral_summer=floral_summer,
            nesting_cavity=nesting_cavity,
            nesting_ground=nesting_ground,
            relative_abundance=rel_abund,
        )
        species_results.append(result)
        species_scores[f"{name}_spring"] = round(mean_score(result["spring"], valid_mask), 4)
        species_scores[f"{name}_summer"] = round(mean_score(result["summer"], valid_mask), 4)

    totals = aggregate_total_abundance(species_results)

    spring_score = round(mean_score(totals["spring"], valid_mask), 4) if "spring" in totals else 0.0
    summer_score = round(mean_score(totals["summer"], valid_mask), 4) if "summer" in totals else 0.0
    overall      = round((spring_score + summer_score) / 2, 4) if totals else 0.0

    all_vals = np.concatenate([totals[s][valid_mask] for s in totals]) if totals else np.array([0.0])

    return {
        "pollinator_abundance_score": overall,
        "pollinator_abundance_max":   round(float(all_vals.max()), 4),
        "pollinator_abundance_min":   round(float(all_vals.min()), 4),
        "seasonal_scores": {
            "spring": spring_score,
            "summer": summer_score,
        },
        "species_breakdown":    dict(sorted(species_scores.items())),
        "land_cover_breakdown": _land_cover_breakdown(lulc_array),
        "model": "custom-lightweight",
        "region": (region.upper() if region else "global_default"),
    }
