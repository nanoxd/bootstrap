"""Read literal mise entries for native Bundle recovery and offline audit."""
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent / "provisioning"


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


def receipt_casks(group):
    rows = (ROOT / "packages" / f"config.{group}.toml").read_text()
    return re.findall(r'^"brew-cask:([a-z0-9-]+)" = \{ env = "receipts" \}$', rows, re.M)


def manifest(group):
    rows = (ROOT / "packages" / f"config.{group}.toml").read_text()
    formulae = re.findall(r'^"brew:([a-z0-9@+_.-]+)" = \{\}$', rows, re.M)
    return formulae, receipt_casks(group), store_apps() if group == "personal" else {}


def brewfile(filename, root=Path(".")):
    """Expand the recovery include for offline audits and filtered Bundle runs."""
    group = "macos" if filename == "Brewfile" else "personal"
    source = (root / filename).read_text()
    directive = f'require_relative "recovery"; Recovery.apply(self, "{group}")'
    if directive not in source.splitlines():
        return source
    formulae, casks, apps = manifest(group)
    rows = [f"brew '{name}'" for name in formulae] + [f"cask '{name}'" for name in casks]
    for key, (name, guard) in apps.items():
        rows.append(f"mas '{name}', id: {key}" + (f" unless File.directory?('{guard}')" if guard else ""))
    return source.replace(directive, "\n".join(rows))


if __name__ == "__main__":
    print(json.dumps(manifest(sys.argv[1])))
