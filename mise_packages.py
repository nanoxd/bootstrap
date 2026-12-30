"""Preview packages or install the selected profile with mise."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from mise_env import isolated

import mise_tools
import recovery
import repositories
from profiles import configuration, selected_profile

ROOT = Path(__file__).resolve().parent / "provisioning"
MINIMUM = (2026, 12, 15)
SWITCHBLADE = "brew-cask:anomalyco/tap/switchblade"
APPS = {
    SWITCHBLADE: "/Applications/Switchblade.app",
    "brew-cask:chatgpt": "/Applications/ChatGPT.app",
    "brew-cask:ardia": "/Applications/Ardia.app",
    "brew-cask:grok-bot": "/Applications/Grok Bot.app",
    "brew-cask:rex-app@snapshot": "/Applications/Rex.app",
}


def supports_switchblade():
    # Darwin 24 is macOS Sequoia, the minimum supported by the vendor cask.
    host = os.uname()
    return host.machine == "arm64" and int(host.release.split(".")[0]) >= 24


def supported_version(version, minimum=MINIMUM):
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
    return bool(match and tuple(map(int, match.groups())) >= minimum)


def package_env(platform, profile, path, preview=False):
    settings = configuration(platform, profile)
    names = list(settings.packages)
    # Missing mise environments otherwise silently select an incomplete profile.
    for name in names:
        if not (ROOT / "packages" / f"config.{name}.toml").is_file():
            raise ValueError(f"Missing package environment: {name}")
    if settings.read_only:
        return ",".join(names)
    if platform == "linux":
        if not shutil.which("cargo", path=path):
            names.append("install-rust")
    elif preview:
        names.extend(("bundle", "receipts"))
        for key, app in APPS.items():
            if key == SWITCHBLADE and not supports_switchblade():
                continue
            if not Path(app).is_dir():
                names.append("install-" + key.split(":")[1].split("/")[-1].split("@")[0])
        names.append(openssl_env(path))
    return ",".join(names)


def openssl_env(path):
    if shutil.which("brew", path=path):
        prefix = subprocess.check_output(["brew", "--prefix"], text=True,
                                         env=dict(PATH=path, HOME=str(Path.home()), HOMEBREW_NO_AUTO_UPDATE="1"))
        link = Path(prefix.strip()) / "opt/openssl"
        if link.is_symlink() and link.exists():
            name = link.resolve().parent.name
            if name in ("openssl@3", "openssl@4"):
                return name.replace("@", "-")
    return "openssl"


def core_formula(name):
    return "/" not in name and name not in ("openssl", "mise", "mas", *mise_tools.MAC_DEVELOPER)


def split_bundle(source, group):
    """Keep Homebrew receipts and native recovery declarations intact."""
    # Leave unmirrored Brewfile additions with Bundle until their mise entry lands.
    manifest = (ROOT / "packages" / f"config.{group}.toml").read_text().splitlines()
    managed, native = [], []
    taps = {name.rsplit("/", 1)[0] for name in (*mise_tools.BREW_TOOLS, *mise_tools.CASKS) if "/" in name}
    skip = tuple([f"tap '{tap}'," for tap in taps] + [f"cask '{name}'" for name in mise_tools.CASKS])
    for line in source.splitlines():
        if line.startswith(skip):
            continue
        if line == "brew 'mas'" or line.startswith("mas '"):
            continue
        # The receipt pilot is filtered only after a successful apply.
        # Keep casks, aliases and mise itself in Bundle.
        match = re.fullmatch(r"brew '([^']+)'(?:, trusted: true)?", line)
        if match:
            key = f"brew:{match[1]}"
            if match[1] in mise_tools.BREW_TOOLS:
                continue
            if core_formula(match[1]) and f'"{key}" = {{}}' in manifest:
                managed.append(key)
                continue
        native.append(line)
    return managed, "\n".join(native) + "\n"


CASK_COMMANDS = {
    "maestral": (Path("/opt/homebrew/bin/maestral"), Path("/Applications/Maestral.app/Contents/MacOS/maestral-cli")),
    "android-studio": (Path("/opt/homebrew/bin/studio"), Path("/Applications/Android Studio.app/Contents/MacOS/studio")),
    "fork": (Path("/opt/homebrew/bin/fork"), Path("/Applications/Fork.app/Contents/Resources/fork_cli")),
    "hammerspoon": (Path("/opt/homebrew/bin/hs"), Path("/Applications/Hammerspoon.app/Contents/Frameworks/hs/hs")),
}


def check_cask_commands(apps):
    for app in CASK_COMMANDS.keys() & set(apps):
        link, target = CASK_COMMANDS[app]
        if not os.access(link, os.X_OK) or link.resolve() != target.resolve():
            raise ValueError(f"Check {link} before continuing. Expected the {app} cask command at {target}")


def supports_receipts(version):
    match = re.match(r"Homebrew (\d+)\.(\d+)\.(\d+)", version)
    return bool(match and tuple(map(int, match.groups())) >= (6, 0, 22))


def install(platform, profile, run, dry_run, receipts=False, changes=None):
    def apply(manager, name):
        run(name, ["packages", "apply", "--manager", manager, "--dry-run" if dry_run else "--yes"])

    if platform == "linux":
        subprocess.run(["pacman", "-Q", "omarchy"], check=True, stdout=subprocess.DEVNULL)
        apply("pacman", None)
        return

    if os.uname().machine != "arm64":
        raise ValueError("Use the native backend on Intel Macs")
    for filename in ["Brewfile"] + (["Brewfile.personal"] if profile == "personal" else []):
        group = "macos" if filename == "Brewfile" else "personal"
        managed, native = split_bundle(recovery.brewfile(filename, ROOT.parent), group)
        try:
            if managed:
                apply("brew", group)
        except subprocess.CalledProcessError:
            if changes is not None or filename == "Brewfile" or dry_run:
                raise
            print("Some personal mise packages failed. Retry make brew.", file=sys.stderr)
        # mise can install librsvg without registering its GdkPixbuf SVG loader.
        if "brew:librsvg" in managed and (changes is None or "brew:librsvg" in changes):
            if dry_run:
                print("brew postinstall librsvg")
            else:
                subprocess.run(["brew", "postinstall", "librsvg"], check=True,
                               stdin=subprocess.DEVNULL)
        if receipts:
            apps = recovery.receipt_casks(group)
            if apps:
                try:
                    apply("brew-cask", group + ",receipts")
                except subprocess.CalledProcessError:
                    if group == "macos" or dry_run:
                        raise
                    print("Some personal casks failed. Retrying with Bundle.", file=sys.stderr)
                    apps = []
                if apps and not dry_run:
                    installed = subprocess.check_output(["brew", "list", "--cask"], text=True).split()
                    if not set(apps).issubset(installed):
                        print("Missing cask receipts. Retrying with Bundle.", file=sys.stderr)
                        apps = [app for app in apps if app in installed]
                    check_cask_commands(apps)
                native = "".join(line for line in native.splitlines(True)
                                 if line.strip() not in {f"cask '{app}'" for app in apps})
        if dry_run:
            print(f"Remaining {filename} entries for Homebrew Bundle:")
            print(native)
            continue
        bundle = ["brew", "bundle", "--verbose", "--file=-"]
        if changes is not None:
            bundle.append("--no-upgrade")
        result = subprocess.run(bundle, input=native, text=True)
        if result.returncode:
            if changes is not None or filename == "Brewfile":
                raise subprocess.CalledProcessError(result.returncode, result.args)
            print("Some personal apps failed. Check App Store sign-in and retry make brew.",
                  file=sys.stderr)


def store_env(mise, env):
    # Packages normally run before tools. Resolve mas first on a fresh Mac.
    config = ROOT / "appstore"
    env = dict(env, MISE_CONFIG_DIR=str(config), HOME=str(Path.home()))
    if not Path("/Applications/2Do.app").is_dir():
        env["MISE_ENV"] = "store-2do"

    # Resolve the global shim outside the isolated package environment.
    binary = mise_tools.tool_binary(mise, "mas")
    if binary:
        env["PATH"] = str(binary.parent) + os.pathsep + env["PATH"]
    return env


def app_store(mise, action, env):
    def invoke(*args):
        subprocess.run([mise, *args], env=store_env(mise, env), cwd="/", check=True)

    if action == "apply":
        if pending(mise, store_env(mise, env)):
            invoke("bootstrap", "packages", "apply", "--manager", "mas", "--yes")
    elif action == "install":
        try:
            try:
                mise_tools.install("mas", preview=False)
            except (OSError, ValueError) as error:
                print(f"Could not set up mas for login shells: {error}", file=sys.stderr)
            invoke("bootstrap", "packages", "apply", "--manager", "mas", "--yes")
        except subprocess.CalledProcessError:
            print("App Store setup failed. Check sign-in and retry make brew.", file=sys.stderr)
    elif action == "dry-run":
        invoke("bootstrap", "packages", "apply", "--dry-run")
    else:
        invoke("bootstrap", "status")


def missing_dotfiles(profile):
    import dotfiles
    if not dotfiles.REPO.exists() and not dotfiles.REPO.is_symlink():
        return ["~/.dotfiles"]
    dotfiles.validate_state()
    files = dotfiles.entries(dotfiles.REPO, dotfiles.HOME, sys.platform, profile)
    return ["~/" + str(p.relative_to(dotfiles.HOME)) for p in dotfiles.check(files)]


def read_plan(mise, env, *, detailed=False):
    command = [mise, "bootstrap", "plan", "--unprivileged", "--json"]
    if detailed:
        command.append("--detailed-exitcode")
    result = subprocess.run(command, cwd="/", env=env, stdout=subprocess.PIPE)
    if not detailed:
        result.check_returncode()
    try:
        plan = json.loads(result.stdout)
        if not isinstance(plan, dict):
            raise ValueError("Expected a mise plan object")
    except ValueError:
        if not detailed:
            raise
        return None, 1
    return plan, result.returncode


def pending(mise, env):
    plan, _ = read_plan(mise, env)
    changes = set()
    for row in plan["resources"]:
        if row["action"] == "noop":
            continue
        if row["action"] != "create":
            raise ValueError("Review package changes with make plan before applying")
        changes.add(row["id"]["name"])
    return changes


def production_helper(name, prefix=Path("/opt/homebrew")):
    """Accept existing Homebrew fzf scripts only when identical to the pinned files."""
    if name not in ("fzf-tmux", "fzf-preview.sh"):
        return False
    binary = prefix / "bin" / name
    if not binary.is_file() or not os.access(binary, os.X_OK):
        return False
    if not binary.resolve().is_relative_to((prefix / "Cellar/fzf").resolve()):
        return False
    spec = mise_tools.DECLARATIONS["macos"]["http:" + name]
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    return f'checksum = "sha256:{digest}"'.encode() in spec


def plan_scopes(mise, env, names, profile, *, routine=False):
    settings = configuration(sys.platform, profile)
    section = settings.service
    scopes = {"packages": dict(env, MISE_ENV=names)}
    if not routine:
        scopes[section] = dict(env, MISE_CONFIG_DIR=str(ROOT / "resources"), MISE_ENV=section)
    if sys.platform == "darwin" and profile == "personal":
        from cli_installs import T3, t3_env
        scopes["appstore"] = store_env(mise, env)
        if not T3.installed():
            scopes["t3"] = t3_env()
    return scopes


def changes_only(plans):
    for scope, plan in plans.items():
        if plan is None:
            yield f"{scope}: unavailable"
        elif "missing" in plan:
            for item in plan["missing"]:
                yield f"{scope}: missing {item}"
        else:
            for row in plan["resources"]:
                if row["action"] != "noop":
                    yield f"{scope}: {json.dumps(row, ensure_ascii=False)}"


def show_changes(plans):
    lines = list(changes_only(plans))
    print("\n".join(lines) if lines else "No pending resource changes.")


def drift(mise, env, names, profile, *, summary=False):
    scopes = plan_scopes(mise, env, names, profile)
    plans = {}
    code = 0
    for name, settings in scopes.items():
        plans[name], result = read_plan(mise, settings, detailed=True)
        if result not in (0, 2):
            code = 1
        elif result == 2 and not code:
            code = 2
    production = profile == "production"
    if production:
        apps = ["/Applications/OrbStack.app", "/Applications/Screens Connect.app"]
        missing = [app for app in apps if not Path(app).is_dir()
                   and not (Path.home() / "Applications" / Path(app).name).is_dir()]
        plans["external_apps"] = {"missing": missing}
        if missing and not code:
            code = 2
        profile = "server"
    for name, inspect in (("tools", mise_tools.missing_tools), ("dotfiles", missing_dotfiles)):
        try:
            missing = inspect(profile)
            if production and name == "tools":
                missing = [tool for tool in missing if not production_helper(tool)]
            plans[name] = {"missing": missing}
            if missing and not code:
                code = 2
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print(f"{name}: {error}", file=sys.stderr)
            plans[name] = None
            code = 1
    if summary:
        show_changes(plans)
    else:
        print(json.dumps(plans))
    return code


def record_drift(profile, code):
    # Never persist the plan, checkout paths or command output for Fleet.
    directory = Path.home() / ".local/state/bootstrap"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    receipt = {"profile": profile, "status": {0: "clean", 2: "drift"}.get(code, "unknown"),
               "checkedAt": time.time_ns() // 1_000_000}
    if profile != "production":
        receipt["repositories"] = repositories.health()
    with tempfile.NamedTemporaryFile(dir=directory, mode="w", delete=False) as temp:
        json.dump(receipt, temp)
    os.replace(temp.name, directory / "drift.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("drift", "setup", "plan", "status", "apply", "install", "dry-run"))
    parser.add_argument("--scope", choices=("routine", "full"))
    parser.add_argument("--record", action="store_true", help="Save the latest drift result for Fleet")
    args = parser.parse_args()
    if args.record and args.action != "drift":
        parser.error("--record requires drift")
    profile = selected_profile()
    code = 1
    try:
        code = execute(args, profile)
        return code
    finally:
        if args.record:
            record_drift(profile, code)


def execute(args, profile):
    if profile == "production" and args.action not in ("plan", "drift"):
        raise ValueError("Production is read-only. Use make plan or make record-drift.")
    if args.action == "setup" and sys.platform == "linux":
        return mise_tools.reconcile(profile, preview=False, setup=True)
    path = os.environ["PATH"]
    if sys.platform == "linux":
        path += ":" + ":".join(str(Path.home() / p) for p in
                               (".local/share/mise/shims", ".local/bin", ".cargo/bin"))
    names = package_env(sys.platform, profile, path, args.action in ("drift", "plan", "status", "apply"))
    mise = shutil.which("mise", path=path)
    if not mise:
        raise ValueError("Install mise 2026.12.15 or newer")
    env = isolated(ROOT / "packages", PATH=path, HOMEBREW_NO_AUTO_UPDATE="1", HOMEBREW_NO_ANALYTICS="1")
    version = subprocess.check_output([mise, "--version"], cwd="/", env=env, text=True)
    if not supported_version(version):
        raise ValueError("Install mise 2026.12.15 or newer")

    if args.action == "drift" or profile == "production":
        code = drift(mise, env, names, profile, summary=args.action == "plan" and os.getenv("VERBOSE") != "1")
        return 0 if args.action == "plan" and code == 2 else code

    def run(group, command):
        subprocess.run([mise, "bootstrap", *command], cwd="/",
                       env=dict(env, MISE_ENV=group or names), check=True)

    changes = None
    if args.action == "apply":
        import dotfiles
        if (dotfiles.STATE.is_symlink() or not (dotfiles.STATE / "active").is_file()
                or not dotfiles.REPO.is_dir()):
            raise ValueError("Run make install or finish dotfile migration before make apply")
        # Reject foreign links and conflicting local files before installing software.
        missing = missing_dotfiles(profile)
        changes = pending(mise, dict(env, MISE_ENV=names))
        if missing:
            dotfiles.main("dotfiles")

    if args.action in ("install", "setup", "dry-run", "apply"):
        receipts = (sys.platform == "darwin" and
                    supported_version(version, (2026, 12, 21)) and
                    supports_receipts(subprocess.check_output(["brew", "--version"], text=True)))
        if changes is None or changes:
            install(sys.platform, profile, run, args.action == "dry-run", receipts, changes)
    elif args.action == "plan":
        command = [mise, "bootstrap", "plan", "--unprivileged"]
        scopes = plan_scopes(mise, env, names, profile, routine=args.scope == "routine")
        if sys.platform == "darwin":
            from cli_installs import selected
            for app in selected(profile):
                if app.stage == "apps" and app.name != "t3-code" and not app.installed():
                    print(f"apps: missing {app.name}")
        if os.getenv("VERBOSE") == "1":
            for scope in scopes.values():
                subprocess.run(command, cwd="/", env=scope, check=True)
        else:
            show_changes({name: read_plan(mise, scope)[0] for name, scope in scopes.items()})
        if args.scope:
            import dotfiles
            if os.getenv("BOOTSTRAP_BACKEND", "mise") == "mise":
                mise_tools.reconcile(profile, preview=True)
            if (dotfiles.STATE / "active").is_file() or dotfiles.REPO.is_dir():
                dotfiles.main("dotfiles-plan")
        return
    else:
        env.update(MISE_OFFLINE="1", MISE_INSTALL_MISSING_TOOLS="0")
        run(",".join(n for n in names.split(",") if n != "bundle"), ["status"])
        resources = ("services",)
        if sys.platform == "darwin":
            resources = ("firewall", "user")
            agents = Path.home() / "Library/LaunchAgents"
            if (agents / "dev.nanoxd.sim-janitor.plist").exists():
                print("Retaining the existing sim-janitor label. Check with ./sim-janitor status.")
            else:
                resources += ("macos",)
        for section, modules in (
            ("tools", configuration(sys.platform, profile).tool_layers),
            ("resources", resources),
        ):
            print(f"Bootstrap {section} defaults", flush=True)
            subprocess.run([mise, "bootstrap", "status"], cwd="/", check=True,
                           env=dict(env, MISE_CONFIG_DIR=str(ROOT / section), MISE_ENV=",".join(modules)))
    if args.action in ("apply", "setup"):
        mise_tools.reconcile(profile, preview=False, setup=args.action == "setup")
    elif sys.platform == "darwin" and args.action == "install":
        mise_tools.install(profile, preview=False)
    if sys.platform == "darwin" and profile == "personal":
        if args.action == "dry-run":
            from cli_installs import T3, t3_install
            if not T3.installed():
                t3_install(preview=True)
        app_store(mise, "install" if args.action == "setup" else args.action, env)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except (ValueError, OSError) as error:
        sys.exit(str(error))
