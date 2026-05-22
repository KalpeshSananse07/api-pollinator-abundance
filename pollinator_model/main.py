from model.global_lulc import fetch_lulc_for_geojson, map_esa_to_scores
from model.pollination import (
    compute_connectivity,
    apply_distance_decay,
    compute_pollinator_score,
)


def run_pollination_model(geojson):
    lulc_array = fetch_lulc_for_geojson(geojson)
    floral, nesting = map_esa_to_scores(lulc_array)
    connectivity = compute_connectivity(floral)
    connectivity_decay = apply_distance_decay(connectivity)
    score = compute_pollinator_score(floral, nesting, connectivity_decay)
    return {
        "pollinator_abundance_score": float(score),
        "details": {
            "floral_mean": float(floral.mean()),
            "nesting_mean": float(nesting.mean()),
            "connectivity_mean": float(connectivity_decay.mean()),
        },
    }
