"""Let plain git reach private GitHub repositories without a prompt.

Trusts GitHub's published SSH host keys, answers HTTPS for GitHub with the gh
login instead of a stored password, and sends SSH URLs over HTTPS on machines
without an SSH key. Never reads, prints or deletes a stored credential.
"""
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
DECLARED = HERE / "provisioning/ssh/github_known_hosts"
HOSTS = ("https://github.com", "https://gist.github.com")
# Full paths, because apps and services start Git with a minimal PATH.
GH_PATHS = ("~/.local/bin/gh", "/usr/bin/gh", "/opt/homebrew/bin/gh", "/usr/local/bin/gh",
            "~/.local/share/mise/shims/gh")
REWRITE = "url.https://github.com/.insteadOf"
SSH_PREFIXES = ("git@github.com:", "ssh://git@github.com/")


def run(*command, ok=(0,), timeout=20, **options):
    """Run without a terminal, and stop the whole process group at the time limit."""
    process = subprocess.Popen(command, cwd=options.pop("cwd", Path.home()), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                               start_new_session=True, **options)
    try:
        output, errors = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise ValueError(f"{command[0]} did not finish in {timeout} seconds")
    if ok is not None and process.returncode not in ok:
        raise ValueError(f"{command[0]} exited {process.returncode}: {errors.strip()}")
    return process.returncode, output, errors


# SSH host keys

def declared():
    rows = [line.split() for line in DECLARED.read_text().splitlines() if line and not line.startswith("#")]
    if not rows or any(len(row) != 3 for row in rows):
        raise ValueError(f"Invalid host key list in {DECLARED}")
    return [(name, kind, key) for names, kind, key in rows for name in names.split(",")]


def known_hosts():
    file = Path.home() / ".ssh/known_hosts"
    if file.is_symlink():
        raise ValueError(f"Manage {file} in its source checkout")
    return file


def trusted(file):
    """Return the name, type and key of each GitHub entry. ssh-keygen also matches hashed names."""
    found = set()
    for name in sorted({name for name, _, _ in declared()}) if file.exists() else ():
        output = run("ssh-keygen", "-F", name, "-f", str(file), ok=(0, 1))[1]
        for line in output.splitlines():
            fields = line.split()
            if len(fields) >= 3 and not line.startswith(("#", "@")):
                found.add((name, fields[1], fields[2]))
    return found


def host_key_changes():
    file = known_hosts()
    present = trusted(file)
    return [" ".join(row) for row in declared() if row not in present]


def unpublished_keys():
    return sorted({(name, kind) for name, kind, key in trusted(known_hosts()) - set(declared())})


# Git configuration

def config_file():
    """The file for this machine's own settings. The Mac dotfiles own ~/.gitconfig and include the local file."""
    if sys.platform == "darwin":
        file = Path(os.getenv("BOOTSTRAP_GITCONFIG") or Path.home() / ".gitconfig.local")
    else:
        file = Path.home() / ".gitconfig"
        xdg = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "git/config"
        if xdg.exists() and not file.exists():
            file = xdg
    if file.is_symlink():
        raise ValueError(f"Manage {file} in its source checkout")
    return file


def settings():
    """Read system and global settings in the order Git applies them."""
    output = run("git", "config", "--includes", "--null", "--list")[1]
    return [entry.partition("\n")[::2] for entry in output.split("\0") if entry]


def helpers(url):
    """The credential helpers Git asks for this host, in order. An empty value clears earlier ones."""
    names = {"credential.helper", f"credential.{url}.helper", f"credential.{url}/.helper"}
    active = []
    for name, value in settings():
        if name in names:
            active = active + [value] if value else []
    return active


def gh_path():
    for name in GH_PATHS:
        path = os.path.expanduser(name)
        if os.access(path, os.X_OK):
            return path
    raise ValueError("GitHub CLI is missing. Install it, then run make github-access.")


def gh_helper():
    # A mise shim refuses to run inside a repository whose mise.toml isn't trusted.
    return f"!cd / && {shlex.quote(gh_path())} auth git-credential"


def is_gh(helper):
    try:
        words = shlex.split(helper[1:]) if helper.startswith("!") else []
    except ValueError:
        return False
    anywhere = words[:3] == ["cd", "/", "&&"]
    words = words[3:] if anywhere else words
    return (words[1:] == ["auth", "git-credential"] and Path(words[0]).name == "gh"
            and os.path.isabs(words[0]) and os.access(words[0], os.X_OK)
            and (anywhere or "mise" not in Path(words[0]).resolve().parts))


def stale_helpers():
    # Git asks each helper in turn, so a stored password ahead of gh wins.
    return [url for url in HOSTS if not is_gh((helpers(url) or [""])[0])]


def has_ssh_identity():
    """Whether SSH has a key file or a chosen agent for GitHub. Never contacts GitHub."""
    for line in run("ssh", "-G", "github.com")[1].splitlines():
        name, _, value = line.partition(" ")
        if name == "identityfile" and os.path.exists(os.path.expanduser(value)):
            return True
        if name == "identityagent" and value.lower() not in ("none", "ssh_auth_sock"):
            return True
    return False


def missing_rewrites():
    active = {value for name, value in settings() if name.lower() == REWRITE.lower()}
    missing = [prefix for prefix in SSH_PREFIXES if prefix not in active]
    return missing if missing and not has_ssh_identity() else []


