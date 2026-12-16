import logging
import re

from aws.tags import app_tags
from django.conf import settings
from django.db import IntegrityError
from shared.validators.hostname import validate_hostname_syntax

from api.common.naming import app_slug

logger = logging.getLogger(__name__)

_CERT_ARN_RE = re.compile(r"^arn:aws:acm:[a-z0-9-]+:(\d{12}):certificate/[A-Za-z0-9-]+$")


class CustomDomainAttachError(Exception):
    pass


class CustomDomainNotFound(CustomDomainAttachError):
    pass


class CustomDomainNotReady(CustomDomainAttachError):
    pass


class CustomDomainConflict(CustomDomainAttachError):
    pass


class SniCapReached(CustomDomainAttachError):
    pass


def _validate_hostname(hostname: str) -> None:
    try:
        validate_hostname_syntax(hostname)
    except Exception as exc:
        raise CustomDomainAttachError(f"invalid hostname: {exc}") from exc


def _validate_cert_arn(cert_arn: str, infra) -> None:
    match = _CERT_ARN_RE.match(cert_arn or "")
    if not match:
        raise CustomDomainAttachError("cert_arn is not a well-formed ACM certificate ARN")
    if not infra.is_mock and infra.code and match.group(1) != infra.code:
        raise CustomDomainAttachError("cert_arn does not belong to this infrastructure's AWS account")


def _resolve_https_listener(infra):
    from aws.alb import ALBClient
    from aws.session import create_boto3_session

    environment = infra.environments.first()
    if environment is None or not environment.alb_arn:
        raise CustomDomainNotReady("Infrastructure has no ALB provisioned yet")

    session = create_boto3_session(infra)
    alb = ALBClient(session)
    https_listener_arn = alb.get_listener_arn(environment.alb_arn, port=443)
    http_listener_arn = alb.get_listener_arn(environment.alb_arn, port=80)
    if not https_listener_arn or not http_listener_arn:
        raise CustomDomainNotReady("ALB is missing its :80 or :443 listener")
    return alb, https_listener_arn, http_listener_arn


ROUTING_MODES = ("alb", "cdn")


def _route_result(route) -> dict:
    return {
        "host_forward_rule_arn": route.host_forward_rule_arn,
        "host_redirect_rule_arn": route.host_redirect_rule_arn,
        "routing_mode": route.routing_mode,
        "routing_target": route.distribution_domain,
    }


def _attach_via_cdn(route, infra, application) -> None:
    from aws.alb import ALBClient
    from aws.cloudfront import CloudFrontClient, CnameInUse
    from aws.session import create_boto3_session

    environment = infra.environments.first()
    if environment is None or not environment.alb_arn or not environment.app_domain \
            or not environment.origin_verify_secret:
        raise CustomDomainNotReady("This infrastructure has no CDN in front of its load balancer yet")

    session = create_boto3_session(infra)
    alb = ALBClient(session)
    http_listener_arn = alb.get_listener_arn(environment.alb_arn, port=80)
    if not http_listener_arn:
        raise CustomDomainNotReady("ALB is missing its :80 listener")

    tags = app_tags(infra.id, app_slug(application.name))
    rule_arn = alb.create_host_forward_rule(
        http_listener_arn, application.target_group_arn, route.hostname, tags=tags,
        origin_verify=environment.origin_verify_secret,
    )
    try:
        distribution_id, distribution_domain = CloudFrontClient(session).create_domain_distribution(
            hostname=route.hostname, alb_dns=environment.alb_dns, cert_arn=route.cert_arn,
            origin_verify=environment.origin_verify_secret, infrastructure_id=infra.id, tags=tags,
        )
    except CnameInUse as exc:
        alb.delete_rule(rule_arn)
        raise CustomDomainConflict(str(exc)) from exc
    except Exception:
        alb.delete_rule(rule_arn)
        raise

    route.host_forward_rule_arn = rule_arn
    route.distribution_id = distribution_id
    route.distribution_domain = distribution_domain
    route.save(update_fields=['host_forward_rule_arn', 'distribution_id', 'distribution_domain'])


