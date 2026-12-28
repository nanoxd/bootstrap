import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import mise_preview as preview

ROOT = Path(__file__).resolve().parents[1]


def packages(config):
    return re.findall(r'^"([^"]+)"', config, re.M)


class PreviewTests(unittest.TestCase):
    def test_brewfile_parity(self):
        expected = []
        guards = {}
        for profile, filename in (("server", "Brewfile"), ("personal", "Brewfile.personal")):
            for line in (ROOT / filename).read_text().splitlines():
                if not line.startswith(("brew ", "cask ")):
                    continue
                key = ("brew:" if line.startswith("brew ") else "brew-cask:") + line.split("'")[1]
                expected.append(key)
                if "unless" in line:
                    guards[key] = line.split("'")[3]
            with patch.object(Path, "is_dir", return_value=False):
                self.assertCountEqual(packages(preview.configuration("darwin", profile, "")), expected)
        self.assertEqual(preview.APPS, guards)
        with patch.object(Path, "is_dir", return_value=True):
            actual = packages(preview.configuration("darwin", "personal", ""))
            self.assertCountEqual(actual, set(expected) - set(guards))

    def test_omarchy_profiles_and_existing_providers(self):
        script = (ROOT / "omarchy").read_text()
        base = re.search(r"^packages=\(([^)]+)\)", script, re.M)[1].split()
        extras = re.findall(r"packages\+=\(([^)]+)\)", script)
        with tempfile.TemporaryDirectory() as path:
            full = packages(preview.configuration("linux", "workstation", path))
            self.assertCountEqual(full, ["pacman:" + p for p in base + extras])
            for tool in ("cargo", "just"):
                binary = Path(path) / tool
                binary.touch(mode=0o755)
            worker = packages(preview.configuration("linux", "worker", path))
            self.assertCountEqual(worker, ["pacman:" + p for p in base])
            self.assertCountEqual(packages(preview.configuration("linux", "workstation", path)),
                                  worker + ["pacman:postgresql-libs"])

    def test_reject_wrong_platform_profile(self):
        with self.assertRaises(ValueError):
            preview.configuration("linux", "personal", "")

    def test_make_targets_isolate_config_and_restrict_commands(self):
        with tempfile.TemporaryDirectory() as path:
            tool = Path(path) / "mise"
            tool.write_text("""#!/bin/sh
if [ "$1" = --version ]; then echo 2026.12.15; exit; fi
test "$HOME" = "$MISE_CONFIG_DIR" && test -f "$HOME/config.toml" || exit 2
test -z "$MISE_ENV" && test -z "$MISE_GLOBAL_CONFIG_FILE" || exit 3
echo "$@"
""")
            tool.chmod(0o755)
            env = dict(os.environ, PATH=path + ":/usr/bin:/bin", MISE_ENV="unexpected",
                       MISE_GLOBAL_CONFIG_FILE="/unrelated", BOOTSTRAP_PROFILE="server",
                       OMARCHY_PROFILE="worker")
            for target, command in (("mise-plan", "bootstrap plan --unprivileged"),
                                    ("mise-status", "bootstrap packages status")):
                output = subprocess.check_output(["make", "-s", target], cwd=ROOT, env=env, text=True)
                self.assertEqual(output.strip(), command)
