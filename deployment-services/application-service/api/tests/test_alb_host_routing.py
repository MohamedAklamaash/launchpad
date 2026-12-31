from aws.alb import ALBClient


class _FakeElbv2:
    def __init__(self):
        self.rules = []
        self.modified = []
        self._next_rule_id = 1

    def describe_rules(self, **kwargs):
        return {"Rules": [
            {"Priority": str(r["priority"]), "RuleArn": r["arn"], "Conditions": r["conditions"]}
            for r in self.rules
        ]}

    def create_rule(self, **kwargs):
        priority = kwargs["Priority"]
        arn = f"arn:aws:elasticloadbalancing:::listener-rule/{self._next_rule_id}"
        self._next_rule_id += 1
        self.rules.append({
            "priority": priority, "arn": arn,
            "conditions": kwargs["Conditions"], "actions": kwargs["Actions"],
        })
        return {"Rules": [{"RuleArn": arn}]}

    def modify_target_group(self, **kwargs):
        self.modified.append(kwargs)
        return {"TargetGroups": [{"TargetGroupArn": kwargs["TargetGroupArn"]}]}

    def set_rule_priorities(self, **kwargs):
        by_arn = {p["RuleArn"]: p["Priority"] for p in kwargs["RulePriorities"]}
        for rule in self.rules:
            if rule["arn"] in by_arn:
                rule["priority"] = by_arn[rule["arn"]]
        return {"Rules": [{"RuleArn": arn} for arn in by_arn]}

    class exceptions:
        class PriorityInUseException(Exception):
            pass


class _FakeSession:
    def __init__(self):
        self.elbv2 = _FakeElbv2()

    def client(self, name):
        assert name == "elbv2"
        return self.elbv2


def _client():
    session = _FakeSession()
    return ALBClient(session), session.elbv2


def test_host_forward_rule_forwards_to_the_target_group():
    client, elbv2 = _client()

    client.create_host_forward_rule("listener-arn", "tg-arn", "myapp.abc123.launchpad.app")

    assert len(elbv2.rules) == 1
    rule = elbv2.rules[0]
    assert rule["conditions"] == [{"Field": "host-header", "Values": ["myapp.abc123.launchpad.app"]}]
    assert rule["actions"] == [{"Type": "forward", "TargetGroupArn": "tg-arn"}]


def test_host_redirect_rule_never_forwards():
    client, elbv2 = _client()

    client.create_host_redirect_rule("listener-arn", "myapp.abc123.launchpad.app")

    assert len(elbv2.rules) == 1
    rule = elbv2.rules[0]
    assert rule["conditions"] == [{"Field": "host-header", "Values": ["myapp.abc123.launchpad.app"]}]
    action = rule["actions"][0]
    assert action["Type"] == "redirect"
    assert action["RedirectConfig"]["Protocol"] == "HTTPS"
    assert action["RedirectConfig"]["Port"] == "443"
    assert action["RedirectConfig"]["StatusCode"] == "HTTP_301"


def test_host_forward_and_redirect_rules_get_distinct_priorities_on_the_same_listener():
    client, elbv2 = _client()

    client.create_host_forward_rule("listener-arn", "tg-arn", "a.abc.launchpad.app")
    client.create_host_redirect_rule("listener-arn", "a.abc.launchpad.app")

    priorities = {r["priority"] for r in elbv2.rules}
    assert len(priorities) == 2


def test_modify_target_group_updates_health_check_path():
    client, elbv2 = _client()

    client.modify_target_group("tg-arn", "/_lp_health")

    assert elbv2.modified == [{"TargetGroupArn": "tg-arn", "HealthCheckPath": "/_lp_health"}]


