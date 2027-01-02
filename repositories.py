"""Preflight both tracked checkouts before advancing either working tree."""
from pathlib import Path
import os
import re
import subprocess
import sys


def checkouts():
    return {"bootstrap": Path(__file__).resolve().parent, "dotfiles": Path.home() / ".dotfiles"}


def git(repo, *args, env=None):
    return subprocess.check_output(["git", *args], cwd=repo, text=True, errors="replace",
                                   stderr=subprocess.PIPE, env=env,
                                   timeout=90 if args[0] == "fetch" else 10).strip()


def git_problem(error):
    """Keep the diagnostic with its checkout even if the caller collects only stdout."""
    if isinstance(error, (subprocess.TimeoutExpired, subprocess.CalledProcessError)):
        command = "status" if error.cmd[1] == "--no-optional-locks" else error.cmd[1]
    if isinstance(error, subprocess.TimeoutExpired):
        return f"git {command} timed out after {error.timeout}s"
    if isinstance(error, subprocess.CalledProcessError):
        detail = error.stderr or ""
        if isinstance(detail, bytes):
            detail = detail.decode(errors="replace")
        # Git can echo a remote URL with embedded credentials or a signed query.
        detail = re.sub(r"https?://[^\s'\"]+", "<URL>", detail, flags=re.I)
        detail = " ".join(detail.split())[:600]
        summary = f"git {command} failed (exit {error.returncode})"
        return f"{summary}: {detail}" if detail else summary
    return str(error)


def fetch_main(repo):
    ref = "refs/heads/main:refs/remotes/origin/main"
    try:
        git(repo, "fetch", "--no-recurse-submodules", "origin", ref, env=dict(os.environ, LC_ALL="C"))
    except subprocess.CalledProcessError as error:
        # A GitHub helper available at the console may have no login over SSH.
        # Retry only the Fleet checkout and keep the manifest's origin intact.
        if (repo != Path.home() / "dev/t3-fleet" or not os.getenv("SSH_CONNECTION")
                or "terminal prompts disabled" not in error.stderr):
            raise
        url = git(repo, "remote", "get-url", "origin")
        match = re.fullmatch(r"https://github\.com/([a-zA-Z0-9-]+/t3-fleet(?:\.git)?)", url)
        if not match:
            raise
        env = dict(os.environ, GIT_SSH_COMMAND="ssh -o BatchMode=yes -o StrictHostKeyChecking=yes")
        try:
            git(repo, "fetch", "--no-recurse-submodules", "git@github.com:" + match[1], ref, env=env)
        except (OSError, subprocess.SubprocessError) as retry:
            raise ValueError(f"{git_problem(error)}. SSH retry: {git_problem(retry)}") from retry
        print("  Fetched t3-fleet over SSH because HTTPS credentials were unavailable.")


def inspect(repo, fetch=False):
    """Compare against cached refs unless explicitly running an update."""
    if not (repo / ".git").exists():
        return "", "", "missing"
    head = git(repo, "rev-parse", "--verify", "HEAD")
    if git(repo, "branch", "--show-current") != "main":
        return head, "", "off-main"
    if fetch:
        fetch_main(repo)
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
        cwd=repo, stderr=subprocess.PIPE, timeout=10)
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


def setup_checkouts():
    """Every checkout a rollout advances. Only the first two are required."""
    dev = Path.home() / "dev"
    return {**checkouts(), "agent-config": Path(os.getenv("AGENT_CONFIG_DIR") or dev / "agent-config"),
            "t3-fleet": dev / "t3-fleet", "t3-ops": dev / "t3-ops"}


def local_work(repo):
    """Name host-only commits and uncommitted files, without changing the index."""
    commits = []
    if subprocess.run(["git", "rev-parse", "--verify", "--quiet", "refs/remotes/origin/main"], cwd=repo,
                      stdout=subprocess.DEVNULL, timeout=10).returncode == 0:
        commits = git(repo, "log", "--format=%h %s", "refs/remotes/origin/main..HEAD").splitlines()
    files = subprocess.check_output(["git", "--no-optional-locks", "status", "--porcelain"],
                                    cwd=repo, text=True, stderr=subprocess.PIPE, timeout=30).splitlines()
    return commits, files


def shorten(label, rows, limit=10):
    if rows:
        print(f"  {label} ({len(rows)}):")
        for row in rows[:limit]:
            print("    " + row)
        if len(rows) > limit:
            print(f"    and {len(rows) - limit} more")


def preflight(fetch=True):
    """Report every checkout before a rollout. True means all of them can fast-forward."""
    ready = True
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    required = checkouts()
    for name, repo in setup_checkouts().items():
        if not os.path.lexists(repo) and name not in required:
            print(f"SKIP {name}: not cloned")
            continue
        commits, files, problem = [], [], ""
        try:
            _, _, state = inspect(repo, fetch)
            if state != "missing":
                if state == "off-main":
                    # inspect() returns before fetching here, and the commits need a fresh base.
                    problem = " (" + (git(repo, "branch", "--show-current") or "detached HEAD") + ")"
                    if fetch:
                        fetch_main(repo)
                commits, files = local_work(repo)
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            state, problem = git_problem(error), ""
        blocked = state not in ("current", "behind")
        ready = ready and not blocked
        print(f"{'BLOCKED' if blocked else 'EDITED' if files else 'READY'} {name}: {state}{problem} [{repo}]")
        shorten("host-only commits", commits)
        shorten("uncommitted files", files)
    return ready


def update():
    revisions = {}
    blocked = []
    for repo in checkouts().values():
        head, target, state = inspect(repo, fetch=True)
        if state not in ("current", "behind"):
            blocked.append(f"{repo}: update blocked ({state}).")
        revisions[repo] = head, target
    if blocked:
        raise ValueError("\n".join([*blocked, "Run make preflight for the commits and files involved."]))
    for repo, (head, target) in revisions.items():
        if head != target:
            subprocess.run(["git", "merge", "--ff-only", "--no-autostash",
                            "--no-overwrite-ignore", target], cwd=repo, check=True)


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["preflight"]:
            sys.exit(0 if preflight(fetch="--cached" not in sys.argv) else 1)
        update()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(git_problem(error))
