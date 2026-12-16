#!/usr/bin/env python3
"""Generate deploy/ec2/env/*.env from the committed *.env.example templates.

Every secret that must be shared or must match between files is generated once and reused:
  - JWT_SECRET and INTERNAL_API_TOKEN are identical in every service that needs them
  - GITHUB_TOKEN_ENCRYPTION_KEYS is one random AES-256 key, identical in auth.env and application.env
  - PROVIDER_CREDENTIAL_ENCRYPTION_KEYS is one random AES-256 key (infrastructure.env only): it seals
    customer cloud/cluster credentials (Azure client secret, bring-your-own Kubernetes token) and,
    when used, Launchpad's Azure app certificate (AZURE_PLATFORM_*, optional and left commented out:
    consent onboarding stays off until a human fills them in, see docs/ONBOARDING_AZURE.md)
  - LAUNCHPAD_OIDC_SIGNING_KEYS is one new RSA-3072 key sealed under that PROVIDER_CREDENTIAL key
    (needs python3-cryptography; without it the value is left to supply by hand with
    `manage.py seal_oidc_signing_key --generate`)
  - each service's database / RabbitMQ / Redis / Mongo password in its connection URL equals the
    one in data.env that the init scripts create the account with

Values only a human can supply (GitHub OAuth, SMTP, Docker Hub) stay as CHANGE_ME so check-env.sh
refuses to deploy until they are filled in. No platform AWS value is needed: trust is keyless,
images build in each customer's account and app URLs/DNS/TLS live there too. The legacy paths'
values (external_id platform user, platform builder, platform DNS zone) are commented out in the
templates; dns-writer.env is written only with --legacy-dns.

  gen-env.py [--out DIR] [--force]          real host: generate secrets, leave CHANGE_ME for the rest
  gen-env.py --dummy [--out DIR] [--force]  TEST HOSTS ONLY: fill the human-supplied values with
                                            dummies, switch to MODE=dev (AWS mocked) and write
                                            DEPLOY_ENV=demo (deploy with LAUNCHPAD_TEST_HOST=1)

Writes files mode 600. Refuses to overwrite an existing file without --force. Prints a list of the
values you still have to supply and which file each is in; never prints a secret.
"""
import argparse
import base64
import os
import re
import secrets
import stat
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

HEX32 = {"JWT_SECRET", "INTERNAL_API_TOKEN", "JWT_REFRESH_SECRET", "RUNTIME_LOGS_CURSOR_SECRET", "SESSION_BROKER_TOKEN"}
LONG = {"DJANGO_SECRET"}
FERNET = {"APP_ENVS_ENCRYPTION_KEYS"}
SHARED = {"JWT_SECRET", "INTERNAL_API_TOKEN"}
# AES-256 keys (base64 of 32 bytes): one per name, written identically wherever the name appears.
AES_SHARED = {"GITHUB_TOKEN_ENCRYPTION_KEYS", "PROVIDER_CREDENTIAL_ENCRYPTION_KEYS"}

DUMMY_AWS_ARN = "arn:aws:iam::123456789012:user/launchpad-platform"
OIDC_SIGNING_KEY_AAD = b"launchpad:oidc-signing-key:v1"


def sealed_oidc_signing_key(aes_key_b64: str):
    """One LAUNCHPAD_OIDC_SIGNING_KEYS entry in the enc:v1 format shared/crypto/github_token.py opens."""
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        return None
    import hashlib

    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    raw = base64.b64decode(aes_key_b64)
    nonce = os.urandom(12)
    blob = nonce + AESGCM(raw).encrypt(nonce, pem, OIDC_SIGNING_KEY_AAD)
    payload = base64.urlsafe_b64encode(blob).rstrip(b"=").decode("ascii")
    return f"enc:v1:{hashlib.sha256(raw).hexdigest()[:8]}:{payload}"


def pw() -> str:
    return secrets.token_hex(12)


def fernet() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


