"""Real-720p DRS tier rewrite: port of RenderResolutionPatcher.InternalSizeSites."""

import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "patch_game", ROOT / "Tools" / "linux" / "patch_game.py")
patch_game = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(patch_game)


class Tier720pTests(unittest.TestCase):
    def test_replacements_keep_length_and_write_1280x720(self):
        w = (1280).to_bytes(4, "little")
        h = (720).to_bytes(4, "little")
        for (name, _hex, _count, w_slots, h_slots), (_n, original, patched) in zip(
                patch_game.TIER720P_SITES, patch_game.tier720p_patches()):
            self.assertEqual(len(original), len(patched), name)
            for slot in w_slots:
                self.assertEqual(patched[slot:slot + 4], w, f"{name} width@{slot}")
            for slot in h_slots:
                self.assertEqual(patched[slot:slot + 4], h, f"{name} height@{slot}")
        # width/height tables become all-1280 / all-720
        by_name = {n: (o, p) for n, o, p in patch_game.tier720p_patches()}
        self.assertEqual(by_name["720p tier width tables"][1], w * 5)
        self.assertEqual(by_name["720p tier height tables"][1], h * 5)

    def test_roundtrip_on_synthetic_buffer(self):
        sites = [(n, bytes.fromhex(h), c) for n, h, c, _, _ in patch_game.TIER720P_SITES]
        blob = bytearray(b"\xcc" * 64)
        for _name, sig, count in sites:
            blob += sig * count + b"\xcc" * 16
        import struct as _st
        blob += _st.pack("<5f", 1920.0, 2432.0, 2432.0, 3328.0, 3840.0)
        blob += _st.pack("<2f", 3840.0, 2160.0)
        blob += bytes.fromhex("448ba7881e0000") + bytes.fromhex("448baf8c1e0000")
        blob += _st.pack("<5H",1920,2432,2432,3328,3840) + _st.pack("<5H",1080,1368,1368,1872,2160)
        blob += bytes.fromhex("48b8000f000070080000")
        blob += bytes.fromhex(patch_game.FIXED4K[1])
        self.assertTrue(patch_game.check_tier720p_counts(blob, "synthetic"))

        with tempfile.TemporaryDirectory(prefix="720p-") as tmp:
            run = pathlib.Path(tmp)
            written: list[str] = []
            result = patch_game.write_variant(
                run, blob, patch_game.tier720p_patches(), "720p", written)
            self.assertIsNotNone(result)
            self.assertEqual(written, ["AstroBot-720p"])
            out = (run / "AstroBot-720p").read_bytes()
            for _name, sig, _count in sites:
                self.assertNotIn(sig, out)
            self.assertIn((1280).to_bytes(4, "little"), out)
            self.assertIn((720).to_bytes(4, "little"), out)

    def test_504p_is_16_9_and_block_aligned(self):
        w, h = patch_game.TIER504P_WIDTH, patch_game.TIER504P_HEIGHT
        self.assertEqual(w * 9, h * 16)
        self.assertEqual(w % 64, 0)
        self.assertEqual(h % 8, 0)
        self.assertLess(w, patch_game.TIER720P_WIDTH)

    def test_504p_roundtrip_on_synthetic_buffer(self):
        sites = [(n, bytes.fromhex(h), c) for n, h, c, _, _ in patch_game.TIER720P_SITES]
        blob = bytearray(b"\xcc" * 64)
        for _name, sig, count in sites:
            blob += sig * count + b"\xcc" * 16
        import struct as _st
        blob += _st.pack("<5f", 1920.0, 2432.0, 2432.0, 3328.0, 3840.0)
        blob += _st.pack("<2f", 3840.0, 2160.0)
        blob += bytes.fromhex("448ba7881e0000") + bytes.fromhex("448baf8c1e0000")
        blob += _st.pack("<5H",1920,2432,2432,3328,3840) + _st.pack("<5H",1080,1368,1368,1872,2160)
        blob += bytes.fromhex("48b8000f000070080000")
        blob += bytes.fromhex(patch_game.FIXED4K[1])
        with tempfile.TemporaryDirectory(prefix="504p-") as tmp:
            run = pathlib.Path(tmp)
            written: list[str] = []
            result = patch_game.write_variant(
                run, blob, patch_game.tier720p_patches(896, 504), "504p", written)
            self.assertIsNotNone(result)
            self.assertEqual(written, ["AstroBot-504p"])
            out = (run / "AstroBot-504p").read_bytes()
            for _name, sig, _count in sites:
                self.assertNotIn(sig, out)
            self.assertIn((896).to_bytes(4, "little"), out)
            self.assertIn((504).to_bytes(4, "little"), out)

    def test_count_mismatch_is_rejected(self):
        blob = bytearray(b"\x00" * 1024)
        self.assertFalse(patch_game.check_tier720p_counts(blob, "empty"))


if __name__ == "__main__":
    unittest.main()
