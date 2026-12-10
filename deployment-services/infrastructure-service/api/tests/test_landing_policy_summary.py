import json
import re
from pathlib import Path

import pytest


def _repo_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "CLAUDE.md").is_file() and (parent / "launchpad-frontend").is_dir():
            return parent
    pytest.skip("repo root not found (service tested outside the monorepo)")


def test_public_policy_summary_matches_policy_json_version():
    root = _repo_root()
    policy = json.loads(
        (root / "deployment-services/infrastructure-service/api/cloud_providers/aws/iam_policy/policy.json").read_text()
    )
    summary_path = root / "launchpad-frontend/lib/iam-policy-summary.ts"
    match = re.search(r"policyVersion:\s*(\d+)", summary_path.read_text())
    assert match, f"{summary_path} no longer declares `policyVersion: <n>`"

    assert int(match.group(1)) == policy["version"], (
        f"policy.json is at version {policy['version']} but the public permission summary in "
        f"launchpad-frontend/lib/iam-policy-summary.ts says {match.group(1)}. Update the summary's "
        "groups to describe the new policy (it renders on / and /security), then set its "
        "policyVersion to match. Bump nothing else."
    )
