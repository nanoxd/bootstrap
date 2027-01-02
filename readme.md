# Bootstrap

Reproducible macOS and Omarchy development environments.

Use `make install` for a new machine. It can change packages, configuration
and services. On a configured mise machine, select your profile and run
`make update` to fast-forward bootstrap and dotfiles, apply missing software and
dotfiles, and run `make check`. For an offline inventory use `make audit`.
To update only Python, run `make python` and verify with `make python-audit`.

**Upgrading from the old update target**. Run `git pull --ff-only` separately
before your first `make update`. Make reads its recipe before pulling, so an
older checkout will still run a full install if you start with `make update`.

## Apply changes on a configured machine

A successful install remembers the profile. On an existing personal Mac run
`make remember-profile BOOTSTRAP_PROFILE=personal` once. On an Omarchy
workstation use `make remember-profile OMARCHY_PROFILE=workstation`.
Explicit profile overrides apply to one invocation unless installing or
saving the profile. Production remains read-only.

```sh
make plan
make apply
make check
```

The Mac default is `server`. On Omarchy set `OMARCHY_PROFILE=workstation`
or use the `worker` default. Run `make apply` after pulling or editing
the manifests. It uses the current checkout and requires mise and an
active dotfiles deployment. For a new machine use `make install`.

Use `make plan-full` for setup resources and `VERBOSE=1` for unchanged entries. Apply is limited to missing software
and managed dotfiles. It checks package plans before installing, skips clean
package groups, uses Bundle without upgrades, repairs tool shims and
refreshes the Fleet drift receipt. Existing global selections win. Removal,
update or unknown actions in the package plan require review. Apply leaves
preferences, accounts, repositories, firewall and services to their dedicated
targets or full setup. It never initiates a cleanup. A failed run may have
installed some items. Resolve the reported conflict and run it again.

Use `make check` to run both checks together and reuse successful audit results.
Use `make verify` for shell and runtime checks and `make audit` for the
offline inventory. On a Mac, an SSH session can't open the login keychain
or reach the 1Password app, so `make verify` marks those account checks
`UNCONFIRMED` there. They don't fail the run. Repeat it in a desktop session to
settle them. The commit signing check makes a real signature, which works over
SSH when the key has no passphrase. Review any remaining drift with `make plan-full`. A successful
apply can still report drift in resources outside its scope.

## Add a command-line tool

Add one line such as `watchexec = "latest"` under `[tools]` in the matching
file in `provisioning/tools/`. Choose the narrowest scope that fits.

| Scope | File |
| --- | --- |
| All machines | `config.portable.toml` |
| All Macs using mise | `config.macos.toml` |
| Personal Macs only | `config.personal.toml` |
| All Omarchy hosts | `config.omarchy.toml` |
| Omarchy workstations only | `config.workstation.toml` |

Use one literal assignment per line. Quote backend-qualified names.
A matching command name needs no additional metadata. For a different
executable name or companion binaries, list them under `commands` in `providers.json`.
Native Mac recovery derives formulae from the tool profiles. Keep
standalone exceptions in the Brewfiles and Linux packages in pacman. Map differing
Homebrew names under `formulae` in the same file. The offline audit reads the active
mise tool profile directly. Use `zupg` for upgrades.

## Defaults and recovery

Apple Silicon Macs and Omarchy use mise 2026.12.15 or newer for supported
packages, offline audit checks and optional Mac preferences. The installer
gets missing mise from Homebrew or pacman before applying packages. On
Omarchy it also ensures system Python is present. The audit never installs
prerequisites. If mise is too old, update it through its package manager
or select the native path. Intel Macs retain the native Make targets.

```sh
BOOTSTRAP_BACKEND=native make audit     # inspect with the original checks
BOOTSTRAP_BACKEND=native make install   # retry with the original installers
```

Native mode still uses mise for development runtimes. It leaves installed
packages in place. You can override one stage with `PACKAGE_BACKEND`,
`AUDIT_BACKEND` or `MACOS_BACKEND`. Each accepts `native` or `mise` and
takes precedence over `BOOTSTRAP_BACKEND`. Omit overrides to return to the
default. Package failures stop the base install so you can correct them
before rerunning. Personal app failures remain best effort.

## Bun

Both platforms use mise for `bun` and `bunx`. Run `make bun` to install
the global selection or default to 1.5.0 when none is configured. On macOS,
bootstrap links both mise shims into `~/.local/bin` for noninteractive
login shells and Fleet. Project pins still apply. Existing unrelated files
are left in place and reported as conflicts.

`make bun-audit` checks the mise binaries, shims and macOS links offline.
Bootstrap leaves existing Homebrew copies linked for programs that call
them by absolute path.

## Python

Mise installs Python 3.15 and exposes `python`, `python3`, `pip` and `pip3`
through a dedicated shim directory in login Zsh, Fish, Bash and uwsm.
Fish keeps an active virtual environment first and leaves Fleet's fixed
`~/.local/bin/python3` link intact. Omarchy SSH uses mise shims directly.
These commands, `just`, `node`, `npm` and `npx` are small launchers rather than
links to mise shims.
Under the usual home they run the shim. When a test fixture moves `HOME`, they
look up the selected version with the owner's mise state and leave the fixture's
environment alone. That lookup never installs a missing project version.
`make python` and `make apply` replace the earlier links. `make python-audit`
checks that the launchers start with a moved `HOME`.
`ssh host command` under Zsh reads only `~/.zshenv`, so bootstrap adds a block
there with the same order, then mise's own shims. It does nothing outside SSH or
when `~/.local/bin` is already on `PATH`.
Project selections still apply. Bootstrap itself
uses system Python. Existing uv binaries stay in place for native recovery.
An Omarchy machine whose mise only links to uv's Python keeps it until `make python`
selects the pinned version in mise. `make apply` alone doesn't switch it, and plain
shims for `node` and `just` fail there when `HOME` moves. Only the verified
`bootstrap-uv` global alias is switched, and uv stays installed as a tool.
Other incompatible global selections stop installation for review.
Run `make python-audit` to check both Python commands from a clean login PATH.

