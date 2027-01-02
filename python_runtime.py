"""Provision the development interpreter without changing the OS interpreter."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from mise_env import isolated

import mise_shims
import mise_tools

VERSION = "3.15"
# Tome compares exact versions between hosts, so every machine gets this patch release.
PIN = json.loads(mise_tools.DECLARATIONS["python"]["python"].decode().split(" = ", 1)[1])
HOME = Path.home()
MAC = sys.platform == "darwin"
BIN = HOME / (".local/bin" if MAC else ".local/share/bootstrap/python/bin")
MISE_BIN = HOME / ".local/share/bootstrap/mise-python/bin"
# Linux hosts that keep uv's Python get launchers for the other tools here.
TOOL_BIN = HOME / ".local/share/bootstrap/launchers/bin"
LAUNCHED = ("node", "npm", "npx", "just")
MARK = "# bootstrap: uv Python"
TOOL_MARK = "# bootstrap: mise tool launchers"
LINUX_PATH = '''case ":$PATH:" in
    *":$HOME/.local/share/bootstrap/python/bin:"*) ;;
    *) export PATH="$HOME/.local/share/bootstrap/python/bin:$PATH" ;;
esac'''
# macOS path_helper (from /etc/zprofile) moves /usr/bin ahead of Homebrew in login
# shells, so `zsh -lc`, which Codex uses, got Apple's python3, git and bash.
ZSH_PATH = '''typeset -U path PATH
path=(
  "$HOME/.local/bin"(N-/)
  "${HOMEBREW_PREFIX:-/opt/homebrew}"/bin(N-/)
  "${HOMEBREW_PREFIX:-/opt/homebrew}"/sbin(N-/)
  $path
)'''
# Earlier blocks that integrate() upgrades in place.
ZSH_PATH_PREVIOUS = ('''if [[ -x "$HOME/.local/bin/python3" && "$(command -v python3)" == /usr/bin/python3 ]]; then
  path=("$HOME/.local/bin" "${(@)path:#$HOME/.local/bin}")
fi''',)


MISE_ZSH = ZSH_PATH.replace("path=(\n", 'path=(\n  "$HOME/.local/share/bootstrap/mise-python/bin"(N-/)\n')
MISE_LINUX = LINUX_PATH.replace("bootstrap/python", "bootstrap/mise-python")
TOOL_LINUX = LINUX_PATH.replace("bootstrap/python", "bootstrap/launchers")
# path_helper runs from /etc/profile too. POSIX syntax, because sh reads ~/.profile.
MISE_BASH = '''for _bootstrap_dir in "${HOMEBREW_PREFIX:-/opt/homebrew}/sbin" "${HOMEBREW_PREFIX:-/opt/homebrew}/bin" \\
  "$HOME/.local/bin" "$HOME/.local/share/bootstrap/mise-python/bin"; do
  [ -d "$_bootstrap_dir" ] && PATH="$_bootstrap_dir:$PATH"
done
unset _bootstrap_dir
export PATH'''
BASH_PATH = MISE_BASH.replace(' "$HOME/.local/share/bootstrap/mise-python/bin"', "")


def ssh_zsh(block):
    """sshd starts `zsh -c` with only the system directories, and that reads just ~/.zshenv.

    Other scripts read it too, so leave the PATH alone outside SSH or once it is set.
    The mise shims come last, for tools without a command in ~/.local/bin."""
    body = block.replace("  $path\n", '  $path\n  "$HOME/.local/share/mise/shims"(N-/)\n')
    return ('if [[ -n "${SSH_CONNECTION-}" && ":$PATH:" != *":$HOME/.local/bin:"* ]]; then\n'
            + "".join(f"  {line}\n" for line in body.splitlines()) + "fi")


SSH_ZSH, MISE_SSH_ZSH = ssh_zsh(ZSH_PATH), ssh_zsh(MISE_ZSH)


def zprofile(snippet):
    file = HOME / ".zprofile"
    if file.is_symlink():
        raise ValueError(f"Manage {file} in its source checkout")
    old = file.read_text() if file.exists() else ""
    original = old
    # Stage the edit so we can reject damaged markers and keep the old
    # block in its original position when adopting a pre-mise profile.
    start, end = "# >>> mise:bootstrap-python >>>", "# <<< mise:bootstrap-python <<<"
    if MARK in old:
        for previous in (MISE_ZSH, ZSH_PATH, *ZSH_PATH_PREVIOUS):
            legacy = MARK + "\n" + previous
            if (legacy + "\n") in (old + "\n"):
                old = old.replace(legacy, start + "\n" + previous + "\n" + end, 1)
                break
    body = old.partition(start)[2].partition("\n")[2].partition("\n" + end)[0]
    if MARK in old or ("mise:bootstrap-python" in old and
                       (old.count("mise:bootstrap-python") != 2 or end not in old
                        or body not in (MISE_ZSH, ZSH_PATH))):
        raise ValueError(f"Review modified Python setup in {file}")
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        staged = root / ".zprofile"
        staged.write_text(old)
        (root / "config.toml").write_text(
            '[dotfiles]\n"~/.zprofile/bootstrap-python" = { block = ' + json.dumps(snippet) + ' }\n')
        subprocess.run(["mise", "dot", "apply"], cwd="/", check=True,
                       env=isolated(root, HOME=str(root), MISE_SYSTEM_CONFIG_DIR=str(root / "system"),
                                    MISE_OFFLINE="1"))
        updated = staged.read_text()
    if file.is_symlink() or (file.read_text() if file.exists() else "") != original:
        raise ValueError(f"Concurrent change in {file}")
    if original != updated:
        file.write_text(updated)


def integrate(file, snippet, first=False, previous=(), mark=MARK):
    if file.is_symlink():
        raise ValueError(f"Manage {file} in its source checkout")
    old = file.read_text() if file.exists() else ""
    if snippet in old:
        return
    for earlier in previous:
        if mark + "\n" + earlier in old:
            file.write_text(old.replace(mark + "\n" + earlier, mark + "\n" + snippet, 1))
            return
    if mark in old:
        raise ValueError(f"Review modified bootstrap setup in {file}")
    file.parent.mkdir(parents=True, exist_ok=True)
    block = mark + "\n" + snippet + "\n"
    file.write_text(block + old if first else old + ("\n" if old else "") + block)


def login_bash(snippet):
    # Login Bash reads only the first of these. Creating an earlier one would hide the rest.
    names = (".bash_profile", ".bash_login", ".profile")
    file = next((HOME / name for name in names if os.path.lexists(HOME / name)), HOME / names[0])
    previous = MISE_BASH if snippet == BASH_PATH else BASH_PATH
    # Appended, so a PATH line earlier in the file cannot undo it.
    integrate(file, snippet, previous=(previous,))


def zshenv(snippet):
    previous = MISE_SSH_ZSH if snippet == SSH_ZSH else SSH_ZSH
    integrate(HOME / ".zshenv", snippet, previous=(previous,))


def link_mise():
    # Omarchy puts mise shims on the SSH command PATH even without shell startup.
    env = dict(os.environ, MISE_OFFLINE="1")
    root = Path(env.get("MISE_DATA_DIR") or HOME / ".local/share/mise")
    link = root / "installs/python/bootstrap-uv"
    configured = mise_tools.global_tools().get("python", [])
    if configured and [item.get("requested_version") for item in configured] != ["bootstrap-uv"]:
        raise ValueError("Existing mise Python selection. Review mise ls --global python first.")
    if link.is_symlink() or link.exists():
        if not link.is_symlink() or link.resolve() != BIN.parent.resolve():
            raise ValueError(f"Refusing to replace {link}")
    else:
        subprocess.run(["mise", "link", "python@bootstrap-uv", str(BIN.parent)],
                       cwd=HOME, env=env, check=True)
    if not configured:
        subprocess.run(["mise", "use", "-g", "python@bootstrap-uv"], cwd=HOME, env=env, check=True)
    subprocess.run(["mise", "reshim"], cwd=HOME, env=env, check=True)


def install_native():
    env = dict(os.environ, UV_PYTHON_BIN_DIR=str(BIN), PATH=f"{BIN}:{os.environ['PATH']}")
    subprocess.run(["uv", "python", "install", "--default", PIN],
                   env=env, check=True)
    if MAC:
        zprofile(ZSH_PATH)
        login_bash(BASH_PATH)
        zshenv(SSH_ZSH)
    else:
        link_mise()
        integrate(HOME / ".bashrc", LINUX_PATH, first=True, previous=(MISE_LINUX,))
        integrate(HOME / ".config/uwsm/env.d/91-bootstrap-python", LINUX_PATH, previous=(MISE_LINUX,))


def use_mise():
    # Omarchy already requires mise for bare SSH. Keep its selected interpreter
    # in recovery after migration rather than creating two competing globals.
    return os.getenv("BOOTSTRAP_BACKEND") != "native" or (not MAC and MISE_BIN.is_dir())


def launchers(just):
    data = mise_shims.data_dir(HOME)
    mise_shims.ensure_shims(HOME, data, mise_tools.tool_commands("python"), MISE_BIN)
    node = [name for name in ("node", "npm", "npx") if os.access(data / "shims" / name, os.X_OK)]
    mise_shims.ensure_shims(HOME, data, node, MISE_BIN)
    if just:
        # Fish puts mise's own shims ahead of ~/.local/bin, but not ahead of this directory.
        mise_shims.ensure_shims(HOME, data, ["just"], MISE_BIN)
        if MAC:
            mise_shims.ensure_shims(HOME, data, ["just"])


def tool_launchers():
    """Start node and just from a moved HOME on Linux without replacing uv's Python."""
    selected = mise_tools.global_tools()
    names = []
    for tool, commands in (("node", ("node", "npm", "npx")), ("just", ("just",))):
        rows = selected.get(mise_tools.selections(selected, [tool]).get(tool))
        if rows and all(row.get("installed") for row in rows):
            names.extend(commands)
    if not names:
        return
    mise_shims.ensure_shims(HOME, mise_shims.data_dir(HOME), names, TOOL_BIN)
    # Before Omarchy's own line, which keeps earlier entries ahead of mise's shims.
    integrate(HOME / ".bashrc", TOOL_LINUX, first=True, mark=TOOL_MARK)
    integrate(HOME / ".config/uwsm/env.d/92-bootstrap-launchers", TOOL_LINUX, mark=TOOL_MARK)


