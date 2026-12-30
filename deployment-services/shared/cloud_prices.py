"""Price data for cost hints (cloud_prices.json): the always-on baseline each compute target creates,
database prices, app compute rates and VM machine prices. Estimates only, labelled with their `as_of`
date and price region; the customer's bill is the truth (cost_service reads it back where it can)."""
import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from shared.cloud_catalog import (
    MACHINE,
    MANAGED_DEFAULT_CPU,
    MANAGED_DEFAULT_MEMORY,
    compute_sizing,
    default_machine_size,
)

HOURS_PER_DAY = 24
DAYS_PER_MONTH = 30

RUNNING = "running"
SLEEPING = "sleeping"
NOT_DEPLOYED = "not_deployed"

NOT_INCLUDED = "Traffic, storage, requests, data transfer, logs and CDN usage are not included."


@cache
def prices() -> dict:
    return json.loads((Path(__file__).with_name("cloud_prices.json")).read_text())


def _provider(provider_id) -> dict:
    return prices()["providers"].get(str(provider_id or ""), {})


def compute_baseline(provider_id, compute_type) -> list:
    return list(_provider(provider_id).get("compute", {}).get(compute_type, []))


def database_usd_per_day(provider_id, engine, instance_class=None) -> float | None:
    table = _provider(provider_id).get("databases", {}).get(engine)
    if not table:
        return None
    return table.get(instance_class or "default", table.get("default"))


def database_prices(provider_id, engine) -> dict | None:
    table = _provider(provider_id).get("databases", {}).get(engine)
    return dict(table) if table else None


def app_usd_per_day(provider_id, cpu: float, memory_gb: float) -> float:
    rates = _provider(provider_id).get("app", {})
    return (cpu * rates.get("vcpu_hour", 0.0) + memory_gb * rates.get("gb_hour", 0.0)) * HOURS_PER_DAY


@dataclass(frozen=True)
class AppUsage:
    name: str
    vcpu: float = 0.0
    memory_gb: float = 0.0
    machine_size: str = ""
    state: str = RUNNING
    id: str = ""
    kind: str = "web"
    runs_per_day: float | None = None
    timeout_seconds: int | None = None


NOT_DEPLOYED_NOTE = "Not deployed yet: nothing is running."


def cron_run_seconds(timeout_seconds) -> int:
    """How long one cron run is assumed to take: the price data's typical run, never past the app's
    own timeout, never under the minimum the provider bills."""
    rates = prices().get("cron", {})
    assumed = rates.get("assumed_run_seconds", 300)
    return max(rates.get("minimum_billed_seconds", 60), min(assumed, timeout_seconds or assumed))


def _cron_app(provider_id, vcpu, memory, app: AppUsage) -> tuple[list, list]:
    seconds = cron_run_seconds(app.timeout_seconds)
    hours_per_day = min(float(HOURS_PER_DAY), app.runs_per_day * seconds / 3600)
    usd = round(app_usd_per_day(provider_id, vcpu, memory) * hours_per_day / HOURS_PER_DAY, 2)
    return (
        [{"label": f"Compute ({vcpu:g} vCPU, {memory:g} GB memory, {app.runs_per_day:g} runs a day)", "usd_per_day": usd}],
        [(f"{vcpu:g} vCPU and {memory:g} GB memory, billed only while a run lasts: {app.runs_per_day:g} runs a day "
          f"at an assumed {seconds} seconds each.")],
    )


def _managed_app(provider_id, _compute_type, app: AppUsage) -> tuple[list, list]:
    if app.state == NOT_DEPLOYED:
        return [], [NOT_DEPLOYED_NOTE]
    if app.state == SLEEPING:
        return [], ["Sleeping: scaled to zero, so there is no compute charge."]
    vcpu = app.vcpu or MANAGED_DEFAULT_CPU
    memory = app.memory_gb or MANAGED_DEFAULT_MEMORY
    if app.kind == "cron" and app.runs_per_day is not None:
        return _cron_app(provider_id, vcpu, memory, app)
    usd = round(app_usd_per_day(provider_id, vcpu, memory), 2)
    return (
        [{"label": f"Compute ({vcpu:g} vCPU, {memory:g} GB memory)", "usd_per_day": usd}],
        [f"{vcpu:g} vCPU and {memory:g} GB memory, running 24 hours a day."],
    )


