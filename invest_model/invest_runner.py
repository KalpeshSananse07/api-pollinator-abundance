from __future__ import annotations

import os


def run_invest_pollination(
    workspace_dir: str,
    landcover_raster_path: str,
    guild_table_path: str,
    biophysical_table_path: str,
    farm_vector_path: str | None = None,
    results_suffix: str = "run1",
) -> str:
    """
    Execute the InVEST Crop Pollination model.

    Args:
        workspace_dir: Directory where InVEST writes all outputs.
        landcover_raster_path: Path to the clipped + remapped LULC GeoTIFF.
        guild_table_path: Path to the pollinator guild CSV.
        biophysical_table_path: Path to the landcover biophysical CSV.
        farm_vector_path: Optional farm polygon vector (enables on-farm outputs).
        results_suffix: Appended to all output filenames.

    Returns:
        workspace_dir (outputs live there after execution).
    """
    try:
        from natcap.invest.pollination import pollination
    except ImportError as e:
        raise RuntimeError(
            "natcap.invest is not installed. Run: pip install natcap.invest"
        ) from e

    args = {
        "workspace_dir": workspace_dir,
        "results_suffix": results_suffix,
        "landcover_raster_path": landcover_raster_path,
        "guild_table_path": guild_table_path,
        "landcover_biophysical_table_path": biophysical_table_path,
    }

    if farm_vector_path and os.path.exists(farm_vector_path):
        args["farm_vector_path"] = farm_vector_path

    pollination.execute(args)
    return workspace_dir
