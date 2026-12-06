# Astro Bot FSR 4 Resolution Investigation — Complete Findings

This document records, from scratch, everything that was learned while trying to run
**Astro Bot (PPSA21567)** under the **Kyty / AstroHybrid** PS5 emulator on Linux with
**FSR 4** and a "real 1280x720 → 1920x1080" pipeline.

It is written so someone with no prior context can follow the whole story: what the
resolution terms mean, what was attempted, what each attempt proved, and where the project
currently stands.

---

## 1. The goal (what "success" means)

The requested end state:

- The game renders its 3D scene internally at a **fixed 1280x720**.
- It is upscaled by **FSR 4** (HelixSR's `HLX FSR 4` DLL through the FFX Vulkan bridge) to a
  **fixed 1920x1080** output.
- The game's **own video-out buffer is genuinely 1920x1080** (not 3840x2160, not 2432x1368,
  no dynamic resolution).
- Provable from the log:
  ```
  VIDEOOUT buffer: 1920x1080
  temporal 1280x720 -> 1920x1080 ... FSR 4
  ```
- **No image-clamp / crop tricks** (i.e. do not silently shrink or crop the game's 4K target
  to fake a 1080p result).

"Only start a new run if the old run is killed" was also a standing rule.

---

## 2. Vocabulary (so the rest is understandable)

There are three different "resolutions" in play. Mixing them up is the root of most of the
confusion, so they are named explicitly here.

| Term | What it is | Where it lives |
|---|---|---|
| **Internal render size** | The resolution the 3D scene is actually rasterised at (the "color texture"). | The game's DRS tier tables / switch cases. |
| **Temporal target** | The surface the temporal upscaler (FSR 4 / game TAA) writes into. This is what the log's `temporal [in -> target]` prints. | The game's render-target allocation; in Kyty it comes from the guest register `CB_COLOR0_ATTRIB2`. |
| **Video-out buffer** | The final buffer handed to the display / flip chain. | `VideoOutSetBufferAttribute2` / the video-out surface. |

Additional terms:

- **DRS (Dynamic Resolution Scaling):** the game lowers the render resolution when the GPU is
  slow and raises it when there is headroom. Astro Bot uses five tiers whose sizes are
  `1920x1080, 2432x1368, 2432x1368, 3328x1872, 3840x2160`. The tier is selected by a
  controller object in guest memory (`drs_index`).
- **AGC / PM4 / DCB:** PS5 GPU command submission. The game writes a command buffer (DCB) of
  PM4 packets; Kyty's command processor parses them and sets up Vulkan state. The render-target
  size is carried as a register write in that buffer.
- **FSR 4 / HelixSR:** the upscaler. Kyty's `fsr4.cpp` recognises the game's temporal-upscale
  pass and replaces it with an FSR 4 dispatch.
- **Host VA vs guest VA:** Kyty runs the relinked game executable directly at low virtual
  addresses (e.g. `0x6a11f0`, `0x8a38c0`). Data structures the game allocates live in a large
  region around `0x300000000`–`0x340000000`. Host buffers the GPU renders into appear around
  `0x5_0000_0000`. This matters when reading memory from outside.

---

## 3. Environment

- OS: Linux (Fedora-based distrobox), AMD **RX 580** (`RADV POLARIS10`).
- Kyty tree: `pcportastrobot/Tools/KytyPS5-jetsku` (branch `fsr-hook-rebased`).
- Game machine setup: `pcportastrobot/Tools/linux/astrohybrid.py` + `patch_game.py`.
- Game ROM: `/mnt/hdd/roms/ps5-roms/astrobotPPSA21567.zar` (45 GB, ext4).
- Running variant: `pcportastrobot/Build/RunHybrid/AstroBot-NonRT-720p` (relinked executable,
  "non-RT" lighting + real 720p DRS tiers).
- Staged runtime: `pcportastrobot/Build/RunHybrid/libs/kyty_gpu.so` (must be copied from
  `Build/kyty-gpu/kyty_gpu.so` after every rebuild).
- FSR 4 DLL: `pcportastrobot/Build/fsr4-dlls/helix/amd_fidelityfx_upscaler_vk.dll` through
  `Build/RunHybrid/fsr4/libamd_fidelityfx_loader_vk.so` (local `ffx-vk-linux` bridge with CRT /
  `memcpy` / `CreateFileW` fixes).
