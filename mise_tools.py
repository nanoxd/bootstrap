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
from profiles import PROFILES, configuration

from mise_shims import data_dir, ensure_shims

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


ENVIRONMENTS = {p.tools[0]: p.tool_layers for p in PROFILES.values() if not p.read_only}
ENVIRONMENTS.update({name: (name,) for name in ("portable", "xcodes", "python", "mas", "rust")})
DECLARATIONS = {name: profile_defaults(name) for name in {"agents"}.union(*ENVIRONMENTS.values())}


def compose(modules, declarations=DECLARATIONS):
    tools = {}
    for name in modules:
        overlap = tools.keys() & declarations[name].keys()
        if overlap:
            raise ValueError(f"Duplicate tools in {name}: {sorted(overlap)}")
        tools.update(declarations[name])
    return tools


TOOLS = {profile: compose(modules) for profile, modules in ENVIRONMENTS.items()}
# Focused installers share declarations with full machine profiles.
for name in ("bun", "opencode", "arbitre", "yt-dlp", "codex", "claude", "grok", "agy", "github:nanoxd/skl"):
    group, = (data for data in DECLARATIONS.values() if name in data)
    TOOLS[name.split("/")[-1]] = {name: group[name]}
TOOLS["worker"] = {"node": DECLARATIONS["common"]["node"]}
TOOLS["workstation"] = {**TOOLS["worker"], "java": DECLARATIONS["workstation"]["java"],
                        **DECLARATIONS["desktop"]}
TOOLS["developer"] = {k: v for k, v in TOOLS["server"].items() if k not in ("bun", "opencode", "arbitre")}
RUST = tuple(TOOLS["rust"])
PROVIDERS = json.loads((CONFIG / "providers.json").read_text())
CASKS = {name: tool for tool, name in PROVIDERS["casks"].items()}
FORMULAE = PROVIDERS["formulae"]
COMMANDS = PROVIDERS["commands"]


# Declarations bootstrap wrote itself and has since changed. A file that still holds
# one is replaced. Anything else under that name is the owner's choice.
SUPERSEDED = {"tuist": (b'[tools]\ntuist = "latest"\n',),
              "node": (b'[tools]\nnode = "26"\n',),
              "python": (b'[tools]\npython = "3.15"\n',)}


def config_file(tool):
    base = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    name = executable(tool)
    return Path(os.getenv("MISE_CONFIG_DIR") or base / "mise") / "conf.d" / (
        "mas.toml" if name == "mas" else f"bootstrap-{name.replace('.', '-')}.toml")


def superseded(tool, rows):
    target = config_file(tool)
    return (tool in SUPERSEDED and not target.is_symlink() and target.is_file()
            and target.read_bytes() in SUPERSEDED[tool]
            # A selection made elsewhere wins over this file, so leave both alone.
            and all(Path((row.get("source") or {}).get("path", "")).resolve() == target.resolve() for row in rows))


def rust_crates():
    crates = {}
    for tool, data in TOOLS["rust"].items():
        if not re.fullmatch(r"cargo:[a-zA-Z0-9_-]+", tool):
            raise ValueError(f"Expected a Cargo crate for native recovery: {tool}")
        crates[tool.removeprefix("cargo:")] = json.loads(data.decode().split(" = ", 1)[1])
    return crates


def formulae(profile, exclude):
    # HTTP companions such as fzf-tmux ship with their parent formula.
    return {FORMULAE.get(tool, tool): tool for tool in profile
            if tool not in exclude and (tool in FORMULAE or not tool.startswith("http:"))}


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


def inspect_mise(*args, mise="mise", timeout=30, stderr=None):
    """Query the user's active configuration without activating missing tools."""
    return subprocess.check_output(
        [mise, *args], cwd=Path.home(), text=True, timeout=timeout, stderr=stderr,
        env=dict(os.environ, MISE_OFFLINE="1", MISE_INSTALL_MISSING_TOOLS="0"))


def global_tools():
    return json.loads(inspect_mise("ls", "--global", "--json"))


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
        registry = json.loads(inspect_mise("registry", "--json"))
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
    profiles = configuration(sys.platform, profile).tools
    tools = [tool for group in profiles for tool in TOOLS[group]]
    if profile == "production":
        # These former developer formulae were never in the production inventory.
        tools = [tool for tool in tools if tool not in (
            "http:ack", "http:rename", "http:create-dmg", "github:mattt/mdexclude",
        )]
    keys = selections(selected, tools)
    return [executable(tool) for tool in tools if tool not in keys or
            not all(row.get("installed") for row in selected[keys[tool]])
            or superseded(tool, selected[keys[tool]])]


def install(profile, preview, directory=None):
    install_groups((profile,), preview, global_tools(), directory)


def vendor_copy(name):
    # A mise shim outlives its version selection, so finding one proves nothing.
    found = (shutil.which(name), shutil.which(Path.home() / ".local/bin" / name))
    return any(path and Path(path).resolve().name != "mise" for path in found)


