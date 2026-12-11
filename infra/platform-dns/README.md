# Platform DNS zone — `launchpad.aklamaash.me`

> **Legacy, not needed by default.** App URLs, DNS and TLS live in the customer's own account.
> This zone is used only when `LEGACY_PLATFORM_DNS_ENABLED=true` (`deploy/ec2/RUNBOOK.md` §4f).

**This is the first platform-owned infrastructure in the repo.** Everything under
`deployment-services/infrastructure-service/infra/aws/` provisions the *customer's*
account; this provisions Launchpad's own. `CLAUDE.md` said nothing provisioned platform
infrastructure — that stops being true here, which is worth knowing before you apply it.

It exists because TLS needs somewhere to write ACM validation records and the `edge.`
indirection. It is the first shared, all-tenant asset in a product sold on "nothing of
yours lives with us", so the blast radius is designed down rather than assumed small.

## Why a delegated subdomain and not the root

`aklamaash.me` stays exactly where it is, with its own nameservers and its own records.
Only `launchpad.aklamaash.me` is delegated into this zone.

That is not cosmetic. Your mail, and anything else on the root, are **not in this zone at
all** — so the DNS writer below cannot touch them even if its IAM condition were wrong.
Delegating the apex instead would have put every existing `aklamaash.me` record behind this
account and required recreating them here before delegation, or they would stop resolving.

App URLs become `{slug}.{dns_label}.launchpad.aklamaash.me`.

## Apply it in a dedicated AWS account

Not the platform account that holds the AssumeRole principal, and not a customer account.
A credential leaked from here then grants DNS for one delegated subdomain and nothing else.

```bash
cd infra/platform-dns
terraform init
terraform apply          # platform_base_domain defaults to launchpad.aklamaash.me
```

## Delegate — an NS record, not a nameserver change

This is the step that differs from delegating a root domain. You are **not** touching
`aklamaash.me`'s nameservers at the registrar. You are adding one record *inside* the
existing `aklamaash.me` zone, wherever that is hosted today:

```bash
terraform output name_servers
```

Then in the `aklamaash.me` zone:

| Name | Type | Value |
|---|---|---|
| `launchpad` | `NS` | the four nameservers from that output |

Verify:

```bash
dig NS launchpad.aklamaash.me +short     # must return the four above
```

Propagation is usually minutes for a fresh subdomain, but allow hours. **Do this as soon
as the account exists** — it is wall-clock, not work, and it gates every end-to-end test of
the TLS work.

## Create the access key out of band

Deliberately not a terraform resource. An `aws_iam_access_key` would put the secret in
state, and state is a file people copy.

```bash
aws iam create-access-key --user-name launchpad-platform-dns-writer
```

Wire the result into the service that writes records:

```
PLATFORM_BASE_DOMAIN=launchpad.aklamaash.me
PLATFORM_DNS_ZONE_ID=<hosted_zone_id output>
PLATFORM_DNS_ACCESS_KEY_ID=...
PLATFORM_DNS_SECRET_ACCESS_KEY=...
```

These must **not** be read by the provisioning worker. That process already holds
`JWT_SECRET`, `INTERNAL_API_TOKEN`, database credentials and the platform AWS keys; adding
authoritative DNS to it is the concentration this design exists to prevent. The writer
belongs behind its own process or internal endpoint.

## What the policy allows, and why that shape

| | |
|---|---|
| Read | `GetHostedZone`, `ListResourceRecordSets` on this zone only |
| Poll | `GetChange` on `*` — the API takes an opaque change id and AWS publishes no ARN for it |
| Write | `ChangeResourceRecordSets` on this zone, **only** for names two or more labels below the zone apex, **and only** `CNAME` records |

Every record Launchpad writes lives at `<something>.<dns_label>.launchpad.aklamaash.me`:
`edge.<label>....`, the wildcard `*.<label>....`, and the ACM validation CNAME. All are two
labels below the zone apex.

