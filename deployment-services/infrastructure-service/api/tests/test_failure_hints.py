"""shared/errors/failure_hints: realistic AWS error text (as Terraform and boto3 print it,
after provisioning redaction) maps to the right plain-language reason and next step, and
the rule files stay well-formed and provider-keyed."""
import json

import pytest
from api.services.log_redaction import redact_provisioning_text
from shared.errors.failure_hints import (
    DEFAULT_STAGES,
    HINTS_DIR,
    STAGES,
    _rules,
    explain_failure,
)


def _tf(code_and_message: str, op: str = "creating EC2 VPC: operation error EC2: CreateVpc") -> str:
    return (
        "╷\n"
        f"│ Error: {op}, https response error StatusCode: 400, RequestID: x, api error {code_and_message}\n"
        "╵\n"
    )


PROVISION_CASES = [
    (_tf("UnauthorizedOperation: User: arn:aws:sts::123456789012:assumed-role/R/s is not authorized to perform: "
         "ec2:CreateVpc with an explicit deny in a service control policy"), "scp_denied"),
    (_tf("AccessDenied: User is not authorized because no service control policy allows the ec2:CreateVpc action"),
     "scp_denied"),
    (_tf("VpcLimitExceeded: The maximum number of VPCs has been reached."), "vpc_limit"),
    (_tf("AddressLimitExceeded: The maximum number of addresses has been reached.",
         "creating EC2 EIP: operation error EC2: AllocateAddress"), "eip_limit"),
    (_tf("NatGatewayLimitExceeded: Performing this operation would exceed the limit of 5 NAT gateways"), "nat_limit"),
    (_tf("AccessDenied: Your account must be verified before you can add new CloudFront resources. To verify your "
         "account, please contact AWS Support", "creating CloudFront Distribution: operation error CloudFront: "
         "CreateDistributionWithTags"), "cloudfront_account_unverified"),
    (_tf("InvalidRequestException: You can't create this secret because a secret with this name is already "
         "scheduled for deletion."), "secret_pending_deletion"),
    (_tf("EntityAlreadyExists: Role with name infra-1-ecs-task-exec-role already exists.",
         "creating IAM Role: operation error IAM: CreateRole"), "already_exists"),
    (_tf("UnauthorizedOperation: You are not authorized to perform this operation."), "access_denied"),
    ("An error occurred (AccessDenied) when calling the AssumeRole operation", "assume_role_failed"),
    ("An error occurred (OptInRequired) when calling the DescribeVpcs operation", "region_not_enabled"),
    (_tf("RequestLimitExceeded: Request limit exceeded."), "throttled"),
    ("Error: waiting for ACM Certificate (arn) to be issued: certificate status PENDING_VALIDATION",
     "certificate_pending"),
]


@pytest.mark.parametrize("raw,code", PROVISION_CASES)
def test_provisioning_errors_survive_redaction_and_map(raw, code):
    stored = redact_provisioning_text(raw).text
    hint = explain_failure(stored, "aws", "provision")
    assert hint is not None, stored
    assert hint["code"] == code
    assert hint["reason"] and hint["next_step"]


@pytest.mark.parametrize("raw,code", [
    (("An error occurred (AccountLimitExceededException) when calling the StartBuild operation: "
      "Cannot have more than 0 builds in queue for the account"), "codebuild_concurrency"),
    ("toomanyrequests: You have reached your pull rate limit.", "docker_hub_rate_limit"),
    ("GitHub API returned status 404", "source_fetch_failed"),
    (("No supported language found in the repository for a build without a Dockerfile. Add a Dockerfile, or add "
      "one of: package.json."), "buildpacks_no_language"),
    ("ERROR: No buildpack groups passed detection.\nERROR: failed to detect: buildpack(s) failed with err",
     "buildpacks_no_language"),
    (("Dockerfile was not found in the build context. Builds without a Dockerfile (buildpacks) are not available "
      "on this target yet."), "buildpacks_unavailable"),
    ("Docker Hub rate limit exceeded while pulling the buildpacks builder image.",
     "buildpacks_docker_hub_rate_limit"),
])
def test_build_errors(raw, code):
    assert explain_failure(raw, "aws", "build")["code"] == code


@pytest.mark.parametrize("raw,code", [
    ("Deployment failed: ECS deployment circuit breaker triggered. Check CloudWatch logs", "app_unhealthy"),
    ("Service did not become stable within 600 seconds", "app_unhealthy"),
    ("CannotPullContainerError: pull image manifest has been retried 5 time(s)", "image_pull_failed"),
])
def test_deploy_errors(raw, code):
    assert explain_failure(raw, "aws", "deploy")["code"] == code


def test_stage_none_matches_any_stage():
    assert explain_failure("Cannot have more than 1 active builds for the account", "aws")["code"] == "codebuild_concurrency"


def test_build_only_rule_does_not_fire_for_provisioning():
    assert explain_failure("toomanyrequests", "aws", "provision") is None


