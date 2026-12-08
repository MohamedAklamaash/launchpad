from pathlib import PurePosixPath

from api.cloud_providers.aws.iam_policy import generate


class _Resolvable(PurePosixPath):
    def resolve(self):
        return self


def test_repo_root_from_a_checkout_is_six_levels_up():
    f = _Resolvable("/home/dev/launchpad/deployment-services/infrastructure-service/api/cloud_providers/aws/iam_policy/generate.py")
    assert str(generate._find_repo_root(f)) == "/home/dev/launchpad"


def test_import_does_not_fail_in_the_container_layout():
    f = _Resolvable("/app/api/cloud_providers/aws/iam_policy/generate.py")
    assert str(generate._find_repo_root(f)) == "/"


def test_runtime_template_paths_do_not_depend_on_the_repo_root():
    for path in generate.CFN_TEMPLATE_PATHS.values():
        assert path.parent == generate.CFN_DIR
