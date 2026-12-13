"""Image feature extractor for forensic assets.

Extracts:
- Image dimensions, aspect ratio, format, file size.
- EXIF technical properties (camera make/model, software, capture date, ISO, exposure).
- GPS coordinates (latitude, longitude, altitude) converted to decimal degrees.
- Graceful handling of missing or corrupted EXIF data.
"""

import math
import re
import struct
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _clean_timezone_offset(val: Any) -> Optional[str]:
    """Validate and normalize EXIF timezone offset string.

    Standards compliance: EXIF 2.31 tags 0x9010, 0x9011, 0x9012 format as
    '+HH:MM', '-HH:MM', or 'Z'. Tolerates non-colon variants '+HHMM' / '-HHMM'.
    Returns None if missing or malformed, without guessing or assuming local time.
    """
    if val is None:
        return None
    raw = str(val).strip("\x00").strip()
    if not raw:
        return None
    # Standard format: +HH:MM, -HH:MM, or Z
    if re.match(r"^[+-]\d{2}:\d{2}$", raw) or raw == "Z":
        return raw
    # Non-colon offset format: +HHMM or -HHMM
    m = re.match(r"^([+-]\d{2})(\d{2})$", raw)
    if m:
        return f"{m.group(1)}:{m.group(2)}"
    return None


def _convert_rational_to_float(num: int, den: int) -> Optional[float]:
    """Safely convert rational fraction to float."""
    if den == 0:
        return None
    return round(num / den, 6)


def _dms_to_decimal(dms: List[Tuple[int, int]], ref: str) -> Optional[float]:
    """Convert degrees/minutes/seconds rational tuples to decimal degrees."""
    if len(dms) < 3:
        return None
    try:
        deg = dms[0][0] / dms[0][1] if dms[0][1] != 0 else 0.0
        minute = dms[1][0] / dms[1][1] if dms[1][1] != 0 else 0.0
        sec = dms[2][0] / dms[2][1] if dms[2][1] != 0 else 0.0

        decimal = deg + (minute / 60.0) + (sec / 3600.0)
        if ref.upper() in ("S", "W"):
            decimal = -decimal
        return round(decimal, 6)
    except Exception:
        return None


def _parse_tiff_ifd(
    data: bytes,
    offset: int,
    endian: str,
    visited_offsets: Optional[set] = None,
) -> Tuple[Dict[int, Any], List[str]]:
    """Parse TIFF IFD tags starting at offset."""
    tags: Dict[int, Any] = {}
    warnings: List[str] = []

    if visited_offsets is None:
        visited_offsets = set()

    if offset in visited_offsets or offset + 2 > len(data):
        return tags, warnings
    visited_offsets.add(offset)

    try:
        num_entries = struct.unpack(f"{endian}H", data[offset : offset + 2])[0]
    except Exception as e:
        warnings.append(f"Failed to read IFD entry count at offset {offset}: {e}")
        return tags, warnings

    entry_offset = offset + 2
    for _ in range(num_entries):
        if entry_offset + 12 > len(data):
            warnings.append("Truncated IFD entry encountered.")
            break

        tag_id, tag_type, count, val_or_offset = struct.unpack(
            f"{endian}HHI4s", data[entry_offset : entry_offset + 12]
        )
        entry_offset += 12

        try:
            # Type 1: BYTE, 2: ASCII, 3: SHORT, 4: LONG, 5: RATIONAL, 7: UNDEFINED, 10: SRATIONAL
            if tag_type == 2:  # ASCII
                if count <= 4:
                    raw_str = val_or_offset[:count]
                else:
                    val_ptr = struct.unpack(f"{endian}I", val_or_offset)[0]
                    raw_str = data[val_ptr : val_ptr + count]
                tags[tag_id] = raw_str.decode("latin-1", errors="ignore").rstrip("\x00").strip()

            elif tag_type == 3:  # SHORT
                val = struct.unpack(f"{endian}H", val_or_offset[:2])[0]
                tags[tag_id] = val

            elif tag_type == 4:  # LONG
                val = struct.unpack(f"{endian}I", val_or_offset)[0]
                tags[tag_id] = val

            elif tag_type in (5, 10):  # RATIONAL / SRATIONAL (8 bytes per value: 2 x 4-byte integers)
                val_ptr = struct.unpack(f"{endian}I", val_or_offset)[0]
                fmt_int = "i" if tag_type == 10 else "I"
                rationals = []
                for c in range(count):
                    chunk_ptr = val_ptr + (c * 8)
                    if chunk_ptr + 8 <= len(data):
                        num, den = struct.unpack(
                            f"{endian}{fmt_int}{fmt_int}",
                            data[chunk_ptr : chunk_ptr + 8],
                        )
                        rationals.append((num, den))
                if count == 1 and rationals:
                    tags[tag_id] = rationals[0]
                else:
                    tags[tag_id] = rationals

            elif tag_type in (1, 7):  # BYTE or UNDEFINED
                if count <= 4:
                    tags[tag_id] = val_or_offset[:count]
                else:
                    val_ptr = struct.unpack(f"{endian}I", val_or_offset)[0]
                    tags[tag_id] = data[val_ptr : val_ptr + count]
        except Exception as e:
            warnings.append(f"Could not parse tag 0x{tag_id:04X}: {e}")

    return tags, warnings


