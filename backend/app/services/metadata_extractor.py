"""Metadata extraction service for multimodal forensic assets.

Extracts real properties for images, video, audio, documents, and log files.
Does not fabricate missing metadata.
"""

import csv
import json
import os
import shutil
import struct
import subprocess
import wave
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional


def extract_image_metadata(file_path: Path) -> Dict[str, Any]:
    """Extract image dimensions and EXIF metadata (timestamps, camera make/model)."""
    meta: Dict[str, Any] = {"format": file_path.suffix.lstrip(".").upper()}

    try:
        with open(file_path, "rb") as f:
            data = f.read(65536)

        # PNG Dimensions
        if file_path.suffix.lower() == ".png" and len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
            width, height = struct.unpack(">II", data[16:24])
            meta["width"] = width
            meta["height"] = height
            meta["color_type"] = data[25] if len(data) > 25 else None

        # JPEG Dimensions & EXIF search
        elif file_path.suffix.lower() in (".jpg", ".jpeg"):
            with open(file_path, "rb") as f:
                content = f.read()

            # Scan JPEG markers for SOF0/SOF2 (Start of Frame)
            idx = 2
            while idx < len(content) - 8:
                if content[idx] != 0xFF:
                    idx += 1
                    continue
                marker = content[idx + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3):  # SOF markers
                    h, w = struct.unpack(">HH", content[idx + 5 : idx + 9])
                    meta["height"] = h
                    meta["width"] = w
                    break
                elif marker in (0xE1,):  # APP1 (EXIF)
                    length = struct.unpack(">H", content[idx + 2 : idx + 4])[0]
                    app1 = content[idx + 4 : idx + 2 + length]
                    if app1.startswith(b"Exif\x00\x00"):
                        meta["has_exif"] = True
                        # Search for common ASCII date strings in EXIF chunk (YYYY:MM:DD HH:MM:SS)
                        import re
                        dates = re.findall(rb"\d{4}:\d{2}:\d{2} \d{2}:\d{2}:\d{2}", app1)
                        if dates:
                            meta["exif_timestamp"] = dates[0].decode("ascii", errors="ignore")
                    idx += 2 + length
                else:
                    if idx + 4 <= len(content):
                        length = struct.unpack(">H", content[idx + 2 : idx + 4])[0]
                        idx += 2 + length
                    else:
                        break

        # WEBP Dimensions
        elif file_path.suffix.lower() == ".webp" and len(data) >= 30:
            if data[12:16] == b"VP8 ":
                w, h = struct.unpack("<HH", data[26:30])
                meta["width"] = w & 0x3FFF
                meta["height"] = h & 0x3FFF
            elif data[12:16] == b"VP8L":
                b0, b1, b2, b3 = data[21:25]
                meta["width"] = 1 + (((b1 & 0x3F) << 8) | b0)
                meta["height"] = 1 + (((b3 & 0xF) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6))
    except Exception as e:
        meta["extraction_warning"] = f"Partial extraction: {str(e)}"

    return meta


