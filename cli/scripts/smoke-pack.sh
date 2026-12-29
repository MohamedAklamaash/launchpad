#!/usr/bin/env bash
# Packs each published package, installs the tarball into a fresh project and runs the installed bin.
# Needs `pnpm build` first. Local only: npm pack never touches a registry; npm install fetches the
# MCP package's two runtime dependencies (use --prefer-offline for a warm cache).
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/tarballs"

fail() {
    echo "smoke-pack: $*" >&2
    exit 1
}

pack() {
    local pkg="$1"
    [[ -f "$root/packages/$pkg/dist/bin.js" ]] || fail "packages/$pkg/dist/bin.js missing, run pnpm build"
    (cd "$root/packages/$pkg" && npm pack --pack-destination "$tmp/tarballs" --silent >/dev/null)
}

check_manifest() {
    local tgz="$1" manifest
    manifest="$(tar -xzOf "$tgz" package/package.json)"
    if grep -q 'workspace:' <<<"$manifest"; then fail "$tgz keeps a workspace: dependency"; fi
    if grep -q 'launchpad-api-client' <<<"$manifest"; then fail "$tgz depends on the private client"; fi
    if tar -tzf "$tgz" | grep -Ev '^package/(package\.json|README\.md|LICENSE|dist/.*)$'; then
        fail "$tgz contains unexpected files"
    fi
}

install_into() {
    local name="$1" tgz="$2" proj
    proj="$tmp/proj-$name"
    mkdir -p "$proj"
    (cd "$proj" && npm init -y >/dev/null && npm install --prefer-offline --no-audit --no-fund "$tgz" >/dev/null)
    echo "$proj"
}

pack launchpad-ts
pack launchpad-ts-mcp

cli_tgz="$(ls "$tmp"/tarballs/launchpad-ts-[0-9]*.tgz)"
mcp_tgz="$(ls "$tmp"/tarballs/launchpad-ts-mcp-[0-9]*.tgz)"
check_manifest "$cli_tgz"
check_manifest "$mcp_tgz"

cli_proj="$(install_into cli "$cli_tgz")"
cli_version="$(node -p "require('$root/packages/launchpad-ts/package.json').version")"
"$cli_proj/node_modules/.bin/launchpad" --help | grep -q 'apps rollback' || fail "launchpad --help"
[[ "$("$cli_proj/node_modules/.bin/launchpad" --version)" == "$cli_version" ]] || fail "launchpad --version"
installed="$(node -p "require('fs').readdirSync('$cli_proj/node_modules').filter((n) => !n.startsWith('.')).join(',')")"
[[ "$installed" == "launchpad-ts" ]] || fail "launchpad-ts pulled in runtime dependencies: $installed"
echo "ok: launchpad-ts $cli_version"

mcp_proj="$(install_into mcp "$mcp_tgz")"
mcp_version="$(node -p "require('$root/packages/launchpad-ts-mcp/package.json').version")"
mcp_bin="$mcp_proj/node_modules/.bin/launchpad-ts-mcp"
"$mcp_bin" --help | grep -q 'LAUNCHPAD_TOKEN' || fail "launchpad-ts-mcp --help"
[[ "$("$mcp_bin" --version)" == "$mcp_version" ]] || fail "launchpad-ts-mcp --version"
cp "$root/scripts/mcp-handshake.mjs" "$mcp_proj/handshake.mjs"
(cd "$mcp_proj" && node handshake.mjs "$mcp_bin") || fail "MCP handshake"
echo "ok: launchpad-ts-mcp $mcp_version"
