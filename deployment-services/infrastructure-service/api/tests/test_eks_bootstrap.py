from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from api.services import eks_bootstrap as eb
from kubernetes.client.rest import ApiException


def _conflict():
    return ApiException(status=409, reason="Conflict")


def _not_found():
    return ApiException(status=404, reason="Not Found")


def test_get_or_create_tolerates_conflict():
    lines = []
    eb._get_or_create(MagicMock(side_effect=_conflict()), "Namespace/x", lines)
    assert lines == ["[k8s] Namespace/x already exists"]


def test_get_or_create_raises_other_errors():
    with pytest.raises(ApiException):
        eb._get_or_create(MagicMock(side_effect=ApiException(status=500)), "Namespace/x", [])


def test_enable_network_policy_creates_missing_config_map(monkeypatch):
    core = MagicMock()
    core.read_namespaced_config_map.side_effect = _not_found()
    monkeypatch.setattr(eb.k8s, "CoreV1Api", lambda api: core)

    lines = []
    eb._enable_network_policy_enforcement(object(), lines)

    core.create_namespaced_config_map.assert_called_once()
    namespace, config_map = core.create_namespaced_config_map.call_args.args
    assert namespace == "kube-system"
    assert config_map.data == {"enable-network-policy-controller": "true"}


def test_enable_network_policy_is_idempotent_when_already_enabled(monkeypatch):
    core = MagicMock()
    core.read_namespaced_config_map.return_value = SimpleNamespace(
        data={"enable-network-policy-controller": "true"}
    )
    monkeypatch.setattr(eb.k8s, "CoreV1Api", lambda api: core)

    eb._enable_network_policy_enforcement(object(), [])

    core.patch_namespaced_config_map.assert_not_called()
    core.create_namespaced_config_map.assert_not_called()


def _rbac_and_admission(monkeypatch):
    rbac, admission = MagicMock(), MagicMock()
    monkeypatch.setattr(eb.k8s, "RbacAuthorizationV1Api", lambda api: rbac)
    monkeypatch.setattr(eb.k8s, "AdmissionregistrationV1Api", lambda api: admission)
    return rbac, admission


def test_ensure_namespace_creator_rbac_grants_only_the_deployers_cluster_scoped_needs(monkeypatch):
    rbac, _ = _rbac_and_admission(monkeypatch)

    eb._ensure_namespace_creator_rbac(object(), [])

    (cluster_role,) = rbac.create_cluster_role.call_args.args
    assert cluster_role.metadata.name == eb.NAMESPACE_CREATOR_CLUSTER_ROLE
    grants = {(tuple(r.api_groups), tuple(r.resources)): set(r.verbs) for r in cluster_role.rules}
    assert grants == {
        (("",), ("namespaces",)): {"get", "create", "delete"},
        (("",), ("resourcequotas", "limitranges")): {"get", "create"},
    }


def test_ensure_namespace_creator_rbac_binds_the_deployer_group(monkeypatch):
    rbac, _ = _rbac_and_admission(monkeypatch)

    eb._ensure_namespace_creator_rbac(object(), [])

    (binding,) = rbac.create_cluster_role_binding.call_args.args
    assert binding.metadata.name == eb.NAMESPACE_CREATOR_CLUSTER_ROLE
    assert binding.role_ref.kind == "ClusterRole"
    assert binding.role_ref.name == eb.NAMESPACE_CREATOR_CLUSTER_ROLE
    (subject,) = binding.subjects
    assert subject.kind == "Group"
    assert subject.name == eb.DEPLOYER_GROUP


