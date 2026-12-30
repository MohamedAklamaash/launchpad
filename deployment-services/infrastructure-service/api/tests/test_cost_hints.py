"""Cost safety nets from price data: every catalog compute target and database engine is priced,
/capabilities carries the pre-create estimate, the per-infrastructure estimate counts baseline +
databases + apps, idle detection by last deploy, and the Overview summary leaves demo out of the
total."""
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone
from shared.cloud_catalog import PROVIDERS, machine_sizes
from shared.cloud_prices import AppUsage, estimate, prices


@pytest.mark.parametrize("provider_id", list(PROVIDERS))
def test_every_compute_target_and_database_engine_is_priced(provider_id):
    table = prices()["providers"][provider_id]
    for compute in PROVIDERS[provider_id].compute:
        assert compute.id in table["compute"], f"{provider_id}/{compute.id} has no price entry"
    for engine, _label in PROVIDERS[provider_id].databases:
        assert "default" in table["databases"].get(engine, {}), f"{provider_id}/{engine} has no default price"


@pytest.mark.parametrize("provider_id", list(PROVIDERS))
def test_every_machine_size_is_priced(provider_id):
    vm = prices()["providers"][provider_id].get("vm", {})
    for compute in PROVIDERS[provider_id].compute:
        for size in machine_sizes(compute.id):
            assert size.id in vm["machine_hourly"], f"{provider_id}/{size.id} has no hourly price"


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
    cost = estimate("gcp", "cloud_run", databases=[("postgres", "db-g1-small")], apps=[AppUsage(name="web", vcpu=1, memory_gb=2)])
    labels = [i["label"] for i in cost["items"]]
    assert labels == ["Cloud NAT", "postgres database (db-g1-small)", "App web"]
    assert cost["usd_per_day"] == round(1.06 + 0.83 + (0.0445 + 2 * 0.0049) * 24, 2)


def _cron_day(runs, timeout=3600, **kw):
    app = AppUsage(name="job", vcpu=1, memory_gb=2, kind="cron", runs_per_day=runs, timeout_seconds=timeout, **kw)
    return estimate("aws", "ecs_fargate", apps=[app])["apps"][0]


def test_a_cron_app_is_priced_for_its_runs_not_for_24_hours():
    always_on = estimate("aws", "ecs_fargate", apps=[AppUsage(name="job", vcpu=1, memory_gb=2)])["apps"][0]
    hourly = _cron_day(24)
    assert hourly["usd_per_day"] == round(always_on["usd_per_day"] * 24 * 300 / 3600 / 24, 2)
    assert 0 < hourly["usd_per_day"] < always_on["usd_per_day"]
    assert "24 runs a day at an assumed 300 seconds" in hourly["assumptions"][0]


def test_a_cron_run_is_capped_by_its_timeout_and_the_day():
    assert "assumed 90 seconds" in _cron_day(1, timeout=90)["assumptions"][0]
    always_on = estimate("aws", "ecs_fargate", apps=[AppUsage(name="job", vcpu=1, memory_gb=2)])["apps"][0]
    assert _cron_day(100000)["usd_per_day"] == always_on["usd_per_day"]


def test_a_sleeping_cron_app_costs_nothing_and_a_vm_cron_stays_on():
    assert _cron_day(24, state="sleeping")["usd_per_day"] == 0
    vm = estimate("aws", "ec2", apps=[AppUsage(name="job", kind="cron", runs_per_day=1, machine_size="t3.small")])
    plain = estimate("aws", "ec2", apps=[AppUsage(name="job", machine_size="t3.small")])
    assert vm["apps"][0]["usd_per_day"] == plain["apps"][0]["usd_per_day"]
    assert "always-on instance" in vm["apps"][0]["assumptions"][-1]


def test_infra_estimate_reads_cron_usage_from_the_application_rows(infra):
    from api.services.cost_hints import infra_estimate

    rows = [{"id": "a", "name": "job", "status": "ACTIVE", "alloted_cpu": 1, "alloted_memory": 2,
             "kind": "cron", "runs_per_day": 1, "timeout_seconds": 60}]
    cost = infra_estimate(infra, rows)
    assert cost["apps"][0]["usd_per_day"] < 0.01


@pytest.fixture
def infra(db):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    owner = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t", role="super_admin")
    infra = Infrastructure.objects.create(
        user=owner, name="prod", cloud_provider="aws", code="123456789012",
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
        user=infra.user, name="demo", cloud_provider="gcp", code="p", is_mock=True,
    )
    summary = running_costs([infra, demo])
    assert {r["name"] for r in summary["infrastructures"]} == {"prod", "demo"}
    assert summary["usd_per_day"] == 1.98


def _row(infra, name, **fields):
    return {
        "id": str(uuid.uuid4()), "infrastructure_id": str(infra.id), "name": name, "user_id": "u",
        "alloted_cpu": 0.25, "alloted_memory": 0.5, "machine_size": "", "status": "ACTIVE",
        "is_sleeping": False, "last_deployed_at": None, **fields,
    }


