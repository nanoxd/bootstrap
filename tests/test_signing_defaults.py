import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class SigningDefaults(unittest.TestCase):
    @unittest.skipUnless(shutil.which("mise"), "requires mise")
    def test_both_backends_only_write_local_include(self):
        for backend in ("native", "mise"):
            with self.subTest(backend=backend), tempfile.TemporaryDirectory() as directory:
                home = Path(directory).resolve()
                local = home / "custom config"
                global_file = home / ".gitconfig"
                global_file.write_text("[user]\n  name = Private\n")
                local.write_text("[core]\n  editor = vim\n")
                env = dict(HOME=str(home), PATH=os.environ["PATH"], BOOTSTRAP_BACKEND=backend,
                           BOOTSTRAP_GITCONFIG=str(local), BOOTSTRAP_SSH_KEY=str(home / "my key"))
                for _ in range(2):
                    subprocess.run(["/bin/bash", "-c", "source ./git-signing; configure_git_signing"],
                                   cwd=Path(__file__).resolve().parents[1], env=env, check=True)
                self.assertEqual(global_file.read_text(), "[user]\n  name = Private\n")
                for key, value in {"core.editor": "vim", "commit.gpgsign": "true", "gpg.format": "ssh",
                                   "user.signingkey": str(home / "my key.pub"),
                                   "gpg.ssh.allowedSignersFile": str(home / ".ssh/allowed_signers")}.items():
                    self.assertEqual(subprocess.check_output(
                        ["git", "config", "--file", local, "--get-all", key], env=env, text=True), value + "\n")
