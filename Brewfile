# Explicit URLs for taps whose repositories do not follow Homebrew naming.
tap 'leostera/cargo-gc', 'https://github.com/leostera/cargo-gc'
tap 'jdx/arbitre', 'https://github.com/jdx/arbitre'
tap 'nanoxd/skl', 'https://github.com/nanoxd/skl'

# Native exceptions and prerequisites
brew 'mise'
brew 'openssl'
brew 'mattt/tap/mdexclude', trusted: true
cask 'jdx/arbitre/arbitre', trusted: true
require_relative "recovery"; Recovery.apply(self, "macos")

# Headless-friendly casks — services and background daemons safe on servers
cask '1password-cli'
cask 'android-commandlinetools'
cask 'orbstack'

# Apps installed on every machine, servers included
cask 'ardia' unless File.directory?('/Applications/Ardia.app')
cask 'screens-connect'
cask 'anomalyco/tap/switchblade', trusted: true unless File.directory?('/Applications/Switchblade.app') || !Hardware::CPU.arm? || MacOS.version < :sequoia
cask 'tailscale-app'
