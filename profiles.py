"""Shared environment selection for package and dotfile provisioning."""
import os
import sys
from typing import NamedTuple


class Profile(NamedTuple):
    packages: tuple
    tools: tuple
    service: str
    read_only: bool = False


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
    name = os.getenv(key) or (None if explicit else default)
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
