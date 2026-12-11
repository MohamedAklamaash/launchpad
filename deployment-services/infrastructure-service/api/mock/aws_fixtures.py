import hashlib
from datetime import UTC, datetime, timedelta

from api.common import naming
from shared.cloud_catalog import is_vm
from shared.enums.orchestrator import ComputeType

DEFAULT_REGION = "us-west-2"
MOCK_ACCOUNT_ID = "000000000000"
MOCK_CREDENTIAL_TTL = timedelta(hours=12)


def _suffix(infra_id) -> str:
    return naming.unique_suffix(infra_id)


def _hex_id(prefix: str, infra_id, salt: str = "") -> str:
    digest = hashlib.md5(f"{infra_id}:{salt}".encode()).hexdigest()
    return f"{prefix}-{digest[:17]}"


def _digits(seed: str, length: int) -> str:
    return str(int(hashlib.sha256(seed.encode()).hexdigest(), 16))[:length]


def _alnum(seed: str, length: int) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()[:length]


def _alb_dns(infra_id, region: str) -> str:
    return f"lp-{_suffix(infra_id)}-alb-{_digits(f'alb:{infra_id}', 10)}.{region}.elb.amazonaws.com"


def _database_host(db, region: str, suffix: str) -> str:
    name = f"lp-{db.name}-{suffix}"
    if db.engine == "redis":
        return f"master.{name}.{_alnum(f'cache:{db.id}', 6)}.{region}.cache.amazonaws.com"
    if db.engine == "docdb":
        return f"{name}.cluster-{_alnum(f'docdb:{db.id}', 12)}.{region}.docdb.amazonaws.com"
    return f"{name}.{_alnum(f'rds:{db.id}', 12)}.{region}.rds.amazonaws.com"


def resolve_region(infra) -> str:
    metadata = infra.metadata or {}
    return metadata.get("aws_region") or DEFAULT_REGION


def synthesize_assumed_role_metadata(infra) -> dict:
    suffix = _suffix(infra.id)
    expiration = datetime.now(UTC) + MOCK_CREDENTIAL_TTL
    account_id = infra.code or MOCK_ACCOUNT_ID
    return {
        "aws_access_key_id": f"ASIAMOCK{suffix.upper()}",
        "aws_secret_access_key": f"mock-secret-{suffix}",
        "aws_session_token": f"mock-session-token-{suffix}",
        "assumed_role_arn": (
            f"arn:aws:sts::{account_id}:assumed-role/LaunchpadDeploymentRole/launchpad-{infra.id}"
        ),
        "expiration": expiration.isoformat(),
        "is_mock": True,
    }


_MOCK_ENGINE_PORT = {"postgres": 5432, "mysql": 3306, "redis": 6379, "docdb": 27017}


def synthesize_database_outputs(db, region: str = DEFAULT_REGION, account_id: str = MOCK_ACCOUNT_ID) -> dict:
    mod = db.module_name()
    suffix = _suffix(db.environment_id)
    port = _MOCK_ENGINE_PORT[db.engine]
    host = _database_host(db, region, suffix)
    secret_arn = f"arn:aws:secretsmanager:{region}:{account_id}:secret:launchpad/{db.name}-{suffix}"
    return {
        f"{mod}_endpoint": host,
        f"{mod}_port": port,
        f"{mod}_secret_arn": secret_arn,
    }


def _build_outputs(env_name: str, account_id: str) -> dict:
    return {
        "build_project": f"{env_name}-build",
        "build_source_bucket": f"{env_name}-build-src-{account_id}",
        "build_log_group": f"/launchpad/build/{env_name}",
    }


def synthesize_cdn_outputs(infra) -> dict:
    distribution = "E" + _alnum(f"cdn:{infra.id}", 13).upper()
    return {
        "app_domain": f"d{_alnum(f'cdn-domain:{infra.id}', 13)}.cloudfront.net",
        "cdn_distribution_id": distribution,
        "origin_verify_header": _alnum(f"origin-verify:{infra.id}", 48),
    }


def synthesize_environment_outputs(infra, region: str, compute_type) -> dict:
    suffix = _suffix(infra.id)
    account_id = infra.code or MOCK_ACCOUNT_ID
    env_name = naming.environment_name(infra.id)
    if is_vm(compute_type):
        octets = hashlib.sha256(f"ip:{infra.id}".encode()).digest()[:3]
        ip = f"3.{octets[0]}.{octets[1]}.{max(octets[2], 1)}"
        zone = "compute-1" if region == "us-east-1" else f"{region}.compute"
        return {
            "vpc_id": _hex_id("vpc", infra.id, "vpc"),
            "cluster_arn": f"arn:aws:ec2:{region}:{account_id}:instance/{_hex_id('i', infra.id, 'vm')}",
            "alb_dns": f"ec2-{ip.replace('.', '-')}.{zone}.amazonaws.com",
            "ecr_repository_url": f"{account_id}.dkr.ecr.{region}.amazonaws.com/{env_name}",
            "alb_arn": None,
            "alb_security_group_id": None,
            "target_group_arn": None,
            "ecs_task_execution_role_arn": None,
        }
    if compute_type == ComputeType.EKS:
        return {
            "vpc_id": _hex_id("vpc", infra.id, "vpc"),
            "cluster_arn": f"arn:aws:eks:{region}:{account_id}:cluster/{env_name}",
            "alb_dns": _alb_dns(infra.id, region),
            "ecr_repository_url": f"{account_id}.dkr.ecr.{region}.amazonaws.com/{env_name}",
            "alb_arn": None,
            "alb_security_group_id": None,
            "target_group_arn": None,
            "ecs_task_execution_role_arn": None,
            **_build_outputs(env_name, account_id),
        }
    return {
        "vpc_id": _hex_id("vpc", infra.id, "vpc"),
        "cluster_arn": f"arn:aws:ecs:{region}:{account_id}:cluster/{env_name}-cluster",
        "alb_arn": (
            f"arn:aws:elasticloadbalancing:{region}:{account_id}:loadbalancer/app/{env_name}-alb/{suffix}"
        ),
        "alb_dns": _alb_dns(infra.id, region),
        "alb_security_group_id": _hex_id("sg", infra.id, "albsg"),
        "target_group_arn": (
            f"arn:aws:elasticloadbalancing:{region}:{account_id}:targetgroup/{env_name}-tg/{suffix}"
        ),
        "ecr_repository_url": f"{account_id}.dkr.ecr.{region}.amazonaws.com/{env_name}",
        "ecs_task_execution_role_arn": (
            f"arn:aws:iam::{account_id}:role/{env_name}-ecs-task-execution"
        ),
        **_build_outputs(env_name, account_id),
    }
