"""Tests for the copyable hello-world experiment."""

import runpy
from pathlib import Path

import pytest
import yaml


def test_hello_world_uses_config_for_message_and_local_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the same experiment values for local execution."""
    # GIVEN a project config and local output directory
    config = tmp_path / "experiment.yaml"
    config.write_text(yaml.safe_dump({"message": "Hello test!"}), encoding="utf-8")
    output = tmp_path / "outputs"
    monkeypatch.setenv("RUNPOD_OUTPUTS", str(output))

    # WHEN the example runs from that config
    main = runpy.run_path(str(Path(__file__).parents[1] / "examples" / "hello_world.py"))["main"]
    main(config)

    # THEN the configured message is written
    assert (output / "hello-world.txt").read_text(encoding="utf-8") == "Hello test!\n"
