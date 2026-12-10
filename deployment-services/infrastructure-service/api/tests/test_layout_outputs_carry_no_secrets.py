"""The GCP/Azure provisioner reads `terraform output -json`, which prints even sensitive outputs
in clear, and saves every value onto the Environment. So no output of a GCP/Azure module or
rendered root may carry a credential: database passwords and cache keys belong in Key Vault /
Secret Manager, and outputs only reference them (secret_ref)."""
import re
from pathlib import Path

import pytest

INFRA = Path(__file__).resolve().parents[2] / "infra"
SECRET_ATTRIBUTE = re.compile(
    r"random_password\.|\.result\b|password|access_key|auth_string|connection_string|client_secret"
    r"|private_key|kube_config|kube_admin_config|client_key|client_certificate|\.secret_data\b|\.value\b"
)


def _outputs(path: Path):
    text = path.read_text()
    for match in re.finditer(r'^output\s+"([^"]+)"\s*\{', text, re.MULTILINE):
        depth, i = 1, match.end()
        while depth and i < len(text):
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        yield match.group(1), text[match.end():i - 1]


def _tf_files():
    return sorted(p for provider in ("gcp", "azure") for p in (INFRA / provider).rglob("*.tf"))


def test_there_are_gcp_and_azure_outputs_to_check():
    names = [name for path in _tf_files() for name, _ in _outputs(path)]
    assert len(names) > 20


@pytest.mark.parametrize("path", _tf_files(), ids=lambda p: str(p.relative_to(INFRA)))
def test_no_output_exposes_a_credential(path):
    for name, body in _outputs(path):
        assert not re.search(r"\bsensitive\s*=\s*true", body), (
            f"{path.relative_to(INFRA)} output {name!r} is sensitive; `terraform output -json` would "
            "save it in clear on the Environment. Store it in the secrets module and output a reference."
        )
        assert not SECRET_ATTRIBUTE.search(body), (
            f"{path.relative_to(INFRA)} output {name!r} references a credential: {body.strip()}"
        )
