import os
import unittest
from unittest.mock import patch

from mise_env import installer, isolated


class IsolationTests(unittest.TestCase):
    def test_only_installer_inherits_proxy_and_storage_not_project_overrides(self):
        with patch.dict(os.environ, dict(HOME="/home/test", PATH="/bin", HTTPS_PROXY="test-proxy",
                                        MISE_GLOBAL_CONFIG_FILE="/project/global.toml",
                                        MISE_CONFIG_FILE="local.toml", MISE_ENV="unrelated",
                                        MISE_DATA_DIR="/data", MISE_OFFLINE="1", SSH_AUTH_SOCK="/agent"), clear=True):
            packages = isolated("/packages")
            tools = installer("/tools")
        for env in (packages, tools):
            self.assertNotIn("MISE_GLOBAL_CONFIG_FILE", env)
            self.assertNotIn("MISE_CONFIG_FILE", env)
            self.assertNotIn("MISE_ENV", env)
        self.assertFalse({"SSH_AUTH_SOCK", "HTTPS_PROXY", "MISE_DATA_DIR"} & packages.keys())
        self.assertEqual(tools["HTTPS_PROXY"], "test-proxy")
        self.assertEqual(tools["MISE_DATA_DIR"], "/data")
        self.assertEqual(tools["MISE_OFFLINE"], "1")
