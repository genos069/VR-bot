"""Screen capture (mss) and OpenCV template matching helpers."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

import cv2
import mss
import numpy as np

import config


def enable_dpi_awareness() -> None:
    """Align process DPI awareness with physical mss pixel coordinates on Windows."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-monitor DPI aware
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


@dataclass(frozen=True)
class MatchResult:
    """Outcome of a single template matching check."""

    template_name: str
    found: bool
    confidence: float
    center: tuple[int, int] | None = None
    bbox: tuple[int, int, int, int] | None = None  # (left, top, width, height)


_template_cache: dict[tuple[str, bool], np.ndarray] = {}
_ocr_engine: Any | None = None
_MARCH_RATIO_RE = re.compile(r"(\d+)\s*/\s*(\d+)")


def clear_template_cache() -> None:
    """Clear cached template images from memory."""
    _template_cache.clear()


def resolve_template_path(template_name: str | Path) -> Path:
    """Resolve a template filename relative to ``config.TEMPLATES_DIR``."""
    path = Path(template_name)
    if path.is_absolute():
        return path
    return config.TEMPLATES_DIR / path


def get_threshold(template_name: str, override: float | None = None) -> float:
    """Return the matching confidence threshold for a template."""
    if override is not None:
        return override
    filename = Path(template_name).name
    if filename in config.TEMPLATE_THRESHOLDS:
        return config.TEMPLATE_THRESHOLDS[filename]
    if filename.startswith("btn_close_ad") and filename.endswith(".png"):
        return config.CLOSE_AD_CONFIDENCE
    return config.DEFAULT_CONFIDENCE


def load_template(
    template_name: str | Path,
    grayscale: bool = config.MATCH_GRAYSCALE,
) -> np.ndarray:
    """Load and cache a template PNG in BGR (or grayscale) format."""
    path = resolve_template_path(template_name)
    cache_key = (str(path), grayscale)
    if cache_key in _template_cache:
        return _template_cache[cache_key]

    if not path.is_file():
        raise FileNotFoundError(f"Template not found: {path}")

    img = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise ValueError(f"Failed to decode template image: {path}")

    # Normalize alpha/grayscale channels so template matches mss BGR frames.
    if img.ndim == 2:
        prepared = img if grayscale else cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    elif img.shape[2] == 4:
        bgr = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
        prepared = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) if grayscale else bgr
    else:
        prepared = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if grayscale else img

    _template_cache[cache_key] = prepared
    return prepared


def capture_screen(
    region: dict[str, int] | None = None,
    monitor_index: int = config.MONITOR_INDEX,
) -> tuple[np.ndarray, int, int]:
    """Capture the full monitor or a specific region as a BGR numpy array.

    Returns ``(bgr_image, origin_left, origin_top)`` so matched coordinates
    can be mapped back to absolute desktop coordinates.
    """
    with mss.mss() as sct:
        if region is None:
            if monitor_index < 0 or monitor_index >= len(sct.monitors):
                raise IndexError(
                    f"MONITOR_INDEX {monitor_index} out of range "
                    f"(available: 0..{len(sct.monitors) - 1})."
                )
            target = sct.monitors[monitor_index]
        else:
            if region.get("width", 0) <= 0 or region.get("height", 0) <= 0:
                raise ValueError(f"Invalid capture region dimensions: {region}")
            target = region

        raw = sct.grab(target)
        # mss returns BGRA; drop alpha and ensure contiguous BGR memory for OpenCV.
        frame = np.ascontiguousarray(np.asarray(raw)[:, :, :3])
        return frame, int(target["left"]), int(target["top"])


