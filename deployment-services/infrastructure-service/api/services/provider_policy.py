import importlib

from shared.enums.cloud_provider import CloudProvider


def _policy_module(cloud_provider):
    if cloud_provider == CloudProvider.AWS:
        from api.cloud_providers.aws import iam_policy

        return iam_policy
    try:
        return importlib.import_module(f"api.cloud_providers.{cloud_provider}.policy_data")
    except ImportError:
        return None


def current_policy_version(cloud_provider):
    module = _policy_module(cloud_provider)
    if module is None:
        return None
    return module.version() if cloud_provider == CloudProvider.AWS else module.current_version()


def required_policy_version(cloud_provider, compute_type):
    module = _policy_module(cloud_provider)
    return module.required_version_for(compute_type) if module is not None else None
