from __future__ import annotations

import logging
import os
import shutil
import uuid

from geo_processing import geojson_to_gpkg, prepare_lulc_raster_cached
from invest_runner import run_invest_pollination
from output_parser import parse_invest_outputs

logger = logging.getLogger(__name__)

# Paths to bundled default tables (used when caller doesn't supply custom ones)
_DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
DEFAULT_GUILD_TABLE = os.path.join(_DATA_DIR, "guild_table.csv")
DEFAULT_BIOPHYSICAL_TABLE = os.path.join(_DATA_DIR, "landcover_biophysical_table.csv")

# Base directory for per-request workspaces; cleaned up after each run
WORKSPACE_BASE = os.path.join(os.path.dirname(__file__), "data", "workspaces")


def _purge_stale_workspaces() -> None:
    """Remove any workspace directories left behind by a previous crashed process."""
    if not os.path.isdir(WORKSPACE_BASE):
        return
    for entry in os.scandir(WORKSPACE_BASE):
        if entry.is_dir() and entry.name.startswith("run_"):
            shutil.rmtree(entry.path, ignore_errors=True)
            logger.info("Purged stale workspace: %s", entry.path)


# Run once at import time (i.e. when the API worker starts)
_purge_stale_workspaces()


def run_invest_model(
    geojson: dict,
    guild_table_path: str | None = None,
    biophysical_table_path: str | None = None,
    keep_workspace: bool = False,
    tile_index: dict | None = None,
    region: str | None = None,
) -> dict:
    """
    Full pipeline:
      1. Clip ESA WorldCover raster to field boundary & remap to lucodes
      2. Convert GeoJSON boundary → GeoPackage (used as farm vector)
      3. Run natcap.invest pollination model
      4. Parse outputs → return structured result dict

    Args:
        geojson: GeoJSON FeatureCollection of the field boundary.
        guild_table_path: Override the default pollinator guild CSV.
        biophysical_table_path: Override the default biophysical table CSV.
        keep_workspace: If True, InVEST output files are not deleted (useful for debugging).

    Returns:
        {
            "pollinator_abundance_score": float,   # mean abundance [0-1]
            "pollinator_abundance_max": float,
            "pollinator_abundance_min": float,
            "pollinator_yield_score": float,        # only if farm vector used
            "species_breakdown": {...},             # per-species mean scores
            "model": "invest"
        }
    """
    run_id = uuid.uuid4().hex[:8]
    workspace_dir = os.path.join(WORKSPACE_BASE, f"run_{run_id}")
    os.makedirs(workspace_dir, exist_ok=True)

    try:
        # Step 1 — prepare LULC raster
        lulc_path = os.path.join(workspace_dir, "lulc.tif")
        prepare_lulc_raster_cached(geojson, lulc_path, tile_index=tile_index, region=region)

        # Step 3 — run InVEST (no farm vector — avoids overriding floral resources with
        # placeholder values; landscape abundance is computed correctly without it)
        run_invest_pollination(
            workspace_dir=workspace_dir,
            landcover_raster_path=lulc_path,
            guild_table_path=guild_table_path or DEFAULT_GUILD_TABLE,
            biophysical_table_path=biophysical_table_path or DEFAULT_BIOPHYSICAL_TABLE,
            results_suffix=run_id,
        )

        # Step 4 — parse outputs (pass lulc_path so land cover breakdown is included)
        result = parse_invest_outputs(workspace_dir, lulc_raster_path=lulc_path, suffix=run_id)
        result["model"] = "invest"
        return result

    finally:
        if not keep_workspace and os.path.exists(workspace_dir):
            shutil.rmtree(workspace_dir, ignore_errors=True)
