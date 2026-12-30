from pydantic import BaseModel, Field


class AppCreateBody(BaseModel):
    name: str = Field(example="my-app")
    infrastructure_id: str = Field(example="018e1234-abcd-7000-8000-000000000001")
    source_provider: str | None = Field(default=None, example="github", description="github (default), gitlab or bitbucket; the latter two need SOURCE_PROVIDERS_ENABLED")
    project_remote_url: str = Field(example="https://github.com/user/repo")
    project_branch: str | None = Field(default="main", example="main")
    description: str | None = None
    project_commit_hash: str | None = Field(default=None, example="abc1234")
    dockerfile_path: str | None = Field(default="Dockerfile", example="Dockerfile")
    port: int | None = Field(default=8080, example=8080)
    alloted_cpu: float | None = Field(default=None, example=0.25,
                                          description="Required by the service, no default applied. CPU in vCPU (ECS Fargate must be one of: 0.25, 0.5, 1.0, 2.0, 4.0)")
    alloted_memory: float | None = Field(default=None, example=0.5,
                                          description="Required by the service, no default applied. Memory in GB (ECS Fargate: 0.5-2.0 GB depending on CPU tier)")
    envs: dict[str, str] | None = Field(default=None, example={"NODE_ENV": "production"})
    kind: str | None = Field(default=None, description="web (default), worker or cron")
    start_command: str | None = Field(default=None, example="node server.js", description="One line, up to 255 characters. Starts the app: the Procfile web entry of a buildpack build, or the image CMD replacement of a Dockerfile build (the ENTRYPOINT is kept)")
    install_command: str | None = Field(default=None, example="npm ci", description="Buildpack builds only, optional: the dependency install step when the builder can honour it (Node.js)")
    build_command: str | None = Field(default=None, example="npm run build", description="Buildpack builds only, optional: the build step as a package.json script (Node.js)")
    schedule: str | None = Field(default=None, example="0 3 * * *", description="Cron only: 5-field cron expression")
    timezone: str | None = Field(default=None, example="UTC", description="Cron only: IANA time zone, default UTC")
    concurrency_policy: str | None = Field(default=None, description="Cron only: forbid (default) or replace")
    timeout_seconds: int | None = Field(default=None, description="Cron only: run time limit, 60 to 86400")
    retries: int | None = Field(default=None, description="Cron only: retries after a failed run, 0 to 5")


class AppCreateResponse(BaseModel):
    id: str
    name: str


class AppDetailResponse(BaseModel):
    id: str
    name: str
    description: str | None = None
    infrastructure_id: str
    status: str = Field(description="CREATED | BUILDING | DEPLOYING | ACTIVE | SLEEPING | FAILED")
    is_sleeping: bool
    health_state: str | None = Field(default=None, description="healthy | degraded | unhealthy | sleeping | deploying | not_deployed")
    health_reason: str | None = None
    kind: str = Field(default="web", description="web | worker | cron")
    start_command: str | None = None
    install_command: str | None = None
    build_command: str | None = None
    job: dict | None = Field(default=None, description="Cron only: schedule, time zone, next runs and what the target enforces")
    alerts_enabled: bool = True
    cpu: float = Field(description="CPU in vCPU")
    memory: float = Field(description="Memory in GB")
    storage: float
    port: int
    url: str
    branch: str
    dockerfile_path: str
    envs: dict[str, str] = {}
    attached_database_ids: list[str] = []
    deployment_url: str | None = None
    build_id: str | None = None
    error_message: str | None = None
    auto_deploy_paused: bool = False
    source_provider: str = "github"
    created_at: str
    updated_at: str


class AppListItem(BaseModel):
    id: str
    name: str
    cpu: float = Field(description="CPU in vCPU")
    memory: float = Field(description="Memory in GB")
    port: int
    kind: str = Field(default="web", description="web | worker | cron")
    status: str = Field(description="CREATED | BUILDING | DEPLOYING | ACTIVE | SLEEPING | FAILED")
    is_sleeping: bool
    health_state: str | None = Field(default=None, description="healthy | degraded | unhealthy | sleeping | deploying | not_deployed")
    health_reason: str | None = None
    alerts_enabled: bool = True
    updated_at: str


