"""Command line entry points for building, inspecting and comparing worlds."""

import argparse
import json
import sys
from pathlib import Path
from zipfile import BadZipFile

from .layout import CastleLayout
from .model import DEFAULT_MODEL, CastleModel, compare_worlds, extract_model, verify_world
from .regions import WorldReader
from .world import VERSIONS, generate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ambervoid", description="Generate square Amber Void worlds")
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("generate", help="write a complete Minecraft Java save")
    build.add_argument("output", type=Path, help="directory to create")
    build.add_argument("--minecraft", choices=VERSIONS, default="26.2")
    build.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    build.add_argument("--verify", action="store_true", help="read back and compare the saved blocks")
    build.add_argument("--size", type=int, help="side length in blocks on both X and Z")
    build.add_argument("--repeat", type=int, help="module count on each horizontal axis")
    build.add_argument("--width", type=int, help="legacy side length on X")
    build.add_argument("--depth", type=int, help="legacy side length on Z")
    build.add_argument("--height", type=int, help="size in blocks on Y, up to 384")
    build.add_argument("--repeat-x", type=int, help="legacy module count on X")
    build.add_argument("--repeat-z", type=int, help="legacy module count on Z")

    check = sub.add_parser("inspect", help="show the geometry and optionally check a saved world")
    check.add_argument("world", type=Path, nargs="?")
    check.add_argument("--model", type=Path, default=DEFAULT_MODEL)

    compare = sub.add_parser("compare", help="compare two worlds block-state by block-state")
    compare.add_argument("first", type=Path)
    compare.add_argument("second", type=Path)

    extract = sub.add_parser("extract-model", help="rebuild the templates from the original save")
    extract.add_argument("reference", type=Path)
    extract.add_argument("output", type=Path)

    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            layout = CastleLayout.from_options(
                width=args.width, depth=args.depth, height=args.height,
                repeat_x=args.repeat_x, repeat_z=args.repeat_z,
                size=args.size, repeat=args.repeat,
            )
            model = CastleModel.load(args.model)
            generate(args.output, model, args.minecraft, layout=layout)
            print(f"Save ready: {args.output}")
            print(f"Observation point: 0.5 {layout.spawn_y} 0.5")
            if args.verify:
                changed, digest = verify_world(args.output, model)
                print(json.dumps({"different_positions": changed, "sha256_u16": digest}, indent=2))
                return int(changed != 0)
        elif args.command == "inspect":
            model = CastleModel.load(args.model)
            result = model.summary()
            if args.world is not None:
                with WorldReader(args.world) as reader:
                    result = model.summary(reader.layout)
                changed, digest = verify_world(args.world, model)
                result.update(different_positions=changed, sha256_u16=digest)
            print(json.dumps(result, indent=2))
            return int(result.get("different_positions", 0) != 0)
        elif args.command == "compare":
            result = compare_worlds(args.first, args.second)
            print(json.dumps(result, indent=2))
            return int(result["different_positions"] != 0)
        elif args.command == "extract-model":
            if args.output.exists():
                raise FileExistsError(f"Destination already exists: {args.output}")
            model = extract_model(args.reference)
            model.save(args.output)
            print(json.dumps(model.summary(), indent=2))
    except (OSError, ValueError, KeyError, BadZipFile) as exc:
        print(f"ambervoid: {exc}", file=sys.stderr)
        return 1
    return 0
