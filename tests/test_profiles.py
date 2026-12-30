import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import profiles


class Profiles(unittest.TestCase):
    def test_saved_selection_survives_one_off_override(self):
        for platform, key, default, saved in (
            ("darwin", "BOOTSTRAP_PROFILE", "server", "personal"),
            ("linux", "OMARCHY_PROFILE", "worker", "workstation"),
        ):
            with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"HOME": home}, clear=True), \
                    patch("sys.platform", platform):
                self.assertEqual(profiles.selected_profile(), default)
                with patch.dict(os.environ, {key: saved}):
                    profiles.remember()
                with patch.dict(os.environ, {key: default}):
                    self.assertEqual(profiles.selected_profile(), default)
                self.assertEqual(profiles.selected_profile(), saved)
                self.assertEqual((Path(home) / ".local/state/bootstrap/profile").stat().st_mode & 0o777, 0o600)
