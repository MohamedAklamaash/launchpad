"""Findings: the SRE signals a DiscoveryPort raised on inventory rows (InventoryItem.flags),
turned into one provider-neutral list for the dashboard's Findings tab.

A port only decides *that* a row is, say, open to the world; the wording, severity, group and
cost attribution live here, so AWS, GCP, Azure and a cluster you bring all produce the same tab.
Costs are the row's own list-price estimate (the price tables of the provider's teardown
catalog), never a second price table.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from api.cloud_providers import discovery as d

GROUP_EXPOSURE = "exposure"
GROUP_COST = "cost"
GROUP_HYGIENE = "hygiene"
GROUP_VERSION = "version"
GROUPS = (GROUP_EXPOSURE, GROUP_COST, GROUP_HYGIENE, GROUP_VERSION)

SEVERITY_HIGH = "high"
SEVERITY_MEDIUM = "medium"
SEVERITY_LOW = "low"
SEVERITY_INFO = "info"
SEVERITIES = (SEVERITY_HIGH, SEVERITY_MEDIUM, SEVERITY_LOW, SEVERITY_INFO)
_RANK = {s: i for i, s in enumerate(SEVERITIES)}

# flag -> (group, severity, title, what to do). {name} is the row's name.
RULES = {
    d.FLAG_OPEN_TO_WORLD: (GROUP_EXPOSURE, SEVERITY_HIGH, "{name} allows inbound traffic from anywhere",
                           "Narrow the source to your own addresses, or limit it to ports 80 and 443 behind a load balancer."),
    d.FLAG_PUBLIC_DATABASE: (GROUP_EXPOSURE, SEVERITY_HIGH, "{name} is publicly accessible",
                             "Turn off public accessibility and reach it through the VPC, a bastion or a VPN."),
    d.FLAG_PUBLIC_BUCKET: (GROUP_EXPOSURE, SEVERITY_HIGH, "{name} may be readable from the internet",
                           "Turn on all four public access block settings unless this bucket serves a public site."),
    d.FLAG_PUBLIC_INSTANCE: (GROUP_EXPOSURE, SEVERITY_LOW, "{name} has a public IP address",
                             "Put it in a private subnet behind a load balancer or NAT gateway if it does not serve the internet."),
    d.FLAG_OPEN_WEB: (GROUP_EXPOSURE, SEVERITY_INFO, "{name} is open to the internet on web ports only",
                      "Expected for a load balancer's security group; check that nothing else uses it."),
    d.FLAG_INTERNET_FACING: (GROUP_EXPOSURE, SEVERITY_INFO, "{name} is reachable from the internet",
                             "Expected for public services; make it internal if only your VPC needs it."),
    d.FLAG_PUBLIC_SUBNET: (GROUP_EXPOSURE, SEVERITY_INFO, "{name} is a public subnet",
                           "Instances here get a route to the internet gateway; keep databases out of it."),
    d.FLAG_IDLE_NAT: (GROUP_COST, SEVERITY_MEDIUM, "{name} looks idle",
                      "Nothing Launchpad can see runs in its network. Delete it if the network is unused; it bills every hour."),
    d.FLAG_NO_HEALTHY_TARGETS: (GROUP_COST, SEVERITY_MEDIUM, "{name} has no healthy targets",
                                "It bills every hour while serving nothing. Fix the targets or delete it."),
    d.FLAG_UNATTACHED_IP: (GROUP_COST, SEVERITY_LOW, "{name} is not attached to anything",
                           "Release it, or attach it; public IPv4 addresses bill whether used or not."),
    d.FLAG_UNATTACHED_VOLUME: (GROUP_COST, SEVERITY_LOW, "{name} is not attached to an instance",
                               "Snapshot and delete it if its data is no longer needed."),
    d.FLAG_STOPPED_WITH_VOLUMES: (GROUP_COST, SEVERITY_LOW, "{name} is stopped but its volumes still bill",
                                  "Terminate it, or snapshot the volumes, if it will not be started again."),
    d.FLAG_UNENCRYPTED: (GROUP_HYGIENE, SEVERITY_MEDIUM, "{name} is not encrypted at rest",
                         "Enable encryption; most services need a snapshot-and-restore to turn it on."),
    d.FLAG_NO_BACKUPS: (GROUP_HYGIENE, SEVERITY_MEDIUM, "{name} keeps no automated backups",
                        "Set a backup retention of at least 7 days."),
    d.FLAG_NO_FLOW_LOGS: (GROUP_HYGIENE, SEVERITY_LOW, "{name} has no flow logs",
                          "Enable VPC flow logs to a log group or bucket for incident investigation."),
    d.FLAG_NO_RETENTION: (GROUP_HYGIENE, SEVERITY_LOW, "{name} keeps logs forever",
                          "Set a retention period; stored log bytes bill every month."),
    d.FLAG_UNTAGGED: (GROUP_HYGIENE, SEVERITY_LOW, "{name} has no tags",
                      "Tag it with an owner and a purpose so cost and ownership can be traced."),
    d.FLAG_NO_VERSIONING: (GROUP_HYGIENE, SEVERITY_INFO, "{name} has versioning off",
                           "Turn on versioning if objects here must survive an accidental overwrite or delete."),
    d.FLAG_SINGLE_AZ: (GROUP_HYGIENE, SEVERITY_INFO, "{name} runs in a single availability zone",
                       "Enable Multi-AZ if an outage of one zone must not take it down."),
    d.FLAG_EOL_VERSION: (GROUP_VERSION, SEVERITY_MEDIUM, "{name} runs a version past standard support",
                         "Upgrade; extended support bills extra or the version stops receiving fixes."),
    d.FLAG_EOL_SOON: (GROUP_VERSION, SEVERITY_LOW, "{name} runs a version whose standard support ends soon",
                      "Plan the upgrade before the date in the row's details."),
}
assert set(RULES) == set(d.FLAGS), set(d.FLAGS) ^ set(RULES)


@dataclass(frozen=True)
class Finding:
    id: str
    flag: str
    group: str
    severity: str
    title: str
    remedy: str
    item_id: str
    item_name: str
    kind: str
    category: str
    region: str | None
    launchpad_managed: bool
    launchpad_infra_id: str | None
    console_url: str | None
    # The row's own list-price estimate, carried for cost findings only.
    est_monthly_usd: float | None
    # A short provider fact behind the finding (the open rule, the version, the state).
    evidence: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _evidence(item: d.InventoryItem, flag: str) -> str | None:
    details = item.details or {}
    if flag in (d.FLAG_OPEN_TO_WORLD, d.FLAG_OPEN_WEB):
        rules = [r for r in details.get("inbound", []) if isinstance(r, dict) and r.get("source") in ("0.0.0.0/0", "::/0")]
        if rules:
            return "; ".join(f"{r.get('protocol', '')} {r.get('ports', '')} from {r.get('source')}".strip() for r in rules[:4])
    if flag in (d.FLAG_EOL_VERSION, d.FLAG_EOL_SOON):
        parts = [f"version {item.version}" if item.version else None, item.attributes.get("support_ends") and f"standard support ends {item.attributes['support_ends']}"]
        return ", ".join(p for p in parts if p) or None
    if flag == d.FLAG_NO_HEALTHY_TARGETS:
        return f"{item.counts.get('healthy_targets', 0)} healthy of {item.counts.get('targets', 0)} targets"
    if flag == d.FLAG_STOPPED_WITH_VOLUMES:
        return f"{item.counts.get('volumes', 0)} volumes, {item.counts.get('volume_gib', 0)} GiB"
    if flag == d.FLAG_UNATTACHED_VOLUME:
        return f"{item.counts.get('gib', 0)} GiB {item.attributes.get('volume_type', '')}".strip()
    if flag == d.FLAG_PUBLIC_INSTANCE:
        return item.attributes.get("public_ip")
    if flag == d.FLAG_NO_BACKUPS:
        return "backup retention 0 days"
    if item.status:
        return item.status
    return None


def build_findings(inventory: d.Inventory) -> list[Finding]:
    """Every flag on every row, as a Finding, most severe (then most expensive) first."""
    findings = []
    for section in inventory.sections:
        for item in section.items:
            for flag in item.flags:
                group, severity, title, remedy = RULES[flag]
                findings.append(Finding(
                    id=f"{flag}:{item.id}", flag=flag, group=group, severity=severity,
                    title=title.format(name=item.name), remedy=remedy, item_id=item.id, item_name=item.name,
                    kind=item.kind, category=item.category, region=item.region,
                    launchpad_managed=item.launchpad_managed, launchpad_infra_id=item.launchpad_infra_id,
                    console_url=item.console_url,
                    est_monthly_usd=item.est_monthly_usd if group == GROUP_COST else None,
                    evidence=_evidence(item, flag),
                ))
    findings.sort(key=lambda f: (_RANK[f.severity], -(f.est_monthly_usd or 0), f.title))
    return findings


def findings_summary(findings) -> dict:
    """Counts per severity and group, plus the monthly list price of every cost finding."""
    by_severity = dict.fromkeys(SEVERITIES, 0)
    by_group = dict.fromkeys(GROUPS, 0)
    leak = 0.0
    for finding in findings:
        by_severity[finding.severity] += 1
        by_group[finding.group] += 1
        leak += finding.est_monthly_usd or 0
    return {"total": len(findings), "by_severity": by_severity, "by_group": by_group,
            "cost_leak_monthly_usd": round(leak, 2)}
