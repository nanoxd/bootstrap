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
