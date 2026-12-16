"""Keyless infrastructures in the evidence pack's live trust diff, the exit export's revocation steps
and nuke's trust clean-up: the binding is the token subject (infra:<id>), not the ExternalId."""
import base64
import json
import os
from types import SimpleNamespace

import pytest
from api.cloud_providers.aws.iam_policy import live_diff
from api.services import exit_export, nuke_deployment_role, oidc_issuer
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from shared.crypto.github_token import seal

HOST = "launchpad1.aklamaash.me"
ACCOUNT = "123456789012"
PROVIDER = f"arn:aws:iam::{ACCOUNT}:oidc-provider/{HOST}"
PLATFORM = "arn:aws:iam::210987654321:user/launchpad-platform"
A, B = "0b0c6a3e-5d7f-4a0e-9e3c-1f2a3b4c5d6e", "11111111-2222-4333-8444-555555555555"


@pytest.fixture(autouse=True)
def issuer(monkeypatch):
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    from api.services.provider_onboarding import _credential_keys

    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    monkeypatch.setenv("LAUNCHPAD_OIDC_ISSUER", f"https://{HOST}")
    monkeypatch.setenv("LAUNCHPAD_OIDC_SIGNING_KEYS", seal(pem, _credential_keys(), aad=oidc_issuer.SIGNING_KEY_AAD))
    oidc_issuer._load_keys.cache_clear()
    yield
    oidc_issuer._load_keys.cache_clear()


def _infra(infra_id=A, mode="web_identity"):
    return SimpleNamespace(id=infra_id, code=ACCOUNT, provider_identity={"trust_mode": mode} if mode else None,
                           compute_type="ecs_fargate")


def _keyless(*subjects, condition=None):
    return {"Effect": "Allow", "Principal": {"Federated": PROVIDER}, "Action": "sts:AssumeRoleWithWebIdentity",
            "Condition": condition or {"StringEquals": {f"{HOST}:aud": "sts.amazonaws.com",
                                                        f"{HOST}:sub": [f"infra:{s}" for s in subjects]}}}


def _external(*ids):
    return {"Effect": "Allow", "Principal": {"AWS": PLATFORM}, "Action": "sts:AssumeRole",
            "Condition": {"StringEquals": {"sts:ExternalId": list(ids)}}}


class FakeIam:
    def __init__(self, *statements):
        self.doc = {"Version": "2012-10-17", "Statement": list(statements)}
        self.updated = None

    def get_role(self, RoleName):
        return {"Role": {"AssumeRolePolicyDocument": json.loads(json.dumps(self.doc))}}

    def update_assume_role_policy(self, RoleName, PolicyDocument):
        self.updated = json.loads(PolicyDocument)


# --- live diff -------------------------------------------------------------------------------

def test_exact_keyless_trust_is_identical_and_counts_sibling_subjects():
    diff = live_diff._diff_web_identity_trust(FakeIam(_keyless(B, A)), _infra())
    assert diff.available and diff.identical and diff.trust_mode == "web_identity"
    assert diff.principal_matches and diff.external_id_matches and diff.sibling_external_ids == 1
    assert diff.problems == [] and diff.extra_statements == []


def test_keyless_infra_on_a_mixed_role_does_not_count_launchpad_external_id_statement():
    diff = live_diff._diff_web_identity_trust(FakeIam(_external(B), _keyless(A)), _infra())
    assert diff.identical and diff.extra_statements == []


def test_aud_only_keyless_trust_is_drift_with_a_reason():
    loose = _keyless(condition={"StringEquals": {f"{HOST}:aud": "sts.amazonaws.com"}})
    diff = live_diff._diff_web_identity_trust(FakeIam(loose), _infra())
    assert not diff.identical
    assert any("sub is missing" in p for p in diff.problems)


def test_foreign_statement_on_a_keyless_role_is_drift():
    foreign = {"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::999999999999:root"}, "Action": "sts:AssumeRole"}
    diff = live_diff._diff_web_identity_trust(FakeIam(_keyless(A), foreign), _infra())
    assert not diff.identical and len(diff.extra_statements) == 1


def test_external_id_infra_on_a_mixed_role_ignores_launchpad_keyless_statement():
    diff = live_diff._diff_trust_policy(FakeIam(_external(B), _keyless(A)), _infra(B, mode=None), PLATFORM)
    assert diff.identical and diff.extra_statements == []


def test_diff_dispatches_on_the_infrastructure_trust_mode(monkeypatch):
    monkeypatch.setattr(live_diff, "_diff_managed_policy", lambda iam, infra: SimpleNamespace(to_dict=dict))
    report = live_diff.diff_live_policy(FakeIam(_keyless(A)), _infra(), platform_principal_arn=None)
    assert report.trust_policy.trust_mode == "web_identity" and report.trust_policy.identical
    assert report.trust_policy.to_dict()["trust_mode"] == "web_identity"


