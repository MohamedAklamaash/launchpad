EXEMPT_PATHS = [
    "/health",
    "/liveness",
    "/readiness",
    "/docs",
    "/openapi.json",
]


# STS and other clouds fetch the issuer's discovery document and keys from many addresses.
EXEMPT_PATH_PREFIXES = ("/api/webhooks/github/", "/api/webhooks/gitlab/", "/api/webhooks/bitbucket/", "/api/oidc/")


def is_rate_limit_exempt(method: str, path: str) -> bool:
    return path in EXEMPT_PATHS or path.startswith(EXEMPT_PATH_PREFIXES)