- Root is available (`sudo`). This matters: **non-root `ptrace` is blocked**, but root `gdb -p`
  works. Hardware `perf` breakpoints do **not** work even as root (see §7.6).

Useful commands:

```bash
# Rebuild the emulator and stage it
KYTY_PGO=0 bash pcportastrobot/Tools/linux/build-kyty.sh
cp -f pcportastrobot/Build/kyty-gpu/kyty_gpu.so pcportastrobot/Build/RunHybrid/libs/kyty_gpu.so

# Regenerate the game variants from the base relinked ELF
python3 pcportastrobot/Tools/linux/astrohybrid.py setup --hybrid \
  --game /mnt/hdd/roms/ps5-roms/astrobotPPSA21567.zar

# Run the correct (non-corrupt) 720p -> 4K FSR4 pipeline with a genuine 1080p video-out
cd pcportastrobot
ASTROHYBRID_FG=0 KYTY_FG=0 \
ASTROHYBRID_FSR=fsr4 \
ASTROHYBRID_VIDEOOUT_1080P=1 \
ASTROHYBRID_RESOLUTION_STATS=1 \
FFXVK_DLL_DIR=$PWD/Build/fsr4-dlls/helix \
  bash Tools/linux/run.sh run --hybrid --exe AstroBot-NonRT-720p
```

Kill a running instance safely (a `pgrep -f AstroBot` loop can match its own shell):

```bash
ps -eo pid,comm | awk '$2 ~ /^AstroBot/ {print $1}' | while read p; do kill -TERM "$p"; done
```

---

## 4. What the pipeline actually looks like

From the logs and from disassembly, Astro Bot's frame works roughly like this:

```
3D scene ──► internal render target (1280x720 after the 720p patch)
                     │
                     ├─► temporal pass A: 1280x720 -> 3840x2160   (the "final" pass; FSR 4 hooks this)
                     └─► temporal pass B: 1280x720 -> 2432x1368   (scene/DRS pass; "Game TAA")
                                       │
                                       ▼
                              final composition / video-out
```

Key observations:

- In a normal run, **both** a `3840x2160` FSR 4 pass and a `2432x1368` Game TAA pass exist.
  `resolutionStats` reports one of them (the most recent sample), which is why the log can flip
  between `-> 3840x2160, FSR 4` and `-> 2432x1368, Game TAA`.
- The `3840x2160` target is the one FSR 4 actually replaces. The game's 4K target is **not**
  derived from the video-out size.
- The internal color texture is genuinely `1280x720` because the DRS tier tables/switch cases
  were rewritten to `1280x720` (`patch_game.py`, §5.1).

Native log excerpt (correct image, no clamp):

```
VIDEOOUT status: resolution=1 ctx=1920x1080 attribute3=0x0 force1080p=1
VIDEOOUT buffer: 1920x1080 pitch_in_pixel=0 format=0x8100000000000000 tiling=0
Resolution 10s: temporal [1280x720 -> 3840x2160, FSR 4 (requested FSR 4),
                color texture 1280x720, target 3840x2160, samples ...];
                video-out 1920x1080 -> picture 1806x1016 (linear blit); swapchain ...
FSR4: dispatched ... (frame=... 1280x720 -> 3840x2160 fg_presented=0)
```

So: **internal render 720p ✅, FSR 4 ✅, video-out 1080p ✅, temporal target 4K ❌.**

---

## 5. Game-side patches (`Tools/linux/patch_game.py`)

The Linux patcher applies the same byte patches the Windows AstroHybrid launcher applies to the
relinked executable, and also writes the Linux variants (`AstroBot-720p`, `AstroBot-504p`,
`AstroBot-NonRT-720p`, …).

### 5.1 Internal render = 1280x720 (works)

`TIER720P_SITES` rewrites the game's DRS tier **render-input** sizes to `1280x720`:

- switch-case return/jump sequences for tiers 0/3/4 and 1/2,
- the int32 tier width/height tables (3 copies each),
- plus the float tier widths and a uint16 tier table.

A comment in the original Windows source (`RenderResolutionPatcher.cs`) is important:

