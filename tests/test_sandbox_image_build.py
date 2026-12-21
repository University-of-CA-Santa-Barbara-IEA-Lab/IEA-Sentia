from types import SimpleNamespace
from unittest.mock import Mock

import docker.errors
import pytest

from sentia_agents.sandbox import SandboxUnavailableError, _build_sandbox_image_if_missing


def test_existing_image_does_not_build():
    client = SimpleNamespace(images=Mock(), api=Mock())
    _build_sandbox_image_if_missing(client, "docker.io/library/sentia-agents-sandbox:latest")
    client.api.build.assert_not_called()


def test_build_checks_tag_instead_of_intermediate_image_id():
    client = SimpleNamespace(images=Mock(), api=Mock())
    client.images.get.side_effect = [docker.errors.ImageNotFound("missing"), object()]
    client.api.build.return_value = iter([
        {"stream": "Successfully built missing-short-id\n"},
        {"stream": "Successfully tagged sandbox:latest\n"},
    ])
    tag = "docker.io/library/sentia-agents-sandbox:latest"
    _build_sandbox_image_if_missing(client, tag)
    assert [call.args[0] for call in client.images.get.call_args_list] == [tag, tag]
    client.images.build.assert_not_called()


def test_build_failure_stops_before_registry_pull():
    client = SimpleNamespace(images=Mock(), api=Mock())
    client.images.get.side_effect = docker.errors.ImageNotFound("missing")
    client.api.build.return_value = iter([{"error": "package installation failed"}])
    with pytest.raises(SandboxUnavailableError, match="package installation failed"):
        _build_sandbox_image_if_missing(client, "docker.io/library/sentia-agents-sandbox:latest")


def test_docker_connection_failure_is_not_ignored():
    client = SimpleNamespace(images=Mock(), api=Mock())
    client.images.get.side_effect = docker.errors.APIError("engine unavailable")
    with pytest.raises(docker.errors.APIError, match="engine unavailable"):
        _build_sandbox_image_if_missing(client, "docker.io/library/sentia-agents-sandbox:latest")
    client.api.build.assert_not_called()
