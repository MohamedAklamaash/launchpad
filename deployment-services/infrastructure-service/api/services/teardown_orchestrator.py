"""Generic teardown: drives one provider's TeardownPort through the state machine

    PENDING -> DESTROYING -> SWEEPING -> VERIFYING -> ACCESS_REVOKED -> DELETED

around the provider-neutral steps Launchpad owns (applications, custom domains, its own data).
Every step is recorded on the NukeRun, so a crashed or failed run resumes where it stopped.
docs/TEARDOWN.md has the contract."""
import logging
import time

from api.cloud_providers.registry import adapter_for
from api.cloud_providers.teardown import (
    AccessRequired,
    Resource,
    Retryable,
    TeardownContext,
    TeardownOptions,
    TeardownUnavailable,
    VerifyReport,
)
from api.models.environment import Environment
from api.models.infrastructure import Infrastructure
from api.models.nuke_run import NukeRun
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from shared.resilience.http_client import ResilientHttpClient

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("audit.nuke")

STEP_PHASES = {
    "destroy": "DESTROYING",
    "sweep": "SWEEPING",
    "verify": "VERIFYING",
    "revoke_access": "ACCESS_REVOKED",
    "verify_access_revoked": "ACCESS_REVOKED",
}
RETRY_DEADLINE_SECONDS = 30 * 60
RETRY_MAX_SLEEP_SECONDS = 120


def _policy_refresh_errors():
    from api.services.nuke_errors import PolicyRefreshRequiredForNuke

    return (AccessRequired, PolicyRefreshRequiredForNuke)


def scope_siblings(infra) -> list:
    adapter = adapter_for(infra.cloud_provider)
    scope = adapter.access_scope(infra)
    return [
        str(other.id)
        for other in Infrastructure.objects.filter(cloud_provider=infra.cloud_provider, exited_at__isnull=True)
        .exclude(id=infra.id)
        if adapter.access_scope(other) == scope
    ]


