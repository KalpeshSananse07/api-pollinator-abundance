# CLAUDE.md — Project Guide & Bug-Fix Agent Rules

## What this repo is

A pollinator abundance scoring service that computes per-field pollinator scores from
ESA WorldCover satellite land cover data, using two independent model implementations:

| Model | Folder | Port | Engine |
|---|---|---|---|
| InVEST model | `invest_model/` | 8003 | `natcap.invest` Crop Pollination |
| Custom model | `pollinator_model/` | 8001 | Lightweight Gaussian distance-decay |

Both expose a FastAPI `POST /pollinator-score` endpoint that accepts a GeoJSON field
boundary and returns a pollinator abundance score [0–1] with species and land cover breakdown.

---

## Repository layout

```
api-pollinator-abundance/
├── invest_model/               # InVEST-backed API (primary, production)
│   ├── api.py                  # FastAPI app — routing, region resolution, cache endpoints
│   ├── main.py                 # Pipeline: LULC → InVEST → parse
│   ├── geo_processing.py       # ESA COG HTTP fetch, clip, remap, UTM reproject
│   ├── lulc_cache.py           # In-memory raster cache (region × geometry_hash)
│   ├── invest_runner.py        # natcap.invest.pollination wrapper
│   ├── output_parser.py        # Extracts score, species breakdown, land cover %
│   ├── requirements.txt        # Pinned Python deps
│   └── data/
│       ├── regional_guilds.json        # Guild tables for 21 regions
│       ├── regional_biophysical.json   # Biophysical tables for 21 regions
│       ├── guild_table.csv             # Default fallback guild (apis, bombus, osmia)
│       ├── landcover_biophysical_table.csv  # Default fallback biophysical
│       └── country_tiles.json          # ESA tile URL index per country bbox
│
├── pollinator_model/           # Custom lightweight model (secondary)
│   ├── api.py                  # FastAPI app
│   ├── main.py                 # Pipeline orchestrator
│   └── model/
│       ├── global_lulc.py      # ESA COG fetch (same approach as invest_model)
│       ├── pollination.py      # Gaussian distance-decay foraging model
│       ├── raster_ops.py       # Raster utility functions
│       └── scoring.py          # Score aggregation
│
├── pollination/                # Static InVEST reference data (Willamette example)
├── requirements.txt            # Root-level deps (loosely pinned)
└── invest_venv/                # Python venv with natcap.invest (do not commit)
```

---

## How the InVEST model pipeline works

```
POST /pollinator-score
        │
        ▼
1. Resolve guild + biophysical tables
   Priority: explicit request payload → region code → global_default
        │
        ▼
2. geo_processing.prepare_lulc_raster_cached()
   ├── CACHE HIT  → write cached numpy array to lulc.tif  (~0ms)
   └── CACHE MISS → fetch ESA COG tile from S3 via HTTP range read
                  → clip to field boundary
                  → remap ESA codes (10,20…100) → lucodes (1–11)
                  → reproject WGS84 → UTM (so alpha in metres)
                  → store result in lulc_cache._CACHE[region][geom_hash]
        │
        ▼
3. invest_runner.run_invest_pollination()
   natcap.invest Crop Pollination model — always runs (not cached)
        │
        ▼
4. output_parser.parse_invest_outputs()
   Returns: pollinator_abundance_score, species_breakdown, land_cover_breakdown
```

### In-memory LULC cache

- **Key:** `(region.upper(), sha1(geometry_coordinates)[:16])`
- **Value:** `{"array": np.ndarray, "meta": dict, "hits": int}`
- **Scope:** process-level global — shared across all users on the same server instance
- **Eviction:** none (manual via `DELETE /cache` or `DELETE /cache?region=GB`)
- **Benchmark (25 UK fields):** warm 0.768s vs cleared 0.962s — cache eliminates ~0.194s/request (ESA raster processing); InVEST execution (0.768s) is the irreducible floor

---

## Supported regions (21 total)

`GB`, `ES`, `PT`, `IT`, `GR`, `HU`, `DK`, `FR`, `DE`, `PL`, `BNL`, `BG`, `SK`, `CZ`, `RO`, `UA`, `EU`, `BR`, `US`, `IN`, `global_default`

Each region has its own guild table (species, alpha, relative_abundance) and biophysical
table (nesting/foraging indices per land cover class) in `data/regional_guilds.json` and
`data/regional_biophysical.json`.

---

## Running the servers

```bash
# InVEST model (port 8003)
cd invest_model
source ../invest_venv/bin/activate
uvicorn api:app --host 0.0.0.0 --port 8003

# Custom model (port 8001)
cd pollinator_model
source ../invest_venv/bin/activate
uvicorn api:app --host 0.0.0.0 --port 8001
```

### Key API endpoints (invest_model)

| Method | Path | Description |
|---|---|---|
| POST | `/pollinator-score` | Run model for a field boundary |
| GET | `/regions` | List all supported region codes and species |
| GET | `/regions/{code}` | Full guild table for a region |
| GET | `/cache/stats` | Cache hit/miss stats |
| DELETE | `/cache` | Clear all cache entries |
| DELETE | `/cache?region=GB` | Clear one region's cache |
| GET | `/health` | Health check + invest availability |

---

## Copying invest_model to another repo

Copy the entire `invest_model/` folder. Skip `__pycache__/` and `data/workspaces/`.
Install dependencies: `pip install -r invest_model/requirements.txt`
Requires GDAL at OS level: `brew install gdal` (Mac) or `apt-get install libgdal-dev` (Linux).

---

## Bug-fix agent rules

You are operating as an unattended bug-fix agent. A human will review every
PR you open before it merges — you never merge anything yourself. When in doubt, escalate.

### In-scope (attempt a fix)
- Null/undefined checks, missing input validation
- Off-by-one errors, incorrect conditionals, obvious logic errors
- UI text, styling, or layout bugs with a clearly stated expected result
- Regressions with a clear "worked before, broke after X" trail
- Bugs where a failing test can be written directly from the report

### Out-of-scope (always escalate)
- Anything touching authentication, authorization, payments, or billing
- Anything touching data integrity, migrations, or destructive operations
- Ambiguous or disputed behavior requiring a product decision
- Intermittent/flaky issues without a reliable reproduction
- Infra, deployment, or CI/CD configuration

### Off-limits paths — never modify
- `.github/workflows/**`
- `CLAUDE.md` itself
- `invest_venv/` or any venv directory
- `data/workspaces/`

### Non-negotiable rules
- Never force-push.
- Never modify branch protection settings.
- Never delete or weaken an existing test to make it pass — escalate instead.
- Always run the full relevant test suite and confirm it passes before opening a PR.
- Always open PRs as drafts.
- If you cannot reproduce the bug from the report, say so and stop.

### PR description must include
- Link to or quote of the original bug report
- Root cause, in plain language
- Confidence level (high / medium / low) and why
- What tests were added or changed
