import hashlib
import logging
import os
import re
import threading

from botocore.exceptions import ClientError
from shared.aws.cost_tags import TAG_INFRA_KEY

from aws.tags import TAG_APP_ID_KEY, as_key_value_tags

logger = logging.getLogger(__name__)

_TARGET_GROUP_NAME_LIMIT = 32


class TargetGroupOwnershipMismatch(RuntimeError):
    def __init__(self, target_group_arn: str, name: str):
        super().__init__(
            f"Target group {name!r} (ARN: {target_group_arn}) already exists in your "
            "AWS account but is not tagged for this application/infrastructure, so "
            "Launchpad refused to reuse it. Delete that target group yourself, or "
            "rename this application so a new one is created under a different name, "
            "then redeploy."
        )
        self.target_group_arn = target_group_arn


class SniCertificateCapExceeded(RuntimeError):
    def __init__(self, listener_arn: str):
        super().__init__(f"SNI certificate cap reached on listener {listener_arn}")
        self.listener_arn = listener_arn


_priority_locks: dict = {}
_priority_locks_lock = threading.Lock()

ORIGIN_VERIFY_HEADER = 'X-Launchpad-Origin-Verify'

_HOST_REDIRECT_PRIORITY_FLOOR = 1
_PATH_RULE_PRIORITY_FLOOR = 1000


def _get_listener_lock(listener_arn: str) -> threading.Lock:
    with _priority_locks_lock:
        if listener_arn not in _priority_locks:
            _priority_locks[listener_arn] = threading.Lock()
        return _priority_locks[listener_arn]

