import csv
import json
import logging
import logging.config
import os
import tempfile
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

import lulc_cache
from main import run_invest_model

# ── Structured logging ────────────────────────────────────────────────────────
logging.config.dictConfig({
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "json": {
            "format": '{"time":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":%(message)s}',
        },
    },
    "handlers": {
        "stdout": {
            "class": "logging.StreamHandler",
            "formatter": "json",
            "stream": "ext://sys.stdout",
        },
    },
    "root": {"level": os.environ.get("LOG_LEVEL", "INFO"), "handlers": ["stdout"]},
})

logger = logging.getLogger(__name__)

# ── Regional data — loaded once at startup ────────────────────────────────────
_DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
_REGIONAL_GUILDS_PATH = os.path.join(_DATA_DIR, "regional_guilds.json")
with open(_REGIONAL_GUILDS_PATH, "r") as _f:
    _REGIONAL_GUILDS = json.load(_f)

_REGIONAL_BIOPHYSICAL_PATH = os.path.join(_DATA_DIR, "regional_biophysical.json")
with open(_REGIONAL_BIOPHYSICAL_PATH, "r") as _f:
    _REGIONAL_BIOPHYSICAL = json.load(_f)


_COUNTRY_TILES_PATH = os.path.join(_DATA_DIR, "country_tiles.json")

with open(_COUNTRY_TILES_PATH) as _f:
    _TILE_INDEX: dict = json.load(_f)


@asynccontextmanager
async def _lifespan(app: FastAPI):
    logger.info('"InVEST Pollinator API starting up"')
    app.state.tile_index = _TILE_INDEX
    logger.info('"Loaded ESA tile index: %s regions"', len(_TILE_INDEX))
    yield
    logger.info('"InVEST Pollinator API shutting down"')


app = FastAPI(
    title="InVEST Pollinator Abundance API",
    description=(
        "Accepts a field boundary (GeoJSON) and returns a true pollinator abundance score "
        "computed via the natcap.invest Crop Pollination model."
    ),
    version="2.1.0",
    lifespan=_lifespan,
)


class GuildSpecies(BaseModel):
    species: str = Field(..., description="Species name, e.g. 'apis_mellifera'")
    nesting_suitability_cavity_index: float = Field(..., ge=0, le=1)
    nesting_suitability_ground_index: float = Field(..., ge=0, le=1)
    foraging_activity_spring_index: float = Field(..., ge=0, le=1)
    foraging_activity_summer_index: float = Field(..., ge=0, le=1)
    alpha: float = Field(..., gt=0, description="Flight range in meters")
    relative_abundance: float = Field(..., gt=0, le=1)


class BiophysicalEntry(BaseModel):
    lucode: int = Field(..., description="Land use code (1-11, mapped from ESA WorldCover)")
    descript: str = Field(..., description="Land cover description")
    nesting_cavity_availability_index: float = Field(..., ge=0, le=1)
    nesting_ground_availability_index: float = Field(..., ge=0, le=1)
    floral_resources_spring_index: float = Field(..., ge=0, le=1)
    floral_resources_summer_index: float = Field(..., ge=0, le=1)


class FieldRequest(BaseModel):
    field_id: str
    field_location: Optional[dict] = None  # raw Polygon geometry
    geojson: Optional[dict] = None         # FeatureCollection
    region: Optional[str] = Field(
        None,
        description="ISO 3166-1 alpha-2 country code (e.g. 'GB', 'US', 'BR', 'IN'). "
                    "Selects region-specific pollinator species and biophysical values. "
                    "Falls back to global default if region not found.",
    )
    guild_table: Optional[list[GuildSpecies]] = Field(
        None,
        description="Custom pollinator guild table. Overrides region-based selection when provided.",
    )
    biophysical_table: Optional[list[BiophysicalEntry]] = Field(
        None,
        description="Custom landcover biophysical table. Overrides region-based selection when provided.",
    )


def _to_feature_collection(request: FieldRequest) -> dict:
    if request.field_location:
        if request.field_location.get("type") != "Polygon":
            raise HTTPException(status_code=400, detail="field_location must be a GeoJSON Polygon geometry.")
        return {
            "type": "FeatureCollection",
            "features": [{"type": "Feature", "geometry": request.field_location, "properties": {}}],
        }
    if request.geojson:
        if "features" not in request.geojson or not request.geojson["features"]:
            raise HTTPException(status_code=400, detail="geojson must contain at least one feature.")
        return request.geojson
    raise HTTPException(status_code=400, detail="Provide either 'field_location' (Polygon) or 'geojson' (FeatureCollection).")


