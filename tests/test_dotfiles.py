import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest

from dotfiles import entries


class DotfilesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.repo = self.home / ".dotfiles"
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        (self.repo / "config/fish").mkdir(parents=True)
        (self.repo / "config/fish/config.fish").write_text("shared")
        (self.repo / "config/settings").write_text("default")
        deploy = self.repo / "deploy"
        deploy.mkdir()
        (deploy / "config.toml").write_text(
            '[dotfiles]\n'
            '"~/.config/fish" = { source = "~/.dotfiles/config/fish", mode = "symlink-each", manifest = "git" }\n'
            '"~/.config/settings" = { source = "~/.dotfiles/config/settings", mode = "copy", create_if_missing = true }\n')
        (deploy / "config.macos.toml").write_text(
            '[dotfiles]\n'
            '"~/.aws/config" = { source = "~/.dotfiles/config/settings", mode = "copy", create_if_missing = true }\n'
            '"~/.pi/file" = { source = "~/.dotfiles/config/settings", mode = "copy", create_if_missing = true }\n')
        for suffix, dest in (("personal", "Library/App Support/test"), ("workstation", ".editor")):
            (deploy / f"config.{suffix}.toml").write_text(
                '[dotfiles]\n"~/' + dest + '" = { source = "~/.dotfiles/config/settings", mode = "symlink" }\n')
        for suffix in ("editor", "gui", "omarchy"):
            (deploy / f"config.{suffix}.toml").write_text("[dotfiles]\n")
        subprocess.run(["git", "-C", self.repo, "add", "config", "deploy"], check=True)
        (self.repo / "config/fish/private").write_text("local")
        self.config = self.home / ".config"

    def command(self, action, success=True):
        result = subprocess.run([sys.executable, "-B", "dotfiles.py", "dotfiles" + action],
                                env=dict(HOME=str(self.home), PATH=os.environ["PATH"]),
                                capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stderr + result.stdout)
        return result

    @unittest.skipUnless(shutil.which("mise"), "mise integration")
    def test_first_clone_uses_isolated_repo_and_skips_existing_checkout(self):
        self.repo.rename(self.home / "fixture")
        wrapper = self.home / "mise"
        wrapper.write_text("""#!/bin/sh
if test "$*" = "-E repos bootstrap repos apply --yes"; then
    test "$REPO_URL" = https://github.com/nanoxd/dotfiles.git || exit 4
    echo clone >> "$HOME/calls"
    mv "$HOME/fixture" "$REPO_TARGET"
else
    exec "%s" "$@"
fi
""" % shutil.which("mise"))
        wrapper.chmod(0o755)
        from unittest.mock import patch
        with patch.dict(os.environ, PATH=str(self.home) + ":" + os.environ["PATH"]):
            self.command("")
            self.command("")
        self.assertEqual((self.home / "calls").read_text(), "clone\n")
        self.assertEqual((self.repo / "config/fish/private").read_text(), "local")

    @unittest.skipUnless(shutil.which("mise"), "mise integration")
    def test_profiles(self):
        def paths(platform, profile):
            return {str(p.relative_to(self.home)) for p in
                    entries(self.repo, self.home, platform, profile)}
        base = {".config/fish/config.fish", ".config/settings"}
        self.assertEqual(paths("linux", "worker"), base)
        self.assertEqual(paths("linux", "workstation"), base | {".editor"})
        (self.repo / "deploy/config.editor.toml").write_text(
            '[dotfiles]\n"~/.starship" = { source = "~/.dotfiles/config/settings", mode = "symlink" }\n')
        self.assertIn(".starship", paths("linux", "workstation"))
        (self.home / ".bootstrap-dotfiles").mkdir()
        (self.home / ".bootstrap-dotfiles/omarchy-editors").touch()
        self.assertEqual(paths("linux", "workstation"), base | {".editor"})
        base.update({".aws/config", ".pi/file", ".starship"})
        self.assertEqual(paths("darwin", "server"), base)
        self.assertEqual(paths("darwin", "personal"), base | {"Library/App Support/test"})

    def test_conflicts_stop_before_writes(self):
        self.config.mkdir()
        target = self.config / "settings"
        target.symlink_to("missing")
        self.command("", False)
        self.assertEqual(os.readlink(target), "missing")
        self.assertFalse((self.config / "fish").exists())
        target.unlink()
        (self.config / "fish").mkdir()
        link = self.config / "fish/config.fish"
        link.write_text("mine")
        self.command("", False)
        self.assertEqual(link.read_text(), "mine")
        self.assertFalse(target.exists())

    def test_foreign_nested_link_is_never_repointed(self):
        link = self.config / "fish/config.fish"
        link.parent.mkdir(parents=True)
        link.symlink_to("other")
        self.command("", False)
        self.assertEqual(os.readlink(link), "other")
        self.assertFalse((self.config / "settings").exists())

    @unittest.skipUnless(shutil.which("mise"), "mise integration")
    def test_literal_spacing_and_unsafe_copy(self):
        config = self.repo / "deploy/config.toml"
        config.write_text(config.read_text().replace(" = ", "="))
        self.assertIn(self.config / "settings", entries(self.repo, self.home, "darwin", "server"))
        config.write_text(config.read_text().replace("create_if_missing=true", "create_if_missing=false"))
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            entries(self.repo, self.home, "darwin", "server")

    @unittest.skipUnless(shutil.which("mise"), "mise integration")
    def test_switchblade_refuses_symlinked_extensions_and_private_paths(self):
        config = self.repo / "deploy/config.macos.toml"
        base = config.read_text()
        source = self.repo / "config/switchblade/extensions/kagi/switchblade.toml"
        source.parent.mkdir(parents=True)
        source.write_text("schema = 1\n")
        subprocess.run(["git", "-C", self.repo, "add", "config"], check=True)

        def declaration(target, mode):
            options = 'mode = "copy", create_if_missing = true' if mode == "copy" else 'mode = "symlink"'
            config.write_text(base + '"%s" = { source = "~/.dotfiles/config/switchblade/'
                              'extensions/kagi/switchblade.toml", %s }\n' % (target, options))

        target = "~/.config/switchblade/extensions/kagi/switchblade.toml"
        declaration(target, "copy")
        self.assertIn(self.config / "switchblade/extensions/kagi/switchblade.toml",
                      entries(self.repo, self.home, "darwin", "server"))
        config.write_text(base + '"~/.config/switchblade" = { source = "~/.dotfiles/config/switchblade", '
                          'mode = "symlink" }\n')
        self.assertIn(self.config / "switchblade",
                      entries(self.repo, self.home, "darwin", "server"))
        for path in (target, "~/.config/switchblade/providers.d/kagi.toml"):
            declaration(path, "symlink")
            with self.assertRaisesRegex(ValueError, "refuses symlinked extension"):
                entries(self.repo, self.home, "darwin", "server")
        for path in ("~/.config/switchblade/opencode.password", "~/.config/switchblade/gif.tsv",
                     "~/.cache/switchblade/link-previews/item",
                     "~/.local/share/switchblade/plugin-kagi.secrets"):
            declaration(path, "copy")
            with self.assertRaisesRegex(ValueError, "must stay local"):
                entries(self.repo, self.home, "darwin", "server")

    def test_reject_hooks_before_loading_config(self):
        with (self.repo / "deploy/config.toml").open("a") as config:
            config.write('[hooks]\nenter = "touch unexpected"\n')
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            entries(self.repo, self.home, "darwin", "server")

    def test_reject_ambient_override_in_deploy_directory(self):
        (self.repo / "deploy/config.local.toml").write_text(
            '[dotfiles]\n"~/unrelated" = { content = "unexpected" }\n')
        with self.assertRaisesRegex(ValueError, "Unexpected configuration"):
            entries(self.repo, self.home, "darwin", "server")

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("mise"), "Mac migration")
    def test_failed_apply_restores_all_links(self):
        for name in ("aws", "pi", "config"):
            (self.repo / name).mkdir(exist_ok=True)
            (self.home / ("." + name)).symlink_to(self.repo / name)
        bad = self.home / "mise"
        bad.write_text(f'#!/bin/sh\nif [ "$2" = status ]; then exec "{shutil.which("mise")}" "$@"; fi\nexit 1\n')
        bad.chmod(0o755)
        result = subprocess.run([sys.executable, "-B", "dotfiles.py", "dotfiles-migrate"],
                                env=dict(HOME=str(self.home), PATH=str(self.home) + ":/usr/bin:/bin"),
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.home / ".bootstrap-dotfiles/restored").exists(), result.stderr)
        for name in ("aws", "pi", "config"):
            self.assertEqual((self.home / ("." + name)).resolve(), self.repo / name)

    def test_interrupted_migration_blocks_audit_and_plan(self):
        state = self.home / ".bootstrap-dotfiles"
        state.mkdir()
        (state / "pending").touch()
        for action in ("-audit", "-plan"):
            result = subprocess.run([sys.executable, "-B", "dotfiles.py", "dotfiles" + action],
                                    env=dict(HOME=str(self.home), PATH=os.environ["PATH"]), capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"Interrupted migration", result.stderr)

    @unittest.skipUnless(shutil.which("mise"), "mise integration")
    def test_repeat_and_audit(self):
        local = self.config / "mise/config.toml"
        local.parent.mkdir(parents=True)
        local.write_text('[dotfiles]\n"~/unrelated" = { content = "unexpected" }\n')
        self.command("-plan")
        self.command("-audit", False)
        self.assertFalse((self.config / "fish").exists())
        self.command("")
        link = self.config / "fish/config.fish"
        inode = link.lstat().st_ino
        self.assertEqual(link.resolve(), self.repo / "config/fish/config.fish")
        self.assertFalse((self.config / "fish/private").exists())
        settings = self.config / "settings"
        self.assertEqual(settings.read_text(), "default")
        settings.write_text("mine")
        self.command("")
        self.command("-audit")
        self.assertEqual(settings.read_text(), "mine")
        self.assertFalse((self.home / "unrelated").exists())
        self.assertEqual(link.lstat().st_ino, inode)
        link.unlink()
        self.assertIn("Missing targets: " + str(link), self.command("-audit", False).stderr)

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("mise"), "Mac migration")
    def test_migrate_and_restore(self):
        command = self.repo / "bin/zupg"
        command.parent.mkdir()
        command.write_text("#!/bin/sh\n")
        command.chmod(0o755)
        subprocess.run(["git", "-C", self.repo, "add", "bin/zupg"], check=True)
        history = self.repo / "history/config.toml"
        history.parent.mkdir()
        history.write_text("[dotfiles]\n")
        subprocess.run(["git", "-C", self.repo, "add", "history/config.toml"], check=True)
        history_link = self.home / ".local/share/bootstrap/dot-history/config/config.toml"
        with (self.repo / "deploy/config.macos.toml").open("a") as config:
            config.write('"~/.local/share/bootstrap/dot-history/config/config.toml" = '
                         '{ source = "~/.dotfiles/history/config.toml", mode = "symlink" }\n')
            config.write('"~/.local/bin/zupg" = { source = "~/.dotfiles/bin/zupg", mode = "symlink" }\n')
        link = self.home / ".local/bin/zupg"
        link.parent.mkdir(parents=True)
        link.write_text("user command")
        for name in ("aws", "pi"):
            (self.repo / name).mkdir()
            (self.home / ("." + name)).symlink_to(self.repo / name)
        self.config.symlink_to(self.repo / "config")
        self.command("", False)
        self.command("-migrate", False)
        self.assertEqual(link.read_text(), "user command")
        self.assertTrue(self.config.is_symlink())
        link.unlink()
        history_link.parent.mkdir(parents=True)
        history_link.write_text("local history settings")
        self.command("-migrate", False)
        self.assertEqual(history_link.read_text(), "local history settings")
        self.assertTrue(self.config.is_symlink())
        history_link.unlink()
        self.command("-migrate")
        self.assertTrue(history_link.is_symlink())
        self.assertEqual(history_link.resolve(), history)
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), command)
        self.assertFalse(self.config.is_symlink())
        self.assertTrue((self.config / "fish/config.fish").is_symlink())
        self.assertEqual((self.config / "fish/private").read_text(), "local")
        (self.config / "settings").write_text("later")
        self.command("")
        self.command("-restore")
        self.assertTrue(self.config.is_symlink())
        self.assertEqual((self.config / "settings").read_text(), "default")
        self.assertEqual((self.home / ".bootstrap-dotfiles/.config.after/settings").read_text(), "later")

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("mise"), "Mac migration")
    def test_socket_blocks_staging_before_recovery_state_is_created(self):
        for name in ("config", "aws", "pi"):
            (self.repo / name).mkdir(exist_ok=True)
            (self.home / ("." + name)).symlink_to(self.repo / name)
        endpoint = self.repo / "pi/s"
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(endpoint))
            self.command("-plan", False)
        self.command("-migrate", False)
        self.assertTrue(endpoint.is_socket())
        self.assertTrue(self.config.is_symlink())
        self.assertFalse((self.home / ".bootstrap-dotfiles").exists())
        endpoint.unlink()
        self.command("-migrate")
        self.assertFalse(self.config.is_symlink())

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("mise"), "Mac migration")
    def test_pre_pi_mac_only_seeds_an_absent_pi_directory(self):
        for name in ("aws", "config"):
            (self.repo / name).mkdir(exist_ok=True)
            (self.home / ("." + name)).symlink_to(self.repo / name)
        pi = self.home / ".pi"
        pi.mkdir()
        self.command("-migrate", False)
        self.assertTrue(self.config.is_symlink())
        pi.rmdir()
        self.command("-migrate")
        self.assertEqual((pi / "file").read_text(), "default")
        self.assertFalse(self.config.is_symlink())
        self.command("-restore")
        self.assertTrue(self.config.is_symlink())
        self.assertTrue((self.home / ".aws").is_symlink())
