"""Scale-based DRS tier rewrite tests: port of RenderResolutionPatcher.InternalSizeSites."""

import importlib.util
import pathlib
import struct
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "patch_game", ROOT / "Tools" / "linux" / "patch_game.py")
patch_game = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(patch_game)


def synthetic_blob():
    """Build a buffer containing every original tier signature and seed."""
    sites = [(name, bytes.fromhex(hex_sig), count)
             for name, hex_sig, count, _, _ in patch_game.INTERNAL_SIZE_SITES]
    blob = bytearray(b"\xcc" * 64)
    for _name, sig, count in sites:
        blob += sig * count + b"\xcc" * 16
    tier_widths = [patch_game.BLOCK_WIDTH * b for b in patch_game.GAME_TIER_BLOCKS]
    tier_heights = [patch_game.BLOCK_HEIGHT * b for b in patch_game.GAME_TIER_BLOCKS]
    blob += struct.pack("<5f", *[float(x) for x in tier_widths])
    blob += struct.pack("<2f", float(patch_game.REFERENCE_WIDTH),
                        float(patch_game.REFERENCE_HEIGHT))
    blob += bytes.fromhex("448ba7881e0000") + bytes.fromhex("448baf8c1e0000")
    blob += struct.pack("<5H", *tier_widths) + struct.pack("<5H", *tier_heights)
    blob += b"\x48\xb8" + struct.pack(
        "<II", patch_game.REFERENCE_WIDTH, patch_game.REFERENCE_HEIGHT)
    blob += bytes.fromhex("48b800000a001e00000f")
    blob += bytes.fromhex("48b8000082002600000f")
    blob += bytes.fromhex("66c745a47008") * 2
    blob += bytes.fromhex("80b85001000000b8000f0000c5f81185")
    blob += bytes.fromhex("bb80090000b970080000488d35ed37d4")
    blob += bytes.fromhex(patch_game.FIXED_OUTPUT_TIER[1])
    return blob, sites


