"""Container SDL joystick fallback: hot-swap needs SDL's inotify path, not udev."""

import importlib.util
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "astrohybrid", ROOT / "Tools" / "linux" / "astrohybrid.py")
astrohybrid = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(astrohybrid)


def exists_only(present):
    return lambda path: path in present


class ContainerJoystickFallbackTests(unittest.TestCase):
    def test_container_marker_disables_udev(self):
        for marker in astrohybrid.CONTAINER_MARKERS:
            with self.subTest(marker=marker):
                env = {}
                astrohybrid.force_sdl_container_joystick_fallback(env, exists_only({marker}))
                self.assertEqual(env.get("SDL_JOYSTICK_DISABLE_UDEV"), "1")

    def test_plain_desktop_keeps_udev(self):
        env = {}
        astrohybrid.force_sdl_container_joystick_fallback(env, exists_only(set()))
        self.assertNotIn("SDL_JOYSTICK_DISABLE_UDEV", env)

    def test_user_override_is_respected(self):
        env = {"SDL_JOYSTICK_DISABLE_UDEV": "0"}
        astrohybrid.force_sdl_container_joystick_fallback(
            env, exists_only({astrohybrid.CONTAINER_MARKERS[0]}))
        self.assertEqual(env["SDL_JOYSTICK_DISABLE_UDEV"], "0")


class UserSettingsTests(unittest.TestCase):
    def run_with_settings(self, content, env=None, raw=False):
        with tempfile.TemporaryDirectory() as tmp:
            directory = pathlib.Path(tmp) / "astrohybrid"
            directory.mkdir()
            (directory / "settings.json").write_text(content if raw else json.dumps(content))
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                result = dict(env or {})
                astrohybrid.apply_user_settings(result)
                return result

    def test_rumble_percent_is_applied(self):
        self.assertEqual(
            self.run_with_settings({"rumblepct": 0}).get("ASTROHYBRID_RUMBLE_SCALE"), "0")
        self.assertEqual(
            self.run_with_settings({"rumblepct": 150}).get("ASTROHYBRID_RUMBLE_SCALE"), "150")

    def test_old_or_invalid_values_are_ignored(self):
        self.assertNotIn("ASTROHYBRID_RUMBLE_SCALE",
                         self.run_with_settings({"rumblepct": -1}))
        self.assertNotIn("ASTROHYBRID_RUMBLE_SCALE",
                         self.run_with_settings({"rumblepct": "loud"}))
        self.assertNotIn("ASTROHYBRID_RUMBLE_SCALE", self.run_with_settings({}))
        self.assertNotIn("ASTROHYBRID_RUMBLE_SCALE",
                         self.run_with_settings("{not json", raw=True))

    def test_explicit_environment_wins(self):
        result = self.run_with_settings(
            {"rumblepct": 150}, env={"ASTROHYBRID_RUMBLE_SCALE": "0"})
        self.assertEqual(result["ASTROHYBRID_RUMBLE_SCALE"], "0")

    def test_percent_is_clamped(self):
        self.assertEqual(
            self.run_with_settings({"rumblepct": 999}).get("ASTROHYBRID_RUMBLE_SCALE"), "200")


if __name__ == "__main__":
    unittest.main()
