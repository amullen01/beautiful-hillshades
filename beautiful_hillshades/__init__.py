"""
beautiful-hillshades
====================
Download a DEM for any vector region of interest and render a high-quality
multi-scale ambient hillshade, clipped to the exact polygon boundary.
"""

from .dem import download_dem
from .hillshade import (
    DEFAULT_EDGE_STRENGTH,
    DEFAULT_SLOPE_BLEND_POWER,
    DEFAULT_SLOPE_FLOOR,
    DEFAULT_SLOPE_GAMMA,
    generate_hillshade,
)

__all__ = [
    "download_dem",
    "generate_hillshade",
    "DEFAULT_SLOPE_FLOOR",
    "DEFAULT_SLOPE_GAMMA",
    "DEFAULT_SLOPE_BLEND_POWER",
    "DEFAULT_EDGE_STRENGTH",
]
__version__ = "0.1.0"
