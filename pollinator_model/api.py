from __future__ import annotations

import logging
import logging.config
import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from main import available_regions, run_pollination_model
from model.pollination import DEFAULT_FLIGHT_DISTANCE_M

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


@asynccontextmanager
async def _lifespan(app: FastAPI):  # noqa: ARG001
    logger.info('"Custom pollinator API starting up"')
    yield
    logger.info('"Custom pollinator API shutting down"')


app = FastAPI(
    title="Custom Pollinator Abundance API",
    description=(
        "Lightweight pollinator abundance model. Uses regional guild tables and "
        "ESA WorldCover land cover to compute per-species, per-season foraging abundance. "
        "Scores are raw model units (not normalised to 0–1)."
    ),
    version="2.0.0",
    lifespan=_lifespan,
)

_ERROR_RESPONSES = {
    400: {"description": "Invalid request — bad geometry, unknown region, or missing boundary"},
    500: {"description": "Internal error during model execution"},
}


class FieldRequest(BaseModel):
    field_id: str
    field_location: Optional[dict] = Field(
        default=None,
        description="Raw GeoJSON Polygon geometry object.",
    )
    geojson: Optional[dict] = Field(
        default=None,
        description="GeoJSON FeatureCollection containing the field boundary.",
    )
    region: Optional[str] = Field(
        default=None,
        description=(
            "ISO 3166-1 alpha-2 country code (e.g. 'GB', 'DE', 'US'). "
            "Selects region-specific guild and biophysical tables. "
            "Falls back to 'global_default' when omitted or unrecognised."
        ),
    )
    flight_distance_m: Optional[float] = Field(
        default=None,
        gt=0,
        description=(
            f"Override mean flight distance in metres for all species (default: per-species alpha "
            f"from guild table, cross-species avg ~{DEFAULT_FLIGHT_DISTANCE_M:.0f} m)."
        ),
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
    raise HTTPException(
        status_code=400,
        detail="Provide either 'field_location' (Polygon geometry) or 'geojson' (FeatureCollection).",
    )


@app.post("/pollinator-score", responses=_ERROR_RESPONSES)
def get_pollinator_score(request: FieldRequest):
    """
    Run the custom lightweight pollinator model for the given field boundary.

    Guild table resolution order:
    1. region (ISO country code) — selects regional preset
    2. Neither — uses built-in global_default guild

    Response fields:
    - pollinator_abundance_score: mean abundance across both seasons [raw model units]
    - pollinator_abundance_max / min: spatial range within the field
    - seasonal_scores: {"spring": float, "summer": float}
    - species_breakdown: per-species mean abundance per season
    - land_cover_breakdown: % coverage of each ESA WorldCover class inside the field
    - model: always "custom-lightweight"
    - region: resolved region code used
    """
    feature_collection = _to_feature_collection(request)
    try:
        result = run_pollination_model(
            feature_collection,
            region=request.region,
            flight_distance_m=request.flight_distance_m,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception("Unhandled error in pollinator-score for field_id=%s", request.field_id)
        raise HTTPException(status_code=500, detail=str(e))
    return {"field_id": request.field_id, **result}


@app.get("/regions", responses={500: {"description": "Could not load region data"}})
def list_regions():
    """List all available region codes and the species configured for each."""
    try:
        from main import _load_regional_guilds  # noqa: PLC0415
        guilds = _load_regional_guilds()
        return {
            region: [sp["species"] for sp in species_list]
            for region, species_list in guilds.items()
        }
    except Exception as e:
        logger.exception("Failed to load regional guilds")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/regions/{region_code}", responses={404: {"description": "Region not found"}})
def get_region_guild(region_code: str):
    """Get the full guild table for a specific region."""
    from main import _load_regional_guilds  # noqa: PLC0415
    guilds = _load_regional_guilds()
    key = region_code.upper()
    if key not in guilds:
        raise HTTPException(status_code=404, detail=f"Region '{region_code}' not found. Available: {sorted(guilds)}")
    return {"region": key, "guild": guilds[key]}


@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "version": "2.0.0",
        "model": "custom-lightweight",
        "regions": available_regions(),
    }
