"""Environment for isolated bootstrap commands. Global tool lookups stay separate."""
import os
from pathlib import Path


def isolated(config, *, inherit=(), **settings):
    env = {key: os.environ[key] for key in inherit if key in os.environ}
    env.update(HOME=str(Path.home()), PATH=os.environ["PATH"], MISE_CONFIG_DIR=str(config),
               MISE_SYSTEM_CONFIG_DIR="/dev/null", MISE_AUTO_ENV="false",
               MISE_SELF_UPDATE_AVAILABLE="0")
    env.update(settings)
    return env


def installer(config, **settings):
    # Downloads need the user's proxy, credentials and tool storage, never
    # project/config overrides. Keep explicit offline operation intact.
    storage = {"MISE_DATA_DIR", "MISE_CACHE_DIR", "MISE_STATE_DIR", "MISE_OFFLINE"}
    return isolated(config, inherit=(k for k in os.environ if not k.startswith("MISE_") or k in storage),
                    **settings)
