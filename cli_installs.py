"""Standalone command-line installers, in bootstrap order. Also read by audit."""

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Optional, Tuple

from mise_env import installer, isolated


@dataclass(frozen=True)
class Installer:
    name: str
    stage: str
    target: str  # command on PATH, executable path, or .app directory
    command: Tuple[str, ...]
    url: Optional[str] = None
    personal: bool = False
    verify_version: bool = False

    def installed(self):
        if self.target.endswith(".app"):
            return Path(self.target).is_dir()
        return shutil.which(os.path.expanduser(self.target)) is not None

    def install(self):
        if self.name == "rustup" and os.getenv("BOOTSTRAP_BACKEND") == "mise":
            # Let rustup keep its default. A scoped config avoids overriding project pins.
            config = Path(__file__).resolve().parent / "provisioning/rust"
            env = installer(config)
            subprocess.run(["mise", "bootstrap", "--only", "tools", "--yes"],
                           cwd="/", env=env, check=True)
            if not self.installed():
                raise RuntimeError("mise did not provide rustup")
            return
        if not self.installed():
            print(f"Installing {self.name} ...", flush=True)
            if self.name in ("codex", "claude", "grok", "agy") and os.getenv("BOOTSTRAP_BACKEND") == "mise":
                import mise_tools
                mise_tools.install(self.name, preview=False)
            elif self.name == "t3-code":
                t3_install()
            elif self.url:
                # Never execute a partial download. Keep the script out of shell startup files.
                with tempfile.TemporaryDirectory() as folder:
                    script = Path(folder) / "install.sh"
                    subprocess.run(["curl", "--proto", "=https", "-fsSL", self.url,
                                    "-o", script], check=True)
                    subprocess.run([str(script) if arg == "{script}" else arg
                                    for arg in self.command], check=True)
            else:
                subprocess.run(self.command, check=True)
            if not self.installed():
                raise RuntimeError(f"Installer did not provide {self.target}")
        if self.verify_version:
            subprocess.run([os.path.expanduser(self.target), "--version"], check=True)


T3 = Installer("t3-code", "apps", "/Applications/T3 Code (Nightly).app",
               ("mise", "bootstrap", "packages", "apply", "macos-app:t3-code-nightly"),
               personal=True)


def t3_env():
    arch = {"arm64": "arm64", "x86_64": "x64"}[os.uname().machine]
    config = Path(__file__).resolve().parent / "provisioning/t3"
    return isolated(config, MISE_ENV=arch)


def t3_install(preview=False):
    subprocess.run([*T3.command, "--dry-run" if preview else "--yes"],
                   cwd="/", env=t3_env(), check=True)


# Early dependencies must work before dotfiles, Brewfile packages, and cargo-gc.
INSTALLERS = (
    Installer("rustup", "early", "~/.cargo/bin/rustup",
              ("sh", "{script}", "-y", "--no-modify-path", "--default-toolchain", "stable"),
              "https://sh.rustup.rs"),
    T3,
    Installer("muse", "apps", "/Applications/Muse.app",
              (sys.executable, "-B", str(Path(__file__).with_name("install-muse"))), personal=True),
    Installer("codex", "tools", "~/.local/bin/codex",
              ("env", "CODEX_NON_INTERACTIVE=1", "sh", "{script}"),
              "https://chatgpt.com/codex/install.sh", verify_version=True),
    Installer("claude", "tools", "~/.local/bin/claude",
              ("bash", "{script}"), "https://claude.ai/install.sh", verify_version=True),
    # With a Zsh, Bash or Fish SHELL this script edits startup files the dotfiles own.
    Installer("grok", "tools", "~/.local/bin/grok",
              ("env", "SHELL=/bin/sh", f"GROK_BIN_DIR={Path.home()}/.local/bin", "bash", "{script}"),
              "https://x.ai/cli/install.sh", personal=True, verify_version=True),
    # Google's script adds PATH lines to every shell startup file, so recovery uses the cask.
    Installer("agy", "tools", "~/.local/bin/agy",
              ("sh", "-c", 'brew install --cask antigravity-cli && mkdir -p "$HOME/.local/bin" && '
                           'ln -s "$(brew --prefix)/bin/agy" "$HOME/.local/bin/agy"'),
              verify_version=True),
    Installer("uv", "tools", "uv",
              ("env", "UV_NO_MODIFY_PATH=1", f"UV_INSTALL_DIR={Path.home()}/.local/bin",
               "sh", "{script}"), "https://astral.sh/uv/install.sh", verify_version=True),
)


def selected(profile):
    return [item for item in INSTALLERS if not item.personal or profile == "personal"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("server", "personal"), default="server")
    parser.add_argument("--stage", choices=("all", "early", "apps", "tools"), default="all")
    parser.add_argument("--only", choices=[item.name for item in INSTALLERS])
    args = parser.parse_args()
    items = [item for item in selected(args.profile)
             if args.stage in ("all", item.stage) and (not args.only or item.name == args.only)]
    if args.only and not items:
        parser.error("Installer is outside the selected profile or stage")
    home = Path.home()
    os.environ["PATH"] = f"{home}/.bin:{home}/.local/bin:{home}/.cargo/bin:{os.environ['PATH']}"
    for item in items:
        try:
            item.install()
        except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
            sys.exit(f"{item.name} installation failed: {error}")


if __name__ == "__main__":
    main()