# --- exit export and evidence pack -----------------------------------------------------------

def test_keyless_revocation_names_the_subject_and_provider_not_an_external_id(monkeypatch):
    monkeypatch.setattr(exit_export, "_account_role_arns",
                        lambda infra: {"policy_name": "LaunchpadDeploymentPolicy", "role_arn": "arn:role"})
    text = exit_export._render_revocation(_infra())
    assert f"infra:{A}" in text and PROVIDER in text and "delete-open-id-connect-provider" in text
    assert "ExternalId" not in text and "holds no AWS keys" in text


def test_evidence_pack_expects_the_keyless_trust_document():
    from api.services.evidence_pack import _expected_trust_policy_document

    (statement,) = _expected_trust_policy_document(_infra())["Statement"]
    assert statement == _keyless(A)


# --- nuke --------------------------------------------------------------------------------------

def _remove(iam, infra):
    ctx = SimpleNamespace(boto_client=lambda name: iam)
    return nuke_deployment_role._remove_external_id_from_trust(ctx, infra, str(infra.id))


def test_nuke_removes_only_this_infrastructures_subject():
    iam = FakeIam(_external(B), _keyless(A, B))
    assert _remove(iam, _infra(A)) == {"trust_updated": True}
    external, keyless = iam.updated["Statement"]
    assert external["Condition"]["StringEquals"]["sts:ExternalId"] == [B]
    assert keyless["Condition"]["StringEquals"][f"{HOST}:sub"] == [f"infra:{B}"]


def test_nuke_drops_an_emptied_keyless_statement_when_others_remain():
    iam = FakeIam(_external(B), _keyless(A))
    _remove(iam, _infra(A))
    assert iam.updated["Statement"] == [_external(B)]


def test_nuke_leaves_an_unrelated_role_alone():
    iam = FakeIam(_keyless(B))
    assert _remove(iam, _infra(A))["trust_updated"] is False
    assert iam.updated is None


# --- nuke: the IAM OIDC provider after the last role is gone -------------------------------------

class ProviderIam:
    def __init__(self, provider_tags=None, roles=()):
        self.provider_tags = provider_tags
        self.roles = list(roles)
        self.deleted = []

    def get_open_id_connect_provider(self, OpenIDConnectProviderArn):
        from botocore.exceptions import ClientError

        assert OpenIDConnectProviderArn == PROVIDER
        if self.provider_tags is None:
            raise ClientError({"Error": {"Code": "NoSuchEntity"}}, "GetOpenIDConnectProvider")
        return {"Tags": [{"Key": k, "Value": v} for k, v in self.provider_tags.items()]}

    def get_paginator(self, name):
        assert name == "list_roles"
        return SimpleNamespace(paginate=lambda: [{"Roles": self.roles}])

    def delete_open_id_connect_provider(self, OpenIDConnectProviderArn):
        self.deleted.append(OpenIDConnectProviderArn)


SCRIPT_TAG = {"launchpad:managed-by": "create_aws_role.sh"}


def test_nuke_deletes_the_script_created_provider_nothing_trusts():
    iam = ProviderIam(SCRIPT_TAG, roles=[{"RoleName": "other", "AssumeRolePolicyDocument": {"Statement": []}}])
    assert nuke_deployment_role._delete_unused_oidc_provider(iam, _infra()) == {"oidc_provider": "deleted"}
    assert iam.deleted == [PROVIDER]


def test_nuke_keeps_a_provider_another_role_still_trusts():
    iam = ProviderIam(SCRIPT_TAG, roles=[{"RoleName": "team-ci", "AssumeRolePolicyDocument": {
        "Statement": [{"Principal": {"Federated": PROVIDER}}]}}])
    result = nuke_deployment_role._delete_unused_oidc_provider(iam, _infra())
    assert result["oidc_provider"] == "kept" and "team-ci" in result["oidc_provider_reason"]
    assert iam.deleted == []


def test_nuke_never_deletes_a_provider_the_script_did_not_create():
    iam = ProviderIam({"owner": "platform-team"})
    assert nuke_deployment_role._delete_unused_oidc_provider(iam, _infra())["oidc_provider"] == "kept"
    assert iam.deleted == []


def test_nuke_with_no_provider_or_no_issuer_does_nothing(monkeypatch):
    assert nuke_deployment_role._delete_unused_oidc_provider(ProviderIam(None), _infra()) == {"oidc_provider": "absent"}
    monkeypatch.delenv("LAUNCHPAD_OIDC_ISSUER")
    assert nuke_deployment_role._delete_unused_oidc_provider(ProviderIam(SCRIPT_TAG), _infra()) == {}
