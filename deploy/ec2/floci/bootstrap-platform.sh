#!/usr/bin/env bash
# Creates the Launchpad platform IAM user inside Floci and points application.env and
# infrastructure.env at Floci with its key. Floci state is lost with its volume; rerun then.
#   usage: floci/bootstrap-platform.sh [env dir]      (run from deploy/ec2)
# The user's account and name come from LAUNCHPAD_PLATFORM_PRINCIPAL_ARN in infrastructure.env.
# Prints no secrets.
set -euo pipefail
ENV_DIR="${1:-./env}"
AWS_CLI_IMAGE="${AWS_CLI_IMAGE:-amazon/aws-cli:2.42.3}"
# The Floci lane exercises legacy external_id trust (Floci has no OIDC federation), so it writes the
# principal itself when the templates leave it commented out (keyless is the default).
arn="$(grep -E '^LAUNCHPAD_PLATFORM_PRINCIPAL_ARN=' "$ENV_DIR/infrastructure.env" | cut -d= -f2- || true)"
arn="${arn:-arn:aws:iam::123456789012:user/launchpad-platform}"
[[ "$arn" =~ ^arn:aws:iam::([0-9]{12}):user/([A-Za-z0-9+=,.@_-]+)$ ]] || { echo "bad LAUNCHPAD_PLATFORM_PRINCIPAL_ARN" >&2; exit 2; }
account="${BASH_REMATCH[1]}" user="${BASH_REMATCH[2]}"
deploy_env="$(grep -E '^DEPLOY_ENV=' "$ENV_DIR/../.env" 2>/dev/null | cut -d= -f2- || true)"
if [ "${deploy_env:-production}" = production ]; then
    echo "DEPLOY_ENV is production in $ENV_DIR/../.env: services refuse AWS_ENDPOINT_URL there." >&2
    echo "Use gen-env.py --dummy (DEPLOY_ENV=demo) on a test host." >&2
    exit 2
fi

aws_floci() {
    docker run --rm -i --network lpfloci-net -e AWS_ENDPOINT_URL=http://floci:4566 -e AWS_DEFAULT_REGION=us-east-1 \
        -e AWS_ACCESS_KEY_ID="$account" -e AWS_SECRET_ACCESS_KEY=x -e AWS_PAGER= "$AWS_CLI_IMAGE" "$@"
}

aws_floci iam get-user --user-name "$user" >/dev/null 2>&1 || aws_floci iam create-user --user-name "$user" >/dev/null
aws_floci iam put-user-policy --user-name "$user" --policy-name launchpad-assume --policy-document \
    '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":"sts:AssumeRole","Resource":"arn:aws:iam::*:role/LaunchpadDeploymentRole"}]}'
for key in $(aws_floci iam list-access-keys --user-name "$user" --query 'AccessKeyMetadata[].AccessKeyId' --output text); do
    aws_floci iam delete-access-key --user-name "$user" --access-key-id "$key"
done
read -r key_id secret < <(aws_floci iam create-access-key --user-name "$user" \
    --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text)

for f in application.env infrastructure.env; do
    sed -i -e "s|^MODE=.*|MODE=prod|" \
        -e "/^AWS_ACCESS_KEY_ID=/d" -e "/^AWS_SECRET_ACCESS_KEY=/d" \
        -e "/^AWS_ENDPOINT_URL=/d" -e "/^AWS_DEFAULT_REGION=/d" "$ENV_DIR/$f"
    printf 'AWS_ACCESS_KEY_ID=%s\nAWS_SECRET_ACCESS_KEY=%s\nAWS_ENDPOINT_URL=http://floci:4566\nAWS_DEFAULT_REGION=us-east-1\n' \
        "$key_id" "$secret" >> "$ENV_DIR/$f"
done
# Floci has no OIDC federation, so keyless trust cannot work there: drop the issuer (and a dummy
# file: signing-key placeholder gen-env.py may have written, which MODE=prod would refuse at boot).
sed -i -e "/^LAUNCHPAD_PLATFORM_PRINCIPAL_ARN=/d" -e "/^AWS_DEFAULT_TRUST_MODE=/d" \
    -e "/^LAUNCHPAD_OIDC_ISSUER=/d" -e "/^LAUNCHPAD_OIDC_SIGNING_KEYS=/d" "$ENV_DIR/infrastructure.env"
printf 'LAUNCHPAD_PLATFORM_PRINCIPAL_ARN=%s\nAWS_DEFAULT_TRUST_MODE=external_id\n' "$arn" >> "$ENV_DIR/infrastructure.env"
echo "platform user arn:aws:iam::$account:user/$user ready; application.env and infrastructure.env point at Floci"
