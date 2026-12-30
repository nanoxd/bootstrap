"""Shared environment selection for package and dotfile provisioning."""
import os
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple


class Profile(NamedTuple):
    packages: tuple
    tools: tuple
    service: str
    read_only: bool = False

    @property
    def tool_layers(self):
        # Machine layers share their names with package and dotfile profiles.
        if self.read_only:
            return ()
        shared = ("portable", "common", "shell")
        if "macos" in self.packages:
            return (*shared, *self.packages, "desktop", "xcodes", "cargo")
        if "workstation" in self.packages:
            return (*shared, *self.packages, "desktop")
        return (*shared, *self.packages)


PROFILES = {
    ("darwin", "server"): Profile(("macos",), ("server", "python", "rust"), "firewall"),
    ("darwin", "personal"): Profile(("macos", "personal"), ("personal", "python", "rust", "mas"), "firewall"),
    ("darwin", "production"): Profile(("production",), ("server", "python", "rust"), "firewall", True),
    ("linux", "worker"): Profile(("omarchy",), ("omarchy-worker", "python"), "services"),
    ("linux", "workstation"): Profile(("omarchy", "workstation"), ("omarchy-workstation", "python"), "services"),
}


def configuration(platform, profile):
    try:
        return PROFILES[platform, profile]
    except KeyError:
        raise ValueError(f"Invalid {platform} profile: {profile}") from None


def selected_profile(explicit=False):
    key, default = ("OMARCHY_PROFILE", "worker") if sys.platform == "linux" else ("BOOTSTRAP_PROFILE", "server")
    name = os.getenv(key)
    if not name and not explicit:
        try:
            name = profile_file().read_text().strip()
        except FileNotFoundError:
            name = default
    configuration(sys.platform, name)
    return name


def layers(platform, profile):
    return configuration(platform, profile).packages


def environments(platform, profile, home):
    names = layers(platform, profile)
    # Omarchy may already own the whole editor layer. Never infer an opt-out
    # from a conflicting file, which would hide drift on an enrolled machine.
    if platform == "darwin" or (profile == "workstation" and not
                                (home / ".bootstrap-dotfiles/omarchy-editors").is_file()):
        names += ("editor",)
    if profile in ("personal", "workstation"):
        names += ("gui",)
    return names

def profile_file():
    return Path.home() / ".local/state/bootstrap/profile"


def remember():
    name = selected_profile(explicit=True)
    target = profile_file()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=target.parent, delete=False) as out:
        print(name, file=out)
    os.replace(out.name, target)


if __name__ == "__main__" and sys.argv[1:] == ["remember"]:
    remember()
