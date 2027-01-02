"""Run the managed launchers through real mise with a disposable home."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import mise_shims
import mise_tools
import python_runtime

# Tools with options, like the HTTP entries bootstrap writes, need a trusted config.
NEEDS_TRUST = '''[tools]
"http:rename" = { version = "1.601", url = "https://example.invalid/rename", checksum = "sha256:%s" }
''' % ("0" * 64)


@unittest.skipUnless(shutil.which("mise"), "requires mise")
class LauncherTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.home = root / "real home"
        self.moved = root / "moved"
        self.outside = root / "outside"
        self.project = self.home / "dev/project"
        self.data = self.home / ".local/share/mise"
        self.bin = self.home / "launchers"
        self.config = self.home / ".config/mise/conf.d"
        for path in (self.moved, self.outside, self.project, self.config):
            path.mkdir(parents=True)
        self.env = dict(HOME=str(self.home), PATH="/usr/bin:/bin", MISE_OFFLINE="1",
                        # Fleet may put temporary homes under a real mise project.
                        MISE_CEILING_PATHS=str(root))
        for tool, command in (("python", "python3"), ("just", "just"), ("node", "node")):
            for version in ("one", "two"):
                binary = root / tool / version / "bin" / command
                binary.parent.mkdir(parents=True)
                binary.write_text(f'#!/bin/sh\necho "{tool} {version} $*"\n'
                                  'echo "$HOME ${MISE_DATA_DIR-unset} ${XDG_DATA_HOME-unset}"\n'
                                  'test "$1" != fail || exit 7\n')
                binary.chmod(0o755)
                self.mise("link", f"{tool}@{version}", str(binary.parents[1]))
            self.select(tool, "one")
        (self.config / "bootstrap-rename.toml").write_text(NEEDS_TRUST)
        self.mise("reshim")
        self.assertTrue((self.data / "shims/python3").is_symlink())
        mise_shims.ensure_shims(self.home, self.data, ["python3", "just", "node"], self.bin)

    def select(self, tool, version):
        (self.config / f"bootstrap-{tool}.toml").write_text(f'[tools]\n{tool} = "{version}"\n')

    def mise(self, *args):
        subprocess.run([shutil.which("mise"), *args], cwd=self.home, env=self.env, check=True,
                       capture_output=True, text=True)

    def start(self, command, *args, cwd, **env):
        return subprocess.run([str(command), *args], cwd=cwd, env=dict(self.env, **env),
                              capture_output=True, text=True, timeout=60)

    def assert_runs(self, command, expected, *, cwd, **env):
        result = self.start(self.bin / command, "a b", cwd=cwd, **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], expected + " a b")
        return result.stdout.splitlines()[1]

    def test_moved_home_starts_the_selected_tool_where_the_plain_shim_fails(self):
        moved = str(self.moved)
        for command, reason, cwd in (("python3", "not trusted", self.project),
                                     ("just", "not trusted", self.project),
                                     ("node", "not trusted", self.project),
                                     ("just", "not a valid shim", self.outside)):
            with self.subTest(command=command, cwd=cwd.name):
                # A system copy on PATH would answer for the shim. With a system
                # config, plain mise also writes state to the home it is given.
                plain = self.start(self.data / "shims" / command, cwd=cwd,
                                   HOME=str(self.outside), PATH=str(self.outside))
                self.assertNotEqual(plain.returncode, 0)
                self.assertIn(reason, plain.stderr)
        for command, expected in (("python3", "python one"), ("just", "just one"), ("node", "node one")):
            for cwd in (self.project, self.outside):
                with self.subTest(command=command, cwd=cwd.name):
                    # The tool must see the fixture's environment, or the mise
                    # commands it runs would change the owner's installation.
                    self.assertEqual(self.assert_runs(command, expected, cwd=cwd, HOME=moved),
                                     f"{moved} unset unset")
                    seen = self.assert_runs(command, expected, cwd=cwd, HOME=moved,
                                            MISE_DATA_DIR=moved + "/m", XDG_DATA_HOME=moved + "/x")
                    self.assertEqual(seen, f"{moved} {moved}/m {moved}/x")
        self.assertEqual(list(self.moved.iterdir()), [])

    def test_runtime_folder_starts_node_with_a_moved_home(self):
        # Linux has no launchers in ~/.local/bin, only in this folder.
        self.bin = self.home / "runtime"
        with patch.multiple(python_runtime, HOME=self.home, MISE_BIN=self.bin, MAC=False), \
                patch.object(python_runtime.mise_tools, "tool_commands", return_value=["python3"]), \
                patch.dict(os.environ, self.env, clear=True):
            python_runtime.launchers(False)
        self.assert_runs("node", "node one", cwd=self.project, HOME=str(self.moved))

    def test_apply_on_linux_with_uv_python_adds_launchers_ahead_of_the_shims(self):
        folder = self.home / ".local/share/bootstrap/launchers/bin"
        rc = self.home / ".bashrc"
        session = self.home / ".config/uwsm/env.d/92-bootstrap-launchers"
        uv = f"{python_runtime.MARK}\n{python_runtime.LINUX_PATH}\nexport KEEP=1\nreturn\n"
        rc.write_text(uv)
        for name in ("npm", "npx"):
            (self.data / "shims" / name).symlink_to(shutil.which("mise"))
        rows = {name: [{"installed": True, "version": "1", "requested_version": "1",
                        "source": {"path": "elsewhere"}}] for name in ("python", "node", "just")}
        written = []
        for _ in range(2):
            with patch.multiple(python_runtime, HOME=self.home, TOOL_BIN=folder, MAC=False,
                                MISE_BIN=self.home / "missing"), \
                    patch.dict(os.environ, self.env, clear=True), \
                    patch.object(mise_tools.sys, "platform", "linux"), \
                    patch.object(mise_tools, "global_tools", return_value=rows), \
                    patch.object(mise_tools, "install_groups"):
                mise_tools.reconcile("worker", preview=False)
            written.append((rc.read_text(), session.read_text()))
        self.assertEqual(written[0], written[1])
        self.assertTrue(rc.read_text().endswith(uv))
        self.assertEqual(sorted(path.name for path in folder.iterdir()), ["just", "node", "npm", "npx"])
        for file in (rc, session):
            for command, expected in (("node", "node one"), ("just", "just one")):
                with self.subTest(file=file.name, command=command):
                    result = subprocess.run(
                        ["/bin/bash", "-c", f'. "$1"; . "$1"; command -v {command}; HOME="$2" {command} "a b"',
                         "bash", str(file), str(self.moved)], cwd=self.project, capture_output=True, text=True,
                        env=dict(self.env, PATH=f"{self.data / 'shims'}:/usr/bin:/bin"))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.splitlines()[:2], [str(folder / command), expected + " a b"])

    def test_missing_home_and_exit_status(self):
        self.env.pop("HOME")
        self.assertEqual(self.start(self.bin / "just", "fail", cwd=self.project).returncode, 7)

    def test_project_pins_and_upgrades_apply_with_either_home(self):
        (self.project / ".tool-versions").write_text("python two\n")
        for home in (self.home, self.moved):
            self.assert_runs("python3", "python two", cwd=self.project, HOME=str(home))
            self.assert_runs("python3", "python one", cwd=self.outside, HOME=str(home))
        self.select("just", "two")
        for home in (self.home, self.moved):
            self.assert_runs("just", "just two", cwd=self.project, HOME=str(home))

    def test_moved_data_folder_starts_the_owners_tool_and_installs_nothing(self):
        # mise would install the tool there and mark the owner's copy unfinished
        # meanwhile. A reshim in that window drops the owner's shims.
        for name, folder in (("MISE_DATA_DIR", self.moved), ("XDG_DATA_HOME", self.moved)):
            for command, expected in (("python3", "python one"), ("just", "just one"), ("node", "node one")):
                with self.subTest(name=name, command=command):
                    seen = self.assert_runs(command, expected, cwd=self.outside, **{name: str(folder)})
                    # The tool still sees the caller's setting.
                    self.assertIn(str(folder), seen)
        self.assertEqual(list(self.moved.iterdir()), [])

    def test_missing_shim_starts_the_selected_tool(self):
        (self.project / ".tool-versions").write_text("python two\n")
        for command in ("python3", "just"):
            (self.data / "shims" / command).unlink()
        for home in (self.home, self.moved):
            with self.subTest(home=home.name):
                self.assert_runs("python3", "python two", cwd=self.project, HOME=str(home))
                self.assert_runs("python3", "python one", cwd=self.outside, HOME=str(home))
                self.assertEqual(self.assert_runs("just", "just one", cwd=self.project, HOME=str(home)),
                                 f"{home} unset unset")
                self.assertEqual(self.start(self.bin / "just", "fail", cwd=self.project,
                                            HOME=str(home)).returncode, 7)
        self.assertEqual(list(self.moved.iterdir()), [])
        self.assertFalse(os.path.lexists(self.data / "shims/python3"))

    def test_nothing_installed_is_reported_without_installing(self):
        (self.data / "shims/python3").unlink()
        shutil.rmtree(self.data / "installs/python")
        for home in (self.home, self.moved):
            with self.subTest(home=home.name):
                result = self.start(self.bin / "python3", cwd=self.outside, HOME=str(home))
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn("bootstrap: mise found no python3 to start for", result.stderr)
        self.assertFalse((self.data / "installs/python").exists())

    def test_untrusted_project_is_still_refused(self):
        (self.project / "mise.toml").write_text(NEEDS_TRUST)
        for home in (self.home, self.moved):
            result = self.start(self.bin / "python3", cwd=self.project, HOME=str(home))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("project/mise.toml", result.stderr)
            self.assertEqual(result.stdout, "")

    def test_system_selection_passes_the_launcher_without_looping(self):
        (self.project / ".tool-versions").write_text("python system\n")
        system = self.home / "system"
        system.mkdir()
        (system / "python3").write_text("#!/bin/sh\necho system python\n")
        (system / "python3").chmod(0o755)
        result = self.start(self.bin / "python3", cwd=self.project, PATH=f"{self.bin}:{system}:/usr/bin:/bin")
        self.assertEqual(result.stdout, "system python\n", result.stderr)


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.shims = self.home / "data/shims"
        self.shims.mkdir(parents=True)
        for name in ("just", "jq"):
            (self.shims / name).symlink_to("/usr/bin/true")
        self.bin = self.home / "bin"
        self.bin.mkdir()

    def ensure(self, *names):
        mise_shims.ensure_shims(self.home, self.home / "data", names, self.bin)

    def test_upgrades_the_previous_link_and_older_launchers_only(self):
        link = self.bin / "just"
        link.symlink_to(self.shims / "just")
        self.ensure("just", "jq")
        self.assertFalse(link.is_symlink())
        # Writing through the old link would have replaced mise itself.
        self.assertEqual((self.shims / "just").readlink(), Path("/usr/bin/true"))
        self.assertTrue(os.access(link, os.X_OK))
        self.assertEqual((self.bin / "jq").readlink(), self.shims / "jq")
        current = link.read_text()
        inode = link.stat().st_ino
        self.ensure("just")
        self.assertEqual(link.stat().st_ino, inode)
        link.write_text(current + "# older version\n")
        self.ensure("just")
        self.assertEqual(link.read_text(), current)
        self.assertEqual(sorted(p.name for p in self.bin.iterdir()), ["jq", "just"])

    def test_keeps_foreign_commands(self):
        link = self.bin / "just"
        link.write_text("#!/bin/sh\necho mine\n")
        with self.assertRaisesRegex(ValueError, "Refusing"):
            self.ensure("jq", "just")
        self.assertEqual(link.read_text(), "#!/bin/sh\necho mine\n")
        self.assertFalse((self.bin / "jq").exists())
        link.unlink()
        link.symlink_to("/opt/homebrew/bin/just")
        with self.assertRaisesRegex(ValueError, "Refusing"):
            self.ensure("just")
        self.assertEqual(link.readlink(), Path("/opt/homebrew/bin/just"))
