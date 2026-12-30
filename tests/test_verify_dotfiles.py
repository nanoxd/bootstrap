import tempfile
import unittest
from pathlib import Path

from verify_dotfiles import filesystem, snapshot, run, settings


class VerifyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.config = self.home / ".config"
        self.config.mkdir()
        self.target = self.config / "settings"
        self.target.write_text("local")
        self.files = {self.target: (self.home / "defaults", True)}

    def test_broken_unmanaged_link(self):
        (self.config / "orphan").symlink_to("missing")
        with self.assertRaisesRegex(ValueError, "broken link"):
            filesystem(self.home, self.files)

    def test_session_links_are_not_configuration(self):
        for name in ("chromium/SingletonLock", "google-chrome/SingletonCookie",
                     "Claude/SingletonLock", "Codex/SingletonSocket", "chromium/SingletonSocket", "pulse/" + "a" * 32 + "-runtime"):
            link = self.config / name
            link.parent.mkdir(exist_ok=True)
            link.symlink_to("absent")
        filesystem(self.home, self.files)
        (self.config / "chromium/Preferences").symlink_to("missing")
        with self.assertRaisesRegex(ValueError, "broken link"):
            filesystem(self.home, self.files)

    def test_private_permissions(self):
        hosts = self.config / "gh/hosts.yml"
        hosts.parent.mkdir()
        hosts.touch()
        hosts.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "permissions"):
            filesystem(self.home, self.files)
        hosts.chmod(0o600)
        filesystem(self.home, self.files)

    def test_atomic_replacement(self):
        original = snapshot(self.files)
        replacement = self.config / "new"
        replacement.write_text("local")
        replacement.replace(self.target)
        self.assertNotEqual(original, snapshot(self.files))

    def test_failure_does_not_echo_output(self):
        with self.assertRaisesRegex(ValueError, "^exit 7$"):
            run("/bin/sh", "-c", "echo private >&2; exit 7")

    def test_jsonc_with_comments_and_trailing_comma(self):
        self.target.write_text('// local\n{"url": "https://example.com", /* note */}')
        settings(self.target, comments=True)
        self.target.write_text('{"url": /* missing */}')
        with self.assertRaises(ValueError):
            settings(self.target, comments=True)
