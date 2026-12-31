import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import allowed_signers


class AllowedSigners(unittest.TestCase):
    """Sign a commit elsewhere, then verify it from a home with no trust set up."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.file = self.home / ".ssh/allowed_signers"
        (self.home / ".gitconfig").write_text("[include]\n  path = ~/.gitconfig.local\n")
        self.upstream, self.local = self.key("upstream"), self.key("local")
        self.shared = self.root / "shared"
        self.shared.write_text(f'# comment\nowner@example.org namespaces="git" {self.upstream}\n')
        env = {"HOME": str(self.home), "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
        for context in (patch.dict(os.environ, env, clear=True),
                        patch.object(allowed_signers, "DECLARED", self.shared)):
            context.start()
            self.addCleanup(context.stop)
        self.repo = self.root / "repo"
        self.git("init", "-q", str(self.repo), cwd=self.root)
        self.git("-c", "user.name=test", "-c", "user.email=owner@example.org", "-c", "gpg.format=ssh",
                 "-c", f"user.signingkey={self.root / 'upstream.pub'}", "commit", "-qS", "--allow-empty", "-m", "signed")

    def key(self, name):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "", "-f", str(self.root / name)], check=True)
        return " ".join((self.root / f"{name}.pub").read_text().split()[:2])

    def git(self, *args, cwd=None):
        subprocess.run(["git", *args], cwd=cwd or self.repo, check=True, capture_output=True)

    def verifies(self):
        return subprocess.run(["git", "verify-commit", "HEAD"], cwd=self.repo, capture_output=True).returncode == 0

    def test_a_host_without_a_list_can_verify_after_setup(self):
        self.assertFalse(self.verifies())
        with self.assertRaisesRegex(ValueError, "lacks 1 of 1"):
            allowed_signers.audit()
        allowed_signers.install()
        self.assertTrue(self.verifies())
        allowed_signers.audit()
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o644)

    def test_a_host_that_trusts_only_itself_keeps_its_own_line(self):
        self.file.parent.mkdir()
        # No trailing newline, as some hosts have.
        own = f'owner@example.org namespaces="git" {self.local}'
        self.file.write_text(own)
        settings = f"[gpg \"ssh\"]\n  allowedSignersFile = ~/.ssh/allowed_signers\n[user]\n  signingkey = {self.root}/local.pub\n"
        (self.home / ".gitconfig.local").write_text(settings)
        self.assertFalse(self.verifies())
        for _ in range(2):
            allowed_signers.install()
        self.assertTrue(self.verifies())
        self.assertEqual(self.file.read_text().splitlines(), [own, self.shared.read_text().splitlines()[1]])
        self.assertEqual((self.home / ".gitconfig.local").read_text(), settings)

    def test_completes_the_last_line_before_git_signing_appends(self):
        self.file.parent.mkdir()
        shared = self.shared.read_text().splitlines()[1]
        self.file.write_text(shared)
        allowed_signers.install()
        self.assertEqual(self.file.read_text(), shared + "\n")

    def test_an_expired_line_for_the_same_key_does_not_count(self):
        self.file.parent.mkdir()
        self.file.write_text(f'owner@example.org namespaces="git",valid-before="20200101" {self.upstream}\n')
        allowed_signers.install()
        self.assertTrue(self.verifies())

    def test_refuses_a_linked_file_or_another_configured_list(self):
        (self.home / ".gitconfig.local").write_text('[gpg "ssh"]\n  allowedSignersFile = ~/other\n')
        with self.assertRaisesRegex(ValueError, "points to .*other"):
            allowed_signers.install()
        self.assertFalse(self.file.exists())
        self.file.parent.mkdir()
        self.file.symlink_to(self.shared)
        with self.assertRaisesRegex(ValueError, "source checkout"):
            allowed_signers.install()

    def test_shared_list_holds_only_parseable_public_keys(self):
        shared = Path(allowed_signers.HERE) / "provisioning/signing/allowed_signers"
        rows = [line for line in shared.read_text().splitlines() if line and not line.startswith("#")]
        with patch.object(allowed_signers, "DECLARED", shared):
            self.assertEqual(allowed_signers.declared(), rows)
        keys = "".join(" ".join(row.split()[-2:]) + "\n" for row in rows)
        listed = subprocess.run(["ssh-keygen", "-lf", "-"], input=keys, capture_output=True, text=True, check=True)
        self.assertEqual(len(set(listed.stdout.splitlines())), len(rows))

    def test_git_signing_adds_the_shared_list_and_this_key(self):
        subprocess.run(["/bin/bash", "-c", "source ./git-signing; ensure_allowed_signers"],
                       cwd=allowed_signers.HERE, check=True, capture_output=True,
                       env=dict(os.environ, BOOTSTRAP_SSH_KEY=str(self.root / "local"),
                                GIT_AUTHOR_EMAIL="", GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="user.email",
                                GIT_CONFIG_VALUE_0="owner@example.org"))
        text = self.file.read_text()
        self.assertIn(self.local, text)
        shared = Path(allowed_signers.HERE) / "provisioning/signing/allowed_signers"
        for row in shared.read_text().splitlines()[3:]:
            self.assertIn(row, text)
