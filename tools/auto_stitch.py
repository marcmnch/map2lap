"""Propose Auto-Stitch (app/autostitch.py) on one installed track using the matching retained build's structure ends.

Writes a proposal report with Editor stitch descriptors. The installed track is only read; a build with the Auto-Stitch
option writes the same stitches into its kn5.
"""
import argparse
import json
from pathlib import Path
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "engine")]
from app import autostitch, settings, trackview
from track import objectlist


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="installed track folder name")
    parser.add_argument("build", type=Path, help="its retained build folder (out/tracks/<name>)")
    parser.add_argument("report", type=Path, help="JSON report to write")
    parser.add_argument("--changed-joins-only", action="store_true",
                        help="only groups with a measured fault near a structure end (the build also rebuilds clean joins)")
    args = parser.parse_args()
    ac = settings.ac_path()
    installed_model = Path(trackview.kn5_path(ac, args.name))
    path, scan, revision = trackview._scanned(ac, args.name)
    tiles = args.build / "tiles"
    route = np.asarray(json.loads((tiles / "anchor.json").read_bytes())["route"]) * [1., -1.]
    installed = np.loadtxt(installed_model.parent / "data/map2lap_route.txt", skiprows=1)
    if installed.shape != route.shape or not np.allclose(installed, route, atol=.006, rtol=0):
        raise ValueError("retained route differs from the installed route")
    then = time.perf_counter()
    stitches, report = autostitch.proposals(path, scan, tiles, all_joins=not args.changed_joins_only)
    if trackview.served(ac, args.name)[0] != path or objectlist.state_of(path) != revision:
        raise ValueError("installed track changed during inspection")
    args.report.write_text(json.dumps(dict(track=args.name, base=revision, all_joins=not args.changed_joins_only,
                                           results=report, stitches=stitches, seconds=time.perf_counter() - then),
                                      indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
