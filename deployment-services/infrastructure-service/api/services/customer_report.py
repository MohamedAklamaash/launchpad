"""Customer-run verifier reports. Some leftovers only the customer can remove (a BYO namespace and its
Retain volumes, an AWS role that cannot delete itself, a WIF pool or app registration). After the run,
the owner asks for a run-scoped token; the provider's removal script removes them, runs its
read-only verifier and posts the report here, and the certificate is updated from it."""
import hashlib
import os
import secrets
from datetime import timedelta
from urllib.parse import urlparse

from api.cloud_providers.registry import adapter_for
from api.cloud_providers.teardown import VerifyReport
from api.models.nuke_run import NukeRun
from django.utils import timezone

TOKEN_TTL = timedelta(days=30)
REPORT_PATH = "/api/infrastructures/nuke/customer-report"


class ReportRejected(Exception):
    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        super().__init__(message)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def report_url(origin: str | None) -> str:
    """The dashboard and API share one origin: the caller's (https only, or localhost), else the
    OIDC issuer, which is that origin by definition."""
    parsed = urlparse(origin or "")
    if parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1")):
        base = f"{parsed.scheme}://{parsed.netloc}"
    else:
        base = os.environ.get("LAUNCHPAD_OIDC_ISSUER", "").strip()
    if not base:
        raise ReportRejected(409, "Launchpad does not know its public address; open the dashboard over https")
    return f"{base.rstrip('/')}{REPORT_PATH}"


def issue_token(run: NukeRun, origin: str | None = None) -> dict:
    """Mint (or rotate) the run's report token; the plaintext is returned once and never stored."""
    if run.status != "COMPLETED":
        raise ReportRejected(409, "the deletion run has not finished yet")
    adapter = adapter_for(run.provider)
    context = (run.report or {}).get("customer_context")
    token = secrets.token_urlsafe(32)
    url = report_url(origin)
    command = adapter.customer_verify_command(run.infrastructure_id, context, url, token) \
        if adapter and context is not None else None
    if command is None:
        raise ReportRejected(409, "this provider has no customer-run verifier")
    run.report_token_hash = _hash(token)
    run.report_token_expires_at = timezone.now() + TOKEN_TTL
    run.save(update_fields=["report_token_hash", "report_token_expires_at", "updated_at"])
    return {"command": command, "report_url": url, "expires_at": run.report_token_expires_at.isoformat()}


def accept_report(infra_id, token: str, report_data) -> dict:
    if not token or not isinstance(report_data, dict):
        raise ReportRejected(400, "send {infra_id, report} with the X-Launchpad-Report-Token header")
    run = NukeRun.objects.filter(infrastructure_id=infra_id, report_token_hash=_hash(token)).first()
    if run is None:
        raise ReportRejected(401, "unknown or rotated report token")
    if run.report_token_expires_at is None or run.report_token_expires_at < timezone.now():
        raise ReportRejected(401, "the report token has expired; get a new command from the dashboard")
    try:
        report = VerifyReport.from_dict({**report_data, "checker": "customer_script"})
    except (TypeError, ValueError) as e:
        raise ReportRejected(400, f"report is not a verifier report: {e}") from e

    certificate = dict(run.report.get("certificate") or {})
    certificate["customer_verify"] = {**report.to_dict(), "received_at": timezone.now().isoformat()}
    if report.ok:
        certificate["access_removed"] = True
        # The run reached DELETED, so Launchpad's own verify passed; what was left was customer-only.
        certificate["nothing_billable_left"] = True
        certificate["manual"] = []
        certificate["usd_per_day_remaining"] = round(
            sum(r.get("usd_per_day") or 0.0 for r in certificate.get("retained", [])), 2,
        )
    run.report["certificate"] = certificate
    run.save(update_fields=["report", "updated_at"])
    return {"stored": True, "certificate": certificate}
