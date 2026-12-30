from pathlib import Path
import subprocess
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
        with self.assertRaises(subprocess.CalledProcessError):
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

    def test_divergent_dotfiles_stop_both(self):
        self.commit(self.dot, "different")
        with self.assertRaisesRegex(ValueError, "local commits"):
            repositories.update()
        self.assertEqual((self.repos["bootstrap"] / "file").read_text(), "original")
