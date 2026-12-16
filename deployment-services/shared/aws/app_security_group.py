import hashlib
import logging

from shared.tag_contract import tags_for

logger = logging.getLogger(__name__)


def app_security_group_name(infra_id) -> str:
    infra_id = str(infra_id)
    suffix = hashlib.md5(infra_id.encode()).hexdigest()[:8]
    return f"infra-{infra_id[:8]}-{suffix}-fargate-sg"


def get_or_create_app_security_group(ec2_client, infra_id, vpc_id: str) -> str:
    sg_name = app_security_group_name(infra_id)

    existing = ec2_client.describe_security_groups(
        Filters=[
            {'Name': 'vpc-id', 'Values': [vpc_id]},
            {'Name': 'group-name', 'Values': [sg_name]},
        ]
    )['SecurityGroups']

    if existing:
        sg_id = existing[0]['GroupId']
        logger.info(f"Reusing existing app security group {sg_name} ({sg_id})")
        return sg_id

    sg_id = ec2_client.create_security_group(
        GroupName=sg_name,
        Description=f"Fargate app security group for infra {infra_id}",
        VpcId=vpc_id,
        TagSpecifications=[{
            "ResourceType": "security-group",
            "Tags": [{"Key": k, "Value": v} for k, v in tags_for("aws", infra_id).items()],
        }],
    )['GroupId']
    logger.info(f"Created app security group {sg_name} ({sg_id})")
    return sg_id
