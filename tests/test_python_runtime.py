import os
import shutil
from unittest.mock import patch
from pathlib import Path
import subprocess
import tempfile
import unittest

import mise_tools
import python_runtime as runtime


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.rc = self.home / ".bashrc"

    def test_early_return_and_repeated_setup(self):
        self.rc.write_text('export ORIGINAL=yes\nreturn\n')
        for _ in range(2):
            runtime.integrate(self.rc, runtime.LINUX_PATH, first=True)
        result = subprocess.check_output(
            ["/bin/bash", "-c", '. ~/.bashrc; . ~/.bashrc; echo "$ORIGINAL $PATH"'],
            env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"}, text=True)
        self.assertEqual(result.strip(), f"yes {self.home}/.local/share/bootstrap/python/bin:/usr/bin:/bin")
        self.assertEqual(self.rc.read_text().count(runtime.MARK), 1)

    def test_does_not_write_through_dotfile_link(self):
        source = self.home / "tracked"
        source.write_text("keep")
        self.rc.symlink_to(source)
        with self.assertRaises(ValueError):
            runtime.integrate(self.rc, runtime.LINUX_PATH)
        self.assertEqual(source.read_text(), "keep")

    def test_mise_path_replaces_only_the_previous_managed_block(self):
        self.rc.write_text("export KEEP=1\n")
        runtime.integrate(self.rc, runtime.LINUX_PATH, first=True)
        for _ in range(2):
            runtime.integrate(self.rc, runtime.MISE_LINUX, first=True, previous=(runtime.LINUX_PATH,))
        self.assertEqual(self.rc.read_text().count(runtime.MARK), 1)
        self.assertIn("export KEEP=1", self.rc.read_text())
        self.assertIn("bootstrap/mise-python/bin", self.rc.read_text())
        self.assertNotIn("bootstrap/python/bin", self.rc.read_text())

    def test_modified_managed_block_stops_install(self):
        self.rc.write_text("# bootstrap: uv Python\nexport PATH=/custom\n")
        with self.assertRaises(ValueError):
            runtime.integrate(self.rc, runtime.LINUX_PATH)

    def test_upgrades_previous_zsh_block_in_place(self):
        zprofile = self.home / ".zprofile"
        previous = runtime.ZSH_PATH_PREVIOUS[0]
        zprofile.write_text(f"export BEFORE=1\n{runtime.MARK}\n{previous}\nexport AFTER=1\n")
        for _ in range(2):
            runtime.integrate(zprofile, runtime.ZSH_PATH, previous=runtime.ZSH_PATH_PREVIOUS)
        text = zprofile.read_text()
        self.assertNotIn(previous, text)
        self.assertEqual(text.count(runtime.MARK), 1)
        self.assertTrue(text.startswith("export BEFORE=1\n"))
        self.assertTrue(text.endswith("export AFTER=1\n"))

    @unittest.skipUnless(shutil.which("zsh"), "requires zsh")
    def test_zsh_block_puts_homebrew_ahead_of_path_helper_order(self):
        brew = self.home / "brew"
        for d in (brew / "bin", brew / "sbin", self.home / ".local/bin"):
            d.mkdir(parents=True)
        zprofile = self.home / ".zprofile"
        runtime.integrate(zprofile, runtime.ZSH_PATH)
        # The order path_helper leaves: system directories first, Homebrew later.
        result = subprocess.check_output(
            [shutil.which("zsh"), "-c", f'. {zprofile}; . {zprofile}; print -r -- "$PATH"'],
            env={"HOME": str(self.home), "HOMEBREW_PREFIX": str(brew),
                 "PATH": f"/usr/bin:/bin:{brew}/bin:/missing"}, text=True)
        self.assertEqual(result.strip(), f"{self.home}/.local/bin:{brew}/bin:{brew}/sbin:/usr/bin:/bin:/missing")

    def login_tools(self):
        """User commands in ~/.local/bin and an older Homebrew copy of one of them."""
        self.home = self.home.resolve()
        brew = self.home / "brew"
        for name in (".local/bin/just", ".local/bin/skl", ".local/bin/tuist", "brew/bin/tuist", "brew/bin/git"):
            tool = self.home / name
            tool.parent.mkdir(parents=True, exist_ok=True)
            tool.write_text("#!/bin/sh\n")
            tool.chmod(0o755)
        context = patch.object(runtime, "HOME", self.home)
        context.start()
        self.addCleanup(context.stop)
        return {"HOME": str(self.home), "HOMEBREW_PREFIX": str(brew), "PATH": f"/usr/bin:/bin:{brew}/bin"}

    def bash_finds(self, env, *names):
        return subprocess.check_output(
            ["/bin/bash", "-lc", "command -v " + " ".join(names)], env=env, cwd=self.home, text=True).split()

    def test_login_bash_finds_user_tools_before_homebrew_and_the_system(self):
        env = self.login_tools()
        expected = [str(self.home / name) for name in
                    (".local/bin/just", ".local/bin/skl", ".local/bin/tuist", "brew/bin/git")]
        # Bash stops at the first file it finds, so writing any other would do nothing or hide it.
        for existing, written in (((), ".bash_profile"), ((".profile",), ".profile"),
                                  ((".bash_login", ".profile"), ".bash_login"),
                                  ((".bash_profile", ".profile"), ".bash_profile")):
            with self.subTest(existing=existing):
                for name in (".bash_profile", ".bash_login", ".profile"):
                    (self.home / name).unlink(missing_ok=True)
                for name in existing:
                    (self.home / name).write_text(f'export KEEP={name}\nexport PATH="/usr/bin:$PATH"\n')
                for snippet in (runtime.BASH_PATH, runtime.MISE_BASH, runtime.MISE_BASH):
                    runtime.login_bash(snippet)
                self.assertEqual(self.bash_finds(env, "just", "skl", "tuist", "git"), expected)
                self.assertEqual((self.home / written).read_text().count(runtime.MARK), 1)
                self.assertEqual({p.name for p in self.home.glob(".*") if p.is_file()}, {written, *existing})
                if existing:
                    self.assertTrue((self.home / written).read_text().startswith(f"export KEEP={written}\n"))

    @unittest.skipUnless(os.access("/bin/zsh", os.X_OK), "requires /bin/zsh")
    def test_audit_names_a_tool_that_login_shells_resolve_differently(self):
        env = self.login_tools()
        (self.home / ".zprofile").write_text(runtime.MISE_ZSH + "\n")
        with self.assertRaisesRegex(ValueError, "disagree on just: .*local/bin/just, bash finds nothing"):
            runtime.audit_login_agreement(env)
        runtime.login_bash(runtime.MISE_BASH)
        with self.assertRaisesRegex(ValueError, "over SSH disagree on just: .*SSH finds nothing"):
            runtime.audit_login_agreement(env)
        runtime.zshenv(runtime.MISE_SSH_ZSH)
        runtime.audit_login_agreement(env)

    @unittest.skipUnless(shutil.which("zsh"), "requires zsh")
    def test_ssh_commands_find_user_tools_and_other_scripts_keep_their_path(self):
        env = dict(self.login_tools(), PATH="/usr/bin:/bin")
        shims = self.home / ".local/share/mise/shims"
        shims.mkdir(parents=True)
        for name in ("tuist", "only-in-mise"):
            (shims / name).write_text("#!/bin/sh\n")
            (shims / name).chmod(0o755)
        (self.home / ".zshenv").write_text("export KEEP=1\n")
        for snippet in (runtime.SSH_ZSH, runtime.MISE_SSH_ZSH, runtime.MISE_SSH_ZSH):
            runtime.zshenv(snippet)
        text = (self.home / ".zshenv").read_text()
        self.assertTrue(text.startswith("export KEEP=1\n"))
        self.assertEqual(text.count(runtime.MARK), 1)

        def run(command, **extra):
            return subprocess.check_output([shutil.which("zsh"), "-c", command], env=dict(env, **extra),
                                           cwd=self.home, text=True).split()

        ssh = {"SSH_CONNECTION": "192.0.2.1 1 192.0.2.2 22"}
        self.assertEqual(run("command -v skl tuist git only-in-mise", **ssh),
                         [str(self.home / name) for name in (".local/bin/skl", ".local/bin/tuist", "brew/bin/git",
                                                             ".local/share/mise/shims/only-in-mise")])
        self.assertEqual(run("echo $PATH"), ["/usr/bin:/bin"])
        # A script started inside an SSH session keeps the order its caller chose.
        chosen = f"/usr/bin:/bin:{self.home}/.local/bin"
        self.assertEqual(run("echo $PATH", PATH=chosen, **ssh), [chosen])

    def test_apply_adds_the_ssh_block_where_python_is_already_installed(self):
        shims = self.home / "python-shims"
        shims.mkdir()
        (shims / "python3").touch()
        with patch.multiple(runtime, HOME=self.home, MISE_BIN=shims, MAC=True, launchers=lambda just: None), \
                patch.object(mise_tools.sys, "platform", "darwin"), \
                patch.object(mise_tools, "global_tools", return_value={"python": [{"installed": True}]}), \
                patch.object(mise_tools, "install_groups"):
            mise_tools.reconcile("server", preview=False)
        self.assertIn("SSH_CONNECTION", (self.home / ".zshenv").read_text())

    def test_apply_moves_an_installed_minor_default_to_the_pinned_patch(self):
        # Tome refuses a gate pass from a host on another patch release.
        written = self.home / "mise/conf.d/bootstrap-python.toml"
        written.parent.mkdir(parents=True)
        elsewhere = self.home / "mise/config.toml"
        old = '[tools]\npython = "3.15"\n'
        for source, expected in ((written, '[tools]\npython = "3.15.3"\n'), (elsewhere, old)):
            with self.subTest(source=source.name):
                written.write_text(old)
                row = {"installed": True, "version": "3.15.2", "requested_version": "3.15",
                       "source": {"path": str(source)}}
                with patch.multiple(runtime, HOME=self.home, MISE_BIN=self.home / "shims", MAC=True,
                                    launchers=lambda just: None), \
                        patch.dict(os.environ, MISE_CONFIG_DIR=str(self.home / "mise")), \
                        patch.object(mise_tools.sys, "platform", "darwin"), \
                        patch.object(mise_tools, "global_tools", return_value={"python": [row]}), \
                        patch.object(mise_tools, "compose", side_effect=lambda groups, tools: (
                            {"python": tools["python"]["python"]} if tuple(groups) == ("python",) else {})), \
                        patch.object(mise_tools, "ensure_shims"), \
                        patch.object(mise_tools.subprocess, "run"):
                    mise_tools.reconcile("server", preview=False)
                self.assertEqual(written.read_text(), expected)

    def test_omarchy_refuses_other_linux_before_package_changes(self):
        pacman = self.home / "pacman"
        pacman.write_text('#!/bin/sh\necho "$@" >> "$HOME/calls"\nexit 1\n')
        pacman.chmod(0o755)
        result = subprocess.run(["./omarchy", "install"],
                                env={"HOME": str(self.home), "PATH": f"{self.home}:/usr/bin:/bin"},
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("requires Omarchy", result.stderr)
        self.assertEqual((self.home / "calls").read_text(), "-Q omarchy\n")


@unittest.skipUnless(shutil.which("mise"), "requires mise")
class MiseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.bin = self.home / ".local/share/bootstrap/python/bin"
        self.bin.mkdir(parents=True)
        self.config = self.home / "config/config.toml"
        self.config.parent.mkdir()
        env = dict(HOME=str(self.home), PATH=os.environ["PATH"], MISE_OFFLINE="1",
                   # Fleet may put temporary homes under a real mise project.
                   MISE_CEILING_PATHS=str(self.home.parent),
                   MISE_CONFIG_DIR=str(self.config.parent), MISE_DATA_DIR=str(self.home / "data"),
                   MISE_CACHE_DIR=str(self.home / "cache"), MISE_STATE_DIR=str(self.home / "state"))
        for context in (patch.dict(os.environ, env, clear=True),
                        patch.multiple(runtime, HOME=self.home, BIN=self.bin)):
            context.start()
            self.addCleanup(context.stop)

    def test_adopt_zprofile_in_place_and_preserve_edits(self):
        profile = self.home / ".zprofile"
        profile.write_text(f"before\n{runtime.MARK}\n{runtime.ZSH_PATH}\nafter\n")
        runtime.zprofile(runtime.MISE_ZSH)
        first = profile.read_text()
        self.assertTrue(first.startswith("before\n# >>> mise:bootstrap-python"))
        self.assertTrue(first.endswith("\nafter\n"))
        self.assertEqual(first.count("mise-python/bin"), 1)
        runtime.zprofile(runtime.MISE_ZSH)
        self.assertEqual(profile.read_text(), first)
        runtime.zprofile(runtime.ZSH_PATH)
        self.assertNotIn("mise-python/bin", profile.read_text())
        edited = first.replace("typeset", "# local\ntypeset")
        profile.write_text(edited)
        with self.assertRaises(ValueError):
            runtime.zprofile(runtime.MISE_ZSH)
        self.assertEqual(profile.read_text(), edited)

    def test_shims_follow_uv_patch_changes_after_repeated_setup(self):
        self.config.write_text('[tools]\nnode = "26"\n')
        for name in ("python", "python3"):
            (self.bin / name).symlink_to(self.home / "interpreter")
        interpreter = self.home / "interpreter"
        interpreter.write_text("#!/bin/sh\necho first\n")
        interpreter.chmod(0o755)
        runtime.link_mise()
        runtime.link_mise()
        interpreter.write_text("#!/bin/sh\necho upgraded\n")
        for name in ("python", "python3"):
            result = subprocess.check_output([self.home / "data/shims" / name],
                                             cwd=self.home, text=True)
            self.assertEqual(result.strip(), "upgraded")
        self.assertIn('node = "26"', self.config.read_text())

    def test_mise_install_preserves_an_incompatible_global(self):
        self.config.write_text('[tools]\npython = "3.13"\n')
        with self.assertRaisesRegex(ValueError, "Existing mise Python"):
            runtime.install()
        self.assertFalse((self.home / ".zprofile").exists())
        self.assertEqual(self.config.read_text(), '[tools]\npython = "3.13"\n')

    def test_preserves_uninstalled_global_choice(self):
        self.config.write_text('[tools]\npython = "3.13"\n')
        with self.assertRaisesRegex(ValueError, "Existing mise Python"):
            runtime.link_mise()
        self.assertEqual(self.config.read_text(), '[tools]\npython = "3.13"\n')