So `launchpad.aklamaash.me` itself, and any single-label record under it, are unreachable
from this credential. Combined with the root living in a different zone entirely, a bug in
hostname construction cannot take your mail offline or touch the root.

It does **not** isolate tenants from each other: every tenant's records match the same
two-label pattern, so this credential can still write another infrastructure's `edge.`
record. Cross-tenant isolation has to come from the writer service validating the
`dns_label` it is asked to write, not from this policy.

`ForAllValues` rather than `ForAnyValue` means a batch containing a single disallowed name
is rejected whole rather than partially applied. Because `ForAllValues` is vacuously true
when the key is missing, a `Null` condition requires the key to be present.

## Verify the guard before relying on it

The write restriction depends on the `route53:ChangeResourceRecordSetsNormalizedRecordNames`
condition key — specifically on it being populated for every change and normalised the way
the pattern assumes. **I have not verified that against current AWS documentation.** Test
it before treating it as a control rather than defence in depth:

```bash
ZONE=<hosted_zone_id output>

# Must SUCCEED — two labels below the apex
aws route53 change-resource-record-sets --hosted-zone-id "$ZONE" \
  --change-batch '{"Changes":[{"Action":"UPSERT","ResourceRecordSet":{"Name":"edge.0123456789abcdef.launchpad.aklamaash.me","Type":"CNAME","TTL":60,"ResourceRecords":[{"Value":"example.com"}]}}]}'

# Must be DENIED — the zone apex
aws route53 change-resource-record-sets --hosted-zone-id "$ZONE" \
  --change-batch '{"Changes":[{"Action":"UPSERT","ResourceRecordSet":{"Name":"launchpad.aklamaash.me","Type":"TXT","TTL":60,"ResourceRecords":[{"Value":"\"should-not-apply\""}]}}]}'

# Must be DENIED — wrong record type at an otherwise-legal two-label name
aws route53 change-resource-record-sets --hosted-zone-id "$ZONE" \
  --change-batch '{"Changes":[{"Action":"UPSERT","ResourceRecordSet":{"Name":"ns.0123456789abcdef.launchpad.aklamaash.me","Type":"NS","TTL":60,"ResourceRecords":[{"Value":"ns1.example.com"}]}}]}'
```

If any of these succeed, the corresponding condition is not doing what this file claims and
the guard needs rethinking before any TLS work proceeds. Clean up the first record
afterwards.

## Alerting on denied writes

Built (F1b part 1): a single-region CloudTrail trail (`include_global_service_events =
true` — Route53 is global, so its calls are always recorded with `eventRegion =
"us-east-1"` regardless of a trail's home region) feeds an EventBridge rule matching a
denied `route53:ChangeResourceRecordSets` (`errorCode` prefixed `AccessDenied`), which
publishes to the `dns_write_denied_topic_arn` output. Subscribe an email/Slack/PagerDuty
endpoint to that topic out of band — deliberately not a terraform resource, the same
reasoning as the access key below. Not yet verified against a real AWS account; see
`plan/REAL-AWS-VALIDATION.md`.

## CNAME-only and CAA

The write statement also restricts `route53:ChangeResourceRecordSetsRecordTypes` to
`CNAME` — every record this writer ever creates (edge, wildcard, ACM validation) is a
CNAME, so this closes off NS (subdomain delegation), MX, and TXT as a second, independent
backstop alongside the name-shape condition. A CAA record at the apex (`issue`/`issuewild`
"amazon.com") restricts certificate issuance for this zone to Amazon's CA, so DNS control
alone can't be used to get a certificate issued by some other CA.

## Teardown

Deleting this zone orphans every `edge.` record pointing at a live ALB and every ACM
validation record. A dangling `edge.` CNAME to a deleted load balancer is textbook
subdomain takeover, and a retained validation record permanently authorises whichever
account holds it to issue certificates for a Launchpad hostname. Tear down tenant records
first, then the zone, then remove the `launchpad` NS record from `aklamaash.me`.