def test_admission_guard_confines_every_granted_resource_to_app_namespaces(monkeypatch):
    rbac, admission = _rbac_and_admission(monkeypatch)

    eb._ensure_namespace_creator_rbac(object(), [])

    (policy,) = admission.create_validating_admission_policy.call_args.args
    (cluster_role,) = rbac.create_cluster_role.call_args.args
    granted = {res for rule in cluster_role.rules for res in rule.resources}
    (rule,) = policy.spec.match_constraints.resource_rules
    assert set(rule.resources) == granted
    assert set(rule.operations) == {"CREATE", "UPDATE", "DELETE"}
    assert policy.spec.failure_policy == "Fail"
    (condition,) = policy.spec.match_conditions
    assert eb.DEPLOYER_GROUP in condition.expression
    (validation,) = policy.spec.validations
    assert "startsWith('app-')" in validation.expression
    (binding,) = admission.create_validating_admission_policy_binding.call_args.args
    assert binding.spec.policy_name == policy.metadata.name
    assert binding.spec.validation_actions == ["Deny"]


def test_ensure_namespace_creator_rbac_replaces_existing_rules_on_rerun(monkeypatch):
    rbac, admission = _rbac_and_admission(monkeypatch)
    rbac.create_cluster_role.side_effect = _conflict()
    rbac.create_cluster_role_binding.side_effect = _conflict()
    admission.create_validating_admission_policy.side_effect = _conflict()
    admission.create_validating_admission_policy_binding.side_effect = _conflict()

    lines = []
    eb._ensure_namespace_creator_rbac(object(), lines)

    rbac.replace_cluster_role.assert_called_once()
    admission.replace_validating_admission_policy.assert_called_once()
    admission.replace_validating_admission_policy_binding.assert_called_once()
    assert lines == [
        f"[k8s] replaced ValidatingAdmissionPolicy/{eb.DEPLOYER_NAMESPACE_GUARD}",
        f"[k8s] replaced ValidatingAdmissionPolicyBinding/{eb.DEPLOYER_NAMESPACE_GUARD}",
        f"[k8s] replaced ClusterRole/{eb.NAMESPACE_CREATOR_CLUSTER_ROLE}",
        f"[k8s] ClusterRoleBinding/{eb.NAMESPACE_CREATOR_CLUSTER_ROLE} already exists",
    ]


def test_ensure_bootstrap_ingress_is_rerun_safe(monkeypatch):
    core = MagicMock()
    core.create_namespace.side_effect = _conflict()
    networking = MagicMock()
    networking.create_namespaced_ingress.side_effect = _conflict()
    monkeypatch.setattr(eb.k8s, "CoreV1Api", lambda api: core)
    monkeypatch.setattr(eb.k8s, "NetworkingV1Api", lambda api: networking)

    lines = []
    eb._ensure_bootstrap_ingress(object(), lines)
    assert all("already exists" in line for line in lines)


def test_ensure_bootstrap_ingress_never_creates_an_empty_backend_service(monkeypatch):
    core = MagicMock()
    networking = MagicMock()
    monkeypatch.setattr(eb.k8s, "CoreV1Api", lambda api: core)
    monkeypatch.setattr(eb.k8s, "NetworkingV1Api", lambda api: networking)

    eb._ensure_bootstrap_ingress(object(), [])

    core.create_namespaced_service.assert_not_called()


def test_ensure_bootstrap_ingress_declares_a_fixed_404_default_action(monkeypatch):
    core = MagicMock()
    networking = MagicMock()
    monkeypatch.setattr(eb.k8s, "CoreV1Api", lambda api: core)
    monkeypatch.setattr(eb.k8s, "NetworkingV1Api", lambda api: networking)

    eb._ensure_bootstrap_ingress(object(), [])

    _namespace, ingress = networking.create_namespaced_ingress.call_args.args
    action_annotation = ingress.metadata.annotations[
        f"alb.ingress.kubernetes.io/actions.{eb.DEFAULT_BACKEND_SERVICE}"
    ]
    assert '"type":"fixed-response"' in action_annotation
    assert '"statusCode":"404"' in action_annotation
    backend_port = ingress.spec.default_backend.service.port
    assert backend_port.name == "use-annotation"
    assert backend_port.number is None


