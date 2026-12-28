"""Inspect only the selected host packages, outside the user's mise config."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent / "provisioning"
MINIMUM = (2026, 12, 15)
APPS = {
    "brew-cask:ardia": "/Applications/Ardia.app",
    "brew-cask:grok-bot": "/Applications/Grok Bot.app",
    "brew-cask:rex-app@snapshot": "/Applications/Rex.app",
}


def configuration(platform, profile, path):
    if platform == "darwin":
        base, default, extra = "macos", "server", "personal"
        skip = {key for key, app in APPS.items() if Path(app).is_dir()}
    elif platform == "linux":
        base, default, extra = "omarchy", "worker", "workstation"
        skip = {"pacman:" + pkg for pkg, tool in (("rust", "cargo"), ("just", "just"))
                if shutil.which(tool, path=path)}
    else:
        raise ValueError("Expected macOS or Omarchy")
    if profile not in (default, extra):
        raise ValueError(f"Expected {default} or {extra} profile")

    # Allow only unversioned package checks. Never load hooks or templates.
    rows = ["[bootstrap.packages]"]
    for name in [base] + ([extra] if profile == extra else []):
        source = ROOT / (name + ".toml")
        header, *entries = source.read_text().splitlines()
        if header != rows[0]:
            raise ValueError(f"Invalid package table in {source}")
        for entry in entries:
            match = re.fullmatch(r'"((?:brew|brew-cask|pacman):[a-zA-Z0-9@+_./-]+)" = \{\}', entry)
            if not match:
                raise ValueError(f"Invalid package entry in {source}: {entry}")
            if match[1] not in skip:
                rows.append(entry)
    return "\n".join(rows) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "status"))
    args = parser.parse_args()
    path = os.environ["PATH"]
    if sys.platform == "linux":
        profile = os.getenv("OMARCHY_PROFILE") or "worker"
        path += ":" + ":".join(str(Path.home() / p) for p in
                               (".local/share/mise/shims", ".local/bin", ".cargo/bin"))
    else:
        profile = os.getenv("BOOTSTRAP_PROFILE") or "server"
    config = configuration(sys.platform, profile, path)
    mise = shutil.which("mise", path=path)
    if not mise:
        parser.error("Install mise 2026.12.15 or newer")
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(PATH=path, HOME=tmp, MISE_CONFIG_DIR=tmp, MISE_SYSTEM_CONFIG_DIR=tmp + "/etc",
                   MISE_CEILING_PATHS=tmp, MISE_SELF_UPDATE_AVAILABLE="0",
                   HOMEBREW_NO_AUTO_UPDATE="1", HOMEBREW_NO_ANALYTICS="1")
        version = subprocess.check_output([mise, "--version"], cwd=tmp, env=env, text=True)
        match = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
        if not match or tuple(map(int, match.groups())) < MINIMUM:
            parser.error("Install mise 2026.12.15 or newer")
        (Path(tmp) / "config.toml").write_text(config)
        command = ["plan", "--unprivileged"] if args.action == "plan" else ["packages", "status"]
        return subprocess.call([mise, "bootstrap", *command], cwd=tmp, env=env)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError) as error:
        sys.exit(str(error))
