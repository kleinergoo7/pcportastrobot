#!/usr/bin/env python3
"""Apply the Astro Bot game patches and write the runtime variants.

The Windows launcher applies byte patches to the relinked AstroBot.exe and
ships one executable per combination. This does the same to the relinked Linux
ELF, so the launcher can select a variant instead of exposing dead switches.

Variants (only those whose patches matched are written):
  AstroBot                          base
  AstroBot-NonRT                    faster lighting (non-tiled renderer)
  AstroBot-Ultrawide                wider-than-16:9 render aspect
  AstroBot-NonRT-Ultrawide
  AstroBot-NonRT-SoftAssert         soft command-buffer assert
  AstroBot-NonRT-Ultrawide-SoftAssert
  AstroBot-25pct / AstroBot-NonRT-25pct    internal render at 25% of the reference
  AstroBot-33pct / AstroBot-NonRT-33pct    internal render at 33% of the reference
  AstroBot-50pct / AstroBot-NonRT-50pct    internal render at 50% of the reference
  AstroBot-67pct / AstroBot-NonRT-67pct    internal render at 67% of the reference
  (sizes are derived from render-scale percentages; see internal_size())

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

# Internal render sizes are derived from the game's render-scale block: 128x72
# pixels (16:9, and 64x8-aligned). The reference output is BLOCKS_AT_REFERENCE
# blocks wide, and a scale percentage rounds to the nearest block, so no
# resolution is hand-written.
# Ported from AstroHybrid.App RenderResolutionPatcher.InternalSizeSites (PR #231):
# the 6 signatures, match counts and immediate slots are verified in the ELF.
BLOCK_WIDTH = 128
BLOCK_HEIGHT = 72
BLOCKS_AT_REFERENCE = 30  # reference width / BLOCK_WIDTH


def internal_size(percent: int) -> tuple[int, int]:
    """Block-aligned internal size for a percentage of the reference output."""
    blocks = (percent * BLOCKS_AT_REFERENCE + 50) // 100
    return BLOCK_WIDTH * blocks, BLOCK_HEIGHT * blocks


REFERENCE_WIDTH, REFERENCE_HEIGHT = internal_size(100)
EMBED_OUTPUT_SCALE = 50
OUTPUT_WIDTH, OUTPUT_HEIGHT = internal_size(EMBED_OUTPUT_SCALE)
DEFAULT_SCALE = 33

# The game's original DRS tiers as block counts (width and height blocks are equal
# because a block is 16:9), derived from GAME_TIER_BLOCKS.
GAME_TIER_BLOCKS = (15, 19, 19, 26, 30)

# Internal variants, derived from render-scale percentages of the reference output.
INTERNAL_SCALES = (25, 33, 50, 67)
INTERNAL_VARIANTS = tuple((scale, *internal_size(scale)) for scale in INTERNAL_SCALES)

GENERATED_VARIANTS = (
    "AstroBot-NonRT",
    "AstroBot-Ultrawide",
    "AstroBot-NonRT-Ultrawide",
    "AstroBot-NonRT-SoftAssert",
    "AstroBot-NonRT-Ultrawide-SoftAssert",
    *(f"AstroBot-{scale}pct" for scale in INTERNAL_SCALES),
    *(f"AstroBot-NonRT-{scale}pct" for scale in INTERNAL_SCALES),
)

# Upstream "fixed output tier" (RenderResolutionPatcher fixed output tier sites): pin
# the game's published render tier to 4, which keeps the reference output/allocation and
# stops dynamic-resolution tier flapping between the upper tiers. Combined with the
# internal-size rewrite, the scene renders at the derived size while the temporal
# target stays a single output tier.
FIXED_OUTPUT_TIER = (
    "fixed output tier selection",
    "80B8D58A30000074108B80B093300039C80F846FFDFFFFEB0E8B83F023000039C8",
    "80B8D58A300000EB108B80B093300039C80F846FFDFFFFEB0EB8040000009039C8",
)
INTERNAL_SIZE_SITES = (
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


def internal_size_patches(scale: int = DEFAULT_SCALE,
                          fixed_output_tier: bool = False) -> list[tuple[str, bytes, bytes]]:
    """Build the (name, original, patched) tier rewrites for a target scale."""
    width, height = internal_size(scale)
    patches: list[tuple[str, bytes, bytes]] = []
    for name, hex_sig, _count, w_slots, h_slots in INTERNAL_SIZE_SITES:
        original = bytes.fromhex(hex_sig)
        patched = bytearray(original)
        for slot in w_slots:
            patched[slot:slot + 4] = width.to_bytes(4, "little")
        for slot in h_slots:
            patched[slot:slot + 4] = height.to_bytes(4, "little")
        patches.append((f"{scale}pct {name}", original, bytes(patched)))
    # The game keeps a FLOAT copy of the tier widths that drives the temporal output;
    # the integer tables above only drive the render input. Derive the original values
    # from the block counts and pin every entry to the output size.
    tier_widths = [BLOCK_WIDTH * blocks for blocks in GAME_TIER_BLOCKS]
    tier_heights = [BLOCK_HEIGHT * blocks for blocks in GAME_TIER_BLOCKS]
    float_orig = struct.pack("<5f", *[float(w) for w in tier_widths])
    float_patch = struct.pack("<5f", *[float(OUTPUT_WIDTH)] * 5)
    patches.append((f"{scale}pct output {OUTPUT_WIDTH}x{OUTPUT_HEIGHT} (float tier widths)",
                    float_orig, float_patch))
    # The renderer's base output size, as a float (w,h) pair; unique in the binary.
    out_orig = struct.pack("<2f", float(REFERENCE_WIDTH), float(REFERENCE_HEIGHT))
    out_patch = struct.pack("<2f", float(OUTPUT_WIDTH), float(OUTPUT_HEIGHT))
    patches.append((f"{scale}pct output base size -> {OUTPUT_WIDTH}x{OUTPUT_HEIGHT} (float w,h)",
                    out_orig, out_patch))
    # The game loads its width/height from the renderer object fields +0x1e88/+0x1e8c
    # right before it sizes the video-out buffers and the temporal target (guest
    # 0x8a46ae / 0x8a46b5). Force those two loads to the output size so the game itself
    # uses it (no image clamp).
    patches.append((f"{scale}pct render size width load ->{OUTPUT_WIDTH}",
                    bytes.fromhex("448ba7881e0000"),
                    bytes.fromhex("41bc") + struct.pack("<I", OUTPUT_WIDTH) + b"\x90"))
    patches.append((f"{scale}pct render size height load ->{OUTPUT_HEIGHT}",
                    bytes.fromhex("448baf8c1e0000"),
                    bytes.fromhex("41bd") + struct.pack("<I", OUTPUT_HEIGHT) + b"\x90"))
    # A third, compact copy of the tier table as uint16 (width[5] then height[5]).
    w16_orig = struct.pack("<5H", *tier_widths)
    w16_patch = struct.pack("<5H", *[OUTPUT_WIDTH] * 5)
    patches.append((f"{scale}pct output tier widths (uint16) ->{OUTPUT_WIDTH}", w16_orig, w16_patch))
    h16_orig = struct.pack("<5H", *tier_heights)
    h16_patch = struct.pack("<5H", *[OUTPUT_HEIGHT] * 5)
    patches.append((f"{scale}pct output tier heights (uint16) ->{OUTPUT_HEIGHT}", h16_orig, h16_patch))
    # The renderer object's size seed as a movabs (low dword w, high dword h).
    seed_orig = b"\x48\xb8" + struct.pack("<II", REFERENCE_WIDTH, REFERENCE_HEIGHT)
    seed_patch = b"\x48\xb8" + struct.pack("<II", OUTPUT_WIDTH, OUTPUT_HEIGHT)
    patches.append((f"{scale}pct renderer size seed -> {OUTPUT_WIDTH}x{OUTPUT_HEIGHT}",
                    seed_orig, seed_patch))
    # The render-target struct builder writes the target size as two immediates (a movabs
    # width and a mov-word height). Replace them with the computed output size so the game's
    # own temporal target is 1080p, with no image remap.
    patches.append((
        f"{scale}pct render target width immediate -> {OUTPUT_WIDTH}",
        bytes.fromhex("48b800000a001e00000f"),
        b"\x48\xb8\x00\x00\x0a\x00\x1e\x00" + struct.pack("<H", OUTPUT_WIDTH)))
    patches.append((
        f"{scale}pct render target width immediate (alt) -> {OUTPUT_WIDTH}",
        bytes.fromhex("48b8000082002600000f"),
        b"\x48\xb8\x00\x00\x82\x00\x26\x00" + struct.pack("<H", OUTPUT_WIDTH)))
    patches.append((
        f"{scale}pct render target height immediate -> {OUTPUT_HEIGHT}",
        bytes.fromhex("66c745a47008"),
        b"\x66\xc7\x45\xa4" + struct.pack("<H", OUTPUT_HEIGHT)))
    # The final render-target builder at 0x7785200 selects the 4K branch with two immediates
    # (mov eax,width / mov ecx,height). Replace them with the computed output size.
    patches.append((
        f"{scale}pct final render target width -> {OUTPUT_WIDTH}",
        bytes.fromhex("80b85001000000b8000f0000c5f81185"),
        b"\x80\xb8\x50\x01\x00\x00\x00\xb8" + struct.pack("<I", OUTPUT_WIDTH)
        + b"\xc5\xf8\x11\x85"))
    patches.append((
        f"{scale}pct final render target height -> {OUTPUT_HEIGHT}",
        bytes.fromhex("bb80090000b970080000488d35ed37d4"),
        b"\xbb\x80\x09\x00\x00\xb9" + struct.pack("<I", OUTPUT_HEIGHT)
        + b"\x48\x8d\x35\xed\x37\xd4"))
    # Stable output tier: pin the output tier to its top value so DRS cannot flap the
    # temporal target between the reference tier and the lower tiers.
    if fixed_output_tier:
        patches.append((FIXED_OUTPUT_TIER[0],
                        bytes.fromhex(FIXED_OUTPUT_TIER[1]),
                        bytes.fromhex(FIXED_OUTPUT_TIER[2])))
    return patches

# (name, original hex, patched hex) ported from AstroHybrid.App/Services/GameSetup.cs.
SOFT_ASSERT = (
    "soft command-buffer assert",
    "554889e5488d3ded6fbb07488d0dc47fc2074c8d052299e407be1f000000ba0100000031c0e8660eb6ff85c07402cd42488d3d3c54d20731c0e88235fbffcd4131c05dc3",
    "554889e5eb2a3ded6fbb07488d0dc47fc2074c8d052299e407be1f000000ba0100000031c0e8660eb6ff85c07402cd42488d3d3c54d20731c0e88235fbff909031c05dc3",
)

# Astro Bot's internal render aspect constant: 16:9 -> wider-than-16:9.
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


def check_internal_size_counts(source: bytes | bytearray | Path, label: str) -> bool:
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
    for name, hex_sig, count, _w, _h in INTERNAL_SIZE_SITES:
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
        "internalScales": [],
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

    # Common internal render variants (all DRS tiers rewritten to the chosen size), each
    # paired with the stable output tier (fixed output tier). Written before faster
    # lighting mutates the shared base buffer, like Ultrawide above.
    for scale, _width, _height in INTERNAL_VARIANTS:
        label = f"{scale}pct"
        size = internal_size_patches(scale, fixed_output_tier=True)
        if check_internal_size_counts(base, label):
            if write_variant(run, base, size, label, written) is not None:
                features["internalScales"].append(scale)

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
        nonrt_bytes = (run / "AstroBot-NonRT").read_bytes()
        for scale, _width, _height in INTERNAL_VARIANTS:
            label = f"{scale}pct"
            if check_internal_size_counts(run / "AstroBot-NonRT", "NonRT-" + label):
                write_variant(run, nonrt_bytes,
                              internal_size_patches(scale, fixed_output_tier=True),
                              "NonRT-" + label, written)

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