def test_launchpad_messages_that_already_explain_themselves_get_no_hint():
    quota = ("Your AWS account's CodeBuild concurrent-build limit is reached (new accounts can start at 0 or 1). "
             "Wait for running builds to finish, or request a higher \"Concurrently running builds\" quota.")
    assert explain_failure(quota, "aws", "build") is None


def test_unknown_or_empty_errors_get_no_hint():
    assert explain_failure("something odd happened", "aws", "provision") is None
    assert explain_failure("", "aws", "provision") is None
    assert explain_failure(None, "aws", "provision") is None


def test_provider_without_a_rule_file_still_gets_the_common_rules():
    assert explain_failure("did not become stable within 60 seconds", "gcp", "deploy")["code"] == "app_unhealthy"
    assert explain_failure("explicit deny in a service control policy", "gcp", "provision") is None
    assert explain_failure("did not become stable", "../aws", "deploy")["code"] == "app_unhealthy"


def test_rule_files_are_well_formed():
    codes = set()
    for path in sorted(HINTS_DIR.glob("*.json")):
        for rule in json.loads(path.read_text())["rules"]:
            assert set(rule) <= {"code", "match", "stages", "reason", "next_step", "steps", "snippet", "action"}, path
            assert set(rule.get("stages", DEFAULT_STAGES)) <= set(STAGES), rule["code"]
            assert rule["reason"].endswith(".") and rule["next_step"].endswith("."), rule["code"]
            assert rule["steps"] and all(step.strip().endswith(".") for step in rule["steps"]), (
                f"{rule['code']} has no fix steps"
            )
            assert all(len(step) <= 400 for step in rule["steps"]), rule["code"]
            snippet = rule.get("snippet")
            assert snippet is None or set(snippet) == {"title", "language", "code"}, rule["code"]
            action = rule.get("action")
            assert action is None or (
                set(action) == {"label", "field"}
                and action["field"] in {"install_command", "build_command", "start_command"}
            ), rule["code"]
            assert rule["code"] not in codes, f"duplicate code {rule['code']}"
            codes.add(rule["code"])
    assert len(_rules("aws")) > len(_rules("gcp"))


@pytest.mark.parametrize("message,code", [
    ("BYO_DISABLED", "byo_disabled"),
    ("BYO_TLS_FAILED", "byo_tls_ca"),
    ("BYO_TLS_NAME_MISMATCH", "byo_tls_name"),
    ("BYO_UNREACHABLE", "byo_timeout"),
    ("BYO_CONNECTION_REFUSED", "byo_refused"),
    ("BYO_CONNECTION_RESET", "byo_reset"),
    ("BYO_TOKEN_REJECTED", "byo_token_rejected"),
    ("BYO_FORBIDDEN", "byo_forbidden"),
    ("BYO_NO_TOKEN", "byo_no_token"),
    ("BYO_NO_IDENTITY", "byo_no_token"),
    ("BYO_CREDENTIAL_UNREADABLE", "byo_unreadable_credential"),
    ("BYO_NO_REGISTRY", "byo_no_registry"),
])
def test_every_fixed_byo_connection_message_names_its_cause(message, code):
    """A customer whose cluster is unreachable sees which layer failed (DNS, TLS name, CA, firewall,
    authentication, RBAC) and what to do, from the fixed message infrastructure-service stores."""
    from api.services import provisioning_messages as msg

    assert explain_failure(getattr(msg, message), "byo", "provision")["code"] == code


@pytest.mark.parametrize("text,code", [
    ("server host does not resolve", "byo_dns"),
    ("server resolves to a private or loopback address Launchpad cannot reach", "byo_private_address"),
    ("server resolves to a link-local, metadata or reserved address", "byo_private_address"),
    ("server must use https://", "byo_server_shape"),
])
def test_refused_addresses_are_told_apart(text, code):
    from api.services import provisioning_messages as msg

    assert explain_failure(msg.byo_unsafe_server(text), "byo", "provision")["code"] == code
    assert explain_failure(msg.byo_missing_grants("lp", ["list secrets"]), "byo", "provision")["code"] == "byo_missing_grants"


def test_byo_build_apparmor_hint_names_the_node_profile_and_the_baseline_limit():
    from shared.errors.failure_hints import explain_failure

    error = ("Image build failed: could not connect to unix:///run/user/1000/buildkit/buildkitd.sock after 10 trials\n"
             "========== log ==========\n[rootlesskit:child ] error: failed to share mount point: /: permission denied\n"
             "[rootlesskit:parent] error: child exited: exit status 1")
    hint = explain_failure(error, "byo")
    assert hint["code"] == "byo_build_apparmor"
    assert "AppArmor" in hint["reason"] and "baseline" in hint["reason"]
    assert "node pool" in hint["next_step"]
    assert explain_failure("Image build failed: COPY failed: file not found", "byo") is None \
        or explain_failure("Image build failed: COPY failed: file not found", "byo")["code"] != "byo_build_apparmor"
