from api.cloud_providers.adapters.base import (
    CloudProviderAdapter,
    OnboardingRejected,
    demo_vm_host_lines,
)
from django.conf import settings
from shared.cloud_catalog import is_vm
from shared.enums.orchestrator import ComputeType

# Recorded environment fields that are ids, not ARNs, and the teardown-catalog kind that prices them.
RECORDED_KINDS = {
    "ecr_repository_url": "ecr:repository", "build_project": "codebuild:project",
    "build_source_bucket": "s3:bucket", "build_log_group": "logs:log-group",
    "cdn_distribution_id": "cloudfront:distribution", "vpc_id": "ec2:vpc",
}


class AwsAdapter(CloudProviderAdapter):
    provider_id = "aws"
    provisions_environment = True
    uses_platform_edge = True
    in_account_build_min_policy_version = 11
    app_cdn_computes = (ComputeType.ECS_FARGATE,)
    app_cdn_min_policy_version = 14
    cdn_certificate_region = "us-east-1"
    database_computes = (ComputeType.ECS_FARGATE, ComputeType.EC2)

    def provisions_for_real(self, compute_type) -> bool:
        return True

    def uses_platform_edge_for(self, compute_type) -> bool:
        return compute_type != ComputeType.EC2 and super().uses_platform_edge_for(compute_type)

    def terraform_scope(self, infra) -> str:
        return self.normalize_code(infra.code)

    def teardown(self, infra):
        from api.cloud_providers.teardown import LegacyNukeTeardown

        return LegacyNukeTeardown(self.recorded_teardown_resources)

    def recorded_teardown_resources(self, infra) -> list:
        """What Launchpad recorded for the environment, priced from the teardown catalog (the table the
        sweep, verify and verify_cleanup.sh share) so the dry run shows what each row costs instead of
        'cost unknown'. The NAT gateway and public IPs are not recorded per id; the plan's estimate
        carries them."""
        from dataclasses import replace

        from api.cloud_providers.aws.teardown import catalog

        priced = []
        for resource in self.demo_teardown_resources(infra):
            if resource.owner != "terraform":
                priced.append(resource)
                continue
            field = resource.kind.split(":", 1)[-1]
            if resource.id.startswith("arn:"):
                entry = catalog.describe(resource.id)
            else:
                entry = catalog.by_kind(RECORDED_KINDS.get(field, ""))
            if entry is None or entry.kind == "unknown":
                priced.append(resource)
                continue
            priced.append(replace(resource, billable=entry.billable,
                                  usd_per_day=entry.usd_per_day if entry.billable else 0.0))
        return priced

    def terraform_identity(self, infra) -> dict:
        from shared.tag_contract import tags_for

        account = self.terraform_scope(infra)
        metadata = infra.metadata if isinstance(infra.metadata, dict) else {}
        region = infra.region or metadata.get("aws_region")
        if region not in self.catalog.region_ids():
            raise ValueError("AWS provisioning needs a supported region")
        return {
            "region": region,
            "state_bucket": f"launchpad-tf-state-{account}-{region}",
            "state_table": f"launchpad-tf-locks-{account}-{region}",
            "aws_tags": {"ManagedBy": "launchpad", "InfraID": str(infra.id), **tags_for(self.provider_id, infra.id)},
        }

    def provisioning_credentials(self, infra) -> dict:
        from api.cloud_providers.aws.authenticate import authenticate_infrastructure

        credentials = authenticate_infrastructure(infra)
        return {
            "AWS_ACCESS_KEY_ID": credentials["aws_access_key_id"],
            "AWS_SECRET_ACCESS_KEY": credentials["aws_secret_access_key"],
            "AWS_SESSION_TOKEN": credentials["aws_session_token"],
            "AWS_DEFAULT_REGION": self.terraform_identity(infra)["region"],
            "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_SHARED_CREDENTIALS_FILE": "/dev/null",
            "AWS_CONFIG_FILE": "/dev/null",
        }

    def ensure_state_backend(self, infra, credentials) -> None:
        from api.services.terraform_worker import TerraformWorker

        TerraformWorker._ensure_backend_with_iam_retry(
            {
                "aws_access_key_id": credentials["AWS_ACCESS_KEY_ID"],
                "aws_secret_access_key": credentials["AWS_SECRET_ACCESS_KEY"],
                "aws_session_token": credentials["AWS_SESSION_TOKEN"],
            },
            credentials["AWS_DEFAULT_REGION"], self.terraform_scope(infra),
        )

    def databases_enabled(self, compute_type):
        if compute_type == ComputeType.EC2:
            return bool(settings.EC2_DATABASES_ENABLED or getattr(settings, "DEMO_MODE", False))
        return compute_type in self.database_computes

    def database_refusal(self, infra, engine):
        if infra.compute_type == ComputeType.EC2 and self.databases_enabled(ComputeType.EC2) is False:
            return "Managed databases on EC2 (Docker host) are not enabled on this deployment yet."
        if not self.databases_enabled(infra.compute_type):
            return (
                f"Managed databases are only available on {' and '.join(self.database_computes)} "
                f"infrastructures. This infrastructure uses {infra.compute_type}."
            )
        return None

    def output_log_names(self, outputs) -> list:
        return sorted(outputs)

    def database_options(self, engine):
        from django.conf import settings

        if engine not in settings.DATABASE_ENGINE_VERSIONS:
            return None
        return settings.DATABASE_ENGINE_VERSIONS[engine], settings.DATABASE_INSTANCE_CLASSES[engine]

    def discovery_port(self):
        from api.cloud_providers.aws.discovery import AwsDiscoveryPort

        return AwsDiscoveryPort()

    def discovery_regions(self, infra) -> tuple:
        if infra.region:
            return (infra.region,)
        if infra.is_mock:
            from api.mock.aws_fixtures import resolve_region

            return (resolve_region(infra),)
        return ()

    # Discovery reads never go through authenticate_infrastructure: that path writes
    # is_cloud_authenticated and metadata.error on an STS failure, and a viewer opening the
    # inventory must not be able to flip the infrastructure to "not connected". A 15-minute
    # session (the shortest STS allows) is plenty for one bounded read.
    DISCOVERY_SESSION_SECONDS = 900

    def discovery_credentials(self, infra) -> dict:
        from api.cloud_providers.aws import trust

        response = trust.assume(infra, self.DISCOVERY_SESSION_SECONDS, session_name=f"launchpad-inventory-{infra.id}")
        creds = response["Credentials"]
        return {
            "AWS_ACCESS_KEY_ID": creds["AccessKeyId"],
            "AWS_SECRET_ACCESS_KEY": creds["SecretAccessKey"],
            "AWS_SESSION_TOKEN": creds["SessionToken"],
        }

    def action_port(self):
        from api.cloud_providers.aws.inventory_actions import AwsActionPort

        return AwsActionPort()

    def action_credentials(self, infra) -> dict:
        from api.cloud_providers.aws import trust

        response = trust.assume(infra, self.DISCOVERY_SESSION_SECONDS, session_name=f"launchpad-actions-{infra.id}")
        creds = response["Credentials"]
        return {
            "AWS_ACCESS_KEY_ID": creds["AccessKeyId"],
            "AWS_SECRET_ACCESS_KEY": creds["SecretAccessKey"],
            "AWS_SESSION_TOKEN": creds["SessionToken"],
        }

    def demo_authenticate(self, infra) -> None:
        from api.cloud_providers.aws.authenticate import authenticate_infrastructure

        authenticate_infrastructure(infra)

    def demo_region(self, infra):
        from api.mock.aws_fixtures import resolve_region

        return resolve_region(infra)

    def customer_dns(self, infra, *, credentials: dict, dev_mode: bool):
        from api.cloud_providers.aws.customer_dns import customer_dns

        return customer_dns(credentials=credentials, infra_is_mock=infra.is_mock, dev_mode=dev_mode)

    def demo_environment_outputs(self, infra, region, compute_type) -> dict:
        from api.mock.aws_fixtures import (
            synthesize_cdn_outputs,
            synthesize_environment_outputs,
        )

        outputs = synthesize_environment_outputs(infra, region, compute_type)
        if self.app_cdn_enabled(infra):
            outputs.update(synthesize_cdn_outputs(infra))
        return outputs

    def demo_provision_stages(self, infra, region, outputs, databases) -> list:
        if not is_vm(infra.compute_type):
            return []
        endpoint = outputs["alb_dns"]
        return [
            f"[MOCK] demo mode: simulating AWS in {region}; nothing is created in your account",
            f"[MOCK] creating VPC {outputs['vpc_id']} with a public subnet",
            f"[MOCK] launching EC2 instance {outputs['cluster_arn'].rsplit('/', 1)[-1]} (t3.small, Amazon Linux 2023)",
            "[MOCK] attaching the instance profile for ECR pulls and SSM",
            *demo_vm_host_lines(endpoint),
            f"[MOCK] endpoint {endpoint}",
            "[MOCK] environment ACTIVE",
        ]

    def demo_database_outputs(self, db, region, account_id) -> dict:
        from api.mock.aws_fixtures import synthesize_database_outputs

        return synthesize_database_outputs(db, region=region, account_id=account_id)

    def compute_enabled(self, compute_type) -> bool:
        from django.conf import settings

        if compute_type == ComputeType.EKS:
            return bool(settings.EKS_ENABLED)
        return super().compute_enabled(compute_type)

    def normalize_code(self, raw) -> str:
        from api.services.infrastructure import normalize_account_id

        if not raw:
            raise ValueError("AWS Account ID is required in the 'code' field for AWS infrastructure.")
        return normalize_account_id(raw)

    def resolve_region(self, region, metadata):
        if region is not None and region not in self.catalog.region_ids():
            raise ValueError(
                f"Invalid region for {self.label}. Must be one of: {', '.join(self.catalog.region_ids())}."
            )
        metadata_region = metadata.get("aws_region") if isinstance(metadata, dict) else None
        if region is None:
            return (metadata_region if isinstance(metadata_region, str) else None), metadata
        if metadata_region not in (None, region):
            raise ValueError("region and metadata.aws_region must match.")
        return region, {**(metadata if isinstance(metadata, dict) else {}), "aws_region": region}

    def check_platform_ready(self) -> None:
        from api.cloud_providers.aws import trust
        from api.common.envs.application import require_platform_aws_configured
        from shared.errors.exception import HttpError
        from shared.mode import PlatformAwsNotConfigured

        if trust.default_trust_mode() == trust.WEB_IDENTITY:
            return
        try:
            require_platform_aws_configured()
        except PlatformAwsNotConfigured as e:
            raise HttpError(str(e), status_code=503) from None

    def platform_principal(self):
        from api.cloud_providers.aws.platform_principal import platform_account_and_user
        from django.conf import settings

        if not settings.LAUNCHPAD_PLATFORM_PRINCIPAL_ARN:
            return None, None
        return platform_account_and_user()

    def default_trust_mode(self):
        from api.cloud_providers.aws import trust

        return trust.default_trust_mode()

    def trust_mode(self, infra) -> str:
        from api.cloud_providers.aws import trust

        return trust.trust_mode(infra)

    def trust_status(self, infra):
        from api.cloud_providers.aws import trust
        from api.services import oidc_issuer

        mode, default = trust.trust_mode(infra), trust.default_trust_mode()
        status = {"mode": mode, "default_mode": default}
        if trust.WEB_IDENTITY in (mode, default):
            try:
                issuer = oidc_issuer.issuer() if oidc_issuer.configured() else None
            except oidc_issuer.OidcIssuerError:
                issuer = None
            status.update(issuer=issuer, audience=trust.WEB_IDENTITY_AUDIENCE,
                          subject=trust.web_identity_subject(infra))
        return status

    def reported_trust_mode(self, data) -> str:
        from api.cloud_providers.aws import trust

        reported = str(data.get("trust_mode") or trust.EXTERNAL_ID).strip().lower()
        if reported not in trust.TRUST_MODES:
            raise OnboardingRejected(400, {"error": "trust_mode must be external_id or web_identity"})
        return reported

    def apply_policy_refresh(self, infra, data) -> None:
        """A refresh run reports the trust its script installed. Moving to web_identity is the keyless
        migration: Launchpad proves it can assume the role that way before it stops using ExternalId."""
        from api.cloud_providers.aws import trust

        reported, current = self.reported_trust_mode(data), trust.trust_mode(infra)
        if reported == current:
            return
        if reported == trust.EXTERNAL_ID and trust.default_trust_mode() != trust.EXTERNAL_ID:
            raise OnboardingRejected(409, {
                "error": "This infrastructure uses keyless trust. Copy the current Refresh command from the "
                         "dashboard; the command you ran is older and installed the AssumeRole trust instead.",
                "code": "trust_mode_mismatch",
            })
        if not trust.available(reported):
            raise OnboardingRejected(409, {"error": f"This Launchpad deployment cannot use {reported} trust.",
                                           "code": "trust_mode_unavailable"})
        if not infra.is_cloud_authenticated:
            raise OnboardingRejected(409, {"error": "Finish connecting this infrastructure before switching it.",
                                           "code": "not_onboarded"})
        if infra.exited_at is not None:
            raise OnboardingRejected(409, {"error": "This infrastructure has exited Launchpad; its trust is not changed.",
                                           "code": "infrastructure_exited"})
        self._switch_trust_mode(infra, reported)

    def brokers_session_credentials(self, infra) -> bool:
        from api.cloud_providers.aws import trust

        return trust.trust_mode(infra) == trust.WEB_IDENTITY

    def session_credentials(self, infra, *, purpose, duration_seconds, policy=None) -> dict:
        import json

        from api.cloud_providers.aws import trust

        session = f"launchpad-build-{infra.id}" if purpose == "build" else f"launchpad-{infra.id}"
        response = trust.assume(infra, duration_seconds, session_name=session,
                                policy=json.dumps(policy) if policy else None)
        creds = response["Credentials"]
        expiry = creds["Expiration"]
        return {
            "access_key_id": creds["AccessKeyId"],
            "secret_access_key": creds["SecretAccessKey"],
            "session_token": creds["SessionToken"],
            "expiration": expiry.isoformat() if hasattr(expiry, "isoformat") else str(expiry),
        }

    def _switch_trust_mode(self, infra, mode) -> None:
        from api.cloud_providers.aws import trust
        from api.cloud_providers.aws.authenticate import assume_role_credentials_only
        from api.models.infrastructure import Infrastructure
        from api.services.onboarding import publish_infrastructure_identity

        if not infra.is_mock:
            try:
                assume_role_credentials_only(infra, mode=mode)
            except Exception as e:
                raise OnboardingRejected(409, {
                    "error": "Launchpad could not assume the role with the new trust yet (IAM changes can take "
                             "a moment to propagate). Wait 30 seconds, then re-run the same command.",
                    "code": "trust_pending", "retry_after_seconds": 30, "detail": type(e).__name__,
                }) from None
        identity = trust.with_trust_mode(infra.provider_identity, mode)
        Infrastructure.objects.filter(id=infra.id).update(provider_identity=identity)
        infra.provider_identity = identity
        publish_infrastructure_identity(infra)

    def exit_export_files(self, infra, environment, inventory) -> dict:
        from api.services.exit_export import aws_exit_files

        return aws_exit_files(infra, environment, inventory)

    def evidence_pack_files(self, infra) -> dict:
        from api.services.evidence_pack import aws_evidence_files

        return aws_evidence_files(infra)

    def policy_module(self):
        from api.cloud_providers.aws import iam_policy

        return iam_policy

    def current_policy_version(self):
        return self.policy_module().version()

    def refuse_provisioning(self, infra):
        from api.views.aws_availability import aws_unavailable_response

        refused = aws_unavailable_response(infra)
        return OnboardingRejected.from_response(refused) if refused is not None else None

    def complete_onboarding(self, data, infra) -> dict:
        from api.models.infrastructure import Infrastructure
        from api.services.infrastructure import InfrastructureService
        from api.views.aws_availability import (
            aws_unavailable_response,
            mock_script_rejection,
        )

        if str(data.get("provider") or self.provider_id).lower() != self.provider_id:
            raise OnboardingRejected(400, {"error": "provider does not match this infrastructure"})

        mode = self.reported_trust_mode(data)
        refused = mock_script_rejection(data) or aws_unavailable_response(infra, mode=mode)
        if refused is not None:
            raise OnboardingRejected.from_response(refused)
        service = InfrastructureService()
        service.claim_and_authenticate(infra, mode)
        version = Infrastructure.parse_reported_policy_version(data.get("policy_version"))
        return {**service.finish_onboarding(infra, policy_version=version), "trust_mode": mode}
