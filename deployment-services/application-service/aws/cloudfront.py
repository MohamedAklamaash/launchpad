import hashlib
import logging

from botocore.exceptions import ClientError

from aws.alb import ORIGIN_VERIFY_HEADER

logger = logging.getLogger(__name__)

MANAGED_CACHING_DISABLED = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
MANAGED_ALL_VIEWER = "216adef6-5c7f-47e4-b989-5492eafa07d3"
_ORIGIN_ID = "alb"


class CnameInUse(RuntimeError):
    pass


def _caller_reference(hostname: str, infrastructure_id) -> str:
    return hashlib.sha256(f"{infrastructure_id}:{hostname}".encode()).hexdigest()[:32]


def _distribution_config(hostname, alb_dns, cert_arn, origin_verify, caller_reference) -> dict:
    return {
        "CallerReference": caller_reference,
        "Comment": f"{hostname} (Launchpad)",
        "Enabled": True,
        "Aliases": {"Quantity": 1, "Items": [hostname]},
        "Origins": {"Quantity": 1, "Items": [{
            "Id": _ORIGIN_ID,
            "DomainName": alb_dns,
            "CustomOriginConfig": {
                "HTTPPort": 80, "HTTPSPort": 443, "OriginProtocolPolicy": "http-only",
                "OriginSslProtocols": {"Quantity": 1, "Items": ["TLSv1.2"]},
                "OriginReadTimeout": 60, "OriginKeepaliveTimeout": 5,
            },
            "CustomHeaders": {"Quantity": 1, "Items": [
                {"HeaderName": ORIGIN_VERIFY_HEADER, "HeaderValue": origin_verify},
            ]},
        }]},
        "DefaultCacheBehavior": {
            "TargetOriginId": _ORIGIN_ID,
            "ViewerProtocolPolicy": "redirect-to-https",
            "AllowedMethods": {
                "Quantity": 7, "Items": ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"],
                "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]},
            },
            "Compress": True,
            "CachePolicyId": MANAGED_CACHING_DISABLED,
            "OriginRequestPolicyId": MANAGED_ALL_VIEWER,
        },
        "ViewerCertificate": {
            "ACMCertificateArn": cert_arn,
            "SSLSupportMethod": "sni-only",
            "MinimumProtocolVersion": "TLSv1.2_2021",
        },
        "PriceClass": "PriceClass_100",
        "HttpVersion": "http2and3",
        "IsIPV6Enabled": True,
    }


class CloudFrontClient:
    def __init__(self, session):
        self.client = session.client("cloudfront")

    def create_domain_distribution(self, *, hostname, alb_dns, cert_arn, origin_verify, infrastructure_id,
                                   tags: dict) -> tuple[str, str]:
        config = _distribution_config(
            hostname, alb_dns, cert_arn, origin_verify, _caller_reference(hostname, infrastructure_id),
        )
        try:
            response = self.client.create_distribution_with_tags(DistributionConfigWithTags={
                "DistributionConfig": config,
                "Tags": {"Items": [{"Key": k, "Value": v} for k, v in tags.items()]},
            })
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "CNAMEAlreadyExists":
                raise CnameInUse(
                    f"{hostname} is already an alternate domain name on another CloudFront "
                    "distribution (in some AWS account). Remove it there, then verify again."
                ) from e
            raise
        distribution = response["Distribution"]
        return distribution["Id"], distribution["DomainName"]

    def teardown(self, distribution_id: str) -> bool:
        try:
            current = self.client.get_distribution_config(Id=distribution_id)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "NoSuchDistribution":
                return True
            raise
        config, etag = current["DistributionConfig"], current["ETag"]
        if config.get("Enabled"):
            config["Enabled"] = False
            self.client.update_distribution(Id=distribution_id, IfMatch=etag, DistributionConfig=config)
            logger.info("disabled CloudFront distribution %s; deleting once deployed", distribution_id)
            return False
        status = self.client.get_distribution(Id=distribution_id)["Distribution"]["Status"]
        if status != "Deployed":
            return False
        try:
            self.client.delete_distribution(Id=distribution_id, IfMatch=etag)
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code")
            if code == "NoSuchDistribution":
                return True
            if code in ("DistributionNotDisabled", "PreconditionFailed", "InvalidIfMatchVersion"):
                return False
            raise
        return True