def test_ensure_bootstrap_ingress_declares_only_http_80_at_creation(monkeypatch):
    core = MagicMock()
    networking = MagicMock()
    monkeypatch.setattr(eb.k8s, "CoreV1Api", lambda api: core)
    monkeypatch.setattr(eb.k8s, "NetworkingV1Api", lambda api: networking)

    eb._ensure_bootstrap_ingress(object(), [])

    _namespace, ingress = networking.create_namespaced_ingress.call_args.args
    assert ingress.metadata.annotations["alb.ingress.kubernetes.io/listen-ports"] == '[{"HTTP": 80}]'


def _ingress_with_hostname(hostname):
    entry = SimpleNamespace(hostname=hostname)
    load_balancer = SimpleNamespace(ingress=[entry] if hostname else [])
    return SimpleNamespace(status=SimpleNamespace(load_balancer=load_balancer))


def test_wait_for_alb_hostname_returns_hostname(monkeypatch):
    networking = MagicMock()
    networking.read_namespaced_ingress.side_effect = [
        _ingress_with_hostname(None),
        _ingress_with_hostname("k8s-abc.us-east-1.elb.amazonaws.com"),
    ]
    monkeypatch.setattr(eb.k8s, "NetworkingV1Api", lambda api: networking)
    monkeypatch.setattr(eb.time, "sleep", lambda *_: None)

    assert eb._wait_for_alb_hostname(object(), []) == "k8s-abc.us-east-1.elb.amazonaws.com"


def test_wait_for_alb_hostname_timeout_raises_distinct_marker(monkeypatch):
    networking = MagicMock()
    networking.read_namespaced_ingress.return_value = _ingress_with_hostname(None)
    monkeypatch.setattr(eb.k8s, "NetworkingV1Api", lambda api: networking)
    monkeypatch.setattr(eb.time, "sleep", lambda *_: None)
    clock = iter(range(0, 10_000, 100))
    monkeypatch.setattr(eb.time, "monotonic", lambda: next(clock))

    with pytest.raises(eb.EksBootstrapTimeout) as exc_info:
        eb._wait_for_alb_hostname(object(), [])

    assert eb.ALB_TIMEOUT_MARKER in str(exc_info.value)
    assert eb.ALB_TIMEOUT_MARKER in exc_info.value.logs
    from api.services.terraform_worker import TerraformWorker
    assert not TerraformWorker._is_transient_error(eb.ALB_TIMEOUT_MARKER)


def test_bootstrap_refuses_dev_or_mock(monkeypatch):
    monkeypatch.setattr(eb, "is_dev_mode", lambda mode: True)
    with pytest.raises(eb.EksBootstrapError, match="dev/mock"):
        eb.bootstrap_eks_environment(
            SimpleNamespace(id="x", is_mock=False),
            credentials={}, region="us-east-1", cluster_name="infra-x",
        )


def test_bootstrap_refuses_a_mock_infra_outside_dev_mode(monkeypatch):
    monkeypatch.setattr(eb, "is_dev_mode", lambda mode: False)
    with pytest.raises(eb.EksBootstrapError, match="dev/mock"):
        eb.bootstrap_eks_environment(
            SimpleNamespace(id="x", is_mock=True),
            credentials={}, region="us-east-1", cluster_name="infra-x",
        )


def test_ingress_group_name_uses_dns_label():
    infra = SimpleNamespace(id="11111111-2222-3333-4444-555555555555", dns_label="a1b2c3d4e5f6a7b8")
    assert eb._ingress_group_name(infra) == "launchpad-a1b2c3d4e5f6a7b8"


def test_ingress_group_name_falls_back_to_id_prefix_without_a_dns_label():
    infra = SimpleNamespace(id="11111111-2222-3333-4444-555555555555", dns_label=None)
    assert eb._ingress_group_name(infra) == "launchpad-11111111"


def test_ingress_group_name_never_uses_the_id_prefix_when_a_label_exists():
    infra = SimpleNamespace(id="11111111-2222-3333-4444-555555555555", dns_label="a1b2c3d4e5f6a7b8")
    group_name = eb._ingress_group_name(infra)
    assert str(infra.id)[:8] not in group_name