def install(selected=None):
    if not use_mise():
        install_native()
        return
    if selected is None:
        selected = mise_tools.global_tools()
    key = mise_tools.selections(selected, ["python"]).get("python")
    rows = selected.get(key, [])
    if len(rows) == 1 and rows[0].get("requested_version") == "bootstrap-uv":
        link = Path(rows[0]["install_path"])
        if MAC or not link.is_symlink() or link.resolve() != BIN.parent.resolve():
            raise ValueError("Unexpected bootstrap-uv link. Review mise ls --global python.")
        subprocess.run(["mise", "use", "-g", "python@" + PIN], cwd=HOME, check=True)
        selected = mise_tools.global_tools()
    elif rows and any(not (r["version"] == VERSION or r["version"].startswith(VERSION + ".")) for r in rows):
        raise ValueError("Existing mise Python selection. Review mise ls --global python first.")
    mise_tools.install_groups(("python",), False, selected, directory=MISE_BIN)
    just = selected.get(mise_tools.selections(selected, ["just"]).get("just"))
    launchers(bool(just) and all(row.get("installed") for row in just))
    if MAC:
        zprofile(MISE_ZSH)
        login_bash(MISE_BASH)
        zshenv(MISE_SSH_ZSH)
    else:
        integrate(HOME / ".bashrc", MISE_LINUX, first=True, previous=(LINUX_PATH,))
        integrate(HOME / ".config/uwsm/env.d/91-bootstrap-python", MISE_LINUX, previous=(LINUX_PATH,))