class InternalSizeTests(unittest.TestCase):
    def test_replacements_keep_length_and_write_scale_size(self):
        for scale in patch_game.INTERNAL_SCALES:
            with self.subTest(scale=scale):
                width, height = patch_game.internal_size(scale)
                wb = width.to_bytes(4, "little")
                hb = height.to_bytes(4, "little")
                patches = patch_game.internal_size_patches(scale)
                for (name, _hex, _count, w_slots, h_slots), (_n, original, patched) in zip(
                        patch_game.INTERNAL_SIZE_SITES, patches):
                    self.assertEqual(len(original), len(patched), name)
                    for slot in w_slots:
                        self.assertEqual(patched[slot:slot + 4], wb, f"{name} width@{slot}")
                    for slot in h_slots:
                        self.assertEqual(patched[slot:slot + 4], hb, f"{name} height@{slot}")
                # width/height tables become all-width / all-height at this scale
                by_name = {n: (o, p) for n, o, p in patches}
                prefix = f"{scale}pct"
                self.assertEqual(by_name[f"{prefix} tier width tables"][1], wb * 5)
                self.assertEqual(by_name[f"{prefix} tier height tables"][1], hb * 5)

    def test_internal_size_roundtrip(self):
        for scale in patch_game.INTERNAL_SCALES:
            with self.subTest(scale=scale):
                width, height = patch_game.internal_size(scale)
                blob, sites = synthetic_blob()
                label = f"{scale}pct"
                self.assertTrue(patch_game.check_internal_size_counts(blob, f"{label} synthetic"))
                with tempfile.TemporaryDirectory(prefix=f"scale-{scale}-") as tmp:
                    run = pathlib.Path(tmp)
                    written: list[str] = []
                    result = patch_game.write_variant(
                        run, blob, patch_game.internal_size_patches(scale), label, written)
                    self.assertIsNotNone(result)
                    self.assertEqual(written, [f"AstroBot-{label}"])
                    out = (run / f"AstroBot-{label}").read_bytes()
                    for _name, sig, _count in sites:
                        self.assertNotIn(sig, out)
                    self.assertIn(width.to_bytes(4, "little"), out)
                    self.assertIn(height.to_bytes(4, "little"), out)

    def test_internal_size_16_9_and_aligned(self):
        for scale in patch_game.INTERNAL_SCALES:
            with self.subTest(scale=scale):
                width, height = patch_game.internal_size(scale)
                self.assertEqual(width * 9, height * 16)
                self.assertEqual(width % 64, 0)
                self.assertEqual(height % 8, 0)
        low_width, _ = patch_game.internal_size(min(patch_game.INTERNAL_SCALES))
        default_width, _ = patch_game.internal_size(patch_game.DEFAULT_SCALE)
        self.assertLess(low_width, default_width)

    def test_scale_roundtrip_on_synthetic_buffer(self):
        scale = patch_game.DEFAULT_SCALE
        width, height = patch_game.internal_size(scale)
        blob, sites = synthetic_blob()
        label = f"{scale}pct"
        with tempfile.TemporaryDirectory(prefix=f"scale-{scale}-") as tmp:
            run = pathlib.Path(tmp)
            written: list[str] = []
            result = patch_game.write_variant(
                run, blob,
                patch_game.internal_size_patches(scale, fixed_output_tier=True),
                label, written)
            self.assertIsNotNone(result)
            self.assertEqual(written, [f"AstroBot-{label}"])
            out = (run / f"AstroBot-{label}").read_bytes()
            for _name, sig, _count in sites:
                self.assertNotIn(sig, out)
            self.assertIn(width.to_bytes(4, "little"), out)
            self.assertIn(height.to_bytes(4, "little"), out)
            self.assertNotIn(bytes.fromhex(patch_game.FIXED_OUTPUT_TIER[1]), out)
            self.assertIn(bytes.fromhex(patch_game.FIXED_OUTPUT_TIER[2]), out)

    def test_final_render_target_immediates_use_computed_output(self):
        """The final builder immediates (native temporal target) must be the computed output."""
        width = patch_game.OUTPUT_WIDTH
        height = patch_game.OUTPUT_HEIGHT
        width_sig = bytes.fromhex("80b85001000000b8000f0000c5f81185")
        height_sig = bytes.fromhex("bb80090000b970080000488d35ed37d4")
        for scale in patch_game.INTERNAL_SCALES:
            with self.subTest(scale=scale):
                patches = {name: (orig, new) for name, orig, new in
                           patch_game.internal_size_patches(scale)}
                name_w = f"{scale}pct final render target width -> {width}"
                name_h = f"{scale}pct final render target height -> {height}"
                self.assertIn(name_w, patches)
                self.assertIn(name_h, patches)
                orig_w, new_w = patches[name_w]
                orig_h, new_h = patches[name_h]
                self.assertEqual(orig_w, width_sig)
                self.assertEqual(orig_h, height_sig)
                self.assertEqual(len(new_w), len(orig_w))
                self.assertEqual(len(new_h), len(orig_h))
                self.assertNotIn(width_sig, new_w)
                self.assertNotIn(height_sig, new_h)
                self.assertEqual(struct.unpack_from("<I", new_w, 8)[0], width)
                self.assertEqual(struct.unpack_from("<I", new_h, 6)[0], height)
                # Signatures are unique in the binary: the patch the setup applies
                # (apply_all) would abort on a different match count.
                blob, _sites = synthetic_blob()
                self.assertEqual(blob.count(width_sig), 1)
                self.assertEqual(blob.count(height_sig), 1)

    def test_count_mismatch_is_rejected(self):
        blob = bytearray(b"\x00" * 1024)
        self.assertFalse(patch_game.check_internal_size_counts(blob, "empty"))


if __name__ == "__main__":
    unittest.main()
