#!/bin/bash
# Build a standalone binary. Only the checkout and its build cache depend on
# Blood. No compiler, network access or checkout is needed under launchd.
set -euo pipefail
cd -P "$(dirname "$0")"
root="$(pwd -P)"
cache="$root/../.build"
mode=${1:-build}
case "$mode" in
  build|check) name=sim-janitor ;;
  intel) name=sim-janitor-x86_64 ;;
  *) echo "usage: $0 [build|check|intel]" >&2; exit 64 ;;
esac
bin="$cache/$name"
if [ -L "$cache" ] || [ -L "$bin" ]; then
  echo "Refusing a redirected sim-janitor build path." >&2
  exit 1
fi

sha256_digest() {
  if command -v sha256sum >/dev/null; then sha256sum "$@"; else shasum -a 256 "$@"; fi
}

# Include both the inputs and the binary, so checkout switches, added or
# removed files and partial builds cannot reuse a stale executable.
inputs() {
  { uname -sm; sha256_digest build.sh ./*.blood ./*.c package.lock; } | sha256_digest
}

before="$(inputs)"
if [ "$mode" = build ] && [ -x "$bin" ] && [ -f "$bin.receipt" ] &&
    [ "$(cat "$bin.receipt")" = "$(printf '%s\n' "$before"; sha256_digest < "$bin")" ]; then
  exit 0
fi

if [ -x "$HOME/.local/bin/fleet-run" ] && [ -z "${FLEET_JOB:-}" ]; then
  exec "$HOME/.local/bin/fleet-run" --class apple-build -- "$root/build.sh" "$mode"
fi

umask 077
mkdir -p "$cache"
stage="$(mktemp -d "$cache/janitor.XXXXXXXX")"
trap 'find "$stage" -depth -type d -exec chmod u+w {} +; find "$stage" -depth -delete' EXIT
export PATH="$PATH:$HOME/.local/bin:$HOME/.blood/bin:$HOME/.local/blood"
export BLOOD_RELEASE_CC="${BLOOD_RELEASE_CC:-clang}"
export BLOOD_TOOLCHAIN_AUTO="${BLOOD_TOOLCHAIN_AUTO:-1}"
unset BLOOD_TOOLCHAIN
version="$(sed -n 's/^[[:space:]]*toolchain: "\([^"]*\)"$/\1/p' package.blood)"
test -n "$version"

# setup runs before Fleet and may be the first Blood build on this machine.
# Bootstrap a verified, checkout-local compiler without changing the user's
# managed default. Linux builds exercise the fake-device tests only.
if [ -x "$HOME/.blood/toolchains/v$version/blood" ]; then
  compiler="$HOME/.blood/toolchains/v$version/blood"
elif command -v blood >/dev/null; then
  compiler=blood
else
  case "$(uname -sm)" in
    "Darwin arm64") host=macos-arm64; sha=f9d08c66232ecf20ac9b57653e9556fd1f21e956e72cae2ba7cf829e303e7e86 ;;
    "Linux x86_64") host=linux-x86_64; sha=9b79537d6096747979ea1d63d92a14aacd4a041ab8e1b4c6e8e74329ab421083 ;;
    "Linux aarch64") host=linux-arm64; sha=7d89c373b932ae318c022644e7101fa9a2cd792ff293e76012c19abcc5b51025 ;;
    *) echo "No native Blood compiler for $(uname -sm). Use SIM_JANITOR_PREBUILT on Intel Macs." >&2; exit 1 ;;
  esac
  toolchain="$cache/blood-$version-$host"
  compiler="$toolchain/blood"
  if [ ! -x "$compiler" ]; then
    if [ "${BLOOD_OFFLINE:-0}" = 1 ]; then echo "Blood $version is required for this build." >&2; exit 1; fi
    archive="blood-$version-$host.tar.gz"
    curl --proto '=https' --proto-redir '=https' -fsSL --retry 2 --max-time 180 \
      "https://github.com/anomalyco/blood/releases/download/v$version/$archive" -o "$stage/$archive"
    actual="$(sha256_digest < "$stage/$archive")"
    if [ "${actual%% *}" != "$sha" ]; then echo "Checksum mismatch for $archive." >&2; exit 1; fi
    mkdir "$stage/toolchain"
    tar -xzf "$stage/$archive" -C "$stage/toolchain"
    test -x "$stage/toolchain/blood"
    test -s "$stage/toolchain/std-store/sysroot.k2"
    if [ ! -d "$toolchain" ]; then mv "$stage/toolchain" "$toolchain"; fi
  fi
fi

# Fetch verifies the pinned content in package.lock. A frozen build requires
# that receipt to exist already, even for a first-party dependency.
if [ "${BLOOD_OFFLINE:-0}" = 1 ]; then
  "$compiler" pkg fetch --offline
else
  "$compiler" pkg fetch
fi
if [ "$mode" = check ]; then
  "$compiler" check --frozen
  "$compiler" lint --frozen
  "$compiler" test --release --engine native --frozen
fi
if [ "$mode" = intel ]; then
  "$compiler" build --release --frozen --target x86_64-apple-macosx15.0 -o "$stage/$name"
else
  "$compiler" build --release --frozen -o "$stage/$name"
  "$stage/$name" --help >/dev/null
fi
if [ "$before" != "$(inputs)" ]; then echo "Janitor sources changed during the build." >&2; exit 1; fi
{ printf '%s\n' "$before"; sha256_digest < "$stage/$name"; } > "$stage/receipt"
mv -f "$stage/$name" "$bin"
mv -f "$stage/receipt" "$bin.receipt"
