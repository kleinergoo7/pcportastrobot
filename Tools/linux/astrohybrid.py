#!/usr/bin/env python3
"""Linux setup and launch helper for the Astro Bot native port.

The stock mode converts the title with AnyPS5's own GPU stack.  Hybrid mode is
added by the Kyty bridge work; this file owns the game-folder validation,
SELF unwrapping, relinking and runtime layout so the GUI can stay thin.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "Build"
ANYPS5 = ROOT / "Tools" / "AnyPS5"
RUN = BUILD / "Run"
RUN_HYBRID = BUILD / "RunHybrid"
ELF_INPUT = BUILD / "elf-input"
GAME = ROOT / "Game" / "PPSA21567-app"
ZAR_SOURCE = BUILD / "ZarSource"
ZAR_TOOL = BUILD / "zar-tool" / "zar-tool"
FIXED_1080P = ROOT / "Source" / "game-patches" / "fixed_1080p.toml"
TITLE_ID = "PPSA21567"
TESTED_VERSION = "01.019.000"


def normalize_archive_arg(path: str) -> str:
    return path.strip().strip('"').strip("'")


def is_archive_path(path: str) -> bool:
    return normalize_archive_arg(path).lower().endswith(".zar")


def ensure_zar_tool() -> Path:
    if ZAR_TOOL.is_file():
        return ZAR_TOOL
    script = ROOT / "Tools" / "linux" / "build-zar-tool.sh"
    if not script.is_file():
        fail(f"zar-tool is missing at {ZAR_TOOL} and {script} was not found")
    log("== building zar-tool")
    subprocess.run(["bash", str(script)], check=True)
    if not ZAR_TOOL.is_file():
        fail(f"zar-tool build did not produce {ZAR_TOOL}")
    return ZAR_TOOL


def zar_validate(archive: Path) -> dict:
    tool = ensure_zar_tool()
    process = subprocess.Popen([str(tool), "validate", str(archive)],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    info: dict = {}
    assert process.stdout is not None
    for line in process.stdout:
        line = line.rstrip()
        if line.startswith("PROGRESS"):
            log(f"== {line}")
        elif "=" in line and not line.startswith(" "):
            key, _, value = line.partition("=")
            info[key.strip()] = value.strip()
        else:
            log(f"== zar-tool: {line}")
    if process.wait() != 0:
        fail(f"ZArchive validation failed for {archive} (see zar-tool output above)")
    if info.get("RESULT") != "VALID":
        fail(f"ZArchive validation failed for {archive}: unexpected zar-tool result")
    return info


def materialize_archive(archive: Path) -> Path:
    tool = ensure_zar_tool()
    out = ZAR_SOURCE
    if archive.resolve() == out.resolve() or out.resolve() in archive.resolve().parents:
        fail("The source archive cannot be inside the generated setup directory.")
    log(f"== extracting startup files from {archive.name} (data/ stays in the archive)")
    subprocess.run([str(tool), "materialize", str(archive), str(out)], check=True)
    return out


def place_sibling_zar(run: Path, archive: Path) -> None:
    target = run / "app0.zar"
    if target.is_symlink() or target.is_file():
        try:
            if target.is_symlink() and Path(os.readlink(target)) == archive:
                return
        except OSError:
            pass
        target.unlink(missing_ok=True)
    elif target.is_dir():
        shutil.rmtree(target)
    try:
        target.symlink_to(archive)
    except OSError:
        shutil.copy2(archive, target)
    log(f"== {target.relative_to(ROOT)} streams game data from {archive} (not copied)")


def resolve_game_source(raw: str) -> tuple[Path, Path | None]:
    """Accept an extracted folder (existing behavior) or a standalone .zar.

    Returns (game_dir_for_unwrap_relink, archive_path_or_None). The archive is
    only read; startup files are materialized while data/ stays archived.
    """
    text = normalize_archive_arg(raw)
    candidate = Path(text).expanduser()
    if candidate.is_file() and is_archive_path(text):
        archive = candidate.resolve()
        info = zar_validate(archive)
        log(f"== {info.get('TITLE_ID', TITLE_ID)} {info.get('VERSION', 'unknown version')} at {archive} "
            f"(eboot {info.get('EBOOT_SIZE', '?')} bytes, required {info.get('REQUIRED_BYTES', '?')} bytes)")
        return materialize_archive(archive), archive
    return Path(raw).expanduser().resolve(), None


def log(message: str) -> None:
    print(message, flush=True)


def fail(message: str) -> "NoReturn":
    raise SystemExit(message)


def find_relinker() -> Path:
    for candidate in (BUILD / "anyps5-hybrid" / "core" / "relinker" / "relinker",
                      BUILD / "anyps5" / "core" / "relinker" / "relinker"):
        if candidate.is_file():
            return candidate
    fail(f"relinker not found under {BUILD}; run Tools/linux/build-anyps5.sh first")


def find_libs() -> Path:
    for libs in (BUILD / "anyps5-hybrid" / "core" / "libs" / "libs",
                 BUILD / "anyps5" / "core" / "libs" / "libs"):
        if libs.is_dir():
            return libs
    fail(f"system libraries not found under {BUILD}; run Tools/linux/build-anyps5.sh first")


def host_needs_to_intel() -> bool:
    """The relinker lowers AMD-only instructions (SSE4A, CLZERO) when asked."""
    try:
        text = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True
    for line in text.splitlines():
        if line.startswith("flags"):
            flags = set(line.split(":", 1)[1].split())
            return not {"sse4a", "clzero"}.issubset(flags)
    return True


def read_param(game: Path) -> dict:
    param = game / "sce_sys" / "param.json"
    if not param.is_file():
        fail(f"{param} is missing: this is not a decrypted PPSA21567 dump")
    try:
        data = json.loads(param.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"cannot read {param}: {exc}")
    if data.get("titleId") != TITLE_ID:
        fail(f"{param}: titleId is {data.get('titleId')!r}, expected {TITLE_ID!r}")
    return data


def validate_game(game: Path) -> dict:
    game = game.expanduser().resolve()
    if not game.is_dir():
        fail(f"game folder not found: {game}")
    for required in ("eboot.bin", "sce_module", "sce_sys"):
        if not (game / required).exists():
            fail(f"{game} has no {required}; point --game at the extracted PPSA21567-app folder")
    param = read_param(game)
    log(f"== {TITLE_ID} {param.get('contentVersion', 'unknown version')} at {game}")
    return param


def unwrap(game: Path) -> None:
    unwrap_tool = ANYPS5 / "tools" / "unwrap_self.py"
    if not unwrap_tool.is_file():
        fail(f"missing {unwrap_tool}; run Tools/linux/prepare-anyps5.sh")
    ELF_INPUT.mkdir(parents=True, exist_ok=True)
    modules = ELF_INPUT / "sce_module"
    modules.mkdir(parents=True, exist_ok=True)

    log("== unwrapping eboot.bin")
    subprocess.run([sys.executable, "-I", str(unwrap_tool), str(game / "eboot.bin"),
                    str(ELF_INPUT / "eboot.elf")], check=True)

    originals = sorted((game / "sce_module").glob("*.prx"))
    for source in originals:
        if source.name.endswith(".guest.prx"):
            continue
        target = modules / source.name
        log(f"== unwrapping sce_module/{source.name}")
        subprocess.run([sys.executable, "-I", str(unwrap_tool), str(source), str(target)],
                       check=True)


def link_or_copy(source: Path, target: Path) -> None:
    if target.is_symlink() or target.is_file():
        target.unlink(missing_ok=True)
    elif target.is_dir():
        shutil.rmtree(target)
    if source.is_dir():
        target.symlink_to(source, target_is_directory=True)
    else:
        target.symlink_to(source)


def make_app0(game: Path, run: Path) -> None:
    """Give the title an app0 that does not write converted modules into the dump."""
    game = game.resolve()
    app0 = run / "app0"
    # Never rebuild into the game source itself, even through a symlink.
    target_path = app0.resolve()
    if target_path == game or target_path in game.parents or game in target_path.parents:
        fail("The game source and generated app0 directory must not overlap.")
    if app0.is_symlink():
        app0.unlink()
    app0.mkdir(parents=True, exist_ok=True)

    entries = list(game.iterdir())
    names = {entry.name for entry in entries}
    # Entries from a previous source that no longer exist must not be read
    # from the old dump. Only remove stale symlinks owned by this layout.
    for old in app0.iterdir():
        if old.name not in names and old.is_symlink():
            old.unlink()

    for entry in entries:
        target = app0 / entry.name
        if entry.name == "sce_module":
            continue  # copied below so the relinker can write the guest modules here
        if entry.name == "sce_sys":
            if target.exists() or target.is_symlink():
                if target.is_dir() and not target.is_symlink():
                    shutil.rmtree(target)
                else:
                    target.unlink()
            shutil.copytree(entry, target)
            continue
        link_or_copy(entry, target)

    modules = app0 / "sce_module"
    if modules.exists() or modules.is_symlink():
        if modules.is_dir() and not modules.is_symlink():
            shutil.rmtree(modules)
        else:
            modules.unlink()
    shutil.copytree(game / "sce_module", modules)


def relink(game: Path, run: Path, hybrid: bool, patches: list | None = None) -> None:
    relinker = find_relinker()
    libs = find_libs()
    run.mkdir(parents=True, exist_ok=True)
    make_app0(game, run)

    target = run / "AstroBot"
    command = [str(relinker), "--registry"]
    for patch in patches or []:
        if not Path(patch).is_file():
            fail(f"game patch not found: {patch}")
        command += ["--patches", str(patch)]
        log(f"== applying game patch: {Path(patch).name}")
    if host_needs_to_intel():
        log("== host lacks SSE4A/CLZERO; lowering AMD-only instructions (--to-intel)")
        command.append("--to-intel")
    command += [str(ELF_INPUT / "eboot.elf"), str(target)]
    log(f"== relinking to {target}")
    subprocess.run(command, check=True)

    out_libs = run / "libs"
    out_libs.mkdir(parents=True, exist_ok=True)
    for item in libs.iterdir():
        if item.is_file() and item.suffix in (".prx", ".so"):
            shutil.copy2(item, out_libs / item.name)

    for directory in ("_sd_mem", "_trophy"):
        (run / directory).mkdir(exist_ok=True)

    if not hybrid:
        log("== stock AnyPS5 runtime laid out; pass --hybrid after the Kyty bridge is built")


def cmd_check(args: argparse.Namespace) -> int:
    text = normalize_archive_arg(args.game)
    candidate = Path(text).expanduser()
    if candidate.is_file() and is_archive_path(text):
        zar_validate(candidate.resolve())
    else:
        validate_game(Path(args.game))
    find_relinker()
    find_libs()
    log(f"== relinker: {find_relinker()}")
    log(f"== libs:     {find_libs()}")
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    game, archive = resolve_game_source(args.game)
    param = validate_game(game)
    if archive is not None:
        log(f"== setup from {archive.name}: startup files materialized, data streams from the archive")
    if args.hybrid:
        if not (RUN / "AstroBot").is_file():
            fail("Build/Run/AstroBot is missing; run 'setup' without --hybrid first")
        linked_eboot = RUN / "app0" / "eboot.bin"
        if not linked_eboot.is_file() or linked_eboot.resolve() != (game / "eboot.bin").resolve():
            fail("The base runtime belongs to a different or moved dump; run 'setup' without --hybrid for this game folder first.")
        subprocess.run([sys.executable, str(ROOT / "Tools" / "linux" / "make-run-hybrid.py")],
                       check=True)
        subprocess.run([sys.executable, str(ROOT / "Tools" / "linux" / "patch_game.py"),
                        "--run", str(RUN_HYBRID), "--game", str(game)], check=True)
    else:
        unwrap(game)
        patches = [FIXED_1080P] if getattr(args, "fixed_1080p", False) else []
        relink(game, RUN, False, patches)
    if archive is not None:
        place_sibling_zar(RUN, archive)
        if args.hybrid and RUN_HYBRID.is_dir():
            place_sibling_zar(RUN_HYBRID, archive)
    log(f"== done ({param.get('contentVersion', 'unknown')})")
    return 0


# Distrobox/podman markers. SDL only detects a container through
# /run/host/container-manager; without one it uses its udev joystick monitor, which does
# not receive ADDED events inside the container. The pad is then never rediscovered after
# a reconnect (removal still works through the device read error).
CONTAINER_MARKERS = ("/run/.containerenv", "/.dockerenv", "/run/host/container-manager")


def force_sdl_container_joystick_fallback(env: dict[str, str], exists=os.path.exists) -> None:
    """Use SDL's inotify/mtime joystick detection when running in a container."""
    if any(exists(marker) for marker in CONTAINER_MARKERS):
        env.setdefault("SDL_JOYSTICK_DISABLE_UDEV", "1")