def _guild_table_to_csv(species_list: list[GuildSpecies]) -> str:
    """Write guild species to a temporary CSV and return its path."""
    fd, path = tempfile.mkstemp(suffix=".csv", prefix="guild_")
    fieldnames = [
        "species",
        "nesting_suitability_cavity_index",
        "nesting_suitability_ground_index",
        "foraging_activity_spring_index",
        "foraging_activity_summer_index",
        "alpha",
        "relative_abundance",
    ]
    with os.fdopen(fd, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for sp in species_list:
            writer.writerow(sp.model_dump())
    return path


def _biophysical_table_to_csv(entries: list[BiophysicalEntry]) -> str:
    """Write biophysical entries to a temporary CSV and return its path."""
    fd, path = tempfile.mkstemp(suffix=".csv", prefix="biophysical_")
    fieldnames = [
        "lucode",
        "descript",
        "nesting_cavity_availability_index",
        "nesting_ground_availability_index",
        "floral_resources_spring_index",
        "floral_resources_summer_index",
    ]
    with os.fdopen(fd, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for entry in entries:
            writer.writerow(entry.model_dump())
    return path


def _resolve_guild_table(request: FieldRequest) -> str | None:
    """
    Resolve guild table priority:
      1. Explicit guild_table in request → write temp CSV
      2. region code → look up regional_guilds.json → write temp CSV
      3. Neither → return None (main.py uses the default CSV)
    """
    if request.guild_table:
        return _guild_table_to_csv(request.guild_table)

    if request.region:
        region_key = request.region.upper()
        species_list = _REGIONAL_GUILDS.get(region_key)
        if not species_list:
            species_list = _REGIONAL_GUILDS.get("global_default")
        # Convert dicts to GuildSpecies for validation
        validated = [GuildSpecies(**sp) for sp in species_list]
        return _guild_table_to_csv(validated)

    return None


def _resolve_biophysical_table(request: FieldRequest) -> str | None:
    """
    Resolve biophysical table priority:
      1. Explicit biophysical_table in request → write temp CSV
      2. region code → look up regional_biophysical.json → write temp CSV
      3. Neither → return None (main.py uses the default CSV)
    """
    if request.biophysical_table:
        return _biophysical_table_to_csv(request.biophysical_table)

    if request.region:
        region_key = request.region.upper()
        entries = _REGIONAL_BIOPHYSICAL.get(region_key)
        if not entries:
            entries = _REGIONAL_BIOPHYSICAL.get("global_default")
        validated = [BiophysicalEntry(**e) for e in entries]
        return _biophysical_table_to_csv(validated)

    return None


_ERROR_RESPONSES = {
    400: {"description": "Invalid request — bad geometry, missing boundary, or invalid table data"},
    404: {"description": "Region code not found"},
    500: {"description": "Internal error — InVEST execution failure or missing outputs"},
}


@app.post("/pollinator-score", responses=_ERROR_RESPONSES)
def get_pollinator_score(request: FieldRequest, http_request: Request):
    """
    Run the InVEST Crop Pollination model for the given field boundary.

    Guild table resolution order:
    1. guild_table (explicit species list) — highest priority
    2. region (ISO country code) — selects regional preset
    3. Neither — uses built-in default (apis_mellifera, bombus_terrestris, osmia_bicornis)

    Response fields:
    - pollinator_abundance_score: mean pollinator abundance across the field [0-1]
    - pollinator_abundance_max / min: spatial range of abundance values
    - pollinator_yield_score: mean on-farm pollinator yield (only when farm vector used)
    - species_breakdown: per-species mean abundance scores (apis, bombus, osmia × seasons)
    - land_cover_breakdown: % coverage of each ESA WorldCover class inside the field boundary
    - model: always "invest"
    """
    feature_collection = _to_feature_collection(request)
    guild_csv_path = None
    biophysical_csv_path = None
    try:
        guild_csv_path = _resolve_guild_table(request)
        biophysical_csv_path = _resolve_biophysical_table(request)
        result = run_invest_model(
            feature_collection,
            guild_table_path=guild_csv_path,
            biophysical_table_path=biophysical_csv_path,
            tile_index=http_request.app.state.tile_index,
            region=request.region,
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        logger.exception("InVEST runtime error for field_id=%s", request.field_id)
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.exception("Unhandled error for field_id=%s", request.field_id)
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        for path in (guild_csv_path, biophysical_csv_path):
            if path and os.path.exists(path):
                os.remove(path)

    return {"field_id": request.field_id, **result}


@app.get("/regions", responses={})
def list_regions():
    """List available region codes and the species configured for each."""
    return {
        region: [sp["species"] for sp in species_list]
        for region, species_list in _REGIONAL_GUILDS.items()
        if not region.startswith("_") and isinstance(species_list, list)
    }


@app.get("/regions/{region_code}", responses={404: _ERROR_RESPONSES[404]})
def get_region_guild(region_code: str):
    """Get the full guild table for a specific region."""
    key = region_code.upper()
    entry = _REGIONAL_GUILDS.get(key)
    if not isinstance(entry, list):
        raise HTTPException(
            status_code=404,
            detail=f"Region '{region_code}' not found. Use GET /regions to list available regions.",
        )
    return {"region": key, "guild_table": entry}


@app.get("/cache/stats")
def cache_stats():
    """Return current LULC raster cache statistics."""
    return lulc_cache.stats()


@app.delete("/cache")
def clear_cache(region: str | None = None):
    """
    Clear the LULC raster cache.
    - No params: clear entire cache (all regions)
    - ?region=GB: clear only GB entries
    """
    lulc_cache.clear(region)
    return {"cleared": region.upper() if region else "all", **lulc_cache.stats()}


@app.get("/health")
def health_check():
    try:
        from natcap.invest.pollination import pollination  # noqa: F401
        invest_available = True
    except ImportError:
        invest_available = False
    return {
        "status": "ok",
        "version": "2.1.0",
        "model": "invest",
        "invest_available": invest_available,
        "regions": [k for k, v in _REGIONAL_GUILDS.items() if not k.startswith("_") and isinstance(v, list)],
    }
