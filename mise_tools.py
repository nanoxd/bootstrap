"""Install bootstrap defaults only for tools without a global selection."""
import argparse
import json
import os
import re
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile

from mise_env import installer

from mise_shims import ensure_shims

CONFIG = Path(__file__).resolve().parent / "provisioning/tools"


def profile_defaults(group):
    # One literal assignment per line lets us omit user-pinned tools on Python 3.9.
    header, *rows = (CONFIG / f"config.{group}.toml").read_text().splitlines()
    if header != "[tools]" or (not rows and group not in ("omarchy", "workstation")):
        raise ValueError(f"Invalid tool profile: {group}")
    defaults = {}
    for row in rows:
        match = re.fullmatch(r'("[a-zA-Z0-9@:/_-]+"|[a-z0-9-]+) = "[a-zA-Z0-9.-]+"', row)
        if not match:
            match = re.fullmatch(
                r'("http:[a-zA-Z0-9_.-]+") = \{ version = "[a-zA-Z0-9.-]+", '
                r'url = "https://[a-zA-Z0-9_./-]+", checksum = "sha256:[0-9a-f]{64}" \}', row)
        if not match or match[1].strip('"') in defaults:
            raise ValueError(f"Invalid or duplicate entry in {group}: {row}")
        defaults[match[1].strip('"')] = f"[tools]\n{row}\n".encode()
    return defaults


SHARED = ("portable", "common", "shell")
SERVER = (*SHARED, "macos", "desktop", "xcodes", "cargo")
OMARCHY = (*SHARED, "omarchy")
MODULES = {
    "server": SERVER,
    "personal": (*SERVER, "personal"),
    "omarchy-worker": OMARCHY,
    "omarchy-workstation": (*OMARCHY, "workstation", "desktop"),
    **{name: (name,) for name in ("shell", "portable", "xcodes", "python", "mas", "cargo", "rust")},
}
DECLARATIONS = {name: profile_defaults(name) for name in {"agents"}.union(*MODULES.values())}


def compose(modules):
    tools = {}
    for name in modules:
        overlap = tools.keys() & DECLARATIONS[name].keys()
        if overlap:
            raise ValueError(f"Duplicate tools in {name}: {sorted(overlap)}")
        tools.update(DECLARATIONS[name])
    return tools


TOOLS = {profile: compose(modules) for profile, modules in MODULES.items()}
# Focused installers share declarations with full machine profiles.
for name in ("bun", "opencode", "arbitre", "yt-dlp", "codex", "claude", "github:nanoxd/skl"):
    group, = (data for data in DECLARATIONS.values() if name in data)
    TOOLS[name.split("/")[-1]] = {name: group[name]}
TOOLS["worker"] = {"node": DECLARATIONS["common"]["node"]}
TOOLS["workstation"] = {**TOOLS["worker"], "java": DECLARATIONS["workstation"]["java"],
                        **DECLARATIONS["desktop"]}
TOOLS["developer"] = {k: v for k, v in TOOLS["server"].items() if k not in ("bun", "opencode", "arbitre")}
RUST = tuple(TOOLS["rust"])
FORMULAE = json.loads((CONFIG / "homebrew.json").read_text())
PROVIDERS = json.loads((CONFIG / "providers.json").read_text())
CASKS = {name: tool for tool, name in PROVIDERS["casks"].items()}
COMMANDS = json.loads((CONFIG / "commands.json").read_text())


def rust_crates():
    crates = {}
    for tool, data in TOOLS["rust"].items():
        if not re.fullmatch(r"cargo:[a-zA-Z0-9_-]+", tool):
            raise ValueError(f"Expected a Cargo crate for native recovery: {tool}")
        crates[tool.removeprefix("cargo:")] = json.loads(data.decode().split(" = ", 1)[1])
    return crates


def formulae(profile, exclude):
    return {FORMULAE.get(tool, tool): tool for tool in profile if tool not in exclude}


MAC_DEVELOPER = formulae(TOOLS["developer"], ("node", "yt-dlp"))
PERSONAL_FORMULAE = formulae(DECLARATIONS["personal"], ("tuist",))
BREW_TOOLS = {**MAC_DEVELOPER, **PERSONAL_FORMULAE}


def tool_commands(tool):
    # The first command also names the per-tool bootstrap configuration.
    return COMMANDS.get(tool) or (tool.rsplit("/", 1)[-1].split(":")[-1],)


def executable(tool):
    return tool_commands(tool)[0]


def commands(tools):
    return [cmd for tool in tools for cmd in tool_commands(tool)]