def parse(path: Path):
    for line in path.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            yield None, None, line
        else:
            k, v = line.split("=", 1)
            yield k, v, line


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "env"))
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dummy", action="store_true")
    ap.add_argument("--legacy-dns", action="store_true",
                    help="also write dns-writer.env (legacy platform DNS zone, RUNBOOK §4f)")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    templates = sorted(
        t for t in (HERE / "env").glob("*.env.example")
        if args.legacy_dns or t.name != "dns-writer.env.example"
    )
    names = {t.name[: -len(".example")] for t in templates}

    existing = [n for n in names if (out / n).exists()]
    if existing and not args.force:
        print(f"refusing to overwrite: {', '.join(sorted(existing))} (use --force)", file=sys.stderr)
        return 2

    data_keys = {}
    for k, v, _ in parse(HERE / "env" / "data.env.example"):
        if k and "CHANGE_ME" in v:
            data_keys[k] = pw()
    shared = {k: secrets.token_hex(32) for k in SHARED}
    fixed = {k: secrets.token_hex(32) for k in HEX32 - SHARED}
    aes = {k: base64.b64encode(os.urandom(32)).decode() for k in AES_SHARED}
    todo: list[tuple[str, str]] = []
    warnings: list[str] = []

    marker = re.compile(r"CHANGE_ME_([A-Za-z0-9_]+)")

    def resolve(file: str, key: str, value: str) -> str:
        if "CHANGE_ME" not in value:
            return value
        if file == "data.env":
            return data_keys[key]
        if key in shared:
            return shared[key]
        if key in fixed:
            return fixed[key]
        if key in aes:
            return aes[key]
        if key in LONG:
            return secrets.token_urlsafe(48)
        if key in FERNET:
            return fernet()
        if key == "LAUNCHPAD_OIDC_SIGNING_KEYS":
            sealed = sealed_oidc_signing_key(aes["PROVIDER_CREDENTIAL_ENCRYPTION_KEYS"])
            if sealed is not None:
                return sealed

        def sub(m: re.Match) -> str:
            name = m.group(1)
            if name == "same_in_every_service":
                return shared[key]
            if name in data_keys:
                return data_keys[name]
            if name.startswith("RABBITMQ_") and name in data_keys:
                return data_keys[name]
            return m.group(0)

        replaced = marker.sub(sub, value)
        if "CHANGE_ME" not in replaced:
            return replaced
        if args.dummy:
            return dummy_for(key, replaced)
        todo.append((file, key if file != "cloudflared.env" else f"{key} (EDGE_MODE=tunnel only)"))
        return replaced

    def dummy_for(key: str, value: str) -> str:
        if key == "LAUNCHPAD_OIDC_SIGNING_KEYS":
            # Only without python3-cryptography. Fine for MODE=dev (the issuer answers 503), but a
            # MODE=prod test host refuses to boot with it; floci/bootstrap-platform.sh drops it.
            warnings.append(
                "LAUNCHPAD_OIDC_SIGNING_KEYS is a file: placeholder (python3-cryptography is missing): "
                "MODE=dev is fine; for MODE=prod install it and rerun, or seal a key with "
                "`manage.py seal_oidc_signing_key --generate`"
            )
            return "file:/run/secrets/launchpad-oidc-signing-key.pem"
        if key == "LAUNCHPAD_PLATFORM_PRINCIPAL_ARN" or value.startswith("arn:aws:iam::CHANGE_ME"):
            return DUMMY_AWS_ARN
        if key.endswith("_URL") or key == "GATEWAY_SERVICE_URL":
            return value
        return f"test-{key.lower().replace('_', '-')}"

    for t in templates:
        name = t.name[: -len(".example")]
        lines = []
        for k, v, raw in parse(t):
            if k is None:
                lines.append(raw)
                continue
            new = resolve(name, k, v)
            if args.dummy and k == "MODE":
                new = "dev"
            lines.append(f"{k}={new}")
        dest = out / name
        dest.write_text("\n".join(lines) + "\n")
        dest.chmod(stat.S_IRUSR | stat.S_IWUSR)

    # Compose interpolation file
    envfile = HERE / ".env.example"
    if envfile.exists():
        dest = out.parent / ".env" if out.name == "env" else out / ".env"
        if args.force or not dest.exists():
            body = envfile.read_text()
            if args.dummy:
                body = re.sub(r"CHANGE_ME_dockerhub_user", "mohamedaklamaash", body)
                body = re.sub(r"CHANGE_ME_you@example.com", "ops@example.test", body)
                body = re.sub(r"CHANGE_ME_release_sha", "latest", body)
                body = re.sub(r"^SITE_ADDRESS=.*$", "SITE_ADDRESS=localhost", body, flags=re.M)
                body = re.sub(r"^DEPLOY_ENV=.*$", "DEPLOY_ENV=demo", body, flags=re.M)
            else:
                body = re.sub(r"CHANGE_ME_[A-Za-z_@.]+", lambda m: m.group(0), body)
            dest.write_text(body)
            dest.chmod(stat.S_IRUSR | stat.S_IWUSR)
            if not args.dummy:
                todo.append((".env", "DOCKER_USERNAME, ACME_EMAIL"))

    print(f"wrote {len(templates)} env files to {out}")
    for message in sorted(set(warnings)):
        print(f"WARNING: {message}", file=sys.stderr)
    if todo:
        print("\nstill to supply by hand (file: key):")
        for f, k in sorted(set(todo)):
            print(f"  {f}: {k}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
