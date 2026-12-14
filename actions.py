"""Humanized DirectInput automation, launcher/ad helpers, and F8 kill-switch."""

from __future__ import annotations

import csv
import ctypes
from ctypes import wintypes
import io
from pathlib import Path
import random
import subprocess
import threading
import time

import cv2
import keyboard
import pydirectinput

import config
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
    """Clear ``stop_event`` so a new run can start."""
    stop_event.clear()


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


def human_click(
    x: int,
    y: int,
    jitter: int = config.CLICK_JITTER_PX,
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
    target_x, target_y = jitter_coords(x, y, jitter=jitter)

    move_duration = _resolve_duration(config.MOUSE_MOVE_DURATION)
    pydirectinput.moveTo(target_x, target_y, duration=move_duration)
    wait_before = (
        (config.ACTION_DELAY_MIN, config.ACTION_DELAY_MAX)
        if pre_delay is None
        else pre_delay
    )
    interruptible_sleep(wait_before)

    check_stop()
    pydirectinput.click(
        x=target_x,
        y=target_y,
        clicks=clicks,
        interval=interval,
        button=button,
    )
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
            human_click(
                match.center[0],
                match.center[1],
                jitter=jitter,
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


def wait_for_in_game_ui(
    timeout: float = config.GAME_LOAD_TIMEOUT,
    poll_interval: float = 2.0,
    fallback_dismiss_after: float = 30.0,
    fallback_dismiss_interval: float = 10.0,
) -> bool:
    """Poll every ``poll_interval`` seconds until in-game UI finishes loading.

    If ``fallback_dismiss_after`` seconds elapse with no recognized UI, runs
    ``dismiss_ads()`` once and retries every ``fallback_dismiss_interval``
    seconds until timeout so unrecognized startup ads don't stall loading.
    """
    start = time.monotonic()
    deadline = start + max(1.0, timeout)
    next_dismiss_at = start + fallback_dismiss_after
    logged_waiting = False

    while True:
        check_stop()
        if is_in_game_ui_visible():
            return True

        now = time.monotonic()
        if now >= deadline:
            return False

        if now >= next_dismiss_at:
            print(
                "[STARTUP] No recognized UI after wait threshold; running dismiss_ads()...",
                flush=True,
            )
            dismiss_ads()
            next_dismiss_at = time.monotonic() + fallback_dismiss_interval
            if is_in_game_ui_visible():
                return True

        if not logged_waiting:
            print("Waiting for Viking Rise loading screen to finish...", flush=True)
            logged_waiting = True
        interruptible_sleep(poll_interval)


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
      to ``wait_timeout`` (90s) for in-game UI.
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
            return wait_for_in_game_ui(timeout=wait_timeout, poll_interval=2.0)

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
            return wait_for_in_game_ui(timeout=remaining, poll_interval=2.0)
        interruptible_sleep(2.0)

    return False


def dismiss_ads(max_attempts: int = 6) -> int:
    """Clear popup modals/ads using ``btn_ok.png``, ``btn_close_ad*.png``, or ``Esc``.

    Before each attempt, checks whether ``btn_search_icon.png`` or
    ``btn_world_map.png`` is already visible; if so, stops immediately to avoid
    triggering the Exit Game dialog with ``Esc``.

    Returns the number of modal/ad close actions performed.
    """
    used_actions = 0
    ok_tpl_name = _resolve_template_name("ok_button")
    ok_path = vision.resolve_template_path(ok_tpl_name)

    for _ in range(max(0, max_attempts)):
        check_stop()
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

        press_escape(post_delay=0.0)
        interruptible_sleep((0.7, 1.0))
        used_actions += 1

    print(f"[ADS] dismiss_ads finished ({used_actions} close/Esc action(s) used).", flush=True)
    return used_actions