> "PR #231 identified the tier-0 switches and tables. … while leaving the temporal output and
> its history arrays under the game's control."

That is: this mechanism deliberately changes the **internal render size**, **not** the temporal
target. The internal render becoming 720p (verified: `color texture 1280x720`) is the working
part.

### 5.2 Output/base-resolution attempts (no effect on the temporal target)

Several additional patches were added while hunting the target:

| Patch | Site | Result |
|---|---|---|
| uint16 tier table → 1920x1080 | VA `0x8b14fe8`/`0x8b14ff2` | no change to target |
| renderer resolution seed `movabs {3840,2160}` → `{1920,1080}` | VA `0x6b2deb` (also `0x77cdf9b`, `0x784de6f`) | **changed the game's video-out request to 1920**, not the temporal target |
| size loads at `0x8a46ae`/`0x8a46b5` (`+0x1e88`/`0x1e8c`) → 1920/1080 | video-out sizing path | video-out only |
| float tier widths / base output pair `3840.0,2160.0` → `1920.0,1080.0` | — | no change to target |

The `movabs` seed is worth remembering: it proves the video-out size and the temporal target are
fed by **different** values.

### 5.3 Tier-selection patch (upstream "Fixed 4K" mechanism)

The Windows source has `Fixed4KSites`, which pins the game's **published render tier** to tier 4
(4K). Experimentally, forcing that tier immediate to other values:

| Forced immediate | Observed temporal target |
|---|---|
| 0 or 1 | 2432x1368 (FSR 4 drops to "Same TAA") |
| 2, 3, 4 | 3840x2160 |

So the tier-selection patch does **not** give 1920x1080; it only toggles between the 4K path and
the 2432 path. This was reverted and is **not** part of the current variants.

---

## 6. Emulator-side (Kyty) findings

### 6.1 Video-out is genuinely 1080p

`videOut.cpp` / `VideoOutSetBufferAttribute2` (around line 1838) forces the guest surface to
1920x1080 when `ASTROHYBRID_VIDEOOUT_1080P=1` and the game asks for >= 3840x2160. Combined with
the `movabs` seed patch, the game's own request is also 1920x1080. Log:
`VIDEOOUT buffer: 1920x1080`. This part is real.

### 6.2 Reporting the output resolution does not change the target

`VideoOutGetOutputStatus` reports `resolution` (1 = 1080p is what we send). A diagnostic env
`ASTROHYBRID_VIDEOOUT_RES` was added to force `resolution` to `1` or `2`. **Neither value changed
the temporal target** (still 3840x2160). The game does not derive its render target from the
video-out status enum.

### 6.3 Where the temporal target size really comes from

`src/graphics/host_gpu/renderer/colorRenderTarget.cpp`:

```cpp
width  = rt.attrib2.width  + 1;
height = rt.attrib2.height + 1;
...
desc.info.extent = {width, height, depth};
desc.type        = TextureCache::BindingType::RenderTarget;
```

`rt.attrib2` is the guest `CB_COLOR0_ATTRIB2` register. Kyty parses it in
`src/graphics/guest_gpu/command_processor/pm4Handlers.cpp` (~line 3021):

```cpp
attrib2.height = KYTY_PM4_GET(value, CB_COLOR0_ATTRIB2, MIP0_HEIGHT); // bits 0..13
attrib2.width  = KYTY_PM4_GET(value, CB_COLOR0_ATTRIB2, MIP0_WIDTH);  // bits 14..27
attrib2.num_mip_levels = KYTY_PM4_GET(value, CB_COLOR0_ATTRIB2, MAX_MIP); // bits 28..31
```

Register offset `CB_COLOR0_ATTRIB2 = 0x3B0` (`pm4.h`). So the packed value for 3840x2160 is:

```
(height-1) | ((width-1) << 14) = 2159 | (3839 << 14) = 0x03BFC86F
```

and for 2432x1368 it is `0x025FC557`, for 1920x1080 `0x01DFC437`.

**Live memory scan** of the running game found 95–293 copies of the packed `0x03BFC86F` in guest
command buffers around `0x3144…`, for example:

```
0x314412d08: ... 00 00 00 00 | a8 03 00 00 | 00 00 00 00 | b0 03 00 00 |
             6f c8 bf 03 | b8 03 00 00 | 00 c0 c6 09 ...
```

