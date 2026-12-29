"""Deploy selected dotfiles with isolated mise config. Python 3.9+."""
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile

from profiles import environments, selected_profile

HOME = Path.home().resolve()
REPO = HOME / ".dotfiles"
STATE = HOME / ".bootstrap-dotfiles"
ROOTS = {HOME / ("." + name): REPO / name for name in ("config", "aws", "pi")}


# Restrict the files handed to mise to literal declarations. In particular,
# status and dry runs must never execute templates, plugins or hooks.
ENTRY = re.compile(
    r'"~/([A-Za-z0-9_./ @+-]+)" = \{ source = "~/.dotfiles/([A-Za-z0-9_./ @+-]+)", '
    r'mode = ("symlink"|"copy", create_if_missing = true|"symlink-each", manifest = "git") \}')


class Deployment(dict):
    """Validated config snapshots plus individual paths for migration and audit."""

    def __init__(self, names):
        super().__init__()
        self.names = names
        self.configs = {}


def entries(repo, home, platform, profile):
    result = Deployment(environments(platform, profile))
    tracked = set(subprocess.check_output(
        ["git", "-C", repo, "ls-files", "-z"], text=True).split("\0"))
    for suffix in ("", *("." + name for name in result.names)):
        path = repo / "deploy" / ("config" + suffix + ".toml")
        content = path.read_text()
        result.configs[path.name] = content
        rows = [line for line in content.splitlines() if line and not line.startswith("#")]
        if not rows or rows[0] != "[dotfiles]":
            raise ValueError("Expected [dotfiles] in " + path.name)
        for row in rows[1:]:
            match = ENTRY.fullmatch(row)
            if not match:
                raise ValueError("Unsupported dotfile declaration in " + path.name)
            dst, src, mode = match.groups()
            for name in (src, dst):
                if Path(name).is_absolute() or ".." in Path(name).parts or Path(name) == Path("."):
                    raise ValueError("Invalid dotfile path")
            children = sorted(p for p in tracked if p.startswith(src + "/"))
            walk = mode.startswith('"symlink-each"')
            if (src not in tracked and not children) or (walk and not children):
                raise ValueError("Untracked source " + src)
            # mise reports symlink-each as one directory. Inspect every target
            # first because mise will repoint foreign links without --force.
            for name in children if walk else [src]:
                source = repo / name
                target = home / dst
                if walk:
                    target /= source.relative_to(repo / src)
                if not source.exists() or source.resolve() != source:
                    raise ValueError("Invalid source " + str(source))
                if any(t == target or t in target.parents or target in t.parents for t in result):
                    raise ValueError("Overlapping target " + str(target))
                seed = mode.startswith('"copy"')
                if seed and not source.is_file():
                    raise ValueError("Expected file " + str(source))
                result[target] = (source, seed)
    if not result:
        raise ValueError("Empty dotfiles selection")
    return result


def mise(files, *args):
    with tempfile.TemporaryDirectory() as directory:
        tmp = str(Path(directory).resolve())
        env = dict(PATH=os.environ["PATH"], HOME=str(HOME), MISE_CONFIG_DIR=tmp,
                   MISE_SYSTEM_CONFIG_DIR=tmp + "/etc", MISE_CEILING_PATHS=tmp,
                   MISE_ENV=",".join(files.names), MISE_STATE_DIR=tmp + "/state",
                   MISE_DATA_DIR=tmp + "/data", MISE_CACHE_DIR=tmp + "/cache",
                   MISE_OFFLINE="1", MISE_SELF_UPDATE_AVAILABLE="0")
        for filename, content in files.configs.items():
            (Path(tmp) / filename).write_text(content)
        subprocess.run(["mise", "dot", *args], env=env, cwd=tmp, check=True)


def check(files):
    missing = []
    for target, (source, seed) in files.items():
        for parent in target.parents:
            if parent == HOME:
                break
            if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                raise ValueError("Unexpected parent " + str(parent))
        if target.is_symlink():
            if seed or target.resolve() != source:
                raise ValueError("Foreign link " + str(target))
        elif target.exists():
            if not seed or not target.is_file():
                raise ValueError("Preserve or move conflicting path " + str(target))
        else:
            missing.append(target)
    return missing


