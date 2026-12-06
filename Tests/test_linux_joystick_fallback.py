"""Container SDL joystick fallback: hot-swap needs SDL's inotify path, not udev."""

import importlib.util
import pathlib
import unittest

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


if __name__ == "__main__":
    unittest.main()
