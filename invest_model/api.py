from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from main import run_invest_model

app = FastAPI(
    title="InVEST Pollinator Abundance API",
    description=(
        "Accepts a field boundary (GeoJSON) and returns a true pollinator abundance score "
        "computed via the natcap.invest Crop Pollination model."
    ),
    version="2.0.0",
)


class FieldRequest(BaseModel):
    field_id: str
    field_location: Optional[dict] = None  # raw Polygon geometry
    geojson: Optional[dict] = None         # FeatureCollection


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


@app.post("/pollinator-score")
def get_pollinator_score(request: FieldRequest):
    """
    Run the InVEST Crop Pollination model for the given field boundary.

    Response fields:
    - pollinator_abundance_score: mean pollinator abundance across the field [0-1]
    - pollinator_abundance_max / min: spatial range of abundance values
    - pollinator_yield_score: mean on-farm pollinator yield (only when farm vector used)
    - species_breakdown: per-species mean abundance scores (apis, bombus, osmia × seasons)
    - land_cover_breakdown: % coverage of each ESA WorldCover class inside the field boundary
    - model: always "invest"
    """
    feature_collection = _to_feature_collection(request)
    try:
        result = run_invest_model(feature_collection)
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return {"field_id": request.field_id, **result}


@app.get("/health")
def health_check():
    try:
        from natcap.invest.pollination import pollination  # noqa: F401
        invest_available = True
    except ImportError:
        invest_available = False
    return {"status": "ok", "invest_available": invest_available}