i.e. a register-write sequence with offsets `0x3A8`, `0x3B0 = 0x03BFC86F`, `0x3B8`. The packed
2432 value `0x025FC557` appears in the same kind of buffers. This is the **guest CPU code**
writing the render-target size; finding that code is the key to a clean 1080p target.

### 6.4 The DRS controller (real object, but it does not size the final target)

Disassembly of the DRS/budget code (`0x6a7bf5`):

```asm
mov 0xeb8236c(%rip), %r15      # 0xF229F68  -> DRS controller object
```

The shipped hang-trace probe `kDefaultDrsProbe = 0xee29f68` is for Astro Bot **01.018** and is
`0x400000` too low for this 01.019 relinked build; the correct global VA is **`0xF229F68`**. It
points at e.g. `0x300969da0`; `[obj+0x0c]` is the resolution index.

The index→resolution table is at VA `0x92500a0` (stride 0x20), storing **pixel counts** at
`+0x08`:

| index | pixel count | resolution |
|---|---|---|
| 0 | 2,073,600 | 1920x1080 |
| 1 | 3,326,976 | 2432x1368 |
| 2 | 3,326,976 | 2432x1368 |
| 3 | 6,230,016 | 3328x1872 |
| 4 | 8,294,400 | 3840x2160 |

Experiment: pinning the live controller's `[+0x0c]` to 0 (thousands of writes over ~25 s) did
**not** change the temporal target — it stayed 3840x2160. So the DRS index controls the internal
render selection/budget, not the final temporal target allocation.

### 6.5 The image remap (`FindImage`) — produces the log, but corrupts the frame

`src/graphics/host_gpu/renderer/cache/textureCache.cpp`, inside `TextureCache::FindImage`, behind
`ASTROHYBRID_FSR4_TARGET`:

```cpp
if (target_clamp && desc.type == BindingType::RenderTarget &&
    desc.info.pixel_format == vk::Format::eR16G16B16A16Sfloat &&
    ((w==2432 && h==1368) || (w==3328 && h==1872) || (w==3840 && h==2160))) {
    desc.info.extent.width  = 1920;
    desc.info.extent.height = 1080;
}
```

Enabling this (temporarily also via `ASTROHYBRID_VIDEOOUT_1080P`) produces exactly the desired
log:

```
VIDEOOUT buffer: 1920x1080
temporal [1280x720 -> 1920x1080, FSR 4 (requested FSR 4), color texture 1280x720,
          target 1920x1080, samples ...]
FSR4: dispatched ... 1280x720 -> 1920x1080
TARGETREMAP 2432x1368 -> 1920x1080
```

**But the frame is badly corrupted** (mostly black/white, content only in a corner). Reason:

- The game's pipeline still uses 4K coordinates, sizes, and sample rects. The final composition
  and post-process read the resized buffers with 4K assumptions.
- The remap also collapses the shared backing: the 2432 and 3840 views alias one allocation, so
  resizing the 2432 descriptor effectively shrinks the final surface too.
- Restricting the remap to `RenderTarget` + `R16G16B16A16_SFLOAT` (excluding 8-bit UI/atlas
  textures) reduced the set of resized images but did **not** remove the corruption, because the
  rest of the engine is still 4K-sized.

So this path satisfies the *log line* but violates "no clamp/crop" in spirit and produces a
broken image. It is **off by default** in the current tree.

### 6.6 Viewport hypothesis was tested and ruled out as the crop cause

`src/graphics/host_gpu/renderer/renderDraw.cpp`, `MakeDynamicViewport`:

```cpp
viewport.x = guest.xoffset - guest.xscale;
viewport.width = guest.xscale * 2.0f;   // comes from the guest, not the image
...
scissors[i] = clamp_scissor(planned->scissors[i], framebuffer_extent);
```

A safety net `VIEWFIT` was added: if a guest viewport exceeds the actual framebuffer, scale it to
fit and log `VIEWFIT framebuffer=... guest_view=...`. In the 720p→1080p FSR 4 path it **never
fired** (the temporal target is written by a compute dispatch, which has no viewport). So the
corruption is not a viewport crop; it is incompatible 4K assumptions in the rest of the pipeline.

