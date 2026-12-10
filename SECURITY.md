# Security policy

## Reporting a vulnerability

Please do not put vulnerability details in a public issue.

GitHub's private vulnerability reporting is not enabled on this repository yet, and there
is no security email address yet. Until one of them exists, open an issue titled
"Security contact request" with no details, and the maintainer will arrange a private
channel with you.

When you report, include what you found, how to reproduce it, and what an attacker could
do with it.

## Scope

The Launchpad services in this repository, the onboarding script
(`app_scripts/create_aws_role.sh`) and the IAM policy it installs
(`deployment-services/infrastructure-service/api/cloud_providers/aws/iam_policy/policy.json`).

What the IAM role can do in a customer account, and what Launchpad stores, is described on
the public `/security` page and in [docs/IAM_POLICIES.md](docs/IAM_POLICIES.md).