def apply_user_settings(env: dict[str, str]) -> None:
    """Honour the launcher's saved settings for CLI runs (currently vibration strength)."""
    config_home = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    try:
        data = json.loads((Path(config_home) / "astrohybrid" / "settings.json").read_text())
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return
    rumble = data.get("rumblepct")
    if isinstance(rumble, int) and rumble >= 0:
        env.setdefault("ASTROHYBRID_RUMBLE_SCALE", str(min(rumble, 200)))


def configure_hybrid_cache(env: dict[str, str]) -> None:
    """Use the patched Kyty cache title fallback when running without its loader."""
    if env.get("ASTROHYBRID_SHADER_CACHE") == "0":
        # In the hybrid there is no Kyty title metadata. An empty fallback ID
        # disables the normal persisted driver cache rather than deleting files.
        env["ASTROHYBRID_CACHE_TITLE_ID"] = ""
        env["KYTY_PROGRAM_CACHE"] = "0"
        env["KYTY_SHADER_PRECOMPILE"] = "0"
        env["KYTY_PIPELINE_JOURNAL"] = "0"
        env["KYTY_PIPELINE_LIST"] = "0"
        env["KYTY_PIPELINE_LIST_PREPARE"] = "0"
    else:
        env.setdefault("ASTROHYBRID_CACHE_TITLE_ID", TITLE_ID)


