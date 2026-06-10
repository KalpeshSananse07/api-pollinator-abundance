from __future__ import annotations

import numpy as np
from scipy.ndimage import gaussian_filter

_PIXEL_SIZE_M = 10.0

# Default mean flight distance (metres) — cross-species average used when no
# guild table is loaded (e.g. direct single-score calls).
DEFAULT_FLIGHT_DISTANCE_M = 600.0


def _foraging_kernel(floral: np.ndarray, alpha_m: float) -> np.ndarray:
    """Gaussian-smoothed floral availability weighted by foraging range.

    sigma in pixels = alpha_m / pixel_size. The Gaussian approximates the
    exponential foraging kernel used by InVEST at landscape scale.
    """
    sigma = alpha_m / _PIXEL_SIZE_M
    return gaussian_filter(floral, sigma=sigma)


def compute_species_abundance(
    floral: np.ndarray,
    alpha_m: float,
    cavity_ns: float,
    ground_ns: float,
    spring_activity: float,
    summer_activity: float,
    floral_spring: np.ndarray,
    floral_summer: np.ndarray,
    nesting_cavity: np.ndarray,
    nesting_ground: np.ndarray,
    relative_abundance: float,
) -> dict[str, np.ndarray]:
    """Compute per-species, per-season pollinator abundance arrays.

    Returns dict with keys 'spring' and 'summer', each a 2-D float array
    of the same shape as floral.
    """
    # Nesting suitability at each pixel for this species
    nesting_suit = cavity_ns * nesting_cavity + ground_ns * nesting_ground

    # Pollinator supply (how many pollinators nest at each pixel)
    supply_spring = nesting_suit * floral_spring * spring_activity * relative_abundance
    supply_summer = nesting_suit * floral_summer * summer_activity * relative_abundance

    # Replace NaN with 0 before convolution so the kernel doesn't propagate NaN
    valid = ~np.isnan(floral)
    supply_spring_filled = np.where(valid, supply_spring, 0.0)
    supply_summer_filled = np.where(valid, supply_summer, 0.0)

    abundance_spring = _foraging_kernel(supply_spring_filled, alpha_m)
    abundance_summer = _foraging_kernel(supply_summer_filled, alpha_m)

    return {"spring": abundance_spring, "summer": abundance_summer}


def aggregate_total_abundance(
    species_results: list[dict[str, np.ndarray]],
) -> dict[str, np.ndarray]:
    """Sum per-species abundance arrays into seasonal totals."""
    if not species_results:
        return {}
    total: dict[str, np.ndarray] = {}
    for season in ("spring", "summer"):
        total[season] = sum(
            r[season] for r in species_results if season in r
        )
    return total


def mean_score(arr: np.ndarray, valid_mask: np.ndarray) -> float:
    vals = arr[valid_mask]
    return float(np.mean(vals)) if vals.size > 0 else 0.0
