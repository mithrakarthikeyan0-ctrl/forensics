"""Document feature extractor for forensic assets (PDF, DOCX, TXT).

Extracts:
- Full readable text representation.
- Document metadata: author, creation date, modification date, title.
- Text metrics: character count, word count, paragraph count, token estimate.
- Chunked text segments prepared for future semantic embedding generation.
- Graceful handling of empty, corrupted, and unsupported documents.
"""

import math
import re
import zlib
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Security limits for archive decompression and XML processing
# Maximum uncompressed size allowed for any single XML entry inside DOCX (50 MB)
MAX_DOCX_UNCOMPRESSED_ENTRY_SIZE_BYTES: int = 50 * 1024 * 1024

# Prohibited patterns to prevent XML entity expansion (Billion Laughs / quadratic blowup), XXE, and SSRF.
# Valid DOCX OpenXML entries never require DOCTYPE or custom entity definitions.
PROHIBITED_XML_PATTERNS = [
    re.compile(rb"<!DOCTYPE", re.IGNORECASE),
    re.compile(rb"<!ENTITY", re.IGNORECASE),
    re.compile(rb"SYSTEM\s+[\"']", re.IGNORECASE),
    re.compile(rb"PUBLIC\s+[\"']", re.IGNORECASE),
]


def _safe_read_zip_entry(
    zf: zipfile.ZipFile,
    entry_name: str,
    max_size: int = MAX_DOCX_UNCOMPRESSED_ENTRY_SIZE_BYTES,
) -> Tuple[Optional[bytes], Optional[str]]:
    """Inspect ZIP entry metadata and safely stream decompressed bytes.

    Protects against:
    - ZIP decompression bombs (excessive uncompressed size declarations).
    - Header tampering / spoofed uncompressed size declarations.
    - Excessive memory allocation.
    - Archive corruption or decompression errors.
    """
    try:
        info = zf.getinfo(entry_name)
    except KeyError:
        return None, f"Entry '{entry_name}' not found in archive."

    # 1. Inspect entry header metadata before attempting decompression
    if info.file_size > max_size:
        return (
            None,
            f"Security rejection: entry '{entry_name}' uncompressed size ({info.file_size} bytes) "
            f"exceeds maximum allowed limit of {max_size} bytes.",
        )

    # 2. Stream decompression with strict running byte counter to prevent decompression bombs
    try:
        chunks: List[bytes] = []
        total_read = 0
        # Use 64KB chunks in normal operation, scaled down for small thresholds in tests
        chunk_size = min(64 * 1024, max(64, max_size // 2))

        with zf.open(entry_name, "r") as entry_file:
            while True:
                chunk = entry_file.read(chunk_size)
                if not chunk:
                    break
                total_read += len(chunk)
                if total_read > max_size:
                    return (
                        None,
                        f"Security rejection: decompressed content for '{entry_name}' exceeded "
                        f"{max_size} bytes during streaming decompression.",
                    )
                chunks.append(chunk)

        return b"".join(chunks), None
    except (zlib.error, zipfile.BadZipFile, EOFError, MemoryError) as e:
        return None, f"Decompression error for entry '{entry_name}': {e}"
    except Exception as e:
        return None, f"Unexpected error reading entry '{entry_name}': {e}"


def _is_safe_xml(xml_bytes: bytes) -> Tuple[bool, Optional[str]]:
    """Inspect XML bytes for prohibited DTD or entity declarations before parsing.

    Valid DOCX OpenXML entries never require DOCTYPE or custom entity definitions.
    Any occurrence indicates a potential XML entity expansion (Billion Laughs),
    SSRF, or XXE injection vector.
    """
    if not xml_bytes:
        return True, None

    for pattern in PROHIBITED_XML_PATTERNS:
        match = pattern.search(xml_bytes)
        if match:
            matched_text = match.group(0).decode("latin-1", errors="ignore")
            return (
                False,
                f"Security rejection: prohibited XML construct detected ({matched_text}). "
                f"Document contains entity or DTD declarations which are forbidden in DOCX files.",
            )

    return True, None


def _parse_pdf_date(pdf_date_str: str) -> Optional[str]:
    """Parse PDF date format 'D:YYYYMMDDHHmmSS[+|-]HH'mm'' to ISO 8601."""
    if not pdf_date_str:
        return None
    raw = pdf_date_str.strip()
    if raw.startswith("D:"):
        raw = raw[2:]

    # Remove quotes around timezone minutes
    raw = raw.replace("'", "")

    # Match YYYYMMDDHHMMSS
    m = re.match(r"^(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?([Z+-].*)?$", raw)
    if not m:
        return pdf_date_str

    year = m.group(1)
    month = m.group(2) or "01"
    day = m.group(3) or "01"
    hour = m.group(4) or "00"
    minute = m.group(5) or "00"
    sec = m.group(6) or "00"
    tz = m.group(7) or ""

    iso_str = f"{year}-{month}-{day}T{hour}:{minute}:{sec}"
    if tz:
        iso_str += tz
    return iso_str


def _create_embedding_chunks(text: str, chunk_size: int = 500, overlap: int = 50) -> List[Dict[str, Any]]:
    """Split extracted text into overlapping chunks ready for embedding calculation."""
    if not text:
        return []

    chunks: List[Dict[str, Any]] = []
    start = 0
    idx = 0
    text_len = len(text)

    while start < text_len:
        end = min(start + chunk_size, text_len)
        # Try to break at a newline or space if not at the very end
        if end < text_len:
            last_space = text.rfind(" ", start, end)
            last_newline = text.rfind("\n", start, end)
            break_pt = max(last_space, last_newline)
            if break_pt > start + (chunk_size // 2):
                end = break_pt

        chunk_str = text[start:end].strip()
        if chunk_str:
            chunks.append({
                "chunk_index": idx,
                "text": chunk_str,
                "char_start": start,
                "char_end": end,
                "word_count": len(chunk_str.split()),
            })
            idx += 1

        if end >= text_len:
            break
        start = max(end - overlap, start + 1)

    return chunks


def extract_txt_document(file_path: Path) -> Tuple[Dict[str, Any], List[str]]:
    """Extract text and metadata from plain text files."""
    warnings: List[str] = []
    text = ""
    encoding_used = "utf-8"

    for enc in ("utf-8", "utf-8-sig", "latin-1", "cp1252"):
        try:
            with open(file_path, "r", encoding=enc) as f:
                text = f.read()
            encoding_used = enc
            break
        except (UnicodeDecodeError, UnicodeError):
            continue
        except Exception as e:
            warnings.append(f"Error reading file with {enc}: {e}")
            break

    if not text and file_path.stat().st_size > 0 and not warnings:
        warnings.append("Failed to decode text with standard encodings.")

    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    lines = text.splitlines()

    return {
        "text_content": text,
        "encoding": encoding_used,
        "author": None,
        "creation_date": None,
        "modification_date": None,
        "title": None,
        "page_count": 1,
        "paragraph_count": len(paragraphs),
        "line_count": len(lines),
    }, warnings


def extract_docx_document(
    file_path: Path,
    max_entry_size: int = MAX_DOCX_UNCOMPRESSED_ENTRY_SIZE_BYTES,
) -> Tuple[Dict[str, Any], List[str]]:
    """Extract text, paragraphs, and core metadata from DOCX files with decompression & XXE protection."""
    warnings: List[str] = []
    text_content = ""
    author = None
    creation_date = None
    modification_date = None
    title = None
    paragraphs_list: List[str] = []

    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            file_list = zf.namelist()

            # 1. Parse core properties (docProps/core.xml)
            if "docProps/core.xml" in file_list:
                core_xml, read_err = _safe_read_zip_entry(
                    zf, "docProps/core.xml", max_size=max_entry_size
                )
                if read_err:
                    warnings.append(f"Skipping docProps/core.xml: {read_err}")
                elif core_xml:
                    is_safe, sec_err = _is_safe_xml(core_xml)
                    if not is_safe:
                        warnings.append(f"Security rejection in docProps/core.xml: {sec_err}")
                    else:
                        try:
                            root = ET.fromstring(core_xml)
                            for elem in root.iter():
                                tag = elem.tag.split("}")[-1].lower()
                                if elem.text:
                                    val = elem.text.strip()
                                    if tag == "creator":
                                        author = val
                                    elif tag == "created":
                                        creation_date = val
                                    elif tag == "modified":
                                        modification_date = val
                                    elif tag == "title":
                                        title = val
                        except ET.ParseError as e:
                            warnings.append(f"Malformed XML in docProps/core.xml: {e}")
                        except Exception as e:
                            warnings.append(f"Failed to parse docProps/core.xml: {e}")

            # 2. Parse main document body (word/document.xml)
            if "word/document.xml" in file_list:
                doc_xml, read_err = _safe_read_zip_entry(
                    zf, "word/document.xml", max_size=max_entry_size
                )
                if read_err:
                    warnings.append(f"Failed to extract word/document.xml: {read_err}")
                elif doc_xml:
                    is_safe, sec_err = _is_safe_xml(doc_xml)
                    if not is_safe:
                        warnings.append(f"Security rejection in word/document.xml: {sec_err}")
                    else:
                        try:
                            root = ET.fromstring(doc_xml)
                            # W namespace elements: p (paragraph), t (text)
                            for p in root.iter():
                                if p.tag.endswith("}p"):
                                    p_texts = [
                                        node.text
                                        for node in p.iter()
                                        if node.tag.endswith("}t") and node.text
                                    ]
                                    if p_texts:
                                        p_str = "".join(p_texts).strip()
                                        if p_str:
                                            paragraphs_list.append(p_str)
                            text_content = "\n\n".join(paragraphs_list)
                        except ET.ParseError as e:
                            warnings.append(f"Malformed XML in word/document.xml: {e}")
                        except Exception as e:
                            warnings.append(f"Failed to parse word/document.xml: {e}")
            else:
                warnings.append("Invalid DOCX archive: missing word/document.xml.")

    except (zipfile.BadZipFile, zlib.error, EOFError) as e:
        warnings.append(f"Corrupted or invalid DOCX archive: {e}")
    except Exception as e:
        warnings.append(f"Unexpected error extracting DOCX: {e}")

    lines = text_content.splitlines()

    return {
        "text_content": text_content,
        "encoding": "utf-8",
        "author": author,
        "creation_date": creation_date,
        "modification_date": modification_date,
        "title": title,
        "page_count": max(1, len(paragraphs_list) // 4),
        "paragraph_count": len(paragraphs_list),
        "line_count": len(lines),
    }, warnings


def extract_pdf_document(file_path: Path) -> Tuple[Dict[str, Any], List[str]]:
    """Extract text and trailer Info metadata from PDF documents."""
    warnings: List[str] = []
    text_content = ""
    author = None
    creation_date = None
    modification_date = None
    title = None
    page_count = 1

    try:
        with open(file_path, "rb") as f:
            raw_data = f.read()

        if len(raw_data) < 8 or not raw_data.startswith(b"%PDF-"):
            warnings.append("File does not start with valid %PDF- header.")
            return {
                "text_content": "",
                "encoding": "binary",
                "author": None,
                "creation_date": None,
                "modification_date": None,
                "title": None,
                "page_count": 0,
                "paragraph_count": 0,
                "line_count": 0,
            }, warnings

        # 1. Extract metadata from Info dictionary
        for key, target_field in [
            (b"Author", "author"),
            (b"CreationDate", "creation_date"),
            (b"ModDate", "modification_date"),
            (b"Title", "title"),
        ]:
            match = re.search(rb"/" + key + rb"\s*\((.*?)\)", raw_data)
            if match:
                val = match.group(1).decode("latin-1", errors="ignore").strip()
                if target_field == "author":
                    author = val
                elif target_field == "title":
                    title = val
                elif target_field in ("creation_date", "modification_date"):
                    parsed_dt = _parse_pdf_date(val)
                    if target_field == "creation_date":
                        creation_date = parsed_dt
                    else:
                        modification_date = parsed_dt

        # 2. Count pages
        pages = len(re.findall(rb"/Type\s*/Page[^s]", raw_data))
        if pages > 0:
            page_count = pages

        # 3. Extract readable text from content streams
        # Scan for stream ... endstream blocks
        stream_matches = re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw_data, re.DOTALL)
        extracted_text_blocks = []

        for sm in stream_matches:
            stream_data = sm.group(1)
            # Try decompressing with zlib if flate compressed
            decompressed = None
            try:
                decompressed = zlib.decompress(stream_data)
            except Exception:
                decompressed = stream_data

            if decompressed:
                # Extract text within BT ... ET blocks
                bt_blocks = re.findall(rb"BT\s*(.*?)\s*ET", decompressed, re.DOTALL)
                for bt in bt_blocks:
                    # Extract string literals in (...) Tj or [...] TJ
                    # Match (...) Tj
                    tj_matches = re.findall(rb"\((.*?)\)\s*Tj", bt)
                    for tj in tj_matches:
                        try:
                            s = tj.decode("latin-1", errors="ignore")
                            if s.strip():
                                extracted_text_blocks.append(s.strip())
                        except Exception:
                            pass

                    # Match [...] TJ
                    array_matches = re.findall(rb"\[(.*?)\]\s*TJ", bt, re.DOTALL)
                    for arr in array_matches:
                        # Extract inner (...) strings
                        inner_strings = re.findall(rb"\((.*?)\)", arr)
                        combined = "".join(
                            s.decode("latin-1", errors="ignore") for s in inner_strings
                        )
                        if combined.strip():
                            extracted_text_blocks.append(combined.strip())

        if extracted_text_blocks:
            text_content = "\n".join(extracted_text_blocks)
        else:
            # Fallback: scan for any readable ASCII sequences longer than 4 chars
            ascii_words = re.findall(rb"[a-zA-Z0-9.,;:!? \'\"]{5,}", raw_data)
            clean_words = []
            for w in ascii_words:
                decoded = w.decode("ascii", errors="ignore").strip()
                if not decoded.startswith("/") and len(decoded) > 8:
                    clean_words.append(decoded)
            if clean_words:
                text_content = " ".join(clean_words[:100])

    except Exception as e:
        warnings.append(f"Error parsing PDF document: {e}")

    paragraphs = [p.strip() for p in text_content.split("\n\n") if p.strip()]
    lines = text_content.splitlines()

    return {
        "text_content": text_content,
        "encoding": "utf-8",
        "author": author,
        "creation_date": creation_date,
        "modification_date": modification_date,
        "title": title,
        "page_count": page_count,
        "paragraph_count": len(paragraphs),
        "line_count": len(lines),
    }, warnings


def extract_document_features(file_path: Path) -> Tuple[Dict[str, Any], List[str]]:
    """Extract complete text, metadata, and embedding-ready chunks from a document."""
    features: Dict[str, Any] = {
        "format": file_path.suffix.lstrip(".").upper(),
        "file_size_bytes": 0,
        "title": None,
        "author": None,
        "creation_date": None,
        "modification_date": None,
        "page_count": 0,
        "text_preview": "",
        "full_text": "",
        "stats": {
            "character_count": 0,
            "word_count": 0,
            "paragraph_count": 0,
            "line_count": 0,
            "estimated_tokens": 0,
        },
        "embedding_chunks": [],
    }
    warnings: List[str] = []

    if not file_path.exists():
        return features, [f"Document file does not exist: {file_path}"]

    try:
        stat = file_path.stat()
        features["file_size_bytes"] = stat.st_size
        if stat.st_size == 0:
            return features, ["Document file is empty (0 bytes)."]

        ext = file_path.suffix.lower()

        if ext == ".txt":
            doc_data, doc_warnings = extract_txt_document(file_path)
        elif ext == ".docx":
            doc_data, doc_warnings = extract_docx_document(file_path)
        elif ext == ".pdf":
            doc_data, doc_warnings = extract_pdf_document(file_path)
        else:
            return features, [f"Unsupported document format: {ext}"]

        warnings.extend(doc_warnings)

        full_text = doc_data["text_content"]
        features["full_text"] = full_text
        features["text_preview"] = full_text[:300].strip() if full_text else ""
        features["title"] = doc_data["title"]
        features["author"] = doc_data["author"]
        features["creation_date"] = doc_data["creation_date"]
        features["modification_date"] = doc_data["modification_date"]
        features["page_count"] = doc_data["page_count"]

        # Calculate text statistics
        char_count = len(full_text)
        word_count = len(full_text.split())
        features["stats"] = {
            "character_count": char_count,
            "word_count": word_count,
            "paragraph_count": doc_data["paragraph_count"],
            "line_count": doc_data["line_count"],
            "estimated_tokens": max(1, math.ceil(char_count / 4.0)) if char_count > 0 else 0,
        }

        # Generate embedding chunks
        features["embedding_chunks"] = _create_embedding_chunks(full_text)

        if not full_text.strip() and not warnings:
            warnings.append("Document extracted with empty readable text content.")

    except Exception as e:
        warnings.append(f"Unexpected error during document extraction: {str(e)}")

    return features, warnings
