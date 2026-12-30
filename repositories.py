"""Preflight both tracked checkouts before advancing either working tree."""
from pathlib import Path
import os
import subprocess
import sys


def checkouts():
    return {"bootstrap": Path(__file__).resolve().parent, "dotfiles": Path.home() / ".dotfiles"}


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True, timeout=90 if args[0] == "fetch" else 10).strip()


def inspect(repo, fetch=False):
    """Compare against cached refs unless explicitly running an update."""
    if not (repo / ".git").exists():
        return "", "", "missing"
    head = git(repo, "rev-parse", "--verify", "HEAD")
    if git(repo, "branch", "--show-current") != "main":
        return head, "", "off-main"
    if fetch:
        git(repo, "fetch", "--no-recurse-submodules", "origin", "refs/heads/main:refs/remotes/origin/main")
    target = git(repo, "rev-parse", "--verify", "refs/remotes/origin/main")
    if git(repo, "ls-files", "--unmerged"):
        return head, target, "conflict"
    if head == target:
        return head, target, "current"
    base = git(repo, "merge-base", head, target)
    if base != head:
        return head, target, "ahead" if base == target else "diverged"
    # read-tree --dry-run misses untracked and ignored file collisions.
    added = subprocess.check_output(
        ["git", "diff", "--no-renames", "--name-only", "--diff-filter=A", "-z", head, target],
        cwd=repo, timeout=10)
    for raw in added.split(b"\0"):
        if not raw:
            continue
        path = repo / os.fsdecode(raw)
        if os.path.lexists(path):
            return head, target, "conflict"
        while path.parent != repo:
            path = path.parent
            if path.is_symlink() or (path.exists() and not path.is_dir()):
                return head, target, "conflict"
    try:
        git(repo, "read-tree", "--dry-run", "-u", "-m", head, target)
    except subprocess.CalledProcessError:
        return head, target, "conflict"
    return head, target, "behind"


def health():
    result = {}
    for name, repo in checkouts().items():
        try:
            head, _, state = inspect(repo)
        except (OSError, subprocess.SubprocessError, ValueError):
            head, state = "", "unknown"
        result[name] = {"state": state}
        if head:
            result[name]["revision"] = head[:12]
    return result


def update():
    revisions = {}
    for repo in checkouts().values():
        head, target, state = inspect(repo, fetch=True)
        if state not in ("current", "behind"):
            raise ValueError(f"{repo}: update blocked ({state}). Check git status and origin/main.")
        revisions[repo] = head, target
    for repo, (head, target) in revisions.items():
        if head != target:
            subprocess.run(["git", "merge", "--ff-only", "--no-autostash",
                            "--no-overwrite-ignore", target], cwd=repo, check=True)


if __name__ == "__main__":
    try:
        update()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
