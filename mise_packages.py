"""Preview packages or install the selected profile with mise."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from mise_shims import ensure_shims
from profiles import layers, selected_profile

ROOT = Path(__file__).resolve().parent / "provisioning"
MINIMUM = (2026, 12, 15)
APPS = {
    "brew-cask:chatgpt": "/Applications/ChatGPT.app",
    "brew-cask:ardia": "/Applications/Ardia.app",
    "brew-cask:grok-bot": "/Applications/Grok Bot.app",
    "brew-cask:rex-app@snapshot": "/Applications/Rex.app",
}


def supported_version(version):
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
    return bool(match and tuple(map(int, match.groups())) >= MINIMUM)


def selected(platform, profile, path):
    names = layers(platform, profile)
    if platform == "darwin":
        skip = {key for key, app in APPS.items() if Path(app).is_dir()}
    elif platform == "linux":
        skip = {"pacman:" + pkg for pkg, tool in (("rust", "cargo"), ("just", "just"))
                if shutil.which(tool, path=path)}

    # Allow only unversioned package declarations. Never load hooks or templates.
    keys = []
    for name in names:
        source = ROOT / (name + ".toml")
        header, *entries = source.read_text().splitlines()
        if header != "[bootstrap.packages]":
            raise ValueError(f"Invalid package table in {source}")
        for entry in entries:
            match = re.fullmatch(r'"((?:brew|brew-cask|pacman):[a-zA-Z0-9@+_./-]+)" = \{\}', entry)
            if not match:
                raise ValueError(f"Invalid package entry in {source}: {entry}")
            key = match[1]
            allowed = ("brew:", "brew-cask:") if platform == "darwin" else ("pacman:",)
            if not key.startswith(allowed) or key in keys:
                raise ValueError(f"Unexpected package in {source}: {key}")
            if key not in skip:
                keys.append(key)
    return keys


def render(keys):
    return "[bootstrap.packages]\n" + "".join(f'"{key}" = {{}}\n' for key in keys)


def resolve_openssl(keys, prefix):
    # Match the installed keg through the opt alias, as the native audit does.
    link = prefix / "opt/openssl"
    if "brew:openssl" in keys and link.is_symlink() and link.exists():
        name = link.resolve().parent.name
        if re.fullmatch(r"openssl@[0-9.]+", name):
            keys[keys.index("brew:openssl")] = "brew:" + name


def core_formula(name):
    return "/" not in name and name not in ("openssl", "mise", "mas")


def split_bundle(source, keys):
    """Only migrate unconditional, first-party packages shared by both manifests."""
    managed, native = [], []
    for line in source.splitlines():
        if line == "brew 'mas'" or line.startswith("mas '"):
            continue
        # mise's cask receipts are invisible to brew list and the native audit.
        # Keep casks, aliases and mise itself in Bundle.
        match = re.fullmatch(r"brew '([a-zA-Z0-9@+_.-]+)'", line)
        if match:
            key = f"brew:{match[1]}"
            if key in keys and core_formula(match[1]):
                managed.append(key)
                continue
        native.append(line)
    return managed, "\n".join(native) + "\n"


def install(platform, profile, keys, run, dry_run):
    def apply(group):
        for manager in dict.fromkeys(key.split(":")[0] for key in group):
            flags = ["--dry-run"] if dry_run else ["--yes"]
            run(group, ["packages", "apply", "--manager", manager, *flags])

    if platform == "linux":
        subprocess.run(["pacman", "-Q", "omarchy"], check=True, stdout=subprocess.DEVNULL)
        apply(keys)
        return

    if os.uname().machine != "arm64":
        raise ValueError("Use the native backend on Intel Macs")
    for filename in ["Brewfile"] + (["Brewfile.personal"] if profile == "personal" else []):
        managed, native = split_bundle((ROOT.parent / filename).read_text(), keys)
        try:
            apply(managed)
        except subprocess.CalledProcessError:
            if filename == "Brewfile" or dry_run:
                raise
            print("Some personal mise packages failed. Retry make brew.", file=sys.stderr)
        # mise can install librsvg without registering its GdkPixbuf SVG loader.
        if "brew:librsvg" in managed:
            if dry_run:
                print("brew postinstall librsvg")
            else:
                subprocess.run(["brew", "postinstall", "librsvg"], check=True,
                               stdin=subprocess.DEVNULL)
        if dry_run:
            print(f"Remaining {filename} entries for Homebrew Bundle:")
            print(native)
            continue
        result = subprocess.run(["brew", "bundle", "--verbose", "--file=-"],
                                input=native, text=True)
        if result.returncode:
            if filename == "Brewfile":
                raise subprocess.CalledProcessError(result.returncode, result.args)
            print("Some personal apps failed. Check App Store sign-in and retry make brew.",
                  file=sys.stderr)


def setup_mas_shell(mise):
    home = Path.home()
    # Legacy dotfiles and existing homes may lack the personal mise seed.
    configured = json.loads(subprocess.check_output(
        [mise, "ls", "--global", "--json", "mas"], cwd=home,
        env=dict(os.environ, MISE_OFFLINE="1")))
    if not configured:
        base = Path(os.getenv("XDG_CONFIG_HOME") or home / ".config")
        config = Path(os.getenv("MISE_CONFIG_DIR") or base / "mise") / "conf.d/mas.toml"
        if config.exists() or config.is_symlink():
            raise ValueError(f"Refusing to overwrite {config}")
        subprocess.run([mise, "use", "--path", config, "mas@latest"], cwd=home, check=True)
    elif not any(row["installed"] for row in configured):
        subprocess.run([mise, "install", "mas"], cwd=home, check=True)
    share = Path(os.getenv("XDG_DATA_HOME") or home / ".local/share")
    ensure_shims(home, Path(os.getenv("MISE_DATA_DIR") or share / "mise"), ("mas",))


def app_store(mise, action, env):
    # Packages normally run before tools. Resolve mas first on a fresh Mac.
    config = ROOT / "appstore"
    env = dict(env, MISE_CONFIG_DIR=str(config), HOME=str(Path.home()))
    if not Path("/Applications/2Do.app").is_dir():
        env["MISE_ENV"] = "store-2do"

    def invoke(*args):
        subprocess.run([mise, *args], env=env, cwd="/", check=True)

    if action == "install":
        try:
            invoke("install", "mas")
            try:
                setup_mas_shell(mise)
            except (OSError, ValueError, subprocess.CalledProcessError) as error:
                print(f"Could not set up mas for login shells: {error}", file=sys.stderr)
            invoke("bootstrap", "packages", "apply", "--manager", "mas", "--yes")
        except subprocess.CalledProcessError:
            print("App Store setup failed. Check sign-in and retry make brew.", file=sys.stderr)
    elif action == "dry-run":
        invoke("bootstrap", "packages", "apply", "--dry-run")
    elif action == "plan":
        invoke("bootstrap", "plan", "--unprivileged")
    else:
        invoke("bootstrap", "packages", "status")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "status", "install", "dry-run"))
    args = parser.parse_args()
    path = os.environ["PATH"]
    if sys.platform == "linux":
        path += ":" + ":".join(str(Path.home() / p) for p in
                               (".local/share/mise/shims", ".local/bin", ".cargo/bin"))
    profile = selected_profile()
    keys = selected(sys.platform, profile, path)
    mise = shutil.which("mise", path=path)
    if not mise:
        parser.error("Install mise 2026.12.15 or newer")
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(PATH=path, HOME=tmp, MISE_CONFIG_DIR=tmp, MISE_SYSTEM_CONFIG_DIR=tmp + "/etc",
                   MISE_CEILING_PATHS=tmp, MISE_SELF_UPDATE_AVAILABLE="0",
                   HOMEBREW_NO_AUTO_UPDATE="1", HOMEBREW_NO_ANALYTICS="1")
        version = subprocess.check_output([mise, "--version"], cwd=tmp, env=env, text=True)
        if not supported_version(version):
            parser.error("Install mise 2026.12.15 or newer")

        def run(group, command):
            (Path(tmp) / "config.toml").write_text(render(group))
            subprocess.run([mise, "bootstrap", *command], cwd=tmp, env=env, check=True)

        if args.action in ("install", "dry-run"):
            # Installers need the user's home. Keep mise's configuration
            # separate, but retain package receipts across installs.
            env["HOME"] = str(Path.home())
            install(sys.platform, profile, keys, run, args.action == "dry-run")
        else:
            if sys.platform == "darwin" and shutil.which("brew", path=path):
                prefix = subprocess.check_output(["brew", "--prefix"], text=True, env=env)
                resolve_openssl(keys, Path(prefix.strip()))
            run(keys, ["plan", "--unprivileged"] if args.action == "plan"
                else ["packages", "status"])
        if sys.platform == "darwin" and profile == "personal":
            app_store(mise, args.action, env)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except (ValueError, OSError) as error:
        sys.exit(str(error))
