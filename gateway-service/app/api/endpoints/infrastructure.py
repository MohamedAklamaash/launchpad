from uuid import UUID

from fastapi import APIRouter, Request

from app.core.config import settings
from app.schemas.infrastructure import (
    CompleteExitBody,
    InfraCostsResponse,
    InfraCreateBody,
    InfraCreateResponse,
    InfraResponse,
    InfraUpdateBody,
    K8sAgentPollBody,
    K8sAgentResultBody,
    NukeStartBody,
    OnboardingCallbackBody,
    PolicyRefreshCallbackBody,
    ProvisioningLogsResponse,
    ScriptApiKeyResponse,
)
from app.services.proxy import CALLBACK_TIMEOUT, PLAN_TIMEOUT, proxy_request

router = APIRouter(prefix="/infrastructures", tags=["Infrastructures"])


@router.get("/", summary="List all infrastructures for the authenticated user",
            response_model=list[InfraResponse])
async def infrastructure_list(request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/", request)


@router.get("/running-costs", summary="What is still running and what it costs per day (estimate)")
async def infrastructure_running_costs(request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/running-costs/", request)


@router.get("/inventory-summary", summary="What already exists across the organization's connected accounts (cached snapshots only)")
async def inventory_summary(request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/inventory-summary/", request)


@router.post("/", summary="Create a new infrastructure",
             response_model=InfraCreateResponse, status_code=201)
async def infrastructure_create(body: InfraCreateBody, request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/", request)


@router.get("/capabilities", summary="Compute targets this deployment will accept")
async def list_capabilities(request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/capabilities/", request)


@router.get("/{infra_id}", summary="Get infrastructure details", response_model=InfraResponse)
async def infrastructure_get(infra_id: UUID, request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/", request)


@router.get("/{infra_id}/logs", summary="Provisioning logs for an infrastructure",
            response_model=ProvisioningLogsResponse)
async def infrastructure_logs(infra_id: UUID, request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/logs/", request)


@router.get("/{infra_id}/evidence-pack", summary="Compliance evidence pack for an infrastructure")
async def infrastructure_evidence_pack(infra_id: UUID, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/evidence-pack/", request
    )


@router.get("/{infra_id}/exit-export", summary="Exit export: a continuity handover archive")
async def infrastructure_exit_export(infra_id: UUID, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/exit-export/", request
    )


@router.post("/{infra_id}/exit", summary="Complete exit: tear down platform DNS and mark this infrastructure exited")
async def infrastructure_complete_exit(infra_id: UUID, body: CompleteExitBody, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/exit/", request
    )


@router.post("/{infra_id}/nuke", summary="Start a Nuke infrastructure run", status_code=202)
async def infrastructure_nuke_start(infra_id: UUID, body: NukeStartBody, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/nuke/", request
    )


@router.get("/{infra_id}/nuke", summary="Get the status of the current (or most recent) Nuke infrastructure run")
async def infrastructure_nuke_status(infra_id: UUID, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/nuke/", request
    )


@router.post("/{infra_id}/nuke/report-token",
             summary="Get the customer-run removal command for what only you can delete")
async def infrastructure_nuke_report_token(infra_id: UUID, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/nuke/report-token/", request
    )


@router.post("/nuke/customer-report", summary="Customer-run verifier report (token-authenticated callback)")
async def infrastructure_nuke_customer_report(request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/nuke/customer-report/", request
    )


@router.post("/{infra_id}/ttl", summary="Set, extend or clear the trial timer (auto-delete)")
async def infrastructure_ttl(infra_id: UUID, request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/ttl/", request)


@router.get("/{infra_id}/nuke/plan", summary="Dry run: everything deleting this infrastructure would remove")
async def infrastructure_nuke_plan(infra_id: UUID, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/nuke/plan/", request,
        timeout=PLAN_TIMEOUT,
    )


@router.post("/{infra_id}/cfn-verify", summary="Verify a CloudFormation-onboarded connection",
             status_code=202)
async def infrastructure_cfn_verify(infra_id: UUID, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/cfn-verify/", request
    )


@router.post("/{infra_id}/cfn-refresh", summary="Start a policy refresh for a CloudFormation-onboarded infrastructure")
async def infrastructure_cfn_refresh(infra_id: UUID, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/cfn-refresh/", request
    )


@router.get("/{infra_id}/cost-hints", summary="Estimated cost per day and idle hint for an infrastructure")
async def infrastructure_cost_hints(infra_id: UUID, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/cost-hints/", request
    )


@router.get("/{infra_id}/inventory", summary="Read-only inventory of what already exists in the connected account")
async def infrastructure_inventory(infra_id: UUID, request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/inventory/", request)


@router.post("/{infra_id}/inventory/actions", summary="Change one resource of the connected account (safe actions; owner and admin)")
async def infrastructure_inventory_action(infra_id: UUID, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/inventory/actions/", request)


@router.get("/{infra_id}/costs", summary="Per-app cost attribution for an infrastructure",
            response_model=InfraCostsResponse)
async def infrastructure_costs(infra_id: UUID, request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/costs/", request)


@router.delete("/{infra_id}", summary="Delete an infrastructure", status_code=204)
async def infrastructure_delete(infra_id: UUID, request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/", request)


@router.patch("/{infra_id}/update", summary="Update infrastructure configuration",
              response_model=InfraResponse)
async def infrastructure_update(infra_id: UUID, body: InfraUpdateBody, request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/update/", request)


@router.delete("/{infra_id}/users/{user_id}", summary="Remove an invited user from an infrastructure",
               status_code=204)
async def infrastructure_remove_user(infra_id: UUID, user_id: UUID, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/users/{user_id}/", request
    )


@router.post("/{infra_id}/reprovision", summary="Re-provision an infrastructure",
             status_code=202)
async def infrastructure_reprovision(infra_id: UUID, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/reprovision/", request
    )


@router.post("/{infra_id}/reissue-token", summary="Reissue the onboarding token for a not-yet-onboarded infrastructure",
             response_model=InfraCreateResponse)
async def infrastructure_reissue_token(infra_id: UUID, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/{infra_id}/reissue-token/", request
    )


@router.post("/onboarding/callback", summary="Onboarding callback from customer's AWS account",
             status_code=202)
async def infrastructure_onboarding_callback(body: OnboardingCallbackBody, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/onboarding/callback/", request,
        timeout=CALLBACK_TIMEOUT,
    )


# The agent posts with a trailing slash (the same path it uses against infrastructure-service
# directly in the kind lane) and never follows a redirect, so both spellings are served.
@router.post("/agents/k8s/poll/", include_in_schema=False)
@router.post("/agents/k8s/poll", summary="Bring-your-own Kubernetes agent: wait for the next signed command",
             status_code=200)
async def k8s_agent_poll(body: K8sAgentPollBody, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/agents/k8s/poll/", request
    )


@router.post("/agents/k8s/result/", include_in_schema=False)
@router.post("/agents/k8s/result", summary="Bring-your-own Kubernetes agent: report a command's answer",
             status_code=200)
async def k8s_agent_result(body: K8sAgentResultBody, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/agents/k8s/result/", request
    )


@router.get("/consent/callback", summary="Admin-consent redirect from the cloud provider (Azure)",
            status_code=302)
async def infrastructure_consent_callback(request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/consent/callback/", request
    )


@router.post("/script-api-key", summary="Issue (or rotate) the per-user script API key",
             response_model=ScriptApiKeyResponse, status_code=201)
async def script_api_key_issue(request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/script-api-key/", request
    )


@router.post("/policy-refresh/callback", summary="Policy-refresh callback from customer's AWS account",
             status_code=201)
async def infrastructure_policy_refresh_callback(body: PolicyRefreshCallbackBody, request: Request):
    return await proxy_request(
        f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/infrastructures/policy-refresh/callback/", request,
        timeout=CALLBACK_TIMEOUT,
    )


aws_router = APIRouter(prefix="/aws", tags=["AWS"])


@aws_router.get("/regions", summary="List all available AWS regions")
async def list_aws_regions(request: Request):
    return await proxy_request(f"{settings.INFRASTRUCTURE_SERVICE_URL}/api/v1/aws/regions/", request)
