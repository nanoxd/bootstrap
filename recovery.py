"""Read literal mise entries for native Bundle recovery and offline audit."""
import json
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parent / "provisioning"


def pacman(profile, backend):
    from profiles import layers
    packages = []
    for group in layers("linux", profile):
        header, *rows = (ROOT / "packages" / f"config.{group}.toml").read_text().splitlines()
        if header != "[bootstrap.packages]":
            raise ValueError(f"Invalid package header in {group}")
        for row in rows:
            match = re.fullmatch(r'"pacman:([a-z0-9+_.-]+)" = \{(?: env = "(native|install-rust)" )?\}', row)
            if not match:
                raise ValueError(f"Invalid pacman declaration: {row}")
            name, condition = match.groups()
            if condition == "native" and backend != "native":
                continue
            if condition == "install-rust" and shutil.which("cargo"):
                continue
            if name != "just" or not shutil.which("just"):
                packages.append(name)
    return packages


def store_apps():
    apps = {}
    for line in (ROOT / "appstore/config.toml").read_text().splitlines():
        if not line.strip() or line.startswith(("#", "[bootstrap.packages]")):
            continue
        match = re.fullmatch(r'"mas:(\d+)" = ("latest"|\{ env = "store-2do" \}) # ([^\x27]+)', line)
        if not match or match[1] in apps:
            raise ValueError(f"Invalid or duplicate App Store declaration: {line}")
        key, selection, name = match.groups()
        guard = "/Applications/2Do.app" if selection != '"latest"' else None
        apps[key] = (name, guard)
    return apps


def packages(group):
    rows = (ROOT / "packages" / f"config.{group}.toml").read_text()
    formulae = re.findall(r'^"brew:([a-z0-9@+_.-]+)" = \{\}$', rows, re.M)
    casks = re.findall(r'^"brew-cask:([a-z0-9-]+)" = \{ env = "receipts" \}$', rows, re.M)
    return formulae, casks


def manifest(group):
    from mise_tools import MAC_DEVELOPER, PERSONAL_FORMULAE
    formulae, casks = packages(group)
    tools = MAC_DEVELOPER if group == "macos" else PERSONAL_FORMULAE
    return [*tools, *formulae], casks, store_apps() if group == "personal" else {}


def directive(group):
    return f'require_relative "recovery"; Recovery.apply(self, "{group}")'


def brewfile(filename, root, *, fallback_casks):
    """Include only casks that mise did not hand off to Homebrew."""
    group = "macos" if filename == "Brewfile" else "personal"
    source = (root / filename).read_text()
    return source.replace(directive(group), "\n".join(f"cask '{name}'" for name in fallback_casks))


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT.parent))  # Bundle invokes Python in isolated mode.
    print(json.dumps(manifest(sys.argv[1])))
