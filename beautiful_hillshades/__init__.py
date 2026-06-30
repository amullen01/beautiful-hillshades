"""
beautiful-hillshades
====================
Download a DEM for any vector region of interest and render a high-quality
multi-scale ambient hillshade, clipped to the exact polygon boundary.
"""

from .dem import download_dem
from .hillshade import generate_hillshade

__all__ = ["download_dem", "generate_hillshade"]
__version__ = "0.1.0"
