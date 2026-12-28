"""Preview packages or install the selected profile with mise."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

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
    if platform == "darwin":
        base, default, extra = "macos", "server", "personal"
        skip = {key for key, app in APPS.items() if Path(app).is_dir()}
    elif platform == "linux":
        base, default, extra = "omarchy", "worker", "workstation"
        skip = {"pacman:" + pkg for pkg, tool in (("rust", "cargo"), ("just", "just"))
                if shutil.which(tool, path=path)}
    else:
        raise ValueError("Expected macOS or Omarchy")
    if profile not in (default, extra):
        raise ValueError(f"Expected {default} or {extra} profile")

    # Allow only unversioned package declarations. Never load hooks or templates.
    keys = []
    for name in [base] + ([extra] if profile == extra else []):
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
        # mise's cask receipts are invisible to brew list and the native audit.
        # Keep casks, aliases, mise itself and the App Store prerequisite in Bundle.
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "status", "install", "dry-run"))
    args = parser.parse_args()
    path = os.environ["PATH"]
    if sys.platform == "linux":
        profile = os.getenv("OMARCHY_PROFILE") or "worker"
        path += ":" + ":".join(str(Path.home() / p) for p in
                               (".local/share/mise/shims", ".local/bin", ".cargo/bin"))
    else:
        profile = os.getenv("BOOTSTRAP_PROFILE") or "server"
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


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except (ValueError, OSError) as error:
        sys.exit(str(error))
