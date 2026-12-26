#!/usr/bin/env python3
"""Combine preview.jpg sheets into one horizontal review strip per texture.

Each strip shows whole tile, 1.2 m crop, and 0.35 m crop (original left, remaster right).

Usage:
    python3 world/look.py review.jpg bricks_kirpic_1 concrete_beton_floor
"""
import argparse
import os
import sys

import cv2
import numpy as np

WORLD_DIR = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.environ.get("METRO_WORLD_OUT", os.path.join(WORLD_DIR, "out"))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", help="Output JPEG path (e.g. review.jpg)")
    p.add_argument("names", nargs="+", help="Texture names from world/out/")
    p.add_argument("--height", type=int, default=400, help="Row height in pixels (default: 400)")
    args = p.parse_args()

    strips = []
    h = args.height
    for name in args.names:
        img = cv2.imread(os.path.join(OUT_DIR, name, "preview.jpg"))
        if img is None:
            print(f"missing preview: {name}", file=sys.stderr)
            continue
        rows = [img[i * 760 : (i + 1) * 760] for i in range(3)]
        strips.append(np.hstack([cv2.resize(r, (h * 2, h), interpolation=cv2.INTER_AREA) for r in rows]))

    if not strips:
        print("No previews found.", file=sys.stderr)
        return 1

    cv2.imwrite(args.output, np.vstack(strips), [cv2.IMWRITE_JPEG_QUALITY, 88])
    print(f"wrote {args.output} ({len(strips)} textures)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
