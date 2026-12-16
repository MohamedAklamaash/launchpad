"""The tag/label contract: every resource Launchpad (or Terraform, or a build it starts) creates in a
customer account carries `infra` = the infrastructure id and `managed` = "true", so a tag-based
sweeper finds strays even when Terraform state is lost. Each cloud spells the keys its own way,
chosen by the provider's `tag_style` in the catalog."""
from shared.cloud_catalog import get_provider

INFRA = "infra"
MANAGED = "managed"
APP = "app"
MANAGED_VALUE = "true"

_KEY_FORMATS = {
    "colon": "launchpad:{}",
    "dash": "launchpad-{}",
    "k8s": "launchpad.dev/{}",
}


def _style(provider_id) -> str:
    provider = get_provider(provider_id)
    if provider is None:
        raise ValueError(f"unknown provider {provider_id!r}")
    return provider.tag_style


def tag_key(provider_id, name) -> str:
    return _KEY_FORMATS[_style(provider_id)].format(name)


def tags_for(provider_id, infra_id, app_id=None) -> dict:
    tags = {
        tag_key(provider_id, INFRA): str(infra_id),
        tag_key(provider_id, MANAGED): MANAGED_VALUE,
    }
    if app_id is not None:
        tags[tag_key(provider_id, APP)] = str(app_id)
    return tags


def label_selector(provider_id, infra_id) -> str:
    """Kubernetes-style selector (`key=value,...`) matching everything for one infrastructure."""
    return ",".join(f"{k}={v}" for k, v in tags_for(provider_id, infra_id).items())


def required_keys(provider_id) -> tuple:
    return tag_key(provider_id, INFRA), tag_key(provider_id, MANAGED)
