"""Idempotent bootstrap of the azurerm Terraform backend inside the scripted resource group.

Every call is an ARM PUT, so re-running converges. Addressing the storage account through
the customer's own resource group means a squatted global name fails with
StorageAccountAlreadyTaken instead of state landing in someone else's account.
Never run against a real subscription: see infra/azure/README.md.
"""
import time

import requests
from api.services import provisioning_messages as msg

# The token scope is an identifier Entra recognises, not a host that is called.
ARM_SCOPE = "https://management.azure.com/.default"


def arm_url():
    from api.cloud_providers import endpoints

    return endpoints.url("azure", "arm")

STORAGE_API_VERSION = "2023-05-01"
STATE_CONTAINER = "tfstate"
READY_POLL_SECONDS = 5
READY_TIMEOUT_SECONDS = 180
HTTP_TIMEOUT_SECONDS = 30


class StateBackendError(Exception):
    pass


def arm_token(credentials, *, session=requests):
    from api.cloud_providers.azure.credentials import token_form, token_url

    response = session.post(
        token_url(credentials["ARM_TENANT_ID"]), data=token_form(credentials, ARM_SCOPE),
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    if response.status_code != 200:
        raise StateBackendError(msg.sign_in_failed(response.status_code))
    return response.json()["access_token"]


def _account_url(subscription_id, resource_group, account):
    return (
        f"{arm_url()}/subscriptions/{subscription_id}/resourceGroups/{resource_group}"
        f"/providers/Microsoft.Storage/storageAccounts/{account}"
    )


def _put(session, url, token, body):
    response = session.put(
        url, params={"api-version": STORAGE_API_VERSION}, json=body,
        headers={"Authorization": f"Bearer {token}"}, timeout=HTTP_TIMEOUT_SECONDS,
    )
    if response.status_code not in (200, 201, 202):
        code = _error_code(response)
        raise StateBackendError(msg.state_backend_failed(code, response.status_code))
    return response


def _error_code(response):
    try:
        return response.json().get("error", {}).get("code") or "unknown error"
    except ValueError:
        return "unknown error"


def _wait_until_ready(session, url, token, *, sleep=time.sleep, clock=time.monotonic):
    deadline = clock() + READY_TIMEOUT_SECONDS
    while True:
        response = session.get(
            url, params={"api-version": STORAGE_API_VERSION},
            headers={"Authorization": f"Bearer {token}"}, timeout=HTTP_TIMEOUT_SECONDS,
        )
        if response.status_code == 200:
            state = response.json().get("properties", {}).get("provisioningState")
            if state == "Succeeded":
                return
            if state == "Failed":
                raise StateBackendError(msg.STATE_ACCOUNT_FAILED)
        if clock() >= deadline:
            raise StateBackendError(msg.STATE_ACCOUNT_TIMEOUT)
        sleep(READY_POLL_SECONDS)


def ensure_state_backend(*, credentials, resource_group, region, account, session=requests,
                         sleep=time.sleep, clock=time.monotonic):
    token = arm_token(credentials, session=session)
    url = _account_url(credentials["ARM_SUBSCRIPTION_ID"], resource_group, account)
    _put(session, url, token, {
        "location": region,
        "kind": "StorageV2",
        "sku": {"name": "Standard_LRS"},
        "properties": {
            "allowBlobPublicAccess": False,
            "allowSharedKeyAccess": False,
            "minimumTlsVersion": "TLS1_2",
            "supportsHttpsTrafficOnly": True,
        },
    })
    _wait_until_ready(session, url, token, sleep=sleep, clock=clock)
    _put(session, f"{url}/blobServices/default/containers/{STATE_CONTAINER}", token, {
        "properties": {"publicAccess": "None"},
    })


RESOURCE_GROUP_API_VERSION = "2021-04-01"


def infra_tag(infra_id) -> str:
    """The resource-group tag the customer's script writes for one infrastructure. Launchpad's role
    cannot write tags, so the tag proves the customer connected this group to this infrastructure."""
    return f"launchpad-infra-{infra_id}"


def verify_resource_group_access(credentials, resource_group, *, infra_id, session=requests, require_tag=True):
    """Sign in to the customer's tenant, read the resource group through ARM, and require this
    infrastructure's tag on it. Launchpad's app is shared by every customer, so reading the group
    alone would not show that its owner meant it for this infrastructure."""
    token = arm_token(credentials, session=session)
    response = session.get(
        f"{arm_url()}/subscriptions/{credentials['ARM_SUBSCRIPTION_ID']}/resourcegroups/{resource_group}",
        params={"api-version": RESOURCE_GROUP_API_VERSION},
        headers={"Authorization": f"Bearer {token}"}, timeout=HTTP_TIMEOUT_SECONDS,
    )
    if response.status_code != 200:
        raise StateBackendError(msg.resource_group_unreadable(resource_group, response.status_code))
    try:
        tags = response.json().get("tags") or {}
    except ValueError:
        tags = {}
    if require_tag and infra_tag(infra_id) not in tags:
        raise StateBackendError(msg.resource_group_not_tagged(resource_group))