### 6.7 Runtime tracing methods and why they failed

| Method | Outcome |
|---|---|
| non-root `gdb -p` | `Operation not permitted` (ptrace blocked) |
| root `gdb -p` + watchpoint | attaches, but stopping the process destabilises Kyty; all threads exit (Kyty uses `SIGSEGV` for guest page faults) |
| in-process `mprotect(PROT_READ)` + `SIGSEGV` handler (one-shot) | only caught the first fault on the page (not `out_w`); page is shared |
| trap-and-rearm with `TF` single-step | replaced Kyty's signal handlers → game crash |
| `perf_event_open` hardware write breakpoints (4 addrs, inherit, new-TIDs) | **never fired**, even on a known hot write in a controlled test program → hardware breakpoints unavailable in this container/kernel |
| `GuestProbe` / `ArmWriteWatch` (existing diagnostic) | Windows-only; on Linux `ArmWriteWatch` is a no-op stub |

Conclusion: there is currently **no working runtime write-watch** for the guest render-size
source in this environment.

---

## 7. Chronological timeline (condensed)

1. Forked `pcportastrobot`, ported Jetsku/KytyPS5 PR #126 (mesh-shader skip for RX 580/Polaris),
   added direct `.zar` streaming (materialize at startup, stream the rest).
2. Added FSR 4 (HelixSR) through the `ffx-vk-linux` PE/ABI bridge; confirmed FSR 4 works on the
   RX 580.
3. Added resolution logging (`VIDEOOUT init/buffer/status`, `TARGET:`, `Resolution 10s`,
   `summarize_resolution.py`).
4. Made the video-out buffer genuinely 1920x1080 (`ASTROHYBRID_VIDEOOUT_1080P`) and drove the
   game's own video-out request to 1920 via the `movabs {3840,2160}` seed patch.
5. Discovered the temporal target is still 3840x2160 (and a second 2432x1368 pass), and began
   hunting its source.
6. Patched every static 3840/2160 representation found (int32/float/uint16 tables, size loads,
   seeds). None changed the temporal target.
7. Tried tier-selection patches (upstream Fixed4K infrastructure → tiers 0–4). Only swapped
   between 2432 and 3840; no 1080.
8. Used `sudo gdb` watchpoints; the game destabilised/crashed.
9. Implemented in-process page-protect and trap-and-rearm watchers; both failed or crashed.
10. Found and used Kyty's hang-trace DRS probe; corrected the probe VA to `0xF229F68`; pinned the
    DRS index at runtime; target unchanged.
11. Scanned live memory: found the packed `CB_COLOR0_ATTRIB2` values in guest command buffers
    (`0x03BFC86F` = 3840x2160, `0x025FC557` = 2432x1368), confirming the guest writes the size.
12. Enabled the `FindImage` target remap to demonstrate the desired log; it worked on paper but
    produced major graphical corruption.
13. Restricted the remap to render targets of the HDR format; corruption persisted.
14. Added and tested a viewport fitting safety net; it never triggered, ruling out viewport crop.
15. Reverted the remap-by-default so the shipped configuration is visually correct.

---

## 8. Current state (what is true right now)

Correct, non-corrupt configuration (default):

- Internal render: **1280x720** ✅ (DRS tier tables rewritten).
- FSR 4: **active** ✅ (`FSR4: dispatched ...`).
- Video-out buffer: **1920x1080** ✅ (genuine; game request also 1920).
- Temporal target: **3840x2160** ❌ (the objective wanted 1920x1080).

Evidence (`/tmp/opencode/cleanfinal.log`):

```
VIDEOOUT buffer: 1920x1080 pitch_in_pixel=0 format=0x8100000000000000 tiling=0
temporal [1280x720 -> 3840x2160, FSR 4 (requested FSR 4), color texture 1280x720,
          target 3840x2160, samples 3]
FSR4: dispatched 28 time(s) in 1000 ms (frame=438 1280x720 -> 3840x2160 fg_presented=0)
TARGETREMAP events: 0
```

Diagnostic-only (produces the desired log but corrupts the image):

```
ASTROHYBRID_FSR4_TARGET=1  ->  temporal 1280x720 -> 1920x1080, FSR 4
                               (major graphical corruption)
```

