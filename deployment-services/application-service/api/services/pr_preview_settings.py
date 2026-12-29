from django.conf import settings

SETTING_KEYS = ("preview_deployments", "preview_max_concurrent", "preview_database_ids")


def apply_preview_settings(app, update_data: dict, validated_databases) -> list[str]:
    """Copies the preview settings in `update_data` onto `app`; returns the fields to save.
    `validated_databases(ids)` checks the caller may attach those databases and that they exist."""
    given = [key for key in SETTING_KEYS if key in update_data]
    if not given:
        return []
    if getattr(app, "pr_preview", None) is not None:
        raise ValueError("A preview cannot have previews of its own")
    changed = []
    if "preview_deployments" in given:
        _set_enabled(app, update_data["preview_deployments"])
        changed.append("preview_deployments")
    if "preview_max_concurrent" in given:
        app.preview_max_concurrent = _valid_cap(update_data["preview_max_concurrent"])
        changed.append("preview_max_concurrent")
    if "preview_database_ids" in given:
        ids = update_data["preview_database_ids"]
        app.preview_database_ids = validated_databases(ids) if ids else []
        changed.append("preview_database_ids")
    return changed


def _set_enabled(app, value) -> None:
    if not isinstance(value, bool):
        raise ValueError("preview_deployments must be true or false")  # noqa: TRY004
    if value and not settings.PREVIEW_DEPLOYMENTS_ENABLED:
        raise ValueError("Preview deployments are not enabled on this platform")
    if value and app.kind != "web":
        raise ValueError("Preview deployments are only for web services, not workers or cron jobs")
    app.preview_deployments = value


def _valid_cap(value) -> int:
    ceiling = settings.PREVIEW_DEPLOYMENTS_MAX_CEILING
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= ceiling:
        raise ValueError(f"preview_max_concurrent must be a whole number from 1 to {ceiling}")
    return value
