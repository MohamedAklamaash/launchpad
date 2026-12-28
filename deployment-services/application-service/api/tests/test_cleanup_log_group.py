"""Real run (lp-real-e2e): deleting an ECS application left its CloudWatch log group /ecs/<app>-task
behind; the cleanup job logged 'Keeping log group ... for debugging'. Nothing else deletes it (it is
created by the deployer, outside Terraform and untagged), so the app delete removes it."""
from types import SimpleNamespace
from unittest.mock import MagicMock

from botocore.exceptions import ClientError


def _app(log_group_name=None):
    return SimpleNamespace(name="hello-aws", log_group_name=log_group_name)


def _session(error=None):
    session = MagicMock()
    if error is not None:
        session.client.return_value.delete_log_group.side_effect = error
    return session


def test_app_delete_removes_the_task_log_group():
    from api.services.application_cleanup_service import ApplicationCleanupService

    session = _session()
    ApplicationCleanupService()._delete_log_group(session, _app(log_group_name="/ecs/hello-aws-615897c7-task"))

    session.client.assert_called_once_with("logs")
    session.client.return_value.delete_log_group.assert_called_once_with(logGroupName="/ecs/hello-aws-615897c7-task")


def test_a_log_group_that_is_already_gone_is_fine():
    from api.services.application_cleanup_service import ApplicationCleanupService

    gone = ClientError({"Error": {"Code": "ResourceNotFoundException", "Message": "no such group"}}, "DeleteLogGroup")
    ApplicationCleanupService()._delete_log_group(_session(gone), _app())


def test_a_failed_log_group_delete_never_fails_the_cleanup_job():
    from api.services.application_cleanup_service import ApplicationCleanupService

    denied = ClientError({"Error": {"Code": "AccessDeniedException", "Message": "denied"}}, "DeleteLogGroup")
    ApplicationCleanupService()._delete_log_group(_session(denied), _app())
