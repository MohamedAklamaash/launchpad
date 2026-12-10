import json
import re

MAX_ERROR_CHARS = 4_000

_IAM_USER_ARN = re.compile(r"arn:aws:iam::\d{12}:user/\S+")


def _client_error(exc) -> str:
    return _IAM_USER_ARN.sub("<redacted>", str(exc))


def _k8s_api_error(exc) -> str:
    status = getattr(exc, "status", "?")
    reason = getattr(exc, "reason", "") or ""
    message = ""
    body = getattr(exc, "body", None)
    if body:
        try:
            message = json.loads(body).get("message", "") or ""
        except (ValueError, AttributeError):
            message = ""
    detail = f": {message}" if message else ""
    return f"Kubernetes API error {status} ({reason}){detail}".strip()


def _is_k8s_api_error(exc) -> bool:
    try:
        from kubernetes.client.rest import ApiException
    except ImportError:
        return False
    return isinstance(exc, ApiException)


def sanitize_deploy_error(exc: BaseException) -> str:
    from botocore.exceptions import ClientError

    if isinstance(exc, ClientError):
        text = _client_error(exc)
    elif _is_k8s_api_error(exc):
        text = _k8s_api_error(exc)
    else:
        text = str(exc)
    return text[:MAX_ERROR_CHARS]
