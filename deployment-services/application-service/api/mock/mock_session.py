import hashlib

from botocore.exceptions import ClientError

DEFAULT_REGION = "us-west-2"
MOCK_ACCOUNT_ID = "000000000000"


def _suffix(value: str) -> str:
    return hashlib.md5(value.encode()).hexdigest()[:8]


def _hex_resource_id(prefix: str, seed: str) -> str:
    return f"{prefix}-{hashlib.md5(seed.encode()).hexdigest()[:17]}"


def _hex_infra_id(prefix: str, infra_id: str, salt: str = "") -> str:
    return f"{prefix}-{hashlib.md5(f'{infra_id}:{salt}'.encode()).hexdigest()[:17]}"


def mock_eks_alb_dns(infra_id: str, region: str) -> str:
    return f"mock-eks-alb-{_suffix(str(infra_id))}.{region}.elb.amazonaws.com"


def mock_eks_alb_arn(infra_id: str, region: str, account_id: str) -> str:
    return f"arn:aws:elasticloadbalancing:{region}:{account_id}:loadbalancer/app/mock-eks-alb/{_suffix(str(infra_id))}"


class _MockClientExceptions:
    def __init__(self, service: str):
        self._service = service
        self._cache: dict = {}

    def __getattr__(self, name: str):
        if name not in self._cache:
            self._cache[name] = type(name, (ClientError,), {"__init__": _benign_client_error_init})
        return self._cache[name]


def _benign_client_error_init(self, *args, **kwargs):
    Exception.__init__(self, *args)


class _MockMeta:
    def __init__(self, region: str):
        self.region_name = region


class _MockPaginator:
    def paginate(self, **kwargs):
        return iter(())