class ALBClient:
    def __init__(self, session):
        self.client = session.client('elbv2')
        self.health_check_interval = int(os.environ.get('ALB_HEALTH_CHECK_INTERVAL', '15'))
        self.health_check_timeout = int(os.environ.get('ALB_HEALTH_CHECK_TIMEOUT', '5'))
        self.healthy_threshold = int(os.environ.get('ALB_HEALTHY_THRESHOLD', '2'))
        self.unhealthy_threshold = int(os.environ.get('ALB_UNHEALTHY_THRESHOLD', '3'))
    
    def create_target_group(self, name, vpc_id, port=80, tags=None, health_check_path='/'):
        try:
            response = self.client.create_target_group(
                Name=name,
                Protocol='HTTP',
                Port=port,
                VpcId=vpc_id,
                TargetType='ip',
                HealthCheckEnabled=True,
                HealthCheckPath=health_check_path,
                HealthCheckIntervalSeconds=self.health_check_interval,
                HealthCheckTimeoutSeconds=self.health_check_timeout,
                HealthyThresholdCount=self.healthy_threshold,
                UnhealthyThresholdCount=self.unhealthy_threshold,
                Matcher={'HttpCode': '200-499'},
                **({'Tags': as_key_value_tags(tags)} if tags else {}),
            )
            target_group_arn = response['TargetGroups'][0]['TargetGroupArn']
        except self.client.exceptions.DuplicateTargetGroupNameException:
            logger.warning(f"Target group {name} already exists, fetching ARN")
            response = self.client.describe_target_groups(Names=[name])
            tg = response['TargetGroups'][0]
            if tg['VpcId'] != vpc_id:
                logger.warning(f"Existing TG {name} is in VPC {tg['VpcId']}, not {vpc_id} — creating with a VPC-discriminated name")
                unique_name = self._vpc_discriminated_name(name, vpc_id, tags)
                return self.create_target_group(unique_name, vpc_id, port, tags=tags, health_check_path=health_check_path)
            target_group_arn = tg['TargetGroupArn']

        if tags:
            self._verify_target_group_ownership(target_group_arn, name, tags)
        return target_group_arn

    def _vpc_discriminated_name(self, name: str, vpc_id: str, tags: dict | None) -> str:
        tags = tags or {}
        seed = f"{tags.get(TAG_INFRA_KEY, name)}:{tags.get(TAG_APP_ID_KEY, name)}:{vpc_id}"
        digest = hashlib.sha256(seed.encode()).hexdigest()[:8]
        suffix = f"-{digest}-tg"
        slug_source = name.removesuffix('-tg')
        slug = re.sub(r'[^a-z0-9-]', '-', slug_source.lower()).strip('-') or "app"
        max_slug_len = _TARGET_GROUP_NAME_LIMIT - len(suffix)
        return f"{slug[:max_slug_len]}{suffix}"

    def _verify_target_group_ownership(self, target_group_arn: str, name: str, expected_tags: dict,
                                       retries: int = 2, backoff_seconds: float = 0.1):
        import time

        attempts = retries + 1
        actual: dict = {}
        for attempt in range(attempts):
            response = self.client.describe_tags(ResourceArns=[target_group_arn])
            descriptions = response.get('TagDescriptions') or []
            actual = {t['Key']: t['Value'] for t in descriptions[0]['Tags']} if descriptions else {}
            if all(actual.get(key) == value for key, value in expected_tags.items()):
                return
            if attempt < attempts - 1:
                time.sleep(backoff_seconds * (attempt + 1))
        raise TargetGroupOwnershipMismatch(target_group_arn, name)

    def modify_target_group(self, target_group_arn, health_check_path):
        self.client.modify_target_group(
            TargetGroupArn=target_group_arn,
            HealthCheckPath=health_check_path,
        )
        logger.info(f"Updated health check path for {target_group_arn} to {health_check_path}")

    def _create_rule_with_retry(self, listener_arn, conditions, actions, tags=None, floor=1):
        with _get_listener_lock(listener_arn):
            priority = self.get_next_priority(listener_arn, floor=floor)
            try:
                response = self.client.create_rule(
                    ListenerArn=listener_arn, Conditions=conditions, Actions=actions,
                    Priority=priority, **({'Tags': as_key_value_tags(tags)} if tags else {}),
                )
                logger.info(f"Created listener rule with priority {priority}")
            except self.client.exceptions.PriorityInUseException:
                priority = self.get_next_priority(listener_arn, floor=floor)
                response = self.client.create_rule(
                    ListenerArn=listener_arn, Conditions=conditions, Actions=actions,
                    Priority=priority, **({'Tags': as_key_value_tags(tags)} if tags else {}),
                )
                logger.info(f"Created listener rule with priority {priority} (retry)")
        return response['Rules'][0]['RuleArn']

    def create_listener_rule(self, listener_arn, target_group_arn, path_pattern, priority, tags=None,
                             origin_verify=None):
        import time
        patterns = path_pattern if isinstance(path_pattern, list) else [path_pattern]
        conditions = [{'Field': 'path-pattern', 'Values': patterns}]
        if origin_verify:
            conditions.append({
                'Field': 'http-header',
                'HttpHeaderConfig': {'HttpHeaderName': ORIGIN_VERIFY_HEADER, 'Values': [origin_verify]},
            })
        rule_arn = self._create_rule_with_retry(
            listener_arn,
            conditions=conditions,
            actions=[{'Type': 'forward', 'TargetGroupArn': target_group_arn}],
            tags=tags,
            floor=_PATH_RULE_PRIORITY_FLOOR,
        )

        propagation_delay = int(os.environ.get('ALB_RULE_PROPAGATION_DELAY', '5'))
        logger.info(f"Waiting {propagation_delay} seconds for listener rule to propagate...")
        time.sleep(propagation_delay)
        return rule_arn

    def create_host_forward_rule(self, listener_arn, target_group_arn, hostname, tags=None, origin_verify=None):
        conditions = [{'Field': 'host-header', 'Values': [hostname]}]
        if origin_verify:
            conditions.append({
                'Field': 'http-header',
                'HttpHeaderConfig': {'HttpHeaderName': ORIGIN_VERIFY_HEADER, 'Values': [origin_verify]},
            })
        return self._create_rule_with_retry(
            listener_arn,
            conditions=conditions,
            actions=[{'Type': 'forward', 'TargetGroupArn': target_group_arn}],
            tags=tags,
        )

    def _reclaim_path_rules_below_floor(self, listener_arn):
        with _get_listener_lock(listener_arn):
            existing_rules = self.client.describe_rules(ListenerArn=listener_arn).get('Rules', [])
            used_priorities = {
                int(r['Priority']) for r in existing_rules if r['Priority'] != 'default'
            }
            violators = [
                r for r in existing_rules
                if r['Priority'] != 'default' and int(r['Priority']) < _PATH_RULE_PRIORITY_FLOOR
                and any(c.get('Field') == 'path-pattern' for c in r.get('Conditions', []))
            ]
            if not violators:
                return
            new_priorities = []
            next_priority = _PATH_RULE_PRIORITY_FLOOR
            for rule in violators:
                while next_priority in used_priorities:
                    next_priority += 1
                new_priorities.append({'RuleArn': rule['RuleArn'], 'Priority': next_priority})
                used_priorities.add(next_priority)
            self.client.set_rule_priorities(RulePriorities=new_priorities)
            logger.info(
                f"Reclaimed {len(violators)} path rule(s) below priority "
                f"{_PATH_RULE_PRIORITY_FLOOR} on {listener_arn}"
            )

    def create_host_redirect_rule(self, listener_arn, hostname, tags=None):
        self._reclaim_path_rules_below_floor(listener_arn)
        return self._create_rule_with_retry(
            listener_arn,
            conditions=[{'Field': 'host-header', 'Values': [hostname]}],
            actions=[{
                'Type': 'redirect',
                'RedirectConfig': {
                    'Protocol': 'HTTPS', 'Port': '443', 'StatusCode': 'HTTP_301',
                    'Host': '#{host}', 'Path': '/#{path}', 'Query': '#{query}',
                },
            }],
            tags=tags,
            floor=_HOST_REDIRECT_PRIORITY_FLOOR,
        )

    def ensure_host_redirect_rule(self, listener_arn, dns_label, base_domain, tags=None):
        self._reclaim_path_rules_below_floor(listener_arn)
        wildcard_host = f"*.{dns_label}.{base_domain}"
        with _get_listener_lock(listener_arn):
            existing_rules = self.client.describe_rules(ListenerArn=listener_arn).get('Rules', [])
            for rule in existing_rules:
                for condition in rule.get('Conditions', []):
                    if condition.get('Field') == 'host-header' and wildcard_host in condition.get('Values', []):
                        if rule.get('Priority') != '1':
                            self._reprioritize_to_one(listener_arn, rule['RuleArn'], existing_rules)
                        return rule['RuleArn']

            priority = self.get_next_priority(listener_arn)
            response = self.client.create_rule(
                ListenerArn=listener_arn,
                Conditions=[{'Field': 'host-header', 'Values': [wildcard_host]}],
                Actions=[{
                    'Type': 'redirect',
                    'RedirectConfig': {
                        'Protocol': 'HTTPS', 'Port': '443', 'StatusCode': 'HTTP_301',
                        'Host': '#{host}', 'Path': '/#{path}', 'Query': '#{query}',
                    },
                }],
                Priority=priority,
                **({'Tags': as_key_value_tags(tags)} if tags else {}),
            )
            new_rule_arn = response['Rules'][0]['RuleArn']

            if priority != 1:
                self._reprioritize_to_one(listener_arn, new_rule_arn, existing_rules)

        return new_rule_arn

    def _reprioritize_to_one(self, listener_arn, rule_arn, existing_rules):
        rule_at_1 = next(
            (r for r in existing_rules if r.get('Priority') == '1' and r['RuleArn'] != rule_arn), None,
        )
        priorities = [{'RuleArn': rule_arn, 'Priority': 1}]
        if rule_at_1 is not None:
            is_path_rule = any(c.get('Field') == 'path-pattern' for c in rule_at_1.get('Conditions', []))
            displaced_floor = _PATH_RULE_PRIORITY_FLOOR if is_path_rule else _HOST_REDIRECT_PRIORITY_FLOOR
            displaced_priority = self.get_next_priority(listener_arn, floor=displaced_floor)
            priorities.append({'RuleArn': rule_at_1['RuleArn'], 'Priority': displaced_priority})
        self.client.set_rule_priorities(RulePriorities=priorities)
        logger.info(f"Reseated host-redirect rule {rule_arn} to priority 1 on {listener_arn}")

    def verify_target_group_attached(self, target_group_arn, listener_arn, max_retries=None, delay=None):
        if max_retries is None:
            max_retries = int(os.environ.get('ALB_VERIFY_MAX_RETRIES', '10'))
        if delay is None:
            delay = int(os.environ.get('ALB_VERIFY_DELAY', '2'))
        import time
        for attempt in range(max_retries):
            try:
                response = self.client.describe_rules(ListenerArn=listener_arn)
                for rule in response.get('Rules', []):
                    for action in rule.get('Actions', []):
                        if action.get('TargetGroupArn') == target_group_arn:
                            logger.info(f"Target group {target_group_arn} is attached via listener rule")
                            return True
                
                logger.warning(f"Target group not in listener rules yet, attempt {attempt + 1}/{max_retries}")
                time.sleep(delay)
            except Exception as e:
                logger.error(f"Error verifying target group: {e}")
                time.sleep(delay)
        raise Exception(f"Target group {target_group_arn} not attached to listener after {max_retries} attempts")
    
    def get_listener_arn(self, alb_arn, port=80):
        response = self.client.describe_listeners(LoadBalancerArn=alb_arn)
        for listener in response.get('Listeners', []):
            if listener.get('Port') == port:
                return listener['ListenerArn']
        return None
    
    def get_next_priority(self, listener_arn, floor=1):
        response = self.client.describe_rules(ListenerArn=listener_arn)
        priorities = [int(rule['Priority']) for rule in response['Rules'] if rule['Priority'] != 'default']
        used = set(priorities)
        priority = floor
        while priority in used:
            priority += 1
        return priority

    def delete_rule(self, rule_arn):
        try:
            self.client.delete_rule(RuleArn=rule_arn)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "RuleNotFound":
                raise
            logger.info(f"Listener rule {rule_arn} already gone, nothing to delete")

    def count_listener_certificates(self, listener_arn) -> int:
        count = 0
        paginator_token = None
        while True:
            kwargs = {"ListenerArn": listener_arn}
            if paginator_token:
                kwargs["Marker"] = paginator_token
            response = self.client.describe_listener_certificates(**kwargs)
            count += sum(1 for c in response.get("Certificates", []) if not c.get("IsDefault"))
            paginator_token = response.get("NextMarker")
            if not paginator_token:
                return count

    def has_listener_certificate(self, listener_arn, cert_arn) -> bool:
        paginator_token = None
        while True:
            kwargs = {"ListenerArn": listener_arn}
            if paginator_token:
                kwargs["Marker"] = paginator_token
            response = self.client.describe_listener_certificates(**kwargs)
            if any(c.get("CertificateArn") == cert_arn for c in response.get("Certificates", [])):
                return True
            paginator_token = response.get("NextMarker")
            if not paginator_token:
                return False

    def add_listener_certificate(self, listener_arn, cert_arn):
        try:
            self.client.add_listener_certificates(
                ListenerArn=listener_arn, Certificates=[{"CertificateArn": cert_arn}],
            )
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "TooManyCertificates":
                raise SniCertificateCapExceeded(listener_arn) from e
            raise

    def remove_listener_certificate(self, listener_arn, cert_arn):
        try:
            self.client.remove_listener_certificates(
                ListenerArn=listener_arn, Certificates=[{"CertificateArn": cert_arn}],
            )
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "ListenerNotFound":
                raise
            logger.info(f"Listener {listener_arn} already gone, nothing to detach {cert_arn} from")
