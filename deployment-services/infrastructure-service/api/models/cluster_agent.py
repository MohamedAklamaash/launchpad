from django.db import models
from shared.utils.uuid import uuid7_pk


class ClusterAgent(models.Model):
    """Runtime state of the in-cluster agent of a bring-your-own Kubernetes infrastructure in agent
    mode (api/cloud_providers/byo/agent.py). The agent's credentials are not here: the token hash and
    the public key live in Infrastructure.provider_identity, the signing key sealed in
    provider_credential, so forgetting the infrastructure's credential forgets the agent."""

    infrastructure = models.OneToOneField(
        "api.Infrastructure", on_delete=models.CASCADE, related_name="cluster_agent", primary_key=True,
    )
    last_seen_at = models.DateTimeField(null=True, blank=True)
    agent_version = models.CharField(max_length=32, blank=True, default="")
    namespace = models.CharField(max_length=63, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)


class ClusterAgentCommand(models.Model):
    """One signed Kubernetes REST call queued for an agent, and its answer. Rows are short-lived:
    completed and expired commands are deleted by the agent module's sweep."""

    PENDING, RUNNING, DONE, EXPIRED = "PENDING", "RUNNING", "DONE", "EXPIRED"
    STATUS_CHOICES = [(s, s) for s in (PENDING, RUNNING, DONE, EXPIRED)]

    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    infrastructure = models.ForeignKey("api.Infrastructure", on_delete=models.CASCADE, related_name="agent_commands")
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=PENDING, db_index=True)
    signed = models.JSONField()
    result_status = models.IntegerField(null=True, blank=True)
    result_body = models.JSONField(null=True, blank=True)
    error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    picked_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["infrastructure", "status", "created_at"])]
