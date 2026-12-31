"""Check a deployed profile without applying dotfiles or printing subprocess output."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

import dotfiles
from profiles import configuration

HERE = Path(__file__).resolve().parent
HOME = Path.home()
REX = "/Applications/Rex.app/Contents/Helpers/Rex Server.rex/Contents/MacOS/rex"


def run(*args, cwd=HOME, env=None):
    result = subprocess.run(args, cwd=cwd, env=dict(os.environ, MISE_OFFLINE="1",
                            GIT_OPTIONAL_LOCKS="0", GH_PROMPT_DISABLED="1", **(env or {})),
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=25)
    if result.returncode:
        raise ValueError("exit %d" % result.returncode)
    return result.stdout.decode().strip()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def reason(exc):
    # Name what failed without echoing arguments, output or file contents.
    if type(exc) is ValueError:
        return str(exc)
    if isinstance(exc, subprocess.CalledProcessError):
        return "%s exit %d" % (Path(exc.cmd[0]).name, exc.returncode)
    if isinstance(exc, subprocess.TimeoutExpired):
        return Path(exc.cmd[0]).name + " timed out"
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror + (": " + str(exc.filename) if exc.filename else "")
    return type(exc).__name__


@contextmanager
def setup(step):
    try:
        yield
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit("Verification setup failed: %s: %s" % (step, reason(exc)))


def snapshot(files):
    return {p: (p.lstat().st_ino, p.lstat().st_mtime_ns, p.lstat().st_mode)
            for p in files if os.path.lexists(p)}


def managed_path(target, source, seed):
    require(dotfiles.valid_source(source), "missing or redirected source " + str(source))
    require(not dotfiles.check({target: (source, seed)}), "missing")


def filesystem(home, files):
    for name in (".config", ".aws", ".pi"):
        root = home / name
        if not any(root in p.parents for p in files):
            continue
        require(root.is_dir() and not root.is_symlink(), name + " is not a real directory")
        for p in root.rglob("*"):
            # Managed paths have their own checks.
            if p not in files and p.is_symlink() and not p.exists():
                # Chromium and Electron locks can contain identifiers instead of paths.
                # Socket and audio runtime targets can disappear at logout.
                if name == ".config" and re.fullmatch(
                    r"(?:chromium|google-chrome|Claude|Codex)/Singleton(?:Lock|Cookie|Socket)"
                    r"|pulse/[0-9a-f]{32}-runtime", p.relative_to(root).as_posix()
                ):
                    continue
                raise ValueError("broken link " + str(p))


def private_files(home):
    for name in (".config/gh/hosts.yml", ".aws/credentials", ".pi/agent/auth.json"):
        p = home / name
        try:
            mode = p.lstat().st_mode
        except FileNotFoundError:
            continue
        require(stat.S_ISREG(mode) and not mode & 0o077, "check permissions or link for " + name)


def fish():
    expected = (HOME / ".config/fish/fish_plugins").read_text().splitlines()
    installed = run("fish", "-lc", "type -q fisher; and fisher list").splitlines()
    require(all(p in installed for p in expected if p.strip() and not p.startswith("#")),
            "missing declared Fish plugin")


def signing():
    for key in ("user.name", "user.email", "user.signingkey"):
        require(run("git", "config", "--get", key), "missing " + key)
    require(run("git", "config", "--bool", "commit.gpgsign") == "true" and
            run("git", "config", "gpg.format") == "ssh", "SSH signing disabled")
    key = Path(run("git", "config", "user.signingkey")).expanduser()
    fingerprint = run("ssh-keygen", "-lf", key).split()[1]
    require(fingerprint in run("ssh-add", "-l").split(), "signing key absent from agent")


def nvim():
    require((HOME / ".local/share/nvim/lazy/lazy.nvim").is_dir(), "lazy.nvim missing")
    # Intercept lazy.setup before the normal init.lua runs.
    with tempfile.TemporaryDirectory() as tmp:
        run("nvim", "--headless", "-i", "NONE", "-n", "--cmd", """lua
local load = require
require = function(name)
  local mod = load(name)
  if name == 'lazy' then
    require = load
    local setup = mod.setup
    mod.setup = function(opts)
      opts.install = opts.install or {}
      opts.install.missing = false
      opts.checker = { enabled = false }
      return setup(opts)
    end
  end
  return mod
