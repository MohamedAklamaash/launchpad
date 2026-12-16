"""Price data for cost hints (cloud_prices.json): the always-on baseline each compute target creates,
database prices and app compute rates. Estimates only, labelled with their `as_of` date; the
customer's bill is the truth (cost_service reads it back where it can)."""
import json
from functools import cache
from pathlib import Path

HOURS_PER_DAY = 24
DAYS_PER_MONTH = 30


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


def estimate(provider_id, compute_type, databases=(), apps=()) -> dict:
    """databases: [(engine, instance_class)]; apps: [(name, vcpu, memory_gb)]."""
    items = [dict(item) for item in compute_baseline(provider_id, compute_type)]
    for engine, instance_class in databases:
        usd = database_usd_per_day(provider_id, engine, instance_class)
        if usd is not None:
            items.append({"label": f"{engine} database ({instance_class or 'default size'})", "usd_per_day": usd})
    for name, vcpu, memory_gb in apps:
        items.append({"label": f"App {name}", "usd_per_day": round(app_usd_per_day(provider_id, vcpu, memory_gb), 2)})
    usd_per_day = round(sum(i["usd_per_day"] for i in items), 2)
    return {
        "items": items,
        "usd_per_day": usd_per_day,
        "usd_per_month": round(usd_per_day * DAYS_PER_MONTH, 2),
        "as_of": prices()["as_of"],
        "basis": prices()["basis"],
    }
