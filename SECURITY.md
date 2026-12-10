# Security policy

## Reporting a vulnerability

Launchpad has no security email address and no private advisory channel (GitHub private
vulnerability reporting is not enabled). Where a report goes depends on what it is about.

### Something inside your organization

Access, members, roles, an unexpected invitation, or a member account you believe is
compromised: report it to your **organization's owner**, the person who created the
organization in Launchpad or whoever ownership was later transferred to. Members can see
the owner under **Settings → Organization** in the dashboard. The owner can remove members,
change roles and revoke invitations (admins can too, for developers and viewers only).
Launchpad staff do not triage these.

### A bug in Launchpad itself

A flaw in the platform services, the onboarding script or the IAM policy cannot be fixed
by an organization owner, and there is **no dedicated platform security channel yet**.
Open a GitHub issue titled "Security contact request" with **no details**, and the
maintainer will arrange a private way to receive them. Do not put vulnerability details
in a public issue.

When you report, include what you found, how to reproduce it, and what an attacker could
do with it.

## Scope

The Launchpad services in this repository, the onboarding script
(`app_scripts/create_aws_role.sh`) and the IAM policy it installs
(`deployment-services/infrastructure-service/api/cloud_providers/aws/iam_policy/policy.json`).

What the IAM role can do in a customer account, and what Launchpad stores, is described on
the public `/security` page and in [docs/IAM_POLICIES.md](docs/IAM_POLICIES.md).
