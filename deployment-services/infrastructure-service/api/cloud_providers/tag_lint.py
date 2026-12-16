"""Tag-contract lint over the customer-account Terraform modules (infra/{aws,gcp,azure}/modules).

Every resource type a module uses is classified as taggable or not, from the Terraform providers'
own schemas (`tag_contract_types.json`). A taggable GCP/Azure resource must set its labels/tags from
`var.labels` (which the layout fills from shared/tag_contract.py); AWS resources inherit the contract
from the provider's `default_tags`. A new resource type fails the test until it is classified:

    terraform providers schema -json > schema.json      # in any dir that inits aws, google, azurerm
    python -m api.cloud_providers.tag_lint --write schema.json   (from infrastructure-service/)
"""
import json
import re
import sys
from pathlib import Path

SERVICE = Path(__file__).resolve().parents[2]
MODULE_TREES = ("aws", "gcp", "azure")
TYPES_FILE = Path(__file__).with_name("tag_contract_types.json")
TAG_ATTRIBUTES = ("tags", "labels", "resource_labels", "user_labels")

_RESOURCE = re.compile(r'^resource "([^"]+)" "([^"]+)" \{', re.MULTILINE)
_TAG_FROM_CONTRACT = re.compile(
    rf'^\s*({"|".join(TAG_ATTRIBUTES)})\s*=\s*(merge\()?\s*var\.labels\b', re.MULTILINE,
)


def module_resources():
    """(tree, module, type, name, body) for every resource block in the customer module trees."""
    found = []
    for tree in MODULE_TREES:
        for path in sorted((SERVICE / "infra" / tree / "modules").glob("*/*.tf")):
            text = path.read_text()
            for match in _RESOURCE.finditer(text):
                end = text.find("\n}\n", match.end())
                body = text[match.end(): end if end != -1 else len(text)]
                found.append((tree, path.parent.name, match.group(1), match.group(2), body))
    return found


def terraform_provider(resource_type):
    return resource_type.split("_", 1)[0]


def load_types():
    return json.loads(TYPES_FILE.read_text())


def classification(resource_type, types=None):
    types = types or load_types()
    entry = types.get(terraform_provider(resource_type), {})
    if resource_type in entry.get("taggable", ()):
        return "taggable"
    if resource_type in entry.get("untaggable", ()):
        return "untaggable"
    return None


def carries_contract(body):
    return bool(_TAG_FROM_CONTRACT.search(body))


def _has_tag_attribute(block):
    if any(a in block.get("attributes", {}) for a in TAG_ATTRIBUTES):
        return True
    return any(_has_tag_attribute(nested["block"]) for nested in block.get("block_types", {}).values())


def write_types(schema_path):
    schemas = json.loads(Path(schema_path).read_text())["provider_schemas"]
    taggable = {
        address.rsplit("/", 1)[-1]: {
            name for name, schema in body.get("resource_schemas", {}).items()
            if _has_tag_attribute(schema["block"])
        }
        for address, body in schemas.items()
    }
    out = {}
    for resource_type in sorted({r[2] for r in module_resources()}):
        provider = terraform_provider(resource_type)
        bucket = "taggable" if resource_type in taggable.get(provider, set()) else "untaggable"
        out.setdefault(provider, {"taggable": [], "untaggable": []})[bucket].append(resource_type)
    TYPES_FILE.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--write":
        sys.exit("usage: python -m api.cloud_providers.tag_lint --write <providers-schema.json>")
    write_types(sys.argv[2])
