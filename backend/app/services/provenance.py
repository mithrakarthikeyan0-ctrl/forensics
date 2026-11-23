"""Cryptographic provenance utilities for forensic integrity verification."""

import hashlib
from pathlib import Path


def calculate_sha256(file_path: Path, chunk_size: int = 65536) -> str:
    """Calculate the SHA-256 hash of a file efficiently by reading in chunks.

    Args:
        file_path: Path to the target file.
        chunk_size: Size of chunks to read into memory (defaults to 64KB).

    Returns:
        Hexadecimal string representing the SHA-256 checksum.

    Raises:
        FileNotFoundError: If the target file does not exist.
    """
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest()
