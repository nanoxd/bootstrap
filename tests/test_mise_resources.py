import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ResourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.env = dict(HOME=str(self.home), PATH=str(self.home) + ":" + os.environ["PATH"],
                        BOOTSTRAP_BACKEND="mise", MISE_ENV="unrelated",
                        MISE_GLOBAL_CONFIG_FILE="/unexpected")
        self.agents = self.home / "Library/LaunchAgents"
        self.agents.mkdir(parents=True)
        self.log = self.home / "calls"

    def tool(self, name, body):
        tool = self.home / name
        tool.write_text("#!/bin/sh\nset -e\n" + body)
        tool.chmod(0o755)

    def execute(self, *cmd, **extra):
        return subprocess.run(cmd, env=dict(self.env, **extra), cwd=ROOT,
                              text=True, capture_output=True, timeout=20)

    def test_resources_are_scoped(self):
        self.tool("mise", '''test -z "$MISE_ENV$MISE_GLOBAL_CONFIG_FILE" || exit 3
test "$MISE_CONFIG_DIR" = "$PWD" || exit 4
echo "$@"
cat config.toml''')
        for name, action, expected, declaration in (
            ("login-shell", "apply", "user apply --yes", 'login_shell = "fish"'),
            ("docker-socket", "plan", "services apply --dry-run", '[bootstrap.services."docker.socket"]'),
            ("sim-janitor", "plan", "macos launchd-agents apply --dry-run", "start_interval = 300"),
        ):
            result = self.execute("/usr/bin/python3", "-B", "mise_resource.py", name, action)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines()[0], "bootstrap " + expected)
            self.assertIn(declaration, result.stdout)

    def test_janitor_does_not_duplicate_existing_install(self):
        self.tool("launchctl", "exit 1")
        self.tool("plutil", "exit 0")
        self.tool("mise", 'echo "$@" >> "$HOME/calls"')
        result = self.execute("./sim-janitor-install")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text().strip(), "bootstrap macos launchd-agents apply --yes")
        self.assertTrue(os.access(self.home / ".local/bin/sim-janitor", os.X_OK))
        self.log.write_text("")
        result = self.execute("./sim-janitor-install", SIM_JANITOR_LOAD="0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.agents / "dev.nanoxd.sim-janitor.plist").is_file())
        (self.agents / "dev.mise.sim-janitor.plist").touch()
        self.assertNotEqual(self.execute("./sim-janitor-install").returncode, 0)
        self.assertEqual(self.log.read_text(), "")

    def test_loaded_legacy_agent_blocks_second_label(self):
        self.tool("launchctl", "exit 0")
        self.tool("mise", 'echo called >> "$HOME/calls"')
        result = self.execute("./sim-janitor-install")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Other janitor", result.stderr)
        self.assertFalse(self.log.exists())

    @unittest.skipUnless(shutil.which("mise"), "mise integration")
    def test_personal_repos_skip_existing_continue_and_clone(self):
        source = self.home / "source"
        subprocess.run(["git", "init", "-q", source], check=True, env=self.env)
        (source / "README").write_text("fixture")
        subprocess.run(["git", "-C", source, "add", "README"], check=True, env=self.env)
        subprocess.run(["git", "-C", source, "-c", "user.name=test", "-c",
                        "user.email=test@example.org", "commit", "-qm", "fixture"],
                       check=True, env=self.env)
        dev = self.home / "dev"
        dev.mkdir()
        (dev / "keep").write_text("mine")
        manifest = self.home / "repos.tsv"
        manifest.write_text(f"keep\t{source}\nfail\t{source}/absent\napps/ok\t{source}\n")
        env = dict(REPOS_MANIFEST=str(manifest))
        plan = self.execute("./repos", "plan", **env)
        self.assertIn("--recurse-submodules", plan.stdout + plan.stderr)
        self.assertFalse((dev / "apps").exists())
        result = self.execute("./repos", **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("failed to clone", result.stderr)
        self.assertEqual((dev / "keep").read_text(), "mine")
        self.assertEqual((dev / "apps/ok/README").read_text(), "fixture")
