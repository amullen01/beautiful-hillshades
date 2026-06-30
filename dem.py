import os
import geopandas as gpd
import pystac_client
import planetary_computer
import rioxarray
from shapely.geometry import box

# 1. Initialize the Planetary Computer STAC Client
catalog = pystac_client.Client.open(
    "https://planetarycomputer.microsoft.com/api/stac/v1",
    modifier=planetary_computer.sign_inplace,
)

# 2. Load your ranch boundaries 
# (The Planetary Computer API expects a bounding box in WGS84 Lat/Long)
ranches = gpd.read_file("ranch_boundaries.gpkg")
ranches_wgs84 = ranches.to_crs(epsg=4326)

output_dir = "pc_10m_dems"
os.makedirs(output_dir, exist_ok=True)

print(f"Starting 10m DEM extraction from Planetary Computer for {len(ranches)} ranches...")

# 3. Process each ranch
for idx, row in ranches_wgs84.iterrows():
    ranch_name = str(row['Ranch_Name']).replace(" ", "_").strip()
    
    # Get the bounding box of the ranch geometry
    bbox = row['geometry'].bounds  # [minx, miny, maxx, maxy]
    
    print(f"[{idx + 1}/{len(ranches)}] Querying 10m data for: {row['Ranch_Name']}...")
    
    # Search specifically for the USGS 3DEP collection overlapping this ranch
    search = catalog.search(
        collections=["3dep-seamless"],
        bbox=bbox
    )
    items = search.item_collection()
    
    if not items:
        print(f"❌ No 3DEP data found for {row['Ranch_Name']}. Skipping...")
        continue
        
    # Grab the first matching item tile and extract the signed data asset URL
    item = items[0]
    signed_url = item.assets["data"].href
    
    try:
        # 4. Open the remote cloud asset and clip it immediately using the ranch geometry
        with rioxarray.open_rasterio(signed_url) as rds:
            # We clip directly using the row geometry (buffer optional but helpful)
            buffered_geom = row['geometry'].buffer(0.005) # adds a small ~500m buffer cushion
            
            clipped = rds.rio.clip([buffered_geom], crs="epsg:4326")
            
            # Save the isolated, compact 10m file locally
            output_file = os.path.join(output_dir, f"{ranch_name}_10m_dem.tif")
            clipped.rio.to_raster(output_file)
            
        print(f" Saved 10m DEM asset for {row['Ranch_Name']}")
        
    except Exception as e:
        print(f"❌ Error processing raster for {row['Ranch_Name']}: {e}")

print("\n Extraction complete! Your local folder contains individual 10m terrain models ready for hillshading.")