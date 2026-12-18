from io import BytesIO
from pathlib import Path
import runpy
import subprocess
import unittest


class MuseTests(unittest.TestCase):
    def test_keeps_signed_query_and_ignores_delta_updates(self):
        download_url = runpy.run_path("install-muse")["download_url"]
        feed = BytesIO(b"""<rss><channel><item>
          <deltas><enclosure url="https://site.fbcdn.net/partial.dmg"/></deltas>
          <enclosure url="https://cdn.fbcdn.net/app.dmg?a=1&amp;b=2"/>
        </item></channel></rss>""")
        self.assertEqual(download_url(feed), "https://cdn.fbcdn.net/app.dmg?a=1&b=2")

    def test_rejects_untrusted_or_insecure_downloads(self):
        download_url = runpy.run_path("install-muse")["download_url"]
        for url in ("http://site.fbcdn.net/app.dmg", "https://site.fbcdn.net.example.com/app.dmg",
                    "https://site.fbcdn.net/app.zip"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                download_url(BytesIO(f'<rss><channel><item><enclosure url="{url}"/></item></channel></rss>'.encode()))

    def test_only_personal_brew_schedules_direct_install(self):
        for profile in ("server", "personal"):
            result = subprocess.run(["make", "-n", "brew", f"BOOTSTRAP_PROFILE={profile}"],
                                    capture_output=True, text=True, check=True)
            self.assertEqual("install-muse" in result.stdout, profile == "personal")
        self.assertNotIn("cask 'muse'", Path("Brewfile.personal").read_text())
