"""Shared environment selection for package and dotfile provisioning."""
import os
import sys


def selected_profile():
    return (os.getenv("OMARCHY_PROFILE") or "worker" if sys.platform == "linux"
            else os.getenv("BOOTSTRAP_PROFILE") or "server")


def layers(platform, profile):
    if platform == "darwin" and profile == "production":
        return ("production",)
    if platform == "darwin" and profile in ("server", "personal"):
        return ("macos",) if profile == "server" else ("macos", "personal")
    if platform == "linux" and profile in ("worker", "workstation"):
        return ("omarchy",) if profile == "worker" else ("omarchy", "workstation")
    raise ValueError(f"Invalid {platform} profile: {profile}")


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
