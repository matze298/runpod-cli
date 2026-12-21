"""SSH transport for Runpod submissions."""

import shlex
import shutil
import sys
import tarfile
import tempfile
import time
from pathlib import Path, PurePosixPath
from typing import TextIO, cast

from paramiko import SSHException
from runpod.cli.utils.ssh_cmd import SSHConnection

from runpod_cli.errors import SubmissionError, SubmissionRuntimeError
from runpod_cli.options import DEFAULT_REMOTE_STAGING_DIR

_DEFAULT_WORKDIR = PurePosixPath("/")


def _forward_output(chunk: bytes, stream: TextIO, log_file: TextIO | None) -> None:
    """Forward one SSH output chunk to the terminal and optional local log."""
    output = chunk.decode(errors="replace")
    stream.write(output)
    stream.flush()
    if log_file is not None:
        log_file.write(output)
        log_file.flush()


class RunpodSSHTransport:
    """Use Runpod's key-pinned Paramiko SSH client for transfer and execution."""

    def __init__(
        self,
        *,
        workdir: PurePosixPath = _DEFAULT_WORKDIR,
        python: str = "python",
        uv: str = "uv",
        staging_dir: PurePosixPath = DEFAULT_REMOTE_STAGING_DIR,
    ) -> None:
        """Configure the remote image contract."""
        self.workdir = workdir
        self.python = python
        self.uv = uv
        self.staging_dir = staging_dir
        self._run_log_directory: Path | None = None

    @staticmethod
    def _connection(pod_id: str) -> SSHConnection:
        return SSHConnection(pod_id)

    def is_ready(self, pod_id: str) -> bool:
        """Probe authenticated SSH readiness before uploading.

        Returns:
            Whether a connection can be established.
        """
        try:
            with self._connection(pod_id):
                return True
        except (OSError, RuntimeError, SSHException):
            return False
        except SystemExit:  # Runpod's SSHConnection exits instead of raising on connect errors.
            return False

    def upload(self, pod_id: str, local_path: Path, remote_path: PurePosixPath) -> None:
        """Upload one source or bootstrap file over authenticated SFTP.

        Raises:
            SubmissionRuntimeError: If the remote staging directory cannot be created.
        """
        with self._connection(pod_id) as connection:
            _stdin, stdout, stderr = connection.ssh.exec_command(
                f"mkdir -m 700 -p {shlex.quote(str(remote_path.parent))}"
            )
            status = cast("int", stdout.channel.recv_exit_status())
            if status:
                message = stderr.read().decode(errors="replace")
                raise SubmissionRuntimeError(message)
            connection.put_file(str(local_path), str(remote_path))

    def prepare_project(self, pod_id: str, archive_path: PurePosixPath, remote_workdir: PurePosixPath) -> None:
        """Extract the source snapshot into the remote project directory.

        Raises:
            SubmissionRuntimeError: If project extraction fails.
        """
        command = (
            "sh",
            "-c",
            'mkdir -m 700 -p "$1" && tar -xzf "$2" -C "$1" --no-same-owner',
            "runpod-cli",
            str(remote_workdir),
            str(archive_path),
        )
        with self._connection(pod_id) as connection:
            _stdin, stdout, stderr = connection.ssh.exec_command(shlex.join(command))
            result = cast("int", stdout.channel.recv_exit_status())
            if result:
                detail = stderr.read().decode(errors="replace").strip()
                message = f"Remote project extraction failed with exit code {result}"
                if detail:
                    message = f"{message}: {detail}"
                raise SubmissionRuntimeError(message)

    def prepare_output(self, pod_id: str, remote_path: PurePosixPath) -> None:
        """Create the requested output directory with user-only permissions.

        Raises:
            SubmissionRuntimeError: If the remote directory cannot be created.
        """
        with self._connection(pod_id) as connection:
            command = f"mkdir -m 700 -p {shlex.quote(str(remote_path))}"
            _stdin, stdout, stderr = connection.ssh.exec_command(command)
            status = cast("int", stdout.channel.recv_exit_status())
            if status:
                message = stderr.read().decode(errors="replace")
                raise SubmissionRuntimeError(message)

    def run(self, pod_id: str, command: tuple[str, ...]) -> int:
        """Run a command over SSH while forwarding both output streams.

        Returns:
            The remote process exit code.

        Raises:
            SubmissionError: If the command is empty.
        """
        if not command:
            message = "A remote command cannot be empty."
            raise SubmissionError(message)
        stdout_log = None
        stderr_log = None
        try:
            if self._run_log_directory is not None:
                stdout_log = (self._run_log_directory / "stdout.log").open("x", encoding="utf-8")
                stderr_log = (self._run_log_directory / "stderr.log").open("x", encoding="utf-8")
            with self._connection(pod_id) as connection:
                python_path = PurePosixPath(self.python)
                path_dirs = [python_path.parent] if python_path.is_absolute() else []
                uv_path = PurePosixPath(self.uv)
                if uv_path.is_absolute() and uv_path.parent not in path_dirs:
                    path_dirs.append(uv_path.parent)
                path_prefix = f"export PATH={shlex.quote(':'.join(map(str, path_dirs)))}:$PATH && " if path_dirs else ""
                uv_setting = f"export RUNPOD_CLI_UV={shlex.quote(self.uv)} && "
                python_setting = f"export RUNPOD_CLI_PYTHON={shlex.quote(self.python)} && "
                remote_command = (
                    f"cd {shlex.quote(str(self.workdir))} && {path_prefix}{uv_setting}{python_setting}"
                    f"{shlex.join(command)}"
                )
                _stdin, stdout, _stderr = connection.ssh.exec_command(remote_command)
                channel = stdout.channel
                while True:
                    if channel.recv_ready():
                        _forward_output(channel.recv(65536), sys.stdout, stdout_log)
                    if channel.recv_stderr_ready():
                        _forward_output(channel.recv_stderr(65536), sys.stderr, stderr_log)
                    if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
                        return cast("int", channel.recv_exit_status())
                    time.sleep(0.05)
        finally:
            if stdout_log is not None:
                stdout_log.close()
            if stderr_log is not None:
                stderr_log.close()

    def run_with_logs(self, pod_id: str, command: tuple[str, ...], log_directory: Path) -> int:
        """Run a workload and save its streamed stdout and stderr locally.

        Returns:
            The remote process exit code.
        """
        log_directory.mkdir(mode=0o700, parents=True, exist_ok=False)
        self._run_log_directory = log_directory
        try:
            return self.run(pod_id, command)
        finally:
            self._run_log_directory = None

    def download_output(self, pod_id: str, remote_path: PurePosixPath, local_path: Path) -> None:
        """Archive output remotely, retrieve it, and safely extract it locally.

        Raises:
            FileExistsError: If an output file would overwrite a local file.
            SubmissionRuntimeError: If the remote archive cannot be created.
        """
        archive = self.staging_dir / "output.tar.gz"
        self.prepare_output(pod_id, archive.parent)
        command = (
            "tar",
            "-czf",
            str(archive),
            "-C",
            str(remote_path.parent),
            remote_path.name,
        )
        result = self.run(pod_id, command)
        if result:
            message = f"Remote output archive failed with exit code {result}."
            raise SubmissionRuntimeError(message)
        with tempfile.TemporaryDirectory(prefix="runpod-output-") as temp_dir:
            local_archive = Path(temp_dir) / "outputs.tar.gz"
            with self._connection(pod_id) as connection:
                connection.get_file(str(archive), str(local_archive))
            staging = Path(temp_dir) / "staging"
            staging.mkdir()
            with tarfile.open(local_archive, "r:gz") as tar_file:
                tar_file.extractall(staging, filter="data")
            extracted = staging / remote_path.name
            if extracted.is_symlink() or not extracted.is_dir():
                message = "Remote archive does not contain the expected output directory."
                raise SubmissionRuntimeError(message)
            items = list(extracted.iterdir())
            for item in items:
                destination = local_path / item.name
                if destination.exists() or destination.is_symlink():
                    message = f"Output already exists locally: {destination}"
                    raise FileExistsError(message)
            for item in items:
                shutil.move(str(item), str(local_path / item.name))
