#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
  echo "usage: $0 <bucket> <git-ref> [templates-prefix]" >&2
  exit 1
fi

BUCKET="$1"
REF_INPUT="$2"
PREFIX="${3:-templates}"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CFN_DIR="$REPO_ROOT/deployment-services/infrastructure-service/api/cloud_providers/aws/iam_policy/cloudformation"
GENERATE_PY="$REPO_ROOT/deployment-services/infrastructure-service/api/cloud_providers/aws/iam_policy/generate.py"

TEMPLATES=(
  "launchpad-deployment-role.ecs-fargate.template.json"
  "launchpad-deployment-role.eks.template.json"
)

echo "Checking generated templates are not drifted from policy.json ..." >&2
python3 "$GENERATE_PY" --check

REF="$(git -C "$REPO_ROOT" rev-parse --verify "${REF_INPUT}^{commit}")"
echo "Resolved $REF_INPUT -> $REF" >&2

HEAD_SHA="$(git -C "$REPO_ROOT" rev-parse HEAD)"
if [ "$HEAD_SHA" != "$REF" ]; then
  echo "refusing to publish: $REF_INPUT resolves to $REF, but HEAD is $HEAD_SHA." >&2
  echo "check out $REF_INPUT exactly before publishing (git checkout $REF_INPUT)." >&2
  exit 1
fi
if ! git -C "$REPO_ROOT" diff --quiet -- "$CFN_DIR" || \
   ! git -C "$REPO_ROOT" diff --cached --quiet -- "$CFN_DIR"; then
  echo "refusing to publish: $CFN_DIR has uncommitted changes relative to $REF." >&2
  exit 1
fi

ERR_FILE="$(mktemp)"
trap 'rm -f "$ERR_FILE"' EXIT

FAILED=0
for FILE in "${TEMPLATES[@]}"; do
  SRC="$CFN_DIR/$FILE"
  KEY="$PREFIX/$REF/$FILE"

  if [ ! -f "$SRC" ]; then
    echo "missing generated template: $SRC" >&2
    FAILED=1
    continue
  fi

  echo "Publishing s3://$BUCKET/$KEY ..." >&2
  if aws s3api put-object \
    --bucket "$BUCKET" \
    --key "$KEY" \
    --body "$SRC" \
    --content-type application/json \
    --if-none-match '*' \
    >/dev/null 2>"$ERR_FILE"; then
    echo "  published: https://$BUCKET.s3.amazonaws.com/$KEY" >&2
  else
    if grep -qi "PreconditionFailed\|At least one of the pre-conditions" "$ERR_FILE"; then
      echo "  already published at this ref — refusing to overwrite (this is success, not an error)" >&2
    else
      echo "  FAILED:" >&2
      cat "$ERR_FILE" >&2
      FAILED=1
    fi
  fi
done

if [ "$FAILED" -ne 0 ]; then
  exit 1
fi

echo "" >&2
echo "Published ref: $REF" >&2
echo "Set NEXT_PUBLIC_LAUNCHPAD_CFN_TEMPLATE_REF=$REF" >&2
echo "Set NEXT_PUBLIC_LAUNCHPAD_CFN_TEMPLATE_BASE_URL to the bucket's template_base_url output." >&2
