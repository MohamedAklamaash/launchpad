from rest_framework import serializers

COMMAND_HELP = {
    "install_command": "Optional. Buildpack builds only: the dependency install step, when Launchpad's builder can honour it (Node.js).",
    "build_command": "Optional. Buildpack builds only: the build step, as a package.json script (Node.js), e.g. 'npm run build'.",
    "start_command": "Optional, one line. Starts the app: written as the Procfile web entry for a buildpack build, or replaces the image CMD (ENTRYPOINT is kept) for a Dockerfile build.",
}


class AppListItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    cpu = serializers.FloatField(help_text="CPU in vCPU")
    memory = serializers.FloatField(help_text="Memory in GB")
    port = serializers.IntegerField()
    status = serializers.CharField(help_text="CREATED | BUILDING | DEPLOYING | ACTIVE | SLEEPING | FAILED")
    is_sleeping = serializers.BooleanField()
    health_state = serializers.ChoiceField(choices=["healthy", "degraded", "unhealthy", "sleeping", "deploying", "not_deployed"])
    health_reason = serializers.CharField()
    alerts_enabled = serializers.BooleanField()
    updated_at = serializers.DateTimeField()


class FailureSnippetSerializer(serializers.Serializer):
    title = serializers.CharField()
    language = serializers.CharField()
    code = serializers.CharField()


class FailureActionSerializer(serializers.Serializer):
    label = serializers.CharField()
    field = serializers.ChoiceField(choices=["install_command", "build_command", "start_command"])


class FailureHintSerializer(serializers.Serializer):
    code = serializers.CharField()
    reason = serializers.CharField()
    next_step = serializers.CharField()
    steps = serializers.ListField(child=serializers.CharField(), help_text="Numbered fix: screen, setting, command")
    snippet = FailureSnippetSerializer(allow_null=True, help_text="Copy-ready code block for the fix")
    action = FailureActionSerializer(required=False, allow_null=True, help_text="Application setting that fixes it; the dashboard opens it")
    deployment_id = serializers.CharField(required=False, allow_null=True, help_text="Reference to quote when reporting the failure")


class AppDetailSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    description = serializers.CharField(allow_null=True)
    infrastructure_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=["CREATED","BUILDING","DEPLOYING","ACTIVE","SLEEPING","FAILED"])
    is_sleeping = serializers.BooleanField()
    health_state = serializers.ChoiceField(choices=["healthy", "degraded", "unhealthy", "sleeping", "deploying", "not_deployed"])
    health_reason = serializers.CharField()
    alerts_enabled = serializers.BooleanField(help_text="Email owners and admins when a deploy fails or a running app turns unhealthy or recovers")
    auto_deploy_paused = serializers.BooleanField()
    webhook_configured = serializers.BooleanField()
    last_webhook_at = serializers.DateTimeField(allow_null=True)
    last_webhook_result = serializers.CharField(allow_null=True)
    cpu = serializers.FloatField(help_text="CPU in vCPU")
    machine_size = serializers.CharField(allow_blank=True, help_text="VM targets: the chosen machine type")
    memory = serializers.FloatField(help_text="Memory in GB")
    storage = serializers.FloatField()
    port = serializers.IntegerField()
    url = serializers.CharField(help_text="GitHub repo URL")
    branch = serializers.CharField()
    dockerfile_path = serializers.CharField()
    build_strategy = serializers.ChoiceField(choices=["auto", "dockerfile", "buildpacks"])
    install_command = serializers.CharField(allow_blank=True, help_text=COMMAND_HELP["install_command"])
    build_command = serializers.CharField(allow_blank=True, help_text=COMMAND_HELP["build_command"])
    start_command = serializers.CharField(allow_blank=True, help_text=COMMAND_HELP["start_command"])
    envs = serializers.DictField(child=serializers.CharField())
    attached_database_ids = serializers.ListField(child=serializers.UUIDField())
    deployment_url = serializers.CharField(allow_null=True)
    host_url = serializers.CharField(allow_null=True, help_text="F1b: null until TLS/DNS are live and this app has a host-mode route")
    host_url_status = serializers.CharField(allow_null=True, help_text="Why host_url is null, e.g. 'tls_not_issued', 'dns_not_synced'")
    infrastructure_exited = serializers.BooleanField(help_text="H2: true once this app's infrastructure completed the exit flow — deploy/rollback/create/webhook actions are refused")
    build_id = serializers.CharField(allow_null=True)
    error_message = serializers.CharField(allow_null=True)
    failure_hint = FailureHintSerializer(
        allow_null=True, help_text="Plain-language reason and next step when error_message matches a known failure",
    )
    webhook_hint = FailureHintSerializer(
        allow_null=True, help_text="Fix for a rejected or failed last push webhook delivery",
    )
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()


