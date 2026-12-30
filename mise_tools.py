"""Install bootstrap defaults only for tools without a global selection."""
import argparse
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile

from mise_shims import ensure_shims

CONFIG = Path(__file__).resolve().parent / "provisioning/tools"


def profile_defaults(group):
    # One literal assignment per line lets us omit user-pinned tools on Python 3.9.
    header, *rows = (CONFIG / f"config.{group}.toml").read_text().splitlines()
    if header != "[tools]" or not rows:
        raise ValueError(f"Invalid tool profile: {group}")
    defaults = {}
    for row in rows:
        match = re.fullmatch(r'("[a-zA-Z0-9@:/_-]+"|[a-z0-9-]+) = "[a-zA-Z0-9.-]+"', row)
        if not match or match[1].strip('"') in defaults:
            raise ValueError(f"Invalid or duplicate entry in {group}: {row}")
        defaults[match[1].strip('"')] = f"[tools]\n{row}\n".encode()
    return defaults


SHARED = ("portable", "gh", "ripgrep")
MAC = (*SHARED, "macos", "shell", "tmux", "xcodes", "go", "skl", "cargo")
BASE = ("node", "bun", "opencode")
SERVER = (*MAC, *BASE, "arbitre", "yt-dlp")
WORKSTATION = ("java", "go", "tmux")
MODULES = {
    "developer": (*MAC, "node", "yt-dlp"), "cargo": ("cargo",),
    "server": SERVER,
    "personal": (*SERVER, "tuist", "amp", "personal"),
    "omarchy-worker": (*SHARED, *BASE),
    "omarchy-workstation": (*SHARED, *BASE, *WORKSTATION),
    "worker": ("node",), "workstation": ("node", *WORKSTATION),
    "rust": ("cargo-whatfeatures", "proximity-sort"),
    **{name: (name,) for name in ("portable", "opencode", "xcodes", "python", "codex", "claude",
                                   "arbitre", "yt-dlp", "bun", "mas", "skl")},
}
DECLARATIONS = {name: profile_defaults(name) for name in set().union(*MODULES.values())}
TOOLS = {profile: {tool: row for name in modules for tool, row in DECLARATIONS[name].items()}
         for profile, modules in MODULES.items()}
RUST = tuple(TOOLS["rust"])
FORMULAE = json.loads((CONFIG / "homebrew.json").read_text())
MAC_DEVELOPER = {FORMULAE.get(tool, tool): tool for name in MAC for tool in DECLARATIONS[name]}
PERSONAL_FORMULAE = {"ampcode/tap/ampcode": "amp", **{t: t for t in DECLARATIONS["personal"]}}


def executable(tool):
    if tool == "aqua:neovim/neovim":
        return "nvim"
    if tool == "npm:@sentry/cli":
        return "sentry"
    if tool == "npm:@playwright/cli":
        return "playwright-cli"
    if tool == "pipx:httpie":
        return "http"
    if tool == "github:MobileNativeFoundation/XCLogParser":
        return "xclogparser"
    if tool.startswith("pipx:"):
        return tool.removeprefix("pipx:")
    if tool == "conda:aria2":
        return "aria2c"
    if tool.startswith("conda:"):
        return tool.removeprefix("conda:")
    if tool == "cargo:forgejo-cli":
        return "fj"
    if tool == "tealdeer":
        return "tldr"
    if tool == "awscli":
        return "aws"
    if tool == "cargo:cargo-update":
        return "cargo-install-update"
    if tool == "ripgrep":
        return "rg"
    return tool.rsplit("/", 1)[-1].removeprefix("cargo:").removeprefix("npm:")


