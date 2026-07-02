"""Command-line interface for beautiful-hillshades."""

from __future__ import annotations

from pathlib import Path

import click

from .dem import download_dem
from .hillshade import (
    DEFAULT_EDGE_STRENGTH,
    DEFAULT_SLOPE_BLEND_POWER,
    DEFAULT_SLOPE_FLOOR,
    DEFAULT_SLOPE_GAMMA,
    generate_hillshade,
)


def _composite_options(f):
    """Shared hillshade composite tuning options for process and shade."""
    f = click.option(
        "--max-slope",
        default=45.0,
        show_default=True,
        metavar="DEGREES",
        help="Slope (°) at which inverted slope layers reach minimum brightness.",
    )(f)
    f = click.option(
        "--presmooth",
        default=1.5,
        show_default=True,
        metavar="SIGMA",
        help=(
            "Gaussian σ (pixels) applied to the DEM before hillshade processing. "
            "Removes fine diagonal LiDAR flight-line artifacts."
        ),
    )(f)
    f = click.option(
        "--slope-floor",
        default=DEFAULT_SLOPE_FLOOR,
        show_default=True,
        metavar="0-1",
        help="Minimum brightness on the steepest slopes (prevents pure-black cliffs).",
    )(f)
    f = click.option(
        "--slope-gamma",
        default=DEFAULT_SLOPE_GAMMA,
        show_default=True,
        help="Inverted-slope curve exponent; lower values soften steep-slope darkening.",
    )(f)
    f = click.option(
        "--slope-blend-power",
        default=DEFAULT_SLOPE_BLEND_POWER,
        show_default=True,
        help=(
            "Multi-scale slope blend exponent (0.33 = geometric mean, "
            "1.0 = full multiply)."
        ),
    )(f)
    f = click.option(
        "--edge-strength",
        default=DEFAULT_EDGE_STRENGTH,
        show_default=True,
        metavar="0-1",
        help="Ridge-detail edge layer strength (0 = off, 1 = full).",
    )(f)
    return f


def _run_generate_hillshade(
    dem: str,
    output: str,
    roi: str | None,
    max_slope: float,
    presmooth: float,
    slope_floor: float,
    slope_gamma: float,
    slope_blend_power: float,
    edge_strength: float,
) -> None:
    generate_hillshade(
        dem,
        output,
        roi_path=roi,
        max_slope_degrees=max_slope,
        presmooth_sigma=presmooth,
        slope_floor=slope_floor,
        slope_gamma=slope_gamma,
        slope_blend_power=slope_blend_power,
        edge_strength=edge_strength,
    )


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
    "--keep-dem",
    is_flag=True,
    default=False,
    help="Retain the intermediate DEM file after hillshade generation.",
)
@_composite_options
def process(
    roi: str,
    output_dir: str,
    buffer: float,
    collection: str,
    keep_dem: bool,
    max_slope: float,
    presmooth: float,
    slope_floor: float,
    slope_gamma: float,
    slope_blend_power: float,
    edge_strength: float,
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
    _run_generate_hillshade(
        str(dem_path),
        str(hillshade_path),
        roi,
        max_slope,
        presmooth,
        slope_floor,
        slope_gamma,
        slope_blend_power,
        edge_strength,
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
@_composite_options
def shade_cmd(
    dem: str,
    output: str,
    roi: str | None,
    max_slope: float,
    presmooth: float,
    slope_floor: float,
    slope_gamma: float,
    slope_blend_power: float,
    edge_strength: float,
) -> None:
    """Generate a hillshade from an existing DEM file.

    Optionally clip the result to an exact ROI polygon with --roi.
    """
    click.echo("\nGenerating hillshade…")
    _run_generate_hillshade(
        dem,
        output,
        roi,
        max_slope,
        presmooth,
        slope_floor,
        slope_gamma,
        slope_blend_power,
        edge_strength,
    )
    click.echo("Done.\n")
