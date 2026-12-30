"""The start command a serverless deploy passes to the container: a bounded list of plain strings that
reaches the provider request as one argument vector, never as text a template could expand."""
import pytest
from api.cloud_providers.runtime_operations import (
    OPTIONAL_PARAMS,
    RuntimeOperationError,
    load_operations,
    validate_params,
)


def test_args_are_a_list_of_strings_kept_exactly_as_given():
    args = ["sh", "-c", "echo ${PORT} && node \"a b.js\""]
    assert validate_params(["args"], {"args": args}) == {"args": args}
    assert validate_params(["args"], {"args": []}) == {"args": []}


@pytest.mark.parametrize("bad", [
    "node server.js",
    ["node", 3],
    ["node", ""],
    ["a" * 256],
    ["x"] * 65,
    ["node\x00"],
    {"0": "node"},
])
def test_anything_but_a_bounded_list_of_non_empty_strings_is_refused(bad):
    with pytest.raises(RuntimeOperationError, match="invalid args"):
        validate_params(["args"], {"args": bad})


@pytest.mark.parametrize("provider", ["gcp", "azure"])
def test_the_deploy_templates_take_args_and_default_to_none(provider):
    assert "args" in load_operations(provider)["deploy"]["params"]
    assert OPTIONAL_PARAMS["args"] == []
