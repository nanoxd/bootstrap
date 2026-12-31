"""Test file and service transitions with a private home and recording tools."""
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
NATIVE = "dev.nanoxd.sim-janitor"
MANAGED = "dev.mise.sim-janitor"


class InstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run([ROOT / "janitor/build.sh"], check=True)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / "Developer & Test | <1>"
        self.tools = self.home / "bin"
        self.tools.mkdir(parents=True)
        self.binary = self.home / ".local/bin/sim-janitor"
        self.binary.parent.mkdir(parents=True)
        self.agents = self.home / "Library/LaunchAgents"
        self.agents.mkdir(parents=True)
        self.calls = self.home / "calls"
        self.loaded = self.home / "loaded"
        self.env = dict(HOME=str(self.home), PATH=f"{self.tools}:{os.environ['PATH']}",
                        BOOTSTRAP_BACKEND="native", SIM_JANITOR_LOAD="0")
        for name in ("launchctl", "mise"):
            self.tool(name, 'echo "unexpected $*" >> "$HOME/calls"; exit 99')
        self.tool("plutil", 'test "$1" = -lint')
        self.tool("xcrun", """case "$*" in
  "simctl list devices -j"|"simctl --set testing list devices -j") echo '{"devices":{}}';;
  *) exit 93;;
esac""")
        self.tool("ps", 'echo "1 0 Ss Wed Dec 30 00:00:00 2026 launchd"')

    def tool(self, name, body):
        file = self.tools / name
        file.write_text("#!/bin/sh\nset -e\n" + body + "\n")
        file.chmod(0o755)

    def install(self, *args, expected=0, installer=ROOT / "sim-janitor-install", **env):
        result = subprocess.run([installer, *args], env=dict(self.env, **env),
                                cwd="/", text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def old_job(self, label):
        self.binary.write_text("#!/usr/bin/python3\nprint('previous')\n")
        self.binary.chmod(0o755)
        plist = self.agents / (label + ".plist")
        plist.write_bytes(plistlib.dumps(dict(Label=label, ProgramArguments=[
            "/usr/bin/python3", str(self.binary), "run"], StartInterval=300, RunAtLoad=True)))
        return plist

    def test_files_only_upgrades_either_label_without_a_checkout_or_runtime_at_launch(self):
        for label in (NATIVE, MANAGED):
            with self.subTest(label=label):
                plist = self.old_job(label)
                self.install()
                self.assertEqual(list(self.agents.iterdir()), [plist])
                job = plistlib.loads(plist.read_bytes())
                self.assertEqual(job["Label"], label)
                self.assertEqual(job["ProgramArguments"], [str(self.binary), "run"])
                self.assertEqual(job["StartInterval"], 300)
                self.assertIs(job["RunAtLoad"], True)
                self.assertEqual(job["WorkingDirectory"], "/")
                self.assertEqual(job["StandardOutPath"], str(self.home / "Library/Logs/sim-janitor.launchd.log"))
                self.assertEqual(job["StandardErrorPath"], job["StandardOutPath"])
                self.assertEqual(job["EnvironmentVariables"], {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"})
                self.assertFalse(self.binary.is_symlink())
                self.assertFalse(self.binary.read_bytes().startswith(b"#!"))
                env = dict(job["EnvironmentVariables"], HOME=str(self.home),
                           SIM_JANITOR_XCRUN=str(self.tools / "xcrun"), SIM_JANITOR_PS=str(self.tools / "ps"))
                log = self.home / "Library/Logs/sim-janitor.log"
                log.unlink(missing_ok=True)
                subprocess.run(job["ProgramArguments"], env=env, cwd="/", check=True, timeout=10)
                self.assertIn("pass done: 0 booted", log.read_text())
                before = self.binary.stat().st_ino, plist.stat().st_ino
                self.install()
                self.assertEqual((self.binary.stat().st_ino, plist.stat().st_ino), before)
                self.install("uninstall", SIM_JANITOR_PREBUILT="/missing")
                self.assertFalse(self.binary.exists())
                self.assertFalse(plist.exists())
                self.assertTrue((self.home / "Library/Caches/sim-janitor/state.json").is_file())
                self.assertFalse(self.calls.exists())

    def test_build_failure_and_invalid_prebuilt_never_replace_the_previous_job(self):
        plist = self.old_job(NATIVE)
        old = self.binary.read_bytes(), plist.read_bytes()
        repo = self.home / "checkout"
        (repo / "janitor").mkdir(parents=True)
        installer = repo / "sim-janitor-install"
        shutil.copy2(ROOT / "sim-janitor-install", installer)
        builder = repo / "janitor/build.sh"
        builder.write_text("#!/bin/sh\nexit 52\n")
        builder.chmod(0o755)
        self.install(expected=52, installer=installer)
        self.install(expected=1, SIM_JANITOR_PREBUILT=str(self.binary))
        self.install(expected=1, SIM_JANITOR_PREBUILT="/bin/echo")
        self.assertEqual((self.binary.read_bytes(), plist.read_bytes()), old)
        self.assertFalse(self.calls.exists())

    def test_prebuilt_install_works_without_a_compiler_or_sources(self):
        repo = self.home / "package"
        repo.mkdir()
        installer = repo / "sim-janitor-install"
        shutil.copy2(ROOT / "sim-janitor-install", installer)
        shutil.copytree(ROOT / "launchd", repo / "launchd")
        prebuilt = ROOT / ".build/sim-janitor"
        self.install(installer=installer, SIM_JANITOR_PREBUILT=str(prebuilt))
        self.assertEqual(self.binary.read_bytes(), prebuilt.read_bytes())
        self.assertTrue(os.access(self.binary, os.X_OK))
        self.assertFalse(self.calls.exists())

    def test_checkout_rejects_stale_sources_and_damaged_builds_before_execution(self):
        repo = self.home / "checkout"
        shutil.copytree(ROOT / "janitor", repo / "janitor")
        launcher = repo / "sim-janitor"
        shutil.copy2(ROOT / "sim-janitor", launcher)
        (repo / ".build").mkdir()
        for name in ("sim-janitor", "sim-janitor.receipt"):
            shutil.copy2(ROOT / ".build" / name, repo / ".build" / name)
        self.tool("blood", "exit 82")
        args = dict(installer=launcher, SIM_JANITOR_XCRUN=str(self.tools / "xcrun"),
                    SIM_JANITOR_PS=str(self.tools / "ps"))
        self.assertIn("no booted devices", self.install("status", **args).stdout)
        source = repo / "janitor/pass.blood"
        original = source.read_bytes()
        source.write_bytes(original + b"\n// changed\n")
        self.install("status", expected=82, **args)
        source.write_bytes(original)
        (repo / ".build/sim-janitor").write_bytes(b"#!/bin/sh\nexit 0\n")
        self.install("status", expected=82, **args)

    def test_missing_manager_does_not_unload_or_replace_managed_job(self):
        plist = self.old_job(MANAGED)
        before = self.binary.read_bytes(), plist.read_bytes()
        self.launchd(MANAGED)
        (self.tools / "mise").unlink()
        for name in ("dirname", "id"):
            (self.tools / name).symlink_to(shutil.which(name))
        result = self.install(expected=1, PATH=str(self.tools))
        self.assertIn("without mise", result.stderr)
        self.assertFalse(self.calls.exists())
        self.assertTrue(self.loaded.exists())
        self.assertEqual((self.binary.read_bytes(), plist.read_bytes()), before)

    def test_loaded_other_label_in_user_domain_blocks_a_new_job(self):
        self.tool("launchctl", '''case "$*" in
  "print user/"*"/dev.mise.sim-janitor") exit 0;;
  *) exit 1;;
esac''')
        result = self.install(expected=1, SIM_JANITOR_LOAD="1")
        self.assertIn("Other janitor still loaded", result.stderr)
        self.assertFalse(self.binary.exists())
        self.assertEqual(list(self.agents.iterdir()), [])

    def launchd(self, label):
        self.loaded.touch()
        self.env.update(SIM_JANITOR_LOAD="1", JOB=label)
        self.tool("launchctl", '''case "$1" in
  print) test "$2" = "user/$(id -u)/$JOB" && test -e "$HOME/loaded" || exit 1;;
  bootout) echo "$*" >> "$HOME/calls"; rm "$HOME/loaded";;
  enable) echo "$*" >> "$HOME/calls";;
  bootstrap)
    echo "$*" >> "$HOME/calls"
    if test -n "$FAIL_NEW"; then grep -q python3 "$3" || exit 71; fi
    touch "$HOME/loaded";;
  *) exit 99;;
esac''')

    def test_loaded_native_job_reloads_once_and_uninstalls_in_its_own_domain(self):
        plist = self.old_job(NATIVE)
        self.launchd(NATIVE)
        self.install(BOOTSTRAP_BACKEND="mise")
        self.assertTrue(self.loaded.exists())
        self.assertTrue(plist.is_file())
        first = self.calls.read_text().splitlines()
        self.assertEqual([line.split()[0] for line in first], ["bootout", "enable", "bootstrap"])
        self.install()
        self.assertEqual(self.calls.read_text().splitlines(), first)
        self.install("uninstall")
        self.assertFalse(self.loaded.exists())
        self.assertIn(f"bootout user/{os.getuid()}/{NATIVE}", self.calls.read_text())
        self.assertFalse(plist.exists())

    def test_failed_activation_restores_previous_files_and_active_label(self):
        self.tool("mise", '''echo 'partially written' > "$HOME/Library/LaunchAgents/dev.mise.sim-janitor.plist"
exit 71''')
        for label in (NATIVE, MANAGED):
            with self.subTest(label=label):
                plist = self.old_job(label)
                self.launchd(label)
                before = self.binary.read_bytes(), plist.read_bytes()
                self.install(expected=71, FAIL_NEW="1")
                self.assertEqual((self.binary.read_bytes(), plist.read_bytes()), before)
                self.assertTrue(os.access(self.binary, os.X_OK))
                self.assertTrue(self.loaded.exists())
                self.assertEqual(self.calls.read_text().splitlines()[-1],
                                 f"bootstrap user/{os.getuid()} {plist}")
                self.assertEqual(list(self.agents.iterdir()), [plist])
                self.assertEqual(list(self.binary.parent.iterdir()), [self.binary])
                plist.unlink()
