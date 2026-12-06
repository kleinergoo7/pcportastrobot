# Linux fork patch series (Kyty + AnyPS5)

These mbox patches make the Linux fork's Kyty and AnyPS5 changes reproducible from public
upstreams. They are **self-contained** ranges: apply them to the base commit shown, and do not
also apply the corresponding commits from `Source/kyty-hybrid-linux/` (they are already included
here).

The game-side native-1080p patch is **not** here; it lives in `Tools/linux/patch_game.py` and is
applied to the relinked AstroBot ELF by the Linux setup.

## Bases and apply

### Kyty (`0001-kyty-fsr3-controller-rumble-1080p.patch`)
Base: `Jetsku/KytyPS5` commit **`6b17ee8c`** (the mesh-shader-skip patch, `Source/kyty-hybrid/0106`).

```bash
git clone https://github.com/Jetsku/KytyPS5.git kyty
cd kyty
git checkout 6b17ee8c
git am --keep-cr <this repo>/Source/astrohybrid-linux/0001-kyty-fsr3-controller-rumble-1080p.patch
```

Contains (self-contained from the base): the Linux host-module/CPU-reserve/EDynamicState/upload-DMA
commits, FSR 3.1.6 selection and exact version reporting, FSR 4 accepting every temporal output
size, the 1080p target-remap opt-in + viewport fit, and controller hot-swap + DualShock 4 rumble
(Kyty side, including the `device_kind` pad ABI minor 7).

### AnyPS5 (`0002-anyps5-pad-type-connected-hotswap.patch`)
Base: `boykopovar/AnyPS5` commit **`ad8fb6d44c`** (the base of `Source/anyps5/0043`).

```bash
git clone https://github.com/boykopovar/AnyPS5.git anyps5
cd anyps5
git checkout ad8fb6d44c
git submodule update --init --recursive
git am --keep-cr <this repo>/Source/astrohybrid-linux/0002-anyps5-pad-type-connected-hotswap.patch
```

Contains: the Linux hybrid-module/APR commit, DualShock 4 vs DualSense reporting
(`device_kind`), DS4 audio-haptics gating, and forwarding the pad `connected` state for hot-swap
(ABI minor 7).

## Verification

Both patches were applied with `git am --keep-cr` to clean worktrees at the bases above with no
conflicts. After applying, build the Linux Kyty runtime with
`Tools/linux/build-kyty.sh`, and the AnyPS5 libraries with the project's CMake build; the
Linux run stages `kyty_gpu.so`, `libScePad.prx` and `libAstroHybridHost.prx`.

## Relationship to the canonical Windows series

`Source/kyty-hybrid/*.patch` and `Source/anyps5/*.patch` build the Windows download from the
`u59-windows-20261024-int21` Kyty tag and AnyPS5 `319621ba`. This Linux series is the equivalent
delta for the Linux fork from the bases above; it is not intended to be mixed with the canonical
series.
