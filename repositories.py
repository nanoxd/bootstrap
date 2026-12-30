"""Preflight both tracked checkouts before advancing either working tree."""
from pathlib import Path
import subprocess
import sys


def checkouts():
    return {"bootstrap": Path(__file__).resolve().parent, "dotfiles": Path.home() / ".dotfiles"}


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def inspect(repo, fetch=False):
    if not (repo / ".git").exists():
        raise ValueError(f"Missing checkout: {repo}")
    if git(repo, "branch", "--show-current") != "main":
        raise ValueError(f"{repo}: switch to main before updating")
    if fetch:
        git(repo, "fetch", "--no-recurse-submodules", "origin", "refs/heads/main:refs/remotes/origin/main")
    head = git(repo, "rev-parse", "HEAD")
    target = git(repo, "rev-parse", "--verify", "refs/remotes/origin/main")
    if git(repo, "ls-files", "--unmerged"):
        raise ValueError(f"{repo}: resolve the unfinished merge")
    if head != target:
        if git(repo, "merge-base", head, target) != head:
            raise ValueError(f"{repo}: local commits prevent fast-forward to origin/main")
        # Also protect ignored files that Git would normally overwrite.
        git(repo, "read-tree", "--dry-run", "-u", "-m", head, target)
    return head, target


def update():
    revisions = {repo: inspect(repo, fetch=True) for repo in checkouts().values()}
    for repo, (head, target) in revisions.items():
        if head != target:
            subprocess.run(["git", "merge", "--ff-only", "--no-autostash",
                            "--no-overwrite-ignore", target], cwd=repo, check=True)


if __name__ == "__main__":
    try:
        update()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
