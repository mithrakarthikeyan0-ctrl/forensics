"""Cryptographic hashing service using chunk-based SHA-256 calculation."""

import hashlib
from pathlib import Path
from typing import Tuple


def calculate_sha256(file_path: Path, chunk_size: int = 65536) -> str:
    """Calculate the cryptographic SHA-256 hash of a file using chunk-based streaming.

    Args:
        file_path: Path to the target file.
        chunk_size: Size of chunks in bytes (defaults to 64KB).

    Returns:
        Hexadecimal string representation of the SHA-256 checksum.

    Raises:
        FileNotFoundError: If the file does not exist.
        PermissionError: If read permissions are lacking.
    """
    if not file_path.exists():
        raise FileNotFoundError(f"Target file not found for hashing: {file_path}")

    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def verify_file_hash(file_path: Path, expected_hash: str) -> Tuple[bool, str]:
    """Verify that a stored file matches its registered cryptographic fingerprint.

    Args:
        file_path: Absolute or relative path to the physical file.
        expected_hash: The original recorded SHA-256 hash string.

    Returns:
        Tuple of (matches: bool, recalculated_hash: str)
    """
    recalculated = calculate_sha256(file_path)
    matches = (recalculated.lower() == expected_hash.lower())
    return matches, recalculated
