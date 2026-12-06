#!/usr/bin/env python3
"""Apply the Astro Bot game patches and write the runtime variants.

The Windows launcher applies byte patches to the relinked AstroBot.exe and
ships one executable per combination. This does the same to the relinked Linux
ELF, so the launcher can select a variant instead of exposing dead switches.

Variants (only those whose patches matched are written):
  AstroBot                          base
  AstroBot-NonRT                    faster lighting (non-tiled renderer)
  AstroBot-Ultrawide                21:9 render aspect
  AstroBot-NonRT-Ultrawide
  AstroBot-NonRT-SoftAssert         soft command-buffer assert
  AstroBot-NonRT-Ultrawide-SoftAssert
  AstroBot-720p                     real 720p render (all DRS tiers rewritten)
  AstroBot-NonRT-720p               faster lighting + real 720p render
  AstroBot-504p                     real 504p render (all DRS tiers rewritten)
  AstroBot-NonRT-504p               faster lighting + real 504p render

Usage: patch_game.py --run Build/RunHybrid [--patches Source/game-patches]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

GENERATED_VARIANTS = (
    "AstroBot-NonRT",
    "AstroBot-Ultrawide",
    "AstroBot-NonRT-Ultrawide",
    "AstroBot-NonRT-SoftAssert",
    "AstroBot-NonRT-Ultrawide-SoftAssert",
    "AstroBot-720p",
    "AstroBot-NonRT-720p",
    "AstroBot-504p",
    "AstroBot-NonRT-504p",
)

# Real 720p render: rewrite every DRS tier's dimensions to 1280x720.
# 504p (896x504) is the same mechanism one step down: the largest 16:9 size
# below 720p that keeps the game's 64x8 block alignment (896/64=14, 504/8=63;
# exact 960x540 is not 8-aligned and is not offered).
# Ported from AstroHybrid.App RenderResolutionPatcher.InternalSizeSites (PR #231):
# the same 6 signatures, match counts and immediate slots, verified present in
# the Linux relinked ELF. 1280x720 satisfies the game's 64x8 block alignment.
# Rewriting all tiers (instead of the DRS index) means any tier the game picks
# renders at 720p; the temporal output/history stay under the game's control.
TIER720P_WIDTH = 1280
TIER720P_HEIGHT = 720
TIER504P_WIDTH = 896
TIER504P_HEIGHT = 504
# Upstream "Fixed 4K" (RenderResolutionPatcher.Fixed4KSites): pin the game's published
# render tier to 4, which keeps the 4K output/allocation and stops dynamic-resolution
# tier flapping (the 2432x1368/3328x1872 tiers). Combined with the 720p internal-size
# rewrite, the scene renders at 1280x720 and the temporal target stays a single 4K tier.
FIXED4K = (
    "fixed 4K output tier selection",
    "80B8D58A30000074108B80B093300039C80F846FFDFFFFEB0E8B83F023000039C8",
    "80B8D58A300000EB108B80B093300039C80F846FFDFFFFEB0EB8040000009039C8",
)
TIER720P_SITES = (
    # (name, signature hex, expected matches, width slots, height slots)
    ("return switch cases 0, 3 and 4",
     "C70780070000C70638040000C3C707000D0000C70650070000C3C707000F0000C70670080000C3",
     2, (2, 15, 28), (8, 21, 34)),
    ("jump switch cases 0, 3 and 4",
     "C70780070000C70638040000EB1AC707000D0000C70650070000EB0CC707000F0000C70670080000",
     1, (2, 16, 30), (8, 22, 36)),
    ("return switch cases 1 and 2",
     "486304814801C8FFE0C70780090000C70658050000C3",
     2, (11,), (17,)),
    ("jump switch cases 1 and 2",
     "486304814801C8FFE0C70780090000C70658050000EB5D",
     1, (11,), (17,)),
    ("tier width tables",
     "800700008009000080090000000D0000000F0000",
     3, (0, 4, 8, 12, 16), ()),
    ("tier height tables",
     "3804000058050000580500005007000070080000",
     3, (), (0, 4, 8, 12, 16)),
)


def tier720p_patches(width: int = TIER720P_WIDTH,
                     height: int = TIER720P_HEIGHT) -> list[tuple[str, bytes, bytes]]:
    """Build the (name, original, patched) tier rewrites for a target size."""
    patches: list[tuple[str, bytes, bytes]] = []
    for name, hex_sig, _count, w_slots, h_slots in TIER720P_SITES:
        original = bytes.fromhex(hex_sig)
        patched = bytearray(original)
        for slot in w_slots:
            patched[slot:slot + 4] = width.to_bytes(4, "little")
        for slot in h_slots:
            patched[slot:slot + 4] = height.to_bytes(4, "little")
        patches.append((f"720p {name}", original, bytes(patched)))
    # The game keeps a second, FLOAT copy of the tier widths (1920/2432/2432/3328/3840)
    # that drives the temporal-upscale OUTPUT size; the integer tables above only drive
    # the render input. Rewriting every float entry to 1920.0 pins the output to
    # 1920x1080 (heights are width*9/16), so the upscale target stops being 1368p/4K.
    float_orig = struct.pack("<5f", 1920.0, 2432.0, 2432.0, 3328.0, 3840.0)
    float_patch = struct.pack("<5f", 1920.0, 1920.0, 1920.0, 1920.0, 1920.0)
    patches.append(("output 1080p (float tier widths)", float_orig, float_patch))
    # The renderer's base output resolution, as a float (w,h) pair; unique in the
    # binary. This is what the temporal upscale targets before DRS scales it, so
    # rewriting it to 1920x1080 pins the whole output chain to 1080p.
    out_orig = struct.pack("<2f", 3840.0, 2160.0)
    out_patch = struct.pack("<2f", 1920.0, 1080.0)
    patches.append(("output base resolution 4K->1080p (float w,h)", out_orig, out_patch))
    # The game loads its width/height from the renderer object fields +0x1e88/+0x1e8c
    # right before it sizes the video-out buffers and the temporal target (guest
    # 0x8a46ae / 0x8a46b5). Force those two loads to 1920/1080 so the game itself uses
    # 1080p (no image clamp): unique 7-byte `mov 0x1e88(%rdi),%r12d` / `%r13d`.
    patches.append(("render size width load ->1920",
                    bytes.fromhex("448ba7881e0000"),
                    bytes.fromhex("41bc80070000") + b"\x90"))
    patches.append(("render size height load ->1080",
                    bytes.fromhex("448baf8c1e0000"),
                    bytes.fromhex("41bd38040000") + b"\x90"))
    # A third, compact copy of the tier table as uint16 (width[5] then height[5]).
    # The int32 table drives the render input; this uint16 copy is the one the
    # renderer reads for the temporal-upscale output size. Pin it to 1920x1080.
    w16_orig = struct.pack("<5H", 1920, 2432, 2432, 3328, 3840)
    w16_patch = struct.pack("<5H", 1920, 1920, 1920, 1920, 1920)
    patches.append(("output tier widths (uint16) ->1920", w16_orig, w16_patch))
    h16_orig = struct.pack("<5H", 1080, 1368, 1368, 1872, 2160)
    h16_patch = struct.pack("<5H", 1080, 1080, 1080, 1080, 1080)
    patches.append(("output tier heights (uint16) ->1080", h16_orig, h16_patch))
    # The renderer object's resolution seed: `movabs rax, 0x087000000F00` = {3840,2160}
    # stored into renderer_obj+0x500 (VA 0x6b2deb), a display global (0x77cdf9b) and a
    # local struct (0x784de6f). 0x6a1100 reads [obj+0x500] and copies it through to the
    # video-out and render-target sizing, so this is the true source of the 4K target.
    seed_orig = bytes.fromhex("48b8000f000070080000")  # movabs rax, {3840,2160}
    seed_patch = bytes.fromhex("48b88007000038040000")  # movabs rax, {1920,1080}
    patches.append(("renderer resolution seed {3840,2160}->{1920,1080}", seed_orig, seed_patch))
    # Scaled-4K variant (upstream CreateScaled4KVariant): pin the output tier to 4K so DRS
    # cannot flap the temporal target between 3840x2160 and the lower tiers.
    if (width, height) == (TIER720P_WIDTH, TIER720P_HEIGHT):
        patches.append((FIXED4K[0], bytes.fromhex(FIXED4K[1]), bytes.fromhex(FIXED4K[2])))
    return patches

# (name, original hex, patched hex) ported from AstroHybrid.App/Services/GameSetup.cs.
SOFT_ASSERT = (
    "soft command-buffer assert",
    "554889e5488d3ded6fbb07488d0dc47fc2074c8d052299e407be1f000000ba0100000031c0e8660eb6ff85c07402cd42488d3d3c54d20731c0e88235fbffcd4131c05dc3",
    "554889e5eb2a3ded6fbb07488d0dc47fc2074c8d052299e407be1f000000ba0100000031c0e8660eb6ff85c07402cd42488d3d3c54d20731c0e88235fbff909031c05dc3",
)

# Astro Bot's internal render aspect constant: 16:9 -> 21:9-class (3440x1440).
# All occurrences are patched, as the Windows setup does.
ULTRAWIDE = ("ultrawide render aspect", "398ee33f", "8ee31840")


LIGHTING = [
    ("non-tiled lighting", "4584f60f84f10800004531f64c8d3d", "4584f6e9f2080000904531f64c8d3d"),
    ("lighting shaders off", "0fb682a00700008887e4050000", "b80000000090908887e4050000"),
]
CMDBUF_TABLE_16 = "1000000010000000100000001000000010000000100020003000400008000000"
BASE_PATCHES = [
    ("cmdbuf_worker_mib_table", "0700000007000000040000000400000006000000100020003000400008000000", CMDBUF_TABLE_16),
    ("cmdbuf_worker_mib_table_16", "0800000008000000080000000800000008000000100020003000400008000000", CMDBUF_TABLE_16),
    ("cmdbuf_null_memcpy_guard1", "4531FFEB0F49C1E4024D29E74983E7FC4D897E18488B7318", "4531FFEB2649C1E4024D29E74983E7FC4D897E18488B7318"),
    ("cmdbuf_null_memcpy_guard2", "4531FFEB0F49C1E4024D29E74983E7FC4D897E18488B7328", "4531FFEB5849C1E4024D29E74983E7FC4D897E18488B7328"),
    ("cmdbuf_null_memcpy_guard3", "4531FFEB134A8D04A5000000004929C74983E7FC4D897E18488B7320", "4531FFEB634A8D04A5000000004929C74983E7FC4D897E18488B7320"),
    ("garlic_pool_plus_256mib", "B80000C08748C785", "B80000C09748C785"),
]


def log(message: str) -> None:
    print(message, flush=True)


def apply_all(buffer: bytearray, name: str, original: bytes, patched: bytes) -> int:
    """Replace every occurrence; return how many were replaced."""
    if len(original) != len(patched):
        raise SystemExit(f"{name}: original and patched lengths differ")
    count = 0
    start = 0
    while True:
        index = buffer.find(original, start)
        if index < 0:
            break
        buffer[index:index + len(original)] = patched
        count += 1
        start = index + len(patched)
    return count


def load_toml_patches(directory: Path, names: list[str]) -> list[tuple[str, bytes, bytes]]:
    # Optional TOML loader requires Python 3.11; normal setup does not call it.
    import tomllib

    patches: list[tuple[str, bytes, bytes]] = []
    for name in names:
        path = directory / f"{name}.toml"
        if not path.is_file():
            continue
        with path.open("rb") as handle:
            data = tomllib.load(handle)
        for entry in data.get("patch", []):
            original = bytes.fromhex(entry["expected"])
            patched = bytes.fromhex(entry["value"])
            if len(original) != len(patched):
                raise SystemExit(f"{path.name}: {entry.get('name')}: length mismatch")
            patches.append((entry.get("name", path.stem), original, patched))
    return patches


def check_tier720p_counts(source: bytes | bytearray | Path, label: str) -> bool:
    """Require the exact tier-site match counts (Windows launcher contract).

    Accepts a buffer or a path to an executable. Logs and returns False on any
    mismatch instead of writing a half-patched variant.
    """
    if isinstance(source, Path):
        try:
            data = source.read_bytes()
        except OSError as exc:
            log(f"==   {label}: cannot read {source}: {exc}; variant skipped")
            return False
    else:
        data = bytes(source)
    ok = True
    for name, hex_sig, count, _w, _h in TIER720P_SITES:
        found = data.count(bytes.fromhex(hex_sig))
        if found != count:
            log(f"==   {label}: '{name}' found {found} time(s), expected {count}; variant skipped")
            ok = False
    return ok


def write_variant(run: Path, base: bytes | bytearray, patches, label: str, written: list[str]) -> bytearray | None:
    buffer = bytearray(base)
    for name, original, patched in patches:
        count = apply_all(buffer, name, original, patched)
        if count == 0:
            log(f"==   {label}: '{name}' did not match; variant skipped")
            return None
    target = run / f"AstroBot-{label}"
    target.write_bytes(buffer)
    target.chmod(0o755)
    written.append(target.name)
    log(f"==   wrote {target.name}")
    return buffer


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", default=str(ROOT / "Build" / "RunHybrid"))
    parser.add_argument("--patches", default=str(ROOT / "Source" / "game-patches"))
    parser.add_argument("--game", default=str(ROOT / "Game" / "PPSA21567-app"))
    args = parser.parse_args(argv)

    run = Path(args.run).expanduser().resolve()
    base_path = run / "AstroBot"
    if not base_path.is_file():
        raise SystemExit(f"{base_path} is missing; run setup first")

    base = bytearray(base_path.read_bytes())
    # Same base patches as the Windows setup (AstroHybrid.App/Services/GameSetup.cs): 16 MiB worker
    # command buffers, NULL-memcpy guards (#47, #50, #6, #159) and the Garlic pool +256 MiB (#166).
    base_changed = False
    for name, original, patched in BASE_PATCHES:
        count = apply_all(base, name, bytes.fromhex(original), bytes.fromhex(patched))
        base_changed |= count > 0
        log(f"==   {name}: {count} match(es)")
    if base_changed:
        base_path.write_bytes(base)
    # The toml patterns are the bare 6-byte JE (17 matches in 01.019.000: patching all of them breaks
    # unrelated branches, e.g. an empty std::function throw at ps_logo). Use the Windows setup's unique
    # patterns (GameSetup.cs FasterLightingPatches) and require exactly one match.
    lighting = [(name, bytes.fromhex(o), bytes.fromhex(n)) for name, o, n in LIGHTING]
    for name, original, _ in lighting:
        if base.count(original) != 1:
            log(f"==   faster lighting: '{name}' found {base.count(original)} times; variant skipped")
            lighting = []
            break
    if not lighting:
        log("== no lighting patches found; only the plain variants will be written")

    written: list[str] = ["AstroBot"]
    features = {
        "titleId": "PPSA21567",
        "version": "",
        "setupAt": dt.datetime.now().isoformat(timespec="seconds"),
        "nonTiledLighting": False,
        "ultrawide": False,
        "softAssert": False,
        "render720p": False,
        "render504p": False,
        "variants": written,
    }

    param = Path(args.game).expanduser() / "sce_sys" / "param.json"
    if param.is_file():
        try:
            features["version"] = json.loads(param.read_text()).get("contentVersion", "")
            features["titleId"] = json.loads(param.read_text()).get("titleId", "PPSA21567")
        except (OSError, ValueError):
            pass

    # Generate the plain ultrawide variant before modifying the base buffer for faster lighting.
    # Only two executable buffers are needed at this point.
    ultra_patch = [(ULTRAWIDE[0], bytes.fromhex(ULTRAWIDE[1]), bytes.fromhex(ULTRAWIDE[2]))]
    if write_variant(run, base, ultra_patch, "Ultrawide", written) is not None:
        features["ultrawide"] = True

    # Real 720p render (all DRS tiers rewritten to 1280x720). Written before
    # faster lighting mutates the shared base buffer, like Ultrawide above.
    size720 = tier720p_patches()
    if check_tier720p_counts(base, "720p"):
        if write_variant(run, base, size720, "720p", written) is not None:
            features["render720p"] = True

    # Real 504p render (all DRS tiers rewritten to 896x504). Same constraints.
    size504 = tier720p_patches(TIER504P_WIDTH, TIER504P_HEIGHT)
    if check_tier720p_counts(base, "504p"):
        if write_variant(run, base, size504, "504p", written) is not None:
            features["render504p"] = True

    # Faster lighting (non-tiled renderer + GI probes off).
    if lighting:
        nonrt = base  # no later variant needs the unmodified base buffer
        ok = True
        for name, original, patched in lighting:
            if apply_all(nonrt, name, original, patched) == 0:
                log(f"==   faster lighting: '{name}' did not match; variant skipped")
                ok = False
                break
        if ok:
            (run / "AstroBot-NonRT").write_bytes(nonrt)
            (run / "AstroBot-NonRT").chmod(0o755)
            written.append("AstroBot-NonRT")
            features["nonTiledLighting"] = True
            log("==   wrote AstroBot-NonRT")

    if "AstroBot-NonRT" in written:
        soft_patch = [(SOFT_ASSERT[0], bytes.fromhex(SOFT_ASSERT[1]), bytes.fromhex(SOFT_ASSERT[2]))]
        if write_variant(run, nonrt, soft_patch, "NonRT-SoftAssert", written) is not None:
            features["softAssert"] = True
        nonrt_ultra = write_variant(run, nonrt, ultra_patch, "NonRT-Ultrawide", written)
        del nonrt, base
        if nonrt_ultra is not None:
            write_variant(run, nonrt_ultra, soft_patch, "NonRT-Ultrawide-SoftAssert", written)
        if check_tier720p_counts(run / "AstroBot-NonRT", "NonRT-720p"):
            nonrt_720p = write_variant(run, (run / "AstroBot-NonRT").read_bytes(), size720, "NonRT-720p", written)
            if nonrt_720p is not None:
                features["render720p"] = True
        if check_tier720p_counts(run / "AstroBot-NonRT", "NonRT-504p"):
            nonrt_504p = write_variant(run, (run / "AstroBot-NonRT").read_bytes(), size504, "NonRT-504p", written)
            if nonrt_504p is not None:
                features["render504p"] = True

    # The launcher selects variants by file existence. A previous installation
    # must not leave an old executable selectable if its signature no longer matches.
    for name in GENERATED_VARIANTS:
        if name not in written:
            (run / name).unlink(missing_ok=True)

    features["variants"] = written
    manifest = run / "features.json"
    manifest.write_text(json.dumps(features, indent=2) + "\n", encoding="utf-8")
    log(f"== variants written: {', '.join(written)}")
    log(f"== manifest: {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
