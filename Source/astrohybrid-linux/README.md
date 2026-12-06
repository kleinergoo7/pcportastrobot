# Linux fork patch series (Kyty + AnyPS5)

These mbox patches make the Linux fork's Kyty and AnyPS5 changes reproducible from the
public upstreams **and the canonical AstroHybrid series** in this repository. They are
self-contained: apply the canonical series first, then the matching patch here, and do
**not** also apply `Source/kyty-hybrid-linux/` or `Source/anyps5-linux/` (their commits are
already included).

The game-side native-1080p patch is **not** here; it lives in `Tools/linux/patch_game.py` and
is applied to the relinked AstroBot ELF by the Linux setup.

`Tools/linux/prepare-kyty.sh` and `prepare-anyps5.sh` prefer these patches automatically:
they apply `Source/kyty-hybrid/*.patch` (or `Source/anyps5/*.patch`) and then the patch
below instead of the plain `*-linux` directory. `Tools/linux/build.sh hybrid` therefore
builds the fork. Both series were verified to reproduce the fork trees byte-for-byte
(`git rev-parse HEAD^{tree}`).

## Apply

### Kyty (`0001-kyty-fsr3-controller-rumble-1080p.patch`)

Public base: `Jetsku/KytyPS5` tag `u59-windows-20261024-int21`
(commit `744705ee1df4b0acb1af382ff5c32ca4a20aa5f7`) plus `Source/kyty-hybrid/*.patch`.

```bash
git clone https://github.com/Jetsku/KytyPS5.git kyty
cd kyty
git checkout 744705ee1df4b0acb1af382ff5c32ca4a20aa5f7
git submodule update --init --recursive --depth 1
git -c user.name=local -c user.email=local@localhost am --3way --keep-cr \
    <this repo>/Source/kyty-hybrid/*.patch
git -c user.name=local -c user.email=local@localhost am --3way --keep-cr \
    <this repo>/Source/astrohybrid-linux/0001-kyty-fsr3-controller-rumble-1080p.patch
```

Contains: the Linux host-module/CPU-reserve/EDynamicState/upload-DMA commits, FSR 3.1.6
selection and exact version reporting, FSR 4 accepting every temporal output size, the 1080p
target-remap opt-in + viewport fit, controller hot-swap and DualShock 4 rumble (including the
`device_kind` pad ABI minor 7), and the pure `controllerPadState` unit test.

### AnyPS5 (`0002-anyps5-pad-type-connected-hotswap.patch`)

Public base: `boykopovar/AnyPS5` commit `319621ba2e578bd053b0baba2877fe70520e0737` plus
`Source/anyps5/*.patch` (all of them, through `0043`).

```bash
git clone https://github.com/boykopovar/AnyPS5.git anyps5
cd anyps5
git checkout 319621ba2e578bd053b0baba2877fe70520e0737
git submodule update --init --recursive --depth 1
git -c user.name=local -c user.email=local@localhost am --3way --keep-cr \
    <this repo>/Source/anyps5/*.patch
git -c user.name=local -c user.email=local@localhost am --3way --keep-cr \
    <this repo>/Source/astrohybrid-linux/0002-anyps5-pad-type-connected-hotswap.patch
```

Contains: the Linux hybrid-module/APR commit, DualShock 4 vs DualSense reporting
(`device_kind`), DS4 audio-haptics gating, and forwarding the pad `connected` state for
hot-swap (ABI minor 7).

## Verification

After applying, build the Linux Kyty runtime with `Tools/linux/build-kyty.sh`, and the
AnyPS5 libraries with `Tools/linux/build-anyps5.sh Build/anyps5-hybrid`; the setup stages
`kyty_gpu.so`, `libScePad.prx` and `libAstroHybridHost.prx`.

## Relationship to the canonical Windows series

`Source/kyty-hybrid/*.patch` and `Source/anyps5/*.patch` build the Windows download from the
`u59-windows-20261024-int21` Kyty tag and AnyPS5 `319621ba`. These patches are the additional
Linux fork delta on top of that, replacing the `Source/kyty-hybrid-linux` and
`Source/anyps5-linux` series.
