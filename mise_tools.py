"""Install bootstrap defaults only for tools without a global selection."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from mise_shims import ensure_shims

CONFIG = Path(__file__).resolve().parent / "provisioning/tools"
RUST = ("cargo:cargo-whatfeatures", "cargo:proximity-sort")
PORTABLE = ("uv", "shellcheck", "cargo-nextest")
SKL = "github:nanoxd/skl"
# Native recovery formula -> mise tool. Some names differ from the executable.
MAC_DEVELOPER = {
    **{name: name for name in PORTABLE + ("swiftlint", "swiftformat", "xcbeautify", "xcsift")},
    "stylua": "stylua",
    "hyperfine": "hyperfine",
    "oxipng": "oxipng",
    "sd": "sd",
    "dust": "dust",
    "lazygit": "lazygit",
    "go-task": "task",
    "golangci-lint": "golangci-lint",
    "go": "go",
    "grex": "github:pemistahl/grex",
    "oha": "github:hatoo/oha",
    "croc": "croc",
    "bat": "bat",
    "git-delta": "delta",
    "tree-sitter-cli": "tree-sitter",
    "yt-dlp": "yt-dlp",
    "restic": "restic",
    "pi-coding-agent": "pi",
    "fd": "fd",
    "ripgrep": "ripgrep",
    "fzf": "fzf",
    "zoxide": "zoxide",
    "starship": "starship",
    "sheldon": "sheldon",
    "eza": "eza",
    "nanoxd/skl/skl": SKL,
}
TOOLS = {
    "portable": PORTABLE,
    "developer": tuple(MAC_DEVELOPER.values()),
    "python": ("python",),
    "rust": RUST, "worker": ("node",), "workstation": ("node", "java", "go"),
    "arbitre": ("arbitre",), "bun": ("bun",), "mas": ("mas",), "skl": (SKL,),
}


def executable(tool):
    if tool == "ripgrep":
        return "rg"
    return tool.rsplit("/", 1)[-1].removeprefix("cargo:")


def install(profile, preview, directory=None):
    home = Path.home()
    base = Path(os.getenv("XDG_CONFIG_HOME") or home / ".config")
    config = Path(os.getenv("MISE_CONFIG_DIR") or base / "mise") / "conf.d"
    defaults = {}
    missing = []
    for tool in TOOLS[profile]:
        rows = json.loads(subprocess.check_output(
            ["mise", "ls", "--global", "--json", tool], cwd=home,
            env=dict(os.environ, MISE_OFFLINE="1")))
        if rows:
            if not all(row["installed"] for row in rows):
                missing.append(tool)
            continue
        name = executable(tool)
        target = config / ("mas.toml" if name == "mas" else f"bootstrap-{name}.toml")
        if target.exists() or target.is_symlink():
            raise ValueError(f"Refusing to replace {target}")
        defaults[name] = (target, (CONFIG / f"config.{name}.toml").read_bytes())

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