def attach_custom_domain(*, infrastructure_id, application_id, hostname: str, cert_arn: str,
                         mode: str = "alb") -> dict:
    from aws.alb import SniCertificateCapExceeded

    from api.models.application import Application
    from api.models.custom_domain_route import CustomDomainRoute
    from api.models.infrastructure import Infrastructure

    _validate_hostname(hostname)
    if mode not in ROUTING_MODES:
        raise CustomDomainAttachError(f"unknown routing mode {mode!r}")

    existing = CustomDomainRoute.objects.filter(hostname=hostname).first()
    if existing is not None:
        if str(existing.infrastructure_id) != str(infrastructure_id) or str(existing.application_id) != str(application_id):
            raise CustomDomainConflict(f"{hostname!r} is already routed to a different application")
        if existing.host_forward_rule_arn:
            return _route_result(existing)
        route = existing
    else:
        route = None

    try:
        infra = Infrastructure.objects.get(id=infrastructure_id)
    except Infrastructure.DoesNotExist as exc:
        raise CustomDomainNotFound("Infrastructure not found") from exc
    try:
        application = Application.objects.get(id=application_id, infrastructure_id=infrastructure_id)
    except Application.DoesNotExist as exc:
        raise CustomDomainNotFound("Application not found under this infrastructure") from exc

    if not application.target_group_arn:
        raise CustomDomainNotReady("Application has never deployed — no target group to route to yet")

    _validate_cert_arn(cert_arn, infra)

    if route is None:
        try:
            route = CustomDomainRoute.objects.create(
                infrastructure_id=infrastructure_id, application_id=application_id, hostname=hostname,
                cert_arn=cert_arn, host_forward_rule_arn="", host_redirect_rule_arn=None, routing_mode=mode,
            )
        except IntegrityError:
            raise CustomDomainConflict(f"{hostname!r} is already being attached") from None

    if mode == "cdn":
        try:
            _attach_via_cdn(route, infra, application)
        except Exception:
            logger.warning("CDN attach failed for %s, removing the reservation", hostname, exc_info=True)
            route.delete()
            raise
        return _route_result(route)

    cert_newly_attached = False
    host_forward_rule_arn = None
    try:
        alb, https_listener_arn, http_listener_arn = _resolve_https_listener(infra)

        if not alb.has_listener_certificate(https_listener_arn, cert_arn):
            if alb.count_listener_certificates(https_listener_arn) >= settings.MAX_SNI_CERTIFICATES_PER_LISTENER:
                raise SniCapReached(f"SNI certificate cap reached on listener {https_listener_arn}")
            try:
                alb.add_listener_certificate(https_listener_arn, cert_arn)
                cert_newly_attached = True
            except SniCertificateCapExceeded as exc:
                raise SniCapReached(str(exc)) from exc

        tags = app_tags(infrastructure_id, app_slug(application.name))
        host_forward_rule_arn = alb.create_host_forward_rule(
            https_listener_arn, application.target_group_arn, hostname, tags=tags,
        )
        host_redirect_rule_arn = alb.create_host_redirect_rule(http_listener_arn, hostname, tags=tags)
    except Exception:
        logger.warning("attach failed for %s, compensating (removing reservation and any partial AWS state)",
                        hostname, exc_info=True)
        if cert_newly_attached:
            try:
                alb.remove_listener_certificate(https_listener_arn, cert_arn)
            except Exception:
                logger.warning("compensating cert detach failed for %s (non-fatal)", hostname, exc_info=True)
        if host_forward_rule_arn:
            try:
                alb.delete_rule(host_forward_rule_arn)
            except Exception:
                logger.warning("compensating rule delete failed for %s (non-fatal)", hostname, exc_info=True)
        route.delete()
        raise

    route.cert_arn = cert_arn
    route.host_forward_rule_arn = host_forward_rule_arn
    route.host_redirect_rule_arn = host_redirect_rule_arn
    route.save(update_fields=['cert_arn', 'host_forward_rule_arn', 'host_redirect_rule_arn'])
    return _route_result(route)


_ALREADY_DETACHED_ERROR_CODES = {"LoadBalancerNotFound"}


def _is_already_detached_error(error_code: str, *, infra_tearing_down: bool) -> bool:
    if error_code in _ALREADY_DETACHED_ERROR_CODES:
        return True
    return error_code == "AccessDenied" and infra_tearing_down


