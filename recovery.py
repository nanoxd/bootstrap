"""Read literal mise entries for native Bundle recovery and offline audit."""
import json
import os
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parent / "provisioning"
HOMEBREW = Path("/opt/homebrew")
ARM_FORMULAE = {"mobai-app/tap/simslim"}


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


def taps():
    """Homebrew needs explicit URLs for repositories without the homebrew- prefix."""
    header, *rows = (ROOT / "packages/config.bundle.toml").read_text().splitlines()
    if header != "[bootstrap.brew.taps]":
        raise ValueError("Invalid Homebrew tap header")
    urls = {}
    for row in rows:
        if not row.strip() or row.startswith("#"):
            continue
        match = re.fullmatch(r'"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)" = "(https://github.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\.git"', row)
        if not match or match[1] in urls:
            raise ValueError(f"Invalid or duplicate tap: {row}")
        urls[match[1]] = match[2]
    return urls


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


def supports_switchblade():
    host = os.uname()
    return host.sysname == "Darwin" and host.machine == "arm64" and int(host.release.split(".")[0]) >= 24


def cask_entries(group):
    """Read only literal cask declarations. Require explicit trust for qualified taps."""
    rows = (ROOT / "packages" / f"config.{group}.toml").read_text().splitlines()
    entries = {}
    for row in rows:
        if not row.strip().startswith('"brew-cask:'):
            continue
        match = re.fullmatch(
            r'"brew-cask:((?:[a-z0-9_.-]+/[a-z0-9_.-]+/)?[a-z0-9@_.-]+)" = '
            r'\{ env = "(receipts|native|bundle|install-[a-z0-9-]+)" \}'
            r'(?: # (trusted)? ?(/Applications/[A-Za-z0-9 ._-]+\.app)?)?', row)
        if not match:
            raise ValueError(f"Invalid cask declaration: {row}")
        name, env, trusted, guard = match.groups()
        if (name in entries or ("/" in name) != bool(trusted)
                or env.startswith("install-") != bool(guard)
                or (env == "receipts" and (trusted or "@" in name))):
            raise ValueError(f"Invalid or duplicate cask declaration: {row}")
        if name == "anomalyco/tap/switchblade" and not supports_switchblade():
            continue
        entries[name] = (env, guard)
    return entries


def core_formulae(group):
    rows = (ROOT / "packages" / f"config.{group}.toml").read_text()
    return re.findall(r'^"brew:([a-z0-9@+_.-]+)" = \{\}$', rows, re.M)


def tap_formulae(group):
    """Read formulae from trusted taps, which stay with Bundle on every backend."""
    names = []
    for row in (ROOT / "packages" / f"config.{group}.toml").read_text().splitlines():
        if not re.match(r'\s*"brew:[^"]*/', row):
            continue
        match = re.fullmatch(r'"brew:([a-z0-9_.-]+/[a-z0-9_.-]+/[a-z0-9@+_.-]+)" = \{ env = "bundle" \} # trusted', row)
        if not match or match[1] in names:
            raise ValueError(f"Invalid or duplicate tap formula: {row}")
        if match[1] not in ARM_FORMULAE or os.uname().machine == "arm64":
            names.append(match[1])
    return names


def installed_taps(group):
    """Plain Bundle runs upgrade what they list, so leave out installed tap formulae."""
    return {name for name in tap_formulae(group) if (HOMEBREW / "opt" / name.split("/")[-1]).exists()}


def manifest(group):
    from mise_tools import MAC_DEVELOPER, PERSONAL_FORMULAE
    formulae = [*tap_formulae(group), *core_formulae(group)]
    casks = {name: guard for name, (_, guard) in cask_entries(group).items()}
    tools = MAC_DEVELOPER if group == "macos" else PERSONAL_FORMULAE
    return [*tools, *formulae], casks, store_apps() if group == "personal" else {}


def directive(group):
    return f'require_relative "recovery"; Recovery.apply(self, "{group}")'


def brewfile(filename, root, *, fallback_casks):
    """Include missing tap formulae and casks that mise did not hand off to Homebrew."""
    group = "macos" if filename == "Brewfile" else "personal"
    source = (root / filename).read_text()
    lines = [f"brew '{name}', trusted: true" for name in tap_formulae(group)
             if name not in installed_taps(group)]
    for name, (env, guard) in cask_entries(group).items():
        if env == "native" or (env == "receipts" and name not in fallback_casks):
            continue
        line = f"cask '{name}'"
        if "/" in name:
            line += ", trusted: true"
        if guard:
            line += f" unless File.directory?('{guard}')"
        lines.append(line)
    return source.replace(directive(group), "\n".join(lines))


def native(group):
    formulae, casks, apps = manifest(group)
    formulae = [name for name in formulae if name not in installed_taps(group)]
    return [formulae, casks, apps, taps() if group == "macos" else {}]


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT.parent))  # Bundle invokes Python in isolated mode.
    print(json.dumps(native(sys.argv[1])))