def test_bootstrap_ensures_ingress_class_with_the_dns_label_group_name(monkeypatch):
    infra = SimpleNamespace(id="11111111-2222-3333-4444-555555555555", dns_label="a1b2c3d4e5f6a7b8", is_mock=False)
    monkeypatch.setattr(eb, "is_dev_mode", lambda mode: False)

    session = MagicMock()
    session.client.return_value.describe_cluster.return_value = {
        "cluster": {"endpoint": "https://x", "certificateAuthority": {"data": "ca"}}
    }
    monkeypatch.setattr(eb, "_boto_session", lambda credentials, region: session)
    monkeypatch.setattr(eb, "mint_eks_token", lambda *a, **k: "token")

    api_cm = MagicMock()
    monkeypatch.setattr(eb, "k8s_api_client", lambda *a, **k: api_cm)
    api_cm.__enter__.return_value = object()
    api_cm.__exit__.return_value = False

    calls = {}

    def _fake_ensure_ingress_class(api, group_name, lines):
        calls["group_name"] = group_name

    monkeypatch.setattr(eb, "_ensure_ingress_class", _fake_ensure_ingress_class)
    monkeypatch.setattr(eb, "_enable_network_policy_enforcement", lambda api, lines: None)
    monkeypatch.setattr(eb, "_ensure_namespace_creator_rbac", lambda api, lines: None)
    monkeypatch.setattr(eb, "_ensure_bootstrap_ingress", lambda api, lines: None)
    monkeypatch.setattr(eb, "_wait_for_alb_hostname", lambda api, lines: "alb.example.com")

    eb.bootstrap_eks_environment(infra, credentials={}, region="us-east-1", cluster_name="infra-x")

    assert calls["group_name"] == "launchpad-a1b2c3d4e5f6a7b8"


def test_bootstrap_wires_up_the_namespace_creator_rbac(monkeypatch):
    infra = SimpleNamespace(id="x", dns_label="a1b2c3d4e5f6a7b8", is_mock=False)
    monkeypatch.setattr(eb, "is_dev_mode", lambda mode: False)

    session = MagicMock()
    session.client.return_value.describe_cluster.return_value = {
        "cluster": {"endpoint": "https://x", "certificateAuthority": {"data": "ca"}}
    }
    monkeypatch.setattr(eb, "_boto_session", lambda credentials, region: session)
    monkeypatch.setattr(eb, "mint_eks_token", lambda *a, **k: "token")

    api_cm = MagicMock()
    monkeypatch.setattr(eb, "k8s_api_client", lambda *a, **k: api_cm)
    api_cm.__enter__.return_value = object()
    api_cm.__exit__.return_value = False

    rbac_calls = []
    monkeypatch.setattr(eb, "_ensure_namespace_creator_rbac", lambda api, lines: rbac_calls.append(1))
    monkeypatch.setattr(eb, "_ensure_ingress_class", lambda api, group_name, lines: None)
    monkeypatch.setattr(eb, "_enable_network_policy_enforcement", lambda api, lines: None)
    monkeypatch.setattr(eb, "_ensure_bootstrap_ingress", lambda api, lines: None)
    monkeypatch.setattr(eb, "_wait_for_alb_hostname", lambda api, lines: "alb.example.com")

    eb.bootstrap_eks_environment(infra, credentials={}, region="us-east-1", cluster_name="infra-x")

    assert rbac_calls == [1]


def test_apply_eks_tls_refuses_mock_infra_outside_dev_mode():
    from api.services.platform_dns.route53_client import MockRealMismatch

    with pytest.raises(MockRealMismatch):
        eb.apply_eks_tls(
            SimpleNamespace(id="x"), credentials={}, region="us-east-1", cluster_name="c",
            cert_arn="arn:aws:acm:us-east-1:1:certificate/x", infra_is_mock=True, dev_mode=False,
        )


