"""Download optional dataset files from an object-scoped URL manifest."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.request import urlopen


@dataclass(frozen=True, slots=True)
class DatasetManifest:
    """Load and stage the provider-neutral transfer manifest."""

    entries: list[dict[str, str]]

    @classmethod
    def load(cls, url: str, timeout: int) -> DatasetManifest:
        """Read manifest entries from a temporary URL.

        Returns:
            The parsed manifest.
        """
        with urlopen(url, timeout=timeout) as response:  # ruff: ignore[suspicious-url-open-usage] - URL is the CLI's temporary manifest link.
            return cls(json.load(response))

    def stage(self, destination: Path, timeout: int) -> Path:
        """Download the files listed by the manifest.

        Returns:
            The directory containing the staged files.

        Raises:
            ValueError: A manifest path escapes the dataset directory.
        """
        destination.mkdir(parents=True, exist_ok=True)
        for item in self.entries:
            relative = PurePosixPath(item["path"])
            if relative.is_absolute() or ".." in relative.parts:
                msg = "unsafe dataset path"
                raise ValueError(msg)
            target = destination.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with urlopen(item["url"], timeout=timeout) as response, target.open("wb") as stream:  # ruff: ignore[suspicious-url-open-usage] - URL is a temporary object link.
                shutil.copyfileobj(response, stream)
        return destination


def stage_dataset(manifest_url: str, destination: Path, timeout: int) -> Path:
    """Load and stage one dataset manifest.

    Returns:
        The directory containing staged files.
    """
    return DatasetManifest.load(manifest_url, timeout).stage(destination, timeout)
