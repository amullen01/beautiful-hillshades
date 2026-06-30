# beautiful-hillshades

Download a DEM for any vector region of interest and render a high-quality
multi-scale ambient hillshade, clipped to the exact polygon boundary.

The hillshade algorithm replicates the
[John Nelson Ambient Illumination](https://adventuresinmapping.com/2014/10/25/shadedrelief/) workflow:
three hillshades and three slope layers computed at progressively smoothed
scales (original, σ=10, σ=20) are composited with soft-light and multiply
blending for a richly detailed, shadow-free result.

**DEM source:** USGS 3DEP Seamless (10 m), fetched from
[Microsoft Planetary Computer](https://planetarycomputer.microsoft.com/) with
automatic fallback to the USGS 3DEP WCS via
[py3dep](https://github.com/hyriver/py3dep) if Planetary Computer is
unavailable.

---

## Installation

### 1. Create a conda environment (recommended)

```bash
conda create -n hillshades python=3.11
conda activate hillshades
```

### 2. Install GDAL

GDAL must be installed before the package because the Python bindings link
against the native libraries.

```bash
conda install -c conda-forge gdal
```

### 3. Install the package

```bash
git clone https://github.com/your-org/beautiful-hillshades.git
cd beautiful-hillshades
pip install -e .
```

---

## Quick start

```bash
# Download DEM + render hillshade for any vector file
hillshade process my_region.geojson --output-dir ./outputs
```

The output `my_region_hillshade.tif` is a uint8 GeoTIFF clipped to the
**exact** polygon boundary of your region of interest, not just the bounding
box.

---

## CLI reference

### `hillshade process` — one-shot pipeline

```
hillshade process ROI [OPTIONS]
```

Downloads the DEM, generates the hillshade, clips to the ROI, and (by
default) removes the intermediate DEM.

| Option | Default | Description |
|---|---|---|
| `-o / --output-dir` | `.` | Directory to write outputs |
| `--buffer METRES` | `500` | Buffer added around ROI before DEM download (prevents edge artefacts) |
| `--collection` | `3dep-seamless` | Planetary Computer STAC collection ID |
| `--max-slope DEGREES` | `45` | Slope value mapped to fully black in the slope composite |
| `--presmooth SIGMA` | `1.5` | Gaussian σ (pixels) applied to DEM before hillshade — increase to reduce LiDAR flight-line stripe artefacts |
| `--keep-dem` | off | Retain the intermediate DEM GeoTIFF |

### `hillshade download-dem` — DEM only

```
hillshade download-dem ROI OUTPUT [OPTIONS]
```

Downloads and saves the DEM without generating a hillshade.

| Option | Default | Description |
|---|---|---|
| `--buffer METRES` | `500` | Buffer around ROI |
| `--collection` | `3dep-seamless` | STAC collection ID |

### `hillshade shade` — hillshade from existing DEM

```
hillshade shade DEM OUTPUT [OPTIONS]
```

Generates a hillshade from a DEM you already have on disk.

| Option | Default | Description |
|---|---|---|
| `--roi PATH` | — | Vector file for exact-boundary clipping |
| `--max-slope DEGREES` | `45` | Slope darkening threshold |
| `--presmooth SIGMA` | `1.5` | Pre-smoothing strength |

---

## Python API

```python
from beautiful_hillshades import download_dem, generate_hillshade

# Download DEM (buffered, UTM-projected)
download_dem(
    "region.geojson",
    "region_dem.tif",
    buffer_m=500,
)

# Render hillshade clipped to exact polygon
generate_hillshade(
    "region_dem.tif",
    "region_hillshade.tif",
    roi_path="region.geojson",
    max_slope_degrees=45.0,
    presmooth_sigma=1.5,
)
```

---

## Accepted ROI formats

Any vector format supported by GeoPandas / Fiona:

- GeoJSON (`.geojson`, `.json`)
- Shapefile (`.shp`)
- GeoPackage (`.gpkg`)
- FlatGeobuf (`.fgb`)
- Any other OGR-readable format

Multiple features are dissolved into a single polygon before processing.

---

## How it works

```
ROI vector file
       │
       ▼
  Buffer + reproject to UTM
       │
       ▼
  STAC search (Planetary Computer)
       │  ← falls back to py3dep if PC unavailable
       ▼
  Download + merge tiles (COG window read)
       │
       ▼
  Reproject mosaic → UTM (cubic resampling)
       │
       ▼
  Clip to buffered ROI polygon
       │
       ▼
  ── Hillshade pipeline ──────────────────────────
  │  Nodata fill (nearest-pixel propagation)      │
  │  3×3 median filter (removes spike artefacts)  │
  │  Gaussian pre-smooth (flight-line destriping) │
  │                                               │
  │  GDAL DEMProcessing × 3 scales:               │
  │    original / σ=10 / σ=20 blurred DEM         │
  │    → hillshade (combined multidirectional)    │
  │    → slope                                    │
  │    → edge hillshade (hillshade of slope)      │
  │                                               │
  │  Soft-light blend: hs_20 → hs_10 → hs_orig   │
  │  Multiply blend:   slope_0 × slope_10 × slope_20  │
  │  Multiply:         hillshade × slope          │
  │  Soft-light:       terrain × edge             │
  ─────────────────────────────────────────────────
       │
       ▼
  Clip to exact ROI polygon (rasterio mask)
       │
       ▼
  uint8 GeoTIFF output
```

---

## Troubleshooting

**Planetary Computer 504 / timeout errors**

The PC STAC API is occasionally unavailable. The tool automatically retries
up to 3 times then falls back to py3dep. If you want to skip PC entirely,
the `shade` subcommand works on any DEM you already have locally.

**Diagonal stripe artefacts**

3DEP LiDAR data can contain faint flight-line seams that are invisible in
the raw DEM but amplified by slope/hillshade computation. Increase
`--presmooth` to suppress them:

```bash
hillshade process region.shp --presmooth 2.5
```

**GDAL not found**

```bash
conda install -c conda-forge gdal
```

**py3dep fallback slow**

py3dep downloads synchronously from the USGS WCS. Large regions (> ~100 km²)
may take a few minutes.

---

## Dependencies

| Package | Purpose |
|---|---|
| `gdal` (osgeo) | Hillshade and slope computation |
| `rasterio` | Raster I/O, masking, merging, reprojection |
| `rioxarray` | COG window reads from signed Planetary Computer URLs |
| `geopandas` | Vector file I/O, CRS management |
| `scipy` | Gaussian / median filters |
| `pystac-client` + `planetary-computer` | STAC search and asset signing |
| `py3dep` | USGS 3DEP WCS fallback |
| `click` | CLI |

---

## License

MIT