def reconcile(profile, preview, *, setup=False):
    settings = configuration(sys.platform, profile)
    if settings.read_only:
        raise ValueError("Production cannot install tools")
    groups = list(settings.tools)
    if sys.platform == "linux" and not shutil.which("skl"):
        groups.append("skl")
    # Antigravity belongs on every machine. Keep a copy from its own installer.
    # Mac setup installs it later with the other agent CLIs.
    if (sys.platform == "linux" or not setup) and not vendor_copy("agy"):
        groups.append("agy")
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
        if (not key or not all(row.get("installed") for row in selected[key])
                or superseded("python", selected[key])):
            import python_runtime
            python_runtime.install(selected)
            selected = global_tools()
    install_groups(groups, preview, selected)
    if not setup and not preview:
        # Hosts with Python already installed skip its installer above.
        import python_runtime
        if os.path.lexists(python_runtime.MISE_BIN / "python3"):
            python_runtime.launchers("just" in compose(groups, TOOLS))
            if python_runtime.MAC:
                python_runtime.login_bash(python_runtime.MISE_BASH)
                python_runtime.zshenv(python_runtime.MISE_SSH_ZSH)
        elif not python_runtime.MAC:
            python_runtime.tool_launchers()


def install_groups(groups, preview, selected, directory=None):
    modules = [module for group in groups for module in ENVIRONMENTS.get(group, ())]
    tools = compose(groups, TOOLS)
    home = Path.home()
    targets = {}
    replaced = set()
    missing = []
    keys = selections(selected, tools)
    for tool in tools:
        rows = selected.get(keys.get(tool))
        target = config_file(tool)
        if rows and superseded(tool, rows):
            replaced.add(target)
        elif rows:
            if not all(row["installed"] for row in rows):
                missing.append(keys[tool])
            continue
        # Dotfiles can seed mas.toml before offline discovery knows any releases.
        # Let mise resolve the declared version without replacing the file.
        if (tool == "mas" and not target.is_symlink() and target.is_file()
                and target.read_bytes() == tools[tool]):
            missing.append(tool)
            continue
        if target not in replaced and (target.exists() or target.is_symlink()):
            raise ValueError(f"Refusing to replace {target}")
        if target in targets:
            raise ValueError(f"{tool} and {targets[target]} both require {target}")
        targets[target] = tool

    if missing:
        subprocess.run(["mise", "install", *(["--dry-run"] if preview else []), *missing],
                       cwd=home, check=True)
    if targets:
        defaults = targets.values()
        # Limit bootstrap to the missing tools, without loading other user hooks.
        env = installer(CONFIG, MISE_ENV=",".join(modules))
        command = ["mise", "bootstrap", "--only", "tools", "--dry-run" if preview else "--yes"]
        if os.getenv("BOOTSTRAP_BACKEND") == "native":
            # Omarchy already requires mise, even without bootstrap support.
            command = ["mise", "install", *(["--dry-run"] if preview else [])]
        with tempfile.TemporaryDirectory() as scratch:
            # On fresh hosts let mise compose the checked-in environments.
            # For partial installs isolate just the missing declarations.
            if len(defaults) != len(tools) or any(group not in ENVIRONMENTS for group in groups):
                env["MISE_CONFIG_DIR"] = scratch
                env.pop("MISE_ENV")
                rows = [tools[t].split(b"\n", 1)[1] for t in defaults]
                (Path(scratch) / "config.toml").write_bytes(b"[tools]\n" + b"".join(rows))
            pipx = any(t.startswith("pipx:") for t in defaults)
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
            if any(t.startswith("npm:") or t == "amp" for t in defaults):
                runtimes.add("node")
            for runtime in sorted(runtimes):
                if runtime in defaults or (preview and keys.get(runtime) in missing):
                    continue
                binary = inspect_mise("which", runtime).strip()
                env["PATH"] = str(Path(binary).parent) + os.pathsep + env["PATH"]
            subprocess.run(command, cwd="/", env=env, check=True)
        if not preview:
            for target, tool in targets.items():
                target.parent.mkdir(parents=True, exist_ok=True)
                if target in replaced:
                    # The download took a while. Keep a pin the owner saved meanwhile.
                    if not superseded(tool, selected[keys[tool]]):
                        raise ValueError(f"Concurrent change in {target}")
                    staged = target.with_suffix(".tmp")
                    staged.write_bytes(tools[tool])
                    os.replace(staged, target)
                    continue
                with target.open("xb") as stream:
                    stream.write(tools[tool])

    if not preview:
        ensure_shims(home, data_dir(home), commands(tools), directory)


def audit_bun(name, binary):
    home = Path.home()
    data = data_dir(home)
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
    try:
        path = inspect_mise("which", name, mise=mise, timeout=15, stderr=subprocess.DEVNULL).strip()
    except subprocess.CalledProcessError:
        return None
    return Path(path) if path else None


def binaries(names):
    """Use active bin directories only. Ask mise for ambiguous or absent names."""
    paths = {}
    try:
        rows = json.loads(inspect_mise("bin-paths", "--json", stderr=subprocess.DEVNULL))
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
