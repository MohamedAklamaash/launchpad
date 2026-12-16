"""Cost safety nets from price data: every catalog compute target and database engine is priced,
/capabilities carries the pre-create estimate, the per-infrastructure estimate counts baseline +
databases + apps, idle detection by last deploy, and the Overview summary leaves demo out of the
total."""
import uuid
from datetime import timedelta

import pytest
from django.utils import timezone
from shared.cloud_catalog import PROVIDERS
from shared.cloud_prices import estimate, prices


@pytest.mark.parametrize("provider_id", list(PROVIDERS))
def test_every_compute_target_and_database_engine_is_priced(provider_id):
    table = prices()["providers"][provider_id]
    for compute in PROVIDERS[provider_id].compute:
        assert compute.id in table["compute"], f"{provider_id}/{compute.id} has no price entry"
    for engine, _label in PROVIDERS[provider_id].databases:
        assert "default" in table["databases"].get(engine, {}), f"{provider_id}/{engine} has no default price"


def test_capabilities_carry_the_pre_create_estimate():
    from api.cloud_providers.registry import provider_capabilities

    aws = next(p for p in provider_capabilities() if p["id"] == "aws")
    fargate = next(c for c in aws["compute"] if c["id"] == "ecs_fargate")
    assert fargate["baseline_cost"]["usd_per_day"] == 1.98
    assert fargate["baseline_cost"]["usd_per_month"] == 59.4
    assert fargate["baseline_cost"]["as_of"]
    postgres = next(d for d in aws["databases"] if d["engine"] == "postgres")
    assert postgres["usd_per_day"]["default"] > 0


def test_estimate_adds_databases_and_apps():
    cost = estimate("gcp", "cloud_run", databases=[("postgres", "db-g1-small")], apps=[("web", 1, 2)])
    labels = [i["label"] for i in cost["items"]]
    assert labels == ["Cloud NAT", "postgres database (db-g1-small)", "App web"]
    assert cost["usd_per_day"] == round(1.06 + 0.83 + (0.0445 + 2 * 0.0049) * 24, 2)


@pytest.fixture
def infra(db):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    owner = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t", role="super_admin")
    infra = Infrastructure.objects.create(
        user=owner, name="prod", cloud_provider="aws", max_cpu=4, max_memory=8, code="123456789012",
        region="us-east-1",
    )
    Environment.objects.create(infrastructure=infra, status="ACTIVE")
    return infra


def test_idle_after_the_threshold_without_a_deploy(infra, settings):
    from api.models.infrastructure import Infrastructure
    from api.services.cost_hints import idle_hint, infra_estimate

    settings.IDLE_HINT_DAYS = 7
    Infrastructure.objects.filter(id=infra.id).update(created_at=timezone.now() - timedelta(days=30))
    infra.refresh_from_db()
    cost = infra_estimate(infra)
    assert idle_hint(infra, cost, [timezone.now() - timedelta(days=10)])["idle"]
    recent = idle_hint(infra, cost, [timezone.now() - timedelta(days=2)])
    assert not recent["idle"] and recent["idle_days"] == 2


def test_a_demo_infrastructure_is_never_idle(infra, settings):
    from api.models.infrastructure import Infrastructure
    from api.services.cost_hints import idle_hint, infra_estimate

    settings.IDLE_HINT_DAYS = 1
    Infrastructure.objects.filter(id=infra.id).update(is_mock=True, created_at=timezone.now() - timedelta(days=30))
    infra.refresh_from_db()
    assert not idle_hint(infra, infra_estimate(infra), [])["idle"]


def test_idle_hint_is_off_at_zero(infra, settings):
    from api.services.cost_hints import idle_hint, infra_estimate

    settings.IDLE_HINT_DAYS = 0
    assert not idle_hint(infra, infra_estimate(infra), [])["idle"]


def test_running_costs_total_leaves_demo_out(infra, db):
    from api.models.infrastructure import Infrastructure
    from api.services.cost_hints import running_costs

    demo = Infrastructure.objects.create(
        user=infra.user, name="demo", cloud_provider="gcp", max_cpu=1, max_memory=1, code="p", is_mock=True,
    )
    summary = running_costs([infra, demo])
    assert {r["name"] for r in summary["infrastructures"]} == {"prod", "demo"}
    assert summary["usd_per_day"] == 1.98
