"""Self-contained IGG Account switcher for Viking Rise."""

from __future__ import annotations

import contextlib
import csv
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
import hashlib
import os
from pathlib import Path
import random
import re
import time
from typing import Any, Callable, Iterator

try:
    import winsound
except ImportError:  # pragma: no cover - non-Windows fallback
    winsound = None  # type: ignore[assignment]

import cv2
from dotenv import load_dotenv
import numpy as np
import pydirectinput

import actions
import config
import vision

load_dotenv(config.BASE_DIR / ".env")


SWITCHER_TEMPLATES_DIR: Path = config.TEMPLATES_DIR / "switcher"

# Relative filenames inside templates/switcher/ (kept separate from config.TEMPLATES)
SWITCHER_TEMPLATES: dict[str, str] = {
    "settings": "btn_settings.png",
    "account": "btn_account.png",
    "switch_account": "btn_switch_account.png",
    "igg_account": "btn_igg_account.png",
    "use_another_igg": "btn_use_another_igg.png",
    "eye_closed": "btn_eye_closed.png",
    "eye_open": "btn_eye_open.png",
    "login": "btn_login.png",
    "back_arrow": "btn_back_arrow.png",
    "continue": "btn_continue.png",
    "confirm_blue": "btn_confirm_blue.png",
    "popup_cancel": "btn_popup_cancel.png",
}

SWITCHER_TEMPLATE_THRESHOLDS: dict[str, float] = {
    key: 0.82 for key in SWITCHER_TEMPLATES
}

def _load_float_env(name: str, default: float) -> float:
    """Load a non-negative float from environment, falling back with a warning."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return max(0.0, float(default))
    try:
        return max(0.0, float(raw.strip()))
    except ValueError:
        print(
            f"[SWITCHER] Invalid float for {name}={raw.strip()!r}; using default {default}.",
            flush=True,
        )
        return max(0.0, float(default))


def _load_int_env(name: str, default: int) -> int:
    """Load a non-negative int from environment, falling back with a warning."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return max(0, int(default))
    try:
        return max(0, int(raw.strip()))
    except ValueError:
        print(
            f"[SWITCHER] Invalid int for {name}={raw.strip()!r}; using default {default}.",
            flush=True,
        )
        return max(0, int(default))


# Top-left profile avatar click coordinates (1920x1080); never template-matched
# because each account uses a different avatar portrait.
PROFILE_AVATAR_POS: tuple[int, int] = (117,84)
EMAIL_ABOVE_PASS_OFFSET: int = 118
CAPTCHA_WAIT_SECONDS: float = _load_float_env("CAPTCHA_WAIT_SECONDS", 4.0)
MAX_CAPTCHA_COUNT: int = _load_int_env("MAX_CAPTCHA_COUNT", 3)
LOGIN_WAIT_TIMEOUT: float | None = None
LOGIN_HEARTBEAT_INTERVAL: float = 15.0
SLOW_LOGIN_SCREENSHOT_AFTER: float = 30.0

_standalone_captcha_count: int = 0


def _increment_standalone_captcha_count() -> int:
    """Increment and return fallback counter used when no callback is provided."""
    global _standalone_captcha_count
    _standalone_captcha_count += 1
    return _standalone_captcha_count

_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_DIGITS_RE = re.compile(r"\d+")


@dataclass(frozen=True)
class AccountEntry:
    """Single Viking Rise IGG account credential record."""

    id: str
    email: str
    password: str


def load_accounts(csv_path: str | Path = "accounts.csv") -> list[AccountEntry]:
    """Load and validate ``id,email,password`` rows from ``csv_path``."""
    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(
            f"Accounts CSV not found: {path}. Copy accounts.example.csv to accounts.csv."
        )

    entries: list[AccountEntry] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        filtered_lines = (
            line
            for line in handle
            if line.strip() and not line.lstrip().startswith("#")
        )
        reader = csv.DictReader(filtered_lines)
        if not reader.fieldnames:
            raise ValueError(f"Accounts CSV has no header row: {path}")

        norm_fields = {name.strip().lower(): name for name in reader.fieldnames if name}
        for required in ("id", "email", "password"):
            if required not in norm_fields:
                raise ValueError(
                    f"Accounts CSV missing required column {required!r}: {path}"
                )

        for row_idx, row in enumerate(reader, start=2):
            acc_id = (row.get(norm_fields["id"]) or "").strip()
            email = (row.get(norm_fields["email"]) or "").strip()
            password = (row.get(norm_fields["password"]) or "").strip()
            if not acc_id and not email and not password:
                continue
            if not acc_id.isdigit():
                raise ValueError(
                    f"Invalid non-numeric account ID on row {row_idx}: {acc_id!r}"
                )
            if not email or not password:
                raise ValueError(
                    f"Missing email or password for account ID={acc_id} (row {row_idx})."
                )
            entries.append(AccountEntry(id=acc_id, email=email, password=password))

    if not entries:
        raise ValueError(f"No valid account rows found in {path}")
    return entries


def _tpl_path(key: str) -> Path:
    """Return full path for a template key inside ``templates/switcher/``."""
    return SWITCHER_TEMPLATES_DIR / SWITCHER_TEMPLATES[key]


def _find_switcher_template(
    key: str,
    threshold: float | None = None,
) -> vision.MatchResult:
    """Match a template from ``templates/switcher/`` on the current screen."""
    path = _tpl_path(key)
    if not path.is_file():
        return vision.MatchResult(template_name=path.name, found=False, confidence=0.0)
    thresh = SWITCHER_TEMPLATE_THRESHOLDS[key] if threshold is None else threshold
    return vision.find_template(str(path), threshold=thresh)


