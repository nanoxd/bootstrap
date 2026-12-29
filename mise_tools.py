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
RUST = ("cargo:cargo-whatfeatures", "cargo:proximity-sort")
SKL = "github:nanoxd/skl"


def profile_defaults(group):
    # One literal assignment per line lets us omit user-pinned tools on Python 3.9.
    header, *rows = (CONFIG / f"config.{group}.toml").read_text().splitlines()
    if header != "[tools]" or not rows:
        raise ValueError(f"Invalid tool profile: {group}")
    defaults = {}
    for row in rows:
        match = re.fullmatch(r'("[a-zA-Z0-9:/_-]+"|[a-z0-9-]+) = "[a-zA-Z0-9.-]+"', row)
        if not match or match[1].strip('"') in defaults:
            raise ValueError(f"Invalid or duplicate entry in {group}: {row}")
        defaults[match[1].strip('"')] = f"[tools]\n{row}\n".encode()
    return defaults


PORTABLE = profile_defaults("portable")
MAC_DEFAULTS = {**PORTABLE, **profile_defaults("macos"), **profile_defaults("shell")}
DEFAULTS = {**MAC_DEFAULTS, **profile_defaults("runtimes")}
FORMULAE = {"aqua:neovim/neovim": "neovim",
            "delta": "git-delta", "task": "go-task", "tree-sitter": "tree-sitter-cli",
            "pi": "pi-coding-agent", "github:pemistahl/grex": "grex", "github:hatoo/oha": "oha"}
MAC_DEVELOPER = {FORMULAE.get(tool, tool): tool for tool in MAC_DEFAULTS}
MAC_DEVELOPER.update({"go": "go", "nanoxd/skl/skl": SKL})
TOOLS = {
    "portable": PORTABLE,
    "developer": tuple(MAC_DEVELOPER.values()),
    "python": ("python",),
    "rust": RUST, "worker": ("node",), "workstation": ("node", "java", "go"),
    "arbitre": ("arbitre",), "bun": ("bun",), "mas": ("mas",), "skl": (SKL,),
}


def executable(tool):
    if tool == "aqua:neovim/neovim":
        return "nvim"
    if tool == "awscli":
        return "aws"
    if tool == "ripgrep":
        return "rg"
    return tool.rsplit("/", 1)[-1].removeprefix("cargo:")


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
        rows = selected.get(tool) or selected.get(FORMULAE.get(tool, executable(tool)))
        if rows:
            if not all(row["installed"] for row in rows):
                missing.append(tool)
            continue
        name = executable(tool)
        target = config / ("mas.toml" if name == "mas" else f"bootstrap-{name}.toml")
        if target.exists() or target.is_symlink():
            raise ValueError(f"Refusing to replace {target}")
        content = DEFAULTS.get(tool) or (CONFIG / f"config.{name}.toml").read_bytes()
        defaults[name] = (target, content)

    if missing:
        subprocess.run(["mise", "install", *(["--dry-run"] if preview else []), *missing],
                       cwd=home, check=True)
    if defaults:
        # Limit bootstrap to the missing tools, without loading other user hooks.
        env = dict(os.environ, MISE_CONFIG_DIR=str(CONFIG), MISE_SYSTEM_CONFIG_DIR="/dev/null",
                   MISE_AUTO_ENV="false", MISE_ENV=",".join(defaults))
        for key in ("MISE_GLOBAL_CONFIG_FILE", "MISE_CONFIG_FILE"):
            env.pop(key, None)
        command = ["mise", "bootstrap", "--only", "tools", "--dry-run" if preview else "--yes"]
        if os.getenv("BOOTSTRAP_BACKEND") == "native":
            # Omarchy already requires mise, even without bootstrap support.
            command = ["mise", "install", *(["--dry-run"] if preview else [])]
        with tempfile.TemporaryDirectory() as scratch:
            if profile in ("developer", "portable", "worker", "workstation", "python", "bun"):
                env["MISE_CONFIG_DIR"] = scratch
                env.pop("MISE_ENV")
                rows = [data.split(b"\n", 1)[1] for _, data in defaults.values()]
                (Path(scratch) / "config.toml").write_bytes(b"[tools]\n" + b"".join(rows))
            subprocess.run(command, cwd="/", env=env, check=True)
        if not preview:
            config.mkdir(parents=True, exist_ok=True)
            for target, content in defaults.values():
                with target.open("xb") as stream:
                    stream.write(content)

    if not preview:
        share = Path(os.getenv("XDG_DATA_HOME") or home / ".local/share")
        data = Path(os.getenv("MISE_DATA_DIR") or share / "mise")
        commands = [executable(tool) for tool in TOOLS[profile]]
        if profile == "bun":
            commands.append("bunx")
        if "cmake" in commands:
            commands.extend(("cpack", "ctest", "ccmake"))
        if "aws" in commands:
            commands.append("aws_completer")
        if "go" in commands:
            commands.append("gofmt")
        if "uv" in commands:
            commands.append("uvx")
        if profile == "python":
            commands.append("python3")
        ensure_shims(home, data, commands, directory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=TOOLS)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        install(args.profile, args.dry_run)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
