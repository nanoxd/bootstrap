import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import test_dotfiles
from verify_dotfiles import filesystem, private_files, snapshot, run, settings

ROOT = Path(__file__).resolve().parent.parent


class VerifyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.config = self.home / ".config"
        self.config.mkdir()
        self.target = self.config / "settings"
        self.target.write_text("local")
        self.files = {self.target: (self.home / "defaults", True)}

    def test_broken_unmanaged_link(self):
        (self.config / "orphan").symlink_to("missing")
        with self.assertRaisesRegex(ValueError, "broken link"):
            filesystem(self.home, self.files)

    def test_session_links_are_not_configuration(self):
        for name in ("chromium/SingletonLock", "google-chrome/SingletonCookie",
                     "Claude/SingletonLock", "Codex/SingletonSocket", "chromium/SingletonSocket", "pulse/" + "a" * 32 + "-runtime"):
            link = self.config / name
            link.parent.mkdir(exist_ok=True)
            link.symlink_to("absent")
        filesystem(self.home, self.files)
        (self.config / "chromium/Preferences").symlink_to("missing")
        with self.assertRaisesRegex(ValueError, "broken link"):
            filesystem(self.home, self.files)

    def test_private_permissions(self):
        hosts = self.config / "gh/hosts.yml"
        hosts.parent.mkdir()
        hosts.touch()
        hosts.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "permissions"):
            private_files(self.home)
        hosts.chmod(0o600)
        private_files(self.home)

    def test_atomic_replacement(self):
        original = snapshot(self.files)
        replacement = self.config / "new"
        replacement.write_text("local")
        replacement.replace(self.target)
        self.assertNotEqual(original, snapshot(self.files))

    def test_failure_does_not_echo_output(self):
        with self.assertRaisesRegex(ValueError, "^exit 7$"):
            run("/bin/sh", "-c", "echo private >&2; exit 7")

    def test_jsonc_with_comments_and_trailing_comma(self):
        self.target.write_text('// local\n{"url": "https://example.com", /* note */}')
        settings(self.target, comments=True)
        self.target.write_text('{"url": /* missing */}')
        with self.assertRaises(ValueError):
            settings(self.target, comments=True)


