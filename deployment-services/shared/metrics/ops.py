import hmac
import logging
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from django.http import HttpResponse, HttpResponseNotFound
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
from prometheus_client.core import GaugeMetricFamily

logger = logging.getLogger(__name__)

METRICS_PATH = "/api/v1/metrics/"
PREFIX = "launchpad_"

Sample = tuple[tuple[str, ...], float]


@dataclass(frozen=True)
class OpsGauge:
    name: str
    documentation: str
    labels: tuple[str, ...]
    collect: Callable[[], Iterable[Sample]]


class _Collector:
    def __init__(self, gauges: Iterable[OpsGauge]):
        self._gauges = list(gauges)

    def collect(self):
        errors = GaugeMetricFamily(
            f"{PREFIX}metric_collection_errors",
            "1 when a gauge could not be read on this scrape",
            labels=["metric"],
        )
        for gauge in self._gauges:
            family = GaugeMetricFamily(f"{PREFIX}{gauge.name}", gauge.documentation, labels=list(gauge.labels))
            try:
                samples = list(gauge.collect())
            except Exception as exc:
                logger.warning("ops metric %s failed: %s", gauge.name, type(exc).__name__)
                errors.add_metric([gauge.name], 1)
                continue
            for labels, value in samples:
                family.add_metric(list(labels), value)
            errors.add_metric([gauge.name], 0)
            yield family
        yield errors


def render(gauges: Iterable[OpsGauge]) -> bytes:
    registry = CollectorRegistry(auto_describe=False)
    registry.register(_Collector(gauges))
    return generate_latest(registry)


def _authorized(request, token: str) -> bool:
    header = request.headers.get("Authorization", "")
    scheme, _, presented = header.partition(" ")
    return scheme.lower() == "bearer" and hmac.compare_digest(presented.encode(), token.encode())


def metrics_view(gauges_factory: Callable[[], Iterable[OpsGauge]]):
    @csrf_exempt
    @require_GET
    def view(request):
        token = os.environ.get("METRICS_TOKEN", "").strip()
        if not token:
            return HttpResponseNotFound()
        if not _authorized(request, token):
            return HttpResponse(status=401, headers={"WWW-Authenticate": "Bearer"})
        return HttpResponse(render(gauges_factory()), content_type=CONTENT_TYPE_LATEST)

    return view


def count_by(queryset, *fields: str) -> list[Sample]:
    from django.db.models import Count

    rows = queryset.values(*fields).annotate(n=Count("pk")).order_by()
    return [(tuple(str(row[f] or "") for f in fields), float(row["n"])) for row in rows]


def redis_lengths(client, keys: Iterable[str]) -> list[Sample]:
    samples = []
    for key in keys:
        kind = client.type(key)
        kind = kind.decode() if isinstance(kind, bytes) else kind
        size = {"list": client.llen, "zset": client.zcard, "set": client.scard}.get(kind)
        samples.append(((key,), float(size(key) if size else 0)))
    return samples


def amqp_dead_letter_depths(rabbitmq_url: str, queues: Iterable[str]) -> list[Sample]:
    import pika

    from shared.messaging.dead_letters import dead_letter_depth
    from shared.resilience.dead_letter import dead_letter_queue_name

    parameters = pika.URLParameters(rabbitmq_url)
    parameters.socket_timeout = 3
    parameters.blocked_connection_timeout = 3
    connection = pika.BlockingConnection(parameters)
    try:
        samples = []
        for queue in queues:
            channel = connection.channel()
            samples.append(((dead_letter_queue_name(queue),), float(dead_letter_depth(channel, queue))))
            if channel.is_open:
                channel.close()
        return samples
    finally:
        connection.close()


def amqp_consumer_gauges(service: str, redis_factory: Callable) -> list[OpsGauge]:
    """Liveness the worker containers' consumers report through Redis (consumer_supervisor)."""
    import time

    from shared.resilience import consumer_liveness

    def rows():
        return consumer_liveness.read(redis_factory(), service)

    def age(field):
        def collect():
            now = time.time()
            return [((r["queue"],), float(now - r[field]) if r.get(field) else -1.0) for r in rows()]
        return collect

    return [
        OpsGauge("amqp_consumer_connected", "1 while the queue's consumer holds a broker connection",
                 ("queue",), lambda: [((r["queue"],), 1.0 if r.get("connected") else 0.0) for r in rows()]),
        OpsGauge("amqp_consumer_report_age_seconds",
                 "Seconds since the consumer's process last reported (stale means the worker is gone)",
                 ("queue",), age("reported_at")),
        OpsGauge("amqp_consumer_last_delivery_age_seconds",
                 "Seconds since the consumer last received a message; -1 if never (idle is not a fault)",
                 ("queue",), age("last_delivery_at")),
        OpsGauge("amqp_consumer_reconnects", "Reconnects since the consumer's process started",
                 ("queue",), lambda: [((r["queue"],), float(r.get("reconnects", 0))) for r in rows()]),
    ]
