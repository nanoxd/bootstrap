"""Deploy selected dotfiles with isolated mise config. Python 3.9+."""
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile

from mise_env import isolated

from profiles import environments, selected_profile

HOME = Path.home().resolve()
REPO = HOME / ".dotfiles"
STATE = HOME / ".bootstrap-dotfiles"
ROOTS = {HOME / ("." + name): REPO / name for name in ("config", "aws", "pi")}


def mise(*args, home=HOME, names=None, capture=False):
    names = names or environments(sys.platform, selected_profile(), home)
    # Keep receipts ephemeral: changing profiles must not prune existing links.
    with tempfile.TemporaryDirectory() as tmp:
        env = isolated(home / ".dotfiles/deploy", HOME=str(home), MISE_ENV=",".join(names),
                       MISE_SYSTEM_CONFIG_DIR=tmp, MISE_OFFLINE="1",
                       MISE_STATE_DIR=tmp, MISE_CACHE_DIR=tmp, MISE_DATA_DIR=tmp)
        return subprocess.run(["mise", "dot", *args], cwd="/", env=env, check=True,
                              stdout=subprocess.PIPE if capture else None).stdout


# Reject executable config and destructive modes before mise loads the files.
# mise owns TOML parsing, environment selection and path resolution.
LITERAL = re.compile(
    r'"~/[a-zA-Z0-9_./ @+-]+" *= *\{ *source *= *"~/.dotfiles/[a-zA-Z0-9_./ @+-]+" *, *'
    r'mode *= *(?:"symlink"|"copy" *, *create_if_missing *= *true|"symlink-each" *, *manifest *= *"git") *\}'
)


def valid_source(path):
    return path.exists() and path.resolve() == path


def switchblade_kind(target, home=HOME):
    """Return why Switchblade refuses a managed path, or None if it is safe."""
    try:
        parts = target.relative_to(home).parts
    except ValueError:
        return None
    if parts[:2] == (".config", "switchblade"):
        rest = parts[2:]
        if rest and rest[0] in ("extensions", "providers.d"):
            return "extension"
        if rest and (rest[0] in ("opencode.password", "gif.tsv") or
                     rest[0].startswith(("opencode.password.tmp.", "gif.tsv.tmp."))):
            return "secret"
    if parts[:2] == (".cache", "switchblade") or parts[:3] == (".local", "share", "switchblade"):
        return "state"
    return None


def entries(repo, home, platform, profile, *, check_sources=True):
    names = environments(platform, profile, home)
    deploy = repo / "deploy"
    allowed = {"config.toml"} | {f"config.{n}.toml" for n in
                                 ("macos", "omarchy", "personal", "workstation", "editor", "gui")}
    if deploy.is_symlink() or any(p.name not in allowed or p.is_symlink() or not p.is_file()
                                   for p in deploy.iterdir()):
        raise ValueError("Unexpected configuration in " + str(deploy))
    for path in [deploy / "config.toml", *(deploy / f"config.{n}.toml" for n in names)]:
        for line in map(str.strip, path.read_text().splitlines()):
            if line and not line.startswith("#") and line != "[dotfiles]" and not LITERAL.fullmatch(line):
                raise ValueError("Unsupported declaration in " + path.name)
    rows = json.loads(mise("status", "--json", home=home, names=names, capture=True))["files"]
    tracked = set(subprocess.check_output(
        ["git", "-C", repo, "ls-files", "-z"], text=True).split("\0"))
    result = {}
    for row in rows:
        target = home / row["target"].removeprefix("~/")
        source = Path(row["origin"]["source"])
        if not target.is_relative_to(home) or ".." in target.parts or target == home:
            raise ValueError("Invalid target " + str(target))
        # Native status groups an entire tree into one row. Inspect its links
        # individually before mise can redirect a foreign link.
        name = str(source.relative_to(repo))
        children = [repo / p for p in tracked if p.startswith(name + "/")]
        if name not in tracked and not children:
            raise ValueError("Untracked source " + name)
        for src in children if row["mode"] == "symlink-each" else [source]:
            if check_sources and not valid_source(src):
                raise ValueError("Invalid source " + str(src))
            dest = target / src.relative_to(source)
            if any(t == dest or t in dest.parents or dest in t.parents for t in result):
                raise ValueError("Overlapping target " + str(dest))
            seed = row["mode"] == "copy"
            kind = switchblade_kind(dest, home)
            if kind == "extension" and not seed:
                raise ValueError("Switchblade refuses symlinked extension files " + str(dest))
            if kind in ("secret", "state"):
                raise ValueError("Switchblade " + kind + " must stay local: " + str(dest))
            result[dest] = (src, seed)
    if not result:
        raise ValueError("Empty dotfiles selection")
    return result


