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


if __name__ == "__main__":
    print(json.dumps(store_apps()))