---

## 9. Why the strict goal is not yet met

The game intentionally allocates its temporal/composition target at a fixed **3840x2160**
surface, independent of:

- the video-out buffer size (proven: 1080p video-out does not move it),
- the reported output resolution enum (proven: 1 and 2 both give 4K),
- the DRS index (proven: pinning to 0 leaves it at 4K),
- all static 3840/2160 literals/tables/seeds found in the binary (proven: patched, no effect).

The size is written by **guest CPU code** into `CB_COLOR0_ATTRIB2` in command buffers. To get a
coherent 1920x1080 temporal target, that guest code/struct must be patched so that the render
target, the viewport/scissor, the post-process, and the constant buffers all become 1080p
together. Resizing only the image (the `FindImage` remap) satisfies the log but breaks the frame
because the rest of the engine still assumes 4K.

The blocker is **observability**: no working runtime write-watch exists in this container
(ptrace destabilises Kyty; perf hardware breakpoints do not fire; the built-in probe is
Windows-only). Without it, locating the single guest instruction that supplies 3840 is a large
static reverse-engineering effort with many false positives (28 candidate `shl 0xe` packers, no
static packed constant because the value is computed at runtime).

---

## 10. Recommended next steps

If the strict "temporal 1280x720 -> 1920x1080, no clamp" goal must be met:

1. **Get a working write-watch.** Two viable options:
   - Run the emulator with a host that allows hardware breakpoints (native host kernel where
     `perf_event_open` / `ptrace` hardware debug registers work), or
   - Port `GuestProbe::ArmWriteWatch` to Linux (set DR0–DR3 via `PTRACE_POKEUSER` from a
     dedicated supervisor thread, forwarding signals to Kyty), then watch the known DCB address
     `0x314412d08` **before** the game builds the command buffer.
2. With the writer's guest PC in hand, disassemble that function, find the width/height source
   (likely a renderer-config field or a `w*scale` computation), and patch it so the game itself
   emits `0x01DFC437` (`CB_COLOR0_ATTRIB2` for 1920x1080) for the final target.
3. Verify with the clean run command (no `ASTROHYBRID_FSR4_TARGET`) that the log shows
   `temporal 1280x720 -> 1920x1080, FSR 4` **and** the frame is not corrupt.

If the strict goal is not required, the current default is the correct, honest configuration:
real 720p internal render, real FSR 4, real 1920x1080 video-out, no clamp, no corruption — with
the game's temporal target at 4K.

---

## 11. Files touched and relevant commits

Game patches / tooling (repo `pcportastrobot`):

- `Tools/linux/patch_game.py` — tier tables, float/uint16 tables, size loads, `movabs` seed.
- `Tools/linux/astrohybrid.py` — setup/run plumbing (`--game .zar`, env).
- `Tools/linux/summarize_resolution.py` — extracts resolutions + upscaler from logs.
- `Tests/test_internal_size.py` — patch contract tests (5 tests, green).

Emulator (`Tools/KytyPS5-jetsku`, branch `fsr-hook-rebased`):

- `src/graphics/presentation/videoOut.cpp` — 1080p video-out override; `resolution` diagnostic;
  `VIDEOOUT` logging.
- `src/graphics/host_gpu/renderer/fsr4.cpp` — FSR 4 hook, pass gate, `target_1080p`,
  `TEMPCB`/dispatch logging; accepts a native 1920x1080 target.
- `src/graphics/host_gpu/renderer/cache/textureCache.cpp` — `FindImage` target remap (diagnostic,
  render-target + HDR-format gated).
- `src/graphics/host_gpu/renderer/renderDraw.cpp` — `VIEWFIT` viewport safety net.
- `src/graphics/host_gpu/renderer/eopTimestamps.cpp` — DRS probe / `DRSPIN` diagnostic.

Notable commits on `fsr-hook-rebased`:

- `b6bf266c` — 1080p output mode remaps the temporal target (diagnostic).
- `0c424c66` — scale oversized guest viewport to the remapped framebuffer.
- `f88f9066`, `b3ccb02f`, `e0e0510` — add/remove in-process write tracers; clean staged `.so`.

---

## 12. Key log lines to look for

Correct (current default):

