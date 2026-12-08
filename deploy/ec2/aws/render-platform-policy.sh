#!/usr/bin/env bash
# Renders platform-user-policy.json.template with real values and validates the result.
#   ./render-platform-policy.sh <platform-account-id> <elastic-ip> > policy.json
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
acct="${1:?platform account id (12 digits)}"
eip="${2:?elastic ip of the EC2 host}"
[[ "$acct" =~ ^[0-9]{12}$ ]] || { echo "account id must be 12 digits" >&2; exit 2; }
[[ "$eip" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || { echo "elastic ip must be an IPv4 address" >&2; exit 2; }
out="$(sed -e "s/__PLATFORM_ACCOUNT_ID__/$acct/g" -e "s/__ELASTIC_IP__/$eip/g" "$here/platform-user-policy.json.template")"
grep -q '__' <<<"$out" && { echo "unresolved placeholder left in policy" >&2; exit 1; }
python3 -c 'import json,sys; json.load(sys.stdin)' <<<"$out" || { echo "rendered policy is not valid JSON" >&2; exit 1; }
printf '%s\n' "$out"
