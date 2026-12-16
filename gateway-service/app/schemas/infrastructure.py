from typing import Any

from pydantic import BaseModel, Field


class InfraCreateBody(BaseModel):
    name: str = Field(example="prod-infra")
    cloud_provider: str = Field(example="AWS", description="Only AWS is supported")
    compute_type: str | None = Field(
        default=None,
        example="ecs_fargate",
        description="Compute target: ecs_fargate (default) or eks. Immutable after creation.",
    )
    max_cpu: float = Field(example=4, description="Total vCPU ceiling across all apps")
    max_memory: float = Field(example=8, description="Total memory ceiling in GB across all apps")
    code: str = Field(example="123456789012", description="AWS Account ID where infrastructure will be provisioned")
    metadata: dict[str, str] | None = Field(
        default=None,
        example={"aws_region": "us-east-1", "vpc_cidr": "10.0.0.0/16"},
        description="Optional AWS-specific config"
    )


class InfraUpdateBody(BaseModel):
    name: str | None = Field(default=None, example="prod-infra-v2")
    max_cpu: float | None = Field(default=None, example=8, description="New vCPU ceiling")
    max_memory: float | None = Field(default=None, example=16, description="New memory ceiling in GB")


class InfraResponse(BaseModel):
    id: str
    name: str
    cloud_provider: str
    max_cpu: float = Field(description="Total vCPU ceiling across all apps")
    max_memory: float = Field(description="Total memory ceiling in GB across all apps")
    is_cloud_authenticated: bool = Field(description="Whether Launchpad successfully assumed the IAM role")
    code: str = Field(description="AWS Account ID")
    metadata: dict[str, Any] = {}
    platform_account_id: str = Field(description="Launchpad platform AWS account ID; the customer's trust policy must name this as principal")
    platform_user: str = Field(description="Launchpad platform IAM user name; the customer's trust policy must name this as principal")
    created_at: str
    updated_at: str


class InfraCreateResponse(InfraResponse):
    onboarding_token: str | None = Field(
        default=None,
        description="Single-use onboarding token; injected into the AWS bootstrap script. Shown only once.",
    )


class ProvisioningLogsResponse(BaseModel):
    status: str
    error_message: str | None = Field(description="Last failure reason, redacted; null when the last run succeeded")
    logs: str = Field(description="Allowlist-redacted terraform output; newest at the tail")
    withheld_lines: int
    truncated: bool = Field(description="True when the head was clipped to the storage cap")
    updated_at: str


class CompleteExitBody(BaseModel):
    confirm: bool = Field(example=True)


class NukeStartBody(BaseModel):
    confirm_name: str = Field(description="Must exactly match the infrastructure's current name")
    retain_snapshots: bool = Field(
        default=False, description="Keep final database snapshots (they keep billing). Default: none kept.",
    )


class AppCost(BaseModel):
    app: str
    amount_usd: float
    source: str = Field(description="actual | estimate | mock")


class SharedCost(BaseModel):
    amount_usd: float
    source: str = Field(description="actual | estimate | mock")
    note: str | None = None


class TagActivation(BaseModel):
    activated: bool | None
    reason: str | None


class InfraCostsResponse(BaseModel):
    infrastructure_id: str
    compute_type: str
    window_start: str
    window_end: str
    currency: str
    apps: list[AppCost]
    shared: SharedCost
    tag_activation: TagActivation
    is_mock: bool
    cached: bool


class OnboardingCallbackBody(BaseModel):
    infra_id: str = Field(description="Infrastructure UUID this callback is for")
    account_id: str = Field(description="AWS Account ID where LaunchpadDeploymentRole was created")
    onboarding_token: str = Field(description="Single-use onboarding token issued at infra creation")
    policy_version: int | None = Field(
        default=None,
        description="LaunchpadDeploymentPolicy version the script applied; absent on scripts pinned before versioning",
    )


class K8sAgentPollBody(BaseModel):
    """What the in-cluster agent of a bring-your-own Kubernetes cluster sends on every poll; the
    agent token travels in the Authorization header."""
    infra_id: str = Field(description="Infrastructure UUID the agent serves")
    agent_version: str | None = Field(default=None, description="Agent build")
    namespace: str | None = Field(default=None, description="Namespace the agent runs in")


class K8sAgentResultBody(BaseModel):
    infra_id: str = Field(description="Infrastructure UUID the agent serves")
    command_id: str = Field(description="Id of the signed command this answers")
    status: int = Field(description="HTTP status the cluster's API server answered, 0 when the agent refused the command")
    body: dict | list | None = Field(default=None, description="The API server's JSON answer")
    error: str | None = Field(default=None, description="Why the agent refused or failed the command")


class ScriptApiKeyResponse(BaseModel):
    api_key: str = Field(description="Per-user script API key (prefix lp_); shown only once")


class PolicyRefreshCallbackBody(BaseModel):
    account_id: str = Field(description="AWS Account ID the script ran against")
    infra_id: str | None = Field(default=None, description="Optional infra UUID to link")
    caller_arn: str | None = Field(default=None, description="sts get-caller-identity ARN of whoever ran the script")
    script: str | None = Field(default=None, example="create_aws_role.sh")
    role_name: str | None = Field(default=None)
    policy_arn: str | None = Field(default=None)
    policy_version: int | None = Field(
        default=None,
        description="LaunchpadDeploymentPolicy version the script applied; absent on scripts pinned before versioning",
    )
