"""Direct .zar support on Linux: zar-tool round-trip without a game dump."""

import importlib.util
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOOL = ROOT / "Build" / "zar-tool" / "zar-tool"
BUILD_SCRIPT = ROOT / "Tools" / "linux" / "build-zar-tool.sh"
SPEC = importlib.util.spec_from_file_location(
    "astrohybrid", ROOT / "Tools" / "linux" / "astrohybrid.py")
astrohybrid = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(astrohybrid)


def ensure_tool() -> pathlib.Path:
    if not TOOL.is_file():
        subprocess.run(["bash", str(BUILD_SCRIPT)], check=True)
    if not TOOL.is_file():
        raise unittest.SkipTest("zar-tool could not be built")
    return TOOL


PARAM_JSON = ('{"titleId": "PPSA21567", "contentVersion": "01.019.000", '
              '"conceptId": "10002684", "localizedParameters": '
              '{"en": {"titleName": "ASTRO BOT"}}}')


class ZarDirectTests(unittest.TestCase):
    def setUp(self):
        self.tool = ensure_tool()
        self.temp = tempfile.TemporaryDirectory(prefix="zar-direct-")
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)

    def pack(self, name, files):
        src = self.root / name
        for rel, data in files.items():
            target = src / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        zar = self.root / (name + ".zar")
        subprocess.run([str(self.tool), "create", str(src), str(zar)], check=True,
                       capture_output=True)
        return zar

    def valid_files(self, eboot_size=64):
        return {
            "eboot.bin": bytes([i % 251 for i in range(eboot_size)]),
            "sce_module/libc.prx": b"fake-prx",
            "sce_module/skip.guest.prx": b"guest-should-be-skipped",
            "sce_sys/param.json": PARAM_JSON.encode(),
            "param.sfx": b"TITLE_ID=PPSA21567\nVERSION=01.019.000\n",
            "args.txt": b"-mode product\n",
            "data/blob.bin": bytes([i % 253 for i in range(4096)]),
        }

    def run_tool(self, *args):
        return subprocess.run([str(self.tool), *args], capture_output=True, text=True)

    def test_is_archive_path(self):
        self.assertTrue(astrohybrid.is_archive_path("game.zar"))
        self.assertTrue(astrohybrid.is_archive_path('  "game.ZAR"  '))
        self.assertFalse(astrohybrid.is_archive_path("/games/PPSA21567-app"))
        self.assertFalse(astrohybrid.is_archive_path("game.pkg"))

    def test_validate_and_materialize_startup_only(self):
        zar = self.pack("game", self.valid_files())
        proc = self.run_tool("validate", str(zar), "--min-eboot-size", "1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("RESULT=VALID", proc.stdout)
        self.assertIn("TITLE_ID=PPSA21567", proc.stdout)

        out = self.root / "out"
        proc = self.run_tool("materialize", str(zar), str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((out / "eboot.bin").is_file())
        self.assertTrue((out / "sce_module" / "libc.prx").is_file())
        self.assertFalse((out / "sce_module" / "skip.guest.prx").exists())
        self.assertTrue((out / "sce_sys" / "param.json").is_file())
        self.assertTrue((out / "args.txt").is_file())
        self.assertTrue((out / "param.sfx").is_file())
        self.assertFalse((out / "data").exists())
        self.assertEqual((out / "eboot.bin").read_bytes(), self.valid_files()["eboot.bin"])

    def test_default_min_eboot_rejects_fixture(self):
        zar = self.pack("tiny", self.valid_files(eboot_size=8))
        proc = self.run_tool("validate", str(zar))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("too small", proc.stderr)

    def test_wrapped_root_rejected(self):
        inner = {("app0/" + k): v for k, v in self.valid_files().items()}
        zar = self.pack("wrapped", inner)
        proc = self.run_tool("validate", str(zar), "--min-eboot-size", "1")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("wrapped app0", proc.stderr)

    def test_missing_eboot_rejected(self):
        files = self.valid_files()
        del files["eboot.bin"]
        zar = self.pack("noeboot", files)
        proc = self.run_tool("validate", str(zar), "--min-eboot-size", "1")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("eboot.bin", proc.stderr)


class Fixed1080pPatchTests(unittest.TestCase):
    def test_toml_is_wellformed(self):
        import tomllib

        path = ROOT / "Source" / "game-patches" / "fixed_1080p.toml"
        self.assertTrue(path.is_file(), "fixed_1080p.toml is missing")
        with path.open("rb") as handle:
            data = tomllib.load(handle)
        entries = data.get("patch", [])
        self.assertTrue(entries, "no [[patch]] entries")
        for entry in entries:
            original = bytes.fromhex(entry["expected"])
            patched = bytes.fromhex(entry["value"])
            self.assertEqual(len(original), len(patched), entry.get("name"))
            self.assertEqual(entry.get("target"), "eboot.elf")


if __name__ == "__main__":
    unittest.main()
