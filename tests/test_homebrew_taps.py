from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

import homebrew_taps
import mise_packages


class StaleTaps(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("tap", "other"):
            source = self.root / f"{name}-origin"
            source.mkdir()
            homebrew_taps.git(source, "init", "-qb", "main")
            self.publish(source, "readme")
            homebrew_taps.git(self.root, "clone", "-q", str(source), str(self.tap(name)))
            self.publish(source, "Casks/a/app@beta.rb")
        mock = patch.object(homebrew_taps.recovery, "HOMEBREW", self.root / "brew")
        mock.start()
        self.addCleanup(mock.stop)

    def tap(self, name):
        return self.root / f"brew/Library/Taps/example/homebrew-{name}"

    def publish(self, source, name):
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text(name)
        homebrew_taps.git(source, "add", ".")
        homebrew_taps.git(source, "-c", "user.name=test", "-c", "user.email=test@example.org",
                          "commit", "--no-gpg-sign", "-qm", name)

    def head(self, name):
        return homebrew_taps.git(self.tap(name), "rev-parse", "HEAD")

    def refresh(self, *names):
        errors = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(errors):
            return homebrew_taps.refresh(names), errors.getvalue()

    def test_updates_only_the_tap_that_lacks_the_package(self):
        other = self.head("other")
        self.assertEqual(self.refresh("Example/Tap/app@beta", "absent/tap/app"), ([], ""))
        self.assertTrue((self.tap("tap") / "Casks/a/app@beta.rb").is_file())
        self.assertEqual(self.head("other"), other)
        # A tap that already has the package stays put when upstream moves on.
        current = self.head("tap")
        self.publish(self.root / "tap-origin", "Casks/later.rb")
        self.assertEqual(self.refresh("example/tap/app@beta"), ([], ""))
        self.assertEqual(self.head("tap"), current)

    def test_leaves_a_tap_with_local_changes_or_commits(self):
        before = self.head("tap")
        (self.tap("tap") / "mine.rb").write_text("mine")
        missing, errors = self.refresh("example/tap/app@beta")
        self.assertEqual(missing, ["example/tap/app@beta"])
        self.assertIn("local changes", errors)
        self.assertEqual(self.head("tap"), before)
        self.publish(self.tap("tap"), "mine.rb")
        committed = self.head("tap")
        self.assertEqual(self.refresh("example/tap/app@beta")[0], ["example/tap/app@beta"])
        self.assertEqual(self.head("tap"), committed)

    def test_reports_a_package_that_upstream_lacks(self):
        missing, errors = self.refresh("example/tap/typo")
        self.assertEqual(missing, ["example/tap/typo"])
        self.assertIn("upstream has no typo", errors)

    def test_install_refreshes_the_tap_before_bundle_runs(self):
        cask = self.tap("tap") / "Casks/a/app@beta.rb"
        brew = self.root / "bin/brew"
        brew.parent.mkdir()
        brew.write_text(f'#!/bin/sh\ntest "$1" = bundle && test -f "{cask}" && touch "{self.root}/bundled"\n')
        brew.chmod(0o755)
        other = self.head("other")
        # The second app is already present, so its tap has nothing to provide.
        casks = {"example/tap/app@beta": None, "example/other/app@beta": str(self.root)}
        with patch.object(homebrew_taps.recovery, "native", return_value=[["git"], casks, {}, {}]), \
                patch.object(os, "uname", return_value=types.SimpleNamespace(
                    machine="arm64", sysname="Darwin", release="24.0")), \
                patch.dict(os.environ, PATH=f"{brew.parent}:{os.environ['PATH']}"), \
                redirect_stdout(io.StringIO()):
            mise_packages.install("darwin", "server", lambda *_: None, False, changes={"app"})
        self.assertTrue((self.root / "bundled").exists())
        self.assertEqual(self.head("other"), other)
