#!/usr/bin/env python3
"""Stage 1 of the kingdom generator for one domain: what every cell contains, saved once.

    python generate_domain.py request.json [--verbose]

request.json: {"world_dir": ..., "out_dir": ..., "domain": {"id", "name", "map_regions"},
               "resources": [merged resource entries], "nations": {id: map_regions}, "params": {...}}

The data editor writes the request and runs this script in its own process (it needs numpy and scipy).
Prints the summary file's path. See kingdomgen/domain.py for the files written.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from kingdomgen.domain import generate  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("request")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    with open(args.request, encoding="utf-8") as f:
        request = json.load(f)
    generate(request, verbose=args.verbose)
    print(os.path.join(request["out_dir"], "summary.json"))


if __name__ == "__main__":
    main()
