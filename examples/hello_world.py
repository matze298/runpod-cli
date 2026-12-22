"""Run the copyable hello-world workload on a Pod."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import yaml


def main(config_path: Path) -> None:
    """Print a greeting and write the configured marker into the workload outputs."""
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    output = Path(os.environ.get("RUNPOD_OUTPUTS", "runpod-output")) / config["output_file"]
    output.parent.mkdir(parents=True, exist_ok=True)
    sys.stdout.write("Hello from Runpod!\n")
    output.write_text("Hello from Runpod!\n", encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
