"""File validation service enforcing allowed formats, magic byte signatures, and security constraints."""

import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Set, Tuple

from app.core.config import settings

# Supported format mappings: extension -> (Category, Expected MIME, Verification Key)
SUPPORTED_FORMATS: Dict[str, Tuple[str, str]] = {
    # Images
    "jpg": ("IMAGE", "image/jpeg"),
    "jpeg": ("IMAGE", "image/jpeg"),
    "png": ("IMAGE", "image/png"),
    "webp": ("IMAGE", "image/webp"),
    # Video
    "mp4": ("VIDEO", "video/mp4"),
    "avi": ("VIDEO", "video/x-msvideo"),
    "mov": ("VIDEO", "video/quicktime"),
    "mkv": ("VIDEO", "video/x-matroska"),
    # Audio
    "mp3": ("AUDIO", "audio/mpeg"),
    "wav": ("AUDIO", "audio/wav"),
    "m4a": ("AUDIO", "audio/mp4"),
    # Documents
    "pdf": ("DOCUMENT", "application/pdf"),
    "docx": ("DOCUMENT", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "txt": ("DOCUMENT", "text/plain"),
    # Logs / Data
    "log": ("LOG", "text/plain"),
    "csv": ("LOG", "text/csv"),
    "json": ("LOG", "application/json"),
}


class ValidationError(Exception):
    """Raised when file validation fails security or integrity checks."""
    pass


def sanitize_filename(filename: str) -> str:
    """Sanitize original filename to prevent path traversal and shell injection.

    Strips directory separators and restricts characters to a safe set.
    """
    if not filename:
        return "unnamed_evidence.bin"

    # Extract base filename and strip any leading directory elements
    base = os.path.basename(filename.replace("\\", "/"))
    # Remove control characters and unsafe symbols
    clean = re.sub(r"[^\w\s.-]", "_", base).strip()
    return clean if clean else "evidence_file.bin"


def generate_stored_filename(original_filename: str) -> str:
    """Generate a collision-resistant, safe filename for local disk storage."""
    clean_name = sanitize_filename(original_filename)
    stem = Path(clean_name).stem[:32]
    ext = Path(clean_name).suffix.lower()
    unique_id = uuid.uuid4().hex[:16]
    timestamp = int(datetime.now(timezone.utc).timestamp())
    return f"{timestamp}_{unique_id}_{stem}{ext}"


def verify_file_signature(header: bytes, ext: str) -> bool:
    """Validate that the file header matches known binary magic numbers for the given extension."""
    ext = ext.lstrip(".").lower()

    if ext in ("jpg", "jpeg"):
        return len(header) >= 3 and header[:3] == b"\xff\xd8\xff"

    if ext == "png":
        return len(header) >= 8 and header[:8] == b"\x89PNG\r\n\x1a\n"

    if ext == "webp":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"

    if ext in ("mp4", "m4a"):
        return len(header) >= 8 and header[4:8] == b"ftyp"

    if ext == "avi":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"AVI "

    if ext == "mov":
        if len(header) >= 8:
            atom = header[4:8]
            return atom in (b"ftyp", b"moov", b"free", b"wide", b"mdat")
        return False

    if ext == "mkv":
        return len(header) >= 4 and header[:4] == b"\x1a\x45\xdf\xa3"

    if ext == "wav":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE"

    if ext == "mp3":
        if len(header) >= 3 and header[:3] == b"ID3":
            return True
        if len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0:
            return True
        return False

    if ext == "pdf":
        return len(header) >= 5 and header[:5] == b"%PDF-"

    if ext == "docx":
        # DOCX is a zipped XML package starting with PK zip header
        return len(header) >= 4 and header[:4] == b"PK\x03\x04"

    if ext in ("txt", "log", "csv"):
        # Validate that the header represents readable text with no binary null bytes
        try:
            sample = header[:1024].decode("utf-8", errors="strict")
            return "\x00" not in sample
        except UnicodeDecodeError:
            try:
                sample = header[:1024].decode("latin-1")
                return "\x00" not in sample
            except Exception:
                return False

    if ext == "json":
        try:
            sample = header[:2048].decode("utf-8", errors="ignore").strip()
            return sample.startswith(("{", "["))
        except Exception:
            return False

    return False


def validate_file_metadata(
    filename: str,
    header: bytes,
    file_size: int,
    client_mime: Optional[str] = None,
) -> Tuple[str, str, str]:
    """Validate file extension, size limit, and binary signatures.

    Returns:
        Tuple of (category: str, mime_type: str, sanitized_filename: str)

    Raises:
        ValidationError: If the file is unsupported, oversized, or fails signature checks.
    """
    clean_filename = sanitize_filename(filename)
    ext = Path(clean_filename).suffix.lstrip(".").lower()

    if not ext or ext not in SUPPORTED_FORMATS:
        allowed = ", ".join(sorted(SUPPORTED_FORMATS.keys()))
        raise ValidationError(
            f"Unsupported file extension '.{ext}'. Allowed formats: {allowed}"
        )

    # Check file size limits
    if file_size <= 0:
        raise ValidationError("Uploaded file is empty (0 bytes).")

    if file_size > settings.MAX_FILE_SIZE_BYTES:
        max_mb = settings.MAX_FILE_SIZE_BYTES // (1024 * 1024)
        raise ValidationError(
            f"File size ({file_size} bytes) exceeds maximum limit of {max_mb} MB."
        )

    # Check magic byte signature
    if not verify_file_signature(header, ext):
        raise ValidationError(
            f"File content does not match expected signature for '.{ext}'."
        )

    category, default_mime = SUPPORTED_FORMATS[ext]
    mime_type = client_mime if client_mime and "/" in client_mime else default_mime

    return category, mime_type, clean_filename
