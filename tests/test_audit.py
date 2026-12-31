import os
import plistlib
from pathlib import Path
import subprocess
import tempfile
import unittest


class AuditTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name).resolve()
        self.script = Path(__file__).resolve().parents[1] / "audit"
        self.write("Brewfile", "brew 'openssl'\nbrew 'dev/tools/foo', trusted: true\ncask 'browser'\n")
        self.write("Brewfile.personal", "brew 'mas'\nmas 'Editor', id: 123\nmas 'Table Tool', id: 456\n")
        self.write(".cargo/.crates2.json", '{"installs":{"cargo-whatfeatures 1.0 (registry)":{}}}')
        self.write("dev/agent-config/repos.tsv", "# ignored\napps/test\turl\n")
        self.write("spotlight-exclusions", "folders=(\n  .cache\n  dev\n  nonexistent\n)\n")
        self.write(".cache/file", "")
        self.write("provisioning/packages/config.macos.toml", """[bootstrap.settings.macos.defaults."NSGlobalDomain"]
"tap" = 1

[bootstrap.settings.macos.defaults."com.apple.dock"]
"autohide" = true""")
        self.write("provisioning/packages/config.personal.toml",
                   '[bootstrap.settings.macos.defaults."com.apple.dock"]\n"autohide" = false')
        self.write("macOS", """: > forbidden
""")
        self.write("Cellar/openssl@4/4.1/bin/openssl", "")
        (self.home / "opt").mkdir()
        (self.home / "opt/openssl").symlink_to("../Cellar/openssl@4/4.1")
        self.write("Caskroom/helper/.metadata/INSTALL_RECEIPT.json", '{"installed_on_request":false}')
        self.tool("mise", """
test "$*" = "which yt-dlp" && test "$MISE_OFFLINE" = 1 || exit 9
echo "$HOME/yt-dlp"
""")
        self.tool("yt-dlp", "exit 0")
        self.tool("brew", '''
case "$*" in
  "list --formula --full-name") printf '%s\\n' openssl@4 foo dep tmux ;;
  "list --formula --full-name --installed-on-request") printf '%s\\n' openssl@4 foo tmux ;;
  "list --cask --full-name") printf '%s\\n' browser helper ;;
  --prefix) echo "$HOME" ;;
  --caskroom) echo "$HOME/Caskroom" ;;
  *) exit 9 ;;
esac''')
        self.tool("mas", '''test "$*" = list || exit 9
echo "  123   Renamed Editor  (2)"
echo "  789   Table Tool  (1)"
echo "    0   Local Build  (1)"''')
        self.tool("system_profiler", """echo '{"SPHardwareDataType":[{"machine_name":"Mac mini"}]}'""")
        self.tool("pmset", 'echo "AC Power:\n sleep 1\n displaysleep 10\n autorestart 0\n womp 1"')
        self.tool("mdexclude", 'test "$*" = list || exit 9; echo "$HOME/.cache"')
        self.tool("skl", 'test "$*" = doctor || exit 9')
        self.tool("defaults", '''case "$*" in
  "read NSGlobalDomain tap") echo 1 ;;
  "read com.apple.dock autohide") echo 0 ;;
  "-currentHost read NSGlobalDomain tap") echo 1 ;;
  *) exit 9 ;;
esac''')

    def write(self, path, contents):
        path = self.home / path
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(contents)

    def tool(self, name, body):
        self.write(name, "#!/bin/sh\n" + body + "\n")
        (self.home / name).chmod(0o755)

    def audit(self, profile="server", **env):
        return subprocess.run(["/usr/bin/python3", "-B", str(self.script), profile],
                              cwd=self.home, env={"HOME": str(self.home), "PATH": str(self.home), "AUDIT_BACKEND": "native", **env},
                              capture_output=True, text=True)

    def test_native_recovery_needs_mise_yt_dlp(self):
        (self.home / "yt-dlp").unlink()
        result = self.audit()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing: yt-dlp", result.stdout)

    def test_offline_janitor_audit_distinguishes_executable_and_agent_upgrades(self):
        binary = self.home / ".local/bin/sim-janitor"
        self.tool(".local/bin/sim-janitor", "echo called > forbidden")
        agents = self.home / "Library/LaunchAgents"
        agents.mkdir(parents=True)
        legacy = agents / "dev.nanoxd.sim-janitor.plist"
        managed = agents / "dev.mise.sim-janitor.plist"
        job = dict(Label=legacy.stem, ProgramArguments=[str(binary), "run"],
                   StartInterval=300, RunAtLoad=True)

        def missing():
            result = self.audit()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((self.home / "forbidden").exists())
            return {line.strip() for line in result.stdout.splitlines() if "Missing: sim-janitor" in line}

        legacy.write_bytes(plistlib.dumps(job))
        self.assertEqual(missing(), {"Missing: sim-janitor"})
        binary.write_bytes(b"\xcf\xfa\xed\xfe" + bytes(64))
        self.assertEqual(missing(), set())
        legacy.unlink()
        job["Label"] = managed.stem
        managed.write_bytes(plistlib.dumps(job, fmt=plistlib.FMT_BINARY))
        self.assertEqual(missing(), set())
        drift = {"Missing: sim-janitor LaunchAgent"}
        legacy.touch()
        self.assertEqual(missing(), drift)
        legacy.unlink()
        for field, value in (("ProgramArguments", ["/usr/bin/python3", str(binary), "run"]),
                             ("StartInterval", 60), ("RunAtLoad", False), ("Label", "old")):
            with self.subTest(field=field):
                managed.write_bytes(plistlib.dumps(dict(job, **{field: value})))
                self.assertEqual(missing(), drift)
        managed.write_bytes(b"<?xml version='1.0'?><plist>")
        self.assertEqual(missing(), drift)

    def test_desktop_drift_is_read_only(self):
        self.tool("sudo", 'echo called > forbidden')
        result = self.audit()
        self.assertIn("sleep=1 (expected 0)", result.stdout)
        self.assertIn("autorestart=0 (expected 1)", result.stdout)
        self.assertFalse((self.home / "forbidden").exists())

    def test_aliases_and_dependencies_do_not_hide_wrong_tap(self):
        result = self.audit()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Missing: dev/tools/foo", result.stdout)
        self.assertIn("Extra: tmux", result.stdout)
        for unwanted in ("openssl", "Extra: dep", "Extra: helper", "App Store", "Missing: mas",
                         "Repository paths", "Missing: cargo-whatfeatures"):
            self.assertNotIn(unwanted, result.stdout)

    @unittest.skipUnless(os.uname().machine == "arm64", "SimSlim is Apple Silicon only")
    def test_server_profile_reports_missing_simslim(self):
        self.write("Brewfile", 'require_relative "recovery"; Recovery.apply(self, "macos")\n')
        result = self.audit()
        self.assertIn("  Missing: mobai-app/tap/simslim\n", result.stdout, result.stderr)
        brew = self.home / "brew"
        brew.write_text(brew.read_text().replace("openssl@4 foo", "openssl@4 mobai-app/tap/simslim foo"))
        self.assertNotIn("simslim", self.audit().stdout)

    def test_personal_matches_ids_even_when_names_change_or_collide(self):
        result = self.audit("personal")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Missing: mas", result.stdout)
        self.assertIn("App Store: 1/2", result.stdout)
        self.assertIn("Missing: Table Tool", result.stdout)
        self.assertNotIn("Missing: Editor", result.stdout)
        self.assertNotIn("Local Build", result.stdout)
        self.assertIn("Missing: apps/test", result.stdout)

    def test_personal_audit_prefers_mise_inventory_offline(self):
        self.write("dev/agent-config/repos/config.toml", """[bootstrap.repos]
"~/dev/new" = { url = "local", submodules = true }
""")
        result = self.audit("personal")
        self.assertIn("Missing: new", result.stdout)
        self.assertNotIn("Missing: apps/test", result.stdout)

    def test_brew_receipt_does_not_satisfy_mise_developer_tool(self):
        self.write("Brewfile", "brew 'swiftlint'\n")
        self.tool("brew", 'echo swiftlint')
        self.tool("mise", 'exit 1')
        result = self.audit(AUDIT_BACKEND="mise")
        self.assertIn("Missing: bunx", result.stdout)  # No Brewfile entry in this home.
        self.assertNotIn("Missing: tldr", result.stdout)
        self.assertIn("Missing: swiftlint", result.stdout)

    def test_arbitre_cask_does_not_mask_missing_mise_selection(self):
        self.write("Brewfile", "cask 'jdx/arbitre/arbitre', trusted: true\n")
        self.tool("brew", 'echo jdx/arbitre/arbitre')
        self.tool("mise", 'test "$*" = "which arbitre" && test "$MISE_OFFLINE" = 1 || exit 2')
        result = self.audit(AUDIT_BACKEND="mise")
        self.assertIn("Missing mise tool arbitre", result.stdout + result.stderr)

    def test_selected_mas_takes_precedence_over_an_unconfigured_shim(self):
        (self.home / "mas").rename(self.home / "scoped-mas")
        self.tool("mas", "exit 9")
        self.tool("mise", """
test "$*" = "which mas" && test "$MISE_OFFLINE" = 1 || exit 9
test "$PWD" = "$HOME" || exit 9
echo "$HOME/scoped-mas"
""")
        result = self.audit("personal", AUDIT_BACKEND="mise")
        self.assertIn("App Store: 1/2", result.stdout)
        self.assertNotIn("Missing: mas", result.stdout)

    def test_standalone_apps_satisfy_only_their_own_declarations(self):
        self.write("Brewfile.personal", """cask 'chat' unless File.directory?('Chat Bot.app')
cask 'editor' unless File.directory?('Editor.app')
mas 'Tasks', id: 1234 unless File.directory?('Tasks.app')
""")
        (self.home / "Chat Bot.app").mkdir()
        (self.home / "Tasks.app").mkdir()
        result = self.audit("personal")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Missing: editor", result.stdout)
        self.assertIn("Standalone: Chat Bot.app", result.stdout)
        self.assertIn("Standalone: Tasks.app", result.stdout)
        self.assertNotIn("Missing: chat", result.stdout)
        self.assertNotIn("Missing: Tasks", result.stdout)
        self.assertNotIn("Extra: 1234", result.stdout)

    def test_failed_inventory_does_not_report_false_absences_or_stop_other_checks(self):
        self.tool("brew", "exit 2")
        result = self.audit()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Formulae: unavailable", result.stdout)
        self.assertNotIn("Missing: openssl", result.stdout)
        self.assertIn("Missing: rustup", result.stdout)

    def test_settings_are_read_without_running_setup_scripts(self):
        result = self.audit()
        self.assertIn("autohide: false (expected true)", result.stdout)
        self.assertIn("1/2 match", result.stdout)
        self.assertIn("2/2 match", self.audit("personal").stdout)
        self.assertIn(f"Missing: {self.home}/dev", result.stdout)
        self.assertNotIn("nonexistent", result.stdout)
        self.assertFalse((self.home / "forbidden").exists())

    @unittest.skipUnless(Path("/usr/libexec/PlistBuddy").exists(), "macOS only")
    def test_finder_snapshot_is_audited_against_live_preferences(self):
        self.write("macOS", """plist_set "$finder_snapshot" :DesktopViewSettings:IconViewSettings:arrangeBy string name
defaults import com.apple.finder - < "$finder_snapshot"
""")
        plist = self.home / "Library/Preferences/com.apple.finder.plist"
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_bytes(plistlib.dumps({"DesktopViewSettings": {
            "IconViewSettings": {"arrangeBy": "name"}}}))
        self.assertIn("Optional macOS preferences: 3/3 match", self.audit("personal").stdout)

    def test_mise_crate_needs_an_installed_executable_without_a_cargo_receipt(self):
        self.write(".cargo/.crates2.json", '{"installs":{"proximity-sort 1.0 (registry)":{}}}')
        self.tool("mise", """
test "$*" = "ls --global --json" && test "$MISE_OFFLINE" = 1 && test "$MISE_INSTALL_MISSING_TOOLS" = 0 || exit 9
echo '{"cargo:cargo-whatfeatures":[{"installed":false},{"installed":true,"install_path":"'"$HOME"'/crate"}]}'
""")
        self.assertIn("Missing: cargo-whatfeatures", self.audit(AUDIT_BACKEND="mise").stdout)
        self.tool("crate/bin/cargo-whatfeatures", "exit 1")
        self.assertIn("Cargo: 2/2 installed", self.audit(AUDIT_BACKEND="mise").stdout)
        self.assertIn("Missing: cargo-whatfeatures", self.audit(AUDIT_BACKEND="native").stdout)

    def test_mise_cross_check_disagreement_and_incomplete_settings_fail_audit(self):
        self.write("Brewfile", "brew 'git'\ncask 'browser'\n")
        self.tool("mise", """
case "$*" in
  --version) echo 2026.12.15 ;;
  "bootstrap status --json")
    echo '{"packages":{"brew":{"available":true,"packages":[{"package":"git","state":"installed"}]}}}' ;;
  "bootstrap macos defaults status --json")
    echo '{"macos_defaults":{"available":true,"entries":[]}}' ;;
  *) exit 9 ;;
esac""")
        result = self.audit(AUDIT_BACKEND="mise")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("mise and Homebrew disagree on git", result.stdout)
        self.assertIn("Casks: 1/1 installed", result.stdout)
        self.assertIn("missing 2 preference results", result.stdout)

    def test_alternate_tap_explains_mise_presence_without_satisfying_core(self):
        self.write("Brewfile", "brew 'fixture-tool'\n")
        self.write("macOS", "")
        self.tool("brew", """case "$*" in
  "list --formula"*) echo vendor/tools/fixture-tool ;;
  --prefix|--caskroom) echo "$HOME" ;;
esac""")
        self.tool("mise", """case "$*" in
  --version) echo 2026.12.16 ;;
  "bootstrap status --json")
    echo '{"packages":{"brew":{"available":true,"packages":[{"package":"fixture-tool","state":"installed"}]}}}' ;;
  "bootstrap macos defaults status --json")
    echo '{"macos_defaults":{"available":true,"entries":[]}}' ;;
esac""")
        result = self.audit(AUDIT_BACKEND="mise")
        self.assertIn("Missing: fixture-tool (other source: vendor/tools/fixture-tool)", result.stdout)
        self.assertNotIn("Formulae: unavailable", result.stdout)

    def test_xcode_skill_lock_mismatch_keeps_doctor_findings(self):
        self.tool("skl", 'echo "invalid-cache: example"; echo "2 problem(s) found"; exit 1')
        self.tool("xcodebuild", 'echo "Xcode 27.3"')
        self.write(".config/skl/skills.lock", '[sources.xcode]\nversion = """\nXcode 27.1\nBuild version 123"""\n')
        output = self.audit().stdout
        self.assertIn("Skills: 2 problem(s)", output)
        self.assertIn("lock records Xcode 27.1, selected Xcode 27.3", output)

    def test_missing_mosh_companion_is_reported_even_with_working_launcher(self):
        self.write("Brewfile", "brew 'mosh'\n")
        self.tool("mise", """case "$*" in
  "which mosh"|"which mosh-server"|"which yt-dlp") echo /usr/bin/true ;;
  *) exit 1 ;;
esac""")
        result = self.audit(AUDIT_BACKEND="mise")
        self.assertIn("Missing: mosh-client", result.stdout)
        self.assertNotIn("Missing: mosh-server", result.stdout)
