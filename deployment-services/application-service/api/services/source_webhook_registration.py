"""Registering an application's push webhook with its source provider, where the API allows it.
The hook id lives in `Application.metadata["source_webhook_id"]`. Every call is best effort: a
failure leaves the user adding the webhook by hand, and never blocks a rotate or a delete."""
import logging

from api.sources.registry import provider_for_application

logger = logging.getLogger(__name__)

HOOK_KEY = "source_webhook_id"


def webhook_url(public_base: str, app) -> str:
    return f"{public_base.rstrip('/')}/api/webhooks/{app.source_provider}/{app.id}"


def replace_registered_webhook(app, url: str, secret: str) -> bool:
    """Drops the previous registered hook and registers one for the new secret. True when registered."""
    remove_registered_webhook(app)
    try:
        hook_id = provider_for_application(app).register_webhook(app, url, secret)
    except Exception:
        logger.warning("Could not register a webhook for %s", app.id, exc_info=True)
        hook_id = None
    if hook_id:
        app.metadata = {**(app.metadata or {}), HOOK_KEY: hook_id}
        app.save(update_fields=["metadata"])
    return bool(hook_id)


def remove_registered_webhook(app) -> None:
    hook_id = (app.metadata or {}).get(HOOK_KEY)
    if not hook_id:
        return
    try:
        provider_for_application(app).delete_webhook(app, hook_id)
    except Exception:
        logger.warning("Could not delete the registered webhook of %s", app.id, exc_info=True)
    metadata = {k: v for k, v in (app.metadata or {}).items() if k != HOOK_KEY}
    app.metadata = metadata
    app.save(update_fields=["metadata"])
