"""Expose selected mise commands to noninteractive login shells."""
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

# Test fixtures move HOME and still start these commands. A plain link to the
# mise shim fails there: beneath the real home mise treats ~/.config/mise as an
# untrusted project config, and elsewhere it finds no tools at all.
LAUNCHERS = frozenset(("python", "python3", "pip", "pip3", "just",
                       "node", "npm", "npx"))
MARK = "# bootstrap: mise launcher"
LOCATIONS = ("MISE_CONFIG_DIR", "MISE_DATA_DIR", "MISE_STATE_DIR", "MISE_CACHE_DIR",
             "MISE_GLOBAL_CONFIG_FILE", "MISE_SYSTEM_CONFIG_DIR",
             "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME")


def data_dir(home):
    share = Path(os.getenv("XDG_DATA_HOME") or home / ".local/share")
    return Path(os.getenv("MISE_DATA_DIR") or share / "mise")


def launcher(home, shim):
    settings = {"HOME": home, **{key: os.environ[key] for key in LOCATIONS if os.getenv(key)}}
    exports = " ".join(f"{key}={shlex.quote(str(value))}" for key, value in settings.items())
    # The shim is a link to mise. Keep its target for when the shim is missing.
    return f"""#!/bin/sh
{MARK}
_bootstrap_home={shlex.quote(str(home))}
_bootstrap_data={shlex.quote(str(shim.parent.parent))}
_bootstrap_shim={shlex.quote(str(shim))}
# With only the data folder moved, the shim would install the tool there and mark
# the owner's copy unfinished meanwhile. A reshim in that window drops its shims.
if [ "${{HOME-}}" = "$_bootstrap_home" ] && [ -x "$_bootstrap_shim" ] &&
  [ "${{MISE_DATA_DIR:-${{XDG_DATA_HOME:-$_bootstrap_home/.local/share}}/mise}}" = "$_bootstrap_data" ]; then
  exec "$_bootstrap_shim" "$@"
fi
# HOME or the data folder moved, or the shim is missing. Look up the version
# selected here with the owner's mise state, then start it with the caller's
# environment so nested mise calls stay isolated.
_bootstrap_mise=$(/usr/bin/readlink "$_bootstrap_shim")
[ -x "$_bootstrap_mise" ] || _bootstrap_mise={shlex.quote(os.readlink(shim))}
_bootstrap_binary=$(
  unset {" ".join(LOCATIONS)}
  export {exports}
  export MISE_OFFLINE=1 MISE_INSTALL_MISSING_TOOLS=0
  exec "$_bootstrap_mise" which {shlex.quote(shim.name)} </dev/null
) || {{
  _bootstrap_status=$?
  echo "bootstrap: mise found no {shim.name} to start for $PWD. Its error is above." >&2
  exit "$_bootstrap_status"
}}
exec "$_bootstrap_binary" "$@"
"""


def write_launcher(link, text):
    # Replace in one step. Other processes may be starting this command now.
    with tempfile.NamedTemporaryFile("w", dir=link.parent, prefix=f".{link.name}.", delete=False) as file:
        file.write(text)
    os.chmod(file.name, 0o755)
    os.replace(file.name, link)


def is_launcher(link):
    if link.is_symlink() or not link.is_file():
        return False
    with link.open("rb") as file:
        return file.read(256).startswith(f"#!/bin/sh\n{MARK}\n".encode())


def ensure_shims(home, data, tools, directory=None):
    if any(not os.access(data / "shims" / name, os.X_OK) for name in tools):
        subprocess.run(["mise", "reshim"], cwd=home, check=True)
    if directory is not None or sys.platform == "darwin":
        # Noninteractive login zsh and Fleet use ~/.local/bin without mise activation.
        directory = directory or home / ".local/bin"
        directory.mkdir(parents=True, exist_ok=True)
        pending = []
        for name in tools:
            link = directory / name
            shim = data / "shims" / name
            if not os.access(shim, os.X_OK):
                raise ValueError(f"Missing {shim}")
            linked = link.is_symlink() and link.readlink() == shim
            if name in LAUNCHERS:
                text = launcher(home, shim)
                managed = linked or is_launcher(link)
                if managed and not linked and link.read_text() == text and os.access(link, os.X_OK):
                    continue
            else:
                text, managed = None, False
                if linked:
                    continue
                # Fleet pins Tuist with a direct symlink to the mise executable.
                if name == "tuist" and link.is_symlink() and link.exists() and link.samefile(shim):
                    continue
            if not managed and (link.exists() or link.is_symlink()):
                raise ValueError(f"Refusing to replace {link}")
            pending.append((link, shim, text))
        for link, shim, text in pending:
            if text is None:
                link.symlink_to(shim)
            else:
                write_launcher(link, text)
