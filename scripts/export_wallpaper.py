#!/usr/bin/env python3
"""Render a high-resolution PNG snapshot of the OpenSpace scene."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cairo

from core.telemetry import collect_snapshot, load_roster  # noqa: E402
from ui.openspace_scene import OpenSpaceScene  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("-o", "--output", default=str(Path.home() / ".config/hypr/wallpapers/openspace-preview.png"))
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--time", type=float, default=3.1)
    args = parser.parse_args()

    roster = load_roster()
    snap = collect_snapshot()
    if args.demo:
        snap["demo_mode"] = True

    scene = OpenSpaceScene(roster)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, scene.width, scene.height)
    cr = cairo.Context(surf)
    scene.render(cr, snap, args.time)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    surf.write_to_png(str(out))
    print(f"PNG exporté : {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