class MockClient:
    def __init__(self, service: str, region: str, account_id: str, deleted_services: set,
                 listener_rules: dict, infra_id: str | None = None, listener_certificates: dict | None = None,
                 target_groups: dict | None = None, service_deployments: dict | None = None):
        self._service = service
        self._region = region
        self._account_id = account_id
        self._infra_id = infra_id
        self._deleted_services = deleted_services
        self._listener_rules = listener_rules
        self._listener_certificates = listener_certificates if listener_certificates is not None else {}
        self._target_groups = target_groups if target_groups is not None else {}
        self._service_deployments = service_deployments if service_deployments is not None else {}
        self.meta = _MockMeta(region)
        self.exceptions = _MockClientExceptions(service)

    def get_paginator(self, _name: str):
        return _MockPaginator()

    def _arn(self, resource: str) -> str:
        return f"arn:aws:{self._service}:{self._region}:{self._account_id}:{resource}"

    def register_task_definition(self, **kwargs):
        family = kwargs.get("family", "app")
        return {"taskDefinition": {"taskDefinitionArn": self._arn(f"task-definition/{family}:1")}}

    def deregister_task_definition(self, **kwargs):
        return {"taskDefinition": {"taskDefinitionArn": kwargs.get("taskDefinition", "")}}

    def delete_task_definitions(self, **kwargs):
        return {"taskDefinitions": [], "failures": []}

    def describe_services(self, **kwargs):
        services = kwargs.get("services", [])
        descriptions = []
        for service in services:
            name = str(service).split("/")[-1]
            deleted = name in self._deleted_services
            running = 0 if deleted else 1
            desired = 0 if deleted else 1
            deployments = self._service_deployments.get(name) if not deleted else None
            if deployments is None:
                deployments = [
                    {
                        "status": "PRIMARY", "rolloutState": "COMPLETED", "failedTasks": 0,
                        "runningCount": running, "desiredCount": desired,
                    }
                ]
            descriptions.append(
                {
                    "serviceName": name,
                    "serviceArn": self._arn(f"service/{name}"),
                    "status": "INACTIVE" if deleted else "ACTIVE",
                    "runningCount": running,
                    "desiredCount": desired,
                    "deployments": deployments,
                }
            )
        return {"services": descriptions}

    def create_service(self, **kwargs):
        name = kwargs.get("serviceName", "app-service")
        for lb in kwargs.get("loadBalancers") or []:
            tg_arn = lb.get("targetGroupArn")
            if tg_arn and not self._target_group_load_balancer_arns(tg_arn):
                raise self.exceptions.InvalidParameterException(
                    f"The target group with targetGroupArn {tg_arn} does not have an "
                    "associated load balancer"
                )
        self._deleted_services.discard(name)
        return {"service": {"serviceArn": self._arn(f"service/{name}"), "serviceName": name}}

    def update_service(self, **kwargs):
        service = str(kwargs.get("service", "app-service")).split("/")[-1]
        if service in self._deleted_services:
            raise self.exceptions.ServiceNotFoundException(
                f"Service not found: {service}"
            )
        return {"service": {"serviceArn": self._arn(f"service/{service}"), "serviceName": service}}

    def delete_service(self, **kwargs):
        service = str(kwargs.get("service", "")).split("/")[-1]
        if service:
            self._deleted_services.add(service)
        return {"service": {"status": "DRAINING"}}

    def create_target_group(self, **kwargs):
        name = kwargs.get("Name", "tg")
        if name in self._target_groups:
            raise self.exceptions.DuplicateTargetGroupNameException(
                f"A target group with the same name '{name}' already exists"
            )
        vpc_id = kwargs.get("VpcId", self._mock_vpc_id)
        tags = {t["Key"]: t["Value"] for t in kwargs.get("Tags", [])}
        arn = self._arn(f"targetgroup/{name}/{_suffix(name)}")
        self._target_groups[name] = {"arn": arn, "vpc_id": vpc_id, "tags": tags}
        return {
            "TargetGroups": [
                {
                    "TargetGroupArn": arn,
                    "TargetGroupName": name,
                    "VpcId": vpc_id,
                }
            ]
        }

    def describe_target_groups(self, **kwargs):
        arns = kwargs.get("TargetGroupArns") or []
        names = kwargs.get("Names") or []
        groups = []
        for arn in arns:
            groups.append({
                "TargetGroupArn": arn, "VpcId": self._mock_vpc_id,
                "LoadBalancerArns": self._target_group_load_balancer_arns(arn),
            })
        for name in names:
            existing = self._target_groups.get(name)
            if existing:
                groups.append({
                    "TargetGroupArn": existing["arn"], "TargetGroupName": name,
                    "VpcId": existing["vpc_id"],
                    "LoadBalancerArns": self._target_group_load_balancer_arns(existing["arn"]),
                })
            else:
                groups.append(
                    {
                        "TargetGroupArn": self._arn(f"targetgroup/{name}/{_suffix(name)}"),
                        "TargetGroupName": name,
                        "VpcId": self._mock_vpc_id,
                        "LoadBalancerArns": [],
                    }
                )
        return {"TargetGroups": groups}

    def _target_group_load_balancer_arns(self, target_group_arn: str) -> list:
        for rules in self._listener_rules.values():
            for rule in rules:
                for action in rule.get("Actions", []):
                    if action.get("Type") == "forward" and action.get("TargetGroupArn") == target_group_arn:
                        return [self._arn("loadbalancer/app/mock-alb/attached")]
        return []

    def describe_tags(self, **kwargs):
        arns = kwargs.get("ResourceArns") or []
        by_arn = {tg["arn"]: tg["tags"] for tg in self._target_groups.values()}
        return {
            "TagDescriptions": [
                {"ResourceArn": arn, "Tags": [{"Key": k, "Value": v} for k, v in by_arn.get(arn, {}).items()]}
                for arn in arns
            ]
        }

    def delete_target_group(self, **kwargs):
        arn = kwargs.get("TargetGroupArn")
        stale = [name for name, tg in self._target_groups.items() if tg["arn"] == arn]
        for name in stale:
            del self._target_groups[name]
        return {}

    def modify_target_group(self, **kwargs):
        return {"TargetGroups": [{"TargetGroupArn": kwargs.get("TargetGroupArn", "")}]}

    def describe_load_balancers(self, **kwargs):
        if kwargs.get("Marker") or not self._infra_id:
            return {"LoadBalancers": []}
        return {"LoadBalancers": [{
            "LoadBalancerArn": mock_eks_alb_arn(self._infra_id, self._region, self._account_id),
            "DNSName": mock_eks_alb_dns(self._infra_id, self._region),
        }]}

    def describe_listeners(self, **kwargs):
        lb_arn = kwargs.get("LoadBalancerArn", "alb")
        return {"Listeners": [
            {"ListenerArn": self._arn(f"listener/app/{_suffix(lb_arn)}/80"), "Port": 80},
            {"ListenerArn": self._arn(f"listener/app/{_suffix(lb_arn)}/443"), "Port": 443},
        ]}

    def describe_rules(self, **kwargs):
        listener_arn = kwargs.get("ListenerArn", "listener")
        default = {"RuleArn": self._arn("listener-rule/default"), "Priority": "default", "Actions": [], "Conditions": []}
        return {"Rules": self._listener_rules.get(listener_arn, []) + [default]}

    def create_rule(self, **kwargs):
        listener_arn = kwargs.get("ListenerArn", "listener")
        rule = {
            "RuleArn": self._arn(f"listener-rule/{_suffix(str(kwargs))}"),
            "Priority": str(kwargs.get("Priority", 1)),
            "Actions": kwargs.get("Actions", []),
            "Conditions": kwargs.get("Conditions", []),
        }
        self._listener_rules.setdefault(listener_arn, []).append(rule)
        return {"Rules": [rule]}

    def delete_rule(self, **kwargs):
        rule_arn = kwargs.get("RuleArn")
        for rules in self._listener_rules.values():
            rules[:] = [r for r in rules if r["RuleArn"] != rule_arn]
        return {}

    def create_distribution_with_tags(self, **kwargs):
        config = kwargs["DistributionConfigWithTags"]["DistributionConfig"]
        seed = _suffix(config["CallerReference"])
        return {"Distribution": {"Id": f"E{seed.upper()}", "DomainName": f"d{seed}.cloudfront.net",
                                 "Status": "InProgress"}}

    def get_distribution_config(self, **kwargs):
        raise ClientError({"Error": {"Code": "NoSuchDistribution", "Message": "demo"}}, "GetDistributionConfig")

    def describe_listener_certificates(self, **kwargs):
        listener_arn = kwargs.get("ListenerArn", "listener")
        return {"Certificates": list(self._listener_certificates.get(listener_arn, []))}

    def add_listener_certificates(self, **kwargs):
        listener_arn = kwargs.get("ListenerArn", "listener")
        certs = self._listener_certificates.setdefault(listener_arn, [])
        for cert in kwargs.get("Certificates", []):
            if not any(c["CertificateArn"] == cert["CertificateArn"] for c in certs):
                certs.append({"CertificateArn": cert["CertificateArn"], "IsDefault": False})
        return {}

    def remove_listener_certificates(self, **kwargs):
        listener_arn = kwargs.get("ListenerArn", "listener")
        arns = {c["CertificateArn"] for c in kwargs.get("Certificates", [])}
        certs = self._listener_certificates.get(listener_arn, [])
        certs[:] = [c for c in certs if c["CertificateArn"] not in arns]
        return {}

    def set_rule_priorities(self, **kwargs):
        by_arn = {p["RuleArn"]: str(p["Priority"]) for p in kwargs.get("RulePriorities", [])}
        updated = []
        for rules in self._listener_rules.values():
            for rule in rules:
                if rule["RuleArn"] in by_arn:
                    rule["Priority"] = by_arn[rule["RuleArn"]]
                    updated.append(rule)
        return {"Rules": updated}

    def describe_target_health(self, **kwargs):
        return {"TargetHealthDescriptions": [{"TargetHealth": {"State": "healthy"}}]}

    def describe_images(self, **kwargs):
        details = []
        for image_id in kwargs.get("imageIds") or []:
            tag, digest = image_id.get("imageTag"), image_id.get("imageDigest")
            if not tag and not digest:
                continue
            details.append({
                "imageTags": [tag] if tag else [],
                "imageDigest": digest or f"sha256:{hashlib.sha256(tag.encode()).hexdigest()}",
            })
        return {"imageDetails": details}

    def put_lifecycle_policy(self, **kwargs):
        return {
            "repositoryName": kwargs.get("repositoryName", "repo"),
            "lifecyclePolicyText": kwargs.get("lifecyclePolicyText", ""),
        }

    def create_log_group(self, **kwargs):
        return {}

    def delete_log_group(self, **kwargs):
        return {}

    def list_tasks(self, **kwargs):
        cluster_name = str(kwargs.get("cluster", "cluster")).split("/")[-1]
        service_name = kwargs.get("serviceName") or kwargs.get("family", "")
        desired_status = kwargs.get("desiredStatus", "RUNNING")
        if not service_name or service_name in self._deleted_services:
            return {"taskArns": []}
        task_id = hashlib.md5(f"{cluster_name}:{service_name}:{desired_status}".encode()).hexdigest()
        return {"taskArns": [self._arn(f"task/{cluster_name}/{task_id}")]}

    def describe_tasks(self, **kwargs):
        from datetime import datetime, timedelta, timezone

        arns = kwargs.get("tasks", [])
        now = datetime.now(timezone.utc)
        return {
            "tasks": [
                {
                    "taskArn": arn, "stoppedAt": now - timedelta(seconds=index),
                    "startedAt": now - timedelta(seconds=index + 30), "lastStatus": "STOPPED",
                    "containers": [{"exitCode": 0}],
                }
                for index, arn in enumerate(arns)
            ]
        }

    def stop_task(self, **kwargs):
        return {"task": {"taskArn": kwargs.get("task", "")}}

    def list_task_definitions(self, **kwargs):
        family = kwargs.get("familyPrefix", "app")
        return {"taskDefinitionArns": [self._arn(f"task-definition/{family}:1")]}

    def create_schedule_group(self, **kwargs):
        return {"ScheduleGroupArn": self._arn(f"schedule-group/{kwargs.get('Name', 'group')}")}

    def delete_schedule_group(self, **kwargs):
        return {}

    def create_schedule(self, **kwargs):
        return {"ScheduleArn": self._arn(f"schedule/{kwargs.get('GroupName', 'default')}/{kwargs.get('Name', '')}")}

    def update_schedule(self, **kwargs):
        return self.create_schedule(**kwargs)

    def delete_schedule(self, **kwargs):
        return {}

    def create_role(self, **kwargs):
        return {"Role": {"RoleName": kwargs.get("RoleName", ""), "Arn": f"arn:aws:iam::{self._account_id}:role/{kwargs.get('RoleName', '')}"}}

    def get_role(self, **kwargs):
        return self.create_role(**kwargs)

    def put_role_policy(self, **kwargs):
        return {}

    def delete_role_policy(self, **kwargs):
        return {}

    def delete_role(self, **kwargs):
        return {}

    def filter_log_events(self, **kwargs):
        streams = kwargs.get("logStreamNames") or []
        start_time = kwargs.get("startTime", 0)
        end_time = kwargs.get("endTime", 2**63 - 1)
        limit = kwargs.get("limit", 10000)
        events = []
        for stream in streams:
            base_ts = max(start_time, end_time - 2000)
            for offset, message in enumerate((
                f"[mock] {stream} started",
                "DATABASE_URL=postgres://app:mock-fake-password@db.internal:5432/app connected",
            )):
                ts = min(end_time, base_ts + offset)
                if start_time <= ts <= end_time:
                    event_id = hashlib.md5(f"{stream}:{ts}:{offset}".encode()).hexdigest()
                    events.append({
                        "logStreamName": stream, "timestamp": ts, "message": message,
                        "ingestionTime": ts, "eventId": event_id,
                    })
        return {"events": events[:limit]}

    def describe_subnets(self, **kwargs):
        subnets = [
            {"SubnetId": _hex_resource_id("subnet", f"{self._account_id}-pub-a"),
             "CidrBlock": "10.0.0.0/24", "Tags": [{"Key": "Type", "Value": "public"}]},
            {"SubnetId": _hex_resource_id("subnet", f"{self._account_id}-pub-b"),
             "CidrBlock": "10.0.1.0/24", "Tags": [{"Key": "Type", "Value": "public"}]},
            {"SubnetId": _hex_resource_id("subnet", f"{self._account_id}-priv-a"),
             "CidrBlock": "10.0.2.0/24", "Tags": [{"Key": "Type", "Value": "private"}]},
            {"SubnetId": _hex_resource_id("subnet", f"{self._account_id}-priv-b"),
             "CidrBlock": "10.0.3.0/24", "Tags": [{"Key": "Type", "Value": "private"}]},
        ]
        for f in kwargs.get("Filters", []):
            if f.get("Name") == "tag:Type":
                wanted = set(f.get("Values", []))
                subnets = [
                    s for s in subnets
                    if any(t["Key"] == "Type" and t["Value"] in wanted for t in s["Tags"])
                ]
        return {"Subnets": subnets}

    def describe_security_groups(self, **kwargs):
        return {"SecurityGroups": []}

    def create_security_group(self, **kwargs):
        name = kwargs.get("GroupName", "sg")
        return {"GroupId": _hex_resource_id("sg", name)}

    def authorize_security_group_ingress(self, **kwargs):
        return {}

    def describe_cluster(self, **kwargs):
        name = kwargs.get("name", "cluster")
        return {
            "cluster": {
                "name": name,
                "arn": self._arn(f"cluster/{name}"),
                "endpoint": f"https://{_suffix(name)}.mock.eks.{self._region}.amazonaws.com",
                "certificateAuthority": {"data": "bW9jay1jYQ=="},
                "status": "ACTIVE",
            }
        }

    def assume_role(self, **kwargs):
        from datetime import datetime, timedelta, timezone

        return {
            "Credentials": {
                "AccessKeyId": f"ASIAMOCK{_suffix(self._account_id).upper()}",
                "SecretAccessKey": f"mock-secret-{_suffix(self._account_id)}",
                "SessionToken": f"mock-session-token-{_suffix(self._account_id)}",
                "Expiration": datetime.now(timezone.utc) + timedelta(hours=12),
            }
        }

    @property
    def _mock_vpc_id(self) -> str:
        if self._infra_id:
            return _hex_infra_id("vpc", self._infra_id, "vpc")
        return _hex_resource_id("vpc", self._account_id)

    def __getattr__(self, name: str):
        raise NotImplementedError(
            f"Mock AWS client does not implement {self._service}.{name}; "
            "add an explicit stub before routing this path through dev mode."
        )


class MockSession:
    def __init__(self, region: str, account_id: str, infra_id: str | None = None):
        self.region_name = region
        self._account_id = account_id
        self._infra_id = infra_id
        self._deleted_services: set = set()
        self._listener_rules: dict = {}
        self._listener_certificates: dict = {}
        self._target_groups: dict = {}
        self._service_deployments: dict = {}

    def client(self, service_name: str, **kwargs):
        return MockClient(
            service_name, self.region_name, self._account_id,
            self._deleted_services, self._listener_rules, infra_id=self._infra_id,
            listener_certificates=self._listener_certificates,
            target_groups=self._target_groups,
            service_deployments=self._service_deployments,
        )
