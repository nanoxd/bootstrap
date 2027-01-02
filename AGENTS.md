# AGENTS.md

This file provides guidance to coding agents (Claude Code, Codex, and others) when working with code in this repository. `CLAUDE.md` is a symlink to this file.

## Repository Overview

The Makefile dispatches install and audit to macOS or Omarchy. Keep macOS setup in setup and Linux provisioning in omarchy. Both use python_runtime.py for the user interpreter. On macOS it also writes a ~/.zprofile block that puts the dedicated Python shims, ~/.local/bin and Homebrew ahead of the order path_helper leaves, because agents run commands through `zsh -lc`. The python, pip, just, node, npm and npx commands are launcher scripts from mise_shims.py, not shim links, because plain shims fail when a test moves HOME. On Linux hosts that keep uv's Python, make apply puts only the node, npm, npx and just launchers in ~/.local/share/bootstrap/launchers/bin, with its own managed PATH block. They start the shim only when HOME and mise's data folder are the owner's and the shim exists. Otherwise they ask `mise which` with the owner's settings. A shim run with only `MISE_DATA_DIR` moved marks the owner's copy unfinished in `~/.local/state/mise` while it installs, and any reshim then drops the owner's shims. It appends the same order to the first of ~/.bash_profile, ~/.bash_login or ~/.profile that exists, because login Bash reads only that one. A ~/.zshenv block sets the same order for `ssh host command` under Zsh, which reads no other startup file, with mise's own shims last. It acts only when SSH_CONNECTION is set and ~/.local/bin is missing from PATH, because every Zsh script reads that file. Run make python-audit to check login shell resolution, including that Homebrew precedes /usr/bin and that login Zsh, login Bash and Zsh over SSH find the same just, skl and tuist. Keep the system interpreter for bootstrap itself.

On Apple Silicon and Omarchy, Make selects mise for packages, audit and
optional Mac preferences. Keep `BOOTSTRAP_BACKEND=native` working for
recovery. Declare unconditional core formulae once in `provisioning/packages/` and run
`make test` for manifest parity. Keep casks under Homebrew so the audit
can see receipts, including the Zed, Firefox and IINA mise metadata handoff. The audit must stay offline and never install mise.

Declare supported Mac preferences once in `provisioning/packages/`. Keep dynamic writes and nested Finder settings in `macOS`.
Keep the native fallback and check both profiles with `make mise-macos-dry-run`.
Use `make macOS` only when applying preferences is requested.

For default mise dotfiles, `dotfiles.py` validates literal declarations in
the dotfiles checkout’s `deploy/config*.toml` and selects mise environments. Keep the isolation from live mise
configuration and test migration and recovery only in disposable homes.
All package backends use mise for dotfiles. Preserve migration and restore for old directory links.

## Key Commands

### Full System Bootstrap
On a fresh Mac, with nothing installed yet:
```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/nanoxd/bootstrap/main/install)"
```

From an existing checkout:
```bash
make                    # Run complete bootstrap process
make install           # Same as above - full installation
```

`BOOTSTRAP_PROFILE` picks what gets installed: `server` (default) runs only `Brewfile`, and `personal` adds `Brewfile.personal`. Prefix any command above with `BOOTSTRAP_PROFILE=personal` for a personal machine.

### Individual Components
```bash
make update            # Fast-forward, apply and check a configured mise machine
make check             # Combined audit, verification and drift check
make plan              # Preview mise resources without applying them
make apply             # Reconcile software and dotfiles on a configured mise host
make preflight         # Name diverged, off-main or edited setup checkouts before a rollout
make signers           # Add the shared commit signers to ~/.ssh/allowed_signers
make github-access     # Trust GitHub's SSH host keys and use the gh login for HTTPS
make github-access-plan  # Preview that without changing anything (github-access-check clones a private repo)
make verify            # Verify the deployed dotfiles profile and tools
make audit             # Read-only local comparison for BOOTSTRAP_PROFILE
make brew              # Install Homebrew packages from Brewfile
make opencode-token-pass # Set up a local Token Pass key interactively on macOS or Omarchy
make cli               # Run standalone installers for BOOTSTRAP_PROFILE (CLI_ITEM selects one)
make muse              # Install signed Meta Muse directly (included in personal make brew)
make fish-plugins      # Restore Fisher and declared Fish plugins
make agent-config      # Sync private agent instructions and portable settings
make skills            # Sync skills, mirror provider links and run skl doctor
make desktop-power     # Apply always-on AC settings on desktop Macs only
make macOS             # Apply macOS system preferences
make spotlight-exclusions  # Exclude churning folders (caches, toolchains) from Spotlight
make rust              # Install Rust utilities with mise or native Cargofile recovery
make runtimes          # Install Omarchy profile runtimes
make git-signing       # Ensure SSH commit signing (key, agent, GitHub, git config)
make repos             # Clone missing repos from agent-config/repos/config.toml into ~/dev
make t3-fleet          # Install the Fleet user service and fleet-feedback from the private manifest
make t3-ops            # Link the foreman skill and deploy this Mac's T3 workflows from ~/dev/t3-ops
make sim-janitor       # Install sim-janitor and load its LaunchAgent (sim-janitor-uninstall removes both)
make sim-janitor-build # Build the native command without installing it
make sim-janitor-test  # Run Blood checks and the CLI and installer tests in temporary homes
make test              # Run the Blood checks and the full CLT Python unittest suite
```

