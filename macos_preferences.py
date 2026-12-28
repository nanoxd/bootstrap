"""Run only the literal, user-scoped macOS preferences through mise."""

import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile


def preference_tables(script, profile):
    if profile not in ("server", "personal"):
        raise ValueError("Expected server or personal profile")
    tables = {}
    for line in script.splitlines():
        if not line.strip().startswith("preference "):
            continue
        _, domain, key, kind, value = shlex.split(line)
        if value == "$dock_autohide":
            value = "false" if profile == "personal" else "true"
        if any(c in field for field in (domain, key, value) for c in "$`{}"):
            raise ValueError(f"Expected a literal preference: {line}")
        if kind == "-bool":
            if value not in ("true", "false", "NO"):
                raise ValueError(f"Invalid boolean: {value}")
            value = value == "true"
        elif kind == "-int":
            value = int(value)
        elif kind != "-string":
            raise ValueError(f"Unsupported preference type: {kind}")
        entries = tables.setdefault(domain, {})
        if key in entries:
            raise ValueError(f"Duplicate preference: {domain} {key}")
        entries[key] = value
    if not tables:
        raise ValueError("No preferences found")
    return tables


def render(tables):
    rows = []
    for domain, entries in tables.items():
        rows.append(f"[bootstrap.settings.macos.defaults.{json.dumps(domain)}]")
        rows.extend(f"{json.dumps(k)} = {json.dumps(v)}" for k, v in entries.items())
    return "\n".join(rows) + "\n"


def configuration(script, profile):
    return render(preference_tables(script, profile))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "dry-run", "apply"))
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("macOS required")
    mise = shutil.which("mise")
    if not mise:
        parser.error("mise is required")
    config = configuration(Path(__file__).with_name("macOS").read_text(),
                           os.getenv("BOOTSTRAP_PROFILE") or "server")
    flags = {"status": ["status"], "dry-run": ["apply", "--dry-run"],
             "apply": ["apply", "--yes"]}
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "config.toml").write_text(config)
        env = dict(PATH=os.environ["PATH"], HOME=str(Path.home()), MISE_CONFIG_DIR=tmp,
                   MISE_SYSTEM_CONFIG_DIR=tmp + "/etc", MISE_CEILING_PATHS=tmp,
                   MISE_OFFLINE="1")
        return subprocess.call([mise, "bootstrap", "macos", "defaults", *flags[args.action]],
                               cwd=tmp, env=env)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        sys.exit(str(error))
