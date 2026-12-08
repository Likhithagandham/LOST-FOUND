"""Image intelligence that runs locally with Pillow + NumPy.

* `sanitize_image` validates and re-encodes uploads (strips EXIF/GPS metadata).
* `image_fingerprint` computes a perceptual hash, colour histogram and dominant colours
  once at intake, so matching later is a cheap vector comparison.
"""
from __future__ import annotations

import colorsys
import io
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

ALLOWED_FORMATS = frozenset({"JPEG", "PNG", "WEBP"})
HIST_BINS = 4  # per channel -> 64-dim histogram
Image.MAX_IMAGE_PIXELS = 40_000_000  # decompression-bomb guard


class InvalidImageError(ValueError):
    pass


@dataclass(frozen=True)
class ImageFingerprint:
    dhash: str                 # 64-bit difference hash, hex
    histogram: list[float]     # normalised RGB histogram
    colors: list[str]          # dominant colour names


def sanitize_image(data: bytes, max_side: int) -> bytes:
    """Verify the bytes really are an allowed image, then re-encode as clean JPEG.

    Re-encoding drops EXIF (which can contain GPS coordinates of the finder's home),
    neutralises polyglot files and bounds the stored size.
    """
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in ALLOWED_FORMATS:
                raise InvalidImageError(f"Unsupported image format: {probe.format}")
            probe.verify()
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((max_side, max_side))
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=85, optimize=True)
            return out.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise InvalidImageError("File is not a valid image") from exc


def _dhash(img: Image.Image) -> str:
    gray = np.asarray(img.convert("L").resize((9, 8), Image.Resampling.LANCZOS), dtype=np.int16)
    bits = (gray[:, 1:] > gray[:, :-1]).flatten()
    return f"{int(''.join('1' if b else '0' for b in bits), 2):016x}"


def _color_name(rgb: tuple[int, int, int]) -> str:
    r, g, b = (c / 255 for c in rgb)
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if v < 0.2:
        return "black"
    if s < 0.15:
        return "white" if v > 0.85 else "gray"
    deg = h * 360
    if deg < 15 or deg >= 345:
        return "red" if v > 0.35 else "brown"
    if deg < 40:
        return "orange" if v > 0.6 else "brown"
    if deg < 70:
        return "yellow"
    if deg < 170:
        return "green"
    if deg < 255:
        return "blue"
    if deg < 290:
        return "purple"
    return "pink"


def image_fingerprint(jpeg: bytes) -> ImageFingerprint:
    with Image.open(io.BytesIO(jpeg)) as img:
        img = img.convert("RGB")
        small = img.resize((64, 64))
        pixels = np.asarray(small).reshape(-1, 3)

        idx = (pixels // (256 // HIST_BINS)).astype(np.int32)
        flat = idx[:, 0] * HIST_BINS * HIST_BINS + idx[:, 1] * HIST_BINS + idx[:, 2]
        hist = np.bincount(flat, minlength=HIST_BINS ** 3).astype(float)
        hist /= hist.sum()

        # Dominant colours from the centre crop (where the object usually is).
        w, h = small.size
        centre = small.crop((w // 6, h // 6, w - w // 6, h - h // 6))
        quant = centre.quantize(colors=4, method=Image.Quantize.MEDIANCUT)
        palette = quant.getpalette() or []
        counts = sorted(quant.getcolors() or [], reverse=True)
        names: list[str] = []
        total = sum(c for c, _ in counts) or 1
        for count, index in counts:
            if count / total < 0.15:
                continue
            rgb = tuple(palette[index * 3: index * 3 + 3])
            name = _color_name(rgb)  # type: ignore[arg-type]
            if name not in names:
                names.append(name)

        return ImageFingerprint(dhash=_dhash(img), histogram=[round(x, 5) for x in hist], colors=names)


def hash_similarity(a: str, b: str) -> float:
    return 1.0 - bin(int(a, 16) ^ int(b, 16)).count("1") / 64.0


def histogram_similarity(a: list[float], b: list[float]) -> float:
    """Histogram intersection in [0, 1]."""
    return float(np.minimum(np.asarray(a), np.asarray(b)).sum())


def image_similarity(a: ImageFingerprint, b: ImageFingerprint) -> float:
    return 0.4 * hash_similarity(a.dhash, b.dhash) + 0.6 * histogram_similarity(a.histogram, b.histogram)