def test_create_target_group_accepts_a_custom_health_check_path():
    class _FakeElbv2WithCreate(_FakeElbv2):
        def create_target_group(self, **kwargs):
            self.last_create = kwargs
            return {"TargetGroups": [{"TargetGroupArn": "tg-arn", "TargetGroupName": kwargs["Name"], "VpcId": kwargs["VpcId"]}]}

    session = _FakeSession()
    session.elbv2 = _FakeElbv2WithCreate()
    client = ALBClient(session)

    client.create_target_group("tg", "vpc-1", health_check_path="/_lp_health")

    assert session.elbv2.last_create["HealthCheckPath"] == "/_lp_health"


def test_ensure_host_redirect_rule_creates_a_wildcard_rule_at_priority_1():
    client, elbv2 = _client()

    arn = client.ensure_host_redirect_rule("listener-arn", "abc123", "launchpad.app")

    assert len(elbv2.rules) == 1
    rule = elbv2.rules[0]
    assert rule["arn"] == arn
    assert rule["priority"] == 1
    assert rule["conditions"] == [{"Field": "host-header", "Values": ["*.abc123.launchpad.app"]}]
    assert rule["actions"][0]["Type"] == "redirect"
    assert rule["actions"][0]["RedirectConfig"]["Protocol"] == "HTTPS"


def test_ensure_host_redirect_rule_is_idempotent():
    client, elbv2 = _client()

    first = client.ensure_host_redirect_rule("listener-arn", "abc123", "launchpad.app")
    second = client.ensure_host_redirect_rule("listener-arn", "abc123", "launchpad.app")

    assert first == second
    assert len(elbv2.rules) == 1


def test_ensure_host_redirect_rule_displaces_an_existing_rule_at_priority_1():
    client, elbv2 = _client()
    client._create_rule_with_retry(
        "listener-arn",
        conditions=[{"Field": "path-pattern", "Values": ["/existing*"]}],
        actions=[{"Type": "forward", "TargetGroupArn": "tg-arn"}],
    )

    redirect_arn = client.ensure_host_redirect_rule("listener-arn", "abc123", "launchpad.app")

    priorities = {r["arn"]: r["priority"] for r in elbv2.rules}
    assert priorities[redirect_arn] == 1
    other_arn = next(arn for arn in priorities if arn != redirect_arn)
    assert priorities[other_arn] != 1
    assert len({priorities[redirect_arn], priorities[other_arn]}) == 2


def test_ensure_host_redirect_rule_never_forwards():
    client, elbv2 = _client()

    client.ensure_host_redirect_rule("listener-arn", "abc123", "launchpad.app")

    assert all(rule["actions"][0]["Type"] == "redirect" for rule in elbv2.rules)


def test_ensure_host_redirect_rule_reclaims_priority_1_when_found_outranked():
    client, elbv2 = _client()

    elbv2.rules.append({
        "priority": 5, "arn": "arn:aws:elasticloadbalancing:::listener-rule/redirect",
        "conditions": [{"Field": "host-header", "Values": ["*.abc123.launchpad.app"]}],
        "actions": [{"Type": "redirect", "RedirectConfig": {"Protocol": "HTTPS"}}],
    })
    elbv2.rules.append({
        "priority": 1, "arn": "arn:aws:elasticloadbalancing:::listener-rule/path",
        "conditions": [{"Field": "path-pattern", "Values": ["/other"]}],
        "actions": [{"Type": "forward", "TargetGroupArn": "tg-other"}],
    })

    returned_arn = client.ensure_host_redirect_rule("listener-arn", "abc123", "launchpad.app")

    assert returned_arn == "arn:aws:elasticloadbalancing:::listener-rule/redirect"
    priorities = {r["arn"]: r["priority"] for r in elbv2.rules}
    assert priorities["arn:aws:elasticloadbalancing:::listener-rule/redirect"] == 1
    assert priorities["arn:aws:elasticloadbalancing:::listener-rule/path"] != 1


