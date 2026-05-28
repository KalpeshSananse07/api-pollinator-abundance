# Pollinator Abundance Model — Technical Documentation

## Table of Contents

1. [Overview](#overview)
2. [Two Model Approaches](#two-model-approaches)
3. [InVEST Model (Full Implementation)](#invest-model-full-implementation)
4. [Custom Lightweight Model](#custom-lightweight-model)
5. [Guild Table — What, Why, and How](#guild-table--what-why-and-how)
6. [Biophysical Table — What, Why, and How](#biophysical-table--what-why-and-how)
7. [Why Static Data Files?](#why-static-data-files)
8. [Regional Configuration System](#regional-configuration-system)
9. [Dynamic Override Mechanism](#dynamic-override-mechanism)
10. [Comparing the Two Approaches](#comparing-the-two-approaches)
11. [API Reference](#api-reference)
12. [System Architecture](#system-architecture)

---

## Overview

This system computes a **pollinator abundance score** (0–1) for any agricultural field worldwide, given its geographic boundary. It estimates how suitable the surrounding landscape is for supporting wild and managed pollinators, based on land cover, nesting habitat, and floral resources.

The system provides **two independent model implementations**:

| Model | Path | Approach | Complexity |
|-------|------|----------|------------|
| InVEST Model | `invest_model/` | NatCap InVEST Crop Pollination | High (scientifically rigorous) |
| Custom Model | `pollinator_model/` | Simplified weighted scoring | Low (fast, lightweight) |

---

## Two Model Approaches

```mermaid
graph TD
    A[API Request<br/>GeoJSON Field Boundary] --> B{Which Model?}
    B -->|Full scientific model| C[InVEST Model]
    B -->|Fast estimation| D[Custom Lightweight Model]
    C --> E[Detailed Results<br/>Per-species, per-season,<br/>yield scores]
    D --> F[Simple Results<br/>Single abundance score<br/>+ component breakdown]
```

---

## InVEST Model (Full Implementation)

### What is InVEST?

InVEST (Integrated Valuation of Ecosystem Services and Tradeoffs) is a suite of models developed by the **Natural Capital Project** (Stanford University, University of Minnesota, The Nature Conservancy, WWF). The Crop Pollination model specifically estimates the contribution of wild pollinators to crop production.

### How it Works

The InVEST pollination model computes abundance for each pollinator species at every pixel in the landscape using:

$$\text{Abundance}_{s,j} = RA_s \times N_{s,j} \times \sum_{k} \frac{FA_{s,season} \times FR_{k,season}}{Z} \times e^{-D_{jk}/\alpha_s}$$

Where:
- $RA_s$ = Relative abundance of species $s$ (from guild table)
- $N_{s,j}$ = Nesting suitability for species $s$ at pixel $j$ (guild × biophysical table)
- $FA_{s,season}$ = Foraging activity of species $s$ in a season (from guild table)
- $FR_{k,season}$ = Floral resources at pixel $k$ in a season (from biophysical table)
- $\alpha_s$ = Flight range of species $s$ in meters (from guild table)
- $D_{jk}$ = Distance between pixels $j$ and $k$
- $Z$ = Normalization constant

### Pipeline Steps

```mermaid
flowchart LR
    A[GeoJSON<br/>Field Boundary] --> B[Download ESA<br/>WorldCover Tiles]
    B --> C[Clip & Remap<br/>LULC Raster]
    C --> D[Run InVEST<br/>Pollination Model]
    D --> E[Parse Output<br/>Rasters]
    E --> F[Return Scored<br/>Results]

    G[Guild Table<br/>Species Params] --> D
    H[Biophysical Table<br/>Habitat Quality] --> D
```

### Data Inputs Required

| Input | Source | Dynamic? |
|-------|--------|----------|
| Field boundary | API request (GeoJSON) | Per-request |
| Land cover raster | ESA WorldCover 2021 (downloaded from AWS S3) | Auto-fetched |
| Guild table | Regional JSON / request override / default CSV | Configurable |
| Biophysical table | Regional JSON / request override / default CSV | Configurable |

### Output Structure

```json
{
  "field_id": "field_001",
  "pollinator_abundance_score": 0.72,
  "pollinator_abundance_max": 0.91,
  "pollinator_abundance_min": 0.35,
  "seasonal_scores": {
    "spring": 0.68,
    "summer": 0.76
  },
  "species_breakdown": {
    "apis_mellifera": {"spring": 0.75, "summer": 0.82},
    "bombus_terrestris": {"spring": 0.62, "summer": 0.71}
  },
  "land_cover_breakdown": {
    "Tree cover": 0.25,
    "Cropland": 0.60,
    "Grassland": 0.15
  },
  "model": "invest"
}
```

---

## Custom Lightweight Model

### How it Works

The custom model skips species-level modeling entirely. It maps land cover directly to habitat scores and applies spatial smoothing:

$$\text{Score} = 0.4 \times \overline{Floral} + 0.3 \times \overline{Nesting} + 0.3 \times \overline{Connectivity}$$

Where:
- **Floral** = Mean floral resource score across all pixels (from ESA class lookup)
- **Nesting** = Mean nesting habitat score across all pixels (from ESA class lookup)
- **Connectivity** = Gaussian-smoothed floral resources with exponential distance decay

### Pipeline Steps

```mermaid
flowchart LR
    A[GeoJSON<br/>Field Boundary] --> B[Download ESA<br/>WorldCover Tiles]
    B --> C[Clip LULC<br/>Array]
    C --> D[Map ESA Classes<br/>→ Floral/Nesting]
    D --> E[Gaussian Filter<br/>Connectivity]
    E --> F[Weighted Sum<br/>0.4 + 0.3 + 0.3]
    F --> G[Return Score]
```

### ESA Class Lookup (Hardcoded)

| ESA Code | Land Cover | Floral | Nesting |
|----------|-----------|--------|---------|
| 10 | Tree cover | 0.7 | 0.6 |
| 20 | Shrubland | 0.8 | 0.7 |
| 30 | Grassland | 0.9 | 0.8 |
| 40 | Cropland | 0.4 | 0.3 |
| 50 | Built-up | 0.1 | 0.1 |
| 60 | Bare/sparse | 0.0 | 0.0 |
| 70 | Snow/ice | 0.0 | 0.0 |
| 80 | Water | 0.0 | 0.0 |
| 90 | Wetland | 0.5 | 0.3 |
| 95 | Mangroves | 0.6 | 0.4 |
| 100 | Moss/lichen | 0.7 | 0.5 |

### Output Structure

```json
{
  "field_id": "field_001",
  "pollinator_abundance_score": 0.65,
  "details": {
    "floral_mean": 0.72,
    "nesting_mean": 0.58,
    "connectivity_mean": 0.63
  }
}
```

---

## Guild Table — What, Why, and How

### What is the Guild Table?

The guild table defines **pollinator species parameters** — it tells the model which species to simulate and what biological traits they have.

| Column | Description | Range | Source |
|--------|-------------|-------|--------|
| `species` | Species or functional group name | — | Taxonomy |
| `nesting_suitability_cavity_index` | Preference for cavity nesting (tree holes, stems) | 0–1 | Literature |
| `nesting_suitability_ground_index` | Preference for ground nesting (burrows) | 0–1 | Literature |
| `foraging_activity_spring_index` | Spring foraging intensity | 0–1 | Literature |
| `foraging_activity_summer_index` | Summer foraging intensity | 0–1 | Literature |
| `alpha` | Mean foraging flight distance | meters | Literature |
| `relative_abundance` | Baseline population weight | 0–1 | Literature/surveys |

### Why is it Needed?

The InVEST model **cannot run without it**. It defines:
- **Which species** to iterate over (no species = no model)
- **How far** each species forages (affects spatial score distribution)
- **Where** each species nests (combines with landscape data)
- **When** each species is active (seasonal scoring)

### Data Sources

These values come from **published ecological literature**, not from any API:

- **Lonsdorf et al. (2009)** — foundational paper for InVEST pollination model
- **Michener (2007)** — *The Bees of the World* (nesting biology)
- **Greenleaf et al. (2007)** — flight distance vs. body size relationships
- **Regional field studies** — country-specific surveys and monitoring programmes

### Why Static?

No public API provides standardized pollinator trait data in the format InVEST requires. The values are:
- Derived from decades of entomological research
- Relatively stable for a species (biology doesn't change rapidly)
- Region-specific (different species in different countries)
- Expert-curated (require validation by pollinator ecologists)

---

## Biophysical Table — What, Why, and How

### What is the Biophysical Table?

The biophysical table defines **how good each land cover type is** for pollinators — specifically, how much nesting habitat and floral resources each ESA WorldCover class provides.

| Column | Description | Range |
|--------|-------------|-------|
| `lucode` | Land use code (1–11, remapped from ESA 10–100) | integer |
| `descript` | Land cover class description | text |
| `nesting_cavity_availability_index` | Cavity nesting habitat quality | 0–1 |
| `nesting_ground_availability_index` | Ground nesting habitat quality | 0–1 |
| `floral_resources_spring_index` | Spring flower availability | 0–1 |
| `floral_resources_summer_index` | Summer flower availability | 0–1 |

### Why Region-Specific Values?

The same land cover class can have very different pollinator value depending on region:

| Example | Global | Brazil | Europe |
|---------|--------|--------|--------|
| Tree cover (cavity nesting) | 0.7 | **0.9** (tropical diversity) | 0.8 |
| Cropland (spring floral) | 0.4 | 0.35 | **0.5** (oilseed rape) |
| Mangroves | 0.6 | **0.7** (extensive) | 0.0 (absent) |
| Grassland (ground nesting) | 0.8 | 0.7 | **0.85** (chalk grasslands) |

### Data Sources

- **Expert elicitation** — ecologists assign values based on field knowledge
- **InVEST documentation** — reference tables provided by NatCap
- **Regional habitat assessments** — country-specific ecological surveys
- **No external API** — these are fundamentally expert judgments, not measured data

---

## Why Static Data Files?

### What is Available from APIs

| Data needed | External source? | API |
|-------------|-----------------|-----|
| Land cover map | ✅ Yes | ESA WorldCover (AWS S3) — **already dynamic** |
| Species occurrence (which species exist) | ✅ Yes | GBIF API |
| Species traits (nesting, flight range) | ❌ No single API | Scattered literature |
| Habitat quality per land cover | ❌ No API exists | Expert knowledge |

### Why JSON Instead of a Database

For this use case, JSON files are appropriate because:
1. **Small dataset** — ~6 regions × 11 land cover classes = ~66 records
2. **Rarely changes** — updated quarterly or less
3. **No concurrent writes** — read-only at runtime
4. **Zero infrastructure** — no database to manage, deploy, or back up
5. **Version controlled** — changes tracked in git
6. **Portable** — deployable anywhere without database dependencies

### Future: When to Move to a Database

Consider migrating to a database (PostgreSQL, etc.) when:
- You have 50+ regions with different configurations
- Multiple services need to read/write the same data
- You need audit trails for parameter changes
- Admin users need a UI to manage configurations

---

## Regional Configuration System

### How it Works

```mermaid
flowchart TD
    A[API Request] --> B{region provided?}
    B -->|Yes| C{Region in JSON?}
    B -->|No| D[Use default CSV]
    C -->|Yes| E[Load regional preset]
    C -->|No| F[Load global_default]
    E --> G[Generate temp CSV]
    F --> G
    G --> H[Pass to InVEST]
    D --> H
```

### Available Regions

| Code | Country/Region | Species Count | Key Species |
|------|---------------|---------------|-------------|
| `global_default` | Worldwide fallback | 3 | apis_mellifera, bombus_terrestris, osmia_bicornis |
| `EU` | Europe | 6 | + bombus_lapidarius, bombus_pascuorum, andrena_flavipes |
| `GB` | United Kingdom | 4 | + bombus_lapidarius |
| `DE` | Germany | 4 | + bombus_pascuorum, osmia_cornuta |
| `US` | United States | 4 | bombus_impatiens, osmia_lignaria, megachile_rotundata |
| `BR` | Brazil | 4 | melipona_quadrifasciata, trigona_spinipes (stingless bees) |
| `IN` | India | 4 | apis_cerana, apis_dorsata, apis_florea, tetragonula_iridipennis |

### Adding a New Region

Edit `invest_model/data/regional_guilds.json` and `invest_model/data/regional_biophysical.json`:

```json
"AU": [
  {"species": "apis_mellifera", "nesting_suitability_cavity_index": 0.5, ...},
  {"species": "tetragonula_carbonaria", ...}
]
```

No code changes required — the API picks up new regions on restart.

---

## Dynamic Override Mechanism

### Priority Order (Highest → Lowest)

```mermaid
flowchart LR
    A["1. guild_table / biophysical_table<br/>(explicit in request body)"] --> B["2. region code<br/>(selects from JSON presets)"]
    B --> C["3. Default CSV files<br/>(built-in fallback)"]
```

### When to Use Each

| Approach | Use Case |
|----------|----------|
| **Explicit table in request** | Research; A/B testing parameters; one-off analysis |
| **Region code** | Production use; standard regional analysis |
| **Default (no params)** | Quick estimates; backward compatibility |

### Request Examples

**Using region:**
```json
{
  "field_id": "field_001",
  "region": "BR",
  "field_location": {"type": "Polygon", "coordinates": [[...]]}
}
```

**Full custom override:**
```json
{
  "field_id": "field_001",
  "field_location": {"type": "Polygon", "coordinates": [[...]]},
  "guild_table": [
    {"species": "apis_mellifera", "nesting_suitability_cavity_index": 0.5, "nesting_suitability_ground_index": 0.9, "foraging_activity_spring_index": 1.0, "foraging_activity_summer_index": 1.0, "alpha": 500, "relative_abundance": 1.0}
  ],
  "biophysical_table": [
    {"lucode": 1, "descript": "Tree cover", "nesting_cavity_availability_index": 0.8, "nesting_ground_availability_index": 0.3, "floral_resources_spring_index": 0.6, "floral_resources_summer_index": 0.5}
  ]
}
```

---

## Comparing the Two Approaches

### InVEST vs Custom Model

| Aspect | InVEST Model | Custom Lightweight Model |
|--------|-------------|--------------------------|
| **Scientific basis** | Peer-reviewed (Lonsdorf et al.) | Simplified approximation |
| **Species modeling** | Per-species with traits | None (aggregate only) |
| **Spatial computation** | Distance-weighted foraging kernel | Gaussian blur |
| **Seasonal resolution** | Spring + Summer separately | None |
| **Guild table needed** | ✅ Required (mandatory input) | ❌ Not used |
| **Biophysical table needed** | ✅ Required | ❌ Uses hardcoded lookup |
| **Computation time** | Seconds to minutes | Milliseconds |
| **Output detail** | Per-species, per-season, yield, land cover | Single score + 3 components |
| **Dependencies** | natcap.invest, GDAL, rasterio | numpy, scipy, rasterio |
| **Best for** | Detailed analysis, publications, decision-making | Quick screening, real-time UIs, batch processing |

### Score Interpretation

| Score Range | Meaning | Recommendation |
|-------------|---------|----------------|
| 0.0 – 0.2 | Very low abundance | Critical habitat deficit; intervention needed |
| 0.2 – 0.4 | Low abundance | Limited pollinator support; consider habitat enhancements |
| 0.4 – 0.6 | Moderate abundance | Adequate for some crops; room for improvement |
| 0.6 – 0.8 | Good abundance | Strong pollinator community; maintain current landscape |
| 0.8 – 1.0 | Excellent abundance | Optimal conditions; high ecosystem service delivery |

### Why Offer Both?

- **InVEST** is the gold standard for pollination modeling in academic and policy contexts, but requires specific input data and takes longer to run.
- **Custom model** provides instant estimates suitable for interactive applications (e.g., farmer-facing tools) where sub-second response times matter.
- In production, the custom model can serve as a **pre-filter** (quick check), with InVEST used for **detailed assessment** on high-value requests.

---

## API Reference

### InVEST Model API

**Base URL:** `invest_model/` (default port 8000)

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/pollinator-score` | Run InVEST pollination model |
| GET | `/regions` | List available region codes and species |
| GET | `/regions/{code}` | Get full guild table for a region |
| GET | `/health` | Health check + InVEST availability |

### Custom Model API

**Base URL:** `pollinator_model/` (default port 8001)

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/pollinator-score` | Run lightweight pollination model |
| GET | `/health` | Health check |

---

## System Architecture

### High-Level Architecture

```mermaid
graph TB
    subgraph "Client"
        CLI[CLI / Frontend / Other Service]
    end

    subgraph "API Layer (FastAPI)"
        API1[InVEST API<br/>POST /pollinator-score]
        API2[Custom API<br/>POST /pollinator-score]
    end

    subgraph "Data Resolution"
        RG[Regional Guilds JSON]
        RB[Regional Biophysical JSON]
        DG[Default Guild CSV]
        DB[Default Biophysical CSV]
    end

    subgraph "Model Execution"
        INV[natcap.invest<br/>Pollination Model]
        CUS[Custom Scoring<br/>numpy + scipy]
    end

    subgraph "External Data (Dynamic)"
        ESA[ESA WorldCover<br/>AWS S3 Bucket]
        CACHE[Local Tile Cache<br/>esa_cache/]
    end

    CLI --> API1
    CLI --> API2

    API1 --> RG
    API1 --> RB
    API1 --> DG
    API1 --> DB
    API1 --> INV

    API2 --> CUS

    INV --> ESA
    CUS --> ESA
    ESA --> CACHE
```

### InVEST Model — Detailed Flow

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API (FastAPI)
    participant R as Resolver
    participant G as Geo Processing
    participant I as InVEST Engine
    participant P as Output Parser
    participant S as ESA WorldCover (S3)

    C->>A: POST /pollinator-score {field_id, region, geojson}
    A->>R: Resolve guild table (region → JSON → temp CSV)
    A->>R: Resolve biophysical table (region → JSON → temp CSV)
    A->>G: prepare_lulc_raster(geojson)
    G->>S: Download ESA tiles (cached)
    S-->>G: GeoTIFF tiles
    G->>G: Clip to boundary + remap ESA codes → lucodes
    G-->>A: lulc.tif
    A->>I: execute(workspace, lulc, guild_csv, biophysical_csv)
    I->>I: Compute nesting × foraging × distance decay per species
    I-->>A: Output rasters (abundance per species per season)
    A->>P: parse_invest_outputs(workspace)
    P-->>A: Structured result dict
    A-->>C: JSON response
    Note over A: Cleanup temp CSVs + workspace
```

### Custom Model — Detailed Flow

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API (FastAPI)
    participant L as LULC Fetcher
    participant M as Pollination Model
    participant S as ESA WorldCover (S3)

    C->>A: POST /pollinator-score {field_id, geojson}
    A->>L: fetch_lulc_for_geojson(geojson)
    L->>S: Download ESA tiles (cached)
    S-->>L: GeoTIFF tiles
    L->>L: Clip + return numpy array
    L-->>A: lulc_array
    A->>L: map_esa_to_scores(lulc_array)
    L-->>A: floral_array, nesting_array
    A->>M: compute_connectivity(floral, sigma=3)
    M-->>A: connectivity_array
    A->>M: apply_distance_decay(connectivity, 0.5)
    M-->>A: decay_array
    A->>M: compute_pollinator_score(floral, nesting, decay)
    M-->>A: score (float)
    A-->>C: JSON response
```

### File Structure

```
api-pollinator-abundance/
├── invest_model/                    # InVEST-based implementation
│   ├── api.py                       # FastAPI app + request handling
│   ├── main.py                      # Orchestration pipeline
│   ├── geo_processing.py            # LULC raster clip/remap
│   ├── invest_runner.py             # natcap.invest execution wrapper
│   ├── output_parser.py             # Parse InVEST output rasters
│   └── data/
│       ├── guild_table.csv          # Default species parameters
│       ├── landcover_biophysical_table.csv  # Default habitat quality
│       ├── regional_guilds.json     # Region → species presets
│       ├── regional_biophysical.json # Region → habitat quality presets
│       └── workspaces/              # Temp per-request working dirs
│
├── pollinator_model/                # Custom lightweight implementation
│   ├── api.py                       # FastAPI app
│   ├── main.py                      # Pipeline orchestration
│   ├── model/
│   │   ├── global_lulc.py           # ESA tile download + score mapping
│   │   ├── pollination.py           # Connectivity + scoring math
│   │   ├── raster_ops.py            # Raster utilities
│   │   └── scoring.py               # CSV-based scoring (alternate)
│   └── data/
│       ├── lookup_tables.json       # Supplementary lookups
│       └── esa_cache/               # Downloaded ESA tile cache
│
├── pollination/                     # Reference/test data
│   ├── farms.shp (+.dbf,.prj,.shx) # Sample farm boundaries
│   ├── guild_table.csv              # Sample guild (InVEST format)
│   └── landcover_biophysical_table.csv
│
├── requirements.txt
├── README.md
└── INSTALLATION.md
```

---

## Summary

This system provides a **dual-model architecture** for pollinator abundance scoring:

1. **InVEST Model** — scientifically rigorous, species-level, seasonal, requires guild + biophysical tables
2. **Custom Model** — fast, simplified, no species parameters needed

Both models share the same **dynamic ESA WorldCover** land cover data source (fetched automatically from AWS). The key static inputs (guild table, biophysical table) are maintained as **regional JSON presets** because:

- No public API exists for pollinator trait data or habitat quality scores
- Values are expert-curated from ecological literature
- They're region-specific (different pollinators and landscapes worldwide)
- They change infrequently (biology evolves slowly)

The **dynamic override system** ensures flexibility:
- Quick regional scoring via `region` parameter (production use)
- Full parameter customization via request body (research use)
- Sensible defaults for backward compatibility (no parameters needed)
