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
                        BOOTSTRAP_BACKEND="native", PATH="/usr/bin:/bin", GIT_CONFIG_NOSYSTEM="1",
                        BLOOD_OFFLINE="1")
        self.compiler = self.home / ".blood/toolchains/v0.0.28/blood"
        self.compiler.parent.mkdir(parents=True)
        self.compiler.write_text("#!/bin/sh\necho 'blood 0.0.28 (fixture)'\n")
        self.compiler.chmod(0o755)

    def install(self, **env):
        return subprocess.run(["make", "t3-fleet"], cwd=Path(__file__).resolve().parents[1],
                              env={**self.env, **env}, capture_output=True, text=True)

    def fixture(self, body):
        provision = self.source / "provision"
        provision.mkdir(parents=True)
        (self.source / "install.py").write_text("raise SystemExit('ran the old installer')")
        (provision / "package.blood").write_text('Package {\n    toolchain: "0.0.28"\n}\n')
        build = provision / "build.sh"
        build.write_text("""#!/bin/sh
set -e
cd "$(dirname "$0")"
echo build >> "$HOME/steps"
test "$(command -v blood)" = "$HOME/.blood/toolchains/v0.0.28/blood"
cp fixture fleet-install
chmod +x fleet-install
""")
        build.chmod(0o755)
        (provision / "fixture").write_text("""#!/bin/sh
set -e
test "$#" -eq 1 && test "$1" = --apply || exit 18
test "$(command -v blood)" = "$HOME/.blood/toolchains/v0.0.28/blood"
echo apply >> "$HOME/steps"
""" + body)
        for args in (["init", "-q"], ["add", "install.py", "provision"],
                     ["-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "fixture"]):
            subprocess.run(["git", *args], cwd=self.source, env=self.env, check=True)

    def test_clones_only_fleet_and_reuses_checkout_with_explicit_cli(self):
        self.fixture('echo "$FLEET_CLI" >> calls')
        cli = self.home / ".local/bin/t3"
        cli.parent.mkdir(parents=True)
        cli.touch(mode=0o755)
        first = self.install()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.source.rename(self.home / "offline")
        second = self.install(FLEET_CLI="/custom/t3")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual((self.target / "calls").read_text().splitlines(), [str(cli), "/custom/t3"])
        self.assertEqual((self.home / "steps").read_text().splitlines(), ["build", "apply"] * 2)
        self.assertFalse((self.home / "dev/other").exists())

    def test_toml_origin_mismatch_stops_before_install(self):
        self.fixture("exit 42")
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
        self.assertFalse((self.home / "steps").exists())

    def test_only_exact_unknown_host_refusal_is_a_skip(self):
        self.fixture('echo "Unrecognized Fleet host or platform" >&2; exit 1')
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Skipping Fleet", result.stdout)
        for body in ("echo 'Failed to load agent' >&2; exit 1",
                     "echo 'Unrecognized Fleet host or platform' >&2; exit 2",
                     "echo 'Unrecognized Fleet host or platform' >&2; echo error >&2; exit 1"):
            with self.subTest(body=body):
                (self.target / "provision/fixture").write_text("#!/bin/sh\n" + body)
                failed = self.install()
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn(body.split("'")[1], failed.stderr)

    def test_failed_build_never_applies_a_stale_installer(self):
        self.fixture("exit 0")
        self.assertEqual(self.install().returncode, 0)
        (self.target / "provision/build.sh").write_text("#!/bin/sh\nexit 42\n")
        failed = self.install()
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("42", failed.stderr)
        self.assertEqual((self.home / "steps").read_text().splitlines(), ["build", "apply"])

    def test_old_checkout_stops_before_the_python_installer(self):
        self.fixture("exit 0")
        self.target.parent.mkdir()
        self.source.rename(self.target)
        subprocess.run(["git", "remote", "add", "origin", str(self.source)],
                       cwd=self.target, check=True, env=self.env)
        (self.target / "provision").rename(self.target / "old")
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing native build", result.stderr)
        self.assertNotIn("ran the old installer", result.stderr)

    def test_missing_native_executable_is_an_error(self):
        self.fixture("exit 0")
        self.assertEqual(self.install().returncode, 0)
        (self.target / "provision/fleet-install").unlink()
        (self.target / "provision/build.sh").write_text("#!/bin/sh\nexit 0\n")
        failed = self.install()
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("did not produce provision/fleet-install", failed.stderr)
        self.assertNotIn("Traceback", failed.stderr)

    def test_no_manifest_entry_leaves_existing_directory_alone(self):
        self.manifest.write_text("other\tmissing\n")
        self.target.mkdir(parents=True)
        (self.target / "install.py").write_text("raise SystemExit(42)")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Skipping Fleet", result.stdout)

    @unittest.skipUnless(shutil.which("mise"), "requires mise")
    def test_mise_clones_only_missing_fleet_and_preserves_dirty_checkout(self):
        self.fixture("touch installed")
        env = dict(BOOTSTRAP_BACKEND="mise", PATH=os.environ["PATH"])
        first = self.install(**env)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue((self.target / "installed").exists())
        self.assertFalse((self.home / "dev/other").exists())
        self.source.rename(self.home / "offline")
        (self.target / "provision/fixture").write_text("#!/bin/sh\nexit 42\n")
        again = self.install(**env)
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("42", again.stderr)