def global_tools():
    # Querying a plugin individually can fail on a fresh host.
    return json.loads(subprocess.check_output(
        ["mise", "ls", "--global", "--json"], cwd=Path.home(), timeout=30,
        env=dict(os.environ, MISE_OFFLINE="1", MISE_INSTALL_MISSING_TOOLS="0")))


def selections(selected, tools):
    # ls --global preserves explicit backend names. Resolve short names only
    # against actual registry entries, never an arbitrary matching basename.
    keys = {}
    for tool in tools:
        for name in (tool, FORMULAE.get(tool, tool), executable(tool)):
            if selected.get(name):
                keys[tool] = name
                break
    unresolved = {tool for tool in tools if ":" not in tool and tool not in keys}
    if unresolved and any(":" in key for key in selected.keys() - set(keys.values())):
        registry = json.loads(subprocess.check_output(
            ["mise", "registry", "--json"], cwd=Path.home(), timeout=30,
            env=dict(os.environ, MISE_OFFLINE="1", MISE_INSTALL_MISSING_TOOLS="0")))
        for entry in registry:
            tool = entry["short"]
            if tool in unresolved:
                matches = [key for key in entry["backends"] if selected.get(key)]
                if len(matches) > 1:
                    raise ValueError(f"Multiple global backends for {tool}. Review mise ls --global.")
                if matches:
                    keys[tool] = matches[0]
    return keys


def missing_tools(profile):
    selected = global_tools()
    from profiles import configuration
    profiles = configuration(sys.platform, profile).tools
    tools = [tool for group in profiles for tool in TOOLS[group]]
    keys = selections(selected, tools)
    return [executable(tool) for tool in tools if tool not in keys or
            not all(row.get("installed") for row in selected[keys[tool]])]


def install(profile, preview, directory=None):
    install_groups((profile,), preview, global_tools(), directory)


def reconcile(profile, preview, *, setup=False):
    from profiles import configuration
    settings = configuration(sys.platform, profile)
    if settings.read_only:
        raise ValueError("Production cannot install tools")
    groups = list(settings.tools)
    if sys.platform == "linux" and not shutil.which("skl"):
        groups.append("skl")
    selected = global_tools()
    if setup:
        # Full setup always integrates Python with login shells separately.
        # App Store setup remains best-effort on Macs without an account.
        groups.remove("python")
        if "mas" in groups:
            groups.remove("mas")
    elif not preview:
        # Python owns its dedicated shim directory and login-shell integration.
        groups.remove("python")
        key = selections(selected, ["python"]).get("python")
        if not key or not all(row.get("installed") for row in selected[key]):
            import python_runtime
            python_runtime.install()
            selected = global_tools()
    install_groups(groups, preview, selected)


