import logging
import uuid

from api.cloud_providers.aws.authenticate import assume_role_credentials_only
from api.common.envs.application import app_config
from api.mock.aws_fixtures import resolve_region
from api.models.custom_domain import (
    MAX_CONSECUTIVE_VERIFICATION_FAILURES,
    CustomDomain,
    HostnameAlreadyValidatedError,
    IllegalStatusTransitionError,
    InvalidHostnameError,
    ReservedSuffixError,
    normalize_hostname,
)
from api.models.infrastructure import Infrastructure
from api.repositories.infrastructure import InfrastructureRepository
from api.services import custom_domain_cert, custom_domain_dns
from api.services.org_authz import Capability, get_infra_with_capability, orgs_enabled
from botocore.exceptions import ClientError
from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from shared.enums.orchestrator import ComputeType
from shared.mode import is_dev_mode
from shared.resilience.http_client import ResilientHttpClient

logger = logging.getLogger(__name__)

INVALID_HOSTNAME_MESSAGE = "Enter a valid hostname, like app.example.com"

__all__ = ["CustomDomainConflictError", "CustomDomainService"]

MAX_DOMAINS_PER_INFRA_PER_TICK = 20


class CustomDomainConflictError(ValueError):
    pass


class CustomDomainUpstreamError(RuntimeError):
    pass


def _require_valid_uuid(value, not_found_message):
    try:
        uuid.UUID(str(value))
    except ValueError:
        raise LookupError(not_found_message)


_app_service_client = ResilientHttpClient(
    name="ApplicationServiceCustomDomainClient", base_url=settings.APPLICATION_SERVICE_URL, timeout=6,
)
_app_service_internal_client = ResilientHttpClient(
    name="ApplicationServiceCustomDomainInternalClient", base_url=settings.APPLICATION_SERVICE_URL, timeout=8,
)


NO_ROUTING_MESSAGE = (
    "Custom domains need this infrastructure's HTTPS app URL in your account first. If the "
    "infrastructure page says its policy is behind, run the Refresh policy command and wait for "
    "the update to finish; otherwise custom domains are not available for this target yet."
)


def _cert_region(cert_arn: str, fallback: str) -> str:
    parts = (cert_arn or "").split(":")
    return parts[3] if len(parts) > 5 and parts[0] == "arn" and parts[2] == "acm" and parts[3] else fallback


def ownership_record(domain, token: str) -> dict:
    return {"name": f"{custom_domain_dns.CHALLENGE_LABEL}.{domain.hostname}", "type": "TXT", "value": token}


