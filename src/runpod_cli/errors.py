"""Exceptions for Runpod submissions."""


class SubmissionError(ValueError):
    """Invalid local configuration or build input."""


class SubmissionInputError(SubmissionError):
    """Invalid values supplied by the user before remote execution starts."""


class SubmissionRuntimeError(RuntimeError):
    """A remote operation failed while submitting a run."""


class SubmissionTimeoutError(TimeoutError):
    """The Pod did not become ready before an explicitly configured deadline."""