def audit_moved_home(directory, names, fix):
    # Beneath the real home, mise sees ~/.config/mise as an untrusted project config.
    with tempfile.TemporaryDirectory() as moved:
        env = dict(os.environ, HOME=moved)
        for name in names:
            command = directory / name
            if name in LAUNCHED and not os.path.lexists(command):
                continue
            result = subprocess.run([str(command), "--version"], cwd=HOME, env=env, timeout=30,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            if result.returncode:
                raise ValueError(f"{command} fails when HOME moves. Run make {fix}.\n{result.stderr}")
    print("Launchers start when HOME moves")


def audit_login_order(shell, env, brew):
    dirs = subprocess.check_output([shell, "-lc", 'printf "\\n%s" "$PATH"'], cwd=HOME,
                                   env=env, text=True, timeout=30).splitlines()[-1].split(":")
    if str(brew) not in dirs or ("/usr/bin" in dirs and dirs.index("/usr/bin") < dirs.index(str(brew))):
        raise ValueError(f"{shell} -lc puts /usr/bin ahead of {brew}. Run make python.")
    print(shell, "-lc PATH", str(brew), "precedes /usr/bin")


def found(command, env, names):
    probe = "".join(f'printf "\\n%s" "{name}=$(command -v {name})"; ' for name in names)
    lines = subprocess.check_output([*command, probe], cwd=HOME, env=env, text=True,
                                    timeout=30).splitlines()[-len(names):]
    return dict(line.split("=", 1) for line in lines)


def audit_login_agreement(env, names=("just", "skl", "tuist")):
    """Agents start commands with either shell or over SSH, so all must find the same copy."""
    zsh = found(["/bin/zsh", "-lc"], env, names)
    remote = dict(env, PATH="/usr/bin:/bin:/usr/sbin:/sbin", SSH_CONNECTION="192.0.2.1 1 192.0.2.2 22")
    others = {"Login shells": ("bash", found(["/bin/bash", "-lc"], env, names)),
              "Login Zsh and Zsh over SSH": ("SSH", found(["/bin/zsh", "-c"], remote, names))}
    for label, (shell, tools) in others.items():
        for name in names:
            if zsh[name] != tools[name]:
                raise ValueError(f"{label} disagree on {name}: zsh finds {zsh[name] or 'nothing'}, "
                                 f"{shell} finds {tools[name] or 'nothing'}. Run make python.")
    print("Login Zsh, login Bash and Zsh over SSH agree on", ", ".join(names))


def audit():
    # Start below user tools so a caller's virtualenv cannot mask broken login setup.
    env = dict(os.environ, MISE_OFFLINE="1", MISE_INSTALL_MISSING_TOOLS="0", PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin")
    env.pop("VIRTUAL_ENV", None)
    shells = ["/bin/zsh", "/bin/bash"] if MAC else ["/bin/bash"]
    if MAC and shutil.which("fish"):
        shells.append(shutil.which("fish"))
    probe = "import sys; print(sys.executable, sys.version.split()[0])"
    checks = [(shell, [shell, "-lc"], env) for shell in shells]
    if not MAC:
        # Exercise the shims directly, without sourcing .bashrc or inheriting PATH.
        shims = HOME / ".local/share/mise/shims"
        checks.append(("Omarchy SSH PATH", ["/bin/bash", "--norc", "-c"],
                       dict(env, PATH=f"{shims}:/usr/bin:/bin", MISE_OFFLINE="1")))
    brew = Path("/opt/homebrew/bin")
    if MAC and brew.is_dir():
        for shell in ("/bin/zsh", "/bin/bash"):
            audit_login_order(shell, env, brew)
    if MAC:
        audit_login_agreement(env)
    for name in ("python3", "python"):
        expected = BIN / name
        if MISE_BIN.is_dir() and use_mise():
            expected = mise_tools.tool_binary("mise", name)
            if not expected:
                raise ValueError(f"Missing mise interpreter for {name}")
        for label, command, environment in checks:
            output = subprocess.check_output([*command, f"{name} -I -S -c '{probe}'"],
                                             cwd=HOME, env=environment, text=True, timeout=30)
            if not output.strip():
                raise ValueError(f"No Python version from {label}")
            line = output.strip().splitlines()[-1]
            print(label, line)
            path, version = line.rsplit(" ", 1)
            if version != PIN or not expected.samefile(path):
                raise ValueError(f"Expected {expected} ({PIN}), found {path} ({version}). Run make python.")
    if MISE_BIN.is_dir() and use_mise():
        audit_moved_home(MISE_BIN, (*mise_tools.tool_commands("python"), *LAUNCHED), "python")
    if not MAC and TOOL_BIN.is_dir():
        names = [name for name in LAUNCHED if os.path.lexists(TOOL_BIN / name)]
        for name, path in found(["/bin/bash", "-lc"], env, names).items():
            if path != str(TOOL_BIN / name):
                raise ValueError(f"Login Bash finds {path or 'no ' + name}, not {TOOL_BIN / name}. Run make apply.")
        audit_moved_home(TOOL_BIN, names, "apply")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "audit"])
    try:
        if parser.parse_args().action == "install":
            install()
        audit()
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
