from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class BackendTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for name in ("Makefile", "omarchy"):
            shutil.copy(ROOT / name, self.home)
        self.env = dict(HOME=tmp.name, PATH=tmp.name, OS_NAME="Darwin",
                        CPU="arm64")
        self.tool("uname", 'if [ "$1" = -s ]; then echo "$OS_NAME"; else echo "$CPU"; fi')
        self.tool("brew", '''echo "brew $*" >> calls
if [ "$*" = "install mise" ]; then
  /bin/cp "$HOME/provider" "$HOME/mise"
fi''')
        self.tool("provider", 'echo "mise $*" >> calls')
        self.tool("macOS", 'echo "preferences $MACOS_BACKEND" >> calls')
        (self.home / "audit").write_text('import os; print("audit", os.environ["AUDIT_BACKEND"])')
        for script in ("cli_installs.py", "python_runtime.py"):
            (self.home / script).write_text("")
        (self.home / "mise_tools.py").write_text(
            'import sys; print("tools", *sys.argv[1:], file=open("calls", "a"))')
        (self.home / "allowed_signers.py").write_text(
            'import sys\nif sys.argv[1] == "install": print("signers", file=open("calls", "a"))\n')
        (self.home / "github_access.py").write_text(
            'import sys\nprint("github", sys.argv[1], file=open("calls", "a"))\n')
        (self.home / "dotfiles.py").write_text('import sys; print(sys.argv[1])')
        (self.home / "mise_packages.py").write_text(
            'import subprocess, sys\nsubprocess.run(["mise", sys.argv[1]], check=True)\n')

    def tool(self, name, body):
        path = self.home / name
        path.write_text("#!/bin/sh\nset -e\n" + body + "\n")
        path.chmod(0o755)

    def make(self, *args, **env):
        log = self.home / "calls"
        log.write_text("")
        result = subprocess.run(["/usr/bin/make", "-s", *args], env=dict(self.env, **env),
                                cwd=self.home, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return log.read_text().splitlines(), result.stdout

    def test_update_runs_new_checkout_in_order_and_stops_on_failure(self):
        (self.home / "repositories.py").write_text('print("preflight", file=open("calls", "a"))')
        self.tool("dispatch", 'echo "$1" >> calls; test "$1" != "$FAIL"')
        for fail, expected in (("", ["apply-resources", "check"]), ("apply-resources", ["apply-resources"])):
            log = self.home / "calls"
            log.write_text("")
            result = subprocess.run(["/usr/bin/make", "-s", "update", "MAKE=./dispatch"],
                                    cwd=self.home, env=dict(self.env, FAIL=fail), capture_output=True)
            self.assertEqual(result.returncode == 0, not fail)
            self.assertEqual(log.read_text().splitlines(), ["preflight", *expected])

    def test_update_records_once_and_standalone_apply_still_records(self):
        (self.home / "repositories.py").write_text("")
        (self.home / "verify_dotfiles.py").write_text("")
        self.tool("mise", 'echo "$*" >> calls')
        for target in ("update", "apply"):
            calls, _ = self.make(target)
            self.assertEqual(calls.count("drift"), 1)
            self.assertEqual(calls.count("signers"), 1)
            self.assertEqual(calls.count("github install"), 1)
            self.assertEqual(calls.count("github audit"), target == "update")
            self.assertLess(calls.index("apply"), calls.index("drift"))

    def test_check_reuses_only_successful_audits_and_keeps_failures(self):
        (self.home / "verify_dotfiles.py").write_text(
            'import sys; print("verify", sys.argv[1:], file=open("calls", "a"))')
        for code in (0, 1):
            (self.home / "audit").write_text(f"raise SystemExit({code})")
            log = self.home / "calls"
            log.write_text("")
            result = subprocess.run(["/usr/bin/make", "-s", "check"], cwd=self.home,
                                    env=dict(self.env, BOOTSTRAP_BACKEND="native"), capture_output=True)
            self.assertEqual(result.returncode == 0, code == 0)
            self.assertIn("verify []" if code else "verify ['--after-audit']", log.read_text())

    def test_direct_mac_setup_respects_recovery_and_package_overrides(self):
        script = (ROOT / "setup").read_text().split('fancy_echo "Bootstrapping', 1)[0]
        script += 'echo "$BOOTSTRAP_BACKEND $PACKAGE_BACKEND"'
        for overrides, expected in (
            ({}, "mise mise"), ({"CPU": "x86_64"}, "native native"),
            ({"BOOTSTRAP_BACKEND": "native"}, "native native"),
            ({"PACKAGE_BACKEND": "native"}, "mise native"),
        ):
            output = subprocess.check_output(["/bin/bash", "-c", script], text=True,
                                             env=dict(self.env, **overrides))
            self.assertEqual(output.strip(), expected)

    def test_first_and_repeat_mac_install(self):
        calls, output = self.make("brew", "macOS", "audit")
        self.assertEqual(calls, ["brew install mise", "mise install", "preferences mise", "tools bun --audit", "github audit"])
        self.assertIn("audit mise", output)
        self.assertIn("dotfiles-audit", output)
        self.assertEqual(self.make("brew")[0], ["mise install"])

    def test_native_recovery_and_intel(self):
        for env in (dict(BOOTSTRAP_BACKEND="native"), dict(CPU="x86_64")):
            calls, output = self.make("brew", "macOS", "audit", **env)
            self.assertEqual(calls, ["brew bundle --verbose --file=./Brewfile", "tools yt-dlp", "preferences native", "tools bun --audit", "github audit"])
            self.assertIn("audit native", output)

    def test_per_stage_override(self):
        calls, output = self.make("brew", "macOS", "audit", PACKAGE_BACKEND="native")
        self.assertEqual(calls, ["brew bundle --verbose --file=./Brewfile", "tools yt-dlp", "preferences mise", "tools bun --audit", "github audit"])
        self.assertIn("audit mise", output)
        self.assertIn("dotfiles-audit", output)

    def omarchy_tools(self):
        # Only expose test executables, even on hosts with /usr/bin/mise.
        self.tool("dirname", "echo .")
        self.tool("pacman", 'test "$*" = "-Q omarchy"')
        self.tool("sudo", '''echo "$*" >> calls
/bin/cp "$HOME/provider" "$HOME/mise"''')
        self.tool("systemctl", "exit 0")
        self.tool("make", "exit 0")
        for name in ("skl", "agy", "gh", "omabox", "t3"):
            self.tool(name, "exit 0")

    def test_omarchy_stages_missing_mise_before_packages(self):
        self.omarchy_tools()
        for expected in (["pacman -S --needed mise-bin", "mise install"], ["mise install"]):
            log = self.home / "calls"
            log.write_text("")
            subprocess.run(["/bin/bash", "omarchy", "install"], cwd=self.home, check=True,
                           env=dict(self.env, PATH=str(self.home)))
            self.assertEqual(log.read_text().splitlines()[:len(expected)], expected)

    def test_only_inactive_docker_uses_service_backend(self):
        self.omarchy_tools()
        self.tool("systemctl", 'test "$*" = "is-active --quiet docker.service docker.socket" && test "$ACTIVE" = yes')
        self.tool("mise-bootstrap", 'echo "$@" >> calls')
        for active in ("yes", "no"):
            log = self.home / "calls"
            log.write_text("")
            result = subprocess.run(["/bin/bash", "omarchy", "install"], cwd=self.home,
                                    env=dict(self.env, ACTIVE=active), capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual("services apply --yes" in log.read_text(), active == "no")

    def test_omabox_mirrors_on_install_and_repair(self):
        self.omarchy_tools()
        (self.home / "omabox").unlink()
        for name in ("ln", "readlink"):
            (self.home / name).symlink_to(shutil.which(name))
        source = self.home / "dev/omabox/skill"
        source.mkdir(parents=True)
        shared, claude, codex = [
            self.home / provider / "skills/omabox"
            for provider in (".agents", ".claude", ".codex")]
        for path in (shared, claude, codex):
            path.parent.mkdir(parents=True)
        self.tool("dev/omabox/install.sh", '''for provider in .agents .claude .codex; do
  ln -s "$HOME/dev/omabox/skill" "$HOME/$provider/skills/omabox"
done
/bin/cp "$HOME/provider" "$HOME/omabox"''')

        def install():
            subprocess.run(["/bin/bash", "omarchy", "install"], cwd=self.home,
                           check=True, env=self.env)

        install()
        self.assertEqual(shared.readlink(), source)
        self.assertEqual(claude.readlink(), shared)
        self.assertEqual(codex.readlink(), shared)
        claude.unlink()
        claude.symlink_to(source)
        codex.unlink()
        custom = self.home / "custom"
        codex.symlink_to(custom)
        self.tool("make", '''if [ "$1" = skills ]; then
  test "$(readlink "$HOME/.claude/skills/omabox")" = "$HOME/.agents/skills/omabox"
fi''')
        install()
        self.assertEqual(codex.readlink(), custom)
        claude.unlink()
        claude.parent.rmdir()
        claude.parent.symlink_to(shared.parent)
        self.tool("make", "exit 0")
        install()
        self.assertEqual(shared.readlink(), source)

    def test_missing_omabox_uses_scoped_mise_clone_once(self):
        self.omarchy_tools()
        (self.home / "omabox").unlink()
        self.tool("mise-bootstrap", """
echo "$* $REPO_URL $REPO_TARGET" >> calls
/bin/mkdir -p "$REPO_TARGET"
echo '#!/bin/bash' > "$REPO_TARGET/install.sh"; echo 'echo installed >> calls' >> "$REPO_TARGET/install.sh"
/bin/chmod +x "$REPO_TARGET/install.sh"
""")
        for _ in range(2):
            subprocess.run(["/bin/bash", "omarchy", "install"], cwd=self.home,
                           check=True, env=self.env)
        clones = [line for line in (self.home / "calls").read_text().splitlines()
                  if line.startswith("repos ")]
        self.assertEqual(clones, [
            f"repos apply --yes https://github.com/diogochaves/omabox {self.home}/dev/omabox"])
        self.assertEqual((self.home / "dev/omabox/calls").read_text().splitlines(),
                         ["installed", "installed"])
