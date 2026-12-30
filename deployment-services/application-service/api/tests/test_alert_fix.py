"""A deploy-failure alert email carries the same cause and numbered fix as the dashboard."""
from unittest.mock import MagicMock, patch

import pytest

from api.services import app_alerts


@pytest.fixture
def alert_app():
    app = MagicMock()
    app.alerts_enabled = True
    app.build_id = "b-1"
    app.infrastructure.cloud_provider = "aws"
    return app


def _queued(app, event, error):
    user = MagicMock(id="u1", email="a@b.c", user_name="A")
    with patch.object(app_alerts, "_cooldown_acquired", return_value=True), \
            patch.object(app_alerts, "_user_within_cap", return_value=True), \
            patch.object(app_alerts, "alert_recipients", return_value=[user]), \
            patch.object(app_alerts, "_queue", return_value=MagicMock()), \
            patch.object(app_alerts, "enqueue_infra_notification") as enqueue:
        assert app_alerts.send_app_alert(app, event, error)
    return enqueue.call_args.args[1]


def test_deploy_failure_payload_has_the_fix(alert_app):
    payload = _queued(alert_app, app_alerts.DEPLOY_FAILURE, "failed to read dockerfile: no such file")
    assert "Dockerfile" in payload["fix"]["reason"]
    assert len(payload["fix"]["steps"]) >= 2


def test_other_events_carry_no_fix(alert_app):
    assert _queued(alert_app, app_alerts.APP_UNHEALTHY, "no healthy targets")["fix"] is None
