"""Shared environment selection for package and dotfile provisioning."""
import os
import sys


def selected_profile():
    return (os.getenv("OMARCHY_PROFILE") or "worker" if sys.platform == "linux"
            else os.getenv("BOOTSTRAP_PROFILE") or "server")


def layers(platform, profile):
    if platform == "darwin" and profile in ("server", "personal"):
        return ("macos",) if profile == "server" else ("macos", "personal")
    if platform == "linux" and profile in ("worker", "workstation"):
        return ("omarchy",) if profile == "worker" else ("omarchy", "workstation")
    raise ValueError(f"Invalid {platform} profile: {profile}")


def environments(platform, profile):
    names = layers(platform, profile)
    if platform == "darwin" or profile == "workstation":
        names += ("editor",)
    if profile in ("personal", "workstation"):
        names += ("gui",)
    return names
