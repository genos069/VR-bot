"""Humanized DirectInput automation, launcher/ad helpers, and F8 kill-switch."""

from __future__ import annotations

import csv
import ctypes
from ctypes import wintypes
import io
import math
import os
from pathlib import Path
import random
import subprocess
import threading
import time

import cv2
import keyboard
import pydirectinput

import config
import trajectory
import vision

pydirectinput.FAILSAFE = True
pydirectinput.PAUSE = 0.01

SW_RESTORE = 9


class KillSwitchError(Exception):
    """Raised when the emergency F8 kill-switch stops bot execution."""


stop_event = threading.Event()
_kill_switch_hook: object | None = None


def trigger_kill_switch() -> None:
    """Set ``stop_event`` to halt the bot immediately."""
    if not stop_event.is_set():
        stop_event.set()
        print(f"\n[KILL-SWITCH] '{config.KILL_SWITCH_KEY.upper()}' pressed — stopping bot.")


def register_kill_switch(key: str = config.KILL_SWITCH_KEY) -> None:
    """Register the global emergency kill-switch hotkey."""
    global _kill_switch_hook
    if _kill_switch_hook is None:
        _kill_switch_hook = keyboard.add_hotkey(key, trigger_kill_switch)


def unregister_kill_switch() -> None:
    """Remove the global kill-switch hotkey if registered."""
    global _kill_switch_hook
    if _kill_switch_hook is not None:
        try:
            keyboard.remove_hotkey(_kill_switch_hook)
        except KeyError:
            pass
        _kill_switch_hook = None


def reset_kill_switch() -> None:
    """Clear ``stop_event`` and retry counters so a new run can start."""
    global _network_retry_count
    stop_event.clear()
    _network_retry_count = 0


def is_stopped() -> bool:
    """Return True if ``stop_event`` is currently set."""
    return stop_event.is_set()


def check_stop() -> None:
    """Raise ``KillSwitchError`` immediately if ``stop_event`` is set."""
    if stop_event.is_set():
        raise KillSwitchError("Emergency kill-switch triggered.")


def _resolve_duration(seconds: float | tuple[float, float]) -> float:
    """Convert a fixed float or ``(min, max)`` range into a concrete delay."""
    if isinstance(seconds, tuple):
        low, high = seconds
        return random.uniform(min(low, high), max(low, high))
    return float(seconds)


def interruptible_sleep(seconds: float | tuple[float, float]) -> None:
    """Sleep for ``seconds`` (or a random range), aborting immediately on F8."""
    check_stop()
    total = max(0.0, _resolve_duration(seconds))
    deadline = time.monotonic() + total
    while True:
        check_stop()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.05, remaining))


def jitter_coords(
    x: int,
    y: int,
    jitter: int = config.CLICK_JITTER_PX,
) -> tuple[int, int]:
    """Apply ``±jitter`` px random offset, clamped away from screen edges."""
    if jitter > 0:
        x += random.randint(-jitter, jitter)
        y += random.randint(-jitter, jitter)

    clamped_x = max(1, min(config.SCREEN_WIDTH - 2, int(x)))
    clamped_y = max(1, min(config.SCREEN_HEIGHT - 2, int(y)))
    return clamped_x, clamped_y


def human_move(target_x: int, target_y: int, target_width: int = 60) -> None:
    """Move cursor smoothly to ``(target_x, target_y)`` along a human trajectory."""
    vision.enable_dpi_awareness()
    check_stop()
    start_x, start_y = pydirectinput.position()
    waypoints = trajectory.generate_human_trajectory(
        trajectory.Point2D(start_x, start_y),
        trajectory.Point2D(target_x, target_y),
        target_width=float(target_width),
    )
    speed_scale = config.MOUSE_SPEED_SCALE
    prev_pause = pydirectinput.PAUSE
    pydirectinput.PAUSE = 0
    try:
        start_perf = time.perf_counter()
        for point in waypoints:
            check_stop()
            target_perf = start_perf + (point.t * speed_scale)
            while True:
                check_stop()
                remaining = target_perf - time.perf_counter()
                if remaining <= 0:
                    break
                if remaining > 0.002:
                    time.sleep(min(0.001, remaining - 0.001))
            pydirectinput.moveTo(int(round(point.x)), int(round(point.y)))
    finally:
        pydirectinput.PAUSE = prev_pause