def install_groups(groups, preview, selected, directory=None):
    modules = [module for group in groups for module in MODULES.get(group, ())]
    tools = {key: value for group in groups for key, value in TOOLS[group].items()}
    home = Path.home()
    base = Path(os.getenv("XDG_CONFIG_HOME") or home / ".config")
    config = Path(os.getenv("MISE_CONFIG_DIR") or base / "mise") / "conf.d"
    defaults = {}
    missing = []
    keys = selections(selected, tools)
    for tool in tools:
        rows = selected.get(keys.get(tool))
        if rows:
            if not all(row["installed"] for row in rows):
                missing.append(keys[tool])
            continue
        name = executable(tool)
        target = config / ("mas.toml" if name == "mas" else f"bootstrap-{name.replace('.', '-')}.toml")
        # Dotfiles can seed mas.toml before offline discovery knows any releases.
        # Let mise resolve the declared version without replacing the file.
        if (tool == "mas" and not target.is_symlink() and target.is_file()
                and target.read_bytes() == tools[tool]):
            missing.append(tool)
            continue
        if target.exists() or target.is_symlink():
            raise ValueError(f"Refusing to replace {target}")
        content = tools[tool]
        defaults[name] = (target, content)

    if missing:
        subprocess.run(["mise", "install", *(["--dry-run"] if preview else []), *missing],
                       cwd=home, check=True)
    if defaults:
        # Limit bootstrap to the missing tools, without loading other user hooks.
        env = installer(CONFIG, MISE_ENV=",".join(modules))
        command = ["mise", "bootstrap", "--only", "tools", "--dry-run" if preview else "--yes"]
        if os.getenv("BOOTSTRAP_BACKEND") == "native":
            # Omarchy already requires mise, even without bootstrap support.
            command = ["mise", "install", *(["--dry-run"] if preview else [])]
        with tempfile.TemporaryDirectory() as scratch:
            # On fresh hosts let mise compose the checked-in environments.
            # For partial installs isolate just the missing declarations.
            if len(defaults) != len(tools) or any(group not in MODULES for group in groups):
                env["MISE_CONFIG_DIR"] = scratch
                env.pop("MISE_ENV")
                rows = [data.split(b"\n", 1)[1] for _, data in defaults.values()]
                (Path(scratch) / "config.toml").write_bytes(b"[tools]\n" + b"".join(rows))
            pipx = [executable(t) for t in tools if t.startswith("pipx:") and executable(t) in defaults]
            if pipx:
                # Avoid CLT Python 3.9 and its LibreSSL build on a clean Mac.
                env.setdefault("UV_PYTHON_PREFERENCE", "only-managed")
                # mise checks uv's release-age support via its own tool selection.
                # A PATH entry alone cannot resolve that check in isolated configs.
                for row in selected.get("uv", []):
                    if row.get("installed") and row.get("active") and re.fullmatch(
                            r"\d+\.\d+\.\d+", row.get("version", "")):
                        env["MISE_UV_VERSION"] = row["version"]
                        break
            # Isolated bootstrap cannot see the user's selected runtimes. New
            # runtimes in this batch are ordered by mise itself.
            runtimes = {"uv"} if pipx else set()
            if any((t.startswith("npm:") or t == "amp") and executable(t) in defaults for t in tools):
                runtimes.add("node")
            for runtime in sorted(runtimes):
                if runtime in defaults or (preview and keys.get(runtime) in missing):
                    continue
                binary = subprocess.check_output(["mise", "which", runtime], cwd=home, text=True,
                                                 env=dict(os.environ, MISE_OFFLINE="1")).strip()
                env["PATH"] = str(Path(binary).parent) + os.pathsep + env["PATH"]
            subprocess.run(command, cwd="/", env=env, check=True)
        if not preview:
            config.mkdir(parents=True, exist_ok=True)
            for target, content in defaults.values():
                with target.open("xb") as stream:
                    stream.write(content)

    if not preview:
        share = Path(os.getenv("XDG_DATA_HOME") or home / ".local/share")
        data = Path(os.getenv("MISE_DATA_DIR") or share / "mise")
        ensure_shims(home, data, commands(tools), directory)


def audit_bun(name, binary):
    home = Path.home()
    share = Path(os.getenv("XDG_DATA_HOME") or home / ".local/share")
    data = Path(os.getenv("MISE_DATA_DIR") or share / "mise")
    if not binary.resolve().is_relative_to((data / "installs/bun").resolve()):
        raise ValueError(f"Expected mise-managed {name}, found {binary}")
    shim = data / "shims" / name
    if not os.access(shim, os.X_OK):
        raise ValueError(f"Missing {shim}")
    if sys.platform == "darwin":
        link = home / ".local/bin" / name
        if not link.is_symlink() or link.readlink() != shim:
            raise ValueError(f"Run make bun to link {link} to {shim}")


def tool_binary(mise, name):
    result = subprocess.run([mise, "which", name], cwd=Path.home(), capture_output=True,
                            text=True, timeout=15, env=dict(os.environ, MISE_OFFLINE="1",
                                                         MISE_INSTALL_MISSING_TOOLS="0"))
    if result.returncode == 0 and result.stdout.strip():
        return Path(result.stdout.strip())
    return None


def binaries(names):
    """Use active bin directories only. Ask mise for ambiguous or absent names."""
    paths = {}
    try:
        rows = json.loads(subprocess.check_output(
            ["mise", "bin-paths", "--json"], cwd=Path.home(), timeout=30,
            stderr=subprocess.DEVNULL, env=dict(os.environ, MISE_OFFLINE="1",
                                              MISE_INSTALL_MISSING_TOOLS="0")))
        for row in rows:
            name = row["name"]
            paths[name] = None if name in paths else Path(row["path"])
    except (ValueError, TypeError, KeyError, subprocess.SubprocessError):
        paths.clear()  # Older mise releases lack JSON output.
    for name in names:
        path = paths.get(name)
        if not path or not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
            path = tool_binary("mise", name)
        yield name, path


def audit(profile):
    for command, path in binaries(commands(TOOLS[profile])):
        if not path or not path.is_file() or not os.access(path, os.X_OK):
            raise ValueError(f"Missing executable for {command}")
        if command in tool_commands("bun"):
            audit_bun(command, path)
            print(f"{command}: {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=TOOLS)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--audit", action="store_true")
    args = parser.parse_args()
    try:
        if args.audit:
            audit(args.profile)
        else:
            install(args.profile, args.dry_run)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
