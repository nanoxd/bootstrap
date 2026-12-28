"""Read offline mise status for a bounded set of local audit checks."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import macos_preferences
import mise_packages


def status(config, *parts):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = str(Path(tmp).resolve())
        (Path(tmp) / "config.toml").write_text(config)
        env = dict(PATH=os.environ["PATH"], HOME=str(Path.home()) if parts == ("macos", "defaults") else tmp,
                   MISE_OFFLINE="1", MISE_CONFIG_DIR=tmp, MISE_CEILING_PATHS=tmp,
                   MISE_SYSTEM_CONFIG_DIR=tmp + "/etc", HOMEBREW_NO_AUTO_UPDATE="1",
                   HOMEBREW_NO_ANALYTICS="1")
        if parts == ("packages",):
            version = subprocess.run(["mise", "--version"], cwd=tmp, env=env,
                                     capture_output=True, text=True, timeout=10)
            if version.returncode or not mise_packages.supported_version(version.stdout):
                minimum = ".".join(map(str, mise_packages.MINIMUM))
                raise ValueError(f"mise {minimum} or newer required for installation "
                                 f"(found {version.stdout.strip() or 'unknown'})")
        result = subprocess.run(["mise", "bootstrap", *parts, "status", "--json"],
                                env=env, cwd=tmp, text=True, capture_output=True, timeout=30)
        if result.returncode:
            raise ValueError(f"mise {' '.join(parts)} status exited {result.returncode}")
        return json.loads(result.stdout)


def entries(data, section, field):
    block = data.get(section) if isinstance(data, dict) else None
    if not isinstance(block, dict) or block.get("available") is not True:
        raise ValueError(f"mise {section} unavailable")
    rows = block.get(field)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError(f"invalid mise {section} response")
    return rows


def installed(manager, names):
    if not names:
        return set()
    if not all(re.fullmatch(r"[a-zA-Z0-9@+_./-]+", name) for name in names):
        raise ValueError("invalid package name")
    config = mise_packages.render([f"{manager}:{name}" for name in sorted(names)])
    pending = set(names)
    found = set()
    for row in entries(status(config, "packages"), manager, "packages"):
        name = row.get("package")
        if not isinstance(name, str) or name not in pending:
            raise ValueError(f"unexpected or duplicate {manager} result: {name}")
        pending.remove(name)
        if row.get("state") == "installed":
            found.add(name)
        elif row.get("state") != "missing":
            raise ValueError(f"unknown {manager} state for {name}")
    if pending:
        raise ValueError(f"missing {manager} results for {', '.join(sorted(pending))}")
    return found


def preferences(script, personal):
    tables = macos_preferences.preference_tables(script, "personal" if personal else "server")
    expected = {(domain, key): value for domain, table in tables.items()
                for key, value in table.items()}
    data = status(macos_preferences.render(tables), "macos", "defaults")
    differences = []
    for row in entries(data, "macos_defaults", "entries"):
        domain, key = row.get("domain"), row.get("key")
        if not isinstance(domain, str) or not isinstance(key, str) or (domain, key) not in expected:
            raise ValueError("unexpected or duplicate preference result")
        value = expected.pop((domain, key))
        if (row.get("scope") != "user" or row.get("host") != "any"
                or type(row.get("value")) is not type(value) or row["value"] != value):
            raise ValueError(f"unexpected target for {domain} {key}")
        state = row.get("state")
        if state == "set":
            continue
        if state not in ("differs", "unset"):
            raise ValueError(f"unknown preference state for {domain} {key}")
        actual = row.get("current") if state == "differs" else "unset"
        if not isinstance(actual, str):
            raise ValueError(f"invalid current value for {domain} {key}")
        wanted = str(value).lower() if isinstance(value, bool) else value
        differences.append(f"  {domain} {key}: {actual} (expected {wanted})")
    if expected:
        raise ValueError(f"missing {len(expected)} preference results")
    return differences


if __name__ == "__main__":
    # Omarchy's prerequisite audit treats missing packages as failures.
    try:
        packages = sys.argv[1:]
        missing = set(packages) - installed("pacman", packages)
        if missing:
            sys.exit("Missing packages: " + " ".join(sorted(missing)))
        print(f"Packages: {len(packages)} installed")
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(f"Packages: unavailable ({error})")
