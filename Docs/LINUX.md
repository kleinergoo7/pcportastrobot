# Linux build and run

Status: the native Linux hybrid runtime boots to the title screen, reaches the
worldmap and the Crash Site tutorial, and renders through Kyty's Vulkan stack.
The test machine is a CachyOS/Arch desktop with an AMD Radeon RX 9070 XT
(RADV) and a Valve Steam Controller. The Windows build remains untouched.

## Requirements

- x86-64 Linux with Vulkan 1.3+ (RADV or the NVIDIA driver).
- GCC/Clang with C++20, CMake 3.22+, Ninja, Python 3.9+.
- Clang is required for the Kyty U59 tree; its Vulkan-Hpp code does not compile
  with GCC 16.
- SDL's X11/Wayland/audio development files if the bundled dependencies are not
  used. AnyPS5's default build uses its submodules.
- Your own decrypted Astro Bot PPSA21567 dump, version 01.019.000 is tested.
  Extract it as `Game/PPSA21567-app`; game files are never committed.
- About 200 GB free for the dump plus both build trees.

## One-shot hybrid build

```sh
Tools/linux/build.sh hybrid
```

This applies the pinned AnyPS5 + Kyty patches, builds the patched AnyPS5 system
libraries, builds `kyty_gpu.so`, relinks the title (if `Game/PPSA21567-app` is
present) and lays out `Build/RunHybrid`.

Then launch:

```sh
Tools/linux/run.sh run --hybrid
# or the GUI
Tools/linux/launch-gui.sh
```

## Baseline (AnyPS5's own renderer)

```sh
Tools/linux/build.sh stock
Tools/linux/run.sh setup --game Game/PPSA21567-app
Tools/linux/run.sh run
```

The baseline confirms the dump, relinker, Vulkan driver and input before the
Kyty bridge is added. It is much slower than the hybrid and is not the playable
target.

## Manual stages

```sh
Tools/linux/prepare-anyps5.sh patched
Tools/linux/build-anyps5.sh Build/anyps5-hybrid
Tools/linux/prepare-kyty.sh patched
Tools/linux/build-kyty.sh
Tools/linux/run.sh setup --game Game/PPSA21567-app
Tools/linux/run.sh setup --hybrid --game Game/PPSA21567-app
```

`prepare-anyps5.sh` applies `Source/anyps5/*.patch` and then
`Source/anyps5-linux/*.patch`. `prepare-kyty.sh` applies
`Source/kyty-hybrid/*.patch` and `Source/kyty-hybrid-linux/*.patch`.

## Layout

```text
Build/anyps5/                 stock AnyPS5 build tree
Build/anyps5-hybrid/          patched AnyPS5 build tree
Build/kyty-clang/             Kyty build tree
Build/kyty-gpu/kyty_gpu.so    hybrid GPU shared library
Build/elf-input/              unwrapped eboot and bundled modules
Build/Run/                    base runtime (AstroBot, libs/, app0/)
Build/RunHybrid/              hybrid runtime (Kyty graphics, patched kernel)
Tools/AnyPS5/                 pinned AnyPS5 checkout (ignored)
Tools/KytyPS5-jetsku/         pinned Kyty checkout (ignored)
Game/PPSA21567-app/           extracted dump (ignored)
```

## How the hybrid is wired

- `kyty_gpu.so` exports the 82 graphics NIDs (plus the two AnyPS5 HDR calls) that
  the game imports from `libSceAgc`, `libSceAgcDriver` and `libSceVideoOut`.
  Those three run-directory libraries are symlinks to it.
- The kernel memory NIDs are not in the ELF global scope: `libkernel.prx` reaches
  them through `KytyGpuGetNid`, so they cannot shadow libkernel's own exports.
- `libkernel.prx` is moved ahead of the graphics libraries in the executable's
  `DT_NEEDED` order for the same reason.
- `libkernel.prx` receives the game's guest memory through the AnyPS5 donation
  API; Kyty adopts the ranges as free space before it starts its renderer.
- AnyPS5's APR reads use a staging buffer because a `read(2)` into a
  Kyty-protected page returns `EFAULT` instead of taking the fault handler.
- `libAstroHybridHost.prx` supplies the event-queue, guest-memory and pad
  callbacks to Kyty.

## Audio routing

PipeWire can restore the game's stream into a desktop filter sink such as JamesDSP or a virtual
surround chain. Those filters add latency and make the audio sound late even when the game's own
audio queue is small (the AudioOut2 trace shows about 53 ms unread in the tested build).

