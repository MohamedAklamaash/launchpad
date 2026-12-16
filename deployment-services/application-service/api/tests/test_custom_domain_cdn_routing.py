"""Custom domains in cdn mode: a per-domain CloudFront distribution in the customer's account
(alias + us-east-1 certificate) in front of a host rule on the ALB's :80 listener that also
requires the environment's origin-verify header. Teardown is asynchronous (disable, wait for
Deployed, delete), so detach reports "not yet" until the distribution is gone."""
import uuid
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

from api.services import custom_domain_routing as routing

CERT = "arn:aws:acm:us-east-1:123456789012:certificate/aaaaaaaa"
ALB_DNS = "lp-x-alb-1.eu-west-1.elb.amazonaws.com"
SECRET = "v" * 48


def _client_error(code):
    return ClientError({"Error": {"Code": code, "Message": code}}, "op")


@pytest.fixture
def fixtures(schema_db):
    from api.mock.mock_session import MockSession
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t")
    infra = Infrastructure.objects.create(
        id=uuid.uuid4(), user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws",
        max_cpu=1024, max_memory=512,
    )
    env = Environment.objects.create(
        id=uuid.uuid4(), infrastructure=infra, alb_dns=ALB_DNS,
        alb_arn="arn:aws:elasticloadbalancing:eu-west-1:123456789012:loadbalancer/app/x/1",
        app_domain="dabc.cloudfront.net", origin_verify_secret=SECRET,
    )
    app = Application.objects.create(
        id=uuid.uuid4(), user=user, infrastructure=infra, name="my-app",
        project_remote_url="https://github.com/x/y", project_branch="main",
        project_commit_hash="", envs={}, port=8080, target_group_arn="arn:tg",
        alloted_cpu=256, alloted_memory=512, attached_database_ids=[],
    )
    session = MockSession(region="eu-west-1", account_id="123456789012", infra_id=str(infra.id))
    return infra, env, app, session


@pytest.fixture(autouse=True)
def _session(fixtures):
    with patch("aws.session.create_boto3_session", return_value=fixtures[3]):
        yield


def _attach(infra, app, **kw):
    return routing.attach_custom_domain(
        infrastructure_id=infra.id, application_id=app.id, hostname="app.example.com",
        cert_arn=CERT, mode="cdn", **kw,
    )


@pytest.mark.django_db
def test_cdn_attach_creates_header_gated_rule_and_distribution(fixtures):
    from api.models.custom_domain_route import CustomDomainRoute

    infra, _env, app, session = fixtures
    created = {}
    real_client = session.client

    def client(name, **kw):
        c = real_client(name, **kw)
        if name == "cloudfront":
            original = c.create_distribution_with_tags

            def create(**kwargs):
                created.update(kwargs)
                return original(**kwargs)
            c.create_distribution_with_tags = create
        return c
    session.client = client

    result = _attach(infra, app)

    route = CustomDomainRoute.objects.get(hostname="app.example.com")
    assert route.routing_mode == "cdn"
    assert result["routing_target"] == route.distribution_domain
    assert route.distribution_domain.endswith(".cloudfront.net")
    rules = [r for rules in session._listener_rules.values() for r in rules]
    [rule] = rules
    assert {"Field": "host-header", "Values": ["app.example.com"]} in rule["Conditions"]
    assert {"Field": "http-header", "HttpHeaderConfig": {
        "HttpHeaderName": "X-Launchpad-Origin-Verify", "Values": [SECRET]}} in rule["Conditions"]
    config = created["DistributionConfigWithTags"]["DistributionConfig"]
    assert config["Aliases"]["Items"] == ["app.example.com"]
    assert config["ViewerCertificate"]["ACMCertificateArn"] == CERT
    assert config["ViewerCertificate"]["SSLSupportMethod"] == "sni-only"
    origin = config["Origins"]["Items"][0]
    assert origin["DomainName"] == ALB_DNS
    assert origin["CustomOriginConfig"]["OriginProtocolPolicy"] == "http-only"
    assert origin["CustomHeaders"]["Items"] == [{"HeaderName": "X-Launchpad-Origin-Verify", "HeaderValue": SECRET}]


