import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class FleetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.source = self.home / "private source"
        self.manifest = self.home / "repos.tsv"
        self.manifest.write_text(f"other\tmissing\nt3-fleet\t{self.source}\n")
        self.target = self.home / "dev/t3-fleet"
        self.env = dict(HOME=str(self.home), REPOS_MANIFEST=str(self.manifest),
                        BOOTSTRAP_BACKEND="native", PATH="/usr/bin:/bin", GIT_CONFIG_NOSYSTEM="1")

    def install(self, **env):
        return subprocess.run(["make", "t3-fleet"], cwd=Path(__file__).resolve().parents[1],
                              env={**self.env, **env}, capture_output=True, text=True)

    def fixture(self, code):
        self.source.mkdir()
        (self.source / "install.py").write_text(code)
        for args in (["init", "-q"], ["add", "install.py"],
                     ["-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "fixture"]):
            subprocess.run(["git", *args], cwd=self.source, env=self.env, check=True)

    def test_clones_only_fleet_and_reuses_checkout_with_explicit_cli(self):
        self.fixture("""import os, pathlib
with pathlib.Path('calls').open('a') as log:
    print(os.environ['FLEET_CLI'], file=log)
""")
        cli = self.home / ".local/bin/t3"
        cli.parent.mkdir(parents=True)
        cli.touch(mode=0o755)
        first = self.install()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.source.rename(self.home / "offline")
        second = self.install(FLEET_CLI="/custom/t3")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual((self.target / "calls").read_text().splitlines(), [str(cli), "/custom/t3"])
        self.assertFalse((self.home / "dev/other").exists())

    def test_toml_origin_mismatch_stops_before_install(self):
        self.fixture("raise SystemExit(42)")
        self.target.parent.mkdir()
        self.source.rename(self.target)
        subprocess.run(["git", "remote", "add", "origin", "different"],
                       cwd=self.target, check=True, env=self.env)
        manifest = self.home / "config.toml"
        manifest.write_text("""[bootstrap.repos]
"~/dev/t3-fleet" = { url = "expected", submodules = true }
""")
        result = self.install(REPOS_MANIFEST=str(manifest))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("differs from the private manifest", result.stderr)

    def test_unknown_host_skips_but_install_error_propagates(self):
        self.fixture("import sys; sys.exit('Unrecognized fleet host')")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.target / "install.py").write_text("import sys; sys.exit('Failed to load agent')")
        failed = self.install()
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("Failed to load agent", failed.stderr)

    def test_no_manifest_entry_leaves_existing_directory_alone(self):
        self.manifest.write_text("other\tmissing\n")
        self.target.mkdir(parents=True)
        (self.target / "install.py").write_text("raise SystemExit(42)")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Skipping Fleet", result.stdout)

    @unittest.skipUnless(shutil.which("mise"), "requires mise")
    def test_mise_clones_only_missing_fleet_and_preserves_dirty_checkout(self):
        self.fixture("from pathlib import Path\nPath('installed').touch()")
        env = dict(BOOTSTRAP_BACKEND="mise", PATH=os.environ["PATH"])
        first = self.install(**env)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue((self.target / "installed").exists())
        self.assertFalse((self.home / "dev/other").exists())
        self.source.rename(self.home / "offline")
        (self.target / "install.py").write_text("raise SystemExit(42)")
        again = self.install(**env)
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("42", again.stderr)