```
VIDEOOUT buffer: 1920x1080 ...
temporal [1280x720 -> 3840x2160, FSR 4 (requested FSR 4), color texture 1280x720, target 3840x2160 ...]
FSR4: dispatched ... 1280x720 -> 3840x2160 ...
```

Diagnostic remap (desired log, corrupt frame):

```
TARGETREMAP 2432x1368 -> 1920x1080
temporal [1280x720 -> 1920x1080, FSR 4 (requested FSR 4), color texture 1280x720, target 1920x1080 ...]
FSR4: dispatched ... 1280x720 -> 1920x1080 ...
```

---

## 13. Summary in one paragraph

The video-out side is genuinely 1080p and the internal render is genuinely 720p with FSR 4
working. The remaining gap is that Astro Bot's temporal/composition target is a fixed 4K surface
written by guest command-buffer code, independent of every knob tested (video-out size, output
resolution enum, DRS index, and every static 3840/2160 literal or table). The only demonstrated
way to make the log say `-> 1920x1080` is to resize that surface inside the emulator
(`FindImage` remap), which corrupts the frame because the rest of the engine still assumes 4K.
A correct, non-corrupt 1080p temporal target requires patching the guest code that emits
`CB_COLOR0_ATTRIB2 = 0x03BFC86F`; locating it needs a working runtime write-watch, which is not
available in this sandbox (ptrace destabilises Kyty, perf hardware breakpoints do not fire, and
the built-in `ArmWriteWatch` is Windows-only).

---

## 14. Update after the investigation (FSR 3, performance, controller, math sizes)

This section records the work done after the initial findings above.

### 14.1 FSR 3.1.6 is now supported and staged

- Built from AMD **FidelityFX SDK 2.4.0** (tag `v2.4.0`) with the FSR 3.1.6 upscaler
  (`FFX_FSR3UPSCALER_VERSION = 3.1.6`), using Microsoft `dxc` 1.10.2611.
- Output: `Build/fsr3/libamd_fidelityfx_fsr3_vk.so`, staged as the `fsr3` symlink under
  `Build/RunHybrid`.
- **FSR 3.1 is a native Linux ELF** that exports the FFX entry points directly — no PE DLL and
  no FidelityFX loader. **FSR 4** remains the Windows PE DLL (`amd_fidelityfx_upscaler_vk.dll`)
  loaded through the `libamd_fidelityfx_loader_vk.so` PE/ABI bridge plus `assets/`.
- Select with `ASTROHYBRID_FSR=fsr3` (or `fsr4`). The overlay and `Resolution 10s` line now show
  the exact version: `FSR 3.1.6` / `FSR 4.1.2`.
- FSR 4's gate now accepts every temporal output size (3840, 3328, 2432, 1920), so a DRS tier
  change no longer falls back to Game TAA (the earlier FSR4/TAA flapping).

### 14.2 Performance tuning (Linux)

- Default guest write tracking switched to `KYTY_UFFD_WP=1` + fast/lazy backing
  (`KYTY_FAST_BACKING_TRANSFERS`, `KYTY_GUEST_BACKING_LAZY_COMMIT/ZERO`): the mprotect fault
  handler fell from ~10.9 ms/frame to ~3.1 ms/frame (26.7 → ~31 fps in the unoptimised scene).
- Write-fault window default lowered to 64 KiB (was 512 KiB; up to ~9 ms/fault during streaming),
  readback side-copy window 256 KiB, readback merge gap 64 KiB.
- Program/shader/pipeline warm-up enabled: `KYTY_PROGRAM_CACHE`, `KYTY_SHADER_PRECOMPILE`,
  `KYTY_PIPELINE_JOURNAL`, `KYTY_PIPELINE_PREWARM_COMPUTE`, `KYTY_PIPELINE_PREFETCH(+PROGRAMS)`.
  Run 1 records the journals/caches; run 2+ replays them. (`FAST_FIRST`/`LIBRARY` stay off —
  unsafe on AMD / they disable prefetch.)
- A monitored run showed: steady GPU-bound (~940 ms/s GPU busy, ~34 fps), ~14k barriers/s with
  `gpu_barriers_elided = 0` — this is **structural** for the barrier→draw→barrier pattern, not a
  disabled optimisation; forcing elision would drop real write ordering. Readbacks and
  first-encounter compiles (single compiles up to ~490 ms) cause the load-phase hitches.

