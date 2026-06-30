"""
DEM download for a region of interest.

Primary source:  Microsoft Planetary Computer (USGS 3DEP Seamless via STAC).
Fallback source: USGS 3DEP WCS via py3dep (direct, no Planetary Computer).

If the Planetary Computer STAC API is unavailable (5xx / timeout) the download
automatically retries up to _PC_RETRY_ATTEMPTS times then switches to py3dep.
"""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.mask import mask as rio_mask
from rasterio.merge import merge as rio_merge
from rasterio.warp import Resampling, calculate_default_transform, reproject
from shapely.geometry import mapping

STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"

_PC_RETRY_ATTEMPTS = 3      # attempts before giving up on Planetary Computer
_PC_RETRY_BACKOFF  = 3.0    # seconds (doubles each attempt)


# ── helpers ──────────────────────────────────────────────────────────────────

def _union(gdf: gpd.GeoDataFrame):
    """Dissolve to a single geometry — works with geopandas ≥ 0.9."""
    try:
        return gdf.union_all()      # geopandas >= 0.14
    except AttributeError:
        return gdf.unary_union      # geopandas < 0.14


# ── Planetary Computer path ───────────────────────────────────────────────────

def _fetch_via_planetary_computer(
    bbox: tuple[float, float, float, float],
    collection: str,
) -> list[str]:
    """
    Search the Planetary Computer STAC and download overlapping tiles.

    Returns a list of temp GeoTIFF file paths (caller must delete).
    Raises on persistent failure so the caller can fall back to py3dep.
    """
    import planetary_computer
    import pystac_client
    from pystac_client.exceptions import APIError

    def _open():
        return pystac_client.Client.open(
            STAC_URL, modifier=planetary_computer.sign_inplace
        )

    catalog = _open()
    delay   = _PC_RETRY_BACKOFF

    for attempt in range(1, _PC_RETRY_ATTEMPTS + 1):
        try:
            search = catalog.search(collections=[collection], bbox=bbox)
            items  = list(search.items())
            break
        except (APIError, Exception) as exc:
            if attempt == _PC_RETRY_ATTEMPTS:
                raise
            print(
                f"  [PC] API error (attempt {attempt}/{_PC_RETRY_ATTEMPTS}): "
                f"{str(exc)[:120]}\n  Retrying in {delay:.0f}s…"
            )
            time.sleep(delay)
            delay   *= 2
            catalog  = _open()

    if not items:
        raise ValueError(f"No '{collection}' items found for bbox {bbox}.")

    import rioxarray  # noqa: PLC0415

    print(f"  [PC] Found {len(items)} tile(s). Downloading…")
    minx, miny, maxx, maxy = bbox
    temp_paths: list[str] = []

    for i, item in enumerate(items, 1):
        print(f"    Tile {i}/{len(items)}: {item.id}")
        signed_url = item.assets["data"].href

        with rioxarray.open_rasterio(signed_url, masked=True) as rds:
            clipped = rds.rio.clip_box(
                minx=minx, miny=miny, maxx=maxx, maxy=maxy, crs="EPSG:4326"
            )
            tmp = tempfile.NamedTemporaryFile(suffix=".tif", delete=False)
            tmp.close()
            clipped.rio.to_raster(tmp.name)
            temp_paths.append(tmp.name)

    return temp_paths


# ── py3dep fallback path ──────────────────────────────────────────────────────

def _fetch_via_py3dep(
    buffered_geom_wgs84,
    resolution_m: int = 10,
) -> list[str]:
    """
    Download DEM from USGS 3DEP WCS using py3dep (no Planetary Computer).

    Returns a single-element list containing the temp GeoTIFF path.
    """
    try:
        import py3dep
    except ImportError as exc:
        raise ImportError(
            "py3dep is needed as a fallback when Planetary Computer is unavailable.\n"
            "Install with:  pip install py3dep\n"
            "           or: conda install -c conda-forge py3dep"
        ) from exc

    print(f"  [py3dep] Downloading from USGS 3DEP WCS at {resolution_m} m resolution…")

    # Signature: get_dem(geometry, resolution: int, crs=4326)
    dem = py3dep.get_dem(buffered_geom_wgs84, int(resolution_m), crs=4326)

    tmp = tempfile.NamedTemporaryFile(suffix="_py3dep.tif", delete=False)
    tmp.close()
    dem.rio.to_raster(tmp.name)
    return [tmp.name]


# ── shared post-processing ────────────────────────────────────────────────────

def _merge_temp_files(temp_paths: list[str]) -> tuple:
    """Open, merge (if needed), and close temp raster files. Returns (array, transform, meta)."""
    sources = [rasterio.open(p) for p in temp_paths]
    try:
        if len(sources) == 1:
            data      = sources[0].read()
            transform = sources[0].transform
            meta      = sources[0].meta.copy()
        else:
            data, transform = rio_merge(sources)
            meta = sources[0].meta.copy()
            meta.update(
                height=data.shape[1],
                width=data.shape[2],
                transform=transform,
            )
    finally:
        for s in sources:
            s.close()
    return data, transform, meta


