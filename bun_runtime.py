"""Provision Bun through mise and check the selected runtime offline."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from mise_shims import ensure_shims

HOME = Path.home()
SHARE = Path(os.getenv("XDG_DATA_HOME") or HOME / ".local/share")
DATA = Path(os.getenv("MISE_DATA_DIR") or SHARE / "mise")
TOOLS = ("bun", "bunx")


def query(*args):
    return subprocess.check_output(["mise", *args], cwd=HOME, text=True, timeout=30,
                                   env=dict(os.environ, MISE_OFFLINE="1", MISE_INSTALL_MISSING_TOOLS="0")).strip()


def install():
    # A configured version may still need downloading on a fresh machine.
    configured = json.loads(query("ls", "--global", "--json", "bun"))
    if not configured:
        subprocess.run(["mise", "use", "-g", "bun@1.5.0"], cwd=HOME, check=True)
    elif not all(row["installed"] for row in configured):
        subprocess.run(["mise", "install", "bun"], cwd=HOME, check=True)
    ensure_shims(HOME, DATA, TOOLS)


def audit():
    root = DATA / "installs/bun"
    for name in TOOLS:
        binary = Path(query("which", name))
        if not binary.resolve().is_relative_to(root.resolve()) or not os.access(binary, os.X_OK):
            raise ValueError(f"Expected mise-managed {name}, found {binary}")
        shim = DATA / "shims" / name
        if not os.access(shim, os.X_OK):
            raise ValueError(f"Missing {shim}")
        if sys.platform == "darwin":
            link = HOME / ".local/bin" / name
            if not link.is_symlink() or link.readlink() != shim:
                raise ValueError(f"Run make bun to link {link} to {shim}")
        print(f"{name}: {binary}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "audit"])
    try:
        if parser.parse_args().action == "install":
            install()
        audit()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