def restore():
    # Keep both versions. Never delete files written since migration.
    journal = STATE / "pending"
    if STATE.is_symlink() or journal.is_symlink():
        raise ValueError("Unsafe restore directory")
    roots = json.loads(journal.read_text())
    if not isinstance(roots, list) or any(name not in {r.name for r in ROOTS} for name in roots):
        raise ValueError("Invalid recovery journal")
    for name in reversed(roots):
        root = HOME / name
        original = STATE / name
        if original.is_symlink():
            if root.is_symlink():
                raise ValueError("Unexpected replacement link " + str(root))
            if root.exists():
                root.rename(STATE / (name + ".after"))
            original.rename(root)
    (STATE / "active").unlink(missing_ok=True)
    journal.rename(STATE / "restored")
    print("Original links restored. Review later edits in", STATE)


def migrate(files, roots):
    # Stage outside the checkout. ditto preserves macOS metadata and symlinks.
    STATE.mkdir(mode=0o700)
    for root in roots:
        stage = STATE / (root.name + ".stage")
        subprocess.run(["/usr/bin/ditto", ROOTS[root], stage], check=True)
        for target, (source, seed) in files.items():
            if root not in target.parents:
                continue
            staged = stage / target.relative_to(root)
            if seed:
                check({staged: (source, True)})
            else:
                if source != ROOTS[root] / target.relative_to(root):
                    raise ValueError("Unexpected mapping " + str(target))
                if any(p.is_symlink() for p in staged.parents) or staged.is_symlink():
                    raise ValueError("Unexpected staged link " + str(staged))
                # Keep even the staged copies until the owner retires the backup.
                saved = STATE / "linked" / target.relative_to(HOME)
                saved.parent.mkdir(parents=True, exist_ok=True)
                staged.rename(saved)
    (STATE / "pending").write_text(json.dumps([r.name for r in roots]))
    try:
        for root in roots:
            root.rename(STATE / root.name)
            (STATE / (root.name + ".stage")).rename(root)
        check(files)
        mise(files, "apply", "--yes")
        if check(files):
            raise ValueError("Incomplete deployment")
        (STATE / "active").touch()
    except BaseException:
        restore()
        raise


def main(action):
    if action == "dotfiles-restore":
        restore()
        return
    profile = selected_profile()
    if STATE.is_symlink() or REPO.is_symlink():
        raise ValueError("Unexpected checkout or state symlink")
    if action == "dotfiles" and not os.path.lexists(REPO):
        subprocess.run(["git", "clone", "https://github.com/nanoxd/dotfiles.git", REPO], check=True)
    if not (REPO / "deploy/config.toml").is_file():
        raise ValueError("Expected ~/.dotfiles/deploy/config.toml. Update the dotfiles checkout first.")
    files = entries(REPO, HOME, sys.platform, profile)
    roots = [r for r in ROOTS if r.is_symlink() and any(r in t.parents for t in files)]
    if roots:
        if sys.platform != "darwin" or any(r.resolve() != ROOTS[r] for r in roots):
            raise ValueError("Unexpected configuration link. Inspect before migration.")
        outside = check({t: v for t, v in files.items() if not set(roots).intersection(t.parents)})
        if action == "dotfiles-plan":
            for root in roots:
                print("Convert to real directory", root)
            for target, (_, seed) in files.items():
                print("Seed if missing" if seed else "Link", target)
            return
        if action != "dotfiles-migrate":
            raise ValueError("Legacy links detected. Review make dotfiles-plan before make dotfiles-migrate.")
        if STATE.exists() or outside or len(roots) != len(ROOTS):
            raise ValueError("Migration needs an intact legacy installation and unused " + str(STATE))
        migrate(files, roots)
        return
    if (STATE / "pending").exists() and not (STATE / "active").exists():
        raise ValueError("Interrupted migration. Run make dotfiles-restore.")
    missing = check(files)
    if action == "dotfiles-plan":
        mise(files, "apply", "--dry-run")
    elif action == "dotfiles-audit":
        mise(files, "status", "--missing")
        if missing:
            raise ValueError("Missing targets: " + str(missing))
    elif action == "dotfiles":
        STATE.mkdir(mode=0o700, exist_ok=True)
        (STATE / "active").touch()
        mise(files, "apply", "--yes")
        if check(files):
            raise ValueError("Incomplete deployment")
    else:
        raise ValueError("No legacy links to migrate")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
