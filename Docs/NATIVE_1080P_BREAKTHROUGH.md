# Native 1920×1080 Temporal Target — Breakthrough Record

Date: 2026-12-06
Status: **WORKING** — Astro Bot renders internally at 1280×720 and the game's own temporal
target is **1920×1080**, reconstructed by FSR, with the video-out buffer 1920×1080 and **no
image clamp/remap**.

Validated log:
```
Resolution 10s: temporal [1280x720 -> 1920x1080, FSR 3.1.6 (requested FSR 3.1.6),
                color texture 1280x720, target 1920x1080, samples ...]
video-out 1920x1080 -> picture ... ; TARGETREMAP count: 0
Upscaler: dispatched ... 1280x720 -> 1920x1080
```

---

## 1. The blocker, restated

The game's temporal upscale target was a fixed 3840×2160 surface. Everything tried before
failed to move it:
- every static 3840/2160 literal/table (int32, float, uint16, three `movabs` seeds),
- the engine-config resolution load at `0x6a117d`,
- the `__DefaultRenderTarget__` size computation at `0x864a3c`,
- DRS index pinning and output-resolution enum changes.

The only thing that produced a 1920 target was the `FindImage` image remap, which corrupts the
frame because the rest of the engine still assumes 4K. The key was to find the **actual guest
code that builds the final render-target descriptor** and change the size there.

---

## 2. The debugging method that works in this container

- **Root `ptrace` hardware debug registers (DR0–DR3)** work. `perf_event_open` HW breakpoints do
  **not** fire here; gdb’s signal handling destabilizes/kills the game; in-process handler swaps
  crash it.
- Tool: `/tmp/opencode/ptwatch2.c` → `/tmp/opencode/ptwatch2`.
  - attaches to every thread (and clones), sets 4 write watchpoints,
  - forwards signals, detaches on SIGTERM,
  - on a hit logs thread, RIP, GP registers, stack, the watched value, and the `rsi`/`rdi`
    buffers,
  - **value-filters**: only stops on `0x03BFC86F` (4K), `0x025FC557` (2432×1368) or
    `0x01DFC437` (1080), ignoring unrelated writes such as the `0xaf` buffer fill.
- Iteration is fast: 35–45 s runs.

### Finding the final target
1. Instrumented Kyty’s FSR hook once (`fsr4.cpp`) to print the output image:
   `out=0x53d8d0000`, extent `3840x2160`, size `0x3fc0000`.
2. Scanned guest memory for DCBs referencing that base:
   blocks `0x314e1fee0`, `0x315088a20`, `0x3152f1560`, each with
   `CB_COLOR0_BASE = 0x53d8d0000>>8` at block `+0x08/+0x58` and
   `CB_COLOR0_ATTRIB2 = 0x03BFC86F` at block `+0xc8`.
3. Attached at process start and caught the one-shot write:
   ```
   slot addr=0x314e1ffa8  RIP=0x85a31d  value=0x3b803bfc86f
   chain: 0x85a7d2 -> 0x854e1b -> 0x8545c9 -> 0x77dc4cc -> 0x77855a1
   ```
   The store itself is `0x85a314` (`vmovups %ymm3,0xb4(%rdi,%rcx,1)`) copying a locally built
   register block into the DCB.

---

## 3. The real size source (call chain)

The builder is **`0x7784f20`**. It selects the final temporal size here:

```asm
77853e8: bb 80 09 00 00        mov    ebx,0x980        ; 2432  (alternate width)
77853ed: b9 70 08 00 00        mov    ecx,0x870        ; 2160  (alternate height)
...
778540c: 41 bc 58 05 00 00     mov    r12d,0x558       ; 1368  (alternate height)
7785412: 80 b8 50 01 00 00 00  cmp    BYTE PTR [rax+0x150],0
7785419: b8 00 0f 00 00        mov    eax,0xf00        ; 3840  (4K width)
7785439: 0f 44 d8              cmove  ebx,eax           ; if flag==0: width = eax
778543c: 44 0f 44 e1           cmove  r12d,ecx          ; if flag==0: height = ecx
...
77854a5: 66 89 9d f2 fe ff ff  mov    WORD PTR [S+0x0a],bx   ; width
77854ac: 66 44 89 a5 f4 fe ff  mov    WORD PTR [S+0x0c],r12w ; height
```

`S` is copied into the target descriptor at `+0x28`, so `S+0x0a/+0x0c` become descriptor
`+0x32/+0x34`. The packer `0x72f1620` turns them into
`CB_COLOR0_ATTRIB2 = 0x03BFC86F` (for 3840×2160). When `[rax+0x150] == 0` the 4K branch is
taken — that is the final temporal target.

The 2432×1368 alternate branch is untouched.

---

## 4. The fix

Two immediates in the final render-target builder:

| VA | file off | original | replacement |
|---|---|---|---|
| `0x7785419` | `0x7389419` | `b8 00 0f 00 00` (`mov eax,0xf00` = 3840) | `b8 80 07 00 00` (1920) |
| `0x77853ed` | `0x73893ed` | `b9 70 08 00 00` (`mov ecx,0x870` = 2160) | `b9 38 04 00 00` (1080) |

Unique 54-byte context signature for a patch tool:
```
orig : bb80090000b970080000488d35ed37d400488dbdc0feffffc5f857c0664489a0b216050041bc5805000080b85001000000b8000f0000
patch: bb80090000b938040000488d35ed37d400488dbdc0feffffc5f857c0664489a0b216050041bc5805000080b85001000000b880070000
```

In `Tools/linux/patch_game.py` this is implemented with two unique 16-byte signatures
(`0x7785419` width, `0x77853ed` height), computed from `OUTPUT_WIDTH`/`OUTPUT_HEIGHT`
(no hard-coded resolution):

