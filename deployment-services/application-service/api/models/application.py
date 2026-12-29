import secrets

from django.conf import settings
from django.db import models
from shared.utils.uuid import uuid7_pk

from api.fields import EncryptedJSONField
from api.models.infrastructure import Infrastructure


class Application(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, null=True)

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    infrastructure = models.ForeignKey(Infrastructure, on_delete=models.CASCADE)
    
    alloted_cpu = models.FloatField(default=0.0)
    alloted_memory = models.FloatField(default=0.0)
    alloted_storage = models.FloatField(default=0.0)
    # Machine type of a VM target (catalog `machine_sizes`); empty on managed compute.
    machine_size = models.CharField(max_length=40, blank=True, default='')

    source_provider = models.CharField(max_length=16, default='github')
    project_remote_url = models.CharField(max_length=255)
    project_branch = models.CharField(max_length=255)
    project_commit_hash = models.CharField(max_length=255)

    github_webhook_secret = models.CharField(max_length=64, null=True, blank=True)

    auto_deploy_paused = models.BooleanField(default=False)

    kind = models.CharField(max_length=16, default='web')
    job_config = models.JSONField(default=dict, blank=True)
    job_state = models.JSONField(default=dict, blank=True)

    alerts_enabled = models.BooleanField(default=True)
    health_state = models.CharField(max_length=16, blank=True, default='')
    health_changed_at = models.DateTimeField(null=True, blank=True)
    health_alert_open = models.BooleanField(default=False)
    preview_deployments = models.BooleanField(default=False)
    preview_max_concurrent = models.PositiveSmallIntegerField(default=3)
    preview_database_ids = models.JSONField(default=list, blank=True)

    last_webhook_at = models.DateTimeField(null=True, blank=True)
    last_webhook_result = models.CharField(max_length=32, null=True, blank=True)

    organization_id = models.UUIDField(editable=False)

    class Meta:
        unique_together = [('infrastructure', 'name')]
        indexes = [
            models.Index(fields=['user', 'infrastructure']),
            models.Index(fields=['status']),
        ]
    version = models.IntegerField(default=1)

    dockerfile_path = models.CharField(max_length=255, default="Dockerfile", blank=True)
    build_strategy = models.CharField(
        max_length=16, default="auto",
        choices=[("auto", "Dockerfile if present, otherwise buildpacks"), ("dockerfile", "Dockerfile"),
                 ("buildpacks", "Buildpacks")],
    )
    build_context = models.CharField(max_length=255, default="", blank=True, null=True)
    port = models.IntegerField(default=8080)
    build_command = models.CharField(max_length=255, blank=True, null=True)
    start_command = models.CharField(max_length=255, blank=True, null=True)
    install_command = models.CharField(max_length=255, blank=True, null=True)

    envs = EncryptedJSONField(default=dict, null=True, blank=True)
    metadata = models.JSONField(default=dict, null=True, blank=True)
    attached_database_ids = models.JSONField(default=list, blank=True)
    
    status = models.CharField(
        max_length=50,
        choices=[
            ('CREATED', 'Created'),
            ('BUILDING', 'Building'),
            ('PUSHING_IMAGE', 'Pushing Image'),
            ('DEPLOYING', 'Deploying'),
            ('ACTIVE', 'Active'),
            ('SLEEPING', 'Sleeping'),
            ('FAILED', 'Failed'),
        ],
        default='CREATED'
    )
    
    task_definition_arn = models.CharField(max_length=512, null=True, blank=True)
    service_arn = models.CharField(max_length=512, null=True, blank=True)
    target_group_arn = models.CharField(max_length=512, null=True, blank=True)
    listener_rule_arn = models.CharField(max_length=512, null=True, blank=True)
    host_forward_rule_arn = models.CharField(max_length=512, null=True, blank=True)
    host_route_applied = models.BooleanField(default=False)
    deployment_url = models.CharField(max_length=512, null=True, blank=True)
    build_id = models.CharField(max_length=255, null=True, blank=True)
    build_task_id = models.CharField(max_length=64, null=True, blank=True)
    error_message = models.TextField(null=True, blank=True)

    log_group_name = models.CharField(max_length=512, null=True, blank=True)

    task_family = models.CharField(max_length=255, null=True, blank=True)

    runtime_refs = models.JSONField(null=True, blank=True)
    
    is_sleeping = models.BooleanField(default=False)
    desired_count = models.IntegerField(default=1)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name

    def issue_webhook_secret(self) -> str:
        self.github_webhook_secret = secrets.token_urlsafe(32)
        self.save(update_fields=["github_webhook_secret"])
        return self.github_webhook_secret
