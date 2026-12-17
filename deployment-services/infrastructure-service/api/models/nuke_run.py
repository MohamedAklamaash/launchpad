from django.db import models
from shared.utils.uuid import uuid7_pk

NUKE_STEP_DEFINITIONS = [
    ("apps", "Delete applications"),
    ("custom_domains", "Remove custom domains (CloudFront, certificate, DNS records we wrote)"),
    ("databases", "Delete pre-existing database snapshots (kept if you chose to keep them)"),
    ("terraform_teardown", "Tear down custom domains, EKS orphans, and Terraform-managed infrastructure (no final DB snapshot)"),
    ("leftovers", "Remove CodeBuild project/role, log groups, and app security group"),
    ("sweep", "Delete anything else still tagged with this infrastructure"),
    ("state_backend", "Remove or keep the shared Terraform state backend"),
    ("verify", "Verify nothing Launchpad created is left in the account"),
    ("deployment_role", "Remove or update the shared deployment role"),
]


def initial_steps() -> list[dict]:
    return [
        {"key": key, "label": label, "status": "pending", "detail": None}
        for key, label in NUKE_STEP_DEFINITIONS
    ]


PHASES = ("PENDING", "DESTROYING", "SWEEPING", "VERIFYING", "ACCESS_REVOKED", "DELETED")
PHASE_CHOICES = [(p, p.replace("_", " ").title()) for p in PHASES]


class NukeRun(models.Model):
    STATUS_CHOICES = [
        ("PENDING", "Pending"),
        ("RUNNING", "Running"),
        ("FAILED", "Failed"),
        ("COMPLETED", "Completed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    infrastructure_id = models.UUIDField(db_index=True)
    infrastructure_name = models.CharField(max_length=255)
    user_id = models.UUIDField(db_index=True)
    confirm_name = models.CharField(max_length=255)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="PENDING")
    steps = models.JSONField(default=list)
    leftovers = models.JSONField(default=list)
    # Teardown state machine (api/services/teardown_orchestrator.py, docs/TEARDOWN.md).
    phase = models.CharField(max_length=20, choices=PHASE_CHOICES, default="PENDING")
    provider = models.CharField(max_length=20, blank=True, default="")
    options = models.JSONField(default=dict)
    # Per-resource progress: Resource.to_dict() rows, latest status per (kind, id).
    resources = models.JSONField(default=list)
    # Verify/access reports and, once DELETED, the "nothing left" certificate.
    report = models.JSONField(default=dict)
    # Customer-run verifier callback (POST /infrastructures/nuke/customer-report): SHA-256 of a
    # run-scoped token minted on request after the run completes.
    report_token_hash = models.CharField(max_length=128, null=True, blank=True, db_index=True)
    report_token_expires_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "nuke_runs"
        indexes = [
            models.Index(fields=["infrastructure_id", "created_at"], name="nuke_infra_created_idx"),
        ]

    def record_resource(self, resource: dict) -> None:
        key = (resource.get("kind"), resource.get("id"))
        for i, existing in enumerate(self.resources):
            if (existing.get("kind"), existing.get("id")) == key:
                self.resources[i] = resource
                return
        self.resources.append(resource)

    def step(self, key: str) -> dict | None:
        return next((s for s in self.steps if s["key"] == key), None)

    def set_step(self, key: str, status: str, detail: str | None = None) -> None:
        for s in self.steps:
            if s["key"] == key:
                s["status"] = status
                s["detail"] = detail
                return
        self.steps.append({"key": key, "label": key, "status": status, "detail": detail})
