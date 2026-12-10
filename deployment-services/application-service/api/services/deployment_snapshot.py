import json

from django.utils.crypto import salted_hmac

_KEY_SALT = "launchpad.deployment.env_values"


def snapshot_env(app_id, envs: dict) -> tuple[list[str], str]:
    envs = envs or {}
    keys = sorted(envs.keys())
    canonical = json.dumps([[k, envs[k]] for k in keys], sort_keys=True, separators=(",", ":"))
    digest = salted_hmac(_KEY_SALT, f"{app_id}:{canonical}", algorithm="sha256").hexdigest()
    return keys, digest
