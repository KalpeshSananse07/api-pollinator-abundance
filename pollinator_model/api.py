from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from typing import Optional
from main import run_pollination_model

app = FastAPI(
    title="Pollinator Abundance API",
    description="Accepts a field boundary (GeoJSON) and returns a pollinator abundance score.",
    version="1.0.0",
)


class FieldRequest(BaseModel):
    field_id: str
    field_location: Optional[dict] = None  # raw Polygon geometry
    geojson: Optional[dict] = None         # FeatureCollection


def _to_feature_collection(request: FieldRequest) -> dict:
    if request.field_location:
        geom_type = request.field_location.get("type")
        if geom_type != "Polygon":
            raise HTTPException(status_code=400, detail="field_location must be a GeoJSON Polygon geometry.")
        return {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "geometry": request.field_location,
                "properties": {}
            }]
        }
    if request.geojson:
        if "features" not in request.geojson or not request.geojson["features"]:
            raise HTTPException(status_code=400, detail="geojson must contain at least one feature.")
        return request.geojson
    raise HTTPException(status_code=400, detail="Provide either 'field_location' (Polygon) or 'geojson' (FeatureCollection).")


@app.post("/pollinator-score")
def get_pollinator_score(request: FieldRequest):
    feature_collection = _to_feature_collection(request)
    try:
        result = run_pollination_model(feature_collection)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    return {
        "field_id": request.field_id,
        **result,
    }


@app.get("/health")
def health_check():
    return {"status": "ok"}
