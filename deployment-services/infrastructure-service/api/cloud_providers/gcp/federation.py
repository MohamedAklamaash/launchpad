"""Keyless access to a customer's Google Cloud project (Workload Identity Federation).

The onboarding script creates, in the customer's project:
- a workload identity pool `launchpad`;
- one OIDC provider per infrastructure (policy_data.provider_id), trusting Launchpad's issuer,
  mapping google.subject = assertion.sub, with the attribute condition
  assertion.sub == 'infra:<id>';
- roles/iam.workloadIdentityUser on launchpad-deployer for exactly principal://.../subject/infra:<id>.

Launchpad then:
1. signs a 5-minute token (sub infra:<id>, aud = the provider's full resource name);
2. exchanges it at sts.googleapis.com for a federated access token;
3. impersonates launchpad-deployer (iamcredentials generateAccessToken) for a 1-hour token.

No service account key exists and nothing is stored. The provider's condition is the per-infra
binding, so verify_trust refuses a pool where any provider trusting Launchpad's issuer does not pin
exactly one infrastructure (the parity of AWS's TrustTooBroad check). Mock-verified only: never
run against a real Google Cloud project.
"""
import re
import threading
import time
from dataclasses import dataclass

import requests
from api.cloud_providers import endpoints
from api.cloud_providers.gcp import policy_data

CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
TOKEN_EXCHANGE_GRANT = "urn:ietf:params:oauth:grant-type:token-exchange"
JWT_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:jwt"
ACCESS_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:access_token"
ACCESS_TOKEN_LIFETIME_SECONDS = 3600
REFRESH_MARGIN_SECONDS = 300
HTTP_TIMEOUT_SECONDS = 15
_CONDITION = re.compile(r"assertion\.sub == '(infra:[0-9a-f-]{36})'")


class FederationError(Exception):
    """A failure whose message is safe to show the customer (no token, no provider response body)."""


@dataclass(frozen=True)
class AccessToken:
    token: str
    expires_at: float

    def __repr__(self) -> str:
        return f"AccessToken(expires_at={self.expires_at})"


def sts_url() -> str:
    return f"{endpoints.url('gcp', 'sts')}/v1/token"


def iam_credentials_url() -> str:
    return f"{endpoints.url('gcp', 'iamcredentials')}/v1"


def iam_url() -> str:
    return f"{endpoints.url('gcp', 'iam')}/v1"


def pool_name(project_number: str) -> str:
    pool = policy_data.web_identity_trust()["pool_id"]
    return f"projects/{project_number}/locations/global/workloadIdentityPools/{pool}"


def provider_name(project_number: str, infra_id) -> str:
    return f"{pool_name(project_number)}/providers/{policy_data.provider_id(infra_id)}"


def audience(project_number: str, infra_id) -> str:
    """The token's aud: the provider's full resource name, which is also its allowed audience."""
    return f"//iam.googleapis.com/{provider_name(project_number, infra_id)}"


def principal(project_number: str, infra_id) -> str:
    return f"principal://iam.googleapis.com/{pool_name(project_number)}/subject/{policy_data.subject(infra_id)}"


