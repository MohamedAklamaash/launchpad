# App URLs, DNS and TLS

Every app URL, DNS record and certificate lives in the customer's own cloud account. Launchpad
holds no DNS zone, certificate or CDN of its own. The old platform zone
(`<app>.<label>.launchpad.aklamaash.me`) is a legacy path, off by default
(`deploy/ec2/RUNBOOK.md` §4f).

## Default URL: `https://d<id>.cloudfront.net/<app>`

For AWS ECS infrastructures, provisioning adds a CloudFront distribution in the customer's
account, in front of the environment's ALB. The Terraform is
`infra/aws/modules/cdn` in infrastructure-service.

- **TLS.** CloudFront's default certificate covers `*.cloudfront.net`, so no domain is needed.
  Viewers on HTTP are redirected to HTTPS.
- **Routing.** Apps are path-routed, the same as before: `/<app>` and `/<app>/*` rules on the
  ALB. Caching is off, and every viewer header and query string reaches the app.
- **Locking the ALB to CloudFront.** Three controls work together:
  - The ALB's security group admits only CloudFront's origin-facing prefix list on port 80.
  - CloudFront adds a random `X-Launchpad-Origin-Verify` header to every request, and each ALB
    rule requires it. A distribution someone else points at the ALB is not enough.
  - CloudFront reaches the ALB over HTTP, because no certificate can be issued for an
    `*.elb.amazonaws.com` name. A CloudFront VPC origin with an internal ALB would remove that
    hop; that is not built yet.
- **Gate.** The CDN needs policy v14 (v12 introduced the grants, but scoped `CreateDistribution` to
  `distribution/*`, which AWS denies; v14 grants it on `*`). An infrastructure onboarded earlier keeps its plain
  `http://<alb>/<app>` URL until the customer runs *Refresh policy*. Its next update then adds
  the distribution, and the stored app URLs move to it. Path rules created before then gain the
  origin header on the app's next deploy.
- **Data flow.** The worker saves the CloudFront domain, distribution id and header value on
  `Environment` (`app_domain`, `cdn_distribution_id`, `origin_verify_secret`).
  `environment.updated` carries them to application-service.
- **Demo.** v12 demo infrastructures get CloudFront-shaped outputs.

Not covered yet: EKS. Its ALB comes from the load-balancer controller after apply, so EKS keeps
its load-balancer URL.

## Custom domains

The dashboard's *Custom domains* panel on an app, or
`POST /api/infrastructures/<id>/custom-domains/`.

1. **Claim.**
   - Launchpad requests an ACM certificate for the hostname in the customer's account, in
     **us-east-1** (CloudFront requires that region). It returns an ownership TXT
     (`_launchpad-challenge.<host>`) and the ACM validation CNAME.
   - When a **public Route53 hosted zone in the customer's account** covers the hostname
     (longest suffix wins, private zones are skipped), Launchpad writes both records there
     through the assumed role. The response says `dns_mode: zone`, and each record says
     `written: true`.
   - Otherwise the response says `dns_mode: manual`, and the customer adds the records at their
     DNS provider.
2. **Verify.**
   - Needs the TXT (authoritative lookup) and the certificate `ISSUED`.
   - application-service then creates the domain's own CloudFront distribution: the alias,
     the certificate, SNI only, `TLSv1.2_2021`, and the same ALB origin and header. It also adds a
     host rule on the ALB's :80 listener that requires the header.
   - The distribution's `d<id>.cloudfront.net` comes back as `routing_record`.
   - In zone mode, Launchpad writes an alias A and AAAA record (target zone `Z2FDTNDATAQYW2`),
     which also works for an apex domain. It never overwrites a record it didn't write: if the
     hostname already has an A, AAAA or CNAME of the customer's, or the zone can't be read,
     nothing is written and the target is shown to set by hand.
   - In manual mode the customer adds a CNAME. An apex domain needs their provider's ALIAS or
     ANAME, or a Route53 zone.
3. **Remove, expire, lose a validation race, or fail re-validation.**
   - Launchpad first deletes the alias records it wrote, so the hostname never points at a
     distribution that is gone.
   - application-service then deletes the host rule, disables the distribution and deletes it
     once the change is deployed, which takes minutes. Until then the domain stays `DISABLING`,
     and the worker's sweep retries.
   - Then the remaining records Launchpad wrote are deleted (`CustomDomain.dns_records` lists
     exactly those), then the certificate.

**Nuke.** Custom domains are torn down in their own step, right after the apps and before
Terraform or the deployment role. The step repeats the teardown above until every domain is
DISABLED (up to 25 minutes, the distribution disable being the slow part). If any domain remains,
the nuke stops there with access intact, so running it again finishes the job. The final check
also scans us-east-1, where CloudFront distributions and their certificates are listed, and lists
any custom domain not yet DISABLED.

**What Launchpad can write.** The policy limits record changes to `CNAME`/`TXT`/`A`/`AAAA`. The
code refuses any name that is not the claimed hostname, its `_launchpad-challenge.` label, or
its ACM validation name. The cross-account rule that one hostname can be VALIDATED only once is
unchanged.

**Without a CDN yet.** A claim is refused with a hint to refresh the policy. The legacy `alb`
mode (certificate on the ALB, CNAME to the platform edge name) is used only when the legacy
zone is on.

A CloudFront alias is globally unique across all AWS accounts. A hostname already attached to
another distribution, including one of the customer's own, gives a 409 that says so.

## Other providers

The pieces are adapter hooks and data, so adding Cloud CDN, Front Door, Cloud DNS or Azure DNS
needs no new branches:

| Hook (infrastructure-service `CloudProviderAdapter`) | AWS | Later |
|---|---|---|
| `app_cdn_computes`, `app_cdn_min_policy_version` | `ecs_fargate`, 14 | Cloud CDN on a GKE/Cloud Run load balancer; Front Door |
| `cdn_certificate_region` | `us-east-1` | Certificate Manager / Front Door managed certificates |
| `custom_domain_mode(infra, env)` | `cdn` with `app_domain`, else legacy `alb` | the same |
| `customer_dns(infra, ...)` | the customer's Route53 zones | Cloud DNS, Azure DNS |

The dashboard names an app URL's source from the compute registry: the `cdn: {label,
hostSuffix}` field in `launchpad-frontend/lib/providers/*`.
