"""Image reference validation shared by submission modes."""

SHA256_HEX_LENGTH = 64


def is_digest_pinned(image_ref: str) -> bool:
    """Return whether an image reference ends in a complete SHA-256 digest."""
    if "@sha256:" not in image_ref:
        return False
    digest = image_ref.rsplit("@sha256:", maxsplit=1)[-1]
    return len(digest) == SHA256_HEX_LENGTH and all(char in "0123456789abcdef" for char in digest)
