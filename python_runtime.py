"""Provision the development interpreter without changing the OS interpreter."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

VERSION = "3.15"
HOME = Path.home()
MAC = sys.platform == "darwin"
BIN = HOME / (".local/bin" if MAC else ".local/share/bootstrap/python/bin")
MARK = "# bootstrap: uv Python"
LINUX_PATH = '''case ":$PATH:" in
    *":$HOME/.local/share/bootstrap/python/bin:"*) ;;
    *) export PATH="$HOME/.local/share/bootstrap/python/bin:$PATH" ;;
esac'''
ZSH_PATH = '''if [[ -x "$HOME/.local/bin/python3" && "$(command -v python3)" == /usr/bin/python3 ]]; then
  path=("$HOME/.local/bin" "${(@)path:#$HOME/.local/bin}")
fi'''


def integrate(file, snippet, first=False):
    if file.is_symlink():
        raise ValueError(f"Manage {file} in its source checkout")
    old = file.read_text() if file.exists() else ""
    if snippet in old:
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


def install():
    env = dict(os.environ, UV_PYTHON_BIN_DIR=str(BIN), PATH=f"{BIN}:{os.environ['PATH']}")
    subprocess.run(["uv", "python", "install", "--default", "--upgrade", VERSION],
                   env=env, check=True)
    if MAC:
        integrate(HOME / ".zprofile", ZSH_PATH)
    else:
        link_mise()
        integrate(HOME / ".bashrc", LINUX_PATH, first=True)
        integrate(HOME / ".config/uwsm/env.d/91-bootstrap-python", LINUX_PATH)


def audit():
    # Start below user tools so a caller's virtualenv cannot mask broken login setup.
    env = dict(os.environ, PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin")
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
    for label, command, environment in checks:
        for name in ("python3", "python"):
            output = subprocess.check_output([*command, f"{name} -I -S -c '{probe}'"],
                                             cwd=HOME, env=environment, text=True, timeout=30)
            if not output.strip():
                raise ValueError(f"No Python version from {label}")
            line = output.strip().splitlines()[-1]
            print(label, line)
            path, version = line.rsplit(" ", 1)
            if not version.startswith(VERSION + ".") or not (BIN / name).samefile(path):
                raise ValueError(f"Expected {BIN / name} ({VERSION})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "audit"])
    try:
        if parser.parse_args().action == "install":
            install()
        audit()
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
