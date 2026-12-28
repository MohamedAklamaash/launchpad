"""Local HTTP emulators of the Google Cloud and Azure control planes Launchpad talks to.

They exist so the real adapter code (api/cloud_providers/{gcp,azure}, the runtime-operation broker,
discovery, teardown) can run end to end over HTTP without a billed account: each service a provider
names in `endpoints.json` is served under `<server>/<service>`, which is exactly what
`CLOUD_API_ENDPOINT_URL_<PROVIDER>` points the adapters at. Tokens are verified for real (the fakes hold
the issuer's JWKS), request shapes are the documented ones, and every failure a real tenant produces
(billing off, API disabled, quota, permission denied, disabled subscription) can be switched on.

What a fake cannot prove: that Google or Microsoft accept these exact bodies, undocumented field
quirks, IAM propagation delays, real quotas and regional availability. See scratchpad/lp-fakecloud-report.md.
"""
from fakecloud.azure import FakeAzure
from fakecloud.gcp import FakeGcp

__all__ = ["FakeAzure", "FakeGcp"]
