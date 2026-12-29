"""Run one bootstrap resource without inheriting ambient mise configuration."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

PARTS = {"login-shell": ("user",), "sim-janitor": ("macos", "launchd-agents"),
         "docker-socket": ("services",), "repo": ("repos",)}


def invoke(name, action, *args):
    if name == "repo":
        target, url = args
        if any("{{" in s or "{%" in s for s in args) or not Path(target).is_absolute():
            raise ValueError("Expected literal repository URL and absolute target")
        content = ('[bootstrap.repos]\n' + json.dumps(target) + ' = { url = ' +
                   json.dumps(url) + ', submodules = true }\n')
    else:
        content = (Path(__file__).parent / "provisioning" / (name + ".toml")).read_text()
    flags = {"plan": ("apply", "--dry-run"), "apply": ("apply", "--yes"),
             "status": ("status", "--missing")}[action]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        (root / "config.toml").write_text(content)
        env = {key: os.environ[key] for key in ("HOME", "USER", "PATH", "SSH_AUTH_SOCK", "TERM",
                                               "LANG", "XDG_RUNTIME_DIR") if key in os.environ}
        env.update(MISE_CONFIG_DIR=str(root), MISE_SYSTEM_CONFIG_DIR=str(root / "etc"),
                   MISE_CEILING_PATHS=str(root), MISE_SELF_UPDATE_AVAILABLE="0")
        if name == "repo":
            env["GIT_TERMINAL_PROMPT"] = "0"
        return subprocess.call(["mise", "bootstrap", *PARTS[name], *flags], cwd=root, env=env)


if __name__ == "__main__":
    try:
        sys.exit(invoke(*sys.argv[1:]))
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
