"""
Multi-scale ambient hillshade renderer.

Replicates the John Nelson "Ambient Illumination" workflow:
  • Three hillshades at original, σ=10, and σ=20 Gaussian-blur scales
    are composited with soft-light blending (bottom-up).
  • Three inverted slope layers at the same scales are multiplied together
    to darken canyons / concavities.
  • The hillshade and slope composites are multiplied.
  • A ridge-detail layer (hillshade of the slope raster) is added via a
    final soft-light pass.

If a ROI vector file is provided the output is clipped to the **exact**
polygon boundary — not just a bounding box — using rasterio masking.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Optional

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.mask import mask as rio_mask
from scipy.ndimage import distance_transform_edt, gaussian_filter, median_filter
from shapely.geometry import mapping


# Default composite tuning (see README for guidance)
DEFAULT_SLOPE_FLOOR = 0.15
DEFAULT_SLOPE_GAMMA = 0.90
DEFAULT_SLOPE_BLEND_POWER = 0.62
DEFAULT_EDGE_STRENGTH = 0.78


# ── Blend modes ─────────────────────────────────────────────────────────────

def _soft_light(base: np.ndarray, blend: np.ndarray) -> np.ndarray:
    """Pegtop soft-light formula. Both arrays must be normalised to [0, 1]."""
    return (1.0 - 2.0 * blend) * (base ** 2) + 2.0 * blend * base


# ── DEM pre-processing ───────────────────────────────────────────────────────

def _build_nodata_mask(arr: np.ndarray, nodata: float | None) -> np.ndarray:
    """Return a boolean mask (True = invalid) for nodata/NaN/Inf pixels."""
    mask = ~np.isfinite(arr)
    if nodata is not None:
        mask |= np.isclose(arr, nodata, rtol=0, atol=1e-3)
    return mask


def _fill_nodata_nearest(arr: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """
    Fill invalid pixels using nearest-valid-pixel propagation.

    Much better than a global mean fill: propagates real elevation values so
    the blurred layers don't develop a sharp step at the nodata boundary,
    which would appear as a stripe in the hillshade.
    """
    if not mask.any():
        return arr
    _, indices = distance_transform_edt(mask, return_indices=True)
    filled = arr.copy()
    filled[mask] = arr[tuple(idx[mask] for idx in indices)]
    return filled


# ── Main function ────────────────────────────────────────────────────────────

def generate_hillshade(
    dem_path: str,
    output_path: str,
    roi_path: Optional[str] = None,
    max_slope_degrees: float = 45.0,
    presmooth_sigma: float = 1.5,
    slope_floor: float = DEFAULT_SLOPE_FLOOR,
    slope_gamma: float = DEFAULT_SLOPE_GAMMA,
    slope_blend_power: float = DEFAULT_SLOPE_BLEND_POWER,
    edge_strength: float = DEFAULT_EDGE_STRENGTH,
) -> str:
    """
    Generate a multi-scale ambient hillshade from a DEM GeoTIFF.

    Parameters
    ----------
    dem_path:
        Input DEM (ideally projected in metres for accurate slope calculations).
    output_path:
        Destination path for the output hillshade GeoTIFF (uint8).
    roi_path:
        Optional path to a vector file. When supplied the hillshade is clipped
        to the **exact** polygon boundary rather than the rectangular extent of
        the DEM.
    max_slope_degrees:
        Slope value (degrees) at which the inverted slope layer reaches its
        minimum brightness. Steeper terrain looks darker; 45° is a sensible default.
    presmooth_sigma:
        Gaussian σ (in pixels) applied to the raw DEM before GDAL hillshade/slope
        processing. Eliminates fine diagonal LiDAR flight-line artifacts without
        softening real terrain features. Default 1.5 ≈ 15 m at 10 m resolution.
        Increase (e.g. 2.5) if stripes persist; decrease (0.5) for maximum sharpness.
    slope_floor:
        Minimum brightness (0–1) applied on the steepest slopes. Prevents cliffs
        from clipping to pure black. Lower values increase contrast on steep terrain.
    slope_gamma:
        Exponent applied to the inverted slope ramp (0–1). Values below 1.0 soften
        steep-slope darkening; 1.0 is linear.
    slope_blend_power:
        Exponent on the product of the three multi-scale slope layers. ``0.33``
        is the geometric mean (mildest), ``1.0`` is full multiply (strongest canyon
        darkening). Default ``0.62`` balances relief and cliff saturation.
    edge_strength:
        Strength of the ridge-detail edge layer (0–1). ``1.0`` applies the full
        soft-light edge pass; ``0.0`` disables it. Default ``0.78``.

    Returns
    -------
    str
        Absolute path to the saved hillshade GeoTIFF.
    """
    tmpdir = tempfile.mkdtemp(prefix="hillshade_scratch_")
    base = Path(dem_path).stem

    # Intermediate file paths (all in tmpdir)
    dem_b10   = os.path.join(tmpdir, f"{base}_b10.tif")
    dem_b20   = os.path.join(tmpdir, f"{base}_b20.tif")
    hs_orig   = os.path.join(tmpdir, f"{base}_hs.tif")
    hs_b10    = os.path.join(tmpdir, f"{base}_hs_b10.tif")
    hs_b20    = os.path.join(tmpdir, f"{base}_hs_b20.tif")
    slp_orig  = os.path.join(tmpdir, f"{base}_slp.tif")
    slp_b10   = os.path.join(tmpdir, f"{base}_slp_b10.tif")
    slp_b20   = os.path.join(tmpdir, f"{base}_slp_b20.tif")
    edge_hs   = os.path.join(tmpdir, f"{base}_edge.tif")
    tmp_out   = os.path.join(tmpdir, f"{base}_hillshade.tif")

    try:
        # ── Step 1: Multi-scale Gaussian-blurred DEMs ─────────────────────────
        print("  Building multi-scale blurred DEMs...")
        with rasterio.open(dem_path) as src:
            dem_arr = src.read(1).astype(np.float32)
            meta    = src.meta.copy()
            nodata  = src.nodata

        # Record where nodata lives so we can restore it in the output
        nd_mask = _build_nodata_mask(dem_arr, nodata)

        # Fill nodata using nearest valid pixel rather than a flat mean.
        # A flat mean creates a sharp step at the mask boundary that shows
        # as a horizontal/vertical stripe after blurring.
        dem_filled = _fill_nodata_nearest(dem_arr, nd_mask)

        # 3×3 median filter removes isolated bad pixels and WCS chunk-seam spikes.
        dem_filled = median_filter(dem_filled, size=3).astype(np.float32)

        # Pre-smooth before GDAL sees the data — kills fine diagonal flight-line
        # artifacts that GDAL's finite-difference kernels would amplify.
        dem_filled = gaussian_filter(dem_filled, sigma=presmooth_sigma).astype(np.float32)

        b10 = gaussian_filter(dem_filled, sigma=10)
        b20 = gaussian_filter(dem_filled, sigma=20)

        # Restore nodata mask in blurred layers (used by GDAL for edge handling)
        nd_val = nodata if nodata is not None else -9999.0
        if nd_mask.any():
            dem_filled = np.where(nd_mask, nd_val, dem_filled)
            b10        = np.where(nd_mask, nd_val, b10)
            b20        = np.where(nd_mask, nd_val, b20)

        # Write the filled/smoothed raw DEM for GDAL (replaces dem_path for hs_orig)
        dem_filled_path = os.path.join(tmpdir, f"{base}_filled.tif")
        filled_meta = meta.copy()
        filled_meta.update(nodata=nd_val)
        for path, arr in [
            (dem_filled_path, dem_filled),
            (dem_b10, b10),
            (dem_b20, b20),
        ]:
            with rasterio.open(path, "w", **filled_meta) as dst:
                dst.write(arr, 1)

        # ── Step 2: Hillshades and slopes via GDAL ────────────────────────────
        print("  Running GDAL DEMProcessing (hillshades + slopes)...")
        try:
            from osgeo import gdal  # noqa: PLC0415
        except ImportError as exc:
            raise ImportError(
                "GDAL Python bindings are required for hillshade generation.\n"
                "Install with:  conda install -c conda-forge gdal\n"
                "           or: pip install GDAL==$(gdal-config --version)"
            ) from exc

        hs_opts  = ["-combined", "-compute_edges"]
        gdal.DEMProcessing(hs_orig,  dem_filled_path, "hillshade", options=hs_opts)
        gdal.DEMProcessing(hs_b10,   dem_b10,         "hillshade", options=hs_opts)
        gdal.DEMProcessing(hs_b20,   dem_b20,         "hillshade", options=hs_opts)

        gdal.DEMProcessing(slp_orig, dem_filled_path, "slope")
        gdal.DEMProcessing(slp_b10,  dem_b10,         "slope")
        gdal.DEMProcessing(slp_b20,  dem_b20,         "slope")

        # Hillshade of the slope raster → exaggerates ridgelines and edges
        gdal.DEMProcessing(edge_hs,  slp_orig, "hillshade")

        # ── Step 3: Load and normalise layers ─────────────────────────────────
        def _load_hs(p: str) -> np.ndarray:
            with rasterio.open(p) as r:
                return r.read(1).astype(np.float32) / 255.0

        def _load_slope_inv(p: str) -> np.ndarray:
            with rasterio.open(p) as r:
                arr = r.read(1).astype(np.float32)
            t = np.clip(arr / max_slope_degrees, 0.0, 1.0)
            inv = 1.0 - t
            return slope_floor + (1.0 - slope_floor) * inv ** slope_gamma

        h0,  h10, h20 = _load_hs(hs_orig), _load_hs(hs_b10), _load_hs(hs_b20)
        s0, s10, s20  = (
            _load_slope_inv(slp_orig),
            _load_slope_inv(slp_b10),
            _load_slope_inv(slp_b20),
        )
        edge = 1.0 - _load_hs(edge_hs)

        # ── Step 4: Composite ─────────────────────────────────────────────────
        print("  Compositing layers...")
        hs_composite = _soft_light(_soft_light(h20, h10), h0)
        slope_composite = np.power(s0 * s10 * s20, slope_blend_power)
        terrain = hs_composite * slope_composite
        edge = 0.5 + edge_strength * (edge - 0.5)
        final = _soft_light(terrain, edge)

        output_arr = (np.clip(final, 0.0, 1.0) * 255).astype(np.uint8)

        # ── Step 5: Write unclipped hillshade ─────────────────────────────────
        with rasterio.open(dem_filled_path) as src:
            out_meta = src.meta.copy()

        out_meta.update(driver="GTiff", dtype="uint8", count=1, nodata=0)

        with rasterio.open(tmp_out, "w", **out_meta) as dst:
            dst.write(output_arr, 1)

        # ── Step 6: Clip to exact ROI polygon ─────────────────────────────────
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)

        if roi_path is not None:
            print("  Clipping to ROI polygon...")
            roi = gpd.read_file(roi_path)
            with rasterio.open(tmp_out) as src:
                roi_reproj = roi.to_crs(src.crs)

            try:
                union_geom = roi_reproj.union_all()     # geopandas >= 0.14
            except AttributeError:
                union_geom = roi_reproj.unary_union     # geopandas < 0.14

            with rasterio.open(tmp_out) as src:
                clipped, clip_transform = rio_mask(
                    src,
                    [mapping(union_geom)],
                    crop=True,
                    nodata=0,
                    all_touched=False,
                )
                clip_meta = src.meta.copy()

            clip_meta.update(
                height=clipped.shape[1],
                width=clipped.shape[2],
                transform=clip_transform,
                nodata=0,
            )

            with rasterio.open(output_path, "w", **clip_meta) as dst:
                dst.write(clipped)
        else:
            shutil.copy2(tmp_out, output_path)

    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    print(f"  Hillshade saved → {Path(output_path).resolve()}")
    return str(Path(output_path).resolve())