def test_apply_eks_tls_refuses_real_infra_inside_dev_mode():
    from api.services.platform_dns.route53_client import MockRealMismatch

    with pytest.raises(MockRealMismatch):
        eb.apply_eks_tls(
            SimpleNamespace(id="x"), credentials={}, region="us-east-1", cluster_name="c",
            cert_arn="arn:aws:acm:us-east-1:1:certificate/x", infra_is_mock=False, dev_mode=True,
        )


def test_apply_eks_tls_dev_mode_skips_k8s_and_returns_true(monkeypatch):
    session = MagicMock()
    monkeypatch.setattr(eb, "_boto_session", lambda credentials, region: session)

    result = eb.apply_eks_tls(
        SimpleNamespace(id="x"), credentials={}, region="us-east-1", cluster_name="c",
        cert_arn="arn:aws:acm:us-east-1:1:certificate/x", infra_is_mock=True, dev_mode=True,
    )

    assert result is True
    session.client.assert_not_called()


def test_apply_eks_tls_patches_the_cert_onto_the_class_and_443_onto_the_bootstrap_ingress(monkeypatch):
    infra = SimpleNamespace(id="x", is_mock=False)
    session = MagicMock()
    session.client.return_value.describe_cluster.return_value = {
        "cluster": {"endpoint": "https://x", "certificateAuthority": {"data": "ca"}}
    }
    monkeypatch.setattr(eb, "_boto_session", lambda credentials, region: session)
    monkeypatch.setattr(eb, "mint_eks_token", lambda *a, **k: "token")

    api_cm = MagicMock()
    monkeypatch.setattr(eb, "k8s_api_client", lambda *a, **k: api_cm)
    api_cm.__enter__.return_value = object()
    api_cm.__exit__.return_value = False

    manager = MagicMock()
    monkeypatch.setattr(eb.k8s, "CustomObjectsApi", lambda api: manager.custom)
    monkeypatch.setattr(eb.k8s, "NetworkingV1Api", lambda api: manager.networking)

    cert_arn = "arn:aws:acm:us-east-1:1:certificate/abc"
    result = eb.apply_eks_tls(
        infra, credentials={}, region="us-east-1", cluster_name="infra-x",
        cert_arn=cert_arn, infra_is_mock=False, dev_mode=False,
    )

    assert result is True
    manager.custom.patch_cluster_custom_object.assert_called_once_with(
        "eks.amazonaws.com", "v1", "ingressclassparams", eb.INGRESS_CLASS_NAME,
        {"spec": {"certificateARNs": [cert_arn]}},
    )
    manager.networking.patch_namespaced_ingress.assert_called_once_with(
        "bootstrap", eb.BOOTSTRAP_NAMESPACE,
        {"metadata": {"annotations": {
            "alb.ingress.kubernetes.io/listen-ports": '[{"HTTP": 80}, {"HTTPS": 443}]',
        }}},
    )
    call_order = [name for name, _args, _kwargs in manager.mock_calls]
    assert call_order.index("custom.patch_cluster_custom_object") < call_order.index(
        "networking.patch_namespaced_ingress"
    )


def test_replace_on_rerun_carries_the_live_resource_version(monkeypatch):
    rbac, admission = _rbac_and_admission(monkeypatch)
    rbac.create_cluster_role.side_effect = _conflict()
    admission.create_validating_admission_policy.side_effect = _conflict()
    admission.create_validating_admission_policy_binding.side_effect = _conflict()
    rbac.create_cluster_role_binding.side_effect = _conflict()
    admission.read_validating_admission_policy.return_value.metadata.resource_version = "101"
    admission.read_validating_admission_policy_binding.return_value.metadata.resource_version = "202"
    rbac.read_cluster_role.return_value.metadata.resource_version = "303"

    eb._ensure_namespace_creator_rbac(object(), [])

    (_, policy), _ = admission.replace_validating_admission_policy.call_args
    (_, binding), _ = admission.replace_validating_admission_policy_binding.call_args
    (_, role), _ = rbac.replace_cluster_role.call_args
    assert policy.metadata.resource_version == "101"
    assert binding.metadata.resource_version == "202"
    assert role.metadata.resource_version == "303"