def cmd_run(args: argparse.Namespace) -> int:
    run = RUN_HYBRID if args.hybrid else RUN
    binary = run / (args.exe or "AstroBot")
    if not binary.is_file():
        fail(f"{binary} is missing; run 'astrohybrid.py setup' first")
    if args.direct_audio:
        helper = ROOT / "Tools" / "linux" / "route-audio.py"
        if helper.is_file():
            command = [sys.executable, str(helper), "--quiet"]
            if args.audio_sink:
                command += ["--sink", args.audio_sink]
            try:
                subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
            except OSError:
                pass
    env = os.environ.copy()
    apply_user_settings(env)
    # Mods: a file under mods/ replaces the game file at the same path below /app0 (as Run-AstroHybrid.bat does).
    if "APS5_PATH_OVERLAYS" not in env:
        mods = ROOT / "mods"
        if mods.is_dir():
            env["APS5_PATH_OVERLAYS"] = f"/app0={mods}"
    if args.hybrid:
        env.setdefault("APS5_GPU_ENGINE", "kyty")
        env.setdefault("APS5_HOST_IMPORT_MIB", "11264")
        env.setdefault("APS5_PAD_TRIGGER_STATE", "1")
        env.setdefault("KYTY_GPU_HOST_MODULE", "libs/libAstroHybridHost.prx")
        env.setdefault("KYTY_GPU_WIDTH", "1920")
        env.setdefault("KYTY_GPU_HEIGHT", "1080")
        # Give the Kyty command-processor thread a physical core of its own (Linux patch 0002):
        # ~+11% in Sky Garden, which is bound by that thread. KYTY_CPU_RESERVE=off (or --env) opts out.
        env.setdefault("KYTY_CPU_RESERVE", "cp")
        # int22 Astro Bot: proactively publish recurrent GPU-written pages.
        env.setdefault("KYTY_READBACK_EAGER_WRITES", "1")
        env.setdefault("KYTY_READBACK_EAGER_PAGES", "256")
        # Run Kyty's upload DMA on an async compute queue (Linux patch 0004): RADV exposes no
        # transfer-only queue, so it was off on AMD. ~+7% at 4K. KYTY_UPLOAD_DMA_COMPUTE=0 (or --env) opts out.
        env.setdefault("KYTY_UPLOAD_DMA_COMPUTE", "1")
        # Guest write tracking: on Linux the default mprotect tracker couples the render threads
        # on the mmap lock and costs ~10 ms/frame in faults (visible startup-video stutter).
        # userfaultfd write-protection plus lazy backing avoid most of that. Each can be overridden
        # (e.g. KYTY_UFFD_WP=0) or set via --env.
        env.setdefault("KYTY_UFFD_WP", "1")
        env.setdefault("KYTY_FAST_BACKING_TRANSFERS", "1")
        env.setdefault("KYTY_GUEST_BACKING_LAZY_COMMIT", "1")
        env.setdefault("KYTY_GUEST_BACKING_LAZY_ZERO", "1")
        # Monitored-run tuning: the default 512 KiB write-fault window made each fault very
        # expensive during streaming (up to ~9 ms under load). A 64 KiB window plus a larger
        # readback side-copy window and merged nearby readbacks cut the load-phase stalls.
        # All are overridable with --env or the matching variable.
        env.setdefault("KYTY_WRITE_FAULT_WINDOW_KB", "64")
        env.setdefault("KYTY_READBACK_SIDE_COPY_WINDOW_KB", "256")
        env.setdefault("KYTY_READBACK_MERGE_GAP_KB", "64")
        # Pipeline/program warm-up (docs/PIPELINE-STUTTER.md): persistent translated-program
        # cache, background replay of journaled shaders and pipelines, compute prewarm, and
        # prefetch overlapped with CPU preparation. Run 1 records, run 2 benefits; never
        # combine with FAST_FIRST/LIBRARY (unsafe on AMD / disables prefetch). All overridable.
        env.setdefault("KYTY_PROGRAM_CACHE", "1")
        env.setdefault("KYTY_SHADER_PRECOMPILE", "1")
        env.setdefault("KYTY_PIPELINE_JOURNAL", "1")
        env.setdefault("KYTY_PIPELINE_PREWARM_COMPUTE", "1")
        env.setdefault("KYTY_PIPELINE_PREFETCH", "1")
        env.setdefault("KYTY_PIPELINE_PREFETCH_PROGRAMS", "1")
        env.setdefault("KYTY_PIPELINE_PREFETCH_THREADS", "4")
        env.setdefault("KYTY_PIPELINE_JOURNAL_THREADS", "8")
        env.setdefault("KYTY_SHADER_PRECOMPILE_THREADS", "4")
        env.setdefault("KYTY_PIPELINE_PREWARM_THREADS", "2")
        # Vibration: 50% default (was effectively 70% applied twice). The controller fix
        # applies the setting once and ignores DualSense audio haptics on a DualShock 4.
        env.setdefault("ASTROHYBRID_RUMBLE_SCALE", "50")
        force_sdl_container_joystick_fallback(env)
    for name, value in args.env:
        env[name] = value
    if args.hybrid:
        configure_hybrid_cache(env)
    log(f"== launching {binary}" + (" (hybrid)" if args.hybrid else ""))
    # Negative niceness (higher priority) needs privileges; without them the game
    # still runs, just at the normal level.
    increment = {"abovenormal": -5, "high": -10}.get(args.priority)
    if increment is not None:
        try:
            os.nice(increment)
        except OSError as error:
            log(f"== could not raise priority to {args.priority} ({error}); continuing at the current level")
    os.chdir(run)
    os.execve(binary, [str(binary), *args.extra], env)


