# Installation Guide — API Pollinator Abundance

This guide covers installation on **macOS** and **Ubuntu/Debian Linux**.

---

## Table of Contents

1. [System Requirements](#1-system-requirements)
2. [Install GDAL](#2-install-gdal)
3. [Install Python 3.11](#3-install-python-311)
4. [Clone the Repository](#4-clone-the-repository)
5. [Create Virtual Environment](#5-create-virtual-environment)
6. [Install Python Dependencies](#6-install-python-dependencies)
7. [Apple Silicon Fix (macOS ARM only)](#7-apple-silicon-fix-macos-arm-only)
8. [Verify Installation](#8-verify-installation)
9. [Run the API](#9-run-the-api)
10. [Troubleshooting](#10-troubleshooting)

---

## 1. System Requirements

| Requirement | Version | Why |
|---|---|---|
| Python | **3.11 exactly** | `natcap.invest` C extensions do not compile on 3.12 or 3.13 |
| GDAL | 3.x | System-level geospatial library required by InVEST and rasterio |
| Git | any | To clone the repository |
| Disk space | ~2 GB | Python packages + ESA land cover tile cache |
| Internet | required | ESA WorldCover tiles downloaded on first request from AWS S3 |

---

## 2. Install GDAL

GDAL **must be installed at the OS level** before any Python packages. It provides the `gdal-config` binary used during the `natcap.invest` build.

### macOS

```bash
brew install gdal
```

### Ubuntu / Debian

```bash
sudo apt-get update
sudo apt-get install -y gdal-bin libgdal-dev
```

### Verify

```bash
gdal-config --version
```

Expected output: `3.x.x`

---

## 3. Install Python 3.11

### macOS

```bash
brew install python@3.11
```

Verify:

```bash
/opt/homebrew/bin/python3.11 --version
# Python 3.11.x
```

### Ubuntu / Debian

```bash
sudo apt-get install -y python3.11 python3.11-venv python3.11-dev
```

Verify:

```bash
python3.11 --version
# Python 3.11.x
```

> **Important:** Do NOT use Python 3.12 or 3.13 — `natcap.invest` will fail to install.

---

## 4. Clone the Repository

```bash
git clone https://github.com/KalpeshSananse07/api-pollinator-abundance.git
cd api-pollinator-abundance
```

---

## 5. Create Virtual Environment

Always use a virtual environment — never install into system Python.

### macOS

```bash
/opt/homebrew/bin/python3.11 -m venv .venv
source .venv/bin/activate
```

### Ubuntu / Debian

```bash
python3.11 -m venv .venv
source .venv/bin/activate
```

Verify the venv is active:

```bash
which python
# .../api-pollinator-abundance/.venv/bin/python

python --version
# Python 3.11.x
```

---

## 6. Install Python Dependencies

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

> This step takes **3–8 minutes** — `natcap.invest` and `pygeoprocessing` compile C extensions against your GDAL installation.

Expected final output:

```
Successfully installed natcap.invest-3.x.x pygeoprocessing-2.x.x ...
```

---

## 7. Apple Silicon Fix (macOS ARM only)

If you are on an **Apple Silicon Mac (M1/M2/M3/M4)** and see this error at runtime:

```
ImportError: Library not loaded: @rpath/libgdal.38.dylib
```

Run these two commands:

```bash
# Step 1 — create compatibility symlink
ln -sf /opt/homebrew/lib/libgdal.39.dylib /opt/homebrew/lib/libgdal.38.dylib

# Step 2 — rebuild pygeoprocessing from source against local GDAL
pip uninstall pygeoprocessing -y
pip install pygeoprocessing --no-binary pygeoprocessing
```

This happens because the pre-built `pygeoprocessing` wheel was compiled against GDAL 3.8 but Homebrew installs GDAL 3.13+.

---

## 8. Verify Installation

Run this to confirm all packages import correctly:

```bash
python -c "
from natcap.invest.pollination import pollination
import rasterio, geopandas, numpy, fastapi, boto3
import natcap.invest
print('natcap.invest :', natcap.invest.__version__)
print('rasterio      :', rasterio.__version__)
print('geopandas     :', geopandas.__version__)
print('numpy         :', numpy.__version__)
print('fastapi       :', fastapi.__version__)
print()
print('All dependencies OK — ready to run.')
"
```

Expected output:

```
natcap.invest : 3.19.0
rasterio      : 1.4.x
geopandas     : 1.x.x
numpy         : 2.x.x
fastapi       : 0.x.x

All dependencies OK — ready to run.
```

---

## 9. Run the API

### InVEST model (recommended — true pollinator abundance)

```bash
cd invest_model
uvicorn api:app --host 0.0.0.0 --port 8001 --reload
```

### Original habitat quality model

```bash
cd pollinator_model
uvicorn api:app --host 0.0.0.0 --port 8000 --reload
```

### Confirm the server is running

```bash
curl http://localhost:8001/health
```

Expected response:

```json
{
  "status": "ok",
  "invest_available": true
}
```

### Test with a real field (Portugal)

```bash
curl -X POST http://localhost:8001/pollinator-score \
  -H "Content-Type: application/json" \
  -d '{
    "field_id": "test-field-001",
    "geojson": {
      "type": "FeatureCollection",
      "features": [{
        "type": "Feature",
        "geometry": {
          "type": "Polygon",
          "coordinates": [[
            [-9.063461091, 39.55939176],
            [-9.063113844, 39.559384058],
            [-9.067456820, 39.557056762],
            [-9.067125907, 39.558335680],
            [-9.063461091, 39.55939176]
          ]]
        },
        "properties": {}
      }]
    }
  }'
```

On first run the ESA WorldCover tile for that region (~200 MB) will download automatically from AWS S3. Subsequent requests for the same area use the cached tile.

---

## 10. Troubleshooting

### `gdal-config: command not found`

GDAL is not installed or not on your PATH.

```bash
# macOS
brew install gdal
export PATH="/opt/homebrew/bin:$PATH"

# Linux
sudo apt-get install -y libgdal-dev
```

---

### `ERROR: Failed to build natcap.invest — gdal-config not found`

```bash
# macOS — ensure gdal-config is on PATH before pip install
export PATH="/opt/homebrew/bin:$PATH"
pip install -r requirements.txt
```

---

### `Library not loaded: libgdal.38.dylib` (macOS ARM)

See [Step 7](#7-apple-silicon-fix-macos-arm-only).

---

### `ModuleNotFoundError: No module named 'natcap'`

The virtual environment is not activated.

```bash
source .venv/bin/activate
```

---

### `pip: command not found` or `sudo pip`

Never use `sudo pip`. Always activate the virtual environment first:

```bash
source .venv/bin/activate
pip install -r requirements.txt
```

---

### Port already in use

```bash
# find what is using port 8001
lsof -i :8001

# kill it
kill <PID>
```

---

### ESA tile download fails / timeout

The ESA WorldCover tiles are hosted on public AWS S3. If the download times out:
- Check your internet connection
- Retry — the download resumes from cache on the next request
- The tile cache is at `pollinator_model/data/esa_cache/`