end""", "-c", """lua if vim.v.errmsg ~= '' or not package.loaded.lazy or
          not next(require('lazy.core.config').plugins) then vim.cmd('cquit 1') end""",
            "-c", "qa!", env={"XDG_STATE_HOME": tmp, "XDG_CACHE_HOME": tmp})


def tmux():
    with tempfile.TemporaryDirectory() as tmp:
        run("tmux", "-S", tmp + "/socket", "-f", "/dev/null", "start-server", ";",
            "source-file", "-n", HOME / ".config/tmux/tmux.conf", env={"TMUX": ""})


def settings(path, comments=False):
    text = path.read_text()
    if comments:
        # Keep quoted strings intact, including URLs and escaped quotes.
        string = r'"(?:[^"\\]|\\.)*"'
        text = re.sub(string + r'|//[^\n]*|/\*[\s\S]*?\*/',
                      lambda m: m[0] if m[0].startswith('"') else ' ', text)
        text = re.sub(string + r'|,(?=\s*[}\]])',
                      lambda m: m[0] if m[0].startswith('"') else '', text)
    require(isinstance(json.loads(text), dict), "expected a settings object")


def github_ssh():
    # GitHub returns 1 even on successful ssh -T. Use a real read-only Git request.
    run("git", "ls-remote", "--exit-code", "git@github.com:nanoxd/dotfiles.git", "HEAD",
        env={"GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "
             "-o UpdateHostKeys=no -o ConnectTimeout=8"})


def repo_status():
    return run("git", "status", "--porcelain", "-z", cwd=dotfiles.REPO)


def main(after_audit=False):
    mac = sys.platform == "darwin"
    with setup("select profile"):
        try:
            profile = dotfiles.selected_profile()
        except ValueError:
            # The usual message repeats the value read from the profile file.
            raise ValueError("invalid profile. Check the profile variable or "
                             "~/.local/state/bootstrap/profile") from None
    with setup("check dotfiles state"):
        dotfiles.validate_state()
    with setup("read managed paths"):
        files = dotfiles.entries(dotfiles.REPO, HOME, sys.platform, profile, check_sources=False)
    with setup("read dotfiles Git status"):
        initial = repo_status()
    print("Verifying %s (%d entries)" % (profile, len(files)))
    failures = []

    def check(label, action, report=True):
        try:
            action()
        except (OSError, ValueError, IndexError, subprocess.SubprocessError) as exc:
            failures.append(label)
            print("FAIL", label, reason(exc))
            if os.getenv("SSH_CONNECTION") and label in ("GitHub authentication", "GitHub SSH read access",
                                                         "Git identity and SSH signing key"):
                print("  SSH sessions may lack the desktop agent or keychain. Confirm with make verify locally.")
        else:
            if report:
                print("PASS", label)

    before = snapshot(files)
    for target, (source, seed) in files.items():
        check("managed path " + str(target), lambda: managed_path(target, source, seed), report=False)
    if not failures:
        # Catch any drift that mise detects beyond the individual path checks.
        check("managed paths", lambda: dotfiles.mise("status", "--missing", capture=True))
    check("configuration links", lambda: filesystem(HOME, files))
    check("private file permissions", lambda: private_files(HOME))
    check("mise apply preview", lambda: dotfiles.mise("apply", "--dry-run", capture=True))
    if not after_audit:
        for target in ("python-audit", "bun-audit"):
            check(target, lambda: run("make", target, cwd=HERE))
    default = os.getenv("BOOTSTRAP_BACKEND", "mise")
    if os.getenv("PACKAGE_BACKEND", default) == "mise" and not (
            after_audit and os.getenv("AUDIT_BACKEND", default) == "mise"):
        check("mise tool executables", lambda: run("/usr/bin/python3", "-B", "mise_tools.py",
                                                   configuration(sys.platform, profile).tools[0], "--audit", cwd=HERE))
    check("mise Node resolution", lambda: require(
        Path(run("mise", "which", "node")).samefile(run("node", "-p", "process.execPath")),
        "Node differs from mise"))
    check("Rust", lambda: run("rustc", "--version"))
    if mac:
        check("Fish plugins", fish)
        check("Zsh aliases", lambda: run("zsh", "-lic", "alias .."))
        check("Git identity and SSH signing key", signing)
        check("GitHub SSH read access", github_ssh)
        check("skills lock", lambda: run("skl", "lock", "check"))
    if HOME / ".config/nvim" in files:
        check("Neovim startup and lazy.nvim", nvim)
    if HOME / ".config/tmux/tmux.conf" in files:
        check("tmux configuration syntax", tmux)
    if HOME / ".config/rex/init.lua" in files:
        check("Rex configuration", lambda: run(shutil.which("rex") or REX, "config", "check"))
    for name in ("zed/settings.json", "karabiner/karabiner.json"):
        path = HOME / ".config" / name
        if path in files:
            check(name, lambda: settings(path, comments=name.startswith("zed/")))
    if shutil.which("codex"):
        check("Codex MCP configuration", lambda: run("codex", "mcp", "list", "--json"))
    for name in ("codex", "claude"):
        if shutil.which(name):
            check(name + " CLI", lambda: run(name, "--version"))
        else:
            print("SKIP", name, "not installed")
    if os.path.exists(HOME / ".config/gh/hosts.yml") or os.getenv("GH_TOKEN") or os.getenv("GITHUB_TOKEN"):
        check("GitHub authentication", lambda: run("gh", "auth", "status"))
    else:
        print("SKIP GitHub authentication (no local account detected)")
    if shutil.which("op") and os.path.exists(HOME / ".config/op"):
        check("1Password account registration", lambda: require(
            json.loads(run("op", "account", "list", "--format=json")), "no registered account"))
    else:
        print("SKIP 1Password account registration")
    if os.path.exists(HOME / ".aws/credentials") or os.getenv("AWS_PROFILE") or os.getenv("AWS_ACCESS_KEY_ID"):
        check("AWS identity", lambda: run("aws", "sts", "get-caller-identity",
                                         env={"AWS_EC2_METADATA_DISABLED": "true"}))
    else:
        print("SKIP AWS identity (no credentials or profile selected)")
    check("unchanged managed paths", lambda: require(snapshot(files) == before, "metadata changed"))
    check("unchanged dotfiles Git status", lambda: require(repo_status() == initial, "status changed"))
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] == ["--after-audit"]))
