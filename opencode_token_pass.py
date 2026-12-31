"""Interactive, machine-local Vercel Token Pass setup for OpenCode."""
import os
from pathlib import Path
import subprocess
import sys


def check_local(path):
    if path.resolve() != path or (path.exists() and not path.is_file()):
        raise SystemExit(f"Expected a local file without symlinks at {path}")
    if any((parent / ".git").exists() for parent in path.parents):
        raise SystemExit(f"Refusing to store credentials inside a checkout at {path}")


def main():
    home = Path.home().resolve()
    os.chdir(home)
    os.umask(0o077)
    config = home / ".config/opencode"
    if (config / "opencode.jsonc").exists():
        raise SystemExit("Resolve the existing opencode.jsonc before creating opencode.json")
    target = config / "opencode.json"
    args = ["npx", "--yes", "vercel@latest", "token-pass", "setup", "--agent", "opencode",
            "--agent-config", f"opencode={target}"]
    paths = [target]
    if sys.platform == "darwin":
        # The default Fish config is a symlink into the dotfiles checkout.
        rc = home / ".config/fish/conf.d/vercel-token-pass.fish"
        paths.append(rc)
        args.extend(["--shell-rc", str(rc)])
    for path in paths:
        check_local(path)
        check_local(path.with_name(path.name + ".bak"))
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "linux":
        config.chmod(0o700)
        if target.exists():
            target.chmod(0o600)
    # Only npx gets --yes. Vercel must show the team and planned writes.
    result = subprocess.run(args)
    if sys.platform == "linux":
        for path in (target, target.with_name(target.name + ".bak")):
            if path.is_file() and not path.is_symlink():
                path.chmod(0o600)
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
