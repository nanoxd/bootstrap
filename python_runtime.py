"""Provision the development interpreter without changing the OS interpreter."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import mise_tools

VERSION = "3.15"
HOME = Path.home()
MAC = sys.platform == "darwin"
BIN = HOME / (".local/bin" if MAC else ".local/share/bootstrap/python/bin")
MISE_BIN = HOME / ".local/share/bootstrap/mise-python/bin"
MARK = "# bootstrap: uv Python"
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
                       env=dict(HOME=str(root), PATH=os.environ["PATH"], MISE_CONFIG_DIR=str(root),
                                MISE_SYSTEM_CONFIG_DIR=str(root / "system"), MISE_OFFLINE="1"))
        updated = staged.read_text()
    if file.is_symlink() or (file.read_text() if file.exists() else "") != original:
        raise ValueError(f"Concurrent change in {file}")
    if original != updated:
        file.write_text(updated)


def integrate(file, snippet, first=False, previous=()):
    if file.is_symlink():
        raise ValueError(f"Manage {file} in its source checkout")
    old = file.read_text() if file.exists() else ""
    if snippet in old:
        return
    for earlier in previous:
        if MARK + "\n" + earlier in old:
            file.write_text(old.replace(MARK + "\n" + earlier, MARK + "\n" + snippet, 1))
            return
    if MARK in old:
        raise ValueError(f"Review modified Python setup in {file}")
    file.parent.mkdir(parents=True, exist_ok=True)
    block = MARK + "\n" + snippet + "\n"
    file.write_text(block + old if first else old + ("\n" if old else "") + block)


def link_mise():
    # Omarchy puts mise shims on the SSH command PATH even without shell startup.
    env = dict(os.environ, MISE_OFFLINE="1")
    root = Path(env.get("MISE_DATA_DIR") or HOME / ".local/share/mise")
    link = root / "installs/python/bootstrap-uv"
    configured = json.loads(subprocess.check_output(
        ["mise", "ls", "--global", "--json", "python"], cwd=HOME, env=env, text=True))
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
    subprocess.run(["uv", "python", "install", "--default", "--upgrade", VERSION],
                   env=env, check=True)
    if MAC:
        zprofile(ZSH_PATH)
    else:
        link_mise()
        integrate(HOME / ".bashrc", LINUX_PATH, first=True, previous=(MISE_LINUX,))
        integrate(HOME / ".config/uwsm/env.d/91-bootstrap-python", LINUX_PATH, previous=(MISE_LINUX,))


def use_mise():
    # Omarchy already requires mise for bare SSH. Keep its selected interpreter
    # in recovery after migration rather than creating two competing globals.
    return os.getenv("BOOTSTRAP_BACKEND") != "native" or (not MAC and MISE_BIN.is_dir())


def install():
    if not use_mise():
        install_native()
        return
    rows = json.loads(subprocess.check_output(
        ["mise", "ls", "--global", "--json", "python"], cwd=HOME,
        env=dict(os.environ, MISE_OFFLINE="1")))
    if len(rows) == 1 and rows[0].get("requested_version") == "bootstrap-uv":
        link = Path(rows[0]["install_path"])
        if MAC or not link.is_symlink() or link.resolve() != BIN.parent.resolve():
            raise ValueError("Unexpected bootstrap-uv link. Review mise ls --global python.")
        subprocess.run(["mise", "use", "-g", "python@" + VERSION], cwd=HOME, check=True)
    elif rows and any(not (r["version"] == VERSION or r["version"].startswith(VERSION + ".")) for r in rows):
        raise ValueError("Existing mise Python selection. Review mise ls --global python first.")
    mise_tools.install("python", preview=False, directory=MISE_BIN)
    if MAC:
        zprofile(MISE_ZSH)
    else:
        integrate(HOME / ".bashrc", MISE_LINUX, first=True, previous=(LINUX_PATH,))
        integrate(HOME / ".config/uwsm/env.d/91-bootstrap-python", MISE_LINUX, previous=(LINUX_PATH,))


def audit():
    # Start below user tools so a caller's virtualenv cannot mask broken login setup.
    env = dict(os.environ, MISE_OFFLINE="1", MISE_INSTALL_MISSING_TOOLS="0", PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin")
    env.pop("VIRTUAL_ENV", None)
    shells = ["/bin/zsh"] if MAC else ["/bin/bash"]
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
        dirs = subprocess.check_output(["/bin/zsh", "-lc", 'printf "\\n%s" "$PATH"'], cwd=HOME,
                                       env=env, text=True, timeout=30).splitlines()[-1].split(":")
        if str(brew) not in dirs or ("/usr/bin" in dirs and dirs.index("/usr/bin") < dirs.index(str(brew))):
            raise ValueError("/bin/zsh -lc puts /usr/bin ahead of /opt/homebrew/bin")
        print("/bin/zsh -lc PATH", str(brew), "precedes /usr/bin")
    for label, command, environment in checks:
        for name in ("python3", "python"):
            output = subprocess.check_output([*command, f"{name} -I -S -c '{probe}'"],
                                             cwd=HOME, env=environment, text=True, timeout=30)
            if not output.strip():
                raise ValueError(f"No Python version from {label}")
            line = output.strip().splitlines()[-1]
            print(label, line)
            path, version = line.rsplit(" ", 1)
            expected = BIN / name
            if MISE_BIN.is_dir() and use_mise():
                expected = Path(subprocess.check_output(["mise", "which", name], cwd=HOME,
                                env=dict(os.environ, MISE_OFFLINE="1", MISE_INSTALL_MISSING_TOOLS="0"),
                                text=True, timeout=15).strip())
            if not version.startswith(VERSION + ".") or not expected.samefile(path):
                raise ValueError(f"Expected {expected} ({VERSION})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "audit"])
    try:
        if parser.parse_args().action == "install":
            install()
        audit()
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
