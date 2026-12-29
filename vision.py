"""Screen capture (mss) and OpenCV template matching helpers."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
from pathlib import Path
import re
import time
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
_SPINNER_RING_MASK_CACHE: dict[tuple[int, int], np.ndarray] = {}


def clear_template_cache() -> None:
    """Clear cached template images from memory."""
    _template_cache.clear()


def resolve_template_path(template_name: str | Path) -> Path:
    """Resolve a template key or filename relative to ``config.TEMPLATES_DIR``."""
    if not isinstance(template_name, Path):
        template_name = config.TEMPLATES.get(str(template_name), str(template_name))
    path = Path(template_name)
    if path.is_absolute():
        return path
    return config.TEMPLATES_DIR / path


def get_threshold(template_name: str, override: float | None = None) -> float:
    """Return the matching confidence threshold for a template."""
    if override is not None:
        return override
    mapped = config.TEMPLATES.get(template_name, template_name)
    filename = Path(mapped).name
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


def capture_region(region: tuple[int, int, int, int] | dict[str, int]) -> np.ndarray:
    """Capture a specific ``(left, top, width, height)`` or dict region as BGR."""
    if isinstance(region, dict):
        region_dict = region
    else:
        left, top, width, height = region
        region_dict = {
            "left": int(left),
            "top": int(top),
            "width": int(width),
            "height": int(height),
        }
    frame, _, _ = capture_screen(region=region_dict)
    return frame


def capture_full_screen(monitor_index: int = config.MONITOR_INDEX) -> np.ndarray:
    """Capture the full configured monitor and return its BGR numpy array."""
    frame, _, _ = capture_screen(region=None, monitor_index=monitor_index)
    return frame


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


def _get_spinner_ring_mask(height: int, width: int) -> np.ndarray:
    """Return cached boolean mask for the 12-spoke spinner annulus (24 <= r <= 74)."""
    key = (height, width)
    cached = _SPINNER_RING_MASK_CACHE.get(key)
    if cached is not None:
        return cached
    cy, cx = height // 2, width // 2
    y_coords, x_coords = np.ogrid[:height, :width]
    dist_sq = (x_coords - cx) ** 2 + (y_coords - cy) ** 2
    mask = (dist_sq >= 24 ** 2) & (dist_sq <= 74 ** 2)
    _SPINNER_RING_MASK_CACHE[key] = mask
    return mask


SPINNER_MOTION_DELAY = 0.20
SPINNER_MIN_MOTION_DIFF = 3.0


def is_loading_spinner_visible(
    frame: np.ndarray | None = None,
    require_motion: bool | None = None,
) -> bool:
    """Return True if the centered white 12-spoke loading spinner is visible."""
    if require_motion is None:
        require_motion = frame is None

    left, top, width, height = config.SPINNER_REGION
    if frame is None:
        crop = capture_region(config.SPINNER_REGION)
    elif frame.shape[:2] == (height, width):
        crop = frame
    else:
        crop = frame[top : top + height, left : left + width]

    if crop.size == 0:
        return False

    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    ring_mask = _get_spinner_ring_mask(crop.shape[0], crop.shape[1])
    total_ring_pixels = int(np.count_nonzero(ring_mask))
    if total_ring_pixels <= 0:
        return False

    white_mask = (hsv[:, :, 1] <= 30) & (hsv[:, :, 2] >= 225)
    white_pixels_in_ring = int(np.count_nonzero(ring_mask & white_mask))
    white_ratio = white_pixels_in_ring / total_ring_pixels
    if not (0.07 <= white_ratio <= 0.38):
        return False

    if not require_motion:
        return True

    time.sleep(SPINNER_MOTION_DELAY)
    crop2 = capture_region(config.SPINNER_REGION)
    if crop2.size == 0 or crop2.shape != crop.shape:
        return False

    gray1 = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    gray2 = cv2.cvtColor(crop2, cv2.COLOR_BGR2GRAY)
    motion_diff = float(
        np.mean(
            np.abs(
                gray2[ring_mask].astype(np.float32)
                - gray1[ring_mask].astype(np.float32)
            )
        )
    )
    return motion_diff >= SPINNER_MIN_MOTION_DIFF


def find_blue_coord_link(
    region: tuple[int, int, int, int],
    frame: np.ndarray | None = None,
) -> tuple[int, int] | None:
    """Return desktop ``(cx, cy)`` of the blue coordinate link in ``region``, or ``None``."""
    x, y, w, h = region
    if w <= 0 or h <= 0:
        return None

    if frame is None:
        crop = capture_region(region)
    elif frame.shape[:2] == (h, w):
        crop = frame
    else:
        crop = frame[y : y + h, x : x + w]

    if crop.size == 0:
        return None

    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    mask = (
        (hsv[:, :, 0] >= 95)
        & (hsv[:, :, 0] <= 125)
        & (hsv[:, :, 1] >= 90)
        & (hsv[:, :, 2] >= 110)
    )
    blue_count = int(np.count_nonzero(mask))
    blue_ratio = blue_count / mask.size
    if blue_count >= 40 and blue_ratio <= 0.35:
        ys, xs = np.nonzero(mask)
        cx = int(np.mean(xs))
        cy = int(np.mean(ys))
        return (x + cx, y + cy)
    return None
