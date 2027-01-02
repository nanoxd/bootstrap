from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import repositories


class Updates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.repos = {}
        for name in ("bootstrap", "dotfiles"):
            source = root / (name + "-origin")
            source.mkdir()
            git = repositories.git
            git(source, "init", "-qb", "main")
            self.commit(source, "original")
            repo = root / name
            git(root, "clone", "-q", str(source), str(repo))
            self.repos[name] = repo
            self.commit(source, "incoming")
        self.dot = self.repos["dotfiles"]
        mock = patch.object(repositories, "checkouts", return_value=self.repos)
        mock.start()
        self.addCleanup(mock.stop)

    def commit(self, repo, value):
        (repo / "file").write_text(value)
        repositories.git(repo, "add", "file")
        repositories.git(repo, "-c", "user.name=test", "-c", "user.email=test@example.org",
                         "commit", "--no-gpg-sign", "-qm", value)

    def test_conflict_stops_both_then_preserves_unrelated_staging(self):
        (self.dot / "file").write_text("mine")
        with self.assertRaisesRegex(ValueError, "conflict"):
            repositories.update()
        self.assertEqual((self.repos["bootstrap"] / "file").read_text(), "original")
        repositories.git(self.dot, "restore", "file")
        (self.dot / "other").write_text("local")
        repositories.git(self.dot, "add", "other")
        repositories.update()
        repositories.update()
        for repo in self.repos.values():
            self.assertEqual((repo / "file").read_text(), "incoming")
        self.assertEqual(repositories.git(self.dot, "show", ":other"), "local")

    def test_cached_health_does_not_fetch_or_expose_local_paths(self):
        self.assertEqual(repositories.health()["dotfiles"]["state"], "current")
        repositories.git(self.dot, "fetch", "-q")
        self.assertEqual(repositories.health()["dotfiles"]["state"], "behind")
        (self.dot / "file").write_text("private")
        self.assertEqual(repositories.health()["dotfiles"], {
            "revision": repositories.git(self.dot, "rev-parse", "HEAD")[:12], "state": "conflict"})
        self.commit(self.dot, "mine")
        self.assertEqual(repositories.health()["dotfiles"]["state"], "diverged")

    def test_ignored_quicklinks_block_before_bootstrap_advances(self):
        source = self.dot.with_name("dotfiles-origin")
        (source / "quicklinks").write_text("shared")
        repositories.git(source, "add", "quicklinks")
        self.commit(source, "new defaults")
        (self.dot / ".git/info/exclude").write_text("quicklinks\n")
        (self.dot / "quicklinks").write_text("personal")
        with self.assertRaisesRegex(ValueError, "conflict"):
            repositories.update()
        self.assertEqual((self.repos["bootstrap"] / "file").read_text(), "original")
        self.assertEqual((self.dot / "quicklinks").read_text(), "personal")

    def test_divergent_dotfiles_stop_both(self):
        self.commit(self.dot, "different")
        with self.assertRaisesRegex(ValueError, "diverged"):
            repositories.update()
        self.assertEqual((self.repos["bootstrap"] / "file").read_text(), "original")

    def preflight(self, **options):
        home = self.dot.parent / "home"
        output = io.StringIO()
        with patch.dict(os.environ, HOME=str(home), AGENT_CONFIG_DIR=""), redirect_stdout(output):
            ready = repositories.preflight(**options)
        return ready, output.getvalue()

    def test_preflight_names_host_only_commits_and_edits_without_changing_them(self):
        ready, report = self.preflight()
        self.assertTrue(ready, report)
        self.commit(self.dot, "made on this host")
        head = repositories.git(self.dot, "rev-parse", "HEAD")
        (self.dot / "notes").write_text("draft")
        ready, report = self.preflight()
        self.assertFalse(ready)
        self.assertIn("BLOCKED dotfiles: diverged", report)
        self.assertIn(head[:7] + " made on this host", report)
        self.assertIn("?? notes", report)
        self.assertIn("READY bootstrap: behind", report)
        self.assertEqual(repositories.git(self.dot, "rev-parse", "HEAD"), head)
        self.assertEqual((self.dot / "notes").read_text(), "draft")

    def test_preflight_fetches_unless_cached(self):
        # The clone predates the incoming commit, so only a fetch can see the divergence.
        self.commit(self.dot, "made on this host")
        self.assertIn("dotfiles: ahead", self.preflight(fetch=False)[1])
        self.assertIn("dotfiles: diverged", self.preflight()[1])

    def test_preflight_reports_edits_that_do_not_block(self):
        (self.dot / "notes").write_text("draft")
        ready, report = self.preflight()
        self.assertTrue(ready)
        self.assertIn("EDITED dotfiles: behind", report)

    def test_preflight_covers_other_setup_checkouts(self):
        other = self.dot.parent / "home/dev/t3-ops"
        repositories.git(self.dot.parent, "clone", "-q", str(self.dot.with_name("dotfiles-origin")), str(other))
        self.assertTrue(self.preflight()[0])
        repositories.git(other, "switch", "-qc", "local/guidance")
        self.commit(other, "kept here")
        ready, report = self.preflight()
        self.assertFalse(ready)
        self.assertIn("BLOCKED t3-ops: off-main (local/guidance)", report)
        self.assertIn("kept here", report)

    def test_preflight_blocks_when_origin_is_unreachable(self):
        self.dot.with_name("dotfiles-origin").rename(self.dot.with_name("gone"))
        ready, report = self.preflight()
        self.assertFalse(ready)
        self.assertIn("BLOCKED dotfiles: git fetch failed (exit 128)", report)
        self.assertIn("does not appear to be a git repository", report)
        self.assertIn("READY bootstrap", report)

    def fleet_checkout(self):
        root = self.dot.parent
        fleet = root / "home/dev/t3-fleet"
        repositories.git(root, "clone", "-q", str(self.dot), str(fleet))
        repositories.git(fleet, "remote", "set-url", "origin", "https://github.com/example/t3-fleet.git")
        helpers = root / "bin"
        helpers.mkdir()
        for name, body in {
            "git-remote-https": """echo "fatal: could not read Username for 'https://github.com': terminal prompts disabled" >&2
exit 128""",
            "ssh": """case "$*" in
  *BatchMode=yes*git@github.com*"git-upload-pack 'example/t3-fleet.git'") ;;
  *) exit 10 ;;
esac
exec git-upload-pack "$HOME/../dotfiles-origin" """,
        }.items():
            command = helpers / name
            command.write_text("#!/bin/sh\n" + body + "\n")
            command.chmod(0o755)
        env = patch.dict(os.environ, SSH_CONNECTION="batch", GIT_EXEC_PATH=str(helpers),
                         PATH=str(helpers) + os.pathsep + os.environ["PATH"], GIT_CONFIG_NOSYSTEM="1",
                         GIT_SSH_VARIANT="ssh", LC_ALL="C")
        env.start()
        self.addCleanup(env.stop)
        return fleet

    def test_batch_fleet_fetch_uses_ssh_when_https_cannot_prompt(self):
        fleet = self.fleet_checkout()
        ready, report = self.preflight()
        self.assertTrue(ready, report)
        self.assertIn("READY t3-fleet: behind", report)
        self.assertEqual((fleet / "file").read_text(), "original")
        self.assertEqual(repositories.git(fleet, "config", "remote.origin.url"),
                         "https://github.com/example/t3-fleet.git")

    def test_failed_ssh_retry_blocks_and_reports_both_transports(self):
        self.fleet_checkout()
        (self.dot.parent / "bin/ssh").write_text("#!/bin/sh\necho 'Permission denied (publickey).' >&2\nexit 255\n")
        ready, report = self.preflight()
        self.assertFalse(ready)
        self.assertIn("BLOCKED t3-fleet: git fetch failed", report)
        self.assertIn("terminal prompts disabled", report)
        self.assertIn("Permission denied (publickey)", report)

    def test_network_failure_does_not_switch_transports(self):
        self.fleet_checkout()
        helper = self.dot.parent / "bin/git-remote-https"
        helper.write_text("#!/bin/sh\necho 'fatal: Could not resolve host: github.com' >&2\nexit 128\n")
        ready, report = self.preflight()
        self.assertFalse(ready)
        self.assertIn("BLOCKED t3-fleet: git fetch failed (exit 128): fatal: Could not resolve host", report)

    def test_non_ssh_session_keeps_https_and_redacts_userinfo(self):
        self.fleet_checkout()
        os.environ.pop("SSH_CONNECTION")
        helper = self.dot.parent / "bin/git-remote-https"
        helper.write_text("#!/bin/sh\necho 'fatal: unable to access https://name:private@github.com/repo: terminal prompts disabled' >&2\nexit 128\n")
        ready, report = self.preflight()
        self.assertFalse(ready)
        self.assertIn("terminal prompts disabled", report)
        self.assertNotIn("private", report)

    def test_update_names_every_blocked_checkout(self):
        for repo in self.repos.values():
            self.commit(repo, "different")
        with self.assertRaises(ValueError) as caught:
            repositories.update()
        for repo in self.repos.values():
            self.assertIn(f"{repo}: update blocked (diverged)", str(caught.exception))