## Developer tools

Each machine profile batches its missing developer tools, OpenCode and Bun into one
`mise bootstrap --only tools` run. Use `make opencode` for just the OpenCode CLI on macOS or Omarchy. Existing mise pins are preserved.
Full mise setup and `make apply` share profile tool installation, including Rust utilities on Macs. Early Xcodes, Python login integration and App Store sign-in keep separate steps.

### OpenCode with Vercel Token Pass

After bootstrap, run `make opencode-token-pass` in a terminal on each Mac or
Omarchy machine. Sign in to Vercel and select the team with your active pass.
Review the proposed files before accepting. The [Token Pass setup](https://vercel.com/i/token-pass-use-cases)
creates a key restricted to eligible models. Requests stop when the pass runs out.
Routine installs and updates skip this interactive step.

On Omarchy, OpenCode stores the key in `~/.config/opencode/opencode.json`.
Keep that file and its backups private and out of Git. On macOS, accept Keychain
storage and start a fresh Fish shell to load the key through
`~/.config/fish/conf.d/vercel-token-pass.fish`. Run `opencode models` to check
that Vercel appears. The list includes models outside the pass.

### Shared tools

Both Mac and Omarchy profiles use the portable defaults for uv (including
uvx), ShellCheck, cargo-nextest, StyLua, hyperfine, bat, delta, fd, jq, CMake
and just. The common tools include Lazygit, fzf, eza, Starship and zoxide.
Omarchy keeps its base pacman packages for shell startup and recovery.
Macs also load the macOS
profiles in `provisioning/tools/`, plus Go (including gofmt) and skl.
These include wget, mosh (including mosh-client and mosh-server), aria2 (aria2c), Gifsicle (including gifdiff), Forgejo CLI (`fj`), GitHub CLI, HTTPie, Playwright CLI, Xcodes, Neovim, AWS CLI, Pi, ripgrep, tree-sitter, restic, yt-dlp,
fzf, zoxide, Starship, Sheldon and eza. Bootstrap preserves existing global
selections and leaves Homebrew copies in place.
Macs use age and age-keygen for Fleet’s Tome enrollment.
Macs use the XcodeBuildMCP npm package for the server and doctor commands.
Macs use npm’s `@sentry/cli` v4 for both `sentry` and `sentry-cli`.
Personal Macs also get Tuist and tealdeer (`tldr`). Existing Fleet pins take precedence.
Xcodes runs before Xcode selection. Node supplies npm and npx for login shells and Playwright CLI,
and uv installs HTTPie with managed Python. Use `make brew` on Mac or `make runtimes` on Omarchy to install them.
Both Mac backends use mise for yt-dlp because its Homebrew formula installs Deno. The default yt-dlp configuration enables Node for JavaScript challenges.
Native recovery retains the Homebrew formulae and Omarchy's pacman uv and just.

## Rust utilities and Omarchy runtimes

On macOS, `make rust` installs `cargo-whatfeatures` and `proximity-sort`
through the mise Cargo backend. Existing Cargo installations stay in place.
Login shells use the mise shims in `~/.local/bin`. The offline audit accepts
a Cargo receipt or a mise installation with an executable. Use
`BOOTSTRAP_BACKEND=native make rust` to install the same declared crates with Cargo.

On Omarchy, `make runtimes` installs Node 26 by default.
`OMARCHY_PROFILE=workstation make runtimes` also selects Temurin 21 and Go.
Both targets preserve global version choices, including versions that still
need installation. For unconfigured tools, bootstrap selects the corresponding
entries in `provisioning/tools/config.*.toml` and writes each to the user's mise
`conf.d` after installation. These defaults can be edited locally. Rerunning
bootstrap does not update existing selections. Preview with `make plan`.
Resolving new versions can require network access.

## Omarchy

After installing Omarchy, run the same curl command below as the desktop
user. Use the default worker profile or export `OMARCHY_PROFILE=workstation`
for Java 21, Go and PostgreSQL clients. The workstation audit also expects
an Android SDK with platform tools in ANDROID_HOME or ~/Android/Sdk.
Keep SDK licenses, T3 Code installation and account sign-ins under user
control. Start the T3 user service before installing Fleet. Private clones
require GitHub access and the credentials used by the repository manifest.

The Linux installer uses pacman for missing packages, keeps working Cargo
providers and uses mise for just and runtimes. It enables the Docker socket
if needed, applies agent configuration, syncs locked skills, installs omabox
if absent and runs the Fleet installer. It leaves existing desktop settings,
agent account wrappers and shell choices alone. Use the Omarchy updater
for system upgrades. The audit checks packages, commands and services.
Run `./omarchy audit` to inspect just the Linux prerequisites.

## Usage

On a fresh Mac, run:

```sh
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/nanoxd/bootstrap/main/install)"
```

For the personal profile, bootstrap first opens the [1Password download page](https://1password.com/downloads/mac/)
and waits for you to install it and sign in. If the app is already installed,
this step is skipped. The desktop app manages its own updates.

The `install` script takes care of Xcode Command Line Tools, clones (or
updates) this repo into `~/dev/bootstrap`, and then runs `make install`.
Before cloning, it uses [mise's headless installer](https://mise.jdx.dev/cli/bootstrap/macos/command-line-tools.html)
when available and verifies the tools before Git runs. The native backend
and Macs without a compatible mise use Apple's local installation dialog.
Over SSH, install mise first if the tools are missing. Full Xcode selection
and licensing stay in `setup`. Run the same command again to update. Override the clone location with `BOOTSTRAP_DIR`
if you want it somewhere else.

### Profiles

The bootstrap has two profiles, selected via `BOOTSTRAP_PROFILE`:

- `server` (default) — installs only the base `Brewfile`: CLI tools plus the
  apps every machine gets, like Chrome, Zed, Tailscale and Screens Connect.
  Both profiles install Switchblade from the vendor tap on Apple Silicon
  running macOS 15 or later. Existing Switchblade app bundles are preserved.
  Both also install SimSlim on Apple Silicon without starting its service. An
  installed copy is left at its version. Upgrade it with `brew upgrade simslim`.
- `personal` — also installs `Brewfile.personal`, which adds the rest of the
  casks and the Mac App Store apps

```sh
BOOTSTRAP_PROFILE=personal /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/nanoxd/bootstrap/main/install)"
```

From an existing checkout, pass it to make the same way:
`BOOTSTRAP_PROFILE=personal make`.

Run `make brew` for the selected Homebrew bundles and standalone apps.

Both profiles keep desktop Macs awake on AC power, turn off displays after
10 idle minutes, enable wake for network access and restart after power loss.
MacBooks and unrecognized models skip this step. Run `make desktop-power`
to reapply it or `make audit` to check it.

Apply optional system preferences with `make macOS`.
Use `BOOTSTRAP_PROFILE=personal make macOS` to keep the Dock visible. The
server profile enables auto-hide.

To preview the subset of preferences supported by mise, run
`make mise-macos-status` or `make mise-macos-dry-run`. Both accept
`BOOTSTRAP_PROFILE=personal`. Neither closes apps or changes preferences.

By default, `make macOS` reads `[bootstrap.settings.macos]` directly from
`provisioning/packages/config.macos.toml` and the optional `config.personal.toml` override. Personal
Macs keep the Dock visible. Servers hide it automatically. Two entries use
`host = "current"` for the trackpad and Image Capture. The script closes
System Settings and restarts affected apps. It retries the batch with
native writes if mise fails. Nested Finder keys and the CPU-dependent Xcode
limit stay native. For the 0.4 second Dock animation both providers use the
exact single-precision value macOS reads back so repeat runs leave it alone.
Use `MACOS_BACKEND=native` for native writes only. Package selection and
service installation are independent of this option.

It does exclude folders that churn but don't need indexing, such as caches,
toolchains, agent state and `~/dev`, from Spotlight with
[mdexclude](https://github.com/mattt/mdexclude). The list lives at the top of
`spotlight-exclusions`. Setup applies exclusions at the end so it includes
directories created by installers. For directories created later, rerun
`make spotlight-exclusions`.

### Audit an existing Mac

```sh
make audit                             # server profile
BOOTSTRAP_PROFILE=personal make audit   # base and personal together
```

The audit reads local Homebrew and Cargo records, checks setup files, runs
`skl doctor`, and compares Spotlight exclusions and optional macOS preferences.
The personal profile also checks App Store IDs, 1Password and repository paths.
Homebrew extras exclude known dependencies. An extra means the selected profile
doesn't declare it. Keep any extras you use.
If a formula has the right name but comes from a different tap, the audit
reports the other source and leaves the requested formula missing.
When the skills cache has errors, the audit compares the Xcode version in
the skills lock with the selected Xcode. Different releases can export
different skills. Check the selected Xcode before refreshing the lock.

Differences are informational. An incomplete audit exits nonzero and identifies
the unavailable checks. The audit doesn't install, update or remove anything.
It checks presence, without verifying package versions, repository contents,
running services or account access.

### Audit with mise on macOS and Omarchy

The audit checks the installer minimum mise version and uses offline JSON
status for package inventories in a temporary configuration. On macOS
it compares core formulae with Homebrew records and checks the 45 declared
preferences in one batch. Homebrew still supplies cask receipts, taps,
aliases and extras. Native checks cover the remaining preferences.
On Omarchy, mise checks pacman packages while the script still checks
commands and services. Python resolution runs with either backend.

Missing or conflicting inventory results, unavailable managers and invalid
responses fail the audit. Ordinary Mac drift remains informational. Missing
Omarchy prerequisites still fail. The audit never applies a mise plan.

### Preview and verify provisioning

Use `make plan` for routine software and dotfiles. Use `make plan-full` to
include setup resources. On macOS, the preview includes the Fish login shell,
the application firewall, the simulator janitor and missing personal repositories. On Omarchy it
checks the Docker socket only if neither the service nor socket is active.
The preview excludes native installers and optional Mac preferences.
Use `make verify` for the dotfiles and runtime checks after deployment.
Keep the same profile for planning, installation and verification.

The mise backend selects the checked-in environments under
`provisioning/resources/` directly. For example, `./mise-bootstrap user status`
checks the login shell without loading unrelated user or project settings.
Mac setup enables the application firewall through
`provisioning/resources/config.firewall.toml` without changing application
rules or other firewall options. The native backend and fresh Macs without
mise firewall support use `socketfilterfw` before installing Xcode. A failed
mise apply stops setup. Check with `./mise-bootstrap firewall status`.

Fish activation stays in the dotfiles. On personal Macs, `make repos`,
Fleet and the offline audit read `[bootstrap.repos]` from the private
`~/dev/agent-config/repos/config.toml`. Older checkouts can still use
`repos.tsv`. Bootstrap gives mise one isolated copy of the missing TOML
declarations. Existing paths, including broken symlinks, stay untouched.
If mise stops at a failed clone, bootstrap retries only missing paths
individually. TSV inventories and custom `DEV_DIR` destinations use individual
clones from the start. Use `./repos plan` for a preview. Native recovery
uses the same inventory with recursive Git clones.

### Check for drift

Run `/usr/bin/python3 -B mise_packages.py drift` for one JSON object containing
native mise plans for packages and the Mac firewall or Linux services.
Personal Macs include App Store apps and a missing T3 Code Nightly bundle.
Exit 0 means no changes, 2 means changes, and 1 means unknown state or an
error. Use the script directly to preserve these codes. Keep using `make plan`
and `make verify` for executable and shell checks. Drift also lists missing
global tools and managed dotfile targets. Installed user pins count as satisfied.
Conflicting dotfiles report unknown state and are never overwritten.

Before a rollout, run `make preflight` in the checkout on each machine. It fetches
`origin/main` and names every setup checkout that cannot fast-forward (bootstrap,
dotfiles, agent-config, t3-fleet and t3-ops, the last three if cloned), with its
host-only commits and uncommitted files. It exits 1 when a checkout is ahead,
diverged, off main, conflicting, missing or unreadable. Edits that don't collide
with incoming files are listed and don't block. It never changes a branch, index
or working file. Git failures include the command, exit status and diagnostic.
In an SSH session, if Git cannot prompt for HTTPS credentials for the Fleet
checkout on GitHub, preflight retries that fetch over SSH with strict host key
checking and no prompts. The saved origin stays unchanged. If both
attempts fail, the report includes both errors.
`make preflight PREFLIGHT_FLAGS=--cached` skips the fetch.

Add `--record` to save the latest result for Fleet. For example, run
`BOOTSTRAP_PROFILE=personal /usr/bin/python3 -B mise_packages.py drift --record`
on a personal Mac. The local receipt in `~/.local/state/bootstrap/drift.json` contains
profile, timestamp and status. Managed machines also report short revisions
and checkout states against cached origin/main refs. Only update fetches Git
refs. Ahead, diverged, off-main, missing and conflicting checkouts block updates.
No paths, diff content or branch names are sent. Production omits repository details.
Fleet does not run bootstrap. The mise package backend refreshes the receipt
after successful `make install` and `make verify` runs. Use `make record-drift`
to refresh it on demand. The raw drift command without the flag and the
offline audit leave the receipt alone.

Mise installs from `~/dev/bootstrap` schedule daily checks automatically.
Native recovery and alternate checkouts leave existing schedules alone.
To enable checks on an existing machine, run `BOOTSTRAP_PROFILE=personal make schedule-drift`
or `OMARCHY_PROFILE=workstation make schedule-drift` from `~/dev/bootstrap`.
Select `server` or `worker` for the corresponding headless profile. Rerun
after a profile change. The user LaunchAgent or systemd timer runs
`make record-drift` from that checkout. It can fetch metadata and never
applies the plan. Fleet flags results at least 48 hours old as stale.
To pause, use `launchctl disable gui/$(id -u)/dev.mise.bootstrap-drift`
and unload the agent with `launchctl bootout gui/$(id -u)/dev.mise.bootstrap-drift`,
or run `systemctl --user disable --now dev.mise.bootstrap-daily.timer`.

### Production Mac checks

On BMO, use `BOOTSTRAP_PROFILE=production make plan` and
`BOOTSTRAP_PROFILE=production make schedule-drift`. This profile checks core
packages, the firewall, server tools and dotfiles. Production omits the
Mac tools `ack`, `rename`, `create-dmg` and `mdexclude`. It checks OrbStack and
Screens Connect in both system and user Applications folders. It accepts
Homebrew fzf helpers when their checksums match the pinned mise downloads. Service uptime, backups and container health require separate
checks. The production profile rejects installation and apply targets.
Always specify the profile explicitly. The default Mac profile remains server.

### Preview package installation with mise

With mise 2026.12.15 or newer, compare the proposed package configuration
with the machine before installing.

```sh
make mise-plan                         # proposed changes
make mise-status                       # offline package, default tool and service status
make mise-dry-run                      # preview which installer handles each package
BOOTSTRAP_PROFILE=personal make mise-plan   # macOS
OMARCHY_PROFILE=workstation make mise-plan  # Omarchy
```

Mise reads `provisioning/packages/config.macos.toml` or
`config.omarchy.toml` directly. Personal and workstation profiles add
`config.personal.toml` and `config.workstation.toml` respectively.
The `bundle` environment includes Homebrew-managed packages in previews only.
The preview skips guarded casks when their apps exist and respects existing
Cargo providers on Omarchy. Mise runs without user or project
configuration and may fetch cask metadata. Neither target applies changes.

The dry run asks mise to preview package installation. On macOS it also
prints the remaining Homebrew Bundle declarations without evaluating them.
The plan and status targets inspect the full mirrored inventory, including
packages that stay with Homebrew. They follow an installed versioned OpenSSL
keg through its Homebrew opt link for OpenSSL 3 and 4.

On macOS, `make brew` uses mise to install Arbitre 3.2.0 on both profiles
unless you already have a global selection. Use `make plan` to preview the
selection. The Arbitre cask and tap are for native recovery only.

Mise installs missing unconditional first-party formulae. Homebrew
Bundle handles the [remaining exceptions](providers.md) so `brew list` and `make audit` can read their
receipts. Bundle also handles taps, trusted packages, OpenSSL,
and mise itself. If a tap you already have is too old to list a declared
package, bootstrap updates that tap first and leaves the others and Homebrew
alone. It skips a tap with local changes and says so. For a single install, run
`/usr/bin/python3 -B homebrew_taps.py owner/tap/name` before `brew install`.
On Apple Silicon with mise 2026.12.21+ and Homebrew
6.0.22+, mise installs Chrome, Zed and Iosevka Nerd Font. Personal Macs also get Mole, Firefox, IINA, LocalSend,
ImageOptim, KeepingYouAwake, Discord, Notion, Spotify, Fork, Hammerspoon,
Alfred, Bambu Studio, Claude, CleanShot, ForkLift, Itsycal, PrusaSlicer,
QuickLook Video, macUSB, Maestral and Android Studio this way. Bootstrap checks
the fork, hs, maestral and studio commands against their app bundles.
It writes Homebrew metadata and bootstrap verifies the receipts with
`brew list --cask`. Homebrew handles upgrades. Older versions and native
recovery use Bundle for these applications.

Add an unconditional first-party cask that supports receipt handoff once in
`provisioning/packages/config.macos.toml` or `config.personal.toml`. Use the
literal form `"brew-cask:example" = { env = "receipts" }`. Bundle recovery and
the offline audit read the same entries. Use `env = "bundle"` for installer hooks
and `env = "native"` for recovery alone. A qualified tap requires an explicit
`# trusted` marker. For apps that may already exist, use a unique install
environment and include the exact app path on the same line, as in
`"brew-cask:chatgpt" = { env = "install-chatgpt" } # /Applications/ChatGPT.app`.
Bootstrap reads these comments during planning, offline audit and Bundle
installation. Keep Switchblade restricted to Apple Silicon on Sequoia or later.

On personal Macs, [mise manages App Store apps](https://mise.jdx.dev/bootstrap/packages/mas.html)
from `provisioning/appstore/config.toml`. Bootstrap installs `mas` before applying
the app IDs. Both Mac profiles and Omarchy use the prebuilt GitHub release of
`skl` 0.5.1. Omarchy keeps an existing executable. These tools share the same
`provisioning/tools/` defaults as Rust utilities and Omarchy runtimes.
Existing global mise selections take precedence.
In `provisioning/tools/providers.json`, `commands` lists command names only for tools
with a renamed executable or companion commands. Put the primary command
first. Both the shim installer and the offline tool audit use this list.
The `formulae`, `casks` and `crates` sections map native providers for bootstrap and zupg.
Personal `make brew` also activates `mas` for login shells and links its mise
shim into `~/.local/bin`. It preserves existing tool selections and reports
conflicting commands without replacing them. An existing standalone 2Do
installation skips the store version. Keep the
native recovery mappings in `providers.json`. Personal package failures remain
best effort. On Omarchy, mise applies the selected pacman packages. Runtime,
service and standalone installer steps are unchanged.

Keep the native lists and `provisioning/` tables in sync for recovery and
audit checks. Use `{}` for any installed version and run `make test` to
verify parity.

### Agent skills

Run `make skills` for routine maintenance. It preserves the saved profile,
checks that the local agent-config installer supports `--skills-only`, runs
`skl sync`, mirrors shared skills and checks the result with `skl doctor`.
If sync fails after changing links, the installer still mirrors available
shared skills and the target reports the original failure.
Full setup warns and continues with Rust and simulator setup if skills fail.
It initializes the machine profile once. Use `skl profile set personal`
or `skl profile set server` to change it later.

The skills target also works on Linux with Git, tar, the
[skl release](https://github.com/nanoxd/skl/releases), the dotfiles manifest
and lock in `~/.config/skl`, and a current agent-config checkout in
`~/dev/agent-config`. The [native installer](#agent-preferences) builds on
first use. Run only `make skills` there. Linux uses `--locked`
by default. Use `make skills SKL_SYNC_FLAGS=--locked` on a Mac with cached
app exports to keep pins fixed. A fresh Mac needs a normal sync with Xcode
ready to export its skills.

Before the first sync on an existing machine, preview
`~/dev/agent-config/agent-config --skills-only --adopt-mirrors`.
Add `--apply` only after reviewing which provider links will be managed and pruned.

On a machine with existing manual skills, inspect `skl doctor` and preview
`skl sync --dry-run` first. Preserve independent skills and compare conflicting
copies before moving them aside. The shared manifest targets only
`~/.agents/skills`. The mirror step handles the provider directories.

### Development tools

After Homebrew and dotfiles are ready, bootstrap restores the Fish plugins
listed in the dotfiles with `make fish-plugins`, then runs `mise install` to install
Node from the global mise config. Homebrew may install another Node as a formula
dependency. The shell configuration gives mise's selected version precedence.

New Macs use mise for Codex CLI and Claude Code, and personal Macs also get the
Grok Build CLI (`grok`). Existing installations in
`~/.local/bin` keep their provider and updater. Use `mise upgrade --global`
for mise selections. Native recovery retains the standalone installers.
Every Mac and Omarchy machine gets the Antigravity CLI (`agy`). `make apply` and
`make update` add it where it is missing and keep an existing copy. BMO's production
profile never installs it. Native recovery on Macs uses the Homebrew cask.
Run `grok login` once to use a Grok subscription in the terminal. T3 Code does not
use this CLI. Sign in separately under Settings → Providers → Grok Build.
Mise installs uv. Native recovery uses Homebrew with a standalone fallback.

On personal Macs both backends install missing T3 Code Nightly directly from
the official GitHub release via mise macos-app. Existing bundles keep their
own updater and are never adopted. Refresh both architecture downloads in
`provisioning/t3/` together with their SHA-256 digests. Retry with
`BOOTSTRAP_PROFILE=personal make cli CLI_ITEM=t3-code`.

Both profiles include croc, Android command-line tools and Ardia. The personal
profile adds Amp Beta, macUSB, Meta Muse, Grok Bot, Rex snapshots and 2Do.
Bootstrap keeps existing copies of Ardia, Muse, Grok Bot, Rex and 2Do in
`/Applications`. On a fresh Mac, 2Do requires App Store access and a license.

### Standalone installers

Run all standalone installers for a profile or retry a single item.

```sh
make cli
BOOTSTRAP_PROFILE=personal make cli
make cli CLI_ITEM=codex
BOOTSTRAP_PROFILE=personal make cli CLI_ITEM=muse
```

The installer list in `cli_installs.py` also supplies the presence checks for
`make audit`. During full setup, the `early` stage uses an isolated mise Rust profile for stable Rust,
rust-analyzer, rustfmt and Clippy. Rustup keeps ownership of the default and
project overrides, so `zupg` continues to run `rustup update`. Native recovery
uses rustup directly. The `apps` stage runs from
`make brew` and includes Muse on personal Macs. The `tools` stage runs after
mise and installs Codex, Claude Code, Antigravity, the uv fallback and, on personal Macs, Grok Build. To retry a stage,
use `make cli CLI_STAGE=tools` with the appropriate profile.

Homebrew and Xcode setup, mise runtimes, Rust utilities and service
installation keep their own steps. Running `make cli` alone leaves those
steps and shell startup files untouched.

#### Meta Muse

`make muse` is a shortcut for installing only Muse without Homebrew. The installer gets a fresh
download URL from [Meta’s production feed](https://www.facebook.com/endo/release/appcast.xml?channel=production).
It verifies Meta’s signature before mounting the disk image, then checks the
app’s signature, bundle identifier and Gatekeeper assessment before moving it
to `/Applications`. Existing copies are left to Muse’s own updater.

### T3 Fleet

Both Mac profiles run `make t3-fleet` after simulator setup. Omarchy runs
it after checking the T3 CLI. Bootstrap uses its shared Python reader for the
`t3-fleet` entry from the private agent-config repository manifest. It clones
only that entry if missing and reuses an existing checkout with the same origin
without pulling. After updating the checkout, rerun the target.

Bootstrap runs `provision/build.sh` and then `provision/fleet-install --apply`.
Fleet selects the hub or collector by hostname, installs the launchd or
systemd jobs and writes `~/.local/bin/fleet-feedback`. Set `FLEET_CLI` to
override the detected T3 executable. A missing manifest entry skips the
build. An unregistered host skips installation. Other errors stop setup.

Use `provision/fleet-install` without flags in a built Fleet checkout to
preview the plan. A full Fleet install still runs Python release checks
and, on Macs, separate Python maintenance tools.

### Agent preferences

After GitHub authentication, bootstrap clones or updates the private
`nanoxd/agent-config` repo into `~/dev/agent-config` and applies it. This links
shared instructions and merges portable preferences while preserving local
settings. Existing files are backed up by its installer. Override the checkout
location with `AGENT_CONFIG_DIR` or rerun this step with `make agent-config`.

Bootstrap runs the native launcher with `--apply`. It leaves T3 preferences
alone. The launcher checks the committed installer sources, so a settings
edit can reuse the build. If the build is missing or stale, bootstrap runs
the checkout's `build.sh`. A failed build stops before applying changes.
Update old checkouts that only have `install.py`.

### Building the native installers

Both installers use Clang and [Blood 0.0.30](https://github.com/anomalyco/blood/releases/tag/v0.0.30).
[The build helper](blood-build) looks for a matching compiler first. On
Apple Silicon and Linux x86-64 or ARM64, it can download the pinned release
and verify its SHA-256 before extracting it under `~/.blood/toolchains`.
It leaves the default compiler alone. Fleet manages its own command links.
An existing `fleet-run` reserves capacity for the build.

The first build also fetches locked dependencies. Set `BLOOD_OFFLINE=1`
once the compiler and packages are cached. This setting applies to Blood.
Git updates and skill downloads still need their usual access.

### Git commit signing

Commits are signed with SSH, not GPG. `make install` sets this up, and it can
also run on its own:

```sh
make git-signing
```

The script is safe to re-run. It generates an ED25519 key if one is missing,
loads it into the macOS Keychain-backed SSH agent, registers the public key
with GitHub as both an authentication key and a signing key, adds it and the
shared signers below to `~/.ssh/allowed_signers`, and configures
`~/.gitconfig.local` to sign with it. Steps that are already done are skipped,
and existing GPG keys are left untouched.

`BOOTSTRAP_SSH_KEY` overrides the key path and `BOOTSTRAP_SSH_KEY_TITLE` skips
the prompt for the key's title on GitHub.

`provisioning/signing/allowed_signers` lists the public keys that sign commits
on every machine, so `git verify-commit` works wherever a commit was made.
`make signers` adds missing lines to `~/.ssh/allowed_signers` and points Git at
that file if nothing else does. It keeps lines only that machine has, never
changes a signing key, and runs in `make apply` and `make update`. `make audit`
fails when a shared signer is missing and names keys trusted on one machine only.
Add a key only with the owner's approval, and only if it is registered on their
GitHub account. Removing a line stops managing it and leaves it on machines that
already have it.

### GitHub access

Plain `git clone` of a private repository can fail while `gh repo clone` works.
SSH refuses an unknown host key when nobody can answer the prompt. HTTPS sends
whatever password the macOS Keychain has stored, which may be expired, or hangs
on a Keychain dialog. `make github-access` fixes both:

- It adds GitHub's published host keys to `~/.ssh/known_hosts`, for port 22 and
  for SSH over port 443.
- It makes the gh login answer for github.com and gist.github.com. Helpers for
  other hosts stay as they are, and stored passwords are ignored, not deleted.
- On a machine without an SSH key for GitHub, it sends `git@github.com:` URLs
  over HTTPS. Remove the `url.https://github.com/.insteadOf` setting if you add
  a key later.

It is safe to repeat and saves a dated `.bootstrap-` copy beside each file it edits. Preview
it with `make github-access-plan`. `make github-access-audit` works offline and
says whether SSH or HTTPS is broken. `make github-access-check` then clones a
private repository both ways, without prompts and with a time limit. Choose one
with `GITHUB_REPO=owner/name`. `make apply` and `make update` run the setup, and
`make audit` runs the audit.

### Simulator janitor

Many agents booting iOS Simulators can leave devices running for hours, and
their `diagnosticd` processes keep the load high. `make install` installs
`sim-janitor`, a LaunchAgent that runs one short pass every 5 minutes and shuts
down any booted simulator nothing has used for 30 minutes. It works for any
simulator, in the default device set and in XCTest's clone set, whatever
booted it. Use `make sim-janitor` to install or upgrade the command and its
LaunchAgent. `make sim-janitor-uninstall` removes both and keeps the log,
idle clocks, and lease files.

Launchd runs `~/.local/bin/sim-janitor run` directly. The installed executable
needs only the macOS system libraries and Xcode's simulator tools. The
checkout's `./sim-janitor` builds the same executable on demand. On Apple
Silicon, the build uses Blood 0.0.30 or downloads the pinned compiler into
`.build/` and checks its SHA-256. The first build also fetches the locked
`regex` dependency. Once cached, `BLOOD_OFFLINE=1` works for rebuilds.

Use `make sim-janitor-build` to build without installing, or
`make sim-janitor-test` to run the native checks and exercise the CLI and
installer with fake tools in temporary homes. Both Mac targets require
macOS 15 or later. For an Intel Mac, run `make sim-janitor-intel` on Apple
Silicon and copy `.build/sim-janitor-x86_64` to the Intel host. Set
`SIM_JANITOR_PREBUILT` to that file's absolute path when running the installer.

New mise installations use `dev.mise.sim-janitor`. Existing installations
keep their label to avoid scheduling duplicate passes. To change labels,
uninstall the old agent before reinstalling with the chosen backend.
Use `BOOTSTRAP_BACKEND=native make sim-janitor` to recover without mise
after uninstalling a mise agent. The five-minute interval, installed
executable and log paths are the same for both labels. The installer validates
the new binary before unloading a job and restores the previous files if
activation fails. `SIM_JANITOR_LOAD=0` writes files without calling launchd.

A device is in use while a process other than the simulator's own names its
UDID (xcodebuild, `xcrun simctl`, maestro, agent-device) or its exact name in an
xcodebuild `-destination`, while a debugger is attached to something running on
it, while an agent-device session that was active in the last 2 hours holds it,
or while a lease is held. An app or test runner launched on it counts as use
for the next 30 minutes:

```sh
sim-janitor lease <UDID> -- xcodebuild test -destination id=<UDID> ...
sim-janitor status            # what is booted, who owns it, what a pass would do
sim-janitor run --dry-run     # log what would be shut down
touch ~/.agents/sim-janitor.pause   # pause it; delete the file to resume
```

For a disposable test run on a private device in the default set, prefix
the lease command with `SIM_JANITOR_QUICK_RELEASE=1`. A successful run
makes the device eligible for shutdown on the first pass after two idle
minutes, usually within two to seven minutes of completion. Another owner,
a newer app launch, a new boot or a regular lease restores the normal grace.
The leased command does not inherit the setting. All ownership checks still
apply, including the final check under the exclusive lock.

Set `SIM_JANITOR_GRACE_MINUTES` to change the grace period and
`SIM_JANITOR_SESSION_IDLE_MINUTES` to change how long a quiet agent-device
session keeps its device. Both `status` and `run` accept `--grace-minutes N`
and `--session-idle-minutes N`. Each pass logs to
`~/Library/Logs/sim-janitor.log` and keeps idle clocks and retry history in
`~/Library/Caches/sim-janitor/state.json`. A dry run logs its decisions and
leaves that history alone.

Before each shutdown, the janitor locks the device and every possible source
of an XCTest clone. It checks the device list, processes, claims, and pause
file again under those locks. An incomplete check or changed set of sources
defers the device to a later pass. The only device change it requests is
`xcrun simctl shutdown` on a booted device. A timeout stops only the command
it started. A lease that waited for a shutdown reports the outcome on stderr
and runs its command anyway.

Some use looks idle: a simulator someone uses by hand in Simulator.app with no
tool attached, an Xcode run or test longer than 30 minutes without the
debugger, or a long `maestro test` without `--device`. Hold a lease or pause
the janitor for those.

## Customization

The scripts as is favor my needs. To avoid installing packages you don't need,
I'd recommend dumping out your own configurations on your existing PC.

### Brew

`brew bundle` ships with Homebrew and reads dependencies from a `Brewfile`.
To snapshot your current setup:

```sh
brew bundle dump --file=./Brewfile.snapshot
```

### Dotfiles

All profiles use mise for dotfiles, including native package recovery. Use a [dotfiles](https://github.com/nanoxd/dotfiles) checkout
with `deploy/config.toml` in `~/.dotfiles`. The update target checks both main branches against origin/main before merging either. Conflicting edits and local commits stop the update. Use make apply for local development.
Use mise 2026.12.16 or newer. The pilot TSV alone is insufficient. Install
the matching dotfiles release first and leave existing local edits intact.
Bootstrap validates the selected TOML files, then runs mise with those
files directly from the checkout using `MISE_CONFIG_DIR`. Shared editor settings apply
to Macs and workstations. GUI settings apply to personal and workstation
profiles. Untracked files in mixed directories stay local. Set `BOOTSTRAP_PROFILE` (server or personal)
or `OMARCHY_PROFILE` (worker or workstation) consistently across commands.

For a fresh machine, `make install` clones the checkout
if missing. For an existing home with real directories, run `make dotfiles-plan`
then `make dotfiles`. Resolve conflicting files and foreign links yourself.
A successful install or migration selects mise on later bootstrap runs.
`make dotfiles-audit` checks the selected targets offline. Seeded files may
differ. Changing profiles never prunes files.

Before and after a restart, use the same profile to verify the running tools.
For a personal Mac, run `BOOTSTRAP_PROFILE=personal make dotfiles-verify`.
The command checks the deployment, runs the Python and Bun audits, starts
shells and selected tools, and checks for changes to managed paths and Git
status during the run. It previews a repeat apply without deploying files.
Missing or broken managed paths are named individually and the other checks still run.
A failed check returns a nonzero exit code. Review skipped checks separately.

Verification uses the network for GitHub access and for AWS identity when
a credentials file, access key or profile is present. Use `make dotfiles-audit`
for an offline check. The 1Password check lists registered accounts without
opening the vault. The tmux check parses configuration without running plugins.
Neovim starts with automatic plugin installation and update checks disabled.
Check GUI behavior such as keyboard remapping separately after login.

On a Mac with the old directory links, quit apps that write to these folders
and back up the home first. Allow space for copies of all three directories.
Use the same profile as the original installation.

```sh
export BOOTSTRAP_PROFILE=personal
make dotfiles-plan
make dotfiles-migrate
make dotfiles-audit
```

Migration requires the original links for `~/.config` and `~/.aws`.
Older Macs can omit `~/.pi` if it is absent. An existing `~/.pi` must
still be the original link. Other selected links must be intact, except
for the newer zupg and dotfile history links.

Both planning and migration stop before staging
if a source directory contains a Unix socket. Quit the owning app and retry.
If the socket remains, confirm it is inactive before moving it to a private
backup outside the source directories.

Migration stages copies with ditto, preserves local files and switches
the linked roots to real directories. The original
checkout still contains private state. Keep it and `~/.bootstrap-dotfiles`
private. Never add ignored files to Git.

If apply fails, bootstrap restores the original links. After interruption
or to roll back a migration, run `make dotfiles-restore` with apps closed.
It moves the newer directories to `~/.bootstrap-dotfiles/*.after` (hidden
names) and reinstates the old links. Reconcile later local edits there.
Linked source edits remain in Git's working tree. A staging failure before
the journal exists leaves the original links intact. Inspect and move the
backup directory aside before retrying a restored or failed migration.
Restore covers only roots that were links before migration. A newly
created `~/.pi` remains in place.

### Personal Mac dotfile history

After `BOOTSTRAP_PROFILE=personal make dotfiles`, run `make dotfiles-history`
to enable local checkpoints of Zed and Karabiner. This is separate from
deployment and migration recovery. Use `~/.bin/dot-history history` to inspect
checkpoints. See the dotfiles README for rollback, undo and optional private
sync. Mise owns the built-in `history-watch` service.
Check it with `~/.bin/dot-history services status`. Before converting a pilot
Mac, unload the old `dev.nanoxd.dot-history` agent and move its plist out of
`~/Library/LaunchAgents`. Keep the history directory and its local origin settings.

## Acknowledgments

This project is heavily inspired by the following projects:

* [@thoughtbot Laptop](https://github.com/thoughtbot/laptop)

Mise provides tmux wherever the editor profile is active, plus gh and
ripgrep on both Omarchy profiles. Personal Macs use the Amp CLI through
mise while the desktop beta stays in Homebrew. Amp publishes prerelease
builds, so update the exact version in provisioning/tools/config.personal.toml
from `npm view @ampcode/cli version` and verify `amp --version`.

Tool profiles use mise environments in `provisioning/tools`. Fresh installs
let mise layer the shared tools and the same platform and role used for packages. Partial installs
filter out existing selections before applying any defaults. For example,
preview the common CLI modules from the checkout with
`MISE_CONFIG_DIR="$PWD/provisioning/tools" mise -E portable,common bootstrap --only tools --dry-run`.

`make mise-status` checks the default modules offline. Use `make audit`
for Homebrew Bundle receipts (third-party taps can require online metadata
in mise) and `make verify` for effective local tool pins and login shells.
The legacy sim-janitor label is retained when already installed.

Mac tool profiles use the upstream leostera cargo-gc release, plus the mise
Cargo backend for cargo-update and cargo-outdated. Those two can compile on
the first install. Homebrew retains all three for native recovery.
Signing defaults use mise Git settings scoped to `~/.gitconfig.local`.
The signing script supplies machine-specific paths. Shell activation stays
in the managed dotfiles because noninteractive Fish needs shim-only mode.

### Keeping Omarchy editor settings

On an existing workstation where Omarchy maintains Neovim, tmux and Starship,
create `~/.bootstrap-dotfiles/omarchy-editors` before the first deployment.
This selects the shared, Omarchy, workstation and GUI layers while leaving the
editor layer with Omarchy. Removing the marker restores the normal conflict
checks. Existing files alone never disable a layer.