class AppUpdateBody(BaseModel):
    description: str | None = None
    alerts_enabled: bool | None = Field(
        default=None, description="Email owners and admins when a deploy fails or a running app turns unhealthy or recovers",
    )
    envs: dict[str, str] | None = Field(default=None, example={"NODE_ENV": "production"})
    alloted_cpu: float | None = Field(default=None, description="CPU in vCPU (ECS Fargate must be one of: 0.25, 0.5, 1.0, 2.0, 4.0)")
    alloted_memory: float | None = Field(default=None, description="Memory in GB (ECS Fargate: 0.5-2.0 GB depending on CPU tier)")
    port: int | None = None
    project_branch: str | None = None
    dockerfile_path: str | None = None
    start_command: str | None = Field(default=None, description="One line, up to 255 characters; empty clears it")
    install_command: str | None = Field(default=None, description="Buildpack builds only; empty clears it")
    build_command: str | None = Field(default=None, description="Buildpack builds only; empty clears it")
    schedule: str | None = None
    timezone: str | None = None
    concurrency_policy: str | None = None
    timeout_seconds: int | None = None
    retries: int | None = None
    attached_database_ids: list[str] | None = Field(
        default=None,
        description="Full replacement list of managed database ids to inject into this app. "
        "Does not trigger a redeploy — redeploy to apply.",
    )
    preview_deployments: bool | None = Field(
        default=None, description="Deploy a small copy per open pull request (needs the platform flag)",
    )
    preview_max_concurrent: int | None = Field(default=None, description="Most previews at once, 1 to 10")


class AppUpdateResponse(BaseModel):
    id: str
    name: str
    description: str | None = None
    envs: dict[str, str] = {}
    alloted_cpu: float = Field(description="CPU in vCPU")
    alloted_memory: float = Field(description="Memory in GB")
    port: int
    attached_database_ids: list[str] = []
    alerts_enabled: bool | None = None
    updated_at: str


class QueuedResponse(BaseModel):
    message: str
    application_id: str
    status: str = Field(example="QUEUED")


class SleepResponse(BaseModel):
    message: str
    application_id: str
    status: str = Field(example="SLEEPING")


class WakeResponse(BaseModel):
    message: str
    application_id: str
    status: str = Field(example="ACTIVE")


class DeploymentListItem(BaseModel):
    id: str
    image_tag: str
    commit_sha: str | None = None
    compute_type: str
    status: str
    triggered_by: str
    created_at: str
    rollback_addressable: bool = True
    has_build_logs: bool = False


class RollbackPreviewResponse(BaseModel):
    deployment_id: str
    image_tag: str
    commit_sha: str | None = None
    compute_type: str
    cpu: float = Field(description="CPU in vCPU")
    memory: float = Field(description="Memory in GB")
    port: int
    deployed_at: str
    added_keys: list[str] = []
    removed_keys: list[str] = []
    values_changed: bool


class RollbackQueuedResponse(BaseModel):
    message: str
    application_id: str
    deployment_id: str
    status: str = Field(example="QUEUED")


class WebhookSecretResponse(BaseModel):
    webhook_url: str
    secret: str = Field(description="Shown only at issue/rotate time; not retrievable later")
    instructions: str
    provider: str = "github"
    registered: bool = Field(default=False, description="True when Launchpad registered the webhook with the provider itself")


class RuntimeLogEvent(BaseModel):
    timestamp: str
    message: str


class RuntimeLogsResponse(BaseModel):
    events: list[RuntimeLogEvent]
    next_cursor: str | None = None
    truncated: bool


class BuildLogEvent(BaseModel):
    timestamp: str
    message: str
    container: str


class BuildLogsResponse(BaseModel):
    events: list[BuildLogEvent]
    next_cursor: str | None = None
    complete: bool


class MetricPoint(BaseModel):
    t: str
    v: float


class AppMetricsSeries(BaseModel):
    cpu_percent: list[MetricPoint]
    memory_percent: list[MetricPoint]
    request_count: list[MetricPoint]
    latency_p50_ms: list[MetricPoint]
    latency_p95_ms: list[MetricPoint]
    http_4xx: list[MetricPoint]
    http_5xx: list[MetricPoint]
    healthy_targets: list[MetricPoint]
    network_in_bytes: list[MetricPoint] = []
    network_out_bytes: list[MetricPoint] = []


class AppMetricsResponse(BaseModel):
    range: str = Field(example="1h", description="1h | 6h | 24h | 7d")
    period_seconds: int
    compute_type: str
    generated_at: str
    cached: bool
    series: AppMetricsSeries
    unavailable: dict[str, str] = Field(
        default_factory=dict,
        description="series key -> machine reason it couldn't be produced, e.g. eks_container_metrics_not_enabled",
    )