def install(profile, preview, directory=None):
    home = Path.home()
    base = Path(os.getenv("XDG_CONFIG_HOME") or home / ".config")
    config = Path(os.getenv("MISE_CONFIG_DIR") or base / "mise") / "conf.d"
    defaults = {}
    missing = []
    # Querying an uninstalled plugin by name (e.g. eza) fails on a fresh host.
    selected = json.loads(subprocess.check_output(
        ["mise", "ls", "--global", "--json"], cwd=home,
        env=dict(os.environ, MISE_OFFLINE="1")))
    for tool in TOOLS[profile]:
        rows = selected.get(tool) or selected.get(FORMULAE.get(tool, tool)) or selected.get(executable(tool))
        if rows:
            if not all(row["installed"] for row in rows):
                missing.append(tool)
            continue
        name = executable(tool)
        target = config / ("mas.toml" if name == "mas" else f"bootstrap-{name}.toml")
        if target.exists() or target.is_symlink():
            raise ValueError(f"Refusing to replace {target}")
        content = TOOLS[profile][tool]
        defaults[name] = (target, content)

    if missing:
        subprocess.run(["mise", "install", *(["--dry-run"] if preview else []), *missing],
                       cwd=home, check=True)
    if defaults:
        # Limit bootstrap to the missing tools, without loading other user hooks.
        env = dict(os.environ, MISE_CONFIG_DIR=str(CONFIG), MISE_SYSTEM_CONFIG_DIR="/dev/null",
                   MISE_AUTO_ENV="false", MISE_ENV=",".join(MODULES[profile]))
        for key in ("MISE_GLOBAL_CONFIG_FILE", "MISE_CONFIG_FILE"):
            env.pop(key, None)
        command = ["mise", "bootstrap", "--only", "tools", "--dry-run" if preview else "--yes"]
        if os.getenv("BOOTSTRAP_BACKEND") == "native":
            # Omarchy already requires mise, even without bootstrap support.
            command = ["mise", "install", *(["--dry-run"] if preview else [])]
        with tempfile.TemporaryDirectory() as scratch:
            # On fresh hosts let mise compose the checked-in environments.
            # For partial installs isolate just the missing declarations.
            if len(defaults) != len(TOOLS[profile]):
                env["MISE_CONFIG_DIR"] = scratch
                env.pop("MISE_ENV")
                rows = [data.split(b"\n", 1)[1] for _, data in defaults.values()]
                (Path(scratch) / "config.toml").write_bytes(b"[tools]\n" + b"".join(rows))
            pipx = [executable(t) for t in TOOLS[profile] if t.startswith("pipx:") and executable(t) in defaults]
            if pipx:
                # Avoid CLT Python 3.9 and its LibreSSL build on a clean Mac.
                env.setdefault("UV_PYTHON_PREFERENCE", "only-managed")
                # mise checks uv's release-age support via its own tool selection.
                # A PATH entry alone cannot resolve that check in isolated configs.
                for row in selected.get("uv", []):
                    if row.get("installed") and row.get("active") and re.fullmatch(
                            r"\d+\.\d+\.\d+", row.get("version", "")):
                        env["MISE_UV_VERSION"] = row["version"]
                        break
            # Isolated bootstrap cannot see the user's selected runtimes. New
            # runtimes in this batch are ordered by mise itself.
            dependencies = [(cmd, "uv") for cmd in pipx] + [("playwright-cli", "node"), ("amp", "node"), ("sentry", "node")]
            for runtime in sorted({dep for cmd, dep in dependencies if cmd in defaults}):
                if runtime in defaults:
                    continue
                binary = subprocess.check_output(["mise", "which", runtime], cwd=home, text=True,
                                                 env=dict(os.environ, MISE_OFFLINE="1")).strip()
                env["PATH"] = str(Path(binary).parent) + os.pathsep + env["PATH"]
            subprocess.run(command, cwd="/", env=env, check=True)
        if not preview:
            config.mkdir(parents=True, exist_ok=True)
            for target, content in defaults.values():
                with target.open("xb") as stream:
                    stream.write(content)

    if not preview:
        share = Path(os.getenv("XDG_DATA_HOME") or home / ".local/share")
        data = Path(os.getenv("MISE_DATA_DIR") or share / "mise")
        ensure_shims(home, data, commands(TOOLS[profile]), directory)


COMPANIONS = {"npm:@sentry/cli": ("sentry-cli",),
              "age": ("age-keygen", "age-inspect", "age-plugin-batchpass", "age-plugin-pq", "age-plugin-tag", "age-plugin-tagpq"),
              "npm:xcodebuildmcp": ("xcodebuildmcp-doctor",),
              "conda:gifsicle": ("gifdiff",),
              "node": ("npm", "npx"),
              "cargo:cargo-update": ("cargo-install-update-config",),
              "pipx:httpie": ("https", "httpie"), "bun": ("bunx",), "cmake": ("ccmake", "cpack", "ctest"),
              "awscli": ("aws_completer",), "go": ("gofmt",), "uv": ("uvx",),
              "pipx:fonttools": ("ttx", "pyftmerge", "pyftsubset"),
              "pipx:esptool": ("espefuse", "espsecure", "esp_rfc2217_server", "esptool.py", "espefuse.py", "espsecure.py", "esp_rfc2217_server.py"),
              "python": ("python3",)}


def commands(tools):
    return [cmd for tool in tools for cmd in (executable(tool), *COMPANIONS.get(tool, ()))]


def audit(profile):
    for command in commands(TOOLS[profile]):
        path = subprocess.check_output(["mise", "which", command], cwd=Path.home(), text=True,
                                       env=dict(os.environ, MISE_OFFLINE="1", MISE_INSTALL_MISSING_TOOLS="0")).strip()
        if not Path(path).is_file() or not os.access(path, os.X_OK):
            raise ValueError(f"Missing executable for {command}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=TOOLS)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--audit", action="store_true")
    args = parser.parse_args()
    try:
        if args.audit:
            audit(args.profile)
        else:
            install(args.profile, args.dry_run)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