def _reproject_to_utm(
    data: np.ndarray,
    src_transform,
    src_meta: dict,
    utm_crs,
    nodata: float,
) -> str:
    """Reproject a raster array to *utm_crs* and write to a temp file. Returns path."""
    src_crs = src_meta["crs"]
    h, w    = src_meta["height"], src_meta["width"]
    t       = src_transform
    left, top   = t.c, t.f
    right        = left + w * t.a
    bottom       = top  + h * t.e   # t.e is negative

    dst_transform, dst_w, dst_h = calculate_default_transform(
        src_crs, utm_crs, w, h,
        left=left, bottom=bottom, right=right, top=top,
    )

    utm_meta = src_meta.copy()
    utm_meta.update(
        crs=utm_crs,
        transform=dst_transform,
        width=dst_w,
        height=dst_h,
        nodata=nodata,
        dtype="float32",
    )

    tmp = tempfile.NamedTemporaryFile(suffix="_utm.tif", delete=False)
    tmp.close()

    with rasterio.open(tmp.name, "w", **utm_meta) as dst:
        for band_i in range(1, src_meta["count"] + 1):
            reproject(
                source=data[band_i - 1].astype(np.float32),
                destination=rasterio.band(dst, band_i),
                src_transform=src_transform,
                src_crs=src_crs,
                dst_transform=dst_transform,
                dst_crs=utm_crs,
                resampling=Resampling.cubic,
                src_nodata=nodata,
                dst_nodata=nodata,
            )

    return tmp.name


# ── public API ────────────────────────────────────────────────────────────────

def download_dem(
    roi_path: str,
    output_path: str,
    collection: str = "3dep-seamless",
    buffer_m: float = 500.0,
    resolution_m: int = 10,
) -> str:
    """
    Download a DEM for a region of interest, reproject to UTM, and clip.

    Tries Planetary Computer first; automatically falls back to py3dep if
    the PC STAC API is unavailable.

    Parameters
    ----------
    roi_path:
        Any vector file readable by GeoPandas/Fiona
        (GeoJSON, Shapefile, GeoPackage, FlatGeobuf, …).
    output_path:
        Destination GeoTIFF path.
    collection:
        Planetary Computer STAC collection ID (ignored when using py3dep).
    buffer_m:
        Buffer in metres added around the ROI to prevent hillshade edge artefacts.
    resolution_m:
        Target resolution in metres (used by the py3dep fallback path).

    Returns
    -------
    str
        Absolute path to the saved DEM GeoTIFF.
    """
    # ── 1. Load ROI ───────────────────────────────────────────────────────────
    roi      = gpd.read_file(roi_path)
    roi_wgs84 = roi.to_crs(epsg=4326)

    utm_crs    = roi_wgs84.estimate_utm_crs()
    roi_utm    = roi.to_crs(utm_crs)
    union_utm  = _union(roi_utm)
    buffered_utm = union_utm.buffer(buffer_m)

    buffered_wgs84 = (
        gpd.GeoDataFrame(geometry=[buffered_utm], crs=utm_crs)
        .to_crs(epsg=4326)
        .iloc[0]
        .geometry
    )
    bbox = tuple(buffered_wgs84.bounds)   # (minx, miny, maxx, maxy)

    # ── 2. Download tiles (PC → py3dep fallback) ──────────────────────────────
    temp_paths: list[str] = []
    try:
        print("  Trying Planetary Computer…")
        temp_paths = _fetch_via_planetary_computer(bbox, collection)
    except Exception as pc_err:
        print(
            f"  Planetary Computer unavailable: {str(pc_err)[:120]}\n"
            f"  Falling back to USGS 3DEP via py3dep…"
        )
        temp_paths = _fetch_via_py3dep(buffered_wgs84, resolution_m=resolution_m)

    try:
        # ── 3. Merge tiles ────────────────────────────────────────────────────
        data, merged_transform, src_meta = _merge_temp_files(temp_paths)

        nodata: float = float(src_meta.get("nodata") or -9999.0)

        # ── 4. Reproject to UTM ───────────────────────────────────────────────
        # Skip if the source is already in the target UTM (py3dep may do this)
        src_crs = src_meta["crs"]
        if src_crs and str(src_crs).upper() == str(utm_crs).upper():
            tmp_utm_path = temp_paths[0]   # already correct CRS
        else:
            tmp_utm_path = _reproject_to_utm(
                data, merged_transform, src_meta, utm_crs, nodata
            )
            temp_paths.append(tmp_utm_path)

        # ── 5. Clip to buffered ROI polygon ───────────────────────────────────
        with rasterio.open(tmp_utm_path) as src:
            out_arr, out_transform = rio_mask(
                src,
                [mapping(buffered_utm)],
                crop=True,
                nodata=nodata,
            )
            out_meta = src.meta.copy()

        out_meta.update(
            height=out_arr.shape[1],
            width=out_arr.shape[2],
            transform=out_transform,
        )

        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        with rasterio.open(output_path, "w", **out_meta) as dst:
            dst.write(out_arr)

    finally:
        for p in temp_paths:
            try:
                os.remove(p)
            except OSError:
                pass

    print(f"  DEM saved → {Path(output_path).resolve()}")
    return str(Path(output_path).resolve())
