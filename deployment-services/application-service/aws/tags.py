from shared.aws.cost_tags import TAG_APP_KEY, TAG_INFRA_KEY

TAG_APP_ID_KEY = "launchpad:app-id"


def app_tags(infra_id, app_name: str) -> dict[str, str]:
    return {TAG_INFRA_KEY: str(infra_id), TAG_APP_KEY: app_name}


def target_group_tags(infra_id, app_name: str, app_id) -> dict[str, str]:
    return {**app_tags(infra_id, app_name), TAG_APP_ID_KEY: str(app_id)}


def infra_tags(infra_id) -> dict[str, str]:
    return {TAG_INFRA_KEY: str(infra_id)}


def as_key_value_tags(tags: dict[str, str]) -> list[dict]:
    return [{"Key": k, "Value": v} for k, v in tags.items()]


def as_lower_tags(tags: dict[str, str]) -> list[dict]:
    return [{"key": k, "value": v} for k, v in tags.items()]
