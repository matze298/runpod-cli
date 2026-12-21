"""Build the minimal Runpod container command that starts the packaged runner."""

from __future__ import annotations

import base64
import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

POD_BOOTSTRAP = """
import base64, json, os, sys, tarfile, tempfile, urllib.request
config = json.loads(base64.b64decode(sys.argv[1]))
root = tempfile.mkdtemp(prefix="runpod-cli-")
bundle_path = os.path.join(root, "input.tar.gz")
with urllib.request.urlopen(config["input_url"], timeout=300) as response, open(bundle_path, "wb") as bundle:
    while chunk := response.read(1024 * 1024):
        bundle.write(chunk)
with tarfile.open(bundle_path, "r:gz") as bundle:
    for member in bundle.getmembers():
        target = os.path.realpath(os.path.join(root, member.name))
        if target != root and not target.startswith(root + os.sep):
            raise ValueError("unsafe input bundle path")
        if member.issym() or member.islnk() or not (member.isdir() or member.isfile()):
            raise ValueError("input bundle links and special files are not accepted")
    bundle.extractall(root)
os.chdir(root)
os.execv(sys.executable, [sys.executable, "-m", "runpod_cli.detached.pod_runner", sys.argv[1], bundle_path])
"""


def build_pod_command(config: Mapping[str, object]) -> str:
    """Encode configuration and the small pre-bundle loader as a shell-safe command.

    Runpod starts the container with this command before the input bundle exists.
    The workload runner itself is shipped as a separate Python module in that bundle.

    Returns:
        A shell-safe command string for the Runpod Pod API.
    """
    encoded_config = base64.b64encode(json.dumps(config, separators=(",", ":")).encode()).decode()
    encoded_bootstrap = base64.b64encode(POD_BOOTSTRAP.encode()).decode()
    return f"python -c \"exec(__import__('base64').b64decode('{encoded_bootstrap}'))\" {encoded_config}"
