"""Command-line interface for beautiful-hillshades."""

from __future__ import annotations

from pathlib import Path

import click

from .dem import download_dem
from .hillshade import generate_hillshade


@click.group()
@click.version_option()
def main() -> None:
    """Generate beautiful multi-scale ambient hillshades from any vector ROI.

    \b
    Typical usage
    -------------
      hillshade process my_region.geojson --output-dir ./outputs

    \b
    You can also run the two steps independently:
      hillshade download-dem my_region.shp dem.tif
      hillshade shade dem.tif hillshade.tif --roi my_region.shp
    """


# ── process ──────────────────────────────────────────────────────────────────

@main.command()
@click.argument("roi", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "-o", "--output-dir",
    default=".",
    show_default=True,
    type=click.Path(file_okay=False),
    help="Directory to write outputs into.",
)
@click.option(
    "--buffer",
    default=500.0,
    show_default=True,
    metavar="METRES",
    help=(
        "Buffer (m) added around the ROI when downloading the DEM. "
        "The extra fringe prevents edge artefacts during hillshading and is "
        "removed before saving the final hillshade."
    ),
)
@click.option(
    "--collection",
    default="3dep-seamless",
    show_default=True,
    help="Planetary Computer STAC collection ID.",
)
@click.option(
    "--max-slope",
    default=45.0,
    show_default=True,
    metavar="DEGREES",
    help="Slope (°) mapped to fully black in the slope composite layer.",
)
@click.option(
    "--presmooth",
    default=1.5,
    show_default=True,
    metavar="SIGMA",
    help=(
        "Gaussian σ (pixels) applied to the DEM before hillshade processing. "
        "Removes fine diagonal LiDAR flight-line artifacts. "
        "Increase if stripes persist; decrease for maximum sharpness."
    ),
)
@click.option(
    "--keep-dem",
    is_flag=True,
    default=False,
    help="Retain the intermediate DEM file after hillshade generation.",
)
def process(
    roi: str,
    output_dir: str,
    buffer: float,
    collection: str,
    max_slope: float,
    presmooth: float,
    keep_dem: bool,
) -> None:
    """Download a DEM and render a hillshade for the given ROI.

    ROI can be any vector format supported by GeoPandas/Fiona:
    GeoJSON, Shapefile, GeoPackage, FlatGeobuf, etc.
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    stem = Path(roi).stem
    dem_path       = out / f"{stem}_dem.tif"
    hillshade_path = out / f"{stem}_hillshade.tif"

    click.echo(f"\n[1/2] Downloading DEM for '{Path(roi).name}'…")
    download_dem(roi, str(dem_path), collection=collection, buffer_m=buffer)

    click.echo(f"\n[2/2] Generating hillshade…")
    generate_hillshade(
        str(dem_path),
        str(hillshade_path),
        roi_path=roi,
        max_slope_degrees=max_slope,
        presmooth_sigma=presmooth,
    )

    if not keep_dem:
        dem_path.unlink(missing_ok=True)
        click.echo("  (Intermediate DEM removed — use --keep-dem to retain it)")

    click.echo(f"\nDone!  →  {hillshade_path.resolve()}\n")


# ── download-dem ──────────────────────────────────────────────────────────────

@main.command("download-dem")
@click.argument("roi",    type=click.Path(exists=True, dir_okay=False))
@click.argument("output", type=click.Path(dir_okay=False))
@click.option(
    "--buffer",
    default=500.0,
    show_default=True,
    metavar="METRES",
    help="Buffer (m) added around the ROI.",
)
@click.option(
    "--collection",
    default="3dep-seamless",
    show_default=True,
    help="Planetary Computer STAC collection ID.",
)
def download_dem_cmd(roi: str, output: str, buffer: float, collection: str) -> None:
    """Download a DEM for ROI and save to OUTPUT (GeoTIFF).

    Useful when you want the raw DEM for other purposes, or when you want to
    run hillshade generation separately.
    """
    click.echo(f"\nDownloading DEM for '{Path(roi).name}'…")
    download_dem(roi, output, collection=collection, buffer_m=buffer)
    click.echo("Done.\n")


# ── shade ─────────────────────────────────────────────────────────────────────

@main.command("shade")
@click.argument("dem",    type=click.Path(exists=True, dir_okay=False))
@click.argument("output", type=click.Path(dir_okay=False))
@click.option(
    "--roi",
    default=None,
    type=click.Path(exists=True, dir_okay=False),
    help=(
        "Vector file used to clip the hillshade to an exact polygon boundary. "
        "If omitted the output covers the full DEM extent."
    ),
)
@click.option(
    "--max-slope",
    default=45.0,
    show_default=True,
    metavar="DEGREES",
    help="Slope (°) mapped to fully black in the slope composite layer.",
)
@click.option(
    "--presmooth",
    default=1.5,
    show_default=True,
    metavar="SIGMA",
    help="Gaussian σ (pixels) applied to the DEM before hillshade processing.",
)
def shade_cmd(dem: str, output: str, roi: str | None, max_slope: float, presmooth: float) -> None:
    """Generate a hillshade from an existing DEM file.

    Optionally clip the result to an exact ROI polygon with --roi.
    """
    click.echo("\nGenerating hillshade…")
    generate_hillshade(
        dem, output, roi_path=roi, max_slope_degrees=max_slope, presmooth_sigma=presmooth
    )
    click.echo("Done.\n")
