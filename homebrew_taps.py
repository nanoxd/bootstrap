"""Fast-forward an existing Homebrew tap that lacks a package about to be installed."""
import os
from pathlib import Path
import subprocess
import sys

import recovery


def declared(group):
    """Names of the trusted tap packages that Bundle may install from this group."""
    formulae, casks, _, _ = recovery.native(group)
    casks = [name for name, guard in casks.items() if not (guard and Path(guard).is_dir())]
    return [name for name in [*formulae, *casks] if "/" in name]


def provides(tap, token):
    folders = [tap / name for name in ("Casks", "Formula", "HomebrewFormula")]
    return (tap / f"{token}.rb").is_file() or any(any(folder.rglob(f"{token}.rb")) for folder in folders)


def git(tap, *args):
    return subprocess.run(["git", "-C", str(tap), *args], check=True, text=True,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          env=dict(os.environ, GIT_TERMINAL_PROMPT="0")).stdout.strip()


def refresh(names):
    """Return the packages whose taps still lack them. Other taps and Homebrew stay as they are."""
    roots = (recovery.HOMEBREW, Path("/usr/local/Homebrew"))  # Apple Silicon and Intel.
    missing = []
    for name in names:
        owner, repo, token = name.split("/")
        found = (root / "Library/Taps" / owner.lower() / f"homebrew-{repo.lower()}" for root in roots)
        tap = next((path for path in found if (path / ".git").exists()), None)
        # Homebrew clones a tap it doesn't have yet, so that one is never stale.
        if tap is None or provides(tap, token):
            continue
        try:
            if git(tap, "status", "--porcelain"):
                raise ValueError("it has local changes")
            print(f"Refreshing {owner}/{repo}, which lacks {token}")
            git(tap, "pull", "--quiet", "--ff-only")
            if not provides(tap, token):
                raise ValueError(f"upstream has no {token}")
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print(f"Could not refresh {tap}: {error}", file=sys.stderr)
            missing.append(name)
    return missing


if __name__ == "__main__":
    packages = sys.argv[1:]
    if not packages or any(name.count("/") != 2 or ".." in name for name in packages):
        sys.exit("usage: homebrew_taps.py owner/tap/name ...")
    sys.exit(bool(refresh(packages)))
