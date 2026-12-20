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