def parse_exif_payload(exif_bytes: bytes) -> Tuple[Dict[str, Any], List[str]]:
    """Parse raw EXIF bytes starting with TIFF header."""
    result: Dict[str, Any] = {
        "camera": {},
        "temporal": {},
        "gps": None,
        "technical": {},
    }
    warnings: List[str] = []

    if len(exif_bytes) < 8:
        return result, ["EXIF payload too short to contain TIFF header."]

    endian_sig = exif_bytes[:2]
    if endian_sig == b"II":
        endian = "<"
    elif endian_sig == b"MM":
        endian = ">"
    else:
        return result, [f"Invalid TIFF endian marker: {endian_sig.hex()}"]

    try:
        magic = struct.unpack(f"{endian}H", exif_bytes[2:4])[0]
        if magic != 42:
            return result, [f"Invalid TIFF magic number: {magic}"]

        first_ifd_offset = struct.unpack(f"{endian}I", exif_bytes[4:8])[0]
    except Exception as e:
        return result, [f"Corrupted TIFF header: {e}"]

    # 1. Parse IFD0
    ifd0, ifd0_warnings = _parse_tiff_ifd(exif_bytes, first_ifd_offset, endian)
    warnings.extend(ifd0_warnings)

    # Extract Camera & Software from IFD0
    if 0x010F in ifd0:
        result["camera"]["make"] = str(ifd0[0x010F]).strip("\x00").strip()
    if 0x0110 in ifd0:
        result["camera"]["model"] = str(ifd0[0x0110]).strip("\x00").strip()
    if 0x0131 in ifd0:
        result["camera"]["software"] = str(ifd0[0x0131]).strip("\x00").strip()
    if 0x0132 in ifd0:
        raw_dt = str(ifd0[0x0132]).strip("\x00").strip()
        result["temporal"]["modify_date"] = raw_dt
        if len(raw_dt) >= 19 and raw_dt[4] == ":" and raw_dt[7] == ":":
            result["temporal"]["iso_modify_date"] = raw_dt[:10].replace(":", "-") + "T" + raw_dt[11:19]

    # 2. Parse Exif SubIFD if present
    exif_ifd_ptr = ifd0.get(0x8769)
    if isinstance(exif_ifd_ptr, int):
        sub_ifd, sub_warnings = _parse_tiff_ifd(exif_bytes, exif_ifd_ptr, endian)
        warnings.extend(sub_warnings)

        # Dates: capture_date (0x9003), digitized_date (0x9004)
        for tag, key in (
            (0x9003, "capture_date"),
            (0x9004, "digitized_date"),
        ):
            if tag in sub_ifd:
                dt_str = str(sub_ifd[tag]).strip("\x00").strip()
                result["temporal"][key] = dt_str
                if len(dt_str) >= 19 and dt_str[4] == ":" and dt_str[7] == ":":
                    result["temporal"][f"iso_{key}"] = (
                        dt_str[:10].replace(":", "-") + "T" + dt_str[11:19]
                    )

        # Timezone Offset Extraction (EXIF 2.31 tags 0x9010, 0x9011, 0x9012)
        # 0x9010: OffsetTime (modify date offset)
        offset_time = _clean_timezone_offset(sub_ifd.get(0x9010) or ifd0.get(0x9010))
        if offset_time:
            result["temporal"]["offset_time"] = offset_time
            if "iso_modify_date" in result["temporal"] and not result["temporal"]["iso_modify_date"].endswith(offset_time):
                result["temporal"]["iso_modify_date"] += offset_time

        # 0x9011: OffsetTimeOriginal (capture date offset)
        offset_orig = _clean_timezone_offset(sub_ifd.get(0x9011))
        if offset_orig:
            result["temporal"]["offset_time_original"] = offset_orig
            if "iso_capture_date" in result["temporal"] and not result["temporal"]["iso_capture_date"].endswith(offset_orig):
                result["temporal"]["iso_capture_date"] += offset_orig

        # 0x9012: OffsetTimeDigitized (digitized date offset)
        offset_dig = _clean_timezone_offset(sub_ifd.get(0x9012))
        if offset_dig:
            result["temporal"]["offset_time_digitized"] = offset_dig
            if "iso_digitized_date" in result["temporal"] and not result["temporal"]["iso_digitized_date"].endswith(offset_dig):
                result["temporal"]["iso_digitized_date"] += offset_dig

        # SubSecTime tags (0x9290, 0x9291, 0x9292)
        for sub_tag, sub_key in (
            (0x9290, "subsec_time"),
            (0x9291, "subsec_time_original"),
            (0x9292, "subsec_time_digitized"),
        ):
            if sub_tag in sub_ifd:
                sub_val = str(sub_ifd[sub_tag]).strip("\x00").strip()
                if sub_val.isdigit():
                    result["temporal"][sub_key] = sub_val

        # ISO
        if 0x8827 in sub_ifd:
            result["technical"]["iso"] = sub_ifd[0x8827]

        # Exposure time (rational)
        if 0x829A in sub_ifd:
            exp = sub_ifd[0x829A]
            if isinstance(exp, tuple) and len(exp) == 2:
                num, den = exp
                if num == 1:
                    result["technical"]["exposure_time"] = f"1/{den}"
                else:
                    flt = _convert_rational_to_float(num, den)
                    result["technical"]["exposure_time"] = f"{flt}s" if flt else None

        # F-Number (rational)
        if 0x829D in sub_ifd:
            fnum = sub_ifd[0x829D]
            if isinstance(fnum, tuple) and len(fnum) == 2:
                result["technical"]["f_number"] = _convert_rational_to_float(fnum[0], fnum[1])

        # Focal Length (rational)
        if 0x920A in sub_ifd:
            focal = sub_ifd[0x920A]
            if isinstance(focal, tuple) and len(focal) == 2:
                result["technical"]["focal_length_mm"] = _convert_rational_to_float(focal[0], focal[1])

    # Fallback for OffsetTime in IFD0 if not in SubIFD
    if "offset_time" not in result["temporal"] and 0x9010 in ifd0:
        offset_time = _clean_timezone_offset(ifd0[0x9010])
        if offset_time:
            result["temporal"]["offset_time"] = offset_time
            if "iso_modify_date" in result["temporal"] and not result["temporal"]["iso_modify_date"].endswith(offset_time):
                result["temporal"]["iso_modify_date"] += offset_time

    # 3. Parse GPS SubIFD if present
    gps_ifd_ptr = ifd0.get(0x8825)
    if isinstance(gps_ifd_ptr, int):
        gps_ifd, gps_warnings = _parse_tiff_ifd(exif_bytes, gps_ifd_ptr, endian)
        warnings.extend(gps_warnings)

        lat_ref = gps_ifd.get(0x0001)
        lat_dms = gps_ifd.get(0x0002)
        lon_ref = gps_ifd.get(0x0003)
        lon_dms = gps_ifd.get(0x0004)
        alt_ref = gps_ifd.get(0x0005, 0)
        alt_val = gps_ifd.get(0x0006)

        gps_data: Dict[str, Any] = {}
        if lat_ref and lat_dms and isinstance(lat_dms, list):
            lat_dec = _dms_to_decimal(lat_dms, str(lat_ref))
            if lat_dec is not None:
                gps_data["latitude"] = lat_dec
                gps_data["latitude_ref"] = str(lat_ref)

        if lon_ref and lon_dms and isinstance(lon_dms, list):
            lon_dec = _dms_to_decimal(lon_dms, str(lon_ref))
            if lon_dec is not None:
                gps_data["longitude"] = lon_dec
                gps_data["longitude_ref"] = str(lon_ref)

        if alt_val and isinstance(alt_val, tuple) and len(alt_val) == 2:
            alt_m = _convert_rational_to_float(alt_val[0], alt_val[1])
            if alt_m is not None:
                if alt_ref == 1:
                    alt_m = -alt_m
                gps_data["altitude_meters"] = alt_m

        # GPS DateStamp (0x001D) and GPSTimeStamp (0x0007) -> UTC fix (preserve incomplete safely)
        gps_date_raw = gps_ifd.get(0x001D)
        gps_time_raw = gps_ifd.get(0x0007)
        if gps_date_raw:
            gps_data["gps_datestamp"] = str(gps_date_raw).strip("\x00").strip()
        if isinstance(gps_time_raw, list) and len(gps_time_raw) >= 3:
            try:
                hh = gps_time_raw[0][0] / gps_time_raw[0][1] if gps_time_raw[0][1] else None
                mm = gps_time_raw[1][0] / gps_time_raw[1][1] if gps_time_raw[1][1] else None
                ss = gps_time_raw[2][0] / gps_time_raw[2][1] if gps_time_raw[2][1] else None
                if (
                    hh is not None
                    and mm is not None
                    and ss is not None
                    and 0 <= hh < 24
                    and 0 <= mm < 60
                    and 0 <= ss < 60
                ):
                    hh_i = int(hh)
                    mm_i = int(mm)
                    # Carry fractional parts of hours/minutes if camera stored non-integer HH/MM
                    rem_m = (hh - hh_i) * 60.0 + mm
                    mm_i = int(rem_m)
                    total_s = (rem_m - mm_i) * 60.0 + ss
                    sec_i = int(total_s)
                    frac = round(total_s - sec_i, 6)
                    if frac >= 1.0:
                        sec_i += 1
                        frac = 0.0
                    if 0 <= sec_i < 60:
                        if frac > 0:
                            frac_digits = f"{frac:.6f}".split(".")[1].rstrip("0")
                            gps_data["gps_timestamp"] = f"{hh_i:02d}:{mm_i:02d}:{sec_i:02d}.{frac_digits}"
                        else:
                            gps_data["gps_timestamp"] = f"{hh_i:02d}:{mm_i:02d}:{sec_i:02d}"

                        if "gps_datestamp" in gps_data:
                            date_part = gps_data["gps_datestamp"].replace(":", "-")
                            # Validate calendar date before emitting combined UTC string
                            from datetime import datetime as _dt
                            try:
                                _dt.strptime(date_part, "%Y-%m-%d")
                                gps_data["gps_datetime_utc"] = f"{date_part}T{gps_data['gps_timestamp']}Z"
                            except ValueError:
                                warnings.append(f"Invalid EXIF GPSDateStamp '{gps_data['gps_datestamp']}'.")
                else:
                    warnings.append("Out-of-range EXIF GPSTimeStamp rational values ignored.")
            except Exception as e:
                warnings.append(f"Failed to decode EXIF GPSTimeStamp: {e}")

        if gps_data:
            result["gps"] = gps_data

    # Remove empty sub-dictionaries if no data found
    if not result["camera"]:
        result["camera"] = None
    if not result["temporal"]:
        result["temporal"] = None
    if not result["technical"]:
        result["technical"] = None

    return result, warnings


