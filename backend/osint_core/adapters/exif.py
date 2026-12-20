"""EXIF adapter — bounded metadata extraction from an authorized image URL.

The image URL is fetched through the SSRF preflight (public addresses
only, redirects re-checked, 8 MB cap, image sniffed by magic bytes) and
parsed locally with Pillow. EXIF reflects the *file contents* (camera
model, timestamps, embedded geotags) — no device tracking, no facial
recognition, no biometric processing. GPS coordinates, when present, are
reported as image geotags with an explicit privacy note.
"""
from __future__ import annotations

import io
from typing import Any

from .base import AdapterSpec, degraded, guess_target_type, ok
from .http import SafeFetchError, safe_get

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_EXIF_KEYS = 24
WANTED_TAGS = {
    "Make", "Model", "Software", "DateTime", "DateTimeOriginal",
    "DateTimeDigitized", "Artist", "Copyright", "Orientation",
    "LensModel", "ImageDescription", "HostComputer",
}
GPS_TAGS = {
    "GPSLatitudeRef", "GPSLatitude", "GPSLongitudeRef", "GPSLongitude",
    "GPSAltitudeRef", "GPSAltitude",
}

_MAGIC = (
    (b"\xff\xd8\xff", "jpeg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"GIF87a", "gif"),
    (b"GIF89a", "gif"),
)


def _sniff(content: bytes) -> str | None:
    for magic, fmt in _MAGIC:
        if content.startswith(magic):
            return fmt
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"
    return None


def _rational_to_float(value: Any) -> float | None:
    try:
        if hasattr(value, "numerator"):
            return round(value.numerator / value.denominator, 8) if value.denominator else None
        if isinstance(value, (tuple, list)) and len(value) >= 1:
            return _rational_to_float(value[0])
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _dms_to_decimal(dms: Any, ref: str | None) -> float | None:
    try:
        parts = list(dms)
        if len(parts) != 3:
            return None
        degrees = _rational_to_float(parts[0])
        minutes = _rational_to_float(parts[1])
        seconds = _rational_to_float(parts[2])
        if None in (degrees, minutes, seconds):
            return None
        decimal = degrees + minutes / 60.0 + seconds / 3600.0
        if ref in {"S", "W"}:
            decimal = -decimal
        return round(decimal, 6)
    except (TypeError, ValueError):
        return None


def extract_exif(content: bytes) -> dict[str, Any]:
    """Pure parse of image bytes → bounded EXIF dict (raises ValueError)."""
    try:
        from PIL import Image, ExifTags
    except ImportError as exc:  # pragma: no cover - pillow is a pinned dep
        raise RuntimeError("Pillow is not installed") from exc
    fmt = _sniff(content)
    if not fmt:
        raise ValueError("target is not a recognized image (jpeg/png/gif/webp)")
    try:
        image = Image.open(io.BytesIO(content))
        image.load()
    except Exception as exc:  # noqa: BLE001 — corrupt image → client error
        raise ValueError(f"image could not be decoded ({type(exc).__name__})") from exc
    exif = image.getexif()
    if not exif:
        return {"found": False, "format": fmt, "size": list(image.size),
                "exif": {}, "gps": None}
    tag_names = {v: k for k, v in ExifTags.TAGS.items()}
    exif_out: dict[str, Any] = {}
    for wanted in sorted(WANTED_TAGS):
        tag_id = tag_names.get(wanted)
        if tag_id is None or tag_id not in exif:
            continue
        value = exif.get(tag_id)
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="replace")
        exif_out[wanted] = str(value)[:200]
        if len(exif_out) >= MAX_EXIF_KEYS:
            break
    gps: dict[str, Any] | None = None
    gps_ifd = exif.get_ifd(0x8825)  # GPSInfo IFD
    if gps_ifd:
        gpstag = {v: k for k, v in ExifTags.GPSTAGS.items()}
        raw = {gpstag.get(k, str(k)): v for k, v in gps_ifd.items()}
        latitude = _dms_to_decimal(raw.get("GPSLatitude"), raw.get("GPSLatitudeRef"))
        longitude = _dms_to_decimal(raw.get("GPSLongitude"), raw.get("GPSLongitudeRef"))
        if latitude is not None and longitude is not None:
            gps = {"latitude": latitude, "longitude": longitude,
                   "note": "Geotag embedded in the image file — not device tracking."}
    return {"found": True, "format": fmt, "size": list(image.size),
            "exif": exif_out, "gps": gps}


async def run(target: str, params: dict[str, Any]) -> dict[str, Any]:
    target_type = guess_target_type(target)
    if target_type != "url":
        raise ValueError("exif extraction requires an http(s) image URL target")
    try:
        response = await safe_get(
            target, timeout=15.0, max_bytes=MAX_IMAGE_BYTES,
            headers={"Accept": "image/*"},
        )
    except SafeFetchError:
        raise  # route converts to a 400 with a bounded message
    if response.status_code != 200:
        raise ValueError(f"image request returned HTTP {response.status_code}")
    try:
        parsed = extract_exif(response.content)
    except RuntimeError as exc:
        return degraded(SPEC, target, target_type, str(exc))
    parsed["bytes"] = len(response.content)
    parsed["privacy_note"] = (
        "EXIF reflects the image file contents (camera, timestamps, embedded "
        "geotags). No facial recognition or device tracking is performed."
    )
    confidence = 0.85 if parsed.get("found") else 0.5
    return ok(SPEC, target, target_type, parsed, confidence)


SPEC = AdapterSpec(
    name="exif",
    title="EXIF Extractor",
    description="Extract camera/timestamp/geotag metadata from an authorized image URL (SSRF-preflighted, 8 MB cap).",
    category="active",
    source_id="exif",
    provider="NEXUS-OSINT local parser (Pillow)",
    terms="",
    entity_types=frozenset({"url"}),
    run=run,
)