def human_click(
    x: int,
    y: int,
    jitter: int = config.CLICK_JITTER_PX,
    target_width: int = 60,
    *,
    pre_delay: float | tuple[float, float] | None = None,
    post_delay: float | tuple[float, float] = (0.15, 0.35),
    button: str = "left",
    clicks: int = 1,
    interval: float = 0.0,
) -> tuple[int, int]:
    """Move to jittered coordinates with humanized delays and click via DirectInput."""
    vision.enable_dpi_awareness()
    check_stop()
    wait_if_loading_spinner()
    check_stop()
    target_x, target_y = jitter_coords(x, y, jitter=jitter)

    wait_before = (
        (config.ACTION_DELAY_MIN, config.ACTION_DELAY_MAX)
        if pre_delay is None
        else pre_delay
    )
    interruptible_sleep(wait_before)

    if config.HUMAN_MOUSE_ENABLED:
        human_move(target_x, target_y, target_width=target_width)
    else:
        move_duration = _resolve_duration(config.MOUSE_MOVE_DURATION)
        pydirectinput.moveTo(target_x, target_y, duration=move_duration)

    for idx in range(max(1, clicks)):
        check_stop()
        pydirectinput.mouseDown(x=target_x, y=target_y, button=button)
        try:
            interruptible_sleep((0.035, 0.085))
        finally:
            # Always release button even if F8 interrupts mid-click.
            pydirectinput.mouseUp(x=target_x, y=target_y, button=button)
        if idx < clicks - 1 and interval > 0:
            interruptible_sleep(interval)

    interruptible_sleep(post_delay)
    return target_x, target_y


def click_center(
    jitter: int = config.CLICK_JITTER_PX,
    *,
    pre_delay: float | tuple[float, float] | None = None,
    post_delay: float | tuple[float, float] = (0.15, 0.35),
) -> tuple[int, int]:
    """Click the center of the screen (used after map search pans to a node)."""
    return human_click(
        config.SCREEN_CENTER_X,
        config.SCREEN_CENTER_Y,
        jitter=jitter,
        pre_delay=pre_delay,
        post_delay=post_delay,
    )


def _resolve_template_name(template_key: str) -> str:
    """Resolve a ``config.TEMPLATES`` key or direct filename to a template path."""
    return config.TEMPLATES.get(template_key, template_key)


def click_template(
    template_key: str,
    region: dict[str, int] | None = None,
    retries: int = 2,
    *,
    threshold: float | None = None,
    jitter: int = config.CLICK_JITTER_PX,
    retry_delay: float | tuple[float, float] = (0.25, 0.45),
    pre_delay: float | tuple[float, float] | None = None,
    post_delay: float | tuple[float, float] = (0.15, 0.35),
) -> bool:
    """Locate ``template_key`` using ``vision`` and click its center if found."""
    template_name = _resolve_template_name(template_key)
    total_attempts = max(1, retries + 1)

    for attempt in range(total_attempts):
        check_stop()
        match = vision.find_template(
            template_name=template_name,
            region=region,
            threshold=threshold,
        )
        if match.found and match.center is not None:
            tpl_width = (
                match.bbox[2]
                if match.bbox is not None
                else int(vision.load_template(template_name).shape[1])
            )
            human_click(
                match.center[0],
                match.center[1],
                jitter=jitter,
                target_width=tpl_width,
                pre_delay=pre_delay,
                post_delay=post_delay,
            )
            return True

        if attempt < total_attempts - 1:
            interruptible_sleep(retry_delay)

    return False


