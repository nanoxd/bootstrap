from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class InstallSchedule(unittest.TestCase):
    def test_install_schedules_only_the_stable_mise_checkout(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            repo = home / "dev/bootstrap"
            repo.mkdir(parents=True)
            for name in ("Makefile", "profiles.py"):
                shutil.copy(name, repo)
            for name, script in {
                "setup": "exit 0", "omarchy": "exit 0",
                "mise": 'echo "$DRIFT_PROFILE $*" >> "$HOME/jobs"',
            }.items():
                tool = repo / name
                tool.write_text("#!/bin/sh\n" + script + "\n")
                tool.chmod(0o755)
            (repo / "mise_packages.py").write_text("pass")
            def install(**options):
                env = dict(HOME=temp, BOOTSTRAP_BACKEND=options.pop("BOOTSTRAP_BACKEND", "mise"), PATH=f"{repo}:/usr/bin:/bin", **options)
                subprocess.run(["/usr/bin/make", "install"], cwd=repo, env=env,
                               capture_output=True, check=True)
            install()
            install(BOOTSTRAP_PROFILE="personal", OMARCHY_PROFILE="workstation")
            install(BOOTSTRAP_BACKEND="native")
            repo = repo.rename(home / "alternate")
            install()
            expected = {
                "darwin": ["server bootstrap macos launchd-agents apply --yes",
                           "personal bootstrap macos launchd-agents apply --yes"],
                "linux": ["worker bootstrap linux systemd-units apply --yes",
                          "workstation bootstrap linux systemd-units apply --yes"],
            }
            self.assertEqual((home / "jobs").read_text().splitlines(), expected[sys.platform])
