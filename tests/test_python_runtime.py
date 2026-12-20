import os
import shutil
from unittest.mock import patch
from pathlib import Path
import subprocess
import tempfile
import unittest

import python_runtime as runtime


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.rc = self.home / ".bashrc"

    def test_early_return_and_repeated_setup(self):
        self.rc.write_text('export ORIGINAL=yes\nreturn\n')
        for _ in range(2):
            runtime.integrate(self.rc, runtime.LINUX_PATH, first=True)
        result = subprocess.check_output(
            ["/bin/bash", "-c", '. ~/.bashrc; . ~/.bashrc; echo "$ORIGINAL $PATH"'],
            env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"}, text=True)
        self.assertEqual(result.strip(), f"yes {self.home}/.local/share/bootstrap/python/bin:/usr/bin:/bin")
        self.assertEqual(self.rc.read_text().count(runtime.MARK), 1)

    def test_does_not_write_through_dotfile_link(self):
        source = self.home / "tracked"
        source.write_text("keep")
        self.rc.symlink_to(source)
        with self.assertRaises(ValueError):
            runtime.integrate(self.rc, runtime.LINUX_PATH)
        self.assertEqual(source.read_text(), "keep")

    def test_modified_managed_block_stops_install(self):
        self.rc.write_text("# bootstrap: uv Python\nexport PATH=/custom\n")
        with self.assertRaises(ValueError):
            runtime.integrate(self.rc, runtime.LINUX_PATH)

    def test_omarchy_refuses_other_linux_before_package_changes(self):
        pacman = self.home / "pacman"
        pacman.write_text('#!/bin/sh\necho "$@" >> "$HOME/calls"\nexit 1\n')
        pacman.chmod(0o755)
        result = subprocess.run(["./omarchy", "install"],
                                env={"HOME": str(self.home), "PATH": f"{self.home}:/usr/bin:/bin"},
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("requires Omarchy", result.stderr)
        self.assertEqual((self.home / "calls").read_text(), "-Q omarchy\n")


@unittest.skipUnless(shutil.which("mise"), "requires mise")
class MiseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.bin = self.home / ".local/share/bootstrap/python/bin"
        self.bin.mkdir(parents=True)
        self.config = self.home / "config/config.toml"
        self.config.parent.mkdir()
        env = dict(HOME=str(self.home), PATH=os.environ["PATH"], MISE_OFFLINE="1",
                   MISE_CONFIG_DIR=str(self.config.parent), MISE_DATA_DIR=str(self.home / "data"),
                   MISE_CACHE_DIR=str(self.home / "cache"), MISE_STATE_DIR=str(self.home / "state"))
        for context in (patch.dict(os.environ, env, clear=True),
                        patch.multiple(runtime, HOME=self.home, BIN=self.bin)):
            context.start()
            self.addCleanup(context.stop)

    def test_shims_follow_uv_patch_changes_after_repeated_setup(self):
        self.config.write_text('[tools]\nnode = "26"\n')
        for name in ("python", "python3"):
            (self.bin / name).symlink_to(self.home / "interpreter")
        interpreter = self.home / "interpreter"
        interpreter.write_text("#!/bin/sh\necho first\n")
        interpreter.chmod(0o755)
        runtime.link_mise()
        runtime.link_mise()
        interpreter.write_text("#!/bin/sh\necho upgraded\n")
        for name in ("python", "python3"):
            result = subprocess.check_output([self.home / "data/shims" / name],
                                             cwd=self.home, text=True)
            self.assertEqual(result.strip(), "upgraded")
        self.assertIn('node = "26"', self.config.read_text())

    def test_preserves_uninstalled_global_choice(self):
        self.config.write_text('[tools]\npython = "3.13"\n')
        with self.assertRaisesRegex(ValueError, "Existing mise Python"):
            runtime.link_mise()
        self.assertEqual(self.config.read_text(), '[tools]\npython = "3.13"\n')