@pytest.mark.django_db
def test_cdn_attach_without_a_cdn_is_not_ready_and_leaves_nothing(fixtures):
    from api.models.custom_domain_route import CustomDomainRoute

    infra, env, app, _session = fixtures
    env.app_domain = None
    env.save()
    with pytest.raises(routing.CustomDomainNotReady):
        _attach(infra, app)
    assert not CustomDomainRoute.objects.exists()


@pytest.mark.django_db
def test_cname_taken_elsewhere_is_a_conflict_and_rolls_back(fixtures):
    from api.models.custom_domain_route import CustomDomainRoute

    infra, _env, app, session = fixtures
    from aws.cloudfront import CnameInUse

    with patch("aws.cloudfront.CloudFrontClient.create_domain_distribution", side_effect=CnameInUse("taken")), \
            pytest.raises(routing.CustomDomainConflict):
        _attach(infra, app)
    assert not CustomDomainRoute.objects.exists()
    assert not [r for rules in session._listener_rules.values() for r in rules]


def _cf(enabled=True, status="Deployed", missing=False):
    client = MagicMock()
    if missing:
        client.get_distribution_config.side_effect = _client_error("NoSuchDistribution")
    else:
        client.get_distribution_config.return_value = {"DistributionConfig": {"Enabled": enabled}, "ETag": "E1"}
    client.get_distribution.return_value = {"Distribution": {"Status": status}}
    session = MagicMock()
    session.client.return_value = client
    from aws.cloudfront import CloudFrontClient
    return CloudFrontClient(session), client


def test_teardown_disables_first():
    cf, client = _cf(enabled=True)
    assert cf.teardown("E1") is False
    client.update_distribution.assert_called_once()
    assert client.update_distribution.call_args.kwargs["DistributionConfig"]["Enabled"] is False
    client.delete_distribution.assert_not_called()


def test_teardown_waits_for_the_disable_to_deploy():
    cf, client = _cf(enabled=False, status="InProgress")
    assert cf.teardown("E1") is False
    client.delete_distribution.assert_not_called()


def test_teardown_deletes_once_deployed_and_treats_missing_as_gone():
    cf, client = _cf(enabled=False, status="Deployed")
    assert cf.teardown("E1") is True
    client.delete_distribution.assert_called_once_with(Id="E1", IfMatch="E1")
    assert _cf(missing=True)[0].teardown("E1") is True


@pytest.mark.django_db
def test_cdn_detach_keeps_the_route_until_the_distribution_is_gone(fixtures):
    from api.models.custom_domain_route import CustomDomainRoute

    infra, _env, app, _session = fixtures
    route = CustomDomainRoute.objects.create(
        infrastructure_id=infra.id, application_id=app.id, hostname="app.example.com", cert_arn=CERT,
        host_forward_rule_arn="arn:rule", routing_mode="cdn", distribution_id="E1",
        distribution_domain="d1.cloudfront.net",
    )
    with patch("aws.cloudfront.CloudFrontClient.teardown", return_value=False):
        assert routing.detach_custom_domain(infra.id, "app.example.com") is False
    route.refresh_from_db()
    assert route.host_forward_rule_arn == ""
    with patch("aws.cloudfront.CloudFrontClient.teardown", return_value=True):
        assert routing.detach_custom_domain(infra.id, "app.example.com") is True
    assert not CustomDomainRoute.objects.exists()


@pytest.mark.django_db
def test_attach_defaults_to_the_alb_mode(fixtures):
    from api.models.custom_domain_route import CustomDomainRoute

    infra, _env, app, _session = fixtures
    with patch.object(routing, "_resolve_https_listener", side_effect=routing.CustomDomainNotReady("no 443")), \
            pytest.raises(routing.CustomDomainNotReady):
        routing.attach_custom_domain(infrastructure_id=infra.id, application_id=app.id,
                                     hostname="app.example.com", cert_arn=CERT)
    assert not CustomDomainRoute.objects.exists()