# Changes

def replace(file, original, content, mode):
    """Back up the file, then swap in the new one in one step. Git or SSH may be reading it."""
    if (file.read_bytes() if file.exists() else None) != original:
        raise ValueError(f"Concurrent change in {file}. Run make github-access again.")
    file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if original is not None:
        mode = file.stat().st_mode & 0o777
        backup = file.with_name(f"{file.name}.bootstrap-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}")
        shutil.copy2(file, backup)
        print(f"Backed up {file} to {backup}")
    with tempfile.NamedTemporaryFile("wb", dir=file.parent, prefix=f".{file.name}.", delete=False) as staged:
        staged.write(content)
    os.chmod(staged.name, mode)
    os.replace(staged.name, file)


def add_host_keys(lines):
    file = known_hosts()
    original = file.read_bytes() if file.exists() else None
    text = original or b""
    if text and not text.endswith(b"\n"):
        text += b"\n"
    replace(file, original, text + "".join(line + "\n" for line in lines).encode(), 0o600)


def configure_git(urls, prefixes):
    file = config_file()
    original = file.read_bytes() if file.exists() else None
    with tempfile.TemporaryDirectory() as folder:
        draft = Path(folder) / "config"
        draft.write_bytes(original or b"")
        edit = ("git", "config", "--file", str(draft))
        helper = gh_helper() if urls else None
        for url in urls:
            run(*edit, "--replace-all", f"credential.{url}.helper", "")
            run(*edit, "--add", f"credential.{url}.helper", helper)
        for prefix in prefixes:
            run(*edit, "--add", REWRITE, prefix)
        replace(file, original, draft.read_bytes(), 0o644)
    if stale_helpers() or missing_rewrites():
        raise ValueError(f"Another Git setting overrides {file}, or ~/.gitconfig does not include it. "
                         "Run make dotfiles, then git config --show-origin --get-regexp '^(credential|url)'.")


def install(dry_run=False):
    verb = "Would" if dry_run else "Will"
    keys = host_key_changes()
    if keys:
        print(f"{verb} add {len(keys)} GitHub host keys to {known_hosts()}")
        if not dry_run:
            add_host_keys(keys)
    urls, prefixes = stale_helpers(), missing_rewrites()
    for url in urls:
        print(f"{verb} answer {url} with {gh_helper()[1:]} in {config_file()}, "
              f"instead of {', '.join(helpers(url)) or 'no helper'}")
    if prefixes:
        print(f"{verb} send {' and '.join(prefixes)} over HTTPS in {config_file()}, "
              "because this machine has no SSH key for GitHub")
    if not (keys or urls or prefixes):
        print("GitHub access is already set up")
    elif not dry_run and (urls or prefixes):
        configure_git(urls, prefixes)


def audit():
    problems = []
    keys, urls = host_key_changes(), stale_helpers()
    if keys:
        problems.append(f"SSH: {known_hosts()} lacks {len(keys)} of {len(declared())} GitHub host keys. "
                        "Run make github-access.")
    for name, kind in unpublished_keys():
        problems.append(f"SSH: known_hosts trusts an {kind} key for {name} that GitHub does not publish. "
                        f"Review it, then remove it with ssh-keygen -R '{name}' and run make github-access.")
    if missing_rewrites():
        problems.append("SSH: this machine has no SSH key for GitHub and SSH URLs are not sent over HTTPS. "
                        "Run make github-access.")
    for url in urls:
        problems.append(f"HTTPS: Git asks {', '.join(helpers(url)) or 'no helper'} for {url}, not a gh login "
                        "that answers from every folder. Run make github-access.")
    if run(gh_path(), "auth", "token", "--hostname", "github.com", ok=None)[0]:
        problems.append("HTTPS: gh has no GitHub login. Run gh auth login.")
    if problems:
        raise ValueError("\n".join(problems))
    print("GitHub host keys are trusted and Git uses the gh login over HTTPS")


def check(repository=None):
    """Clone a private repository both ways. Contacts GitHub and keeps nothing."""
    # Git erases a stored password that GitHub rejects, so require gh to answer first.
    audit()
    if not repository:
        repository = run(gh_path(), "api", "user/repos?visibility=private&per_page=100",
                         "--jq", "min_by(.size).full_name // empty")[1].strip()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repository):
        raise ValueError("Name a private repository, as in python3 github_access.py check OWNER/NAME")
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="", GH_PROMPT_DISABLED="1",
               GIT_SSH_COMMAND="ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes")
    failures = []
    for name, url in (("HTTPS", f"https://github.com/{repository}.git"), ("SSH", f"git@github.com:{repository}.git")):
        with tempfile.TemporaryDirectory() as folder:
            try:
                run("git", "clone", "--quiet", "--bare", "--depth=1", "--filter=blob:none", url,
                    str(Path(folder) / "clone"), timeout=60, env=env, cwd=folder)
                print(f"{name} clone works")
            except ValueError as error:
                failures.append(f"{name} clone failed. {error}")
    if failures:
        raise ValueError("\n".join(failures))


if __name__ == "__main__":
    try:
        actions = {"install": install, "plan": lambda: install(dry_run=True), "audit": audit, "check": check}
        actions[sys.argv[1]](*sys.argv[2:])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
