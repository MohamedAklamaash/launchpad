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
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "nuke_runs"
        indexes = [
            models.Index(fields=["infrastructure_id", "created_at"], name="nuke_infra_created_idx"),
        ]

    def step(self, key: str) -> dict | None:
        return next((s for s in self.steps if s["key"] == key), None)

    def set_step(self, key: str, status: str, detail: str | None = None) -> None:
        for s in self.steps:
            if s["key"] == key:
                s["status"] = status
                s["detail"] = detail
                return
        self.steps.append({"key": key, "label": key, "status": status, "detail": detail})