```python
width  : 80b85001000000b8000f0000c5f81185 -> 80b85001000000b880070000c5f81185
height : bb80090000b970080000488d35ed37d4 -> bb80090000b938040000488d35ed37d4
```

Commit: `55e2cf7`.

### Supporting patches already in the same variant
- Render-target struct immediates `0x7782328`/`0x778236d` and alternate `0x7781572`/`0x77815a7`
  (commit `f0f4809`) — these set other scene/render targets to the output size; validated to
  produce `0x01DFC437` in the watched DCBs.
  A/B (2026-12-06): reverting only these three immediates (2× width, 1× alternate, 4× height)
  from a built `-33pct` variant still gives `temporal 1280x720 -> 1920x1080, FSR 4.1.2`,
  `target 1920x1080`, so they are **not required** for the 1080p FSR path. They are kept because
  they also size other scene targets in the default/4K output path; dropping them is not needed
  for the strict goal and was not proven safe outside this variant.
- DRS tier tables/switch cases → the internal render size (scale-derived).
- Float/uint16 tier tables, output seed, size-loads, Fixed-4K output tier pin.
- The `0x6a117d` engine-config load patch and the `0x864a3c` `__DefaultRenderTarget__` patch were
  **removed**: they did not affect the final FSR target.

---

## 5. Validation

Agent’s patched copy (`/tmp/opencode/AstroBot-test3`), FSR 3.1.6:
```
out_extent=1920x1080  out_size=0xff0000
Resolution 10s: temporal [1280x720 -> 1920x1080, FSR 3.1.6, color texture 1280x720,
                target 1920x1080, ...]
video-out 1920x1080 -> picture 1920x1080 (1:1 blit); swapchain 1920x1080; drawable 1920x1080
```
Integrated repo variant (`AstroBot-NonRT-33pct`), FSR 3.1.6:
```
Resolution 10s: temporal [1280x720 -> 1920x1080, FSR 3.1.6 (requested FSR 3.1.6),
                color texture 1280x720, target 1920x1080, ...]
Upscaler: dispatched ... 1280x720 -> 1920x1080
TARGETREMAP count: 0
VIDEOOUT buffer: 1920x1080
```
(The `picture` size can be smaller than 1920×1080 when the window/drawable is smaller, e.g.
1863×1016; that is presentation scaling to the window, not the render target.)

FSR 4.1.2 uses the same path and accepts a native 1920×1080 target (the gate accepts it); the
same fix applies.

---

## 6. Reproduce

```bash
# FSR 3.1.6 provider (once)
FSR3_SDK_DIR=/path/to/FidelityFX-SDK-2.4.0 DXC=/path/to/dxc Tools/fsr3/build.sh

# Regenerate variants (percentage internal scales; 33pct = 1280x720 internal)
python3 Tools/linux/astrohybrid.py setup --hybrid --game <game>.zar

# Run (no ASTROHYBRID_FSR4_TARGET, no image remap)
ASTROHYBRID_FSR=fsr3 ASTROHYBRID_VIDEOOUT_1080P=1 \
  bash Tools/linux/run.sh run --hybrid --exe AstroBot-NonRT-33pct
```

Expected: `temporal 1280x720 -> 1920x1080, FSR 3.1.6`, `VIDEOOUT buffer: 1920x1080`,
no `TARGETREMAP`.

---

## 7. Failed hypotheses (do not retry)

| Hypothesis | Result |
|---|---|
| Engine-config resolution load `0x6a117d` {3840,2160}→{1920,1080} | no effect on temporal target |
| `__DefaultRenderTarget__` size compute `0x864a3c` | no effect on the final FSR target |
| DRS index pin to 0 | no effect on final target |
| Output-resolution enum 1/2 | no effect |
| `FindImage`/`ASTROHYBRID_FSR4_TARGET` remap | produces the log but **corrupts** the frame |
| perf HW breakpoints | never fire in this container |
| gdb watchpoints / in-process signal handler swaps | destabilize or crash the game |

---

## 8. Tooling artifacts

- `/tmp/opencode/ptwatch2.c` — root ptrace DR0–DR3 supervisor (value-filtered, detaches on exit).
- `/tmp/opencode/symbolize_hit.py` — maps hit RIP/stack to module+offset; disassembles guest code.
- `/tmp/opencode/hits3.log`, `/tmp/opencode/quick-run.log`, `/tmp/opencode/integrated-final.log` —
  hit and validation logs.
- `Tools/linux/patch_game.py` — all game patches; `Tests/test_internal_size.py` — patch contract.

## 9. Notes / caveats

- The final temporal target is genuinely 1920×1080; the game’s `CB_COLOR0_ATTRIB2` is
  `0x01DFC437`, and the viewport/constant state follows the same descriptor, so no crop.
- The 2432×1368 DRS alternate branch is intentionally unchanged.
- This is a per-variant game-binary patch (relinked ELF VAs), applied by `patch_game.py`; it is
  not a runtime image clamp.

## 10. Final FSR 4 verification (strict goal)

With the integrated variant and only `ASTROHYBRID_FSR=fsr4 ASTROHYBRID_VIDEOOUT_1080P=1`:
```
Resolution 10s: temporal [1280x720 -> 1920x1080, FSR 4.1.2 (requested FSR 4.1.2),
                color texture 1280x720, target 1920x1080, samples ...]
video-out 1920x1080 -> picture 1920x1080 (1:1 blit)
Upscaler: dispatched ... 1280x720 -> 1920x1080
TARGETREMAP count: 0
VIDEOOUT buffer: 1920x1080
```
Confirmed: internal 1280x720, native 1920x1080 temporal target, FSR 4.1.2, genuine 1080p
video-out, no image remap/crop.