def press_key(
    key: str,
    *,
    pre_delay: float | tuple[float, float] | None = None,
    hold_duration: float | tuple[float, float] = (0.04, 0.09),
    post_delay: float | tuple[float, float] = config.KEY_PRESS_DELAY,
) -> None:
    """Wait randomized action delay, then press and release ``key`` via DirectInput."""
    check_stop()
    wait_if_loading_spinner()
    check_stop()
    wait_before = (
        (config.ACTION_DELAY_MIN, config.ACTION_DELAY_MAX)
        if pre_delay is None
        else pre_delay
    )
    interruptible_sleep(wait_before)

    check_stop()
    pydirectinput.keyDown(key)
    try:
        interruptible_sleep(hold_duration)
    finally:
        # Always release the key even if F8 interrupts mid-press.
        pydirectinput.keyUp(key)
    interruptible_sleep(post_delay)


def toggle_map(
    post_delay: float | tuple[float, float] = config.MAP_TRANSITION_DELAY,
) -> None:
    """Toggle between City view and World Map using Spacebar."""
    press_key("space", post_delay=post_delay)


def open_search(
    post_delay: float | tuple[float, float] = config.KEY_PRESS_DELAY,
) -> None:
    """Open the World Map resource search panel using the 'S' hotkey."""
    press_key("s", post_delay=post_delay)


def press_escape(
    post_delay: float | tuple[float, float] = config.KEY_PRESS_DELAY,
) -> None:
    """Dismiss an active menu, popup, or selection using Escape."""
    press_key("esc", post_delay=post_delay)


def click_level_plus(
    clicks: int = config.LEVEL_PLUS_CLICKS,
    *,
    recheck_each: bool = True,
) -> int:
    """Click ``btn_level_plus.png`` up to ``clicks`` times to reach Level 10."""
    plus_tpl = _resolve_template_name("level_plus")
    performed = 0
    cached_center: tuple[int, int] | None = None

    for _ in range(max(0, clicks)):
        check_stop()
        if recheck_each or cached_center is None:
            match = vision.find_template(plus_tpl)
            if not match.found or match.center is None:
                break
            cached_center = match.center

        human_click(
            cached_center[0],
            cached_center[1],
            pre_delay=(0.03, 0.07),
            post_delay=config.LEVEL_PLUS_CLICK_INTERVAL,
        )
        performed += 1

    return performed


def _find_window_hwnd(
    title_substring: str,
    exclude_substring: str | None = None,
) -> int | None:
    """Return the first visible top-level window HWND matching ``title_substring``."""
    user32 = ctypes.windll.user32
    needle = title_substring.lower()
    excluded = exclude_substring.lower() if exclude_substring else None
    matched_hwnd: list[int] = []
    enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title_lower = buf.value.lower()
        if needle in title_lower and (excluded is None or excluded not in title_lower):
            matched_hwnd.append(hwnd)
            return False
        return True

    user32.EnumWindows(enum_proc_type(_callback), 0)
    return matched_hwnd[0] if matched_hwnd else None


def focus_game_window(
    title_substring: str = config.GAME_WINDOW_TITLE,
    exclude_substring: str | None = "launcher",
) -> bool:
    """Restore (if minimized) and bring the game window to the foreground."""
    hwnd = _find_window_hwnd(title_substring, exclude_substring=exclude_substring)
    if hwnd is None:
        return False

    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    return bool(user32.SetForegroundWindow(hwnd))


