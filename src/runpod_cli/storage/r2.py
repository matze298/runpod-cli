"""Cloudflare R2 configuration for the shared object-storage operations."""

from __future__ import annotations

import os

import boto3

from runpod_cli.errors import SubmissionError
from runpod_cli.storage.backend import RunStorage


class R2Storage(RunStorage):
    """Configure common run storage operations for Cloudflare R2."""

    @classmethod
    def from_environment(
        cls,
        environment: dict[str, str] | None = None,
        *,
        bucket: str | None = None,
        bucket_environment: str = "R2_OUTPUT_BUCKET",
    ) -> R2Storage:
        """Build a Cloudflare R2 client from the documented environment variables.

        Returns:
            A configured R2 object store.

        Raises:
            SubmissionError: Required R2 settings are missing.
        """
        env = os.environ if environment is None else environment
        account_id = env.get("R2_ACCOUNT_ID", "").strip()
        access_key = env.get("R2_ACCESS_KEY_ID", "").strip()
        secret_key = env.get("R2_SECRET_ACCESS_KEY", "").strip()
        selected_bucket = bucket or env.get(bucket_environment, "").strip() or env.get("R2_BUCKET", "").strip()
        if not all((account_id, access_key, secret_key, selected_bucket)):
            message = (
                f"Set R2_ACCOUNT_ID, R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY, plus {bucket_environment} or R2_BUCKET."
            )
            raise SubmissionError(message)
        client = boto3.client(
            "s3",
            endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name="auto",
        )
        return cls(client, selected_bucket)