@pytest.fixture
def upstream(monkeypatch):
    rows = []
    calls = []

    def fetch(**filters):
        calls.append(filters)
        return list(rows)

    monkeypatch.setattr("api.services.application_mirror.fetch_upstream_applications", fetch)
    return SimpleNamespace(rows=rows, calls=calls)


def _hints(infra):
    from api.services.cost_hints import cost_hints

    return cost_hints(infra)["estimate"]


def test_a_fargate_app_costs_its_vcpu_and_memory_while_running_and_nothing_asleep(infra, upstream):
    upstream.rows += [
        _row(infra, "web"),
        _row(infra, "big", alloted_cpu=1, alloted_memory=2),
        _row(infra, "napping", status="SLEEPING", is_sleeping=True),
        _row(infra, "fresh", status="CREATED"),
    ]

    apps = {a["name"]: a for a in _hints(infra)["apps"]}

    assert apps["web"]["usd_per_day"] == round((0.25 * 0.0405 + 0.5 * 0.0044) * 24, 2) == 0.3
    assert apps["web"]["usd_per_month"] == 9.0
    assert apps["web"]["assumptions"] == ["0.25 vCPU and 0.5 GB memory, running 24 hours a day."]
    assert apps["big"]["usd_per_day"] == round((0.0405 + 2 * 0.0044) * 24, 2)
    assert apps["napping"]["usd_per_day"] == 0 and apps["napping"]["state"] == "sleeping"
    assert apps["fresh"]["usd_per_day"] == 0 and apps["fresh"]["state"] == "not_deployed"


def test_the_infrastructure_total_adds_the_baseline_and_every_app(infra, upstream):
    upstream.rows += [_row(infra, "web"), _row(infra, "napping", is_sleeping=True)]

    estimate_ = _hints(infra)

    assert estimate_["usd_per_day"] == round(1.98 + 0.3, 2)
    assert [i["label"] for i in estimate_["items"]][-2:] == ["App napping", "App web"]


def test_the_estimate_names_its_price_region_and_says_when_the_infrastructure_is_elsewhere(infra, upstream):
    assert _hints(infra)["assumptions"][0] == "List prices for us-east-1."

    infra.region = "eu-west-1"
    estimate_ = _hints(infra)

    assert estimate_["region"] == "eu-west-1" and estimate_["price_region"] == "us-east-1"
    assert estimate_["assumptions"][0] == "List prices for us-east-1; this infrastructure is in eu-west-1, where prices can differ."
    assert "Traffic, storage" in estimate_["assumptions"][-1]


def test_an_ec2_app_pays_for_its_instance_while_running_and_only_its_disk_while_stopped(infra, upstream):
    infra.compute_type = "ec2"
    upstream.rows += [
        _row(infra, "web", machine_size="t3.medium"),
        _row(infra, "napping", machine_size="t3.medium", status="SLEEPING", is_sleeping=True),
        _row(infra, "default-size"),
    ]

    estimate_ = _hints(infra)
    apps = {a["name"]: a for a in estimate_["apps"]}

    assert [i["label"] for i in apps["web"]["items"]] == ["t3.medium instance", "16 GB disk", "Public IPv4 address"]
    assert [i["usd_per_day"] for i in apps["web"]["items"]] == [1.0, 0.04, 0.12]
    assert apps["web"]["usd_per_day"] == 1.16
    assert apps["napping"]["usd_per_day"] == 0.04
    assert apps["napping"]["assumptions"] == ["Sleeping: the t3.medium instance is stopped, so only its 16 GB disk is charged."]
    assert "t3.small instance" in [i["label"] for i in apps["default-size"]["items"]]
    assert estimate_["usd_per_day"] == round(1.16 + 0.04 + apps["default-size"]["usd_per_day"], 2), "ec2 has no shared host"


def test_the_estimate_falls_back_to_the_mirror_when_application_service_is_down(infra, monkeypatch):
    from api.models.application import Application

    def down(**filters):
        raise RuntimeError("unreachable")

    monkeypatch.setattr("api.services.application_mirror.fetch_upstream_applications", down)
    Application.objects.create(id="a1", infrastructure_id=str(infra.id), name="web", user_id="u", alloted_cpu=0.25, alloted_memory=0.5)

    apps = _hints(infra)["apps"]

    assert [(a["name"], a["state"], a["usd_per_day"]) for a in apps] == [("web", "running", 0.3)]


def test_running_costs_asks_application_service_once_and_leaves_sleeping_apps_out(infra, upstream):
    from api.services.cost_hints import running_costs

    upstream.rows += [_row(infra, "web"), _row(infra, "napping", is_sleeping=True)]

    summary = running_costs([infra])

    assert summary["usd_per_day"] == round(1.98 + 0.3, 2)
    assert upstream.calls == [{"infrastructure_ids": [str(infra.id)]}]