def extract_video_metadata(file_path: Path) -> Dict[str, Any]:
    """Extract video properties using FFprobe if installed; falls back gracefully."""
    meta: Dict[str, Any] = {"container": file_path.suffix.lstrip(".").upper()}

    # Check if ffprobe executable is present on the system
    ffprobe_path = shutil.which("ffprobe")
    if ffprobe_path:
        try:
            cmd = [
                ffprobe_path,
                "-v", "quiet",
                "-print_format", "json",
                "-show_format",
                "-show_streams",
                str(file_path),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if res.returncode == 0:
                data = json.loads(res.stdout)
                fmt = data.get("format", {})
                meta["duration_seconds"] = float(fmt.get("duration", 0))
                meta["bitrate"] = int(fmt.get("bit_rate", 0)) if fmt.get("bit_rate") else None
                meta["format_name"] = fmt.get("format_long_name", fmt.get("format_name"))

                for stream in data.get("streams", []):
                    if stream.get("codec_type") == "video":
                        meta["video_codec"] = stream.get("codec_name")
                        meta["width"] = stream.get("width")
                        meta["height"] = stream.get("height")
                        meta["frame_rate"] = stream.get("r_frame_rate")
                    elif stream.get("codec_type") == "audio":
                        meta["audio_codec"] = stream.get("codec_name")
                        meta["sample_rate"] = stream.get("sample_rate")
                return meta
        except Exception as e:
            meta["ffprobe_error"] = str(e)

    # Pure Python fallback for MP4/MOV duration extraction from mvhd atom
    try:
        with open(file_path, "rb") as f:
            content = f.read(131072)
        idx = content.find(b"mvhd")
        if idx != -1 and idx + 24 <= len(content):
            version = content[idx + 4]
            if version == 0:
                timescale, duration = struct.unpack(">II", content[idx + 16 : idx + 24])
                if timescale > 0:
                    meta["duration_seconds"] = round(duration / timescale, 2)
                    meta["timescale"] = timescale
    except Exception:
        pass

    meta["ffprobe_installed"] = bool(ffprobe_path)
    return meta


def extract_audio_metadata(file_path: Path) -> Dict[str, Any]:
    """Extract audio duration, channels, sample rate, and codec."""
    meta: Dict[str, Any] = {"format": file_path.suffix.lstrip(".").upper()}

    ext = file_path.suffix.lower()

    # WAV extraction using standard library wave module
    if ext == ".wav":
        try:
            with wave.open(str(file_path), "rb") as wav_file:
                channels = wav_file.getnchannels()
                sample_width = wav_file.getsampwidth()
                frame_rate = wav_file.getframerate()
                n_frames = wav_file.getnframes()
                duration = round(n_frames / float(frame_rate), 2) if frame_rate else 0.0

                meta.update({
                    "channels": channels,
                    "bits_per_sample": sample_width * 8,
                    "sample_rate": frame_rate,
                    "total_frames": n_frames,
                    "duration_seconds": duration,
                })
                return meta
        except Exception as e:
            meta["wav_parse_warning"] = str(e)

    # MP3 ID3 Tag & Frame header extraction
    elif ext == ".mp3":
        try:
            with open(file_path, "rb") as f:
                header = f.read(10)
            if header[:3] == b"ID3":
                version_major = header[3]
                version_rev = header[4]
                meta["id3_version"] = f"2.{version_major}.{version_rev}"
        except Exception as e:
            meta["mp3_parse_warning"] = str(e)

    return meta


def extract_document_metadata(file_path: Path) -> Dict[str, Any]:
    """Extract document properties from PDF and DOCX files."""
    meta: Dict[str, Any] = {"format": file_path.suffix.lstrip(".").upper()}
    ext = file_path.suffix.lower()

    if ext == ".pdf":
        try:
            with open(file_path, "rb") as f:
                raw = f.read()

            # Find PDF version from header (%PDF-1.x)
            first_line = raw[:32].split(b"\n")[0].decode("ascii", errors="ignore")
            meta["pdf_header"] = first_line.strip()

            # Extract basic info dictionary keys if present (/Title, /Author, etc.)
            import re
            for key in (b"Title", b"Author", b"Creator", b"Producer", b"CreationDate", b"ModDate"):
                pattern = rb"/" + key + rb"\s*\((.*?)\)"
                match = re.search(pattern, raw)
                if match:
                    val = match.group(1).decode("latin-1", errors="ignore")
                    meta[key.decode("ascii").lower()] = val

            # Estimate page count
            pages = len(re.findall(rb"/Type\s*/Page[^s]", raw))
            if pages > 0:
                meta["page_count"] = pages
        except Exception as e:
            meta["pdf_parse_warning"] = str(e)

    elif ext == ".docx":
        # DOCX is a zip archive containing docProps/core.xml
        try:
            with zipfile.ZipFile(file_path, "r") as zf:
                if "docProps/core.xml" in zf.namelist():
                    xml_content = zf.read("docProps/core.xml")
                    root = ET.fromstring(xml_content)
                    ns = {
                        "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
                        "dc": "http://purl.org/dc/elements/1.1/",
                        "dcterms": "http://purl.org/dc/terms/",
                    }
                    for elem in root:
                        tag = elem.tag.split("}")[-1]
                        if elem.text:
                            meta[tag] = elem.text.strip()
        except Exception as e:
            meta["docx_parse_warning"] = str(e)

    return meta


def extract_text_log_metadata(file_path: Path) -> Dict[str, Any]:
    """Extract line counts, structural statistics, and encodings for text, logs, csv, and json."""
    meta: Dict[str, Any] = {"format": file_path.suffix.lstrip(".").upper()}
    ext = file_path.suffix.lower()

    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()

        meta["line_count"] = len(lines)
        meta["character_count"] = sum(len(line) for line in lines)
        meta["word_count"] = sum(len(line.split()) for line in lines)

        # JSON specific statistics
        if ext == ".json":
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    meta["json_type"] = "object"
                    meta["top_level_keys"] = list(data.keys())[:20]
                    meta["key_count"] = len(data)
                elif isinstance(data, list):
                    meta["json_type"] = "array"
                    meta["item_count"] = len(data)
            except Exception:
                meta["json_valid"] = False

        # CSV specific statistics
        elif ext == ".csv" and lines:
            try:
                reader = csv.reader(lines[:10])
                header = next(reader, None)
                if header:
                    meta["column_count"] = len(header)
                    meta["sample_columns"] = [c.strip() for c in header[:15]]
            except Exception:
                pass
    except Exception as e:
        meta["text_parse_warning"] = str(e)

    return meta


def extract_metadata(file_path: Path, category: str) -> Dict[str, Any]:
    """Route evidence file to specialized metadata extractor based on category.

    Args:
        file_path: Path to the target evidence file.
        category: IMAGE, VIDEO, AUDIO, DOCUMENT, or LOG.

    Returns:
        Dictionary of extracted metadata properties.
    """
    category = category.upper()
    extracted: Dict[str, Any] = {}

    if category == "IMAGE":
        extracted = extract_image_metadata(file_path)
    elif category == "VIDEO":
        extracted = extract_video_metadata(file_path)
    elif category == "AUDIO":
        extracted = extract_audio_metadata(file_path)
    elif category == "DOCUMENT":
        extracted = extract_document_metadata(file_path)
    elif category == "LOG":
        extracted = extract_text_log_metadata(file_path)

    # Common filesystem metrics
    try:
        stat = file_path.stat()
        extracted["filesystem_size_bytes"] = stat.st_size
        extracted["filesystem_modified"] = datetime.fromtimestamp(
            stat.st_mtime, timezone.utc
        ).isoformat()
    except Exception:
        pass

    return extracted
