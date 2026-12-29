"""Read the private clone inventory without requiring mise or network access."""
import os
from pathlib import Path
import re


def manifest_path():
    if os.getenv("REPOS_MANIFEST"):
        return Path(os.environ["REPOS_MANIFEST"])
    config = Path(os.getenv("AGENT_CONFIG_DIR", Path.home() / "dev/agent-config"))
    manifest = config / "repos/config.toml"
    return manifest if manifest.exists() else config / "repos.tsv"


def repositories():
    manifest = manifest_path()
    if not manifest.is_file():
        raise ValueError(f"Missing repository manifest: {manifest}. Run make agent-config first.")
    # CLT Python 3.9 has no tomllib. Accept only the literal form we can
    # reproduce when isolating a single clone, including during native recovery.
    toml = manifest.suffix == ".toml"
    header = False
    entries = {}
    for number, line in enumerate(manifest.read_text().splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if toml and not header and line.strip() == "[bootstrap.repos]":
            header = True
            continue
        if toml:
            match = re.fullmatch(
                r'"~/dev/([^"\\]+)" = \{ url = "([^"\\]+)", submodules = true \}', line)
            if not header or not match:
                raise ValueError(f"Unsupported repository declaration at {manifest}:{number}")
            name, url = match.groups()
        else:
            name, _, url = line.partition("\t")
        if (name in entries or any(part in ("", ".", "..") for part in name.split("/"))
                or not url.strip() or url.startswith("-") or "{{" in name + url):
            raise ValueError(f"Invalid or duplicate repository at {manifest}:{number}")
        entries[name] = url
    if toml and not header:
        raise ValueError(f"Missing [bootstrap.repos] in {manifest}")
    return entries