def _detach_cdn_route(route, infra, *, infra_tearing_down: bool) -> bool:
    from aws.alb import ALBClient
    from aws.cloudfront import CloudFrontClient
    from aws.session import create_boto3_session
    from botocore.exceptions import ClientError

    if infra is None:
        route.delete()
        return True
    try:
        session = create_boto3_session(infra)
        if route.host_forward_rule_arn:
            try:
                ALBClient(session).delete_rule(route.host_forward_rule_arn)
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") not in ("RuleNotFound", "LoadBalancerNotFound"):
                    raise
            route.host_forward_rule_arn = ""
            route.save(update_fields=['host_forward_rule_arn'])
        if route.distribution_id and not CloudFrontClient(session).teardown(route.distribution_id):
            logger.info("custom domain %s: distribution %s still disabling (will retry)",
                        route.hostname, route.distribution_id)
            return False
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code")
        if not _is_already_detached_error(code, infra_tearing_down=infra_tearing_down):
            logger.warning("CDN detach failed for custom domain %s (will retry)", route.hostname, exc_info=True)
            return False
    except Exception:
        logger.warning("CDN detach failed for custom domain %s (will retry)", route.hostname, exc_info=True)
        return False
    route.delete()
    return True


def _detach_route(route, *, infra_tearing_down: bool = False) -> bool:
    from botocore.exceptions import ClientError

    from api.models.infrastructure import Infrastructure

    if route.routing_mode == "cdn":
        return _detach_cdn_route(
            route, Infrastructure.objects.filter(id=route.infrastructure_id).first(),
            infra_tearing_down=infra_tearing_down,
        )

    try:
        infra = Infrastructure.objects.get(id=route.infrastructure_id)
        environment = infra.environments.first()
    except Infrastructure.DoesNotExist:
        infra, environment = None, None

    if infra is not None and environment is not None and environment.alb_arn:
        try:
            from aws.alb import ALBClient
            from aws.session import create_boto3_session

            alb = ALBClient(create_boto3_session(infra))
            https_listener_arn = alb.get_listener_arn(environment.alb_arn, port=443)
            if https_listener_arn:
                alb.remove_listener_certificate(https_listener_arn, route.cert_arn)
            if route.host_forward_rule_arn:
                alb.delete_rule(route.host_forward_rule_arn)
            if route.host_redirect_rule_arn:
                alb.delete_rule(route.host_redirect_rule_arn)
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code")
            if not _is_already_detached_error(code, infra_tearing_down=infra_tearing_down):
                logger.warning("ALB detach failed for custom domain %s (will retry)", route.hostname, exc_info=True)
                return False
            logger.info(
                "custom domain %s: treating AWS error %s as already detached "
                "(infra_tearing_down=%s)", route.hostname, code, infra_tearing_down,
            )
        except Exception:
            logger.warning("ALB detach failed for custom domain %s (will retry)", route.hostname, exc_info=True)
            return False

    route.delete()
    return True


def detach_custom_domain(infrastructure_id, hostname: str, *, infra_tearing_down: bool = False) -> bool:
    from api.models.custom_domain_route import CustomDomainRoute

    route = CustomDomainRoute.objects.filter(infrastructure_id=infrastructure_id, hostname=hostname).first()
    if route is None:
        return True
    return _detach_route(route, infra_tearing_down=infra_tearing_down)


def detach_custom_domains_for_application(application_id) -> list[str]:
    from api.models.custom_domain_route import CustomDomainRoute

    detached = []
    for route in list(CustomDomainRoute.objects.filter(application_id=application_id)):
        hostname = route.hostname
        if _detach_route(route):
            detached.append(hostname)
    return detached


def notify_infrastructure_service_of_deleted_application(infrastructure_id, application_id) -> None:
    from shared.resilience.http_client import ResilientHttpClient

    client = ResilientHttpClient(
        name="InfrastructureServiceCustomDomainNotifyClient",
        base_url=settings.INFRASTRUCTURE_SERVICE_URL, timeout=5,
    )
    try:
        client.post(
            "/api/v1/internal/custom-domains/disable-for-application/",
            json={"infrastructure_id": str(infrastructure_id), "application_id": str(application_id)},
            headers={"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN},
            timeout=(2, 5),
        )
    except Exception:
        logger.warning(
            "failed to notify infrastructure-service that application %s was deleted "
            "(non-fatal — its custom domains will be caught by the re-validation sweep)",
            application_id, exc_info=True,
        )
