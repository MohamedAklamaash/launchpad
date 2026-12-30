#!/usr/bin/env bash
# Sign a release pointer for pull-updater.sh. Run on the owner's own machine with the offline
# release key; CI never holds it. Output: release-pointer and release-pointer.sig in --out.
#
#   ./sign-release.sh <sha> <seq> <ssh-private-key> [--ttl-hours 72] [--out dir]
#
# <seq> must be higher than the last pointer the host applied (the updater refuses anything else,
# which is also how a rollback is published: a new, higher seq naming the older sha).
set -euo pipefail

usage() { echo "usage: sign-release.sh <sha> <seq> <ssh-private-key> [--ttl-hours N] [--out DIR]" >&2; exit 2; }
sha="${1:-}"; seq="${2:-}"; key="${3:-}"
[ -n "$key" ] || usage
shift 3
ttl=72
out=.
while [ $# -gt 0 ]; do
    case "$1" in
        --ttl-hours) ttl="${2:-}"; shift ;;
        --out) out="${2:-}"; shift ;;
        *) usage ;;
    esac
    shift
done
[[ "$sha" =~ ^[0-9a-f]{7}$ ]] || { echo "sha must be the 7-char release sha the images are tagged with" >&2; exit 2; }
[[ "$seq" =~ ^[0-9]{1,9}$ ]] || { echo "seq must be a positive integer" >&2; exit 2; }
[[ "$ttl" =~ ^[0-9]{1,4}$ ]] && [ "$ttl" -gt 0 ] || { echo "--ttl-hours must be a positive integer" >&2; exit 2; }
[ -f "$key" ] || { echo "no such key: $key" >&2; exit 2; }
mkdir -p "$out"

now="$(date -u +%s)"
fmt() { date -u -d "@$1" +%Y-%m-%dT%H:%M:%SZ; }
file="$out/release-pointer"
rm -f "$file" "$file.sig"
printf 'launchpad-release v1\nsha=%s\nseq=%s\nmode=production\nissued=%s\nexpires=%s\n' \
    "$sha" "$seq" "$(fmt "$now")" "$(fmt $((now + ttl * 3600)))" > "$file"
ssh-keygen -Y sign -q -f "$key" -n launchpad-release "$file"
echo "signed $file ($sha, seq $seq, valid ${ttl}h): publish $file and $file.sig together"
