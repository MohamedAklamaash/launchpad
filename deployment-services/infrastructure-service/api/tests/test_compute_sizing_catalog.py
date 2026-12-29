"""Which compute kinds ask for a machine size is catalog data: VM kinds pick a machine type, every
other kind is sized by Launchpad. The frontend adapters mirror the machine types."""
import re
from pathlib import Path

import pytest
from shared.cloud_catalog import MACHINE, MANAGED, PROVIDERS, VM

ALL_COMPUTE = [(p, c) for p in PROVIDERS.values() for c in p.compute]


@pytest.mark.parametrize("provider,compute", ALL_COMPUTE, ids=lambda x: getattr(x, "id", x))
def test_only_vm_kinds_offer_machine_sizes(provider, compute):
    if compute.kind == VM:
        assert compute.sizing == MACHINE
        assert compute.machine_sizes, f"{compute.id} is a VM kind without machine types"
    else:
        assert compute.sizing == MANAGED
        assert not compute.machine_sizes


def test_capabilities_expose_sizing_and_machine_types():
    from api.cloud_providers.registry import provider_capabilities

    compute = {c["id"]: c for p in provider_capabilities() for c in p["compute"]}
    assert compute["ecs_fargate"]["sizing"] == "managed"
    assert compute["ecs_fargate"]["default_size"] == {"vcpu": 0.25, "memory_gb": 0.5}
    assert compute["ecs_fargate"]["machine_sizes"] == []
    assert compute["ec2"]["sizing"] == "machine"
    assert compute["ec2"]["default_size"] is None
    assert {"id": "t3.small", "vcpu": 2, "memory_gb": 2} in compute["ec2"]["machine_sizes"]


def _root():
    for parent in Path(__file__).resolve().parents:
        if (parent / "CLAUDE.md").is_file() and (parent / "launchpad-frontend").is_dir():
            return parent
    pytest.skip("repo root not found")


@pytest.mark.parametrize("provider,compute", ALL_COMPUTE, ids=lambda x: getattr(x, "id", x))
def test_frontend_adapter_mirrors_the_catalog(provider, compute):
    source = (_root() / f"launchpad-frontend/lib/providers/{provider.id}.ts").read_text()
    lines = source.splitlines()
    start = next(i for i, ln in enumerate(lines) if re.match(rf"\s*{compute.id}:\s*\{{", ln))
    end = next(i for i in range(start, len(lines)) if lines[i].rstrip().endswith("},"))
    line = " ".join(lines[start : end + 1])
    assert f"sizing: '{compute.sizing}'" in line
    found = re.findall(r"\{ id: '([^']+)', vcpu: ([\d.]+), memoryGb: ([\d.]+) \}", line)
    assert [(i, float(v), float(m)) for i, v, m in found] == [
        (m.id, float(m.vcpu), float(m.memory_gb)) for m in compute.machine_sizes
    ]
