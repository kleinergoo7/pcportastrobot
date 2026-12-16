#!/usr/bin/env python3
"""Summarize ASTROHYBRID_STRUCT_STATS `[struct]` lines from a game log.

Structural counters are deterministic workload counts, unlike FPS on a shared machine.
Usage: Tools/linux/struct_stats.py LOG [--skip N]
"""

from __future__ import annotations

import argparse
import pathlib
import re
import statistics

PATTERN = re.compile(
    r"\[struct\] frame=(?P<frame>\d+) fps=(?P<fps>[\d.]+) "
    r"submits=(?P<submits>[\d.]+)/f passes=(?P<passes>[\d.]+)/f "
    r"barriers=(?P<barriers>[\d.]+)/f draws=(?P<draws>[\d.]+)/f "
    r"gpu_wait=(?P<wait>[\d.]+)ms/s evictions=(?P<evictions>[\d.]+)/s")

FIELDS = ("fps", "submits", "passes", "barriers", "draws", "wait", "evictions")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=pathlib.Path)
    parser.add_argument("--skip", type=int, default=0,
                        help="ignore the first N samples (warm-up)")
    args = parser.parse_args()

    samples = []
    for line in args.log.read_text(errors="replace").splitlines():
        match = PATTERN.search(line)
        if match:
            samples.append({name: float(match.group(name)) for name in FIELDS})
    samples = samples[args.skip:]
    if not samples:
        print("no [struct] samples; run with ASTROHYBRID_STRUCT_STATS=1")
        return 1

    print(f"{args.log}: {len(samples)} samples")
    print(f"{'metric':>12} {'mean':>9} {'median':>9} {'min':>9} {'max':>9}")
    for name in FIELDS:
        values = [sample[name] for sample in samples]
        print(f"{name:>12} {statistics.fmean(values):9.2f} "
              f"{statistics.median(values):9.2f} {min(values):9.2f} {max(values):9.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