def check(files):
    missing = []
    for target, (source, seed) in files.items():
        for parent in target.parents:
            if parent == HOME:
                break
            if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                raise ValueError("Unexpected parent " + str(parent))
        kind = switchblade_kind(target)
        if target.is_symlink() and kind in ("extension", "secret"):
            raise ValueError("Switchblade refuses symlinked " + kind + " " + str(target))
        if target.is_symlink():
            # Path.resolve() raises RuntimeError on link loops before Python 3.13.
            if seed or Path(os.path.realpath(target)) != source:
                raise ValueError("Foreign link " + str(target))
        elif target.exists():
            if not seed or not target.is_file():
                raise ValueError("Preserve or move conflicting path " + str(target))
        else:
            # Python 3.14 reports an unreadable path as absent. Surface the error.
            try:
                target.lstat()
            except FileNotFoundError:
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
        mise("apply", "--yes")
        if check(files):
            raise ValueError("Incomplete deployment")
        (STATE / "active").touch()
    except BaseException:
        restore()
        raise


def validate_state():
    if STATE.is_symlink() or REPO.is_symlink():
        raise ValueError("Unexpected checkout or state symlink")
    if (STATE / "pending").exists() and not (STATE / "active").exists():
        raise ValueError("Interrupted migration. Run make dotfiles-restore.")


def main(action):
    if action == "dotfiles-restore":
        restore()
        return
    profile = selected_profile()
    validate_state()
    if action == "dotfiles" and not os.path.lexists(REPO):
        url = "https://github.com/nanoxd/dotfiles.git"
        if os.getenv("BOOTSTRAP_BACKEND", "mise") == "mise":
            subprocess.run([Path(__file__).resolve().with_name("mise-bootstrap"), "repos", "apply", "--yes"],
                           env=dict(os.environ, REPO_TARGET=str(REPO), REPO_URL=url), check=True)
        else:
            subprocess.run(["git", "clone", url, REPO], check=True)
    if not (REPO / "deploy/config.toml").is_file():
        raise ValueError("Expected ~/.dotfiles/deploy/config.toml. Update the dotfiles checkout first.")
    files = entries(REPO, HOME, sys.platform, profile)
    roots = [r for r in ROOTS if r.is_symlink() and any(r in t.parents for t in files)]
    if roots:
        if sys.platform != "darwin" or any(r.resolve() != ROOTS[r] for r in roots):
            raise ValueError("Unexpected configuration link. Inspect before migration.")
        # ditto cannot copy Unix sockets. Check every root before reserving
        # recovery state, and never unlink a potentially live endpoint.
        for root in roots:
            for item in ROOTS[root].rglob("*"):
                if not item.is_symlink() and item.is_socket():
                    raise ValueError(f"Cannot stage Unix socket {item}. Close the owning app "
                                     "or inspect the socket before retrying.")
        outside = check({t: v for t, v in files.items() if not set(roots).intersection(t.parents)})
        if action == "dotfiles-plan":
            for root in roots:
                print("Convert to real directory", root)
            for target, (_, seed) in files.items():
                print("Seed if missing" if seed else "Link", target)
            return
        if action != "dotfiles-migrate":
            raise ValueError("Legacy links detected. Review make dotfiles-plan before make dotfiles-migrate.")
        # These links were added after the legacy installer. check() above
        # still rejects conflicting files, foreign links and unsafe parents.
        additions = {
            HOME / ".local/bin/zupg": REPO / "bin/zupg",
            HOME / ".local/share/bootstrap/dot-history/config/config.toml": REPO / "history/config.toml",
        }
        outside = [t for t in outside if files[t] != (additions.get(t), False)]
        # Macs provisioned before Pi have no ~/.pi. Only a genuinely absent
        # root can be seeded. A real directory still needs manual review.
        pi = HOME / ".pi"
        expected = set(ROOTS)
        if not os.path.lexists(pi):
            expected.remove(pi)
            outside = [t for t in outside if pi not in t.parents]
        if STATE.exists() or outside or set(roots) != expected:
            raise ValueError("Migration needs an intact legacy installation and unused " + str(STATE))
        migrate(files, roots)
        return
    missing = check(files)
    if action == "dotfiles-plan":
        mise("apply", "--dry-run")
    elif action == "dotfiles-audit":
        if missing:
            raise ValueError("Missing targets: " + ", ".join(map(str, missing)))
        mise("status", "--missing", capture=True)
    elif action == "dotfiles":
        STATE.mkdir(mode=0o700, exist_ok=True)
        (STATE / "active").touch()
        mise("apply", "--yes")
        if check(files):
            raise ValueError("Incomplete deployment")
    else:
        raise ValueError("No legacy links to migrate")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
