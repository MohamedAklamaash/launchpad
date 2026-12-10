import hashlib
import logging
import time

from api.services.cert_bootstrap import CERT_TAG_KEY, CERT_TAG_VALUE, _acm_client
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)

_IDEMPOTENCY_TOKEN_MAX_LEN = 32

_CLAIM_POLL_ATTEMPTS = 5
_CLAIM_POLL_INTERVAL_SECONDS = 1


class CertificateShapeError(ValueError):
    pass


def _idempotency_token(domain_id, requested_at) -> str:
    return hashlib.sha256(f"{domain_id}:{requested_at.isoformat()}".encode()).hexdigest()[:_IDEMPOTENCY_TOKEN_MAX_LEN]


def request_certificate(hostname: str, domain_id, requested_at, *, credentials: dict, region: str,
                         infra_is_mock: bool, dev_mode: bool) -> str:
    client = _acm_client(infra_is_mock=infra_is_mock, dev_mode=dev_mode, credentials=credentials, region=region)
    response = client.request_certificate(
        DomainName=hostname,
        ValidationMethod="DNS",
        IdempotencyToken=_idempotency_token(domain_id, requested_at),
        Tags=[{"Key": CERT_TAG_KEY, "Value": CERT_TAG_VALUE}],
    )
    return response["CertificateArn"]


def _describe(client, cert_arn: str) -> dict:
    return client.describe_certificate(CertificateArn=cert_arn)["Certificate"]


def _extract_validation_record(certificate: dict, expected_domain: str) -> dict | None:
    if certificate.get("DomainName") != expected_domain:
        raise CertificateShapeError(
            f"ACM cert {certificate.get('CertificateArn')} has DomainName "
            f"{certificate.get('DomainName')!r}, expected {expected_domain!r}"
        )
    for option in certificate.get("DomainValidationOptions", []):
        record = option.get("ResourceRecord")
        if record and record.get("Type") == "CNAME" and record.get("Name") and record.get("Value"):
            return {"name": record["Name"], "value": record["Value"], "type": "CNAME"}
    return None


def poll_for_validation_record(cert_arn: str, hostname: str, *, credentials: dict, region: str,
                                infra_is_mock: bool, dev_mode: bool) -> dict | None:
    client = _acm_client(infra_is_mock=infra_is_mock, dev_mode=dev_mode, credentials=credentials, region=region)
    for attempt in range(_CLAIM_POLL_ATTEMPTS):
        record = _extract_validation_record(_describe(client, cert_arn), hostname)
        if record is not None:
            return record
        if attempt + 1 < _CLAIM_POLL_ATTEMPTS:
            time.sleep(_CLAIM_POLL_INTERVAL_SECONDS)
    return None


def describe_validation_record(cert_arn: str, hostname: str, *, credentials: dict, region: str,
                                infra_is_mock: bool, dev_mode: bool) -> dict | None:
    client = _acm_client(infra_is_mock=infra_is_mock, dev_mode=dev_mode, credentials=credentials, region=region)
    return _extract_validation_record(_describe(client, cert_arn), hostname)


def certificate_status(cert_arn: str, *, credentials: dict, region: str, infra_is_mock: bool, dev_mode: bool) -> str:
    client = _acm_client(infra_is_mock=infra_is_mock, dev_mode=dev_mode, credentials=credentials, region=region)
    return _describe(client, cert_arn).get("Status", "")


def delete_certificate(cert_arn: str, *, credentials: dict, region: str, infra_is_mock: bool, dev_mode: bool) -> bool:
    client = _acm_client(infra_is_mock=infra_is_mock, dev_mode=dev_mode, credentials=credentials, region=region)
    try:
        client.delete_certificate(CertificateArn=cert_arn)
        return True
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code")
        if code == "ResourceNotFoundException":
            return True
        logger.warning("ACM DeleteCertificate failed for %s (code=%s), will retry", cert_arn, code, exc_info=True)
        return False
    except Exception:
        logger.warning("ACM DeleteCertificate failed for %s, will retry", cert_arn, exc_info=True)
        return False