def _click_switcher_template(
    key: str,
    *,
    timeout: float = 0.0,
    poll_interval: float = 0.4,
    post_delay: float | tuple[float, float] = (0.6, 1.0),
) -> bool:
    """Wait up to ``timeout`` seconds for ``key`` and click its center."""
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        actions.check_stop()
        actions.wait_if_loading_spinner()
        match = _find_switcher_template(key)
        if match.found and match.center is not None:
            tpl_w = int(match.bbox[2]) if match.bbox is not None else 60
            actions.human_click(
                match.center[0],
                match.center[1],
                target_width=tpl_w,
                post_delay=post_delay,
            )
            return True
        if time.monotonic() >= deadline:
            return False
        actions.interruptible_sleep(poll_interval)


def _save_error_screenshot(reason: str) -> None:
    """Capture a full-screen diagnostic frame to ``logs/switcher_error.png``."""
    try:
        os.makedirs("logs", exist_ok=True)
        frame = vision.capture_full_screen()
        cv2.imwrite("logs/switcher_error.png", frame)
        print(
            f"[SWITCHER] {reason} (saved logs/switcher_error.png).",
            flush=True,
        )
    except Exception as exc:
        print(f"[SWITCHER] {reason} (screenshot failed: {exc}).", flush=True)


@contextlib.contextmanager
def _suspend_spinner_guard() -> Iterator[None]:
    """Temporarily bypass ``actions.wait_if_loading_spinner()`` while switching UI."""
    prev = actions._in_spinner_wait
    actions._in_spinner_wait = True
    try:
        yield
    finally:
        actions._in_spinner_wait = prev


