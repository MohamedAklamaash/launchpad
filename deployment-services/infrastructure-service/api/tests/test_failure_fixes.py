"""Every failure Launchpad can show names its cause and a concrete fix, never a bare raw error."""
import pytest
from shared.errors.failure_hints import (
    UNMATCHED_CODE,
    explain_failure,
    explain_failure_or_generic,
)


@pytest.mark.parametrize("raw,stage,code", [
    ("AccessDeniedException: User is not authorized to perform: codebuild:StartBuild", "build", "codebuild_access_denied"),
    ("denied: User: arn:aws:sts::1:assumed-role/x is not authorized to perform: ecr:InitiateLayerUpload", "build", "ecr_push_denied"),
    ("Build failed in BUILD: timed out", "build", "build_timed_out"),
    ("service x failed ELB health checks", "deploy", "health_check_failed"),
    ("Essential container in task exited", "deploy", "app_crashed_on_start"),
    ("OutOfMemoryError: Container killed due to memory usage", "deploy", "runtime_out_of_memory"),
    ("RESOURCE:MEMORY unable to place a task", "deploy", "ecs_no_capacity"),
    ("Timed out waiting for the instance's agent to register", "deploy", "ssm_not_online"),
    ("source_token_invalid GitLab no longer accepts the stored token", "source", "source_token_rejected"),
    ("webhook_delivery_error", "source", "webhook_delivery_error"),
    ("quota_exceeded Retry-After", "quota", "quota_exceeded"),
])
def test_live_failures_get_a_fix(raw, stage, code):
    hint = explain_failure(raw, "aws", stage)
    assert hint["code"] == code
    assert len(hint["steps"]) >= 2


def test_failures_that_need_code_show_a_snippet():
    assert "nginx" in explain_failure("failed to read dockerfile", "aws", "build")["snippet"]["code"]
    assert '"start"' in explain_failure("could not find app in /workspace", "aws", "build")["snippet"]["code"]
    assert "PORT" in explain_failure("failed ELB health checks", "aws", "deploy")["snippet"]["code"]


def test_unmatched_error_gets_the_first_real_error_line_and_three_generic_steps():
    raw = "[Container] 2026/12/30 10:00:00 Running command make\nsomething exploded: widget error 42\nExpanding base directory"
    hint = explain_failure_or_generic(raw, "aws", "build", deployment_id="d-1")
    assert hint["code"] == UNMATCHED_CODE
    assert "widget error 42" in hint["reason"]
    assert len(hint["steps"]) == 3
    assert hint["deployment_id"] == "d-1"


def test_matched_error_keeps_its_own_fix_and_carries_the_reference():
    hint = explain_failure_or_generic("failed to read dockerfile", "aws", "build", deployment_id="d-2")
    assert hint["code"] == "dockerfile_missing" and hint["deployment_id"] == "d-2"


def test_no_error_means_no_hint_even_with_the_catch_all():
    assert explain_failure_or_generic("", "aws", "build") is None