def is_process_running(
    process_names: tuple[str, ...] = config.GAME_PROCESS_NAMES,
) -> bool:
    """Return True if any process in ``process_names`` is active on Windows."""
    targets = {name.lower() for name in process_names}
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(
        ["tasklist", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        check=False,
        creationflags=creation_flags,
    )
    if result.returncode != 0:
        return False

    reader = csv.reader(io.StringIO(result.stdout))
    for row in reader:
        if row and row[0].strip().lower() in targets:
            return True
    return False


def is_game_running() -> bool:
    """Return True if the Viking Rise game client window or process is active."""
    return (
        _find_window_hwnd(config.GAME_WINDOW_TITLE, exclude_substring="launcher") is not None
        or is_process_running(config.GAME_CLIENT_PROCESS_NAMES)
    )


LAUNCH_BUTTON_MIN_SATURATION = 80.0


def _crop_mean_saturation(
    frame: object,
    bbox: tuple[int, int, int, int],
    origin_x: int,
    origin_y: int,
) -> float:
    """Return the mean HSV saturation (0-255) inside ``bbox`` of a BGR frame."""
    bx, by, bw, bh = bbox
    x1 = max(0, bx - origin_x)
    y1 = max(0, by - origin_y)
    crop = frame[y1 : y1 + bh, x1 : x1 + bw]
    if crop.size == 0:
        return 0.0
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    return float(hsv[:, :, 1].mean())


IN_GAME_UI_KEYS = ("ok_button", "world_map", "search_icon")
MAIN_HUD_KEYS = ("search_icon", "world_map")


def _any_template_paths_visible(paths: list[Path]) -> bool:
    """Capture one screenshot and return True if any template in ``paths`` matches."""
    existing = [path for path in paths if path.is_file()]
    if not existing:
        return False

    frame, origin_x, origin_y = vision.capture_screen()
    for path in existing:
        tpl_img = vision.load_template(path)
        match = vision.match_template(
            screenshot=frame,
            template=tpl_img,
            threshold=vision.get_threshold(path.name),
            origin_x=origin_x,
            origin_y=origin_y,
            template_name=path.name,
        )
        if match.found:
            return True
    return False


def is_in_game_ui_visible() -> bool:
    """Return True if any known in-game UI element or modal is visible."""
    paths = [
        vision.resolve_template_path(_resolve_template_name(key))
        for key in IN_GAME_UI_KEYS
    ]
    paths.extend(sorted(config.TEMPLATES_DIR.glob("btn_close_ad*.png")))
    return _any_template_paths_visible(paths)


def is_main_hud_clear() -> bool:
    """Return True if the main HUD is unobstructed (search icon or world map visible)."""
    paths = [
        vision.resolve_template_path(_resolve_template_name(key))
        for key in MAIN_HUD_KEYS
    ]
    return _any_template_paths_visible(paths)


_network_retry_count: int = 0
_in_spinner_wait: bool = False

SPINNER_WAIT_SECONDS = 2.0
SPINNER_MAX_CHECKS = 6


def wait_if_loading_spinner(
    check_interval: float = SPINNER_WAIT_SECONDS,
    max_wait: float | None = None,
) -> bool:
    """Pause while the centered in-game loading spinner is active.

    Returns False immediately if suppressed or no spinner is detected, or True
    after waiting/re-checking (never auto-halts or calls ``handle_network_error``).
    """
    global _in_spinner_wait

    if _in_spinner_wait or not vision.is_loading_spinner_visible():
        return False

    _in_spinner_wait = True
    try:
        max_checks = (
            SPINNER_MAX_CHECKS
            if max_wait is None
            else max(1, int(math.ceil(max_wait / max(check_interval, 0.1))))
        )
        for check_idx in range(1, max_checks + 1):
            print(
                f"[NETWORK] In-game loading spinner detected; waiting "
                f"{check_interval:.1f}s and re-checking ({check_idx}/{max_checks})...",
                flush=True,
            )
            interruptible_sleep(check_interval)
            if stop_event.is_set():
                return True
            if not vision.is_loading_spinner_visible():
                print(
                    "[NETWORK] Loading spinner cleared; continuing gathering.",
                    flush=True,
                )
                return True

        print(
            f"[NETWORK] Spinner still detected after {max_checks} x "
            f"{check_interval:.1f}s checks; continuing gathering without stopping.",
            flush=True,
        )
        return True
    finally:
        _in_spinner_wait = False


def _is_retry_button_visible() -> bool:
    """Return True if the network disconnect Retry button template is matched."""
    retry_tpl_name = _resolve_template_name("retry_button")
    if not vision.resolve_template_path(retry_tpl_name).is_file():
        return False
    return vision.template_exists(retry_tpl_name)


def handle_network_error(
    max_retries: int = 3,
    reconnect_timeout: float = 25.0,
    poll_interval: float = 1.5,
) -> bool:
    """Handle network error popups by clicking ``btn_retry.png`` up to ``max_retries``.

    Maintains ``_network_retry_count`` across calls until real in-game UI
    (``world_map``, ``search_icon``, ``ok_button``, or ``btn_close_ad*.png``)
    is confirmed or ``ENV_CHECK`` confirms the main HUD. Returns True on
    reconnection, False if no popup is present or after halting on failure.
    """
    global _network_retry_count

    if not _is_retry_button_visible():
        return False

    poll_step = max(0.05, poll_interval)
    stuck_timeout = min(max(0.1, reconnect_timeout), 3.0)

    while _network_retry_count < max_retries and not stop_event.is_set():
        check_stop()
        _network_retry_count += 1
        print(
            f"[NETWORK] Network error popup detected; clicking Retry "
            f"(attempt {_network_retry_count}/{max_retries})...",
            flush=True,
        )
        click_template("retry_button", retries=0, post_delay=0.0)

        attempt_start = time.monotonic()
        deadline = attempt_start + max(0.1, reconnect_timeout)
        stuck_deadline = attempt_start + stuck_timeout
        saw_retry_vanish = False

        while not stop_event.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break

            interruptible_sleep(min(poll_step, remaining))

            retry_visible = _is_retry_button_visible()
            if not retry_visible:
                saw_retry_vanish = True
                if is_in_game_ui_visible():
                    print(
                        f"[NETWORK] Reconnected successfully after "
                        f"{_network_retry_count} attempt(s).",
                        flush=True,
                    )
                    _network_retry_count = 0
                    return True
            elif saw_retry_vanish:
                # Popup returned after closing; immediately advance to next retry.
                break
            elif time.monotonic() >= stuck_deadline:
                # Popup stayed visible (e.g. hard offline or --dry-run); advance after 3s.
                break

    print(
        f"[CONSOLE ERROR] Network connection failed after {max_retries} retry attempts. Halting bot.",
        flush=True,
    )
    stop_event.set()
    return False


def wait_for_in_game_ui(
    timeout: float | None = config.GAME_LOAD_TIMEOUT,
    poll_interval: float = 1.5,
    esc_fallback_after: float = 50.0,
    esc_fallback_interval: float = 4.0,
) -> bool:
    """Poll every ``poll_interval`` seconds until ``world_map`` or ``search_icon`` loads.

    Pass ``timeout=None`` to wait until main HUD appears or ``F8`` stops the bot.
    Checks ``retry_button`` first, then main HUD (``world_map`` / ``search_icon``),
    then ``ok_button`` / ``btn_close_ad*.png`` banners via
    ``dismiss_ads(allow_escape=False)``. Once ``elapsed >= 50.0s`` with no
    network popup or main HUD visible, focuses the game window once, saves a
    one-time debug screenshot if needed, and sends at most one ``Esc`` every
    ``esc_fallback_interval`` seconds to clear full-screen post-load promo banners.
    """
    start = time.monotonic()
    deadline = None if timeout is None else start + max(1.0, timeout)
    next_heartbeat = start + 15.0
    last_esc_at = float("-inf")
    logged_waiting = False
    did_focus_before_esc = False
    saved_debug_ad = False

    while True:
        check_stop()
        if _is_retry_button_visible():
            handle_network_error(max_retries=3)
            check_stop()
            continue

        if is_main_hud_clear():
            return True

        dismissed = dismiss_ads(max_attempts=2, allow_escape=False)
        check_stop()

        if is_main_hud_clear():
            return True

        now = time.monotonic()
        if stop_event.is_set():
            return False
        if deadline is not None and now >= deadline:
            return False

        elapsed = now - start
        if (
            elapsed >= esc_fallback_after
            and (now - last_esc_at) >= esc_fallback_interval
            and not _is_retry_button_visible()
            and not is_main_hud_clear()
        ):
            if not did_focus_before_esc:
                focus_game_window()
                did_focus_before_esc = True
            if not saved_debug_ad and dismissed == 0:
                os.makedirs("logs", exist_ok=True)
                cv2.imwrite("logs/startup_ad.png", vision.capture_full_screen())
                saved_debug_ad = True
                print(
                    "[STARTUP] Saved unmatched startup ad screenshot to logs/startup_ad.png.",
                    flush=True,
                )
            print(
                f"[STARTUP] HUD still obscured at {elapsed:.0f}s; pressing Esc to clear startup banner...",
                flush=True,
            )
            press_escape(post_delay=(0.7, 1.0))
            last_esc_at = time.monotonic()
            if is_main_hud_clear():
                return True

        now = time.monotonic()
        if now >= next_heartbeat:
            print(
                f"[STARTUP] Still waiting for in-game UI to load ({now - start:.0f}s elapsed). Press F8 to stop.",
                flush=True,
            )
            next_heartbeat = now + 15.0

        if not logged_waiting:
            print("Waiting for Viking Rise loading screen to finish...", flush=True)
            logged_waiting = True
        if deadline is None:
            interruptible_sleep(poll_interval)
        else:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            interruptible_sleep(min(poll_interval, remaining))


def ensure_game_running(
    launcher_path: str | Path | None = None,
    launcher_timeout: float = config.LAUNCHER_BUTTON_TIMEOUT,
    wait_timeout: float = config.GAME_LOAD_TIMEOUT,
) -> bool:
    """Ensure Viking Rise is running and loaded into in-game UI.

    - Warm start: if the game client is already running, focuses the window
      and returns True immediately without waiting on a loading screen.
    - Cold start: launches ``VRLAUNCHER_PATH`` if needed, waits for
      ``btn_launch_game.png`` (HSV saturation >= 80), clicks it, and waits up
      to ``wait_timeout`` (110s) for in-game UI.
    """
    check_stop()
    if is_game_running():
        focus_game_window()
        print(
            "[STARTUP] Game already running (warm start); skipping loading-screen wait.",
            flush=True,
        )
        return True

    launcher_running = (
        is_process_running((config.LAUNCHER_PROCESS_NAME,))
        or _find_window_hwnd("launcher") is not None
    )
    if not launcher_running:
        raw_path = launcher_path if launcher_path is not None else config.VRLAUNCHER_PATH
        if not raw_path:
            raise ValueError(
                "VRLAUNCHER_PATH is empty in config.py. Set it to your VRLauncher.exe path."
            )

        exe_path = Path(raw_path)
        if not exe_path.is_file():
            raise FileNotFoundError(f"VRLauncher executable not found: {exe_path}")

        subprocess.Popen([str(exe_path)], cwd=str(exe_path.parent))
    else:
        focus_game_window("launcher", exclude_substring=None)

    launch_tpl = _resolve_template_name("launch_game")
    launch_template_img = vision.load_template(launch_tpl)
    launch_threshold = vision.get_threshold(launch_tpl)
    launcher_deadline = time.monotonic() + max(1.0, launcher_timeout)
    clicked_launch = False

    while time.monotonic() < launcher_deadline:
        check_stop()
        if is_game_running():
            focus_game_window()
            return wait_for_in_game_ui(timeout=wait_timeout, poll_interval=1.5)

        frame, origin_x, origin_y = vision.capture_screen()
        match = vision.match_template(
            screenshot=frame,
            template=launch_template_img,
            threshold=launch_threshold,
            origin_x=origin_x,
            origin_y=origin_y,
            template_name=launch_tpl,
        )
        if match.found and match.center is not None and match.bbox is not None:
            mean_sat = _crop_mean_saturation(frame, match.bbox, origin_x, origin_y)
            if mean_sat < LAUNCH_BUTTON_MIN_SATURATION:
                print(
                    f"Launch Game button is still grey/disabled; waiting... "
                    f"(mean S={mean_sat:.1f})",
                    flush=True,
                )
                interruptible_sleep(1.0)
                continue

            human_click(match.center[0], match.center[1])
            clicked_launch = True
            break

        interruptible_sleep(1.0)

    if not clicked_launch and not is_game_running():
        return False

    game_deadline = time.monotonic() + max(1.0, wait_timeout)
    while time.monotonic() < game_deadline:
        check_stop()
        if _find_window_hwnd(config.GAME_WINDOW_TITLE, exclude_substring="launcher") is not None:
            focus_game_window()
            remaining = max(1.0, game_deadline - time.monotonic())
            return wait_for_in_game_ui(timeout=remaining, poll_interval=1.5)
        interruptible_sleep(2.0)

    return False


def dismiss_ads(max_attempts: int = 6, allow_escape: bool = True) -> int:
    """Clear popup modals/ads using ``btn_ok.png``, ``btn_close_ad*.png``, or at most one ``Esc``.

    Before each attempt, checks ``btn_retry.png`` (via ``handle_network_error``)
    and whether ``btn_search_icon.png`` or ``btn_world_map.png`` is already
    visible; if so, stops immediately to avoid triggering the Exit Game dialog.

    When ``allow_escape`` is True, sends at most one ``Esc`` per call.
    Returns the number of modal/ad close actions performed.
    """
    used_actions = 0
    esc_used = False
    ok_tpl_name = _resolve_template_name("ok_button")
    ok_path = vision.resolve_template_path(ok_tpl_name)

    for _ in range(max(0, max_attempts)):
        check_stop()
        if _is_retry_button_visible():
            handle_network_error(max_retries=3)
            return 0

        if is_main_hud_clear():
            if used_actions > 0:
                print(
                    f"[ADS] dismiss_ads finished ({used_actions} close/Esc action(s) used).",
                    flush=True,
                )
            return used_actions

        if ok_path.is_file():
            ok_match = vision.find_template(ok_tpl_name)
            if ok_match.found and ok_match.center is not None:
                human_click(ok_match.center[0], ok_match.center[1], post_delay=0.7)
                print("[ADS] Clicked OK button on modal popup.", flush=True)
                used_actions += 1
                continue

        closed_with_x = False
        for ad_path in sorted(config.TEMPLATES_DIR.glob("btn_close_ad*.png")):
            if click_template(str(ad_path), retries=0, post_delay=(0.7, 1.0)):
                used_actions += 1
                closed_with_x = True
                break
        if closed_with_x:
            continue

        if not allow_escape or esc_used:
            break

        if _is_retry_button_visible():
            handle_network_error(max_retries=3)
            return 0

        if is_main_hud_clear():
            break

        press_escape(post_delay=0.0)
        interruptible_sleep((0.7, 1.0))
        esc_used = True
        used_actions += 1

    if used_actions > 0:
        print(f"[ADS] dismiss_ads finished ({used_actions} close/Esc action(s) used).", flush=True)
    return used_actions


# ---------------------------------------------------------------------------
# Tribe Resource Center ("Tribe Mine") Navigation
# ---------------------------------------------------------------------------
def _click_template_if_file(
    template_key: str,
    *,
    retries: int = 2,
    post_delay: float | tuple[float, float] = (0.8, 1.2),
) -> bool:
    """Click ``template_key`` only if its PNG exists in ``TEMPLATES_DIR``."""
    tpl_name = _resolve_template_name(template_key)
    if not vision.resolve_template_path(tpl_name).is_file():
        return False
    return click_template(template_key, retries=retries, post_delay=post_delay)


def _template_exists_if_file(template_key: str) -> bool:
    """Return True if ``template_key`` PNG exists on disk and matches on screen."""
    tpl_name = _resolve_template_name(template_key)
    if not vision.resolve_template_path(tpl_name).is_file():
        return False
    return vision.template_exists(tpl_name)


def open_tribe_menu() -> None:
    """Open the Tribe menu via the 'P' hotkey and wait 1.0-1.4s."""
    press_key("p", post_delay=(1.0, 1.4))


def drag_scroll_down(
    x: int = 1140,
    y_start: int = 760,
    y_end: int = 260,
    duration: float = 0.45,
) -> None:
    """Smoothly drag down inside a UI list and wait for scroll inertia to settle."""
    vision.enable_dpi_awareness()
    check_stop()
    wait_if_loading_spinner()
    check_stop()

    if config.HUMAN_MOUSE_ENABLED:
        human_move(x, y_start, target_width=60)
    else:
        pydirectinput.moveTo(x, y_start)

    steps = max(12, int(round(max(duration, 0.05) * 60.0)))
    prev_pause = pydirectinput.PAUSE
    pydirectinput.PAUSE = 0
    pydirectinput.mouseDown(x=x, y=y_start, button="left")
    try:
        start_perf = time.perf_counter()
        for step_idx in range(1, steps + 1):
            check_stop()
            tau = step_idx / steps
            target_perf = start_perf + tau * max(duration, 0.01)
            while True:
                check_stop()
                remaining = target_perf - time.perf_counter()
                if remaining <= 0:
                    break
                time.sleep(min(0.005, remaining))
            eased = trajectory.minimum_jerk(tau)
            curr_y = int(round(y_start + (y_end - y_start) * eased))
            pydirectinput.moveTo(x, curr_y)
    finally:
        pydirectinput.PAUSE = prev_pause
        pydirectinput.mouseUp(x=x, y=y_end, button="left")

    settle_delay = random.uniform(
        config.TRIBE_SCROLL_SETTLE_MIN,
        config.TRIBE_SCROLL_SETTLE_MAX,
    )
    interruptible_sleep(settle_delay)


def _ensure_tab_active(
    active_key: str,
    inactive_key: str,
    *,
    fallback_coords: tuple[int, int],
    post_delay: tuple[float, float],
    already_active_msg: str,
) -> None:
    """Activate a Tribe UI tab unless its active variant is already matched."""
    if _template_exists_if_file(active_key):
        print(already_active_msg, flush=True)
        return

    if not _click_template_if_file(inactive_key, retries=1, post_delay=post_delay):
        human_click(fallback_coords[0], fallback_coords[1], post_delay=post_delay)


def navigate_to_tribe_mine(
    allowed_resources: list[str],
) -> tuple[bool, str | None]:
    """Open Tribe -> Territory -> Resource Center and jump to an active mine.

    Returns ``(True, resource_name)`` after clicking an active blue coordinate
    link and waiting for the map jump/card open, or ``(False, None)`` after
    backing out with two ``Esc`` presses if no allowed mine is active.
    """
    allowed = {str(res).strip().lower() for res in allowed_resources}
    if not allowed:
        return False, None

    open_tribe_menu()

    if not _click_template_if_file(
        "tribe_territory_btn", retries=2, post_delay=(0.8, 1.2)
    ):
        interruptible_sleep((0.8, 1.2))

    _ensure_tab_active(
        "tribe_territory_active",
        "tribe_territory_inactive",
        fallback_coords=(390, 930),
        post_delay=(0.6, 0.9),
        already_active_msg="[TRIBE] Tribe Territory tab already active.",
    )

    _ensure_tab_active(
        "tribe_res_center_active",
        "tribe_res_center_inactive",
        fallback_coords=(155, 280),
        post_delay=(0.8, 1.2),
        already_active_msg="[TRIBE] Tribe Resource Center tab already active.",
    )

    def _click_coord_if_active(res: str, region: tuple[int, int, int, int]) -> bool:
        coord_pos = vision.find_blue_coord_link(region)
        if coord_pos is None:
            return False
        print(
            f"[TRIBE] Found active {res} mine link at {coord_pos}; clicking...",
            flush=True,
        )
        human_click(coord_pos[0], coord_pos[1], post_delay=(1.5, 2.0))
        return True

    for idx, res in enumerate(config.TRIBE_ROW1_RESOURCES):
        check_stop()
        if res not in allowed:
            continue
        if _click_coord_if_active(res, config.TRIBE_CARD_COORD_REGIONS[idx]):
            return True, res

    drag_scroll_down()
    check_stop()
    if "gold" in allowed and _click_coord_if_active(
        "gold", config.TRIBE_CARD_COORD_REGIONS[0]
    ):
        return True, "gold"

    press_escape(post_delay=0.5)
    press_escape(post_delay=0.5)
    return False, None