def application_inventory(infra_id: str) -> list:
    """Each app's image repository + tags and source repository, from application-service."""
    client = ResilientHttpClient(
        name="ApplicationServiceTeardownClient", base_url=settings.APPLICATION_SERVICE_URL, timeout=60,
    )
    response = client.post(
        "/api/v1/internal/applications/teardown-inventory/",
        json={"infrastructure_id": infra_id},
        headers={"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN},
        timeout=(5, 60),
    )
    if response.status_code >= 300:
        raise RuntimeError(f"application-service refused the inventory call (HTTP {response.status_code})")
    return response.json().get("applications") or []


def applications_or_empty(infra_id: str) -> list:
    try:
        return application_inventory(infra_id)
    except Exception:
        logger.warning("teardown: application inventory unavailable for %s", infra_id, exc_info=True)
        return []


def webhook_resources(applications: list) -> list:
    """Launchpad never writes to the customer's GitHub repositories; a webhook they added by hand
    is the one GitHub-side trace, and only they can remove it."""
    return [
        Resource(
            kind="github:webhook", id=app["repository_url"], name=app["name"], billable=False, owner="data",
            status="manual", reason="the webhook you added points at Launchpad and will start failing",
            link=f"{app['repository_url'].removesuffix('.git')}/settings/hooks",
        )
        for app in applications
        if app.get("webhook_configured") and str(app.get("repository_url", "")).startswith("https://github.com/")
    ]


def launchpad_data_resources(infra) -> list:
    """What Launchpad itself holds for this infrastructure and deletes in the last step."""
    items = [Resource(kind="launchpad:infrastructure", id=str(infra.id), name=infra.name, billable=False, owner="data")]
    if infra.provider_credential:
        items.append(Resource(kind="launchpad:sealed_credential", id=str(infra.id), billable=False, owner="data"))
    if infra.provider_identity:
        items.append(Resource(kind="launchpad:provider_identity", id=str(infra.id), billable=False, owner="data"))
    return items


def build_context(infra, run: NukeRun, emit=None, applications=None) -> TeardownContext:
    adapter = adapter_for(infra.cloud_provider)
    return TeardownContext(
        infra=infra,
        options=TeardownOptions(**(run.options or {})) if run else TeardownOptions(),
        mock=adapter.teardown_is_simulated(infra),
        app_artifacts=applications or [],
        scope_siblings=scope_siblings(infra),
        emit=emit or (lambda resource: None),
    )


def plan(infra, options: TeardownOptions) -> dict:
    """Dry run: exactly what a run would delete, from inventory() alone. Mutates nothing."""
    adapter = adapter_for(infra.cloud_provider)
    port = adapter.teardown(infra)
    applications = [] if adapter.teardown_is_simulated(infra) else applications_or_empty(str(infra.id))
    ctx = TeardownContext(
        infra=infra, options=options, mock=adapter.teardown_is_simulated(infra),
        app_artifacts=applications, scope_siblings=scope_siblings(infra),
    )
    resources = [
        *port.inventory(ctx),
        *webhook_resources(applications),
        *launchpad_data_resources(infra),
    ]
    return {
        "infrastructure_id": str(infra.id),
        "provider": infra.cloud_provider,
        "options": {"retain_snapshots": options.retain_snapshots},
        "resources": [r.to_dict() for r in resources],
        "usd_per_day": round(sum(r.usd_per_day or 0.0 for r in resources if r.billable), 2),
        "shared_with": ctx.scope_siblings,
    }


class TeardownOrchestrator:
    def __init__(self, infra: Infrastructure, run: NukeRun, port):
        self.infra = infra
        self.run = run
        self.port = port
        self.ctx = None

    def _emit(self, resource: Resource) -> None:
        self.run.record_resource(resource.to_dict())
        self.run.save(update_fields=["resources", "updated_at"])

    def _steps(self):
        from api.services.nuke_worker import (
            _nuke_applications,
            _teardown_custom_domains,
        )

        generic_before = [
            ("apps", "Delete applications", lambda ctx: _nuke_applications(str(self.infra.id)), True),
            ("custom_domains", "Remove custom domains", lambda ctx: _teardown_custom_domains(self), True),
        ]
        generic_after = [("purge_data", "Delete Launchpad's data for this infrastructure", self._purge_data, False)]
        return generic_before + list(self.port.steps(self.ctx)) + generic_after

    # _teardown_custom_domains takes a nuke context with .infra and .mock
    @property
    def mock(self):
        return self.ctx.mock

    def run_all(self) -> None:
        run = self.run
        run.status = "RUNNING"
        run.provider = self.infra.cloud_provider
        if not run.started_at:
            run.started_at = timezone.now()
        run.save(update_fields=["status", "provider", "started_at", "updated_at"])

        applications = [] if adapter_for(self.infra.cloud_provider).teardown_is_simulated(self.infra) \
            else applications_or_empty(str(self.infra.id))
        self.ctx = build_context(self.infra, run, emit=self._emit, applications=applications)
        for resource in webhook_resources(applications):
            self._emit(resource)

        for step in self._steps():
            key, label, fn, resumable = step[:4]
            if not self._run_step(key, label, fn, resumable):
                return
            if key == "verify" and not self._verify_ok():
                self._fail(f"{len(run.leftovers)} resource(s) still present; Launchpad keeps its access so a retry can remove them")
                return
            if key == "verify_access_revoked" and not VerifyReport.from_dict(run.report.get("access") or {}).launchpad_done:
                self._fail("Launchpad's access could not be confirmed removed")
                return
        self._finalize()

    def _verify_ok(self) -> bool:
        return VerifyReport.from_dict(self.run.report.get("verify") or {}).launchpad_done

    def _run_step(self, key, label, fn, resumable) -> bool:
        run = self.run
        existing = run.step(key)
        if resumable and existing and existing["status"] == "success":
            return True
        if key in STEP_PHASES:
            run.phase = STEP_PHASES[key]
        self._set_step(key, label, "running", None)

        deadline = time.monotonic() + (0 if self.ctx.mock else RETRY_DEADLINE_SECONDS)
        attempt = 0
        while True:
            try:
                result = fn(self.ctx)
                break
            except Retryable as e:
                attempt += 1
                if time.monotonic() >= deadline:
                    self._set_step(key, label, "failed", f"still waiting: {e}. Retry the deletion shortly.")
                    self._fail(f"{key}: still waiting: {e}")
                    return False
                time.sleep(min(e.retry_after * (2 ** min(attempt - 1, 3)), RETRY_MAX_SLEEP_SECONDS))
            except TeardownUnavailable as e:
                # Launchpad cannot sign in to the account any more (identity or consent removed):
                # only the customer's removal script can finish. The run stays retryable.
                self._set_step(key, label, "customer_action_required", str(e))
                self._fail(f"{key}: Launchpad cannot reach the account; run the removal script")
                return False
            except _policy_refresh_errors() as e:
                self._set_step(key, label, "policy_refresh_required", str(e))
                self._fail(f"{key}: policy refresh required")
                return False
            except Exception as e:
                logger.exception("teardown step %s failed for %s", key, self.infra.id)
                self._set_step(key, label, "failed", str(e))
                self._fail(f"{key}: {e}")
                return False

        detail = self._record_result(key, result)
        failed = [r for r in (result if isinstance(result, list) else []) if isinstance(r, Resource) and r.status == "failed"]
        if failed:
            self._set_step(key, label, "failed", detail)
            run.leftovers = [r.to_dict() for r in failed]
            self._fail(f"{key}: {len(failed)} resource(s) could not be deleted")
            return False
        self._set_step(key, label, "success", detail)
        return True

    def _record_result(self, key, result):
        run = self.run
        if isinstance(result, VerifyReport):
            run.report[{"verify": "verify", "verify_access_revoked": "access"}.get(key, key)] = result.to_dict()
            if key == "verify":
                run.leftovers = [r.to_dict() for r in result.blocking_launchpad]
            for resource in result.leftovers:
                run.record_resource(resource.to_dict())
            return {"ok": result.ok, "leftovers": len(result.leftovers), "usd_per_day": result.usd_per_day_total}
        if isinstance(result, list) and all(isinstance(r, Resource) for r in result):
            counts = {}
            for resource in result:
                run.record_resource(resource.to_dict())
                counts[resource.status] = counts.get(resource.status, 0) + 1
            return counts
        return result

    def _set_step(self, key, label, status, detail):
        run = self.run
        if run.step(key) is None:
            run.steps.append({"key": key, "label": label, "status": status, "detail": detail})
        else:
            run.set_step(key, status, detail)
        run.save(update_fields=["steps", "leftovers", "phase", "report", "resources", "updated_at"])

    def _purge_data(self, ctx) -> list:
        """Launchpad's own traces: sealed credentials, identity, onboarding token, then the rows.
        Kept on purpose (docs/TEARDOWN.md): the NukeRun (it carries the certificate), audit logs and
        the reserved DNS label (so a deleted app's hostname is never handed to someone else)."""
        from api.models.application import Application

        infra = self.infra
        context = adapter_for(infra.cloud_provider).customer_verify_context(infra)
        if context is not None:
            self.run.report["customer_context"] = context
        purged = launchpad_data_resources(infra)
        Infrastructure.objects.filter(id=infra.id).update(
            provider_credential=None, provider_identity=None, onboarding_token_hash=None,
        )
        Application.objects.filter(infrastructure_id=str(infra.id)).delete()
        done = [r.with_status("deleted") for r in purged]
        for resource in done:
            self.ctx.emit(resource)
        return done

    def _certificate(self) -> dict:
        run = self.run
        verify = VerifyReport.from_dict(run.report.get("verify") or {})
        access = VerifyReport.from_dict(run.report.get("access") or {})
        resources = [Resource.from_dict(r) for r in run.resources]
        retained = [r for r in resources if r.status == "retained"]
        manual = [r for r in resources if r.status == "manual"]
        return {
            "infrastructure_id": str(self.infra.id),
            "infrastructure_name": self.infra.name,
            "provider": self.infra.cloud_provider,
            "account": self.infra.code,
            "region": self.infra.region or "",
            "issued_at": timezone.now().isoformat(),
            "checker": verify.checker,
            "checked_scopes": list(verify.checked_scopes),
            "deleted": sum(1 for r in resources if r.status == "deleted"),
            "retained": [r.to_dict() for r in retained],
            "manual": [r.to_dict() for r in manual],
            "usd_per_day_remaining": round(sum(r.usd_per_day or 0.0 for r in retained + manual), 2),
            "nothing_billable_left": verify.launchpad_done and not any(r.billable for r in [*verify.blocking, *manual]),
            "access_removed": access.ok and not any(r.owner == "access" for r in manual),
            "simulated": bool(self.ctx and self.ctx.mock),
        }

    def _fail(self, message: str) -> None:
        from api.services.nuke_worker import NukeWorker, _park_environment_error

        run = self.run
        run.status = "FAILED"
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "finished_at", "leftovers", "steps", "report", "resources", "phase", "updated_at"])
        _park_environment_error(str(self.infra.id), message)
        NukeWorker._notify_failure(self.infra, message)

    def _finalize(self) -> None:
        from api.services.notification import NotificationService

        run, infra = self.run, self.infra
        infra_id, user_id, name = str(infra.id), infra.user_id, infra.name
        run.report["certificate"] = self._certificate()
        run.phase = "DELETED"
        run.status = "COMPLETED"
        run.finished_at = timezone.now()
        run.save(update_fields=["report", "phase", "status", "finished_at", "updated_at"])

        with transaction.atomic():
            Environment.objects.filter(infrastructure_id=infra_id).delete()
            infra.delete()
        try:
            from api.messaging.producer.producer import infra_producer
            infra_producer.publish_infrastructure_deleted(user_id=user_id, infra_id=infra_id)
        except Exception:
            logger.exception("teardown: failed to publish infrastructure.deleted for %s", infra_id)
        try:
            NotificationService.send_destroy_success(str(user_id), infra_id, name)
        except Exception:
            logger.exception("teardown: failed to notify success for %s", infra_id)
        audit_logger.info("teardown completed", extra={"infrastructure_id": infra_id, "user_id": str(user_id)})