def add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--game", default=str(GAME),
                        help="extracted PPSA21567-app folder or standalone .zar (startup files are "
                             "extracted, data/ streams from the archive)")
    parser.add_argument("--hybrid", action="store_true", help="use the Kyty bridge runtime")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="validate the dump and build outputs")
    add_common(p_check)
    p_check.set_defaults(func=cmd_check)

    p_setup = sub.add_parser("setup", help="unwrap and relink the title")
    add_common(p_setup)
    p_setup.add_argument("--fixed-1080p", action="store_true",
                         help="clamp the game's dynamic resolution to 1080p (tier 0) at relink time")
    p_setup.set_defaults(func=cmd_setup)

    p_run = sub.add_parser("run", help="launch the converted title")
    add_common(p_run)
    p_run.add_argument("--env", nargs=2, action="append", default=[], metavar=("NAME", "VALUE"))
    p_run.add_argument("--direct-audio", action="store_true",
                       help="route the game's stream to the default sink, bypassing filter chains")
    p_run.add_argument("--audio-sink", default="", help="PipeWire sink name for --direct-audio")
    p_run.add_argument("--exe", default="AstroBot",
                       help="runtime variant to launch (AstroBot, AstroBot-NonRT, AstroBot-Ultrawide, ...)")
    p_run.add_argument("--priority", choices=("normal", "abovenormal", "high"), default="normal",
                       help="raise the game's scheduling priority (abovenormal/high may need privileges)")
    p_run.add_argument("extra", nargs=argparse.REMAINDER)
    p_run.set_defaults(func=cmd_run)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
