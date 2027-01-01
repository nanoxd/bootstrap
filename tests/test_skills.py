import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class SkillsTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.installer = self.root / "agent config/agent-config"
        self.installer.parent.mkdir()
        self.log = self.root / "steps"
        self.preflight = "agent-config --help"
        self.mirror = "agent-config --skills-only --apply"
        for tool in (self.root / "skl", self.installer):
            tool.write_text('''#!/bin/sh
echo "${0##*/} $*" >> "$HOME/steps"
if [ "$1" = --help ]; then
    if [ "$FAIL" != legacy ]; then echo "--skills-only"; fi
    exit 0
fi
if [ "$1" = sync ] && [ "$FAIL" = sync ]; then
    rm -f "$HOME/.claude/skills/demo"
    exit 17
fi
if [ "$1" = --skills-only ] && [ -d "$HOME/.agents/skills/demo" ]; then
    ln -s "$HOME/.agents/skills/demo" "$HOME/.claude/skills/demo" || exit 1
fi
test "$1" != "$FAIL"
''')
            tool.chmod(0o755)

    def skills(self, fail=""):
        env = dict(os.environ, HOME=str(self.root), FAIL=fail,
                   PATH=f"{self.root}:/usr/bin:/bin", AGENT_CONFIG_DIR=str(self.installer.parent))
        return subprocess.run(["make", "skills", "SKL_SYNC_FLAGS=--locked"],
                              cwd=Path(__file__).parents[1], env=env, capture_output=True, text=True)

    def test_routine_sync_preserves_profile_and_runs_only_skill_mirror(self):
        result = self.skills()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text().splitlines(), [
            self.preflight, "skl sync --locked", self.mirror, "skl doctor"])

    def test_legacy_installer_stops_before_sync(self):
        result = self.skills("legacy")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Update agent-config", result.stderr)
        self.assertEqual(self.log.read_text().splitlines(), [self.preflight])

    def test_preflight_with_extra_arguments_does_not_run_an_installer(self):
        env = dict(HOME=str(self.root), AGENT_CONFIG_DIR=str(self.installer.parent), PATH="/usr/bin:/bin")
        for args in (["--prepare-skills", "--apply"], ["--skills-only"]):
            with self.subTest(args=args):
                result = subprocess.run(["./agent-config", *args], cwd=Path(__file__).parents[1],
                                        env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn("Usage:", result.stderr)
                self.assertFalse(self.log.exists())

    def test_unbuilt_checkout_cannot_remove_skill_links_when_build_fails(self):
        self.installer.write_text("#!/bin/sh\nexit 1\n")
        shared = self.root / ".agents/skills/demo"
        shared.mkdir(parents=True)
        link = self.root / ".claude/skills/demo"
        link.parent.mkdir(parents=True)
        link.symlink_to(shared)
        native = self.installer.parent / "native"
        native.mkdir()
        (native / "package.blood").write_text('Package {\n    toolchain: "0.0.30"\n}\n')
        for tool, body in ((self.root / "blood", "echo 'blood 0.0.30'"),
                           (self.installer.parent / "build.sh", 'echo build >> "$HOME/steps"; exit 43')):
            tool.write_text("#!/bin/sh\n" + body + "\n")
            tool.chmod(0o755)
        failed = self.skills("sync")
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("43", failed.stderr)
        self.assertEqual(self.log.read_text().splitlines(), ["build"])
        self.assertEqual(link.resolve(), shared.resolve())

    def test_partial_sync_restores_mirror_and_preserves_sync_failure(self):
        shared = self.root / ".agents/skills/demo"
        shared.mkdir(parents=True)
        claude = self.root / ".claude/skills/demo"
        claude.parent.mkdir(parents=True)
        claude.symlink_to(shared)
        result = self.skills("sync")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Error 17", result.stderr)
        self.assertEqual(claude.resolve(), shared.resolve())
        self.assertEqual(self.log.read_text().splitlines(), [
            self.preflight, "skl sync --locked", self.mirror])

    def test_failed_sync_without_shared_skills_skips_mirror(self):
        self.assertNotEqual(self.skills("sync").returncode, 0)
        self.assertEqual(self.log.read_text().splitlines(), [self.preflight, "skl sync --locked"])

    def test_mirror_and_doctor_failures_propagate(self):
        for step in ("--skills-only", "doctor"):
            with self.subTest(step=step):
                self.log.write_text("")
                self.assertNotEqual(self.skills(step).returncode, 0)
                self.assertEqual(self.log.read_text().splitlines()[-1],
                                 "skl doctor" if step == "doctor" else self.mirror)

    def test_setup_continues_after_profile_or_skill_failure(self):
        setup = (Path(__file__).parents[1] / "setup").read_text()
        tail = setup[setup.index("profile_file="):]
        stubs = """
set -e
fancy_echo() { :; }
skl() { echo "$1"; test "$FAIL" != "$1"; }
make() { echo "$1"; test "$FAIL" != "$1"; }
"""
        for fail, expected in [
            ("profile", ["profile", "sim-janitor", "t3-fleet", "spotlight-exclusions"]),
            ("skills", ["profile", "skills", "sim-janitor", "t3-fleet", "spotlight-exclusions"]),
        ]:
            result = subprocess.run(["/bin/bash", "-c", stubs + tail], cwd=self.root,
                                    env={"HOME": str(self.root), "FAIL": fail,
                                         "BOOTSTRAP_PROFILE": "personal",
                                         "PACKAGE_BACKEND": "mise", "BOOTSTRAP_BACKEND": "mise"},
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("make skills", result.stderr)
            self.assertEqual(result.stdout.splitlines(), expected)
