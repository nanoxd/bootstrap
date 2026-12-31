import contextlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import github_access

# https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints
PUBLISHED = {
    "SHA256:uNiVztksCsDhcc0u9e8BujQXVUpKZIDTMczCvj3tD2s",
    "SHA256:p2QAMXNIC1TJYWeIOttrVc98/R1BUFWu3/LiyKgUfQM",
    "SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU",
}


class GithubAccess(unittest.TestCase):
    """Ask real Git which password and URL it would use, from a home with a rejected password stored."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home, self.bin = self.root / "home", self.root / "bin"
        self.known_hosts = self.home / ".ssh/known_hosts"
        self.local = self.home / ".gitconfig.local"
        self.erased = self.root / "erased"
        # Like a mise shim, gh refuses to run inside a repository that isn't trusted.
        self.tool(self.home / ".local/bin/gh", '''test ! -e mise.toml || exit 1
case "$*" in
  "auth git-credential get") printf 'username=owner\\npassword=from-gh\\n' ;;
  "auth token --hostname github.com") test ! -e "$HOME/logged-out" ;;
  *) exit 1 ;;
esac''')
        self.tool(self.bin / "git-credential-stored",
                  f'if [ "$1" = get ]; then printf "username=git\\npassword=stale\\n"; else echo "$1" >> {self.erased}; fi')
        # ssh reads the account's real home, so report this one's key instead.
        self.tool(self.bin / "ssh", 'echo "hostname github.com"; echo "identityfile $HOME/.ssh/id_ed25519"')
        (self.home / ".ssh").mkdir(mode=0o700)
        (self.home / ".ssh/id_ed25519").write_text("")
        self.gitconfig = "[credential]\n  helper = stored\n[include]\n  path = ~/.gitconfig.local\n"
        (self.home / ".gitconfig").write_text(self.gitconfig)
        env = {"HOME": str(self.home), "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": ""}
        for context in (patch.dict(os.environ, env, clear=True), patch.object(github_access.sys, "platform", "darwin")):
            context.start()
            self.addCleanup(context.stop)

    def tool(self, path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def git(self, *args, cwd=None, **options):
        return subprocess.run(["git", *args], cwd=cwd or self.home, capture_output=True, text=True, **options)

    def password(self, host="github.com", cwd=None):
        answer = self.git("credential", "fill", input=f"protocol=https\nhost={host}\n\n", cwd=cwd).stdout
        return dict(line.split("=", 1) for line in answer.splitlines()).get("password")

    def call(self, action, *args, **kwargs):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            action(*args, **kwargs)
        return output.getvalue()

    def trusts(self, name):
        found = subprocess.run(["ssh-keygen", "-l", "-F", name, "-f", str(self.known_hosts)], capture_output=True, text=True)
        return {field for line in found.stdout.splitlines() for field in line.split() if field.startswith("SHA256:")}

    def files(self):
        return {str(path): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}

    def test_gh_answers_instead_of_a_rejected_stored_password(self):
        self.assertEqual(self.password(), "stale")
        with self.assertRaisesRegex(ValueError, "HTTPS: Git asks stored for https://github.com,"):
            github_access.audit()
        self.call(github_access.install)
        self.assertEqual(self.password(), "from-gh")
        self.assertEqual(self.password("gist.github.com"), "from-gh")
        self.assertEqual(self.password("example.org"), "stale")
        self.assertIn("are trusted", self.call(github_access.audit))
        # The dotfiles own this file, and the stored password stays where it is.
        self.assertEqual((self.home / ".gitconfig").read_text(), self.gitconfig)
        self.assertFalse(self.erased.exists())

    def test_gh_answers_inside_a_repository_mise_does_not_trust(self):
        untrusted = self.root / "untrusted"
        untrusted.mkdir()
        (untrusted / "mise.toml").write_text("")
        shim = self.home / ".local/share/mise/shims/gh"
        shim.parent.mkdir(parents=True)
        gh = self.home / ".local/bin/gh"
        gh.rename(shim)
        gh.symlink_to(shim)
        self.local.write_text(f'[credential "https://github.com"]\n  helper =\n  helper = !{gh} auth git-credential\n')
        self.assertIsNone(self.password(cwd=untrusted))
        with self.assertRaisesRegex(ValueError, "answers from every folder"):
            github_access.audit()
        self.call(github_access.install)
        self.assertEqual(self.password(cwd=untrusted), "from-gh")

    def test_keeps_other_settings_backs_up_and_repeats_without_changes(self):
        self.local.write_text('[credential "https://example.org"]\n  helper = other\n'
                              '[credential "https://github.com"]\n  helper = stored\n')
        self.local.chmod(0o600)
        self.known_hosts.write_text("example.org ssh-ed25519 AAAA")
        before = self.local.read_text(), self.known_hosts.read_text()
        self.call(github_access.install)
        self.assertEqual(self.git("config", "--get", "credential.https://example.org.helper").stdout, "other\n")
        self.assertEqual(self.known_hosts.read_text().splitlines()[0], "example.org ssh-ed25519 AAAA")
        self.assertEqual(self.local.stat().st_mode & 0o777, 0o600)
        backups = [next(path.parent.glob(f"{path.name}.bootstrap-*")).read_text() for path in (self.local, self.known_hosts)]
        self.assertEqual(tuple(backups), before)
        after = self.files()
        self.assertIn("already set up", self.call(github_access.install))
        self.assertEqual(self.files(), after)

    def test_trusts_only_the_published_host_keys_on_both_ports(self):
        self.assertEqual(self.trusts("github.com"), set())
        with self.assertRaisesRegex(ValueError, "SSH: .* lacks 6 of 6 GitHub host keys"):
            github_access.audit()
        self.call(github_access.install)
        for name in ("github.com", "[ssh.github.com]:443"):
            self.assertEqual(self.trusts(name), PUBLISHED)
        self.assertEqual(self.known_hosts.stat().st_mode & 0o777, 0o600)
        # Hashed names count, so a repeat adds nothing.
        subprocess.run(["ssh-keygen", "-H", "-f", str(self.known_hosts)], check=True, capture_output=True)
        self.assertNotIn("github.com", self.known_hosts.read_text())
        self.assertIn("already set up", self.call(github_access.install))

    def test_reports_a_trusted_key_github_does_not_publish(self):
        self.call(github_access.install)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.root / "other")], check=True)
        key = " ".join((self.root / "other.pub").read_text().split()[:2])
        with self.known_hosts.open("a") as file:
            file.write(f"github.com {key}\n")
        with self.assertRaisesRegex(ValueError, "ssh-ed25519 key for github.com that GitHub does not publish"):
            github_access.audit()

    def test_ssh_urls_use_https_only_without_an_ssh_key(self):
        urls = ("git@github.com:owner/name.git", "ssh://git@github.com/owner/name.git")
        self.call(github_access.install)
        self.assertEqual(self.git("ls-remote", "--get-url", urls[0]).stdout.strip(), urls[0])
        (self.home / ".ssh/id_ed25519").unlink()
        with self.assertRaisesRegex(ValueError, "SSH: this machine has no SSH key"):
            github_access.audit()
        self.call(github_access.install)
        for url in urls:
            self.assertEqual(self.git("ls-remote", "--get-url", url).stdout.strip(), "https://github.com/owner/name.git")
        self.call(github_access.audit)

    def test_linux_edits_the_xdg_file_when_it_is_the_only_one(self):
        (self.home / ".gitconfig").unlink()
        xdg = self.home / ".config/git/config"
        xdg.parent.mkdir(parents=True)
        xdg.write_text("[credential]\n  helper = stored\n")
        with patch.object(github_access.sys, "platform", "linux"):
            self.call(github_access.install)
        self.assertEqual(self.password(), "from-gh")
        self.assertFalse((self.home / ".gitconfig").exists())
        self.assertFalse(self.local.exists())

    def test_plan_changes_nothing(self):
        before = self.files()
        plan = self.call(github_access.install, dry_run=True)
        self.assertIn("Would add 6 GitHub host keys", plan)
        self.assertIn("Would answer https://github.com", plan)
        self.assertEqual(self.files(), before)

    def test_fails_when_git_does_not_read_the_local_file(self):
        (self.home / ".gitconfig").write_text("[credential]\n  helper = stored\n")
        with self.assertRaisesRegex(ValueError, "does not include it"):
            self.call(github_access.install)

    def test_audit_names_a_missing_login(self):
        self.call(github_access.install)
        (self.home / "logged-out").touch()
        with self.assertRaisesRegex(ValueError, "^HTTPS: gh has no GitHub login"):
            github_access.audit()

    def test_clone_check_never_reaches_a_stored_password(self):
        # Git erases a password GitHub rejects, so the check must stop before cloning.
        cloned = self.root / "cloned"
        self.tool(self.bin / "git", f'test "$1" != clone || touch {cloned}\nPATH=${{PATH#*:}} exec git "$@"')
        with self.assertRaisesRegex(ValueError, "HTTPS: Git asks stored"):
            github_access.check("owner/name")
        self.assertFalse(cloned.exists())

    def test_clone_check_cannot_prompt_and_names_the_failed_half(self):
        self.call(github_access.install)
        log = self.root / "log"
        # SSH fails. HTTPS works only if Git has no terminal and may not ask for one.
        self.tool(self.bin / "git", f'''if [ "$1" = clone ]; then
  if (: < /dev/tty) 2>/dev/null; then echo "has a terminal" >&2; exit 1; fi
  echo "$GIT_TERMINAL_PROMPT $GIT_SSH_COMMAND" >> {log}
  case "$*" in *https://github.com/owner/name.git*) exit 0 ;; *) echo denied >&2; exit 128 ;; esac
fi
PATH=${{PATH#*:}} exec git "$@"''')
        with self.assertRaisesRegex(ValueError, "^SSH clone failed. git exited 128: denied$"):
            self.call(github_access.check, "owner/name")
        for line in log.read_text().splitlines():
            self.assertRegex(line, "^0 ssh .*BatchMode=yes")

    def test_a_hung_helper_is_stopped_with_its_children(self):
        self.tool(self.bin / "hang", "sleep 30 & wait")
        started = time.monotonic()
        with self.assertRaisesRegex(ValueError, "did not finish in 1 seconds"):
            github_access.run("hang", timeout=1)
        self.assertLess(time.monotonic() - started, 10)

    def test_git_signing_sets_up_access(self):
        subprocess.run(["/bin/bash", "-c", "source ./git-signing; ensure_github_access"],
                       cwd=github_access.HERE, check=True, capture_output=True)
        self.assertEqual(self.trusts("github.com"), PUBLISHED)


if __name__ == "__main__":
    unittest.main()