class AppCreateSerializer(serializers.Serializer):
    name = serializers.CharField(help_text="Application name")
    infrastructure_id = serializers.UUIDField(help_text="Target infrastructure UUID")
    project_remote_url = serializers.CharField(help_text="GitHub repo URL, e.g. https://github.com/user/repo")
    project_branch = serializers.CharField(help_text="Branch to deploy, e.g. main")
    description = serializers.CharField(required=False)
    project_commit_hash = serializers.CharField(required=False, help_text="Specific commit SHA (optional)")
    dockerfile_path = serializers.CharField(required=False, default="Dockerfile")
    build_strategy = serializers.ChoiceField(choices=["auto", "dockerfile", "buildpacks"], required=False, default="auto")
    install_command = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=255, help_text=COMMAND_HELP["install_command"])
    build_command = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=255, help_text=COMMAND_HELP["build_command"])
    start_command = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=255, help_text=COMMAND_HELP["start_command"])
    port = serializers.IntegerField(required=False, default=8080)
    alloted_cpu = serializers.FloatField(required=False, help_text="Optional on managed compute (default 0.25 vCPU; ECS Fargate must be one of: 0.25, 0.5, 1.0, 2.0, 4.0). Ignored on VM targets: pick machine_size.")
    alloted_memory = serializers.FloatField(required=False, help_text="Optional on managed compute (default 0.5 GB; ECS Fargate: 0.5-2.0 GB depending on CPU tier). Ignored on VM targets.")
    machine_size = serializers.CharField(required=False, help_text="VM targets only: a machine type from the compute's machine_sizes in /api/infrastructures/capabilities (default: the smallest)")
    envs = serializers.DictField(child=serializers.CharField(), required=False, help_text='e.g. {"NODE_ENV":"production"}')
    attached_database_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False,
        help_text="Active managed databases of the same infrastructure to attach; their connection variables are injected at deploy.",
    )


class AppCreateResponseSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class AppUpdateSerializer(serializers.Serializer):
    description = serializers.CharField(required=False)
    alerts_enabled = serializers.BooleanField(required=False)
    envs = serializers.DictField(child=serializers.CharField(), required=False, help_text='e.g. {"NODE_ENV":"production"}')
    alloted_cpu = serializers.FloatField(required=False, help_text="CPU in vCPU (ECS Fargate must be one of: 0.25, 0.5, 1.0, 2.0, 4.0)")
    alloted_memory = serializers.FloatField(required=False, help_text="Memory in GB (ECS Fargate: 0.5-2.0 GB depending on CPU tier)")
    machine_size = serializers.CharField(required=False, help_text="VM targets only: a machine type from the capabilities catalog")
    port = serializers.IntegerField(required=False)
    project_branch = serializers.CharField(required=False)
    dockerfile_path = serializers.CharField(required=False)
    build_strategy = serializers.ChoiceField(choices=["auto", "dockerfile", "buildpacks"], required=False)
    install_command = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=255, help_text=COMMAND_HELP["install_command"])
    build_command = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=255, help_text=COMMAND_HELP["build_command"])
    start_command = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=255, help_text=COMMAND_HELP["start_command"])
    attached_database_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False,
        help_text="Full replacement list. Does not trigger a redeploy — redeploy to apply.",
    )


class AppUpdateResponseSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    description = serializers.CharField(allow_null=True)
    envs = serializers.DictField(child=serializers.CharField())
    alloted_cpu = serializers.FloatField(help_text="CPU in vCPU")
    alloted_memory = serializers.FloatField(help_text="Memory in GB")
    machine_size = serializers.CharField(allow_blank=True)
    port = serializers.IntegerField()
    install_command = serializers.CharField(allow_blank=True)
    build_command = serializers.CharField(allow_blank=True)
    start_command = serializers.CharField(allow_blank=True)
    attached_database_ids = serializers.ListField(child=serializers.UUIDField())
    alerts_enabled = serializers.BooleanField()
    updated_at = serializers.DateTimeField()


class QueuedResponseSerializer(serializers.Serializer):
    message = serializers.CharField()
    application_id = serializers.UUIDField()
    status = serializers.CharField(help_text="Always 'QUEUED'")


class SleepResponseSerializer(serializers.Serializer):
    message = serializers.CharField()
    application_id = serializers.UUIDField()
    status = serializers.CharField(help_text="Always 'SLEEPING'")


class WakeResponseSerializer(serializers.Serializer):
    message = serializers.CharField()
    application_id = serializers.UUIDField()
    status = serializers.CharField(help_text="The application's stored status — 'DEPLOYING' until the background wake job confirms it is healthy and flips it to 'ACTIVE'")


class ErrorSerializer(serializers.Serializer):
    error = serializers.CharField()


class DeploymentListItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    image_tag = serializers.CharField()
    commit_sha = serializers.CharField(allow_null=True)
    compute_type = serializers.CharField()
    status = serializers.CharField()
    triggered_by = serializers.CharField()
    created_at = serializers.DateTimeField()
    rollback_addressable = serializers.BooleanField(
        help_text="False for a row tagged 'latest' (predates the per-commit buildspec) — not a valid rollback target",
    )
    has_build_logs = serializers.BooleanField(
        help_text="True if this row's image came from a platform build whose logs can still be tailed",
    )


class RollbackPreviewSerializer(serializers.Serializer):
    deployment_id = serializers.UUIDField()
    image_tag = serializers.CharField()
    commit_sha = serializers.CharField(allow_null=True)
    compute_type = serializers.CharField()
    cpu = serializers.FloatField(help_text="CPU in vCPU")
    memory = serializers.FloatField(help_text="Memory in GB")
    port = serializers.IntegerField()
    deployed_at = serializers.DateTimeField()
    added_keys = serializers.ListField(child=serializers.CharField())
    removed_keys = serializers.ListField(child=serializers.CharField())
    values_changed = serializers.BooleanField(help_text="Derived from a content hash — no env values are ever returned")


class RollbackQueuedSerializer(serializers.Serializer):
    message = serializers.CharField()
    application_id = serializers.UUIDField()
    deployment_id = serializers.UUIDField()
    status = serializers.CharField(help_text="Always 'QUEUED'")


class WebhookSecretResponseSerializer(serializers.Serializer):
    webhook_url = serializers.CharField()
    secret = serializers.CharField(help_text="Shown only at issue/rotate time; not retrievable later")
    provider = serializers.CharField()
    registered = serializers.BooleanField(help_text="True when Launchpad registered the webhook with the provider itself")
    instructions = serializers.CharField()