def _vm_app(provider_id, compute_type, app: AppUsage) -> tuple[list, list]:
    if app.state == NOT_DEPLOYED:
        return [], [NOT_DEPLOYED_NOTE]
    vm = _provider(provider_id).get("vm", {})
    size = app.machine_size or getattr(default_machine_size(compute_type), "id", "")
    volume_gb = vm.get("volume_gb", 0)
    disk = round(volume_gb * vm.get("volume_gb_month", 0.0) / DAYS_PER_MONTH, 2)
    items = [{"label": f"{volume_gb} GB disk", "usd_per_day": disk}]
    if app.kind == "cron":
        cron_note = ["The cron timer lives on this always-on instance, so the cost does not depend on how often it runs."]
    else:
        cron_note = []
    if app.state == SLEEPING:
        return items, [f"Sleeping: the {size} instance is stopped, so only its {volume_gb} GB disk is charged."]
    hourly = vm.get("machine_hourly", {}).get(size)
    if hourly is not None:
        items.insert(0, {"label": f"{size} instance", "usd_per_day": round(hourly * HOURS_PER_DAY, 2)})
    ip = round(vm.get("public_ip_hour", 0.0) * HOURS_PER_DAY, 2)
    items.append({"label": "Public IPv4 address", "usd_per_day": ip})
    return items, [f"One {size} instance running 24 hours a day, with a {volume_gb} GB disk and a public IPv4 address.", *cron_note]


def app_estimate(provider_id, compute_type, app: AppUsage) -> dict:
    """What one application costs per day in the customer's account, by whether it runs, sleeps or was never deployed."""
    build = _vm_app if compute_sizing(compute_type) == MACHINE else _managed_app
    items, notes = build(provider_id, compute_type, app)
    usd_per_day = round(sum(i["usd_per_day"] for i in items), 2)
    return {
        "id": app.id, "name": app.name, "state": app.state, "items": items, "assumptions": notes,
        "usd_per_day": usd_per_day, "usd_per_month": round(usd_per_day * DAYS_PER_MONTH, 2),
    }


def _assumptions(provider_id, region) -> list:
    price_region = _provider(provider_id).get("price_region", "")
    if not price_region:
        prices_note = "List prices."
    elif region and region != price_region:
        prices_note = f"List prices for {price_region}; this infrastructure is in {region}, where prices can differ."
    else:
        prices_note = f"List prices for {price_region}."
    return [prices_note, "A 30-day month.", NOT_INCLUDED]


def _totals(items: list) -> dict:
    usd_per_day = round(sum(i["usd_per_day"] for i in items), 2)
    return {
        "items": items,
        "usd_per_day": usd_per_day,
        "usd_per_month": round(usd_per_day * DAYS_PER_MONTH, 2),
        "as_of": prices()["as_of"],
        "basis": prices()["basis"],
    }


def baseline_estimate(provider_id, compute_type) -> dict:
    """The always-on cost of a compute target before any database or app exists."""
    return _totals([dict(item) for item in compute_baseline(provider_id, compute_type)])


def estimate(provider_id, compute_type, databases=(), apps=(), region=None) -> dict:
    """databases: [(engine, instance_class)]; apps: [AppUsage]."""
    items = [dict(item) for item in compute_baseline(provider_id, compute_type)]
    for engine, instance_class in databases:
        usd = database_usd_per_day(provider_id, engine, instance_class)
        if usd is not None:
            items.append({"label": f"{engine} database ({instance_class or 'default size'})", "usd_per_day": usd})
    per_app = [app_estimate(provider_id, compute_type, app) for app in apps]
    items += [{"label": f"App {a['name']}", "usd_per_day": a["usd_per_day"]} for a in per_app]
    return {
        **_totals(items),
        "region": region or "",
        "price_region": _provider(provider_id).get("price_region", ""),
        "assumptions": _assumptions(provider_id, region),
        "apps": per_app,
    }
