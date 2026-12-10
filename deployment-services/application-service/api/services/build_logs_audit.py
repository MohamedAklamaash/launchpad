import logging

from api.models.build_log_access import BuildLogAccess

audit_logger = logging.getLogger("audit.build_logs")


def record_access(
    *, request_id, user_id, app_id=None, deployment_id=None, infra_id=None,
    cursor_present=False, status_code, aws_error_code=None, event_count=0, total_bytes=0,
    duration_ms=0, client_ip=None,
):
    fields = {
        "request_id": request_id,
        "user_id": user_id,
        "app_id": app_id,
        "deployment_id": deployment_id,
        "infra_id": infra_id,
        "cursor_present": cursor_present,
        "status_code": status_code,
        "aws_error_code": aws_error_code,
        "event_count": event_count,
        "bytes": total_bytes,
        "duration_ms": duration_ms,
        "client_ip": client_ip,
    }
    try:
        BuildLogAccess.objects.create(**fields)
    except Exception:
        audit_logger.exception("build_logs access row could not be written", extra=fields)
    audit_logger.info("build_logs access", extra=fields)
