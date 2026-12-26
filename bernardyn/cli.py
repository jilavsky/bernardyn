"""Command-line access to the public Bernardyn plot recipes."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from bernardyn import __version__
from bernardyn.api import (
    SERIES_PRESETS,
    PlotRequest,
    Presentation,
    ResultInput,
    ScatteringInput,
    create_plot,
    inspect_data,
    list_recipes,
)

__all__ = [
    "build_parser",
    "main",
]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bernardyn-plot", description="Create Bernardyn plot recipes"
    )
    parser.add_argument("--version", action="version", version=f"bernardyn-plot {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list-recipes", help="List supported plot recipes")
    inspect = commands.add_parser("inspect", help="Inspect available scattering/results selections")
    inspect.add_argument("path", type=Path)
    create = commands.add_parser("create", help="Create a package and optional image")
    create.add_argument("--recipe", required=True, choices=[item.id for item in list_recipes()])
    create.add_argument(
        "--input", action="append", type=Path, default=[], help="Source or result file"
    )
    create.add_argument(
        "--internal-path", action="append", default=[], help="Exact HDF5 scattering group"
    )
    create.add_argument("--package", type=Path, help="Output .bernardyn.h5 package")
    create.add_argument("--image", type=Path, help="Optional PNG, JPEG, TIFF, SVG or PDF output")
    create.add_argument("--csv", type=Path, help="Optional CSV of the displayed data")
    create.add_argument(
        "--q-unit",
        action="append",
        default=[],
        help="Q unit of text data that state none (1/A, 1/nm, ...): once for all "
        "inputs, or once per --input",
    )
    create.add_argument(
        "--error-percent",
        action="append",
        type=float,
        default=[],
        help="Uncertainty in %% of I where text data have none: once for all inputs, "
        "or once per --input",
    )
    create.add_argument("--title")
    create.add_argument("--width-px", type=int)
    create.add_argument("--height-px", type=int)
    create.add_argument("--dpi", type=int)
    create.add_argument("--parameter", action="append", default=[], metavar="NAME=VALUE")
    create.add_argument("--template", type=Path)
    create.add_argument(
        "--label", action="append", default=[], help="Legend text per scattering --input"
    )
    create.add_argument(
        "--series-preset",
        choices=SERIES_PRESETS,
        help="Series colouring, as Graph > Series presets",
    )
    create.add_argument("--no-legend", action="store_true", help="Hide the legend")
    create.add_argument(
        "--residual-panel",
        action="store_true",
        help="Residuals in a panel under the graph (data_fit recipes add them)",
    )
    create.add_argument("--x-range", type=float, nargs=2, metavar=("MIN", "MAX"))
    create.add_argument("--y-range", type=float, nargs=2, metavar=("MIN", "MAX"))
    create.add_argument("--overwrite", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "list-recipes":
            print(json.dumps([item.__dict__ for item in list_recipes()], indent=2))
            return 0
        if args.command == "inspect":
            print(json.dumps(inspect_data(args.path), indent=2))
            return 0
        request = _request_from_args(args)
        result = create_plot(request)
        print(
            json.dumps(
                {
                    "graph_id": result.graph.id,
                    "artifacts": [
                        item.__dict__ | {"path": str(item.path)} for item in result.artifacts
                    ],
                    "diagnostics": result.diagnostics.__dict__,
                },
                default=str,
                indent=2,
            )
        )
        return 0
    except Exception as exc:
        print(f"bernardyn-plot: {exc}", file=sys.stderr)
        return 2


def _per_input(values: list, count: int, option: str, default):
    """None given: the default; one: for every input; else one per input."""
    if not values:
        return [default] * count
    if len(values) == 1:
        return values * count
    if len(values) != count:
        raise ValueError(f"give {option} once, or once per --input ({count})")
    return list(values)


def _request_from_args(args: argparse.Namespace) -> PlotRequest:
    parameters = _parameters(args.parameter)
    recipe = next(item for item in list_recipes() if item.id == args.recipe)
    if recipe.result_analysis is not None:
        if not args.input:
            raise ValueError("saved-result recipes require at least one --input file")
        if args.label:
            raise ValueError("--label applies to scattering recipes only")
        results = tuple(ResultInput(path, recipe.result_analysis) for path in args.input)
        inputs = ()
        parameter_rows = ()
    else:
        if len(args.internal_path) > len(args.input):
            raise ValueError("provide no more --internal-path values than --input files")
        if len(args.label) > len(args.input):
            raise ValueError("provide no more --label values than --input files")
        q_units = _per_input(args.q_unit, len(args.input), "--q-unit", "1/A")
        percents = _per_input(args.error_percent, len(args.input), "--error-percent", 5.0)
        inputs = tuple(
            ScatteringInput(
                path,
                internal_path=args.internal_path[index]
                if index < len(args.internal_path)
                else None,
                label=args.label[index] if index < len(args.label) else None,
                q_unit=q_units[index],
                error_fraction=percents[index] / 100.0,
            )
            for index, path in enumerate(args.input)
        )
        results = ()
        if parameters and len(inputs) > 1:
            # View parameters (Dimensionless Kratky I0 and Rg) belong to one
            # sample; giving every file the same values is wrong (L23).
            raise ValueError(
                "--parameter values belong to one sample; give a single --input, or use "
                "the Python API's series_parameters (one row per input). Values stored "
                "with the data (pyIrena Guinier fits) are used without --parameter."
            )
        parameter_rows = (parameters,) if parameters else ()
    return PlotRequest(
        recipe_id=args.recipe,
        inputs=inputs,
        results=results,
        series_parameters=parameter_rows,
        presentation=Presentation(
            title=args.title,
            width_px=args.width_px,
            height_px=args.height_px,
            dpi=args.dpi,
            template_path=args.template,
            series_preset=args.series_preset,
            show_legend=False if args.no_legend else None,
            residual_panel=True if args.residual_panel else None,
            x_range=tuple(args.x_range) if args.x_range else None,
            y_range=tuple(args.y_range) if args.y_range else None,
        ),
        package_path=args.package,
        image_path=args.image,
        csv_path=args.csv,
        overwrite=args.overwrite,
    )


def _parameters(values: list[str]) -> dict[str, float]:
    result: dict[str, float] = {}
    for value in values:
        name, separator, number = value.partition("=")
        if not separator or not name:
            raise ValueError(f"invalid --parameter {value!r}; use NAME=VALUE")
        try:
            result[name] = float(number)
        except ValueError as exc:
            raise ValueError(f"invalid --parameter {value!r}; VALUE must be numeric") from exc
    return result


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