`astrohybrid.py run --direct-audio` (and the GUI's Graphics page, which enables it by default) starts
`Tools/linux/route-audio.py`. That helper waits for the game's PipeWire client, disconnects it from
the filter sink and links `AstroBot:output_FL/FR` directly to the default sink. Pass
`--audio-sink <name>` (or fill the sink field in the GUI) to select a specific sink. The helper is a
no-op when `pactl`/`pw-link` are absent.

For a quick manual check while the game is running:

```sh
pactl list short sink-inputs
pw-link -l | grep -A2 AstroBot
```

`ASTROHYBRID_FPS_LOG=1` prints the window's per-second `frame=… fps=…` line to stderr, which is useful
for finding frame-rate drops in a long run.

## FSR upscaling (optional, off by default)

Two upscalers are available, both opt-in. They are alternatives: pick one.

| Option | Switch | State |
|---|---|---|
| FSR 4.1.2 | `ASTROHYBRID_FSR=fsr4` (or legacy `ASTROHYBRID_FSR4=1`) | works; verified in game |
| FSR 3.1 | `ASTROHYBRID_FSR=fsr3` | works; verified in game |

FSR 3.1 is the lighter option: plain fp32 compute, no cooperative-matrix or
float8 requirements, so it runs on devices FSR 4.1.2 excludes. Build it with
`FSR3_SDK_DIR=... DXC=... Tools/fsr3/build.sh`, which compiles all 64 shader
permutations per pass and stages `Build/fsr3/libamd_fidelityfx_fsr3_vk.so`.
The launcher exposes both under **Graphics -> Upscaling** when they are staged.

### FSR 3.1 frame generation (not working)

The provider builds, both contexts are created, the swapchain is wrapped, and the
runtime presents through it without fault: a 45 s run presented ~3000 frames, and
the rate line reports `fg_presented` next to the rendered frame number.

Nothing is generated. Reading AMD's swapchain shows why: generation is driven by
`frameGenerationCallback` in `ffxConfigureDescFrameGeneration`, and with no
callback (or registered command list) `runInterpolation` is false, so the wrapper
presents 1:1 above.

What is already established, so it is not re-derived:

- `ffxDispatch` returns 0 for prepare, optical flow and frame interpolation.
- The interpolation runs on the **game queue** (`presentInfo.interpolationQueue =
  presentInfo.gameQueue`), so the graphics/compute family split is not a problem
  for the images handed in.
- The pipeline capability `ComputeDerivativeGroupLinearKHR` needs the matching
  device feature, not just the extension; it is now enabled when an FSR provider
  is selected.
- The three dispatch resources must carry their `VkImageLayout` in
  `FfxApiResource::state`, not 0.

A generation callback has been implemented but never exercised: running it can
hang the GPU, which resets the desktop on this machine, so it stays off until it
is tested somewhere that can tolerate that.

## FSR 4.1.2 details

The Linux port can replace the game's final temporal upscale with FSR 4.1.2 on
RADV. It is opt-in and off by default.

- Build the GPL-3.0-only provider from the custom FidelityFX SDK:
  `FSR4_SDK_DIR=/path/to/FidelityFX-SDK-2.4.0-custom Tools/fsr4/build.sh`.
  Outputs `Build/fsr4` (provider `.so`s plus assets extracted from the user's
  signed AMD DLL; nothing under `Build/` is committed).
- FSR requires a Kyty build with the
  [optional Linux FSR hook](../Source/kyty-hybrid-linux/optional/0004-feat-linux-opt-in-FSR-4-1-2-upscale.patch).
  The default Linux build applies the patches in the parent directory. Use the source checkout for the provider build scripts.
- Enable it in the launcher (**Graphics → Upscaling → FSR 4.1.2 - FidelityFX
  (experimental)**) or with `ASTROHYBRID_FSR4=1 Tools/linux/run.sh run --hybrid`.
  The launcher checks for both `libamd_fidelityfx_loader_vk.so` and
  `libamd_fidelityfx_upscaler_vk.so` under `Build/RunHybrid/fsr4`. The provider
  checks GPU support and loads its assets when the game runs.
- `ASTROHYBRID_VIDEOOUT_1080P=1` (set it on the run command; the Linux CLI has
  no dedicated switch yet) selects the game's native 1920x1080 video-out and
  temporal target. Combined with a 33pct internal variant it makes the guest
  render at 1280x720 and upscale to a genuine 1920x1080 temporal target with FSR,
  with no image clamp or remap. The old `--fixed-1080p` relink option is a
  separate DRS clamp, not this path. See
  [NATIVE_1080P_BREAKTHROUGH.md](NATIVE_1080P_BREAKTHROUGH.md). Without it the
  game keeps its own dynamic output tier.
- The legacy `ASTROHYBRID_FSR4_TARGET=1` image-clamp path is superseded by the
  native target patch and is no longer needed.
- Other switches: `ASTROHYBRID_FSR4_MV_SIGN`, `_PRE_EXPOSURE`, `_NEAR`/`_FAR`,
  `_SHARPEN`, `_PASSLOG`, `_ALLOW_1TO1` (see `Source/fsr4/README.md`).
- Tested on the RX 9070 XT: stable images; Crash Site 60 s samples around
  53 FPS mean (56 median), roughly neutral against the game's own upscale because
  the scene is partly CPU-bound. The launcher option stays off by default.

## Internal resolution variants

Setup writes one executable per render scale. The size is derived from the game's
128×72 render block and the percentage, so nothing is hand-written:

| Variant suffix | Internal render | Typical use |
|---|---|---|
| `-25pct` / `-NonRT-25pct` | 576p (1024×576) | maximum performance |
| `-33pct` / `-NonRT-33pct` | 720p (1280×720) | default FSR input, pairs with native 1080p output |
| `-50pct` / `-NonRT-50pct` | 1080p (1920×1080) | 1:1, pairs with 4K two-step upscale |
| `-67pct` / `-NonRT-67pct` | 1440p (2560×1440) | high internal resolution |

`NonRT` is the faster non-tiled lighting variant. Old names such as
`AstroBot-NonRT-720p` are **gone**; use `AstroBot-NonRT-33pct` instead. A launcher
shortcut that still names `720p` must be updated.

The native 1080p output path (`ASTROHYBRID_VIDEOOUT_1080P=1`) is independent of the
internal scale: pick `-33pct` for 720p→1080p FSR, or `-25pct` for a larger upscale.

## Performance defaults (Linux)

The launcher sets these when it starts the game; all are environment overrides, so
`KYTY_X=0` reverts one for a run:

- Write tracking: `KYTY_UFFD_WP=1` (userfaultfd), `KYTY_FAST_BACKING_TRANSFERS=1`,
  `KYTY_GUEST_BACKING_LAZY_COMMIT=1`, `KYTY_GUEST_BACKING_LAZY_ZERO=1`.
  `KYTY_UFFD_WP` is marked experimental in the source; roll back with
  `KYTY_UFFD_WP=0 KYTY_FAST_BACKING_TRANSFERS=0` if a title shows memory
  corruption.
- Windows: `KYTY_WRITE_FAULT_WINDOW_KB=64`, `KYTY_READBACK_SIDE_COPY_WINDOW_KB=256`,
  `KYTY_READBACK_MERGE_GAP_KB=64`, `KYTY_READBACK_EAGER_WRITES=1`.
- Warm-up caches: `KYTY_PROGRAM_CACHE=1`, `KYTY_SHADER_PRECOMPILE=1`,
  `KYTY_PIPELINE_JOURNAL=1`, `KYTY_PIPELINE_PREWARM_COMPUTE=1`,
  `KYTY_PIPELINE_PREFETCH=1`. The first run records, later runs benefit; set them
  to `0` if a driver/codegen change makes the cache stale.

These defaults were measured at 1280×720 with FSR 3.1.6: ~54 fps / 754 ms GPU
versus the game's own TAA at ~48 fps / 899 ms. A 120 s run at 1280×720 → native
1920×1080 with FSR 4.1.2 stayed on `temporal 1280x720 -> 1920x1080` with a 1:1
blit and no crash or memory corruption, so they remain the default.

## What is not in the Linux build

- NVIDIA DLSS Super Resolution, DLSS Frame Generation and Reflex. Those are
  Windows/NVIDIA runtime features; the Linux build uses the game's own temporal
  upscale by default, with the optional FSR 4.1.2 mode above.
- The WPF launcher. `AstroHybrid.App` stays the Windows app; the Linux launcher
  is `AstroHybrid.App.Avalonia`.
- The Windows-only game byte patches (fixed 1080p etc.) can be applied later
  through the relinker's `--patches` option.

## Troubleshooting

- `kyty_gpu.so ... cannot allocate memory in static TLS block`: libkernel loads
  the already-mapped shim through `dl_iterate_phdr`; if you launch the game from a
  wrapper that clears the global scope, keep `libs/libSceVideoOut.prx` as a
  normal `DT_NEEDED` symlink.
- `APR: read failed`: the Linux APR path stages reads; make sure the patched
  `libkernel.prx` from `Build/anyps5-hybrid` is installed, not the stock one.
- `APS5_GPU_ENGINE=kyty` is set by `astrohybrid.py run --hybrid`; launching
  `Build/RunHybrid/AstroBot` by hand needs it and `KYTY_GPU_HOST_MODULE`.
- Unplugging and reconnecting a controller is not detected inside a container:
  SDL only recognises a container through `/run/host/container-manager`, and
  otherwise uses its udev joystick monitor, which does not deliver `ADDED`
  events there (removal still works). The launcher sets
  `SDL_JOYSTICK_DISABLE_UDEV=1` when it sees `/run/.containerenv`, `/.dockerenv`
  or `/run/host/container-manager`, which switches SDL to its inotify/mtime
  fallback and makes hot-swap work. Set that variable yourself if you launch the
  game without `astrohybrid.py`.
- Audio sounds late: check `pw-link -l` for `AstroBot -> jamesdsp_sink` or another filter sink and
  use `--direct-audio` (or the GUI's Audio option). `route-audio.py --sink <name>` can move a running
  stream.

## Upstream work

The Linux changes are prepared as three PR tracks:

- `pcportastrobot-linux` — build scripts, runtime layout, setup, Avalonia
  launcher and documentation.
- `AnyPS5` — guest-arena donation support, the Linux `dlopen` host-module path,
  `KytyGpuGetNid`, and the APR staging fix.
- `KytyPS5` — optional `kyty_gpu.so` embedding target, Linux guest-range
  adoption, `dlopen` host loading and the build fixes.

No game files or user-specific paths are part of any patch series.
