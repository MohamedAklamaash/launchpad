"""internal/applications/teardown-inventory: what each app left in the registry and on GitHub, for
the teardown orchestrator. Service-to-service only; read-only."""
from pathlib import Path


def test_needs_the_internal_token_but_no_user_jwt(settings):
    from django.test import RequestFactory
    from shared.middleware.authentication import EXEMPT_EXACT_PATHS
    from shared.middleware.internal_auth import InternalAuthMiddleware

    path = "/api/v1/internal/applications/teardown-inventory/"
    assert path in EXEMPT_EXACT_PATHS, "service-to-service: no user JWT"
    production = (Path(__file__).resolve().parents[2] / "core" / "settings.py").read_text()
    exemptions = production[production.index("INTERNAL_AUTH_EXEMPT_PATHS"):production.index("INTERNAL_AUTH_HEADER_NAME")]
    assert "/internal" not in exemptions, "the internal token must stay required"
    settings.INTERNAL_AUTH_TOKEN = "tok"
    middleware = InternalAuthMiddleware(lambda request: "passed")

    assert middleware(RequestFactory().post(path)).status_code == 401
    assert middleware(RequestFactory().post(path, HTTP_X_INTERNAL_TOKEN="tok")) == "passed"


def test_lists_image_tags_and_webhooks_per_application(monkeypatch):
    from types import SimpleNamespace

    from api.services import application_service as module
    from api.services.application_service import ApplicationService

    app = SimpleNamespace(
        id="a1", name="Web", project_remote_url="https://github.com/acme/web.git", github_webhook_secret="s",
    )
    environment = SimpleNamespace(ecr_repository_url="123.dkr.ecr.us-east-2.amazonaws.com/infra-repo")

    class Rows(list):
        def order_by(self, *a):
            return self

        def first(self):
            return self[0] if self else None

        def values_list(self, *a, **k):
            return ["web-abc", "web-def", "web-abc", ""]

    monkeypatch.setattr(module.Application.objects, "filter", lambda **k: Rows([app]))
    import api.models.deployment as deployment_module
    import api.models.environment as environment_module

    monkeypatch.setattr(deployment_module.Deployment.objects, "filter", lambda **k: Rows())
    monkeypatch.setattr(environment_module.Environment.objects, "filter", lambda **k: Rows([environment]))

    result = ApplicationService.__new__(ApplicationService).teardown_inventory_for_infrastructure("infra-1")
    assert result == {"applications": [{
        "app_id": "a1", "name": "Web",
        "image_repository": "123.dkr.ecr.us-east-2.amazonaws.com/infra-repo",
        "tags": ["web-abc", "web-def"],
        "repository_url": "https://github.com/acme/web.git",
        "webhook_configured": True,
    }]}
