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
test "$PWD" = / || exit 4
printf "%s\\n" "$*"
cat "$MISE_CONFIG_DIR/config.$2.toml"''')
        for expected, declaration in (
            ("firewall apply --dry-run", 'state = "enabled"'),
            ("user apply --yes", 'login_shell = "fish"'),
            ("services apply --dry-run", '[bootstrap.services."docker.socket"]'),
            ("macos launchd-agents apply --dry-run", "start_interval = 300"),
        ):
            result = self.execute("./mise-bootstrap", *expected.split())
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines()[0], "-E " + expected.split()[0] + " bootstrap " + expected)
            self.assertIn(declaration, result.stdout)
            if expected.startswith("macos launchd-agents"):
                self.assertIn('program = "{{env.HOME}}/.local/bin/sim-janitor"', result.stdout)
                self.assertIn('args = ["run"]', result.stdout)

    def test_firewall_uses_native_only_before_mise_or_in_recovery(self):
        setup = (ROOT / "setup").read_text()
        block = setup[setup.index("# On a fresh Mac"):setup.index("make desktop-power")]
        block = block.replace("/usr/libexec/ApplicationFirewall/socketfilterfw", "socketfilterfw")
        self.tool("socketfilterfw", 'echo "State = $STATE"')
        self.tool("sudo", 'echo "$*" >> "$HOME/calls"')
        self.tool("mise", 'exit "$PROBE"')
        self.tool("mise-bootstrap", 'echo "$*" >> "$HOME/calls"; exit "$APPLY"')
        (self.home / "grep").symlink_to(shutil.which("grep"))
        for backend, probe, state, apply, expected in (
            ("mise", 0, 0, 0, "firewall apply --yes"),
            ("mise", 0, 0, 1, "firewall apply --yes"),
            ("mise", 1, 0, 0, "socketfilterfw --setglobalstate on"),
            ("native", 0, 0, 0, "socketfilterfw --setglobalstate on"),
            ("native", 0, 2, 0, ""),
        ):
            self.log.write_text("")
            env = dict(self.env, PATH=str(self.home), BOOTSTRAP_BACKEND=backend,
                       PROBE=str(probe), STATE=str(state), APPLY=str(apply))
            result = subprocess.run(["/bin/bash", "-ec", block], cwd=self.home, env=env)
            self.assertEqual(result.returncode, apply)
            self.assertEqual(self.log.read_text().strip(), expected)

    def test_janitor_does_not_duplicate_existing_install(self):
        subprocess.run([ROOT / "janitor/build.sh"], check=True)
        self.tool("launchctl", "exit 1")
        self.tool("plutil", "exit 0")
        self.tool("mise", 'printf "%s\\n" "$*" >> "$HOME/calls"')
        result = self.execute("./sim-janitor-install")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text().strip(), "-E macos bootstrap macos launchd-agents apply --yes")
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
    def test_agent_config_fast_forwards_but_never_applies_a_dirty_tree(self):
        source = self.home / "source"
        target = self.home / "dev/agent-config"
        self.tool("gh", "echo https")
        self.tool("uv", "exit 89")
        self.tool("blood", "echo 'blood 0.0.29'")
        self.env["BLOOD_OFFLINE"] = "1"
        self.execute("git", "init", "-q", str(source)).check_returncode()
        self.execute("git", "config", "--global", f"url.{source}.insteadOf",
                     "https://github.com/nanoxd/agent-config.git").check_returncode()
        (source / "native").mkdir()
        (source / "native/package.blood").write_text('Package {\n    toolchain: "0.0.29"\n}\n')
        launcher = source / "agent-config"
        launcher.write_text("""#!/bin/sh
set -e
cd "$(dirname "$0")"
cmp -s native/version .git/built || exit 1
case "$*" in
  --help) echo '--skills-only' ;;
  --apply) cat .git/built >> "$HOME/calls" ;;
  *) exit 2 ;;
esac
""")
        build = source / "build.sh"
        build.write_text('#!/bin/sh\ncd "$(dirname "$0")" && cp native/version .git/built\n')
        for script in (launcher, build):
            script.chmod(0o755)
        for version in ("first", "next"):
            (source / "native/version").write_text(version + "\n")
            self.execute("git", "-C", str(source), "add", "agent-config", "build.sh", "native").check_returncode()
            self.execute("git", "-C", str(source), "-c", "user.name=test", "-c",
                         "user.email=test@example.org", "commit", "-qm", version).check_returncode()
            result = self.execute("./agent-config")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((target / "native/version").read_text().strip(), version)
        (target / "native/version").write_text("local")
        self.assertNotEqual(self.execute("./agent-config").returncode, 0)
        self.assertEqual((target / "native/version").read_text(), "local")
        self.assertEqual(self.log.read_text().splitlines(), ["first", "next"])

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
        (dev / "broken").symlink_to(dev / "absent")
        manifest = self.home / "dev/agent-config/repos/config.toml"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(f"""[bootstrap.repos]
"~/dev/keep" = {{ url = "{source}", submodules = true }}
"~/dev/broken" = {{ url = "{source}", submodules = true }}
"~/dev/fail" = {{ url = "{source}/absent", submodules = true }}
"~/dev/apps/ok" = {{ url = "{source}", submodules = true }}
""")
        plan = self.execute("./repos", "plan")
        self.assertIn("--recurse-submodules", plan.stdout + plan.stderr)
        self.assertFalse((dev / "apps").exists())
        result = self.execute("./repos")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("failed to clone", result.stderr)
        self.assertEqual((dev / "keep").read_text(), "mine")
        self.assertEqual((dev / "apps/ok/README").read_text(), "fixture")

        self.assertTrue((dev / "broken").is_symlink())
        self.assertNotIn("broken", result.stderr)
        (dev / "apps/ok/README").write_text("local edit")
        repeat = self.execute("./repos")
        self.assertIn("Exists: apps/ok", repeat.stdout)
        self.assertEqual((dev / "apps/ok/README").read_text(), "local edit")

    @unittest.skipUnless(shutil.which("mise"), "requires mise")
    def test_batch_uses_one_isolated_mise_invocation_and_skips_dirty_checkout(self):
        source = self.home / "source"
        subprocess.run(["git", "init", "-q", source], env=self.env, check=True)
        dev = self.home / "dev"
        existing = dev / "local"
        subprocess.run(["git", "init", "-q", existing], env=self.env, check=True)
        (existing / "README").write_text("mine")
        manifest = dev / "agent-config/repos/config.toml"
        manifest.parent.mkdir(parents=True)
        manifest.write_text("[bootstrap.repos]\n" + "".join(
            f'"~/dev/{name}" = {{ url = "{source}", submodules = true }}\n'
            for name in ("local", "one", "apps/two")))
        (manifest.parent / "config.local.toml").write_text(
            f'[bootstrap.repos]\n"~/dev/unrelated" = {{ url = "{source}" }}\n')
        self.tool("mise", f'echo call >> "$HOME/calls"\nexec "{shutil.which("mise")}" "$@"')
        for action in ("plan", "apply", "apply"):
            result = self.execute("./repos", action)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.log.read_text().splitlines(), ["call"] if action == "plan" else ["call", "call"])
            for name in ("one", "apps/two"):
                self.assertEqual((dev / name / ".git").is_dir(), action != "plan")
            self.assertFalse((dev / "unrelated").exists())
            self.assertEqual((existing / "README").read_text(), "mine")
            self.assertNotIn("failed", result.stderr.lower())

    def test_invalid_repo_manifest_stops_before_first_clone(self):
        manifest = self.home / "config.toml"
        manifest.write_text("""[bootstrap.repos]
"~/dev/ok" = { url = "local", submodules = true }
"~/dev/../escape" = { url = "local", submodules = true }
""")
        self.tool("mise", 'echo called > "$HOME/calls"')
        result = self.execute("./repos", REPOS_MANIFEST=str(manifest))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("config.toml:3", result.stderr)
        self.assertFalse(self.log.exists())

    def test_native_clone_uses_legacy_manifest_with_custom_dev_dir(self):
        source = self.home / "source"
        subprocess.run(["git", "init", "-q", source], check=True, env=self.env)
        manifest = self.home / "repos.tsv"
        manifest.write_text(f"apps/old\t{source}\n")
        dev = self.home / "custom dev"
        result = self.execute("./repos", REPOS_MANIFEST=str(manifest),
                              BOOTSTRAP_BACKEND="native", DEV_DIR=str(dev))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((dev / "apps/old/.git").is_dir())
