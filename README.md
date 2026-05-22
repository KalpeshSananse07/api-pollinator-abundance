# API Pollinator Abundance

A FastAPI-based REST API that computes **true pollinator abundance scores** for any field boundary on Earth using the [InVEST Crop Pollination model](http://releases.naturalcapitalproject.org/invest-userguide/latest/en/croppollination.html) and ESA WorldCover 2021 global land cover data.

> **New here?** Start with the [Installation Guide](INSTALLATION.md) for step-by-step setup on macOS and Linux.

---

## Architecture

```
Client (GeoJSON)
      ↓
FastAPI  (invest_model/api.py)
      ↓
GeoJSON Processing  (invest_model/geo_processing.py)
  - Download ESA WorldCover tiles from public AWS S3
  - Clip to field boundary
  - Remap ESA classes → lucodes
  - Reproject to UTM (metres)
      ↓
InVEST Pollination Runner  (invest_model/invest_runner.py)
  - natcap.invest.pollination.execute()
  - Exponential foraging kernel per species
  - PS(x,s) = Floral × Nesting (multiplicative supply)
  - PA(x,s) = Σ PS(x') × exp(-D/alpha)  per species flight distance
      ↓
Output Parser  (invest_model/output_parser.py)
  - GeoTIFF → JSON  (mean/min/max, seasonal, per-species, land cover %)
      ↓
API Response (JSON)
```

---

## Project Structure

```
api-pollinator-abundance/
├── README.md
├── requirements.txt
├── .gitignore
│
├── invest_model/                         # InVEST-based model (recommended)
│   ├── api.py                            # FastAPI app
│   ├── main.py                           # Pipeline orchestrator
│   ├── geo_processing.py                 # ESA raster download + UTM reproject
│   ├── invest_runner.py                  # natcap.invest wrapper
│   ├── output_parser.py                  # GeoTIFF → JSON response
│   └── data/
│       ├── guild_table.csv               # Pollinator species parameters
│       └── landcover_biophysical_table.csv  # ESA class → habitat indices
│
├── pollinator_model/                     # Original habitat quality model
│   ├── api.py
│   ├── main.py
│   └── model/
│       ├── global_lulc.py
│       ├── pollination.py
│       ├── raster_ops.py
│       └── scoring.py
│
└── pollination/                          # Sample InVEST input data (Willamette Valley)
```

---

## Prerequisites

| Requirement | Version | Notes |
|---|---|---|
| Python | 3.11 | Required — natcap.invest C extensions do not build on 3.12+ |
| GDAL | 3.x | System library — install via Homebrew or apt |
| Git | any | For cloning |

---

## Installation

### 1. Clone the repository

```bash
git clone https://github.com/KalpeshSananse07/api-pollinator-abundance.git
cd api-pollinator-abundance
```

---

### 2. Install GDAL system library

GDAL must be installed at the OS level before installing Python packages.

**macOS (Homebrew)**
```bash
brew install gdal
```

**Ubuntu / Debian**
```bash
sudo apt-get update
sudo apt-get install -y gdal-bin libgdal-dev
```

**Verify**
```bash
gdal-config --version
```

---

### 3. Install Python 3.11

**macOS (Homebrew)**
```bash
brew install python@3.11
```

**Ubuntu / Debian**
```bash
sudo apt-get install -y python3.11 python3.11-venv python3.11-dev
```

**Verify**
```bash
python3.11 --version
# Python 3.11.x
```

---

### 4. Create a virtual environment

```bash
python3.11 -m venv .venv
source .venv/bin/activate        # macOS / Linux
# .venv\Scripts\activate         # Windows
```

---

### 5. Install Python dependencies

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

> **Note:** `natcap.invest` builds C extensions during installation. This requires GDAL headers to be available (installed in step 2). The build takes 2–5 minutes.

**macOS ARM (Apple Silicon) — extra step**

If you see `Library not loaded: libgdal.38.dylib` at runtime, create a compatibility symlink:

```bash
ln -sf /opt/homebrew/lib/libgdal.39.dylib /opt/homebrew/lib/libgdal.38.dylib
```

Then rebuild `pygeoprocessing` from source:

```bash
pip uninstall pygeoprocessing -y
pip install pygeoprocessing --no-binary pygeoprocessing
```

---

### 6. Verify installation

```bash
python -c "
from natcap.invest.pollination import pollination
import rasterio, geopandas, fastapi
print('natcap.invest OK')
print('All dependencies OK')
"
```

---

## Running the API

### InVEST model (recommended)

```bash
cd invest_model
uvicorn api:app --host 0.0.0.0 --port 8001 --reload
```

### Original habitat model

```bash
cd pollinator_model
uvicorn api:app --host 0.0.0.0 --port 8000 --reload
```

---

## API Reference

### `GET /health`

Check if the server and InVEST are available.

**Response**
```json
{
  "status": "ok",
  "invest_available": true
}
```

---

### `POST /pollinator-score`

Compute pollinator abundance for a field boundary.

**Request body**

```json
{
  "field_id": "your-field-id",
  "geojson": {
    "type": "FeatureCollection",
    "features": [
      {
        "type": "Feature",
        "geometry": {
          "type": "Polygon",
          "coordinates": [[[lon, lat], [lon, lat], ...]]
        },
        "properties": {}
      }
    ]
  }
}
```

Alternatively, pass a raw Polygon geometry:

```json
{
  "field_id": "your-field-id",
  "field_location": {
    "type": "Polygon",
    "coordinates": [[[lon, lat], [lon, lat], ...]]
  }
}
```

**Response**

```json
{
  "field_id": "your-field-id",
  "pollinator_abundance_score": 0.21,
  "pollinator_abundance_max": 0.2372,
  "pollinator_abundance_min": 0.0812,
  "seasonal_scores": {
    "spring": 0.22,
    "summer": 0.20
  },
  "species_breakdown": {
    "apis_mellifera_spring": 0.1203,
    "apis_mellifera_summer": 0.1060,
    "bombus_terrestris_spring": 0.0759,
    "bombus_terrestris_summer": 0.0835,
    "osmia_bicornis_spring": 0.0238,
    "osmia_bicornis_summer": 0.0105
  },
  "land_cover_breakdown": {
    "Grassland": 87.65,
    "Cropland": 12.35
  },
  "model": "invest"
}
```

**Response field descriptions**

| Field | Type | Description |
|---|---|---|
| `pollinator_abundance_score` | float [0–1] | Mean pollinator abundance across the field, averaged over spring and summer |
| `pollinator_abundance_max` | float [0–1] | Maximum pixel-level abundance (best patch inside the field) |
| `pollinator_abundance_min` | float [0–1] | Minimum pixel-level abundance (worst patch inside the field) |
| `seasonal_scores.spring` | float [0–1] | Mean abundance in spring season |
| `seasonal_scores.summer` | float [0–1] | Mean abundance in summer season |
| `species_breakdown` | object | Per-species mean abundance for each season |
| `land_cover_breakdown` | object | % coverage of each ESA WorldCover class inside the field boundary |
| `model` | string | Always `"invest"` — identifies this as the InVEST model response |

---

## Example Request (curl)

```bash
curl -X POST http://localhost:8001/pollinator-score \
  -H "Content-Type: application/json" \
  -d '{
    "field_id": "field-portugal-001",
    "geojson": {
      "type": "FeatureCollection",
      "features": [{
        "type": "Feature",
        "geometry": {
          "type": "Polygon",
          "coordinates": [[
            [-9.063461091, 39.55939176],
            [-9.067456820, 39.55705676],
            [-9.067125907, 39.55833568],
            [-9.063461091, 39.55939176]
          ]]
        },
        "properties": {}
      }]
    }
  }'
```

---

## How It Works

### Land Cover Data — ESA WorldCover 2021

- **Global coverage** at 10m resolution
- **Free and public** — hosted on AWS S3 (`s3://esa-worldcover`, no credentials needed)
- **On-demand download** — tiles downloaded automatically for the requested area and cached locally
- **11 land cover classes**: Tree cover, Shrubland, Grassland, Cropland, Built-up, Bare vegetation, Snow/ice, Water, Wetland, Mangroves, Moss/lichen

### InVEST Pollination Formula

The model computes pollinator abundance in four steps:

**1. Pollinator Supply per pixel**
```
PS(x, s) = FE(x, s) × N(x, s)
```
Where `FE` = foraging effectiveness (floral resources × species activity), `N` = nesting suitability.

**2. Landscape connectivity via exponential foraging kernel**
```
PA(x, s) = Σ PS(x') × exp(-D(x, x') / alpha(s))
```
Where `alpha` = species-specific flight distance (metres): *Apis* 500m, *Bombus* 1500m, *Osmia* 300m.

**3. Total abundance (weighted across species)**
```
total_PA(x) = Σ_s PA(x, s) × relative_abundance(s)
```

**4. API score**
```
pollinator_abundance_score = mean(total_PA) averaged over spring and summer
```

### Pollinator Species Modelled

| Species | Common name | Flight distance | Active seasons |
|---|---|---|---|
| *Apis mellifera* | Honeybee | 500 m | Spring + Summer |
| *Bombus terrestris* | Bumblebee | 1500 m | Spring + Summer |
| *Osmia bicornis* | Mason bee | 300 m | Spring-dominant |

---

## Configuration

### Custom guild table

To use a different set of pollinator species, pass a custom guild CSV:

```
species,nesting_suitability_cavity_index,nesting_suitability_ground_index,
        foraging_activity_spring_index,foraging_activity_summer_index,alpha,relative_abundance
my_species,0.5,0.9,1.0,1.0,600,1.0
```

### Custom biophysical table

To adjust habitat quality scores per land cover class:

```
lucode,descript,nesting_cavity_availability_index,nesting_ground_availability_index,
       floral_resources_spring_index,floral_resources_summer_index
1,Tree cover,0.7,0.3,0.5,0.6
...
```

---

## Known Limitations

| Limitation | Detail |
|---|---|
| Species are European | Guild table uses European bee species — results in tropical regions are less accurate |
| No seasonality for tropics | Spring/summer seasons are temperate-zone concepts |
| Biophysical scores are global averages | A sunflower cropland and a wheat field score identically |
| Synchronous processing | Large fields (>10 km²) can take several minutes — no async queue yet |
| ESA data is 2021 | Land cover changes after 2021 are not reflected |

---

## Dependencies

| Package | Purpose |
|---|---|
| `natcap.invest` | InVEST Crop Pollination ecological model engine |
| `rasterio` | GeoTIFF reading and writing |
| `geopandas` | GeoJSON and vector file processing |
| `numpy` | Pixel-level array operations |
| `scipy` | Spatial filtering |
| `shapely` | Geometry operations |
| `boto3` | ESA WorldCover tile download from AWS S3 |
| `fastapi` | REST API framework |
| `uvicorn` | ASGI server |
| `pydantic` | Request/response validation |