### Testing Changes
```bash
./setup                # Run the main setup script directly
./macOS                # Test macOS preferences changes
./git-signing          # Safe to re-run; skips anything already done
brew bundle check --file=Brewfile   # List dependencies that are missing or outdated
brew bundle list --all --file=Brewfile.personal   # Parse a Brewfile without checking what's installed
./sim-janitor status   # Booted simulators, their owners, and what a pass would do
./sim-janitor run --dry-run   # Log what a pass would shut down without doing it
```

`setup` doesn't run `macOS`, so apply preferences with `make macOS` after a bootstrap.

## Architecture & Key Components

### Core Scripts
- **install**: Fresh-machine entry point. On the personal profile, opens the official 1Password download page and waits for manual installation before installing tools. Installs the Command Line Tools, clones this repo over HTTPS into `~/dev/bootstrap` (override with `BOOTSTRAP_DIR`) or fast-forwards an existing checkout, and runs `make install`. Re-running it is the update path. Invoke it with `bash -c "$(curl ...)"` rather than `curl | bash` so setup's prompts can read the terminal.
- **setup**: Main orchestrator script that runs the complete bootstrap process. Installs Homebrew, then Xcode before any formulas so they build against it instead of the Command Line Tools, then Rust, dotfiles, and fish. Clones dotfiles over HTTPS and links them before anything else can create `~/.config`, preserving local files and stopping on conflicts. Legacy directory links require explicit migration. Restores Fish plugins with `make fish-plugins` after the Brewfile. Runs `mise install` after the Brewfile and uses mise for missing Codex CLI and Claude Code installations (mise provides `uv`, with Homebrew for native recovery and a standalone fallback), preserving existing vendor installs and leaving shell startup files alone. Runs `make skills` after agent-config and any personal repositories so provider links include locally installed skills. Runs `git-signing` after dotfiles so `user.email` is set, then syncs the private `nanoxd/agent-config` repo and switches the dotfiles and bootstrap remotes to SSH. Never writes shell startup files, which the dotfiles own.
- **git-signing**: Idempotent SSH commit-signing setup. Logs in to GitHub with the scopes needed to manage keys, generates an ED25519 key if missing, loads it into the agent and Apple Keychain, registers it with GitHub as an authentication and signing key, adds it and the shared list in `provisioning/signing/allowed_signers` to `~/.ssh/allowed_signers` through `allowed_signers.py`, sets up GitHub access through `github_access.py`, and configures signing in `~/.gitconfig.local`. Leaves existing GPG keys untouched.
- **github_access.py** (`make github-access`): Lets plain Git reach private GitHub repositories without a prompt. Adds the published host keys in `provisioning/ssh/github_known_hosts` to `~/.ssh/known_hosts`, and makes gh the only credential helper for github.com and gist.github.com in `~/.gitconfig.local` on Macs or the global Git config on Linux. The helper runs from `/` because a mise shim fails inside a repository whose `mise.toml` isn't trusted. A machine without an SSH key for GitHub also gets `insteadOf` rules that send SSH URLs over HTTPS. Backs up each file it edits, and never reads or deletes a stored credential. The audit is offline and names the broken half. `check` runs only after a clean audit, because Git erases a stored password that GitHub rejects. `apply`, `git-signing` and `omarchy install` run it. Update the keys only from `gh api meta`, checked against GitHub's documented fingerprints.
- **repos**: Clones each repository listed in the private `~/dev/agent-config/repos/config.toml` (literal `[bootstrap.repos]` entries with submodules enabled) that is not already present. Skips existing paths and reports failed clones without stopping. `setup` runs it on the personal profile only, after `git-signing` registers the SSH key. Share `repo_manifest.py` with Fleet and the offline audit. Keep the TSV fallback for older agent-config checkouts and keep private URLs out of this repo.
- **t3-ops** (`make t3-ops`): Runs `~/dev/t3-ops/install.sh` from the private `nanoxd/t3-ops` checkout that `repos` clones, which links the foreman skill and copies the T3 workflows for this Mac's host name into `~/.t3/workflows`. A Mac without a host folder there gets no workflows. Prints a note and succeeds if the checkout is missing. `setup` runs it right after `repos`, on the personal profile only.
- **sim-janitor**: Machine-wide iOS Simulator backstop in `janitor/`, built with the Blood version pinned in `package.blood`. The checkout script builds on demand. Launchd runs the standalone native binary. `run` makes one pass over booted devices in the default set and `--set testing`, and shuts down with `xcrun simctl shutdown` any device without an owner for longer than the grace period (30 minutes, `SIM_JANITOR_GRACE_MINUTES` or `--grace-minutes`). Owners are a held `sim-janitor lease UDID -- command` flock in `~/Library/Caches/sim-janitor/leases/`, a process outside the simulators' launchd_sim trees whose argv names the UDID or whose `-destination` has `name=` the device's exact name, a traced (debugged) process in the device's own tree, and an agent-device claim in `~/.agent-device/device-claims` whose daemon still runs with the recorded start time, that isn't marked abandoned, and whose session was active within the session cap (2 hours, `SIM_JANITOR_SESSION_IDLE_MINUTES` or `--session-idle-minutes`; activity is the later of the claim's `updatedAtMs` and the mtime of `<stateDir>/sessions/<session>/events.ndjson`, and an unreadable signal counts as in use). The newest start of an app, `-Runner` app or xctest process in the device's own tree also counts as its last use. An agent-device runner alone is not an owner, and a testing-set clone is also owned through its source device. Right before each shutdown it takes an exclusive flock on the device's lease file (and every matching source's, for a clone), creating it if needed, judges that device again from a fresh device list, process table and claims, and holds the lock until simctl returns, so a `lease` started meanwhile waits and is told on stderr if the device was shut down. It never deletes, erases, or touches a device that isn't Booted, and only stops its own timed-out child. Each probe and shutdown has a timeout capped at the pass's remaining budget, devices whose shutdown keeps failing back off, a non-blocking flock keeps one pass at a time, every pass logs to `~/Library/Logs/sim-janitor.log`, and `~/.agents/sim-janitor.pause` pauses it, checked again before each shutdown. Idle clocks and failure counts live in `~/Library/Caches/sim-janitor/state.json`.
- **sim-janitor-install**: Validates the built executable before replacing `~/.local/bin/sim-janitor`, keeps an existing agent label, and uses `provisioning/resources/config.macos.toml` for new mise installs. Native installs render `launchd/dev.nanoxd.sim-janitor.plist` into `~/Library/LaunchAgents` with a 5-minute `StartInterval` and reload only on change. Both labels invoke the binary directly with `run`. Keep the release compiler checksums and `package.lock` in sync with the pinned toolchain. The agent runs the installed copy, so branch switches and removed worktrees never change it. `uninstall` unloads and removes both. `SIM_JANITOR_LOAD=0` writes the files without touching launchd. `setup` runs it on both profiles.
- **spotlight-exclusions**: Excludes folders that churn but don't need indexing (agent state, caches, toolchains, `~/Library/Developer`, `~/Library/Caches`, `~/dev`) from Spotlight with mise’s `mdexclude` (the trusted Homebrew tap during native recovery). The list is the `folders` array at the top of the script. Skips folders that don't exist and ones already excluded, and skips entirely off macOS, without `mdexclude`, or when it exits 3 because the macOS version lacks the API. `setup` runs it after the Brewfile on both profiles and carries on if it fails.
- **macOS**: Applies extensive macOS system preferences including Trackpad, Finder, Dock, and application-specific settings.

