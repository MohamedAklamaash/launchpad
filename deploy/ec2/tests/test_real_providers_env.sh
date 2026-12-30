#!/usr/bin/env bash
# check-env.sh rules for REAL_PROVISIONING_PROVIDERS (Beta providers for real): known ids, the same
# list in infrastructure.env and application.env, gcp only with Launchpad's OIDC issuer.
set -uo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
python3 "$here/gen-env.py" --dummy --out "$work/env" >/dev/null
fails=0
ok() { echo "ok - $1"; }
no() { echo "FAIL - $1"; fails=$((fails + 1)); }
set_key() { local f="$work/env/$1"; grep -v "^$2=" "$f" > "$f.tmp"; mv "$f.tmp" "$f"; chmod 600 "$f"; [ -z "$3" ] || echo "$2=$3" >> "$f"; }
refused() { if check; then no "$1 (accepted)"; elif grep -q "$2" "$work/out"; then ok "$1"; else no "$1 (wrong reason)"; cat "$work/out"; fi; }
check() { LAUNCHPAD_TEST_HOST=1 "$here/check-env.sh" "$work/env" >"$work/out" 2>&1; }

check && ok "generated env passes with no Beta provider" || { no "baseline"; cat "$work/out"; }

set_key infrastructure.env REAL_PROVISIONING_PROVIDERS gcp,azure,byo
set_key application.env REAL_PROVISIONING_PROVIDERS gcp,azure,byo
check && ok "gcp,azure,byo with the issuer passes" || { no "all three"; cat "$work/out"; }

set_key application.env REAL_PROVISIONING_PROVIDERS "azure, gcp,BYO"
check && ok "order, case and spaces do not matter" || { no "normalised compare"; cat "$work/out"; }

set_key application.env REAL_PROVISIONING_PROVIDERS azure
refused "lists must match" "must be the same"
set_key application.env REAL_PROVISIONING_PROVIDERS gcp,azure,byo

set_key infrastructure.env REAL_PROVISIONING_PROVIDERS gcp,azure,byo,oracle
set_key application.env REAL_PROVISIONING_PROVIDERS gcp,azure,byo,oracle
refused "unknown provider refused" "lists 'oracle'"
set_key infrastructure.env REAL_PROVISIONING_PROVIDERS gcp
set_key application.env REAL_PROVISIONING_PROVIDERS gcp

issuer="$(grep '^LAUNCHPAD_OIDC_SIGNING_KEYS=' "$work/env/infrastructure.env" | cut -d= -f2-)"
set_key infrastructure.env LAUNCHPAD_OIDC_SIGNING_KEYS ""
refused "gcp needs the issuer" "keyless is its only trust"
set_key infrastructure.env LAUNCHPAD_OIDC_SIGNING_KEYS "$issuer"

set_key infrastructure.env REAL_PROVISIONING_PROVIDERS azure
set_key application.env REAL_PROVISIONING_PROVIDERS azure
check && ok "azure alone passes" || { no "azure alone"; cat "$work/out"; }

set_key infrastructure.env AZURE_DEFAULT_TRUST_MODE keyless
refused "Azure trust mode validated" "AZURE_DEFAULT_TRUST_MODE must be"
set_key infrastructure.env AZURE_DEFAULT_TRUST_MODE web_identity

set_key infrastructure.env VM_ENABLED true
check; grep -q "WARN: VM_ENABLED=true" "$work/out" && ok "VM_ENABLED warns" || no "VM_ENABLED does not warn"

set_key infrastructure.env EC2_DATABASES_ENABLED true
refused "EC2_DATABASES_ENABLED must match" "EC2_DATABASES_ENABLED must be the same"
set_key application.env EC2_DATABASES_ENABLED true
check; grep -q "WARN: EC2_DATABASES_ENABLED=true" "$work/out" && ok "EC2_DATABASES_ENABLED warns" || no "EC2_DATABASES_ENABLED does not warn"

set_key infrastructure.env PREVIEW_DEPLOYMENTS_ENABLED true
refused "preview flag must match across services" "PREVIEW_DEPLOYMENTS_ENABLED must be the same"
set_key application.env PREVIEW_DEPLOYMENTS_ENABLED true
check; grep -q "WARN: PREVIEW_DEPLOYMENTS_ENABLED=true" "$work/out" && ok "preview flag warns" || no "preview flag does not warn"
set_key infrastructure.env SOURCE_PROVIDERS_ENABLED true
refused "source providers flag must match across services" "SOURCE_PROVIDERS_ENABLED must be the same"
set_key application.env SOURCE_PROVIDERS_ENABLED true
check; grep -q "WARN: SOURCE_PROVIDERS_ENABLED=true" "$work/out" && ok "source providers flag warns" || no "source providers flag does not warn"
set_key infrastructure.env FIX_PULL_REQUESTS_ENABLED true
refused "fix pull requests flag must match across services" "FIX_PULL_REQUESTS_ENABLED must be the same"
set_key application.env FIX_PULL_REQUESTS_ENABLED true
check; grep -q "WARN: FIX_PULL_REQUESTS_ENABLED=true" "$work/out" && ok "fix pull requests flag warns" || no "fix pull requests flag does not warn"
set_key infrastructure.env BUILDPACKS_ENABLED true
refused "BUILDPACKS_ENABLED must match" "BUILDPACKS_ENABLED must be the same"
set_key application.env BUILDPACKS_ENABLED TRUE
check && ok "BUILDPACKS_ENABLED passes when both services agree (case does not matter)" || { no "buildpacks agree"; cat "$work/out"; }

set_key infrastructure.env BACKGROUND_JOBS_ENABLED true
refused "BACKGROUND_JOBS_ENABLED must match" "BACKGROUND_JOBS_ENABLED must be the same"
set_key application.env BACKGROUND_JOBS_ENABLED true
check; grep -q "WARN: BACKGROUND_JOBS_ENABLED=true" "$work/out" && ok "BACKGROUND_JOBS_ENABLED warns" || no "BACKGROUND_JOBS_ENABLED does not warn"

set_key auth.env GITLAB_SIGNIN_ENABLED true
refused "GitLab sign-in flag must match across auth and infrastructure" "GITLAB_SIGNIN_ENABLED must be the same"
set_key infrastructure.env GITLAB_SIGNIN_ENABLED true
refused "GitLab sign-in needs its client id and secret" "needs GITLAB_CLIENT_ID and GITLAB_CLIENT_SECRET"
set_key auth.env GITLAB_CLIENT_ID id
set_key auth.env GITLAB_CLIENT_SECRET secret
check; grep -q "WARN: GITLAB_SIGNIN_ENABLED=true" "$work/out" && ok "GitLab sign-in warns" || no "GitLab sign-in does not warn"
set_key auth.env BITBUCKET_SIGNIN_ENABLED true
set_key infrastructure.env BITBUCKET_SIGNIN_ENABLED true
refused "Bitbucket sign-in needs its client id and secret" "needs BITBUCKET_CLIENT_ID and BITBUCKET_CLIENT_SECRET"

[ "$fails" = 0 ] && echo "All real-provider env checks passed." || { echo "$fails failed."; exit 1; }
