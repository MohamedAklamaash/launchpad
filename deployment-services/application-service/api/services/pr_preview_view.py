from api.common.host_url import app_host_url
from api.models.pr_preview import PullRequestPreview


def preview_settings(app) -> dict:
    return {
        "preview_deployments": app.preview_deployments,
        "preview_max_concurrent": app.preview_max_concurrent,
        "preview_database_ids": app.preview_database_ids or [],
    }


def preview_detail(app) -> dict:
    preview = getattr(app, "pr_preview", None)
    return {**preview_settings(app), "preview": serialize_preview(preview) if preview else None}


def serialize_preview(preview: PullRequestPreview) -> dict:
    app = preview.application
    host_url, _ = app_host_url(app)
    return {
        "application_id": str(app.id),
        "parent_id": str(preview.parent_id),
        "pr_number": preview.pr_number,
        "pr_title": preview.pr_title,
        "pr_url": preview.pr_url,
        "status": app.status,
        "url": host_url or app.deployment_url,
        "error_message": app.error_message if app.status == "FAILED" else None,
        "expires_at": preview.expires_at.isoformat(),
        "dropped_env_keys": preview.dropped_env_keys or [],
        "created_at": preview.created_at.isoformat(),
        "updated_at": preview.updated_at.isoformat(),
    }