def _set_clipboard_text(text: str) -> None:
    """Place Unicode ``text`` onto the Windows clipboard using Win32 ctypes."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL

    raw = text.encode("utf-16-le") + b"\x00\x00"
    opened = False
    for _ in range(5):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.05)
    if not opened:
        raise RuntimeError("Failed to open Windows clipboard.")

    h_mem: int | None = None
    try:
        user32.EmptyClipboard()
        h_mem = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(raw))
        if not h_mem:
            raise MemoryError("GlobalAlloc failed for clipboard buffer.")
        ptr = kernel32.GlobalLock(h_mem)
        if not ptr:
            raise RuntimeError("GlobalLock failed for clipboard buffer.")
        try:
            ctypes.memmove(ptr, raw, len(raw))
        finally:
            kernel32.GlobalUnlock(h_mem)

        if not user32.SetClipboardData(_CF_UNICODETEXT, h_mem):
            raise RuntimeError("SetClipboardData failed.")
        h_mem = None  # Clipboard owns memory after SetClipboardData succeeds.
    finally:
        if h_mem:
            kernel32.GlobalFree(h_mem)
        user32.CloseClipboard()


def _send_ctrl_combo(key: str) -> None:
    """Send Ctrl+<key> cleanly with guaranteed keyUp cleanup."""
    actions.check_stop()
    pydirectinput.keyDown("ctrl")
    try:
        actions.interruptible_sleep(0.03)
        pydirectinput.press(key)
        actions.interruptible_sleep(0.03)
    finally:
        pydirectinput.keyUp("ctrl")


def _replace_focused_field(text: str, click_x: int, click_y: int) -> None:
    """Click field ``(click_x, click_y)`` cleanly, clear, and paste ``text``."""
    actions.human_click(click_x, click_y, jitter=0, post_delay=0.0)
    actions.interruptible_sleep(0.25)
    _send_ctrl_combo("a")
    actions.interruptible_sleep(0.10)
    actions.press_key("backspace", pre_delay=0.0, post_delay=0.10)
    _set_clipboard_text(text)
    actions.interruptible_sleep(0.10)
    _send_ctrl_combo("v")
    actions.interruptible_sleep(0.20)


def _ocr_screen() -> tuple[list[tuple[Any, str, float]], np.ndarray]:
    """Capture the full screen and return ``([(box, text, score), ...], frame)``."""
    frame = vision.capture_full_screen()
    ocr_engine = vision._get_ocr_engine()
    results, _ = ocr_engine(frame)
    parsed: list[tuple[Any, str, float]] = []
    if results:
        for item in results:
            if len(item) >= 2 and item[1]:
                score = float(item[2]) if len(item) >= 3 else 1.0
                parsed.append((item[0], str(item[1]), score))
    return parsed, frame


def _find_login_with_password_button(
    frame: np.ndarray | None = None,
) -> tuple[int, int] | None:
    """Return center ``(cx, cy)`` of 'Login with Password' button via RapidOCR, else ``None``."""
    target_frame = vision.capture_full_screen() if frame is None else frame
    ocr_engine = vision._get_ocr_engine()
    results, _ = ocr_engine(target_frame)
    if not results:
        return None
    for item in results:
        if len(item) < 2 or not item[0] or not item[1]:
            continue
        norm = " ".join(str(item[1]).lower().split())
        if "login with password" in norm or "log in with password" in norm:
            box = item[0]
            cx = int(round(sum(pt[0] for pt in box) / len(box)))
            cy = int(round(sum(pt[1] for pt in box) / len(box)))
            return (cx, cy)
    return None


def _ensure_password_login_mode(timeout: float | None = 5.0) -> bool:
    """Switch from verification-code login to password login mode if detected."""
    with _suspend_spinner_guard():
        actions.check_stop()
        btn = _find_login_with_password_button()
        if btn is None:
            return True

        cx, cy = btn
        print(
            f"[SWITCHER] Verification-code login screen detected; clicking 'Login with Password' at ({cx}, {cy})...",
            flush=True,
        )
        actions.human_click(cx, cy, jitter=2, post_delay=0.0)
        actions.interruptible_sleep(0.6)

        start_wait = time.monotonic()
        deadline = None if timeout is None else start_wait + max(0.0, timeout)
        next_heartbeat = start_wait + LOGIN_HEARTBEAT_INTERVAL
        while True:
            actions.check_stop()
            eye_visible = (
                _find_switcher_template("eye_closed").found
                or _find_switcher_template("eye_open").found
            )
            if eye_visible and _find_login_with_password_button() is None:
                actions.interruptible_sleep(0.4)
                return True
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                break
            if now >= next_heartbeat:
                elapsed = now - start_wait
                print(
                    f"[SWITCHER] Still waiting for password login form ({elapsed:.0f}s elapsed). Press F8 to stop.",
                    flush=True,
                )
                next_heartbeat = now + LOGIN_HEARTBEAT_INTERVAL
            actions.interruptible_sleep(0.3)

        _save_error_screenshot(
            f"Failed to transition from verification-code login to password login within {timeout:.1f}s"
        )
        return False


def _is_captcha_visible(frame: np.ndarray | None = None) -> bool:
    """Return True if RapidOCR detects an hCaptcha challenge on screen.

    Never clicks, dismisses, or interacts with the challenge.
    """
    target_frame = vision.capture_full_screen() if frame is None else frame
    ocr_engine = vision._get_ocr_engine()
    results, _ = ocr_engine(target_frame)
    if not results:
        return False
    for item in results:
        if len(item) >= 2 and item[1]:
            lowered = str(item[1]).lower()
            if "i am human" in lowered or "hcaptcha" in lowered:
                return True
    return False


def _find_captcha_ocr_line(
    ocr_items: list[tuple[Any, str, float]],
) -> str | None:
    """Return the first OCR line matching hCaptcha markers, or ``None``."""
    for _, text, _ in ocr_items:
        lowered = text.lower()
        if "i am human" in lowered or "hcaptcha" in lowered:
            return text.strip()
    return None


def _handle_captcha_detected(
    target_id: str,
    *,
    frame: np.ndarray | None = None,
    matched_line: str | None = None,
    on_captcha_detected: Callable[[], int] | None = None,
) -> str:
    """Handle one hCaptcha challenge event without solving, clicking, or retrying it.

    Returns ``'cleared'`` (user cleared within ``CAPTCHA_WAIT_SECONDS``),
    ``'captcha_skipped'`` (timed out and backtracked cleanly to a non-captcha screen),
    ``'captcha_blocked'`` (count exceeded ``MAX_CAPTCHA_COUNT``), or
    ``'failed'`` (timed out and could not confirm a clean known screen).
    """
    count = (
        on_captcha_detected()
        if on_captcha_detected is not None
        else _increment_standalone_captcha_count()
    )
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    label = matched_line if matched_line else "hCaptcha"

    try:
        os.makedirs("logs", exist_ok=True)
        capture = vision.capture_full_screen() if frame is None else frame
        cv2.imwrite("logs/switcher_captcha.png", capture)
    except Exception as exc:
        print(
            f"[SWITCHER] Failed to save logs/switcher_captcha.png: {exc}",
            flush=True,
        )

    print(
        f"[SWITCHER] [{timestamp}] Captcha OCR match={label!r} "
        f"(count={count}/{MAX_CAPTCHA_COUNT}, saved logs/switcher_captcha.png).",
        flush=True,
    )

    if count > MAX_CAPTCHA_COUNT:
        print(
            f"[SWITCHER] Bot-checker appeared {count} time(s) "
            f"(exceeds MAX_CAPTCHA_COUNT={MAX_CAPTCHA_COUNT}); halting bot.",
            flush=True,
        )
        return "captcha_blocked"

    try:
        if winsound is not None:
            winsound.Beep(880, 300)
    except Exception:
        pass

    print(
        f"[SWITCHER] Bot-checker ({count}/{MAX_CAPTCHA_COUNT}) detected for ID={target_id}; "
        f"waiting up to {CAPTCHA_WAIT_SECONDS:.1f}s for manual clearance...",
        flush=True,
    )

    start_wait = time.monotonic()
    deadline = start_wait + max(0.0, CAPTCHA_WAIT_SECONDS)
    while time.monotonic() < deadline:
        actions.check_stop()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        actions.interruptible_sleep(min(0.5, remaining))
        actions.check_stop()
        if not _is_captcha_visible():
            elapsed = time.monotonic() - start_wait
            actions.interruptible_sleep(random.uniform(0.6, 0.8))
            print(
                f"[SWITCHER] Bot-checker ({count}/{MAX_CAPTCHA_COUNT}) cleared for "
                f"ID={target_id} after {elapsed:.1f}s; resuming.",
                flush=True,
            )
            return "cleared"

    screen = _backtrack_to_known_screen()
    if screen != "unknown":
        print(
            f"[SWITCHER] Bot-checker ({count}/{MAX_CAPTCHA_COUNT}) not cleared for "
            f"ID={target_id}; backtracked to '{screen}' and skipping account.",
            flush=True,
        )
        return "captcha_skipped"

    print(
        f"[SWITCHER] Bot-checker ({count}/{MAX_CAPTCHA_COUNT}) not cleared for "
        f"ID={target_id} and backtrack could not reach a clean screen; returning 'failed'.",
        flush=True,
    )
    return "failed"


def _ensure_eye_open() -> tuple[int, int] | None:
    """Ensure the password visibility eye toggle is OPEN; return eye center if found."""
    eye_open = _find_switcher_template("eye_open")
    if eye_open.found and eye_open.center is not None:
        return eye_open.center

    eye_closed = _find_switcher_template("eye_closed")
    if eye_closed.found and eye_closed.center is not None:
        tpl_w = int(eye_closed.bbox[2]) if eye_closed.bbox is not None else 36
        actions.human_click(
            eye_closed.center[0],
            eye_closed.center[1],
            target_width=tpl_w,
            post_delay=0.3,
        )
        confirmed = _find_switcher_template("eye_open")
        if confirmed.found and confirmed.center is not None:
            return confirmed.center
        return eye_closed.center
    return None


def _find_eye_center(timeout: float = 3.0) -> tuple[int, int] | None:
    """Locate either ``eye_open`` or ``eye_closed`` without clicking it."""
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        actions.check_stop()
        eye_open = _find_switcher_template("eye_open")
        if eye_open.found and eye_open.center is not None:
            return eye_open.center

        eye_closed = _find_switcher_template("eye_closed")
        if eye_closed.found and eye_closed.center is not None:
            return eye_closed.center

        if time.monotonic() >= deadline:
            return None
        actions.interruptible_sleep(0.3)


def _compute_login_field_coords() -> tuple[tuple[int, int], tuple[int, int], tuple[int, int]] | None:
    """Compute ``((email_x, email_y), (pass_x, pass_y), (login_x, login_y))``.

    Returns ``None`` if either ``btn_login.png`` or ``btn_eye_*`` cannot be
    located so callers never click a blind fallback coordinate.
    """
    login_match = _find_switcher_template("login")
    if not login_match.found or login_match.center is None:
        return None
    lx, ly = login_match.center

    eye_center = _find_eye_center(timeout=3.0)
    if eye_center is None:
        return None

    # Keep x inside the left-center text area (800-900 on 1920x1080), well left
    # of both the email dropdown arrow and password eye icon (~1466).
    field_x = max(800, min(900, eye_center[0] - 616))
    pass_y = eye_center[1]
    email_y = max(40, pass_y - EMAIL_ABOVE_PASS_OFFSET)
    return (field_x, email_y), (field_x, pass_y), (lx, ly)


def _refresh_pass_pos(fallback: tuple[int, int]) -> tuple[int, int]:
    """Re-detect eye icon vertical position to handle shifted password fields."""
    eye_center = _find_eye_center(timeout=1.5)
    if eye_center is None:
        return fallback
    field_x = max(800, min(900, eye_center[0] - 616))
    return (field_x, eye_center[1])


def _detect_known_screen() -> str | None:
    """Return the currently visible known switcher screen key, or ``None``."""
    if _find_switcher_template("use_another_igg").found:
        return "use_another_igg"
    if _find_switcher_template("igg_account").found:
        return "igg_account"
    if _find_switcher_template("login").found:
        return "login"
    return None


def _backtrack_to_known_screen() -> str:
    """Click ``back_arrow`` up to 2 times, verifying no hCaptcha remains."""
    with _suspend_spinner_guard():
        for _ in range(2):
            actions.check_stop()
            if not _click_switcher_template("back_arrow", timeout=1.2, post_delay=0.5):
                break
            actions.interruptible_sleep(0.3)
            if _is_captcha_visible():
                continue
            detected = _detect_known_screen()
            if detected in ("use_another_igg", "igg_account"):
                return detected

        if _is_captcha_visible():
            return "unknown"
        detected = _detect_known_screen()
        return detected if detected is not None else "unknown"


def _exit_webview_on_error() -> None:
    """Close IGG login / selection webview cleanly via back_arrow (up to 2x) or Esc."""
    if _click_switcher_template("back_arrow", timeout=1.5, post_delay=0.5):
        # Step back once more if the webview stayed open on the account list.
        _click_switcher_template("back_arrow", timeout=0.6, post_delay=0.5)
    else:
        actions.press_key("esc", post_delay=0.5)


def _step_open_igg_webview(*, already_on_switch_screen: bool) -> bool:
    """Step A: Navigate Profile -> Settings -> Account -> Switch Account -> IGG Account."""
    if already_on_switch_screen:
        return True

    actions.focus_game_window()
    actions.wait_if_loading_spinner()
    actions.human_click(
        PROFILE_AVATAR_POS[0],
        PROFILE_AVATAR_POS[1],
        post_delay=(0.8, 1.2),
    )

    for key in ("settings", "account", "switch_account", "igg_account"):
        if not _click_switcher_template(key, timeout=8.0, post_delay=(0.6, 1.0)):
            _save_error_screenshot(f"Step A failed waiting for switcher template '{key}'")
            actions.press_key("esc", post_delay=0.4)
            actions.press_key("esc", post_delay=0.4)
            return False
    return True


def _step_wait_login_form(
    timeout: float | None = LOGIN_WAIT_TIMEOUT,
    *,
    already_on_switch_screen: bool = False,
) -> bool:
    """Step B: Wait for IGG webview login form, clicking ``use_another_igg`` if shown."""
    start_wait = time.monotonic()
    deadline = None if timeout is None else start_wait + timeout
    next_heartbeat = start_wait + LOGIN_HEARTBEAT_INTERVAL
    saw_use_another = False
    use_another_clicks = 0
    last_use_another_at = float("-inf")
    igg_account_clicks = 0
    last_igg_account_at = float("-inf")
    next_ocr_check = 0.0
    while deadline is None or time.monotonic() < deadline:
        actions.check_stop()
        actions.wait_if_loading_spinner()

        if (
            _find_switcher_template("login").found
            or _find_switcher_template("eye_closed").found
            or _find_switcher_template("eye_open").found
        ):
            if _find_login_with_password_button() is not None:
                if not _ensure_password_login_mode(timeout=LOGIN_WAIT_TIMEOUT):
                    return False
                if not (
                    _find_switcher_template("eye_closed").found
                    or _find_switcher_template("eye_open").found
                ):
                    _save_error_screenshot(
                        "Step B did not find password eye icon after switching to password login"
                    )
                    return False
                print(
                    f"[SWITCHER] Step B: switched from verification-code screen to password login form "
                    f"(already_on_switch_screen={already_on_switch_screen}).",
                    flush=True,
                )
            elif saw_use_another:
                print(
                    f"[SWITCHER] Step B: login form ready after clicking 'Use another IGG Account' "
                    f"(already_on_switch_screen={already_on_switch_screen}).",
                    flush=True,
                )
            else:
                print(
                    f"[SWITCHER] Step B: went straight to login form without seeing 'Use another IGG Account' "
                    f"(already_on_switch_screen={already_on_switch_screen}).",
                    flush=True,
                )
            if already_on_switch_screen:
                actions.interruptible_sleep(0.6)
            return True

        now = time.monotonic()
        if (
            use_another_clicks < 3
            and (now - last_use_another_at) >= 5.0
            and _click_switcher_template("use_another_igg", timeout=0.0, post_delay=(0.6, 1.0))
        ):
            use_another_clicks += 1
            last_use_another_at = time.monotonic()
            saw_use_another = True
            print(
                "[SWITCHER] Step B: saw and clicked 'Use another IGG Account'; waiting for login form...",
                flush=True,
            )
            if deadline is not None:
                deadline = max(deadline, time.monotonic() + 12.0)
            continue

        now = time.monotonic()
        if (
            igg_account_clicks < 3
            and (now - last_igg_account_at) >= 5.0
            and _click_switcher_template("igg_account", timeout=0.0, post_delay=(0.6, 1.0))
        ):
            igg_account_clicks += 1
            last_igg_account_at = time.monotonic()
            print(
                "[SWITCHER] Step B: saw and clicked 'IGG Account'; waiting for webview...",
                flush=True,
            )
            if deadline is not None:
                deadline = max(deadline, time.monotonic() + 12.0)
            continue

        now = time.monotonic()
        if now >= next_ocr_check:
            next_ocr_check = now + 0.9
            if _find_login_with_password_button() is not None:
                if not _ensure_password_login_mode(timeout=LOGIN_WAIT_TIMEOUT):
                    return False
                if not (
                    _find_switcher_template("eye_closed").found
                    or _find_switcher_template("eye_open").found
                ):
                    _save_error_screenshot(
                        "Step B did not find password eye icon after switching to password login"
                    )
                    return False
                print(
                    f"[SWITCHER] Step B: switched from verification-code screen to password login form "
                    f"(already_on_switch_screen={already_on_switch_screen}).",
                    flush=True,
                )
                if already_on_switch_screen:
                    actions.interruptible_sleep(0.6)
                return True

        now = time.monotonic()
        if now >= next_heartbeat:
            elapsed = now - start_wait
            print(
                f"[SWITCHER] Step B: still waiting for login form ({elapsed:.0f}s elapsed). Press F8 to stop.",
                flush=True,
            )
            next_heartbeat = now + LOGIN_HEARTBEAT_INTERVAL

        actions.interruptible_sleep(0.5)

    _save_error_screenshot("Step B timed out waiting for IGG login form")
    _exit_webview_on_error()
    return False


def _step_submit_credentials(
    target: AccountEntry,
    *,
    on_captcha_detected: Callable[[], int] | None = None,
) -> str:
    """Step C: Paste credentials, handle up to 2 attempts per field, return ``'continue'`` or error."""
    if not _ensure_password_login_mode(timeout=LOGIN_WAIT_TIMEOUT):
        return "failed"

    coords = _compute_login_field_coords()
    if coords is None:
        _save_error_screenshot("Step C could not locate btn_login.png or btn_eye_*")
        _exit_webview_on_error()
        return "failed"

    email_pos, pass_pos, login_pos = coords
    cached_email_pos = email_pos
    print(
        f"[SWITCHER] Step C field coords for ID={target.id}: "
        f"email={cached_email_pos}, pass={pass_pos} (password=***).",
        flush=True,
    )
    _replace_focused_field(target.email, cached_email_pos[0], cached_email_pos[1])

    _ensure_eye_open()
    print(
        f"[SWITCHER] Entering password (***) at {pass_pos} for ID={target.id}...",
        flush=True,
    )
    _replace_focused_field(target.password, pass_pos[0], pass_pos[1])

    email_attempts = 1
    password_attempts = 1

    while True:
        actions.check_stop()
        if not _click_switcher_template("login", timeout=1.0, post_delay=0.3):
            actions.human_click(login_pos[0], login_pos[1], post_delay=0.3)

        wait_started = time.monotonic()
        poll_deadline = (
            None
            if LOGIN_WAIT_TIMEOUT is None
            else wait_started + LOGIN_WAIT_TIMEOUT
        )
        next_heartbeat = wait_started + LOGIN_HEARTBEAT_INTERVAL
        saved_slow_png = False
        retry_cycle = False

        while poll_deadline is None or time.monotonic() < poll_deadline:
            actions.check_stop()
            actions.wait_if_loading_spinner()

            if _click_switcher_template("continue", timeout=0.0, post_delay=(1.0, 1.5)):
                return "continue"

            ocr_items, frame = _ocr_screen()
            combined_text = " ".join(text for _, text, _ in ocr_items).lower()

            if _is_captcha_visible(frame):
                outcome = _handle_captcha_detected(
                    target.id,
                    frame=frame,
                    matched_line=_find_captcha_ocr_line(ocr_items),
                    on_captcha_detected=on_captcha_detected,
                )
                if outcome == "cleared":
                    wait_started = time.monotonic()
                    saved_slow_png = False
                    next_heartbeat = wait_started + LOGIN_HEARTBEAT_INTERVAL
                    if poll_deadline is not None and LOGIN_WAIT_TIMEOUT is not None:
                        poll_deadline = wait_started + LOGIN_WAIT_TIMEOUT
                    continue
                return outcome

            if "select igg id" in combined_text or "create new igg id" in combined_text:
                print(
                    f"[SWITCHER] Detected 'Select IGG ID' screen for ID={target.id}; transitioning to Step D.",
                    flush=True,
                )
                return "continue"

            cancel_match = _find_switcher_template("popup_cancel")

            if "not registered" in combined_text or cancel_match.found:
                # NEVER click Confirm on "not registered"; always click popup_cancel
                # and return bad_email immediately on attempt 1.
                _click_switcher_template("popup_cancel", timeout=1.5, post_delay=0.4)
                print(
                    f"[SWITCHER] Unregistered email popup for ID={target.id}; "
                    "backtracking and returning 'bad_email' immediately.",
                    flush=True,
                )
                _backtrack_to_known_screen()
                return "bad_email"

            if "enter valid email" in combined_text or "valid email address" in combined_text:
                if email_attempts < 2:
                    email_attempts += 1
                    print(
                        f"[SWITCHER] Inline invalid email error for ID={target.id}; "
                        f"retrying cached email coords {cached_email_pos} (attempt {email_attempts}/2)...",
                        flush=True,
                    )
                    _replace_focused_field(
                        target.email, cached_email_pos[0], cached_email_pos[1]
                    )
                    pass_pos = _refresh_pass_pos(pass_pos)
                    _ensure_eye_open()
                    print(
                        f"[SWITCHER] Re-entering password (***) at {pass_pos} for ID={target.id}...",
                        flush=True,
                    )
                    _replace_focused_field(target.password, pass_pos[0], pass_pos[1])
                    retry_cycle = True
                    break
                _backtrack_to_known_screen()
                return "bad_email"

            if "password error" in combined_text:
                if password_attempts < 2:
                    password_attempts += 1
                    pass_pos = _refresh_pass_pos(pass_pos)
                    print(
                        f"[SWITCHER] Password error for ID={target.id}; "
                        f"retrying password paste (***) at {pass_pos} (attempt {password_attempts}/2)...",
                        flush=True,
                    )
                    _ensure_eye_open()
                    _replace_focused_field(target.password, pass_pos[0], pass_pos[1])
                    retry_cycle = True
                    break
                _backtrack_to_known_screen()
                return "bad_password"

            if LOGIN_WAIT_TIMEOUT is None:
                now = time.monotonic()
                if (
                    not saved_slow_png
                    and (now - wait_started) >= SLOW_LOGIN_SCREENSHOT_AFTER
                ):
                    try:
                        os.makedirs("logs", exist_ok=True)
                        cv2.imwrite("logs/switcher_slow_login.png", frame)
                        print(
                            f"[SWITCHER] Step C: slow login response for ID={target.id} "
                            f"({now - wait_started:.0f}s elapsed); saved logs/switcher_slow_login.png.",
                            flush=True,
                        )
                    except Exception as exc:
                        print(
                            f"[SWITCHER] Step C: failed to save logs/switcher_slow_login.png: {exc}",
                            flush=True,
                        )
                    saved_slow_png = True
                if now >= next_heartbeat:
                    elapsed = now - wait_started
                    print(
                        f"[SWITCHER] Step C: still waiting for login response for ID={target.id} "
                        f"({elapsed:.0f}s elapsed). Press F8 to stop.",
                        flush=True,
                    )
                    next_heartbeat = now + LOGIN_HEARTBEAT_INTERVAL

            actions.interruptible_sleep(0.5)

        if not retry_cycle:
            _save_error_screenshot(
                f"Step C login timed out after submit for ID={target.id}"
            )
            if _find_switcher_template("login").found:
                screen = _backtrack_to_known_screen()
                if screen == "unknown":
                    print(
                        f"[SWITCHER] Step C timeout backtrack hit unknown screen for ID={target.id}; returning 'failed'.",
                        flush=True,
                    )
                    return "failed"
                print(
                    f"[SWITCHER] Step C timeout on visible login form for ID={target.id}; "
                    f"backtracked to '{screen}', returning 'login_timeout'.",
                    flush=True,
                )
                return "login_timeout"
            _exit_webview_on_error()
            return "failed"


def _wheel_scroll_down(
    frame_shape: tuple[int, ...],
    notches: int = 5,
    click_to_focus: bool = False,
) -> None:
    """Scroll the IGG ID webview down via mouse wheel in its empty right margin."""
    frame_h, frame_w = frame_shape[:2]
    x = int(frame_w * 0.88)
    y = int(frame_h * 0.50)

    user32 = ctypes.windll.user32
    user32.SetCursorPos(x, y)

    if click_to_focus:
        user32.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
        actions.interruptible_sleep(0.03)
        user32.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP
        actions.interruptible_sleep(0.15)

    wheel_delta = ctypes.c_uint32(-120).value
    for _ in range(max(0, notches)):
        actions.check_stop()
        user32.mouse_event(0x0800, 0, 0, wheel_delta, 0)  # MOUSEEVENTF_WHEEL
        actions.interruptible_sleep(0.04)


def _crop_card_viewport_gray(frame: np.ndarray) -> np.ndarray:
    """Return grayscale crop of the Select IGG ID card viewport."""
    frame_h, frame_w = frame.shape[:2]
    crop = frame[
        int(frame_h * 0.15) : int(frame_h * 0.96),
        int(frame_w * 0.18) : int(frame_w * 0.82),
    ]
    return cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)


def _matches_igg_id(text: str, target_id: str) -> bool:
    """Return True if OCR line ``text`` matches ``target_id`` cleanly."""
    lowered = text.lower()
    if "create" in lowered or "new igg" in lowered:
        return False

    match = re.search(
        r"(?:igg\s*)?id\s*[:：]?\s*(\d(?:[\d ]*\d)?)",
        text,
        flags=re.IGNORECASE,
    )
    if match:
        id_segment = re.split(r"\s{2,}", match.group(1))[0]
        return re.sub(r"\D", "", id_segment) == target_id

    cleaned = text.strip().lstrip(":： ")
    if re.fullmatch(r"\d[\d\s]*", cleaned):
        return re.sub(r"\D", "", cleaned) == target_id

    return False


def _step_select_igg_id(
    target_id: str,
    max_scrolls: int = 12,
    *,
    on_captcha_detected: Callable[[], int] | None = None,
) -> str:
    """Step D: Scan 'Select IGG ID' rows via RapidOCR and click exact ``target_id``."""
    wait_deadline = time.monotonic() + 12.0
    while time.monotonic() < wait_deadline:
        actions.check_stop()
        actions.wait_if_loading_spinner()
        ocr_items, frame = _ocr_screen()
        if _is_captcha_visible(frame):
            outcome = _handle_captcha_detected(
                target_id,
                frame=frame,
                matched_line=_find_captcha_ocr_line(ocr_items),
                on_captcha_detected=on_captcha_detected,
            )
            if outcome != "cleared":
                return outcome
            wait_deadline = max(wait_deadline, time.monotonic() + 8.0)
            continue
        joined = " ".join(text for _, text, _ in ocr_items).lower()
        if "select igg" in joined or any(
            _matches_igg_id(text, target_id) for _, text, _ in ocr_items
        ):
            break
        actions.interruptible_sleep(0.5)

    # Settle wait after Select IGG ID loads so layout and any delayed captcha render.
    actions.interruptible_sleep(random.uniform(0.6, 0.8))

    for scroll_idx in range(max_scrolls):
        actions.check_stop()
        actions.wait_if_loading_spinner()
        ocr_items, frame = _ocr_screen()
        if _is_captcha_visible(frame):
            outcome = _handle_captcha_detected(
                target_id,
                frame=frame,
                matched_line=_find_captcha_ocr_line(ocr_items),
                on_captcha_detected=on_captcha_detected,
            )
            if outcome != "cleared":
                return outcome
            ocr_items, frame = _ocr_screen()

        frame_h, frame_w = frame.shape[:2]
        matched_pos: tuple[int, int] | None = None
        for box, text, _ in ocr_items:
            if not box:
                continue
            cx = int(round(sum(pt[0] for pt in box) / len(box)))
            cy = int(round(sum(pt[1] for pt in box) / len(box)))
            if not (0.18 * frame_w <= cx <= 0.82 * frame_w and cy > 0.13 * frame_h):
                continue
            if _matches_igg_id(text, target_id):
                matched_pos = (cx, cy)
                break

        if matched_pos is not None:
            if _is_captcha_visible():
                outcome = _handle_captcha_detected(
                    target_id,
                    on_captcha_detected=on_captcha_detected,
                )
                if outcome != "cleared":
                    return outcome
                continue
            cx, cy = matched_pos
            print(
                f"[SWITCHER] Matched IGG ID {target_id} at ({cx}, {cy}); selecting...",
                flush=True,
            )
            actions.human_click(cx, cy, post_delay=(0.8, 1.2))
            return "selected"

        before_gray = _crop_card_viewport_gray(frame)
        print(
            f"[SWITCHER] Step D: ID={target_id} not visible; "
            f"wheel-scrolling down (scroll {scroll_idx + 1}/{max_scrolls})...",
            flush=True,
        )
        _wheel_scroll_down(frame.shape, notches=5)
        actions.interruptible_sleep(0.65)

        after_frame = vision.capture_full_screen()
        after_gray = _crop_card_viewport_gray(after_frame)
        diff = float(np.mean(cv2.absdiff(before_gray, after_gray)))

        if diff < 1.0:
            _wheel_scroll_down(frame.shape, notches=5, click_to_focus=True)
            actions.interruptible_sleep(0.65)
            retry_frame = vision.capture_full_screen()
            retry_gray = _crop_card_viewport_gray(retry_frame)
            retry_diff = float(np.mean(cv2.absdiff(before_gray, retry_gray)))
            if retry_diff < 1.0:
                _save_error_screenshot(
                    f"Step D: reached end of Select IGG ID list; ID={target_id} not found."
                )
                _backtrack_to_known_screen()
                return "id_not_found"

    _save_error_screenshot(
        f"Step D: reached end of Select IGG ID list; ID={target_id} not found."
    )
    _backtrack_to_known_screen()
    return "id_not_found"


def _step_confirm_switch(target_id: str) -> str:
    """Step E: Handle final HELP modal ('already logged in' vs 'Play using IGG ID')."""
    with _suspend_spinner_guard():
        start_wait = time.monotonic()
        deadline = (
            None
            if LOGIN_WAIT_TIMEOUT is None
            else start_wait + LOGIN_WAIT_TIMEOUT
        )
        next_heartbeat = start_wait + LOGIN_HEARTBEAT_INTERVAL
        confirm_match: vision.MatchResult | None = None
        while deadline is None or time.monotonic() < deadline:
            actions.check_stop()
            actions.wait_if_loading_spinner()
            match = _find_switcher_template("confirm_blue")
            if match.found and match.center is not None:
                confirm_match = match
                break
            now = time.monotonic()
            if now >= next_heartbeat:
                elapsed = now - start_wait
                print(
                    f"[SWITCHER] Step E: still waiting for Confirm button ({elapsed:.0f}s elapsed). Press F8 to stop.",
                    flush=True,
                )
                next_heartbeat = now + LOGIN_HEARTBEAT_INTERVAL
            actions.interruptible_sleep(0.4)

        if confirm_match is None or confirm_match.center is None:
            _save_error_screenshot(
                f"Step E timed out waiting for confirm_blue on ID={target_id}"
            )
            return "failed"

        ocr_items, _ = _ocr_screen()
        modal_text = " ".join(text for _, text, _ in ocr_items).lower()
        tpl_w = int(confirm_match.bbox[2]) if confirm_match.bbox is not None else 200

        if "already logged in" in modal_text:
            print(
                f"[SWITCHER] ID={target_id} is already logged in; confirming back to Switch screen.",
                flush=True,
            )
            actions.human_click(
                confirm_match.center[0],
                confirm_match.center[1],
                target_width=tpl_w,
                post_delay=(0.8, 1.2),
            )
            return "already_logged_in"

        print(
            f"[SWITCHER] Confirming switch to IGG ID={target_id}; waiting for client reload...",
            flush=True,
        )
        actions.human_click(
            confirm_match.center[0],
            confirm_match.center[1],
            target_width=tpl_w,
            post_delay=0.0,
        )

    actions.interruptible_sleep(3.0)
    loaded = actions.wait_for_in_game_ui(
        timeout=LOGIN_WAIT_TIMEOUT,
        poll_interval=1.5,
        esc_fallback_interval=10.0,
    )
    actions.check_stop()
    if not loaded:
        return "failed"
    actions.focus_game_window()
    actions.dismiss_ads()
    return "switched"


def switch_to_account(
    target: AccountEntry,
    *,
    already_on_switch_screen: bool = False,
    on_captcha_detected: Callable[[], int] | None = None,
) -> str:
    """Execute Steps A-E to switch to ``target``.

    Returns one of: ``'switched'``, ``'already_logged_in'``, ``'bad_email'``,
    ``'bad_password'``, ``'id_not_found'``, ``'login_timeout'``,
    ``'captcha_skipped'``, ``'captcha_blocked'``, or ``'failed'``.
    """
    actions.check_stop()
    with _suspend_spinner_guard():
        if _find_switcher_template("login").found:
            print(
                "[SWITCHER] Auto-detected active login form; jumping straight to Step C.",
                flush=True,
            )
        elif _find_switcher_template("use_another_igg").found:
            print(
                "[SWITCHER] Auto-detected 'Use another IGG Account'; jumping straight to Step B.",
                flush=True,
            )
            if not _step_wait_login_form(
                timeout=LOGIN_WAIT_TIMEOUT,
                already_on_switch_screen=True,
            ):
                return "failed"
        elif _find_switcher_template("igg_account").found:
            print(
                "[SWITCHER] Auto-detected 'IGG Account' on SWITCH ACCOUNT screen; clicking and running Step B.",
                flush=True,
            )
            _click_switcher_template("igg_account", timeout=1.5, post_delay=(0.6, 1.0))
            if not _step_wait_login_form(
                timeout=LOGIN_WAIT_TIMEOUT,
                already_on_switch_screen=True,
            ):
                return "failed"
        elif _find_login_with_password_button() is not None:
            print(
                "[SWITCHER] Auto-detected verification-code login screen; switching to password login and jumping to Step C.",
                flush=True,
            )
            if not _ensure_password_login_mode(timeout=LOGIN_WAIT_TIMEOUT):
                return "failed"
        else:
            if not _step_open_igg_webview(already_on_switch_screen=already_on_switch_screen):
                return "failed"

            if not _step_wait_login_form(
                timeout=LOGIN_WAIT_TIMEOUT,
                already_on_switch_screen=already_on_switch_screen,
            ):
                return "failed"

        cred_status = _step_submit_credentials(
            target,
            on_captcha_detected=on_captcha_detected,
        )
        if cred_status != "continue":
            return cred_status

        id_status = _step_select_igg_id(
            target.id,
            on_captcha_detected=on_captcha_detected,
        )
        if id_status != "selected":
            return id_status

    return _step_confirm_switch(target.id)
