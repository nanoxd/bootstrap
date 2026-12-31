# Bootstrap provider decisions

Use the shared mise tool profiles for standalone commands with working companion
commands. Keep the Brewfiles for recovery. An entry in a Brewfile alone does
not mean the default install needs a second copy. Check installed dependents,
services, active sessions and fixed paths before removing a previous provider.

## Mac CLI exceptions

The December 2026 Apple Silicon comparison used mise 2026.12.21 and fresh
Conda environments. Revisit these decisions when the missing capabilities change.

| Provider retained | Reason and retest |
| --- | --- |
| Homebrew FFmpeg | Both 9.1 builds encoded H.264 with libx264 and VideoToolbox. Conda lacked libvmaf, transpose_vt and utilities including qt-faststart. Compare filters, encoders, decoders, formats and the full bin directory. |
| Homebrew ImageMagick | Conda 7.1.2-31 trailed 7.1.2-39. Recheck output formats and delegates at version parity. |
| Homebrew librsvg | The GdkPixbuf loader registration still needs brew postinstall. |
| Homebrew EditorConfig | The Python CLI accepted named files but rejected stdin via editorconfig -. Keep the C library and CLI together. |
| Homebrew HandBrake | Mise installed the signed HandBrakeCLI 1.12.0 DMG with its HTTP backend on Jade. Both builds listed the same presets. Both AV1 modes produced different decoded output on a short sample. Compare SVT-AV1 versions before switching (upstream 4.3.1, Homebrew 4.3.0). Use the supplied production and preservation presets for DNxHR and FFV1. |
| Homebrew ttfautohint, pngcrush, potrace, dfu-util | No matching release resolved with mise latest conda for these names. Keep device and media workflows intact. |
| Homebrew grc, trash | Check for grcat, shell color rules and direct paths to the keg-only trash executable before retiring these formulae. Jade’s Fish and Zsh resolve Apple’s trash, which lacks the Homebrew command’s Finder and listing options. |
| Homebrew Git, OpenSSL, Bash, Fish, binutils, GNU sed, coreutils, Lua, nmap, mise | Preserve the bootstrap prerequisites, login shells, GNU command names and linked libraries. Lua is used by nmap and LuaRocks. |
| 1Password CLI cask | Keep completions and desktop authorization together. Verify biometric integration before changing provider. |

Mise installs `mdexclude` from the upstream GitHub release. For `create-dmg`,
pin the whole release archive by SHA-256. The script needs the repository
marker and the adjacent `support/` files to embed a license. Verify a sample
image with `hdiutil verify` and check its license text after updates.
Native recovery uses the trusted `mattt/tap/mdexclude` formula and `create-dmg`.

On macOS, mise installs checksum-pinned upstream Perl scripts for `ack` and
`rename`. Update the version, URL and SHA-256 together. Compare the script
bodies with the corresponding Homebrew release and test with the Perl on
the login shell’s PATH. Homebrew pins the interpreter and generates man
pages. The scripts provide their own help. The explicit `http:` mappings
in `providers.json` keep both formulae in native recovery.

Keep the vendor identity check for Muse, the direct signed T3 Code installer,
and the existing-app checks for Ardia, ChatGPT, Grok, Rex and Switchblade.
Keep manual GitHub and Keychain enrollment, Xcode licensing, desktop power,
Spotlight and Fleet enrollment in their owning tools. Preserve Omarchy base
packages and system Python even where mise provides interactive commands.

## Homebrew Bundle exceptions

Keep package installers (Tailscale, Karabiner, VeraCrypt and Zoom), Android SDK
artifacts, OrbStack hooks, Proxyman completions and the Screens Connect remote
access service under Bundle. Hex and WhatCable include binaries from trusted
taps. Amp Beta is a versioned tap cask. The current receipt handoff supports
unqualified tokens only. Preserve these taps and check receipts after upgrades.
