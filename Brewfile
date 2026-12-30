# Git formulas
brew 'git-delta'
brew 'gh'
brew 'forgejo-cli'
brew 'tmux'
brew 'lazygit'
brew 'openssl'
brew 'age'

# Go
brew 'go'
brew 'golangci-lint'
brew 'go-task'

# Rust
# The repository is named cargo-gc rather than homebrew-cargo-gc.
tap 'leostera/cargo-gc', 'https://github.com/leostera/cargo-gc'
brew 'leostera/cargo-gc/cargo-gc', trusted: true
brew 'cargo-update'
brew 'cargo-nextest'
brew 'cargo-outdated'

brew 'stylua'

brew 'uv'
brew 'shellcheck'

# Version Manager
brew 'mise'

# Shells
brew 'sheldon'

# Tools
brew 'wget'
brew 'neovim'
brew 'tree-sitter-cli'
brew 'jq'
brew 'httpie'
brew 'fzf'
brew 'ripgrep'
brew 'fd'
brew 'eza'
brew 'zoxide'
brew 'sd'
brew 'dust'
brew 'grex'
brew 'hyperfine'
brew 'bat'
brew 'starship'
brew 'restic'
brew 'just'
brew 'awscli'
# Native recovery only. Mise selects Arbitre directly. The tap is
# named arbitre rather than homebrew-arbitre.
tap 'jdx/arbitre', 'https://github.com/jdx/arbitre'
cask 'jdx/arbitre/arbitre', trusted: true
brew 'cmake'
brew 'mosh'
brew 'croc'
brew 'oha'
brew 'playwright-cli'
brew 'steipete/tap/sag', trusted: true
brew 'pi-coding-agent'
brew 'getsentry/tools/sentry', trusted: true
# Syncs agent skills from the manifest in the dotfiles. The tap needs its URL
# because the repo is named skl rather than homebrew-skl.
tap 'nanoxd/skl', 'https://github.com/nanoxd/skl'
brew 'nanoxd/skl/skl', trusted: true
# Excludes churning folders from Spotlight. See spotlight-exclusions.
brew 'mattt/tap/mdexclude', trusted: true

# Media
brew 'fonttools'
brew 'gifsicle'
brew 'oxipng'

# Swift/Xcode tooling
brew 'aria2'
brew 'swiftformat'
brew 'swiftlint'
brew 'xcbeautify'
brew 'xcsift'
brew 'xclogparser'
brew 'xcodes'
brew 'getsentry/xcodebuildmcp/xcodebuildmcp', trusted: true

# Hardware / microcontrollers
brew 'esptool'

# Headless-friendly casks — services and background daemons safe on servers
cask '1password-cli'
cask 'android-commandlinetools'
cask 'orbstack'

# Apps installed on every machine, servers included
cask 'ardia' unless File.directory?('/Applications/Ardia.app')
require_relative "recovery"; Recovery.apply(self, "macos")
cask 'screens-connect'
cask 'anomalyco/tap/switchblade', trusted: true unless File.directory?('/Applications/Switchblade.app') || !Hardware::CPU.arm? || MacOS.version < :sequoia
cask 'tailscale-app'