def match_template(
    screenshot: np.ndarray,
    template: np.ndarray,
    threshold: float,
    origin_x: int = 0,
    origin_y: int = 0,
    grayscale: bool = config.MATCH_GRAYSCALE,
    template_name: str = "",
) -> MatchResult:
    """Run ``TM_CCOEFF_NORMED`` matching on an already-captured BGR screenshot."""
    haystack = (
        cv2.cvtColor(screenshot, cv2.COLOR_BGR2GRAY)
        if grayscale and screenshot.ndim == 3
        else screenshot
    )
    needle = (
        cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)
        if grayscale and template.ndim == 3
        else template
    )

    sh, sw = haystack.shape[:2]
    th, tw = needle.shape[:2]
    if th > sh or tw > sw:
        raise ValueError(
            f"Template '{template_name}' ({tw}x{th}) is larger than capture "
            f"region ({sw}x{sh}). Expand the region or recrop the template."
        )

    result = cv2.matchTemplate(haystack, needle, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(result)
    confidence = float(max_val)
    found = confidence >= threshold

    if not found:
        return MatchResult(
            template_name=template_name,
            found=False,
            confidence=confidence,
        )

    abs_left = origin_x + int(max_loc[0])
    abs_top = origin_y + int(max_loc[1])
    center = (abs_left + tw // 2, abs_top + th // 2)
    return MatchResult(
        template_name=template_name,
        found=True,
        confidence=confidence,
        center=center,
        bbox=(abs_left, abs_top, tw, th),
    )


def find_template(
    template_name: str,
    region: dict[str, int] | None = None,
    threshold: float | None = None,
    grayscale: bool = config.MATCH_GRAYSCALE,
    monitor_index: int = config.MONITOR_INDEX,
) -> MatchResult:
    """Capture the screen/region and locate ``template_name``."""
    template = load_template(template_name, grayscale=grayscale)
    frame, origin_x, origin_y = capture_screen(
        region=region,
        monitor_index=monitor_index,
    )
    effective_threshold = get_threshold(template_name, override=threshold)
    return match_template(
        screenshot=frame,
        template=template,
        threshold=effective_threshold,
        origin_x=origin_x,
        origin_y=origin_y,
        grayscale=grayscale,
        template_name=Path(template_name).name,
    )


def template_exists(
    template_name: str,
    region: dict[str, int] | None = None,
    threshold: float | None = None,
    grayscale: bool = config.MATCH_GRAYSCALE,
    monitor_index: int = config.MONITOR_INDEX,
) -> bool:
    """Return True if ``template_name`` is detected above threshold."""
    return find_template(
        template_name=template_name,
        region=region,
        threshold=threshold,
        grayscale=grayscale,
        monitor_index=monitor_index,
    ).found


def _get_ocr_engine() -> Any:
    """Lazily initialize and cache a single RapidOCR instance."""
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr_onnxruntime import RapidOCR

        _ocr_engine = RapidOCR()
    return _ocr_engine


def _parse_march_ratio(text: str) -> tuple[int, int] | None:
    """Extract and validate ``(current, max_marches)`` from OCR text."""
    match = _MARCH_RATIO_RE.search(text)
    if not match:
        return None
    current = int(match.group(1))
    max_marches = int(match.group(2))
    if 1 <= max_marches <= 7 and 0 <= current <= max_marches:
        return current, max_marches
    return None


def _run_ocr_on_crop(ocr_engine: Any, binary_img: np.ndarray) -> tuple[int, int] | None:
    """Pad a binary crop, run RapidOCR, and parse ``X/Y`` if present."""
    padded = cv2.copyMakeBorder(
        binary_img, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=0
    )
    results, _ = ocr_engine(padded)
    if not results:
        return None
    joined = " ".join(str(item[1]) for item in results if len(item) >= 2 and item[1])
    return _parse_march_ratio(joined)


def read_march_counter() -> tuple[int, int] | None:
    """Read ``(current, max_marches)`` from ``config.MARCH_COUNTER_REGION`` via OCR.

    Returns ``None`` if the counter cannot be read reliably.
    """
    try:
        frame, _, _ = capture_screen(region=config.MARCH_COUNTER_REGION)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        upscaled = cv2.resize(gray, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        ocr_engine = _get_ocr_engine()

        # Primary pass: isolate bright white HUD digits from map background.
        _, bright = cv2.threshold(upscaled, 180, 255, cv2.THRESH_BINARY)
        parsed = _run_ocr_on_crop(ocr_engine, bright)
        if parsed is not None:
            return parsed

        # Fallback pass: Otsu adaptive threshold in case HUD brightness varies.
        _, otsu = cv2.threshold(upscaled, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
        return _run_ocr_on_crop(ocr_engine, otsu)
    except Exception:
        return None