def test_ensure_host_redirect_rule_is_a_noop_when_already_at_priority_1():
    client, elbv2 = _client()
    client.ensure_host_redirect_rule("listener-arn", "abc123", "launchpad.app")
    set_priorities_calls_before = 0

    def _counting_set_rule_priorities(**kwargs):
        nonlocal set_priorities_calls_before
        set_priorities_calls_before += 1
        return elbv2.__class__.set_rule_priorities(elbv2, **kwargs)

    elbv2.set_rule_priorities = _counting_set_rule_priorities

    client.ensure_host_redirect_rule("listener-arn", "abc123", "launchpad.app")

    assert set_priorities_calls_before == 0


def test_create_listener_rule_uses_exact_and_prefixed_conditions_not_a_glob(monkeypatch):
    monkeypatch.setenv("ALB_RULE_PROPAGATION_DELAY", "0")
    client, elbv2 = _client()

    client.create_listener_rule("listener-arn", "tg-arn", ["/a", "/a/*"], priority=1)

    condition = elbv2.rules[0]["conditions"][0]
    assert condition == {"Field": "path-pattern", "Values": ["/a", "/a/*"]}


def test_create_listener_rule_still_accepts_a_single_string_for_backward_compatibility(monkeypatch):
    monkeypatch.setenv("ALB_RULE_PROPAGATION_DELAY", "0")
    client, elbv2 = _client()

    client.create_listener_rule("listener-arn", "tg-arn", "/legacy*", priority=1)

    assert elbv2.rules[0]["conditions"][0]["Values"] == ["/legacy*"]


def test_create_target_group_defaults_health_check_path_to_root():
    class _FakeElbv2WithCreate(_FakeElbv2):
        def create_target_group(self, **kwargs):
            self.last_create = kwargs
            return {"TargetGroups": [{"TargetGroupArn": "tg-arn", "TargetGroupName": kwargs["Name"], "VpcId": kwargs["VpcId"]}]}

    session = _FakeSession()
    session.elbv2 = _FakeElbv2WithCreate()
    client = ALBClient(session)

    client.create_target_group("tg", "vpc-1")

    assert session.elbv2.last_create["HealthCheckPath"] == "/"


def test_custom_domain_redirect_outranks_every_path_rule_created_before_it(monkeypatch):
    monkeypatch.setenv("ALB_RULE_PROPAGATION_DELAY", "0")
    client, elbv2 = _client()

    for i in range(5):
        client.create_listener_rule("listener-arn", "tg-arn", [f"/app{i}", f"/app{i}/*"], priority=1)

    redirect_arn = client.create_host_redirect_rule("listener-arn", "custom.example.com")

    redirect_priority = next(r["priority"] for r in elbv2.rules if r["arn"] == redirect_arn)
    path_priorities = [r["priority"] for r in elbv2.rules if r["arn"] != redirect_arn]
    assert path_priorities
    assert all(redirect_priority < p for p in path_priorities)


def test_path_rule_created_after_a_custom_domain_redirect_still_cannot_outrank_it(monkeypatch):
    monkeypatch.setenv("ALB_RULE_PROPAGATION_DELAY", "0")
    client, elbv2 = _client()

    redirect_arn = client.create_host_redirect_rule("listener-arn", "custom.example.com")
    client.create_listener_rule("listener-arn", "tg-arn", ["/app", "/app/*"], priority=1)

    redirect_priority = next(r["priority"] for r in elbv2.rules if r["arn"] == redirect_arn)
    path_priorities = [r["priority"] for r in elbv2.rules if r["arn"] != redirect_arn]
    assert all(redirect_priority < p for p in path_priorities)


def test_path_rules_always_floor_at_the_reserved_path_rule_priority(monkeypatch):
    monkeypatch.setenv("ALB_RULE_PROPAGATION_DELAY", "0")
    from aws.alb import _PATH_RULE_PRIORITY_FLOOR

    client, elbv2 = _client()

    client.create_listener_rule("listener-arn", "tg-arn", ["/app", "/app/*"], priority=1)

    assert elbv2.rules[0]["priority"] >= _PATH_RULE_PRIORITY_FLOOR


