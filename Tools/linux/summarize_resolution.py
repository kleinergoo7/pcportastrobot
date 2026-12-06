#!/usr/bin/env python3
"""Summarize every resolution and the active upscaler from an AstroHybrid/Linux run log.

Reads the log written by:
  ASTROHYBRID_RESOLUTION_STATS=1  (temporal pass + present sizes, per 10 s)
  ASTROHYBRID_TARGET_LOG=1        (every created image >= 320x180)
  the video-out audit lines added to videoOut.cpp (init / buffer / status)
Prints a de-duplicated table so results are readable without seeing the screen.
"""
import re
import sys
from collections import Counter


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: summarize_resolution.py <run.log>", file=sys.stderr)
        return 2
    text = open(sys.argv[1], "r", errors="replace").read()

    videoout_init = re.findall(r"VIDEOOUT init: screen (\d+x\d+)", text)
    videoout_buf = re.findall(r"VIDEOOUT buffer: (\d+x\d+)", text)
    videoout_status = re.findall(r"VIDEOOUT status: resolution=(\d+) ctx=(\d+x\d+)", text)
    temporal = re.findall(
        r"temporal \[(\d+x\d+) -> (\d+x\d+), ([A-Za-z0-9 ]+?) \(requested ([A-Za-z0-9 ]+)\)", text)
    present = re.findall(
        r"video-out (\d+x\d+) -> picture (\d+x\d+) \(([^)]+)\); swapchain (\d+x\d+); drawable (\d+x\d+)", text)
    targets = re.findall(r"TARGET: (\d+x\d+) fmt=(\S+) depth=(\d)", text)
    window = re.findall(r"WindowCreate\(\): width = (\d+), height = (\d+)", text)

    print("== window / config ==")
    for w, h in sorted(set(window)):
        print(f"  requested window: {w}x{h}")
    for s in sorted(set(videoout_init)):
        print(f"  video-out init (screen): {s}")

    print("== guest video-out buffer (what the game asks sceVideoOut for) ==")
    for size, n in Counter(videoout_buf).most_common():
        print(f"  {size}  x{n}")
    for res, ctx in sorted(set(videoout_status)):
        print(f"  output status: resolution={res} ctx={ctx} (1=1080p, 2=4K)")

    print("== temporal upscale passes (input -> output, upscaler) ==")
    for (i, o, path, req), n in Counter((i, o, p.strip(), r.strip()) for i, o, p, r in temporal).most_common():
        print(f"  {i} -> {o}   upscaler={path} (requested {req})   x{n}")

    print("== presentation (video-out -> picture, swapchain, drawable) ==")
    for (vo, pic, blit, sc, dw), n in Counter(present).most_common():
        print(f"  {vo} -> {pic} ({blit}); swapchain {sc}; drawable {dw}   x{n}")

    print("== created images by size (TARGET_LOG) ==")
    for (size, fmt, depth), n in Counter(targets).most_common(20):
        kind = "depth" if depth != "0" else "color"
        print(f"  {size} {kind} {fmt}  x{n}")

    if not temporal:
        print("\n(no temporal pass recorded yet: the game did not reach the upscale stage)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
