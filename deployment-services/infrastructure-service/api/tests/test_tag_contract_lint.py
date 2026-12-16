"""Tag-contract lint: everything Launchpad creates in a customer account carries the infra and managed
tags (shared/tag_contract.py), so the teardown sweeper finds it even when Terraform state is lost.
See api/cloud_providers/tag_lint.py and docs/TEARDOWN.md."""
import ast
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from api.cloud_providers.registry import ADAPTERS
from api.cloud_providers.tag_lint import (
    carries_contract,
    classification,
    load_types,
    module_resources,
)
from shared.tag_contract import required_keys

DEPLOYMENT_SERVICES = Path(__file__).resolve().parents[3]
SERVICE = Path(__file__).resolve().parents[2]

# Trees whose resources take tags from var.labels; AWS takes them from the provider's default_tags.
LABELS_FROM_VARIABLE = ("gcp", "azure")


def test_every_module_resource_type_is_classified():
    types = load_types()
    unknown = sorted({r[2] for r in module_resources() if classification(r[2], types) is None})
    assert not unknown, (
        f"unclassified Terraform resource types {unknown}: regenerate tag_contract_types.json "
        "(`python -m api.cloud_providers.tag_lint --write <providers-schema.json>`)"
    )


def test_taggable_gcp_and_azure_resources_carry_the_contract():
    types = load_types()
    missing = [
        f"{tree}/modules/{module}: {rtype}.{name}"
        for tree, module, rtype, name, body in module_resources()
        if tree in LABELS_FROM_VARIABLE and classification(rtype, types) == "taggable" and not carries_contract(body)
    ]
    assert not missing, f"set labels/tags = var.labels (or merge(var.labels, ...)) on: {missing}"


def _infra(provider_id):
    return SimpleNamespace(
        id=uuid.uuid4(), code="123456789012", region=ADAPTERS[provider_id].catalog.region_ids()[0],
        metadata={}, compute_type=ADAPTERS[provider_id].catalog.default_compute, cloud_provider=provider_id,
    )


def test_aws_layout_default_tags_carry_the_contract():
    infra = _infra("aws")
    tags = ADAPTERS["aws"].terraform_identity(infra)["aws_tags"]
    for key in required_keys("aws"):
        assert key in tags
    assert tags[required_keys("aws")[0]] == str(infra.id)


@pytest.mark.parametrize("tree", LABELS_FROM_VARIABLE)
def test_rendered_layout_roots_pass_the_contract_labels(tree):
    """The example roots are the layout renderer's output (test_terraform_layout keeps them in sync),
    so every module call there gets var.labels with the contract keys."""
    provider_id = tree
    roots = sorted((SERVICE / "infra" / tree / "examples").glob("*/main.tf"))
    assert roots
    for root in roots:
        text = root.read_text()
        for key in required_keys(provider_id):
            assert f'"{key}"' in text, f"{root.relative_to(SERVICE)} lacks the {key} label"


# SDK calls that create a taggable resource outside Terraform, and the keyword carrying its tags.
SDK_CREATE_TAG_KWARG = {
    "create_security_group": "TagSpecifications",
    "create_log_group": "tags",
    "request_certificate": "Tags",
    "create_table": "Tags",
    "create_distribution_with_tags": "DistributionConfigWithTags",
    "register_task_definition": "tags",
    "create_repository": "tags",
    "create_secret": "Tags",
    "create_role": "Tags",
    "create_project": "tags",
    "run_instances": "TagSpecifications",
}

# Call sites that are not direct SDK calls (Launchpad wrappers with their own signatures), or that
# would be listed here with the reason. S3 buckets have no tag-on-create: tag them right after.
SDK_CALL_ALLOWED = {
    ("infrastructure-service/api/services/custom_domain_service.py", "request_certificate"):
        "wrapper around custom_domain_cert.request_certificate, which tags",
}


def _sdk_create_calls():
    for path in sorted(DEPLOYMENT_SERVICES.rglob("*.py")):
        rel = path.relative_to(DEPLOYMENT_SERVICES).as_posix()
        if "/tests/" in rel or "/mock/" in rel or "/migrations/" in rel:
            continue
        try:
            tree = ast.parse(path.read_text())
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in SDK_CREATE_TAG_KWARG
            ):
                yield rel, node


def test_sdk_allowlist_has_no_stale_entries():
    seen = {(rel, node.func.attr) for rel, node in _sdk_create_calls()}
    assert set(SDK_CALL_ALLOWED) <= seen


def test_sdk_create_calls_pass_tags():
    untagged = []
    for rel, node in _sdk_create_calls():
        if (rel, node.func.attr) in SDK_CALL_ALLOWED:
            continue
        keywords = {k.arg for k in node.keywords}
        if SDK_CREATE_TAG_KWARG[node.func.attr] not in keywords and None not in keywords:
            untagged.append(f"{rel}:{node.lineno} {node.func.attr}")
    assert not untagged, (
        f"resource created without the tag contract: {untagged}. Pass tags_for(...) from "
        "shared/tag_contract.py, or list the call site in SDK_CALL_ALLOWED with the reason."
    )
