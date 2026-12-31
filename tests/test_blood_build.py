"""Exercise the build boundary without fetching a compiler or touching the user's home."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class BloodBuildTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / "new user"
        self.project = self.home / "private checkout"
        self.project.mkdir(parents=True)
        self.manifest = self.project / "package.blood"
        self.manifest.write_text('Package {\n    toolchain: "0.0.29"\n}\n')
        self.bin = self.home / "bin"
        self.chain = self.home / ".blood/toolchains/v0.0.29"
        self.log = self.home / "steps"
        self.tool(self.bin / "blood", "echo 'blood 0.0.28'")
        self.tool(self.bin / "uname", "echo 'Linux x86_64'")
        self.tool(self.bin / "curl", '''while [ "$1" != -o ]; do shift; done
echo "download $2" >> "$HOME/steps"
echo damaged > "$2"''')
        self.tool(self.bin / "tar", 'echo unpack >> "$HOME/steps"; exit 77')
        self.tool(self.project / "build.sh", '''echo "build $(command -v blood)" >> "$HOME/steps"
echo "build output"
exit "$BUILD_STATUS"''')

    def tool(self, script, body):
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
        script.chmod(0o755)

    def build(self, **env):
        return subprocess.run([Path(__file__).resolve().parents[1] / "blood-build", self.project],
                              env=dict(HOME=str(self.home), PATH=f"{self.bin}:/usr/bin:/bin",
                                       BUILD_STATUS="0", **env), capture_output=True, text=True, timeout=8)

    def test_managed_pin_beats_old_path_without_moving_the_default(self):
        self.tool(self.chain / "blood", "echo 'blood 0.0.29 (fixture)'")
        default = self.home / ".blood/default"
        default.symlink_to(self.bin)
        self.tool(self.home / ".local/bin/fleet-run", '''test "$1 $2 $3" = "--class focused --"
shift 3
echo reservation >> "$HOME/steps"
exec "$@"''')
        result = self.build(BLOOD_OFFLINE="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"{self.chain}\n")
        self.assertIn("build output", result.stderr)
        self.assertEqual(self.log.read_text().splitlines(), ["reservation", f"build {self.chain}/blood"])
        self.assertEqual(default.resolve(), self.bin)
        again = self.build(FLEET_JOB="outer", BLOOD_OFFLINE="1")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self.log.read_text().count("reservation"), 1)

    def test_use_matching_path_without_creating_a_default(self):
        self.tool(self.bin / "blood", "echo 'blood 0.0.29'")
        result = self.build(BLOOD_OFFLINE="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"{self.bin}\n")
        self.assertFalse((self.home / ".blood").exists())

    def test_offline_and_wrong_pin_do_not_fetch_or_build(self):
        self.assertNotEqual(self.build(BLOOD_OFFLINE="1").returncode, 0)
        self.manifest.write_text('Package {\n    toolchain: "0.0.28"\n}\n')
        self.assertNotEqual(self.build().returncode, 0)
        self.assertFalse(self.log.exists())

    def test_damaged_archive_never_reaches_tar_or_the_build(self):
        result = self.build()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Checksum mismatch", result.stderr)
        lines = self.log.read_text().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("download "))
        self.assertTrue(lines[0].endswith("/blood-0.0.29-linux-x86_64.tar.gz"))
        self.assertEqual(list(self.chain.parent.iterdir()), [])

    def test_wrong_managed_compiler_stays_untouched(self):
        self.tool(self.chain / "blood", "echo 'blood 0.0.290'")
        marker = self.chain / "keep"
        marker.touch()
        result = self.build()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Expected Blood", result.stderr)
        self.assertTrue(marker.exists())
        self.assertFalse(self.log.exists())

    def test_no_download_through_redirected_directory(self):
        (self.home / ".blood").symlink_to(self.bin)
        result = self.build()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("redirected", result.stderr)
        self.assertFalse((self.bin / "toolchains").exists())
        self.assertFalse(self.log.exists())
