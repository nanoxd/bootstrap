"""Literal subset of mise macOS defaults for CLT Python 3.9 recovery."""
import json
import os
from pathlib import Path
import re
import subprocess

TYPES = {bool: "-bool", int: "-int", float: "-float", str: "-string"}


def targets(personal, root=Path("provisioning/packages")):
    result = {}
    for group in ("macos", "personal") if personal else ("macos",):
        file = root / f"config.{group}.toml"
        layer = {}
        for block in file.read_text().strip().split("\n\n"):
            if block.startswith("[bootstrap.packages]\n"):
                continue
            header, *rows = block.splitlines()
            if not rows or any(marker in block for marker in ("{{", "{%", "{#", "$", "`")):
                raise ValueError(f"Invalid preferences in {file}")
            if header == "[[bootstrap.settings.macos.defaults_entries]]":
                if [line.partition(" = ")[0] for line in rows] != ["domain", "key", "host", "value"]:
                    raise ValueError("Invalid current-host entry")
                domain, key, host, value = [json.loads(line.partition(" = ")[2]) for line in rows]
                if host != "current":
                    raise ValueError("Expected current host")
                pairs = [(key, value)]
            else:
                match = re.fullmatch(r'\[bootstrap\.settings\.macos\.defaults\."([\w.-]+)"\]', header)
                if not match:
                    raise ValueError(f"Invalid preference header in {file}")
                domain, host = match[1], "any"
                pairs = [tuple(json.loads(field) for field in row.split(" = ", 1)) for row in rows]
            for key, value in pairs:
                if not all(isinstance(s, str) and s and not s.startswith("-") for s in (domain, key)):
                    raise ValueError("Invalid preference name")
                target = domain, key, host
                if target in layer or type(value) not in TYPES:
                    raise ValueError(f"Invalid or duplicate preference: {target}")
                layer[target] = value
        result.update(layer)
    return result


def writes(settings):
    for (domain, key, host), value in settings.items():
        prefix = ["-currentHost"] if host == "current" else []
        yield ["defaults", *prefix, "write", domain, key, TYPES[type(value)],
               str(value).lower() if isinstance(value, bool) else str(value)]


if __name__ == "__main__":
    profile = os.getenv("BOOTSTRAP_PROFILE") or "server"
    if profile not in ("server", "personal"):
        raise SystemExit("Invalid Mac profile")
    for command in writes(targets(profile == "personal", Path(__file__).parent / "provisioning/packages")):
        subprocess.run(command, check=False)