### 14.3 FSR 3.1.6 vs Game TAA vs low output tier (720p internal)

Three instrumented 55 s passes on the same scene:

| Config | FPS | GPU busy | GPU idle / starved |
|---|---|---|---|
| FSR 3.1.6, 4K output | 54.3 | 754 ms/s | 247 / 181 |
| Game TAA (`ASTROHYBRID_FSR=off`), 4K output | 48.1 | 899 ms/s | 101 / 28 |
| FSR 3.1.6, low output tier (2432 target) | 55.9 | 860 ms/s | 141 / 51 |

FSR 3.1.6 is lighter than the game's own TAA and slightly faster here. Lowering the internal or
output resolution relieves the GPU (earlier 504p low-tier run: GPU busy ~323 ms/s) but does not
raise fps proportionally because the workload becomes CPU/sync-bound (`gpu_starved` rises).

### 14.4 Controller hot-swap and DualShock 4 rumble

- **Hot-swap (Kyty):** removal now always calls `Controller::Disconnect` (even if SDL already
  invalidated the pad); `SDL_EVENT_GAMEPAD_REMAPPED` is no longer fatal (close/reopen/reconnect);
  a duplicate joystick id re-registers instead of being ignored.
- **Rumble:** `scePadGetControllerType`/`scePadGetInfo` now report the real device from a
  `device_kind` field (1 PS5, 2 PS4) instead of always DualSense (AnyPS5 + Kyty ABI minor 7);
  Kyty no longer merges DualSense **audio haptics** into a DualShock 4's motors (the menu buzz);
  the explicit rumble scale is applied once (it was applied twice) and a DS4 is capped at 60%;
  the non-DS audio fallback gain is 1× instead of 2×. Default `ASTROHYBRID_RUMBLE_SCALE=50`.
- AnyPS5 `libScePad` / `libAstroHybridHost` were rebuilt and staged.

### 14.5 Mathematical internal sizes (no hard-coded resolutions)

`Tools/linux/patch_game.py` now derives every size from the game's **128×72 render block**
(16:9, 64×8-aligned): `internal_size(percent) = blocks=(percent*30+50)//100`. The output pin,
float/uint16 tier tables and the `movabs` seed are all computed from it. Variants are named by
render-scale percentage: `AstroBot[-NonRT]-{25,33,50,67}pct`; the old resolution-named variants
(including the non-standard "504p") were removed. The patch contract test is
`Tests/test_internal_size.py` (5 tests, green).

### 14.6 Current commits

- Kyty: `5960beaa` controller hot-swap + DS4 rumble.
- AnyPS5: `27c41c96a2` DualShock 4 type reporting + DS4 audio-haptics gating.
- Main: `80cd213` math-only internal sizes; `4eee9ae` rumble default; `3bce7c5` warm-up/prefetch;
  `b20b678` fault/readback tuning; `657daed` fast write tracking.

### 14.7 Native-1080p attempt that did not work (reverted)

Static analysis suggested the temporal target was seeded once from the engine config at VA
`0x6a117d` (`mov 0x500(%rax),%rax` -> `Renderer+0x1e88`). Patching that 7-byte load to read the
existing static `{1920,1080}` pair at VA `0x873CF60` (`mov 0x809bddc(%rip),%rax`) was implemented
and tested on a 33% internal variant. The variant's bytes were correct, but the game still logged
`temporal 1280x720 -> 3840x2160` (and `2432x1368` without the output-tier pin). So that load is
not the path that sizes the final temporal target; the patch was reverted and the variants
regenerated without it. The exact writer of the 4K temporal size remains unfound.

### 14.8 RESOLVED: native 1920x1080 temporal target

The exact writer was found with a root-ptrace debug-register watcher and patched at the final
render-target builder (`0x7785419` width, `0x77853ed` height). The game now logs
`temporal 1280x720 -> 1920x1080` with FSR and `VIDEOOUT buffer: 1920x1080`, no image remap.
See `Docs/NATIVE_1080P_BREAKTHROUGH.md` for the full method, chain, patch bytes and evidence.
