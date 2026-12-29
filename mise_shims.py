"""Expose selected mise commands to noninteractive login shells."""
import os
import subprocess
import sys


def ensure_shims(home, data, tools, directory=None):
    if any(not os.access(data / "shims" / name, os.X_OK) for name in tools):
        subprocess.run(["mise", "reshim"], cwd=home, check=True)
    if directory is not None or sys.platform == "darwin":
        # Noninteractive login zsh and Fleet use ~/.local/bin without mise activation.
        directory = directory or home / ".local/bin"
        directory.mkdir(parents=True, exist_ok=True)
        pending = []
        for name in tools:
            link = directory / name
            shim = data / "shims" / name
            if not os.access(shim, os.X_OK):
                raise ValueError(f"Missing {shim}")
            if link.is_symlink() and link.readlink() == shim:
                continue
            # Fleet pins Tuist with a direct symlink to the mise executable.
            if name == "tuist" and link.is_symlink() and link.exists() and link.samefile(shim):
                continue
            if link.exists() or link.is_symlink():
                raise ValueError(f"Refusing to replace {link}")
            pending.append((link, shim))
        for link, shim in pending:
            link.symlink_to(shim)
