"""Run the copyable hello-world experiment locally or on a Pod."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import yaml


def main(config_path: Path) -> None:
    """Print the configured greeting and write it into the workload outputs.

    Raises:
        ValueError: The selected config has no non-empty message.
    """
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    message = config.get("message") if isinstance(config, dict) else None
    if not isinstance(message, str) or not message:
        msg = "experiment config requires a non-empty message"
        raise ValueError(msg)
    output = Path(os.environ.get("RUNPOD_OUTPUTS", "runpod-output")) / "hello-world.txt"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(message + "\n", encoding="utf-8")
    sys.stdout.write(message + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