class SigningTests(unittest.TestCase):
    """Real keys in a disposable home, as in an SSH session with no agent."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()

    def signing(self, passphrase):
        key = self.home / "key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", passphrase, "-f", str(key)], check=True)
        (self.home / ".gitconfig").write_text(
            "[user]\n name = Test\n email = test@example.com\n signingkey = %s.pub\n"
            "[commit]\n gpgsign = true\n[gpg]\n format = ssh\n" % key)
        env = {"HOME": str(self.home), "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.run([sys.executable, "-B", "-c", "import verify_dotfiles; verify_dotfiles.signing()"],
                              cwd=ROOT, env=env, text=True, capture_output=True, timeout=30)

    def test_key_without_passphrase_needs_no_agent(self):
        result = self.signing("")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_key_nobody_can_unlock_fails(self):
        result = self.signing("a passphrase")
        self.assertIn("ValueError: cannot sign with the signing key", result.stderr)


@unittest.skipUnless(shutil.which("mise"), "mise integration")
class VerifyCommandTests(unittest.TestCase):
    def setUp(self):
        # Reuse the disposable checkout without inheriting its test methods.
        fixture = test_dotfiles.DotfilesTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.home, self.repo = fixture.home, fixture.repo
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=test", "-c", "user.email=test@example.com",
                        "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"], check=True)
        fixture.command("")
        self.link = self.home / ".config/fish/config.fish"
        self.settings = self.home / ".config/settings"
        # Everything except mise, Git and the system tools is a stub, so no
        # check can reach the network or this machine's accounts.
        self.bin = self.home / "stubs"
        self.bin.mkdir()
        (self.bin / "mise").symlink_to(shutil.which("mise"))
        for name in ("node", "rustc", "fish", "zsh", "ssh", "ssh-keygen", "ssh-add", "skl",
                     "codex", "claude", "gh", "op", "aws"):
            stub = self.bin / name
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)

    def verify(self, **env):
        result = subprocess.run(
            ["/usr/bin/python3", "-B", "verify_dotfiles.py", "--after-audit"], text=True, capture_output=True,
            env={"HOME": str(self.home), "PATH": str(self.bin) + ":/usr/bin:/bin", "BOOTSTRAP_PROFILE": "server",
                 "OMARCHY_PROFILE": "worker", "GIT_CONFIG_NOSYSTEM": "1", **env})
        self.assertNotIn("Traceback", result.stderr)
        return result

    def assert_named_failure(self, result, target, detail):
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("setup failed", result.stderr)
        self.assertRegex(result.stdout, "(?m)^FAIL managed path %s .*%s" % (target, detail))
        # The first and last checks still run.
        self.assertIn("PASS private file permissions", result.stdout)
        self.assertIn("PASS unchanged managed paths", result.stdout)
        self.assertIn("PASS unchanged dotfiles Git status", result.stdout)

    def test_healthy_paths_pass(self):
        result = self.verify()
        self.assertIn("PASS managed paths\n", result.stdout)
        self.assertNotIn("FAIL managed path", result.stdout)

    def test_every_missing_path_is_named(self):
        self.link.unlink()
        self.settings.unlink()
        result = self.verify()
        self.assert_named_failure(result, self.link, "missing")
        self.assert_named_failure(result, self.settings, "missing")

    def test_link_loop_is_named(self):
        self.link.unlink()
        self.link.symlink_to(self.link)
        self.assert_named_failure(self.verify(), self.link, "Foreign link")

    def test_missing_source_is_named(self):
        # The deployed link still points at the right place but dangles.
        source = self.repo / "config/fish/config.fish"
        source.unlink()
        self.assert_named_failure(self.verify(), self.link, "source " + str(source))

    @unittest.skipIf(os.geteuid() == 0, "root ignores permissions")
    def test_unreadable_parent_is_named(self):
        self.link.parent.chmod(0)
        self.addCleanup(self.link.parent.chmod, 0o755)
        self.assert_named_failure(self.verify(), self.link, "Permission denied")

    def test_setup_error_names_step_without_contents(self):
        config = self.repo / "deploy/config.toml"
        config.write_text(config.read_text() + 'token = "hunter2"\n')
        result = self.verify()
        self.assertEqual(result.returncode, 1)
        self.assertIn("setup failed: read managed paths: Unsupported declaration in config.toml", result.stderr)
        self.assertNotIn("hunter2", result.stdout + result.stderr)

    def test_invalid_profile_file_is_not_echoed(self):
        saved = self.home / ".local/state/bootstrap/profile"
        saved.parent.mkdir(parents=True)
        saved.write_text("hunter2")
        result = self.verify(BOOTSTRAP_PROFILE="", OMARCHY_PROFILE="")
        self.assertEqual(result.returncode, 1)
        self.assertIn("setup failed: select profile: invalid profile", result.stderr)
        self.assertNotIn("hunter2", result.stdout + result.stderr)

    def account(self, name, body):
        """Give one account command a real answer and the local state that enables its check."""
        (self.home / ".config/gh").mkdir(exist_ok=True)
        (self.home / ".config/gh/hosts.yml").touch(0o600)
        (self.home / ".config/op").mkdir(exist_ok=True)
        stub = self.bin / name
        stub.write_text("#!/bin/sh\n" + body + "\n")
        stub.chmod(0o755)

    @unittest.skipUnless(sys.platform == "darwin", "login keychain")
    def test_locked_keychain_over_ssh_is_not_a_sign_out(self):
        self.account("gh", "exit 1")
        self.account("security", "exit 36")
        result = self.verify(SSH_CONNECTION="fixture")
        self.assertIn("UNCONFIRMED GitHub authentication: the login keychain is locked", result.stdout)
        self.assertNotIn("FAIL GitHub authentication", result.stdout)
        self.assertRegex(result.stdout, "(?m)^Not confirmed here: .*GitHub authentication")

    @unittest.skipUnless(sys.platform == "darwin", "login keychain")
    def test_sign_out_still_fails(self):
        self.account("gh", "exit 1")
        # An open keychain means gh really has no working login.
        self.account("security", "exit 0")
        self.assertIn("FAIL GitHub authentication", self.verify(SSH_CONNECTION="fixture").stdout)
        # A desktop session never asks about the lock, because macOS could show a dialog.
        self.account("security", 'touch "$HOME/asked"; exit 36')
        self.assertIn("FAIL GitHub authentication", self.verify().stdout)
        self.assertFalse((self.home / "asked").exists())

    def test_password_manager_without_an_account_fails(self):
        self.account("op", "echo '[]'")
        self.assertIn("FAIL 1Password account registration no registered account", self.verify().stdout)

    @unittest.skipUnless(sys.platform == "darwin", "desktop app")
    def test_password_manager_is_not_asked_over_ssh(self):
        self.account("op", 'touch "$HOME/asked"; echo "[]"')
        result = self.verify(SSH_CONNECTION="fixture")
        self.assertIn("UNCONFIRMED 1Password account registration", result.stdout)
        self.assertFalse((self.home / "asked").exists())
