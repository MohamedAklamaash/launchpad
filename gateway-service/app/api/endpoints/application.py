import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Request
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.schemas.application import (
    AppCreateBody,
    AppCreateResponse,
    AppDetailResponse,
    AppListItem,
    AppMetricsResponse,
    AppUpdateBody,
    AppUpdateResponse,
    BuildLogsResponse,
    DeploymentListItem,
    QueuedResponse,
    RollbackPreviewResponse,
    RollbackQueuedResponse,
    RuntimeLogsResponse,
    SleepResponse,
    WakeResponse,
    WebhookSecretResponse,
)
from app.services.proxy import proxy_request, proxy_stream_request

SourceProviderId = Annotated[str, Path(pattern=r"^(github|gitlab|bitbucket)$", description="Source provider id")]
FixId = Annotated[str, Path(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=48, description="Fix id")]
WebhookProviderId = Annotated[str, Path(pattern=r"^(gitlab|bitbucket)$", description="Source provider id")]

router = APIRouter(prefix="/applications", tags=["Applications"])


@router.get("/", summary="List applications for an infrastructure",
            response_model=list[AppListItem])
async def application_list(infrastructure_id: str, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/", request)


@router.post("/", summary="Create a new application",
             response_model=AppCreateResponse, status_code=201)
async def application_create(body: AppCreateBody, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/", request)


@router.get("/github/repos", summary="List the signed-in user's GitHub repositories")
async def application_github_repositories(request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/github/repos/", request)


@router.get("/github/repo-info", summary="Inspect a GitHub repository before deploying it")
async def application_github_repository_info(url: str, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/github/repo-info/", request)


@router.get("/sources/connections", summary="The source providers the signed-in user has connected")
async def application_source_connections(request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/sources/connections/", request)


@router.get("/sources/repos", summary="Repositories from every connected source, merged")
async def application_all_source_repositories(request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/sources/repos/", request)


@router.get("/sources/{provider}/repos", summary="List the repositories the signed-in user can read on a source provider")
async def application_source_repositories(provider: SourceProviderId, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/sources/{provider}/repos/", request)


@router.get("/sources/{provider}/repo-info", summary="Inspect a repository on a source provider before deploying it")
async def application_source_repository_info(provider: SourceProviderId, url: str, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/sources/{provider}/repo-info/", request)


@router.get("/sources/{provider}/fix-proposals", summary="Fixes Launchpad can propose for a repository that is not an application yet")
async def repository_fix_proposals(provider: SourceProviderId, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/sources/{provider}/fix-proposals/", request)


@router.post("/sources/{provider}/fix-proposals/{fix_id}/pull-request", summary="Open a pull request with one fix in a repository", status_code=201)
async def repository_fix_pull_request(provider: SourceProviderId, fix_id: FixId, request: Request):
    return await proxy_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/sources/{provider}/fix-proposals/{fix_id}/pull-request/", request,
    )


@router.put("/sources/{provider}/connection", summary="Connect a source provider with a pasted access token")
@router.delete("/sources/{provider}/connection", summary="Disconnect a source provider", status_code=204)
async def application_source_connection(provider: SourceProviderId, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/sources/{provider}/connection/", request)


@router.post("/cron-preview", summary="Validate a cron schedule and show its next runs")
async def application_cron_preview(request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/cron-preview/", request)


@router.get("/{app_id}", summary="Get application details", response_model=AppDetailResponse)
async def application_get(app_id: uuid.UUID, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/", request)


@router.delete("/{app_id}", summary="Delete an application", status_code=204)
async def application_delete(app_id: uuid.UUID, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/", request)


@router.patch("/{app_id}/update", summary="Update application configuration",
              response_model=AppUpdateResponse)
async def application_update(app_id: uuid.UUID, body: AppUpdateBody, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/update/", request)


@router.post("/{app_id}/deploy", summary="Queue application for deployment",
             response_model=QueuedResponse, status_code=202)
async def application_deploy(app_id: uuid.UUID, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/deploy/", request)


@router.post("/{app_id}/retry", summary="Retry a failed deployment",
             response_model=QueuedResponse, status_code=202)
async def application_retry(app_id: uuid.UUID, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/retry/", request)


@router.post("/{app_id}/sleep", summary="Put application to sleep",
             response_model=SleepResponse)
async def application_sleep(app_id: uuid.UUID, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/sleep/", request)


@router.post("/{app_id}/wake", summary="Wake application from sleep",
             response_model=WakeResponse)
async def application_wake(app_id: uuid.UUID, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/wake/", request)


@router.get("/{app_id}/deployments", summary="List deployment history for an application",
            response_model=list[DeploymentListItem])
async def application_deployments(app_id: uuid.UUID, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/deployments/", request)


@router.get("/{app_id}/deployments/{deployment_id}/preview", summary="Preview a rollback's config diff",
            response_model=RollbackPreviewResponse)
async def application_rollback_preview(app_id: uuid.UUID, deployment_id: uuid.UUID, request: Request):
    return await proxy_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/deployments/{deployment_id}/preview/", request,
    )


@router.post("/{app_id}/deployments/{deployment_id}/rollback", summary="Roll back to a previous deployment",
             response_model=RollbackQueuedResponse, status_code=202)
async def application_rollback(app_id: uuid.UUID, deployment_id: uuid.UUID, request: Request):
    return await proxy_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/deployments/{deployment_id}/rollback/", request,
    )


@router.post("/{app_id}/resume-auto-deploy", summary="Resume auto-deploy on push")
async def application_resume_auto_deploy(app_id: uuid.UUID, request: Request):
    return await proxy_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/resume-auto-deploy/", request,
    )


@router.post("/{app_id}/webhook-secret", summary="Issue or rotate GitHub webhook secret",
             response_model=WebhookSecretResponse)
async def application_rotate_webhook_secret(app_id: uuid.UUID, request: Request):
    return await proxy_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/webhook-secret/", request,
    )


@router.get("/{app_id}/fix-proposals", summary="Fixes Launchpad can propose for an application's repository")
async def application_fix_proposals(app_id: uuid.UUID, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/fix-proposals/", request)


@router.post("/{app_id}/fix-proposals/{fix_id}/pull-request", summary="Open a pull request in the application's repository with one fix",
             status_code=201)
async def application_fix_pull_request(app_id: uuid.UUID, fix_id: FixId, request: Request):
    return await proxy_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/fix-proposals/{fix_id}/pull-request/", request,
    )


@router.get("/{app_id}/previews", summary="List an application's pull request previews")
async def application_previews(app_id: uuid.UUID, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/previews/", request)


@router.delete("/{app_id}/previews/{preview_id}", summary="Delete a pull request preview", status_code=204)
async def application_preview_delete(app_id: uuid.UUID, preview_id: uuid.UUID, request: Request):
    return await proxy_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/previews/{preview_id}/", request,
    )


@router.get("/{app_id}/logs", summary="Tail an application's runtime logs",
            response_model=RuntimeLogsResponse)
async def application_logs(app_id: uuid.UUID, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/logs/", request)


@router.get("/{app_id}/deployments/{deployment_id}/build-logs", summary="Tail a completed deployment's build logs",
            response_model=BuildLogsResponse)
async def application_build_logs(app_id: uuid.UUID, deployment_id: uuid.UUID, request: Request):
    return await proxy_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/deployments/{deployment_id}/build-logs/", request,
    )


@router.get("/{app_id}/build-logs/current", summary="Tail the in-progress build's logs",
            response_model=BuildLogsResponse)
async def application_build_logs_current(app_id: uuid.UUID, request: Request):
    return await proxy_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/build-logs/current/", request,
    )


@router.get("/{app_id}/logs/stream", summary="Stream an application's runtime logs over SSE")
async def application_logs_stream(app_id: uuid.UUID, request: Request):
    return await proxy_stream_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/logs/stream/", request,
    )


@router.get(
    "/{app_id}/deployments/{deployment_id}/build-logs/stream",
    summary="Stream a completed deployment's build logs over SSE",
)
async def application_build_logs_stream(app_id: uuid.UUID, deployment_id: uuid.UUID, request: Request):
    return await proxy_stream_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/deployments/{deployment_id}/build-logs/stream/",
        request,
    )


@router.get("/{app_id}/build-logs/current/stream", summary="Stream the in-progress build's logs over SSE")
async def application_build_logs_current_stream(app_id: uuid.UUID, request: Request):
    return await proxy_stream_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/build-logs/current/stream/", request,
    )


@router.get("/{app_id}/runs", summary="Recent runs of a cron job")
async def application_runs(app_id: uuid.UUID, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/runs/", request)


@router.get("/{app_id}/metrics", summary="Per-application metrics for dashboard charts",
            response_model=AppMetricsResponse)
async def application_metrics(app_id: uuid.UUID, request: Request):
    return await proxy_request(f"{settings.APPLICATION_SERVICE_URL}/api/v1/applications/{app_id}/metrics/", request)


webhook_router = APIRouter(prefix="/webhooks", tags=["Webhooks"])


@webhook_router.post("/github/{app_id}", summary="GitHub push webhook receiver", status_code=202)
async def application_github_webhook(app_id: uuid.UUID, request: Request):
    # Django refuses a body over DATA_UPLOAD_MAX_MEMORY_SIZE from its Content-Length and closes the
    # connection mid-upload, which would surface here as a 502. Refuse it with a 413 instead.
    if len(await request.body()) > settings.WEBHOOK_MAX_BODY_BYTES:
        return JSONResponse({"error": "Payload too large"}, status_code=413)
    return await proxy_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/webhooks/github/{app_id}/", request,
    )


@webhook_router.post("/{provider}/{app_id}", summary="GitLab and Bitbucket push webhook receiver", status_code=202)
async def application_source_webhook(provider: WebhookProviderId, app_id: uuid.UUID, request: Request):
    if len(await request.body()) > settings.WEBHOOK_MAX_BODY_BYTES:
        return JSONResponse({"error": "Payload too large"}, status_code=413)
    return await proxy_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/webhooks/{provider}/{app_id}/", request,
    )


build_router = APIRouter(prefix="/builds", tags=["Builds"])


@build_router.get("/context/{token}/", include_in_schema=False)
@build_router.get("/context/{token}", summary="One-shot download of a build's source context (in-cluster builder)")
async def build_context_download(
    token: str = Path(pattern=r"^[A-Za-z0-9_-]{32,128}$", description="Single-use build-context token"),
    request: Request = None,
):
    return await proxy_stream_request(
        f"{settings.APPLICATION_SERVICE_URL}/api/v1/builds/context/{token}/", request
    )
