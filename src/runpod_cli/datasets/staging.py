"""Download optional dataset files from an object-scoped URL manifest."""

from __future__ import annotations

import json
import shutil
from pathlib import Path, PurePosixPath
from urllib.request import urlopen


def stage_dataset(manifest_url: str, destination: Path, timeout: int) -> Path:
    """Download files listed by a temporary transfer manifest.

    Returns:
        The directory containing the staged files.

    Raises:
        ValueError: A manifest path escapes the dataset directory.
    """
    with urlopen(manifest_url, timeout=timeout) as response:  # ruff: ignore[suspicious-url-open-usage] - URL is the CLI's temporary R2 manifest link.
        manifest = json.load(response)
    destination.mkdir(parents=True, exist_ok=True)
    for item in manifest:
        relative = PurePosixPath(item["path"])
        if relative.is_absolute() or ".." in relative.parts:
            msg = "unsafe dataset path"
            raise ValueError(msg)
        target = destination.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        with urlopen(item["url"], timeout=timeout) as response, target.open("wb") as stream:  # ruff: ignore[suspicious-url-open-usage] - URL is a temporary R2 object link.
            shutil.copyfileobj(response, stream)
    return destination
