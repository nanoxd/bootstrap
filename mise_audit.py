"""Read offline mise status for a bounded set of local audit checks."""

import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

import mise_packages


def package_status(config):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = str(Path(tmp).resolve())
        (Path(tmp) / "config.toml").write_text(config)
        env = dict(PATH=os.environ["PATH"], HOME=tmp,
                   MISE_OFFLINE="1", MISE_CONFIG_DIR=tmp, MISE_CEILING_PATHS=tmp,
                   MISE_SYSTEM_CONFIG_DIR=tmp + "/etc", HOMEBREW_NO_AUTO_UPDATE="1",
                   HOMEBREW_NO_ANALYTICS="1")
        version = subprocess.run(["mise", "--version"], cwd=tmp, env=env,
                                 capture_output=True, text=True, timeout=10)
        if version.returncode or not mise_packages.supported_version(version.stdout):
            minimum = ".".join(map(str, mise_packages.MINIMUM))
            raise ValueError(f"mise {minimum} or newer required for installation "
                             f"(found {version.stdout.strip() or 'unknown'})")
        result = subprocess.run(["mise", "bootstrap", "status", "--json"],
                                env=env, cwd=tmp, text=True, capture_output=True, timeout=30)
        if result.returncode:
            raise ValueError(f"mise packages status exited {result.returncode}")
        return json.loads(result.stdout)["packages"]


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
    config = "[bootstrap.packages]\n" + "".join(
        f'"{manager}:{name}" = {{}}\n' for name in sorted(names))
    pending = set(names)
    found = set()
    for row in entries(package_status(config), manager, "packages"):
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


def preference_targets(script, personal):
    targets = {}
    for line in script.splitlines():
        if not line.strip().startswith("preference "):
            continue
        fields = shlex.split(line)[1:]
        host = "current" if fields[0] == "-currentHost" else "any"
        domain, key, kind, value = fields[1:] if host == "current" else fields
        if value == "$dock_autohide":
            value = "false" if personal else "true"
        if any(c in field for field in (domain, key, value) for c in "$`{}"):
            raise ValueError(f"Expected a literal preference: {line}")
        if kind == "-bool":
            if value not in ("true", "false", "NO"):
                raise ValueError(f"Invalid boolean: {value}")
            value = value == "true"
        elif kind == "-int":
            value = int(value)
        elif kind == "-float":
            value = float(value)
        elif kind != "-string":
            raise ValueError(f"Unsupported preference type: {kind}")
        target = (domain, key, host)
        if target in targets:
            raise ValueError(f"Duplicate preference: {domain} {key}")
        targets[target] = value
    if not targets:
        raise ValueError("No preferences found")
    return targets


def preferences(script, personal):
    expected = preference_targets(script, personal)
    result = subprocess.run(
        [Path(__file__).with_name("mise-bootstrap"), "macos", "defaults", "status", "--json"],
        env=dict(os.environ, BOOTSTRAP_PROFILE="personal" if personal else "server"),
        capture_output=True, text=True, timeout=30, check=True)
    data = json.loads(result.stdout)
    differences = []
    for row in entries(data, "macos_defaults", "entries"):
        domain, key = row.get("domain"), row.get("key")
        target = (domain, key, row.get("host"))
        if not all(isinstance(field, str) for field in target) or target not in expected:
            raise ValueError("unexpected or duplicate preference result")
        value = expected.pop(target)
        if (row.get("scope") != "user" or row.get("path") is not None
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
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        sys.exit(f"Packages: unavailable ({error})")