class CustomDomainService:
    def __init__(self):
        self.infra_repo = InfrastructureRepository()

    def _get_infra_or_raise(self, user_id, infra_id, actor=None, capability=Capability.VIEW):
        if orgs_enabled():
            return get_infra_with_capability(actor, infra_id, capability)
        _require_valid_uuid(infra_id, "Infrastructure not found")
        infra = self.infra_repo.get_by_id(user_id, infra_id)
        if not infra:
            raise LookupError("Infrastructure not found")
        return infra

    def _require_owner(self, user_id, infra):
        if orgs_enabled():
            return
        if str(infra.user_id) != str(user_id):
            raise PermissionError("Only the infrastructure owner can manage custom domains")

    def _get_domain_or_raise(self, infra, domain_id):
        _require_valid_uuid(domain_id, "Custom domain not found")
        domain = CustomDomain.objects.filter(id=domain_id, infrastructure=infra).first()
        if domain is None:
            raise LookupError("Custom domain not found")
        return domain

    def _credentials_and_region(self, infra):
        credentials = assume_role_credentials_only(infra)
        region = resolve_region(infra)
        dev_mode = is_dev_mode(app_config.mode)
        return credentials, region, dev_mode

    def _refuse_if_infra_exiting(self, infra) -> None:
        if infra.dns_teardown_requested_at is not None or infra.exited_at is not None:
            raise ValueError(
                "Infrastructure is being torn down or has exited — "
                "custom domains can no longer be claimed or verified"
            )

    def _verify_application(self, infra_id, application_id, authorization_header) -> None:
        headers = {"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN}
        if authorization_header:
            headers["Authorization"] = authorization_header
        try:
            response = _app_service_client.get(
                f"/api/v1/internal/applications/{application_id}/summary/", headers=headers,
                timeout=(2, 6), allow_redirects=False,
            )
        except Exception as e:
            raise CustomDomainUpstreamError(str(type(e).__name__)) from e
        finally:
            _app_service_client.session.cookies.clear()

        if response.status_code == 404:
            raise LookupError("Application not found")
        if response.status_code != 200:
            raise CustomDomainUpstreamError(f"unexpected status {response.status_code} from application-service")
        data = response.json()
        if str(data.get("infrastructure_id")) != str(infra_id):
            raise LookupError("Application not found")

    def _attach(self, infra_id, application_id, hostname, cert_arn, mode="alb") -> dict:
        try:
            response = _app_service_internal_client.post(
                "/api/v1/internal/custom-domains/attach/",
                json={
                    "infrastructure_id": str(infra_id), "application_id": str(application_id),
                    "hostname": hostname, "cert_arn": cert_arn, "mode": mode,
                },
                headers={"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN},
                timeout=(2, 25 if mode == "cdn" else 8),
            )
        except Exception as e:
            raise CustomDomainUpstreamError(str(type(e).__name__)) from e
        if response.status_code == 409:
            raise CustomDomainConflictError(response.json().get("error", "Could not attach custom domain"))
        if response.status_code != 200:
            raise CustomDomainUpstreamError(
                f"application-service attach failed with status {response.status_code}: {response.text}"
            )
        return response.json()

    def _detach(self, infra, hostname) -> bool:
        infra_tearing_down = bool(infra.dns_teardown_requested_at or infra.exited_at)
        try:
            response = _app_service_internal_client.post(
                "/api/v1/internal/custom-domains/detach/",
                json={
                    "infrastructure_id": str(infra.id), "hostname": hostname,
                    "infra_tearing_down": infra_tearing_down,
                },
                headers={"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN},
                timeout=(2, 8),
            )
        except Exception:
            logger.warning("detach call failed for %r on infra %s (will retry next sweep)",
                            hostname, infra.id, exc_info=True)
            return False
        if response.status_code != 200:
            logger.warning("detach for %r on infra %s returned status %s (will retry next sweep)",
                            hostname, infra.id, response.status_code)
            return False
        return True

    def list_domains(self, user_id, infra_id, actor=None):
        infra = self._get_infra_or_raise(user_id, infra_id, actor)
        domains = CustomDomain.objects.filter(infrastructure=infra).select_related('infrastructure').order_by('-created_at')
        return infra, list(domains)

    def _customer_dns(self, infra, credentials, dev_mode):
        from api.cloud_providers.registry import adapter_for

        return adapter_for(infra.cloud_provider).customer_dns(infra, credentials=credentials, dev_mode=dev_mode)

    def _write_records(self, infra, domain, records, *, credentials, dev_mode) -> None:
        """Best effort: a failure leaves the records for the customer to add by hand."""
        if not domain.dns_zone_id or not records:
            return
        try:
            self._customer_dns(infra, credentials, dev_mode).upsert(domain.dns_zone_id, records, domain.hostname)
        except Exception:
            logger.warning("could not write %s records into zone %s (shown to add by hand)",
                           domain.hostname, domain.dns_zone_id, exc_info=True)
            return
        written = [r for r in domain.dns_records if (r["name"], r["type"]) not in {(n["name"], n["type"]) for n in records}]
        domain.dns_records = written + records
        domain.save(update_fields=['dns_records'])

    def _find_zone(self, infra, domain, *, credentials, dev_mode) -> None:
        try:
            dns = self._customer_dns(infra, credentials, dev_mode)
            zone = dns.find_zone(domain.hostname) if dns is not None else None
        except Exception:
            logger.warning("hosted-zone lookup failed for %s (records shown to add by hand)",
                           domain.hostname, exc_info=True)
            zone = None
        if zone:
            domain.dns_zone_id = zone["id"]
            domain.save(update_fields=['dns_zone_id'])

    def backfill_validation_record(self, infra, domain) -> dict | None:
        if not domain.cert_arn:
            return None
        credentials, region, dev_mode = self._credentials_and_region(infra)
        try:
            return custom_domain_cert.describe_validation_record(
                domain.cert_arn, domain.hostname, credentials=credentials,
                region=_cert_region(domain.cert_arn, region),
                infra_is_mock=infra.is_mock, dev_mode=dev_mode,
            )
        except Exception:
            logger.warning("validation-record backfill failed for %s (non-fatal)", domain.hostname, exc_info=True)
            return None

    @staticmethod
    def _refuse_if_hostname_connected(hostname) -> None:
        """A hostname that is VALIDATED anywhere cannot be claimed again until that domain is deleted.
        A second claim would write its ownership TXT and ACM validation CNAME over the live domain's
        records in a zone both infrastructures can reach (two infrastructures can share one AWS
        account), and the live domain would then fail revalidation and lose its alias."""
        try:
            normalized = normalize_hostname(hostname)
        except InvalidHostnameError:
            return
        if CustomDomain.objects.filter(hostname=normalized, status='VALIDATED').exists():
            raise CustomDomainConflictError(
                f"{normalized} is already connected to an application on Launchpad. "
                "Delete it there before claiming it here."
            )
        # A domain still being torn down deletes its records when it finishes, including the ACM
        # validation CNAME, which is identical for every claim of this hostname in one account: a new
        # claim made meanwhile would lose the record its certificate renews with.
        if CustomDomain.objects.filter(hostname=normalized, status='DISABLING').exists():
            raise CustomDomainConflictError(
                f"{normalized} is still being removed from an application on Launchpad. "
                "Try again once that finishes."
            )

    def claim_domain(self, user_id, infra_id, application_id, hostname, authorization_header=None, actor=None):
        infra = self._get_infra_or_raise(user_id, infra_id, actor, Capability.CUSTOM_DOMAINS)
        self._require_owner(user_id, infra)
        self._refuse_if_infra_exiting(infra)

        if infra.compute_type == ComputeType.EKS:
            raise ValueError(
                "Custom domains require ECS Fargate host mode — EKS custom domains are not yet enabled"
            )

        from api.cloud_providers.registry import adapter_for

        adapter = adapter_for(infra.cloud_provider)
        mode = adapter.custom_domain_mode(infra, infra.environments.first())
        if mode is None:
            raise ValueError(NO_ROUTING_MESSAGE)

        _require_valid_uuid(application_id, "Application not found")
        self._verify_application(infra_id, application_id, authorization_header)

        with transaction.atomic():
            locked_infra = Infrastructure.objects.select_for_update().get(id=infra.id)
            self._refuse_if_infra_exiting(locked_infra)
            pending_count = CustomDomain.objects.filter(
                infrastructure=locked_infra, status='PENDING',
            ).select_for_update().count()
            if pending_count >= settings.MAX_PENDING_CUSTOM_DOMAINS_PER_INFRA:
                raise CustomDomainConflictError(
                    f"This infrastructure already has {pending_count} pending custom-domain "
                    "claims — resolve or delete one before claiming another"
                )
            self._refuse_if_hostname_connected(hostname)
            try:
                domain, ownership_token = CustomDomain.reserve(hostname, locked_infra, application_id)
            except InvalidHostnameError as exc:
                logger.info("custom domain claim rejected: %s", exc)
                raise ValueError(INVALID_HOSTNAME_MESSAGE) from exc
            except ReservedSuffixError as exc:
                raise ValueError(str(exc)) from exc

        credentials, region, dev_mode = self._credentials_and_region(infra)
        if mode == "cdn":
            region = adapter.cdn_certificate_region or region
        domain.routing_mode = mode
        domain.save(update_fields=['routing_mode'])
        cert_arn = custom_domain_cert.request_certificate(
            domain.hostname, domain.id, timezone.now(), credentials=credentials, region=region,
            infra_is_mock=infra.is_mock, dev_mode=dev_mode,
        )
        domain.cert_arn = cert_arn
        domain.save(update_fields=['cert_arn'])
        validation_record = custom_domain_cert.poll_for_validation_record(
            cert_arn, domain.hostname, credentials=credentials, region=region,
            infra_is_mock=infra.is_mock, dev_mode=dev_mode,
        )
        if mode == "cdn":
            self._find_zone(infra, domain, credentials=credentials, dev_mode=dev_mode)
            records = [ownership_record(domain, ownership_token)]
            if validation_record:
                records.append(validation_record)
            self._write_records(infra, domain, records, credentials=credentials, dev_mode=dev_mode)
        return domain, ownership_token, validation_record

    def verify_domain(self, user_id, infra_id, domain_id, actor=None):
        infra = self._get_infra_or_raise(user_id, infra_id, actor, Capability.CUSTOM_DOMAINS)
        self._require_owner(user_id, infra)
        domain = self._get_domain_or_raise(infra, domain_id)

        if domain.status != 'PENDING':
            raise ValueError(f"Custom domain is not pending verification (status={domain.status})")
        if domain.is_expired:
            raise ValueError(f"Claim on {domain.hostname!r} expired at {domain.expires_at} — delete and re-claim")
        if not domain.cert_arn:
            raise ValueError("Certificate request has not completed yet — try again shortly")

        dev_mode = is_dev_mode(app_config.mode)
        if not custom_domain_dns.verify_ownership_token(domain, infra_is_mock=infra.is_mock, dev_mode=dev_mode):
            raise ValueError(
                f"TXT record at _launchpad-challenge.{domain.hostname} not found or does not match"
            )

        credentials, region, _dev_mode = self._credentials_and_region(infra)
        cert_region = _cert_region(domain.cert_arn, region)
        if domain.dns_zone_id and not any(r["type"] == "CNAME" for r in domain.dns_records):
            late = self.backfill_validation_record(infra, domain)
            if late:
                self._write_records(infra, domain, [late], credentials=credentials, dev_mode=dev_mode)

        with transaction.atomic():
            locked_infra = Infrastructure.objects.select_for_update().get(id=infra.id)
            locked = CustomDomain.objects.select_for_update().get(pk=domain.pk)

            self._refuse_if_infra_exiting(locked_infra)
            if locked.status != 'PENDING':
                raise ValueError(f"Custom domain is not pending verification (status={locked.status})")
            if locked.is_expired:
                raise ValueError(f"Claim on {locked.hostname!r} expired at {locked.expires_at} — delete and re-claim")
            if not locked.cert_arn:
                raise ValueError("Certificate request has not completed yet — try again shortly")

            cert_status = custom_domain_cert.certificate_status(
                locked.cert_arn, credentials=credentials, region=cert_region,
                infra_is_mock=infra.is_mock, dev_mode=dev_mode,
            )
            if cert_status != "ISSUED":
                raise ValueError(f"Certificate is not yet issued (status={cert_status}) — publish its validation CNAME and try again")

            attached = self._attach(
                infra_id, locked.application_id, locked.hostname, locked.cert_arn, mode=locked.routing_mode,
            )
            if attached.get("routing_target"):
                locked.routing_target = attached["routing_target"]
                locked.save(update_fields=['routing_target'])

            try:
                locked.mark_validated()
            except HostnameAlreadyValidatedError:
                if not self._detach(infra, locked.hostname):
                    logger.warning(
                        "compensating detach not confirmed for %s on infra %s after a "
                        "lost validation race — application-service may hold a stale "
                        "attachment until this claim expires and sweep_expired_claims "
                        "retries the detach",
                        locked.hostname, infra.id,
                    )
                raise CustomDomainConflictError(
                    f"{locked.hostname!r} was just validated on another account"
                ) from None

        if locked.routing_target and locked.dns_zone_id:
            if self._hostname_has_foreign_records(infra, locked, credentials=credentials, dev_mode=dev_mode):
                logger.warning("%s already has A/AAAA/CNAME records Launchpad did not write; leaving them and "
                               "showing the alias target to set by hand", locked.hostname)
            else:
                self._write_records(infra, locked, [
                    {"name": locked.hostname, "type": "A", "alias": locked.routing_target},
                    {"name": locked.hostname, "type": "AAAA", "alias": locked.routing_target},
                ], credentials=credentials, dev_mode=dev_mode)
        return locked

    def _hostname_has_foreign_records(self, infra, domain, *, credentials, dev_mode) -> bool:
        """A record at the hostname that Launchpad did not write is the customer's: never overwritten,
        so never deleted by teardown either. A failed lookup counts as foreign (fail closed)."""
        ours = {(r["name"], r["type"]) for r in domain.dns_records}
        try:
            existing = self._customer_dns(infra, credentials, dev_mode).records_at(
                domain.dns_zone_id, domain.hostname, ("A", "AAAA", "CNAME"),
            )
        except Exception:
            logger.warning("could not read %s records in zone %s", domain.hostname, domain.dns_zone_id, exc_info=True)
            return True
        return any((domain.hostname, t) not in ours for t in existing)

    def delete_domain(self, user_id, infra_id, domain_id, actor=None):
        infra = self._get_infra_or_raise(user_id, infra_id, actor, Capability.CUSTOM_DOMAINS)
        self._require_owner(user_id, infra)
        domain = self._get_domain_or_raise(infra, domain_id)
        self._teardown(infra, domain)
        return domain

    def _teardown(self, infra, domain) -> None:
        try:
            domain.mark_disabling()
        except IllegalStatusTransitionError:
            return
        if domain.status == 'DISABLED':
            return

        # The hostname's alias goes first, so it never points at a distribution that is gone.
        if domain.dns_zone_id and any(r.get("alias") for r in domain.dns_records) \
                and not self._remove_records(infra, domain, aliases_only=True):
            return

        if not self._detach(infra, domain.hostname):
            logger.warning("detach not confirmed for %s on infra %s; leaving DISABLING for the next sweep",
                            domain.hostname, infra.id)
            return

        if domain.dns_zone_id and domain.dns_records and not self._remove_records(infra, domain):
            return

        if domain.cert_arn:
            infra_tearing_down = bool(infra.dns_teardown_requested_at or infra.exited_at)
            try:
                credentials, region, dev_mode = self._credentials_and_region(infra)
                cert_deleted = custom_domain_cert.delete_certificate(
                    domain.cert_arn, credentials=credentials, region=_cert_region(domain.cert_arn, region),
                    infra_is_mock=infra.is_mock, dev_mode=dev_mode,
                )
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") != "AccessDenied" or not infra_tearing_down:
                    raise
                logger.warning(
                    "cannot delete certificate %s for %s on infra %s — AssumeRole "
                    "denied after teardown/exit; marking DISABLED anyway, the "
                    "certificate is orphaned in the customer's AWS account",
                    domain.cert_arn, domain.hostname, infra.id,
                )
                cert_deleted = True

            if not cert_deleted:
                logger.warning("certificate delete not confirmed for %s on infra %s; leaving DISABLING for the next sweep",
                                domain.hostname, infra.id)
                return

        domain.mark_disabled()

    def _remove_records(self, infra, domain, *, aliases_only: bool = False) -> bool:
        records = [r for r in domain.dns_records if r.get("alias")] if aliases_only else domain.dns_records
        try:
            credentials, _region, dev_mode = self._credentials_and_region(infra)
            self._customer_dns(infra, credentials, dev_mode).delete(
                domain.dns_zone_id, records, domain.hostname,
            )
        except ClientError as e:
            infra_tearing_down = bool(infra.dns_teardown_requested_at or infra.exited_at)
            if e.response.get("Error", {}).get("Code") != "AccessDenied" or not infra_tearing_down:
                logger.warning("removing %s records from zone %s failed; leaving DISABLING for the next sweep",
                               domain.hostname, domain.dns_zone_id, exc_info=True)
                return False
            logger.warning("cannot remove %s records from zone %s after teardown/exit; they stay in the "
                           "customer's zone", domain.hostname, domain.dns_zone_id)
        except Exception:
            logger.warning("removing %s records from zone %s failed; leaving DISABLING for the next sweep",
                           domain.hostname, domain.dns_zone_id, exc_info=True)
            return False
        domain.dns_records = [r for r in domain.dns_records if r not in records]
        domain.save(update_fields=['dns_records'])
        return True

    def teardown_for_infrastructure(self, infra) -> None:
        for domain in CustomDomain.objects.filter(infrastructure=infra).exclude(status='DISABLED'):
            try:
                self._teardown(infra, domain)
            except Exception:
                logger.warning(
                    "custom-domain teardown failed for %s on infra %s (non-fatal, will be retried)",
                    domain.hostname, infra.id, exc_info=True,
                )

    def disable_for_application(self, infra_id, application_id) -> None:
        infra = Infrastructure.objects.filter(id=infra_id).first()
        if infra is None:
            return
        domains = CustomDomain.objects.filter(
            infrastructure_id=infra_id, application_id=application_id,
        ).exclude(status='DISABLED')
        for domain in domains:
            try:
                self._teardown(infra, domain)
            except Exception:
                logger.warning(
                    "disable_for_application teardown failed for %s (non-fatal)",
                    domain.hostname, exc_info=True,
                )

    def sweep_expired_claims(self, *, time_budget_seconds: float = 20) -> None:
        deadline = timezone.now().timestamp() + time_budget_seconds
        expired = CustomDomain.objects.filter(
            status='PENDING', expires_at__lt=timezone.now(),
        ).select_related('infrastructure')
        for domain in expired:
            if timezone.now().timestamp() > deadline:
                logger.info("expired-claim sweep hit its time budget; remaining rows deferred to next tick")
                break
            try:
                self._teardown(domain.infrastructure, domain)
            except Exception:
                logger.warning("expired-claim sweep failed for %s (non-fatal, retried next tick)",
                                domain.hostname, exc_info=True)

    def sweep_stuck_disabling(self, *, time_budget_seconds: float = 20) -> None:
        deadline = timezone.now().timestamp() + time_budget_seconds
        stuck = CustomDomain.objects.filter(status='DISABLING').select_related('infrastructure')
        for domain in stuck:
            if timezone.now().timestamp() > deadline:
                logger.info("DISABLING retry sweep hit its time budget; remaining rows deferred to next tick")
                break
            try:
                self._teardown(domain.infrastructure, domain)
            except Exception:
                logger.warning("DISABLING retry failed for %s (non-fatal, retried next tick)",
                                domain.hostname, exc_info=True)

    def revalidate_validated_domains(self, *, time_budget_seconds: float = 20) -> None:
        deadline = timezone.now().timestamp() + time_budget_seconds
        validated = (
            CustomDomain.objects.filter(status='VALIDATED')
            .select_related('infrastructure')
            .order_by(F('last_verified_at').asc(nulls_first=True))
        )
        per_infra_count: dict = {}
        for domain in validated:
            if timezone.now().timestamp() > deadline:
                logger.info("custom-domain re-validation hit its time budget; remaining rows deferred to next tick")
                break
            infra = domain.infrastructure
            per_infra_count[infra.id] = per_infra_count.get(infra.id, 0) + 1
            if per_infra_count[infra.id] > MAX_DOMAINS_PER_INFRA_PER_TICK:
                continue
            try:
                dev_mode = is_dev_mode(app_config.mode)
                ok = custom_domain_dns.verify_ownership_token(domain, infra_is_mock=infra.is_mock, dev_mode=dev_mode)
            except Exception:
                logger.warning("re-validation TXT check failed for %s (treated as a miss)",
                                domain.hostname, exc_info=True)
                ok = False

            if ok:
                domain.record_verification_success()
                continue

            should_disable = domain.record_verification_failure()
            logger.warning(
                "custom domain %s failed re-validation (%d/%d consecutive)",
                domain.hostname, domain.verification_failure_count, MAX_CONSECUTIVE_VERIFICATION_FAILURES,
            )
            if should_disable:
                try:
                    self._teardown(infra, domain)
                except Exception:
                    logger.warning("teardown after failed re-validation failed for %s (non-fatal, retried next tick)",
                                    domain.hostname, exc_info=True)