def _post_json(session, url, body, *, bearer=None, what):
    session = session or requests
    headers = {"Authorization": f"Bearer {bearer}"} if bearer else {}
    try:
        response = session.post(url, json=body, headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
    except requests.RequestException as e:
        raise FederationError(f"{what} failed: {type(e).__name__}") from None
    if response.status_code != 200:
        raise FederationError(f"{what} failed (HTTP {response.status_code})")
    try:
        return response.json()
    except ValueError:
        raise FederationError(f"{what} returned a malformed response") from None


def exchange(infra_id, project_number: str, *, session=None) -> str:
    """Launchpad's signed token for this infrastructure, exchanged for a federated access token."""
    from api.services import oidc_issuer

    try:
        minted = oidc_issuer.mint(policy_data.subject(infra_id), audience(project_number, infra_id))
    except oidc_issuer.OidcIssuerError:
        from api.services.provisioning_messages import NO_OIDC_ISSUER

        raise FederationError(NO_OIDC_ISSUER) from None
    body = _post_json(session, sts_url(), {
        "grantType": TOKEN_EXCHANGE_GRANT,
        "audience": audience(project_number, infra_id),
        "scope": CLOUD_PLATFORM_SCOPE,
        "requestedTokenType": ACCESS_TOKEN_TYPE,
        "subjectToken": minted.token,
        "subjectTokenType": JWT_TOKEN_TYPE,
    }, what="The Google token exchange (workload identity provider)")
    token = body.get("access_token")
    if not isinstance(token, str) or not token:
        raise FederationError("The Google token exchange returned no token")
    return token


def impersonate(federated_token: str, service_account: str, *, session=None, clock=time.time) -> AccessToken:
    body = _post_json(session, f"{iam_credentials_url()}/projects/-/serviceAccounts/{service_account}:generateAccessToken", {
        "scope": [CLOUD_PLATFORM_SCOPE],
        "lifetime": f"{ACCESS_TOKEN_LIFETIME_SECONDS}s",
    }, bearer=federated_token, what=f"Impersonating {service_account}")
    token = body.get("accessToken")
    if not isinstance(token, str) or not token:
        raise FederationError(f"Impersonating {service_account} returned no token")
    return AccessToken(token=token, expires_at=clock() + ACCESS_TOKEN_LIFETIME_SECONDS)


def _mapping_ok(provider) -> bool:
    """google.subject must come from assertion.sub and nothing else, or a condition pinned to one
    infrastructure could still hand out another infrastructure's principal."""
    key, _, value = policy_data.web_identity_trust()["attribute_mapping"].partition("=")
    return (provider.get("attributeMapping") or {}) == {key: value}


def trust_problems(providers: list, infra_id, issuer: str) -> list:
    """Why this pool lets more than one exact infrastructure in, or []. Every enabled provider that
    trusts Launchpad's issuer must pin assertion.sub to one infra:<uuid>, map google.subject from
    assertion.sub only, and accept only its own name as audience; this infrastructure's provider must
    pin this infrastructure."""
    problems = []
    ours = policy_data.provider_id(infra_id)
    found = False
    for provider in providers:
        if not isinstance(provider, dict) or provider.get("state", "ACTIVE") != "ACTIVE" or provider.get("disabled"):
            continue
        oidc = provider.get("oidc") or {}
        if str(oidc.get("issuerUri") or "").rstrip("/") != issuer:
            continue
        name = str(provider.get("name") or "")
        short = name.rsplit("/", 1)[-1]
        match = _CONDITION.fullmatch(str(provider.get("attributeCondition") or "").strip())
        if not match:
            problems.append(f"provider {short} trusts Launchpad without pinning assertion.sub to one infrastructure")
            continue
        if not _mapping_ok(provider):
            problems.append(f"provider {short} maps google.subject from something other than assertion.sub")
        audiences = oidc.get("allowedAudiences") or []
        if audiences and audiences != [f"//iam.googleapis.com/{name}"]:
            problems.append(f"provider {short} accepts audiences other than its own name")
        if short == ours:
            found = True
            if match.group(1) != policy_data.subject(infra_id):
                problems.append(f"provider {short} does not pin {policy_data.subject(infra_id)}")
    if not found:
        problems.append(f"provider {ours} for this infrastructure is missing or disabled")
    return problems


MAX_PROVIDER_PAGES = 20


def list_providers(project_number: str, token: str, *, session=None) -> list:
    """Every provider in the pool, following pagination (a partial list would miss a broad provider)."""
    session = session or requests
    providers, page_token = [], None
    for _ in range(MAX_PROVIDER_PAGES):
        params = {"pageSize": 100, **({"pageToken": page_token} if page_token else {})}
        try:
            response = session.get(f"{iam_url()}/{pool_name(project_number)}/providers", params=params,
                                   headers={"Authorization": f"Bearer {token}"}, timeout=HTTP_TIMEOUT_SECONDS)
        except requests.RequestException as e:
            raise FederationError(f"Reading the workload identity pool failed: {type(e).__name__}") from None
        if response.status_code != 200:
            raise FederationError(f"Reading the workload identity pool failed (HTTP {response.status_code})")
        try:
            body = response.json()
            providers.extend(body.get("workloadIdentityPoolProviders") or [])
            page_token = body.get("nextPageToken")
        except (ValueError, AttributeError):
            raise FederationError("Reading the workload identity pool returned a malformed response") from None
        if not page_token:
            return providers
    raise FederationError("Reading the workload identity pool returned a malformed response")


def verify_bucket_owner(bucket: str, project_number: str, token: str, *, session=None) -> None:
    """Bucket names are global and Launchpad's are derived from the project id: a bucket with the
    right name in someone else's project would receive this project's Terraform state. Refuse it."""
    from api.services.provisioning_messages import GCP_NO_STATE_BUCKET

    session = session or requests
    try:
        response = session.get(f"{endpoints.url('gcp', 'storage')}/storage/v1/b/{bucket}",
                               headers={"Authorization": f"Bearer {token}"}, timeout=HTTP_TIMEOUT_SECONDS)
        owner = str(response.json().get("projectNumber") or "") if response.status_code == 200 else ""
    except (requests.RequestException, ValueError, AttributeError):
        owner = ""
    if not owner or owner != str(project_number):
        raise FederationError(GCP_NO_STATE_BUCKET)


def verify_trust(infra_id, project_number: str, token: str, *, session=None) -> None:
    from api.services import oidc_issuer

    problems = trust_problems(list_providers(project_number, token, session=session), infra_id, oidc_issuer.issuer())
    if problems:
        # Only which rule failed, never the pool's contents: the project may not be the caller's.
        raise FederationError("Launchpad refuses this workload identity pool: " + "; ".join(problems)
                              + ". Re-run the setup command from the dashboard.")


class TokenCache:
    """Deployer tokens per infrastructure, reused until REFRESH_MARGIN_SECONDS before they expire.
    Every fresh token re-checks the pool's trust first."""

    def __init__(self, clock=time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._tokens: dict[tuple, AccessToken] = {}

    def get(self, infra_id, project_number: str, service_account: str, *, session=None) -> AccessToken:
        key = (str(infra_id), project_number, service_account)
        with self._lock:
            cached = self._tokens.get(key)
            if cached is not None and cached.expires_at - REFRESH_MARGIN_SECONDS > self._clock():
                return cached
        federated = exchange(infra_id, project_number, session=session)
        token = impersonate(federated, service_account, session=session, clock=self._clock)
        verify_trust(infra_id, project_number, token.token, session=session)
        with self._lock:
            self._tokens[key] = token
        return token

    def clear(self) -> None:
        with self._lock:
            self._tokens.clear()

    def forget(self, infra_id) -> None:
        """Drop one infrastructure's tokens (its teardown revoked access)."""
        with self._lock:
            for key in [k for k in self._tokens if k[0] == str(infra_id)]:
                del self._tokens[key]


CACHE = TokenCache()
