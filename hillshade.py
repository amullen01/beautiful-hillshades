import os
import numpy as np
import rasterio
from osgeo import gdal
from scipy.ndimage import gaussian_filter

def soft_light_blend(target, blend):
    """
    Applies the mathematical Pegtop Soft Light blending mode.
    Both input arrays must be floating points normalized between [0, 1].
    """
    return (1.0 - 2.0 * blend) * (target ** 2) + 2.0 * blend * target

def generate_ambient_hillshade(
    input_dem_path,
    output_hillshade_path,
    max_slope_degrees=45.0,
    slope_floor=0.15,
    slope_gamma=0.90,
    slope_blend_power=0.62,
    edge_strength=0.78,
):
    """
    Replicates the John Nelson Ambient Illumination / Multi-scale Terrain workflow.
    """
    temp_dir = "temp_scratch"
    os.makedirs(temp_dir, exist_ok=True)
    base_name = os.path.splitext(os.path.basename(input_dem_path))[0]
    
    # 1. Define paths for intermediate operations
    dem_blur10 = os.path.join(temp_dir, f"{base_name}_b10.tif")
    dem_blur20 = os.path.join(temp_dir, f"{base_name}_b20.tif")
    
    hs_orig = os.path.join(temp_dir, f"{base_name}_hs_org.tif")
    hs_blur10 = os.path.join(temp_dir, f"{base_name}_hs_b10.tif")
    hs_blur20 = os.path.join(temp_dir, f"{base_name}_hs_b20.tif")
    
    slope_orig = os.path.join(temp_dir, f"{base_name}_slp_org.tif")
    slope_blur10 = os.path.join(temp_dir, f"{base_name}_slp_b10.tif")
    slope_blur20 = os.path.join(temp_dir, f"{base_name}_slp_b20.tif")
    
    edge_hs = os.path.join(temp_dir, f"{base_name}_edge_hs.tif")

    # --- Step 1: Generate Multi-Scale Blurred DEMs ---
    with rasterio.open(input_dem_path) as src:
        dem_arr = src.read(1).astype(np.float32)
        meta = src.meta.copy()
        nodata = src.nodata
        
        # Safe-guard nodata regions (e.g. coastal or edge masks) from blurring bleed
        if nodata is not None:
            mask = (dem_arr == nodata)
            valid_mean = np.mean(dem_arr[~mask]) if np.any(~mask) else 0
            dem_arr[mask] = valid_mean
            
        # Execute pixel-radius blurs (Sigma roughly corresponds to pixel radius)
        blur10_arr = gaussian_filter(dem_arr, sigma=10)
        blur20_arr = gaussian_filter(dem_arr, sigma=20)
        
        if nodata is not None:
            blur10_arr[mask] = nodata
            blur20_arr[mask] = nodata

    # Write blurred elevation matrices back to temporary files
    for path, arr in [(dem_blur10, blur10_arr), (dem_blur20, blur20_arr)]:
        with rasterio.open(path, 'w', **meta) as dst:
            dst.write(arr, 1)

    # --- Step 2: Generate Base Hillshades & Slopes via GDAL Engine ---
    # Using the multidirectional (-combined) argument to eliminate stark black shadows
    gdal_opts = ["-combined", "-compute_edges"]
    gdal.DEMProcessing(hs_orig, input_dem_path, "hillshade", options=gdal_opts)
    gdal.DEMProcessing(hs_blur10, dem_blur10, "hillshade", options=gdal_opts)
    gdal.DEMProcessing(hs_blur20, dem_blur20, "hillshade", options=gdal_opts)
    
    # Calculate slopes
    gdal.DEMProcessing(slope_orig, input_dem_path, "slope")
    gdal.DEMProcessing(slope_blur10, dem_blur10, "slope")
    gdal.DEMProcessing(slope_blur20, dem_blur20, "slope")
    
    # --- Step 3: Hack a Vertical Edge Detection ---
    # Generating a hillshade directly ON TOP of the slope raster to get crisp ridges
    gdal.DEMProcessing(edge_hs, slope_orig, "hillshade")

    # --- Step 4: Stacking & Blending Mathematical Layer Stack ---
    def load_and_normalize(path):
        with rasterio.open(path) as r:
            return r.read(1).astype(np.float32) / 255.0

    def load_slope_inverted(path):
        with rasterio.open(path) as r:
            arr = r.read(1).astype(np.float32)
            t = np.clip(arr / max_slope_degrees, 0.0, 1.0)
            inv = 1.0 - t
            return slope_floor + (1.0 - slope_floor) * inv ** slope_gamma

    # Load normalized elements
    h_org = load_and_normalize(hs_orig)
    h_b10 = load_and_normalize(hs_blur10)
    h_b20 = load_and_normalize(hs_blur20)
    
    s_org_inv = load_slope_inverted(slope_orig)
    s_b10_inv = load_slope_inverted(slope_blur10)
    s_b20_inv = load_slope_inverted(slope_blur20)
    
    edge_inv = 1.0 - load_and_normalize(edge_hs)

    # A. Blend the 3 Hillshades using Soft Light (bottom up)
    hs_composite = h_b20
    hs_composite = soft_light_blend(hs_composite, h_b10)
    hs_composite = soft_light_blend(hs_composite, h_org)
    
    # B. Power-mean slope blend (between geometric mean and full multiply)
    slope_composite = np.power(s_org_inv * s_b10_inv * s_b20_inv, slope_blend_power)
    
    # C. Smash Hillshades and Slopes together (Multiply)
    terrain_base = hs_composite * slope_composite
    
    # D. Top Crust Layer: ridge edge detail
    edge_inv = 0.5 + edge_strength * (edge_inv - 0.5)
    final_composition = soft_light_blend(terrain_base, edge_inv)
    
    # Convert array back to crisp 8-bit digital numbers [0, 255]
    output_matrix = (np.clip(final_composition, 0.0, 1.0) * 255.0).astype(np.uint8)

    # --- Step 5: Save Out Final Composite Product ---
    with rasterio.open(input_dem_path) as src:
        out_meta = src.meta.copy()
        out_meta.update({
            "driver": "GTiff",
            "dtype": "uint8",
            "count": 1,
            "nodata": None  # Clean visualization layer
        })
        
    with rasterio.open(output_hillshade_path, "w", **out_meta) as dst:
        dst.write(output_matrix, 1)

    # Clean up temporary scratch layers
    for f in [dem_blur10, dem_blur20, hs_orig, hs_blur10, hs_blur20, slope_orig, slope_blur10, slope_blur20, edge_hs]:
        try: os.remove(f)
        except: pass

    print(f"✅ Generated Premium Ambient Hillshade at: {output_hillshade_path}")