def extract_image_features(file_path: Path) -> Tuple[Dict[str, Any], List[str]]:
    """Extract complete structural and metadata features from an image file."""
    features: Dict[str, Any] = {
        "format": file_path.suffix.lstrip(".").upper(),
        "file_size_bytes": 0,
        "width": None,
        "height": None,
        "aspect_ratio": None,
        "has_exif": False,
        "camera": None,
        "temporal": None,
        "gps": None,
        "technical": None,
    }
    warnings: List[str] = []

    if not file_path.exists():
        return features, [f"Image file does not exist: {file_path}"]

    try:
        stat = file_path.stat()
        features["file_size_bytes"] = stat.st_size
        if stat.st_size == 0:
            return features, ["Image file is empty (0 bytes)."]

        ext = file_path.suffix.lower()

        with open(file_path, "rb") as f:
            header = f.read(65536)

        # -----------------------------------------------------------------
        # PNG Image Parsing
        # -----------------------------------------------------------------
        if ext == ".png":
            if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
                warnings.append("Invalid PNG file signature.")
            else:
                width, height = struct.unpack(">II", header[16:24])
                features["width"] = width
                features["height"] = height
                features["color_type"] = header[25] if len(header) > 25 else None

        # -----------------------------------------------------------------
        # WEBP Image Parsing
        # -----------------------------------------------------------------
        elif ext == ".webp":
            if len(header) < 30 or header[:4] != b"RIFF" or header[8:12] != b"WEBP":
                warnings.append("Invalid WEBP RIFF header.")
            else:
                chunk = header[12:16]
                if chunk == b"VP8 ":
                    w, h = struct.unpack("<HH", header[26:30])
                    features["width"] = w & 0x3FFF
                    features["height"] = h & 0x3FFF
                elif chunk == b"VP8L":
                    b0, b1, b2, b3 = header[21:25]
                    features["width"] = 1 + (((b1 & 0x3F) << 8) | b0)
                    features["height"] = 1 + (((b3 & 0xF) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6))
                elif chunk == b"VP8X":
                    w = struct.unpack("<I", header[24:27] + b"\x00")[0] + 1
                    h = struct.unpack("<I", header[27:30] + b"\x00")[0] + 1
                    features["width"] = w
                    features["height"] = h

        # -----------------------------------------------------------------
        # JPEG Image Parsing & EXIF Extraction
        # -----------------------------------------------------------------
        elif ext in (".jpg", ".jpeg"):
            with open(file_path, "rb") as f:
                content = f.read()

            if len(content) < 4 or content[:2] != b"\xFF\xD8":
                warnings.append("Invalid JPEG SOI marker.")
            else:
                idx = 2
                while idx < len(content) - 4:
                    if content[idx] != 0xFF:
                        idx += 1
                        continue

                    marker = content[idx + 1]
                    # Skip fill bytes
                    if marker in (0xFF, 0x00):
                        idx += 1
                        continue

                    # SOF markers: frame dimensions
                    if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB):
                        if idx + 9 <= len(content):
                            h, w = struct.unpack(">HH", content[idx + 5 : idx + 9])
                            features["height"] = h
                            features["width"] = w

                    # APP1 marker: EXIF or XMP
                    elif marker == 0xE1:
                        if idx + 4 <= len(content):
                            length = struct.unpack(">H", content[idx + 2 : idx + 4])[0]
                            app1 = content[idx + 4 : idx + 2 + length]
                            if app1.startswith(b"Exif\x00\x00"):
                                features["has_exif"] = True
                                exif_body = app1[6:]
                                parsed_exif, exif_warnings = parse_exif_payload(exif_body)
                                warnings.extend(exif_warnings)
                                features["camera"] = parsed_exif["camera"]
                                features["temporal"] = parsed_exif["temporal"]
                                features["gps"] = parsed_exif["gps"]
                                features["technical"] = parsed_exif["technical"]

                    # Advance to next marker
                    if idx + 4 <= len(content):
                        length = struct.unpack(">H", content[idx + 2 : idx + 4])[0]
                        idx += 2 + length
                    else:
                        break

        # Calculate Aspect Ratio if dimensions exist
        if features["width"] and features["height"] and features["height"] > 0:
            w, h = features["width"], features["height"]
            gcd = math.gcd(w, h)
            features["aspect_ratio"] = f"{w // gcd}:{h // gcd}"
        elif features["file_size_bytes"] > 0 and (features["width"] is None or features["height"] is None):
            warnings.append("Could not determine valid image dimensions (corrupted or unsupported frame format).")

    except Exception as e:
        warnings.append(f"Unexpected error during image extraction: {str(e)}")

    return features, warnings