### Configuration Files
- **Brewfile**: Homebrew package definitions including CLI tools, GUI applications, and Mac App Store apps. Uses tap/brew/cask/mas syntax.
- **Cargofile**: Native recovery installer reading the mise Rust group. Only for crates Homebrew has no formula for, so a fresh bootstrap doesn't compile from source.
- **Makefile**: Build automation defining installation targets and dependencies.
- **launchd/**: LaunchAgent templates. `@BIN@` and `@HOME@` are filled in at install time.
- **tests/**: `unittest` suites run by `make test`. They stub external commands with small scripts on disk rather than mocking `subprocess`, so timeouts and argument handling are exercised for real.

### Security & Authentication
- Generates ED25519 SSH keys, commented with the git email when available
- Requests the GitHub token scopes needed to manage SSH keys (`admin:public_key`, `admin:ssh_signing_key`)
- Sets up SSH commit signing through Git and GitHub
- Writes signing preferences to `~/.gitconfig.local` and never touches `~/.gitconfig`, which dotfiles own and which includes the local file

## Development Guidelines

### Migrating Homebrew tools to mise
On each authorized pilot Mac, remove the redundant Homebrew copy by default
once the mise replacement and its companion commands work in fresh Zsh and
Fish sessions. Check installed dependents, active sessions, services and
fixed paths first, including the commands of MCP servers in agent and
T3 Code settings. Keep copies with a remaining consumer or missing capability
and report why. Target only the migrated packages, without force or autoremove.
Preserve native recovery declarations. Rerun the command checks, tool audit
and profile verification after removal. Routine bootstrap runs do not prune.

### Adding New Packages
- **Mise CLI tools**: Add a literal assignment to the appropriate
  `provisioning/tools/config.{portable,macos,personal,omarchy,workstation}.toml`.
  Only add command or formula mappings for exceptions. Preserve native
  recovery entries and mirror any new native packages. Check `make plan`,
  repeat `make apply` and run `make verify` on authorized pilots.
  When a changed default must reach machines that already have it, add the old file
  content to `SUPERSEDED` in `mise_tools.py`. Tuist's version is pinned to match the
  projects that require an exact one, so move it here and in the dotfiles mise config together.
  Python and Rust are pinned to exact versions because Tome compares them between hosts. Move them here
  (`config.python.toml` and `provisioning/rust/config.toml`) and in t3-fleet's `toolchain-pins.sh` together.
  Node is pinned to the fleet version in `config.common.toml` and the dotfiles mise config together.
Keep package declarations literal so the read-only `audit` parser can inspect them. Update the parser and its tests when changing the manifest syntax.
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

- **Homebrew packages**: Use `"brew:name" = {}` in the mise package profile for unconditional core formulae. Declare a trusted tap formula there as `"brew:owner/tap/name" = { env = "bundle" } # trusted`, and list it in `ARM_FORMULAE` in `recovery.py` if it only supports Apple Silicon. Bundle installs it when missing and never upgrades it. When an existing tap checkout lacks a declared package, `homebrew_taps.py` fast-forwards just that tap if it has no local changes, because `make apply` turns Homebrew's own update off. Keep other formula exceptions in the Brewfile. Declare nonstandard tap URLs once in `provisioning/packages/config.bundle.toml` for mise and native recovery. Entries from a non-Homebrew tap use the full `user/tap/name` and `trusted: true`, since Homebrew 7 refuses to load untrusted taps.
- **Mac App Store apps**: Declare IDs once in `provisioning/appstore/config.toml` with the app name in the trailing comment. Keep `mas` scoped to the personal install and audits offline.
- **Standalone app bundles**: Prefer [macos-app](https://mise.jdx.dev/bootstrap/packages/macos-app.html) for stable versioned downloads with verified SHA-256 checksums. Preserve vendor identity checks when a signed feed supplies changing URLs, as with Muse.
- **Rust tools**: Prefer a Homebrew formula in `Brewfile`. If `brew info <name>` finds nothing, add a cargo declaration in `provisioning/tools/config.rust.toml`.
- **Standalone installers**: Add an `Installer` entry to `cli_installs.py` so `make cli` and `make audit` use the same target. Use the early stage only for prerequisites of dotfile linking. Keep app-specific verification in a dedicated helper when needed.

### Testing Changes
Always test scripts in isolation before running full bootstrap:
1. Test individual make targets rather than full installation
2. Comment out irreversible operations when testing
3. Use `brew bundle list --all --file=<Brewfile>` to validate Brewfile syntax

### Script Conventions
- Python tools use only the standard library and stay compatible with `/usr/bin/python3` (3.9), since they run before Homebrew and under launchd's minimal PATH
- Preserve idempotency - scripts should be safe to run multiple times
- Use `set -e` for fail-fast behavior in shell scripts. `macOS` is the exception: it's best effort, so one failed write doesn't skip the rest
- Target `/bin/bash` (bash 3.2 on macOS): no associative arrays, no `+=` on arrays under `set -u`
