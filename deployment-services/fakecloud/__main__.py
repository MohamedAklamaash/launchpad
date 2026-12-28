"""Run both fakes standalone: `python -m fakecloud --issuer https://launchpad.example.test --jwks jwks.json`.
Prints the two base URLs to export as CLOUD_API_ENDPOINT_URL_GCP / _AZURE."""
import argparse
import json
import signal
import sys

from fakecloud.azure import FakeAzure
from fakecloud.gcp import FakeGcp


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--issuer", required=True)
    parser.add_argument("--jwks", required=True, help="path to the issuer's JWKS document")
    parser.add_argument("--project", default="acme-prod-123")
    parser.add_argument("--project-number", default="123456789012")
    parser.add_argument("--tenant", default="11111111-2222-4333-8444-555555555555")
    parser.add_argument("--subscription", default="6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f")
    args = parser.parse_args(argv)
    with open(args.jwks) as handle:
        jwks = json.load(handle)
    gcp = FakeGcp(project_id=args.project, project_number=args.project_number, issuer=args.issuer, jwks=jwks)
    azure = FakeAzure(tenant_id=args.tenant, subscription_id=args.subscription, issuer=args.issuer, jwks=jwks)
    gcp.start()
    azure.start()
    print(json.dumps({"CLOUD_API_ENDPOINT_URL_GCP": gcp.url, "CLOUD_API_ENDPOINT_URL_AZURE": azure.url}), flush=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        signal.pause()
    finally:
        gcp.stop()
        azure.stop()


if __name__ == "__main__":
    main()