def test_wildcard_and_custom_domain_redirects_share_the_low_band_below_path_rules(monkeypatch):
    monkeypatch.setenv("ALB_RULE_PROPAGATION_DELAY", "0")
    client, elbv2 = _client()

    client.ensure_host_redirect_rule("listener-arn", "abc123", "launchpad.app")
    client.create_listener_rule("listener-arn", "tg-arn", ["/app", "/app/*"], priority=1)
    custom_redirect_arn = client.create_host_redirect_rule("listener-arn", "custom.example.com")

    custom_priority = next(r["priority"] for r in elbv2.rules if r["arn"] == custom_redirect_arn)
    path_priority = next(r["priority"] for r in elbv2.rules if r["conditions"][0]["Field"] == "path-pattern")
    assert custom_priority < path_priority


def _inject_legacy_path_rule(elbv2, priority, arn="arn:aws:elasticloadbalancing:::listener-rule/legacy"):
    elbv2.rules.append({
        "priority": priority, "arn": arn,
        "conditions": [{"Field": "path-pattern", "Values": ["/legacy-app", "/legacy-app/*"]}],
        "actions": [{"Type": "forward", "TargetGroupArn": "tg-legacy"}],
    })


def test_create_host_redirect_rule_reclaims_a_pre_existing_low_path_rule():
    client, elbv2 = _client()
    _inject_legacy_path_rule(elbv2, priority=2)

    redirect_arn = client.create_host_redirect_rule("listener-arn", "custom.example.com")

    from aws.alb import _PATH_RULE_PRIORITY_FLOOR
    redirect_priority = next(r["priority"] for r in elbv2.rules if r["arn"] == redirect_arn)
    legacy_priority = next(r["priority"] for r in elbv2.rules if r["arn"].endswith("legacy"))
    assert legacy_priority >= _PATH_RULE_PRIORITY_FLOOR
    assert redirect_priority < legacy_priority


def test_ensure_host_redirect_rule_reclaims_a_pre_existing_low_path_rule():
    client, elbv2 = _client()
    _inject_legacy_path_rule(elbv2, priority=2)

    wildcard_arn = client.ensure_host_redirect_rule("listener-arn", "abc123", "launchpad.app")

    from aws.alb import _PATH_RULE_PRIORITY_FLOOR
    wildcard_priority = next(r["priority"] for r in elbv2.rules if r["arn"] == wildcard_arn)
    legacy_priority = next(r["priority"] for r in elbv2.rules if r["arn"].endswith("legacy"))
    assert legacy_priority >= _PATH_RULE_PRIORITY_FLOOR
    assert wildcard_priority < legacy_priority


def test_reclaim_is_idempotent_when_no_violators_exist():
    client, elbv2 = _client()
    client.create_listener_rule("listener-arn", "tg-arn", ["/app", "/app/*"], priority=1)
    before = {r["arn"]: r["priority"] for r in elbv2.rules}

    client._reclaim_path_rules_below_floor("listener-arn")

    after = {r["arn"]: r["priority"] for r in elbv2.rules}
    assert before == after


def test_reprioritize_to_one_moves_a_displaced_path_rule_above_the_floor():
    client, elbv2 = _client()
    _inject_legacy_path_rule(elbv2, priority=1, arn="arn:aws:elasticloadbalancing:::listener-rule/legacy-at-1")

    wildcard_arn = client.ensure_host_redirect_rule("listener-arn", "abc123", "launchpad.app")

    from aws.alb import _PATH_RULE_PRIORITY_FLOOR
    assert next(r["priority"] for r in elbv2.rules if r["arn"] == wildcard_arn) == 1
    legacy_priority = next(r["priority"] for r in elbv2.rules if r["arn"].endswith("legacy-at-1"))
    assert legacy_priority >= _PATH_RULE_PRIORITY_FLOOR
