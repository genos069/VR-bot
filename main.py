"""Viking Rise gathering bot — Milestone 3 Finite State Machine (FSM).

Usage:
    python main.py
    python main.py --dry-run
    python main.py --dry-run --max-cycles 1
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import os
import random
import time

import cv2

import actions
import config
import vision


class State(Enum):
    """Finite state machine states for the gathering loop."""

    STARTUP = "STARTUP"
    ENV_CHECK = "ENV_CHECK"
    CHECK_QUEUE = "CHECK_QUEUE"
    SEARCH = "SEARCH"
    DISPATCH = "DISPATCH"


@dataclass
class BotSession:
    """Mutable runtime state tracked across FSM transitions."""

    tribe_mine_occupied: bool = False
    last_tribe_mine_attempt: float = 0.0
    is_tribe_mine_dispatch: bool = False


def log(state: State | str, message: str) -> None:
    """Print a timestamped state log line."""
    label = state.value if isinstance(state, State) else str(state)
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] [{label}] {message}", flush=True)


def handle_startup() -> State:
    """Launch/focus Viking Rise, wait for cold-start UI if needed, and clear ads."""
    log(State.STARTUP, "Checking game status...")
    if not actions.ensure_game_running():
        log(State.STARTUP, "In-game UI did not load in time; retrying in 5s...")
        actions.interruptible_sleep(5.0)
        return State.STARTUP

    actions.focus_game_window()
    closed = actions.dismiss_ads()
    if closed > 0:
        log(State.STARTUP, f"Dismissed {closed} startup ad popup(s).")
    return State.ENV_CHECK


def handle_env_check() -> State:
    """Ensure the game is on the World Map (verifying btn_search_icon.png)."""
    actions.wait_if_loading_spinner()
    actions.check_stop()
    actions.handle_network_error(max_retries=3)
    actions.check_stop()

    search_tpl = config.TEMPLATES["search_icon"]
    if vision.template_exists(search_tpl):
        actions._network_retry_count = 0
        log(State.ENV_CHECK, "World Map confirmed.")
        return State.CHECK_QUEUE

    # If neither HUD icon is visible, clear blocking popups before pressing Space.
    if actions.is_main_hud_clear():
        actions._network_retry_count = 0
    else:
        log(
            State.ENV_CHECK,
            "Main HUD obscured (no search icon or world map button); clearing popups...",
        )
        closed = actions.dismiss_ads()
        actions.check_stop()
        if closed > 0:
            log(State.ENV_CHECK, f"Cleared {closed} blocking popup(s).")
            if vision.template_exists(search_tpl):
                actions._network_retry_count = 0
                log(State.ENV_CHECK, "World Map confirmed after clearing popups.")
                return State.CHECK_QUEUE

    log(State.ENV_CHECK, "Search icon not visible; toggling map with Space...")
    actions.toggle_map(post_delay=(2.5, 3.5))
    if vision.template_exists(search_tpl):
        actions._network_retry_count = 0
        log(State.ENV_CHECK, "World Map confirmed after Space toggle.")
        return State.CHECK_QUEUE

    if actions.click_template("world_map", retries=0, post_delay=(2.5, 3.5)):
        if vision.template_exists(search_tpl):
            actions._network_retry_count = 0
            log(State.ENV_CHECK, "World Map confirmed via World Map button.")
            return State.CHECK_QUEUE

    log(State.ENV_CHECK, "Still not on World Map; retrying ENV_CHECK...")
    actions.interruptible_sleep((0.8, 1.2))
    return State.ENV_CHECK


def handle_check_queue(session: BotSession | None = None) -> tuple[State, str | None]:
    """Read X/Y march counter via OCR and check Tribe Mine when eligible."""
    if session is None:
        session = BotSession()

    actions.wait_if_loading_spinner()
    actions.check_stop()
    counts = vision.read_march_counter()
    if counts is not None:
        current, max_marches = counts
        log(State.CHECK_QUEUE, f"Marches: {current}/{max_marches}")
        if current == 0:
            session.tribe_mine_occupied = False
        if current >= max_marches:
            sleep_s = random.uniform(config.QUEUE_CHECK_MIN, config.QUEUE_CHECK_MAX)
            log(State.CHECK_QUEUE, f"All marches busy. Sleeping {sleep_s:.1f}s...")
            actions.interruptible_sleep(sleep_s)
            return State.ENV_CHECK, None
    else:
        # OCR fallback when frame is blurry or unreadable.
        try:
            match = vision.find_template(
                config.TEMPLATES["marches_full"],
                region=config.MARCH_COUNTER_REGION,
                threshold=0.90,
            )
            log(
                State.CHECK_QUEUE,
                f"Debug: OCR unreadable; fallback marches_full.png "
                f"confidence={match.confidence:.3f} (thresh=0.90).",
            )
            if match.found:
                sleep_s = random.uniform(config.QUEUE_CHECK_MIN, config.QUEUE_CHECK_MAX)
                log(State.CHECK_QUEUE, f"All marches busy (fallback). Sleeping {sleep_s:.1f}s...")
                actions.interruptible_sleep(sleep_s)
                return State.ENV_CHECK, None
        except (FileNotFoundError, ValueError) as exc:
            log(State.CHECK_QUEUE, f"Debug: OCR unreadable and fallback skipped ({exc}).")

    if config.TRIBE_MINE_MODE != "off":
        now = time.time()
        recheck_due = (now - session.last_tribe_mine_attempt) >= config.TRIBE_MINE_RECHECK_SECONDS
        if not session.tribe_mine_occupied or recheck_due:
            session.last_tribe_mine_attempt = now
            log(
                State.CHECK_QUEUE,
                f"Checking Tribe Resource Center (mode={config.TRIBE_MINE_MODE})...",
            )
            found_tribe, tribe_res = actions.navigate_to_tribe_mine(
                config.TRIBE_MINE_RESOURCES
            )
            actions.check_stop()
            if found_tribe:
                session.is_tribe_mine_dispatch = True
                log(
                    State.CHECK_QUEUE,
                    f"Active Tribe Mine located ({tribe_res}); transitioning to DISPATCH.",
                )
                return State.DISPATCH, tribe_res

            session.tribe_mine_occupied = True
            log(
                State.CHECK_QUEUE,
                f"No active/allowed Tribe Mine found; next recheck in "
                f"{config.TRIBE_MINE_RECHECK_SECONDS:.0f}s.",
            )

    return State.SEARCH, None


def _open_search_panel() -> bool:
    """Open Map Search with 'S', falling back to btn_search_icon.png if needed."""
    actions.open_search()
    if vision.template_exists(config.TEMPLATES["search_go"]):
        return True
    return actions.click_template("search_icon", retries=1, post_delay=(0.4, 0.7))


def _ensure_level_10() -> int:
    """Ensure resource search level is 10, skipping '+' clicks if already at 10."""
    lvl10_tpl = config.TEMPLATES["search_lvl_10"]
    if not vision.resolve_template_path(lvl10_tpl).is_file():
        log(
            State.SEARCH,
            f"Warning: {lvl10_tpl} not found in templates/; falling back to fixed '+' clicks.",
        )
        return actions.click_level_plus(config.LEVEL_PLUS_CLICKS)

    clicks = 0
    for _ in range(config.LEVEL_PLUS_CLICKS):
        actions.check_stop()
        if vision.template_exists(lvl10_tpl):
            break
        if not actions.click_template(
            "level_plus",
            retries=1,
            pre_delay=(0.03, 0.07),
            post_delay=0.15,
        ):
            break
        clicks += 1
    return clicks


def build_search_order(rotation_index: int) -> tuple[str, list[str]]:
    """Build the resource attempt order for this cycle.

    Starts with ``MARCH_RESOURCE_ORDER[rotation_index]``, followed by the
    remaining resources from ``RESOURCE_PRIORITY`` without duplicates.
    """
    order_list = config.MARCH_RESOURCE_ORDER or config.RESOURCE_PRIORITY
    idx = rotation_index % len(order_list)
    primary = order_list[idx]

    attempt_order = [primary]
    for resource in config.RESOURCE_PRIORITY:
        if resource not in attempt_order:
            attempt_order.append(resource)
    return primary, attempt_order


def _is_search_not_found(resource: str, not_found_tpl: str) -> bool:
    """Return True if either not-found alert or Search Go button is visible."""
    alert_match = vision.find_template(
        not_found_tpl,
        region=config.CENTER_ALERT_REGION,
    )
    if alert_match.found:
        log(
            State.SEARCH,
            f"No Level {config.TARGET_RESOURCE_LEVEL} {resource} found "
            f"(not-found alert, confidence={alert_match.confidence:.3f}).",
        )
        return True

    search_go_match = vision.find_template(config.TEMPLATES["search_go"])
    if search_go_match.found:
        log(
            State.SEARCH,
            f"No Level {config.TARGET_RESOURCE_LEVEL} {resource} found "
            f"(search panel still open, confidence={search_go_match.confidence:.3f}).",
        )
        return True

    return False


def handle_search(rotation_index: int = 0) -> tuple[State, str | None]:
    """Search Level 10 resources starting with the active rotation target.

    Returns ``(next_state, matched_resource_name)``.
    """
    actions.wait_if_loading_spinner()
    actions.check_stop()
    order_len = len(config.MARCH_RESOURCE_ORDER) or len(config.RESOURCE_PRIORITY)
    primary_target, attempt_order = build_search_order(rotation_index)
    step_num = (rotation_index % order_len) + 1
    log(
        State.SEARCH,
        f"Rotation {step_num}/{order_len}: target='{primary_target}' "
        f"(attempt order={attempt_order}). Opening Map Search panel ('S')...",
    )
    if not _open_search_panel():
        log(State.SEARCH, "Could not confirm Search panel; returning to ENV_CHECK.")
        if not actions.is_main_hud_clear():
            actions.dismiss_ads()
        return State.ENV_CHECK, None

    not_found_tpl = config.TEMPLATES["not_found"]

    for resource in attempt_order:
        actions.check_stop()
        resource_key = f"search_{resource}"
        log(State.SEARCH, f"Trying resource: {resource}...")

        if not actions.click_template(resource_key, retries=2):
            log(State.SEARCH, f"Could not find icon for '{resource}'; returning to ENV_CHECK.")
            return State.ENV_CHECK, None

        plus_clicks = _ensure_level_10()
        if plus_clicks == 0:
            log(State.SEARCH, f"Level {config.TARGET_RESOURCE_LEVEL} already selected (0 '+' clicks).")
        else:
            log(
                State.SEARCH,
                f"Adjusted level (+ clicked {plus_clicks} time(s)) toward "
                f"Level {config.TARGET_RESOURCE_LEVEL}.",
            )

        if not actions.click_template("search_go", retries=2):
            log(State.SEARCH, "Could not click Search Go button; returning to ENV_CHECK.")
            return State.ENV_CHECK, None

        actions.interruptible_sleep(0.8)
        actions.wait_if_loading_spinner()
        actions.check_stop()
        if _is_search_not_found(resource, not_found_tpl):
            continue

        log(
            State.SEARCH,
            f"Level {config.TARGET_RESOURCE_LEVEL} {resource} located; "
            "transitioning to DISPATCH.",
        )
        return State.DISPATCH, resource

    actions.press_escape()
    sleep_s = random.uniform(180.0, 300.0)
    log(
        State.SEARCH,
        f"No Level 10 mines available. Sleeping {sleep_s:.1f}s before retrying...",
    )
    actions.interruptible_sleep(sleep_s)
    return State.ENV_CHECK, None


def _abort_dispatch(reason: str) -> State:
    """Cleanly back out of a partial dispatch sequence and return to ENV_CHECK."""
    log(State.DISPATCH, f"{reason} Clearing partial menus/modals and returning to ENV_CHECK.")
    for _ in range(2):
        if actions.is_main_hud_clear():
            break
        actions.press_escape(post_delay=(0.3, 0.5))
    return State.ENV_CHECK


def _wait_for_gather(
    timeout: float = 2.5,
    poll_interval: float = 0.3,
) -> vision.MatchResult | None:
    """Poll for ``btn_gather.png`` every ``poll_interval`` seconds up to ``timeout``."""
    deadline = time.monotonic() + timeout
    gather_tpl = config.TEMPLATES["gather"]
    max_checks = max(1, int(timeout / poll_interval) + 1)

    for attempt in range(max_checks):
        actions.check_stop()
        match = vision.find_template(gather_tpl)
        if match.found and match.center is not None:
            return match
        remaining = deadline - time.monotonic()
        if attempt >= max_checks - 1 or remaining <= 0:
            return None
        actions.interruptible_sleep(min(poll_interval, remaining))
    return None


def _poll_tribe_card_buttons(
    timeout: float = 1.8,
    poll_interval: float = 0.3,
) -> tuple[str, vision.MatchResult | None, vision.MatchResult | None]:
    """Poll Tribe Mine card for ``recall`` vs ``gather`` up to ``timeout`` seconds.

    Returns ``(decision, gather_match, recall_match)`` where ``decision`` is one
    of ``"recall"``, ``"gather"``, or ``"none"``.
    """
    deadline = time.monotonic() + timeout
    max_checks = max(1, int(timeout / poll_interval) + 1)
    recall_available = vision.resolve_template_path("recall").is_file()

    for attempt in range(max_checks):
        actions.check_stop()
        recall_match = vision.find_template("recall") if recall_available else None
        gather_match = vision.find_template("gather")

        recall_conf = recall_match.confidence if recall_match is not None else -1.0
        recall_found = bool(recall_match is not None and recall_match.found)
        gather_found = bool(gather_match.found and gather_match.center is not None)

        if recall_found or (gather_found and recall_match is not None and recall_conf >= gather_match.confidence):
            return "recall", gather_match, recall_match

        if gather_found:
            return "gather", gather_match, None

        remaining = deadline - time.monotonic()
        if attempt >= max_checks - 1 or remaining <= 0:
            break
        actions.interruptible_sleep(min(poll_interval, remaining))

    return "none", None, None


def _wait_for_dispatch_troops(
    timeout: float = 3.5,
    poll_interval: float = 0.25,
) -> tuple[vision.MatchResult | None, float, float]:
    """Poll ``dispatch_troops`` down to ``threshold=0.0`` and check against ``0.78``."""
    target_thresh = vision.get_threshold("btn_dispatch_troops.png")
    deadline = time.time() + timeout
    best_conf = 0.0

    while True:
        actions.check_stop()
        match = vision.find_template("dispatch_troops", threshold=0.0)
        if match is not None:
            best_conf = max(best_conf, float(match.confidence))
            if match.confidence >= target_thresh:
                return match, best_conf, target_thresh

        if time.time() >= deadline:
            break
        actions.interruptible_sleep(poll_interval)

    return None, best_conf, target_thresh


def _close_occupied_tribe_card(
    session: BotSession,
    message: str,
) -> tuple[State, int, bool]:
    """Lock Tribe Mine cooldown, press Esc cleanly, and return to ENV_CHECK."""
    session.tribe_mine_occupied = True
    session.last_tribe_mine_attempt = time.time()
    session.is_tribe_mine_dispatch = False
    actions.press_escape(post_delay=0.0)
    actions.interruptible_sleep(0.7)
    log(State.DISPATCH, message)
    return State.ENV_CHECK, 0, False


def handle_dispatch(
    resource: str | None,
    *,
    dry_run: bool = False,
    create_failures: int = 0,
    session: BotSession | None = None,
) -> tuple[State, int, bool]:
    """Wait for the panned mine and execute Gather -> [Dispatch Troops] -> Create -> March.

    Returns ``(next_state, updated_create_failures, dispatch_succeeded)``.
    """
    if session is None:
        session = BotSession()
    is_tribe = session.is_tribe_mine_dispatch

    try:
        actions.wait_if_loading_spinner()
        actions.check_stop()
        pan_wait = random.uniform(1.0, 1.3)
        log(State.DISPATCH, f"Waiting {pan_wait:.2f}s for camera pan...")
        actions.interruptible_sleep(pan_wait)

        actions.wait_if_loading_spinner()
        actions.check_stop()
        if is_tribe:
            decision, gather_match, _ = _poll_tribe_card_buttons(
                timeout=1.8,
                poll_interval=0.3,
            )
            if decision == "recall":
                return _close_occupied_tribe_card(
                    session,
                    "Recall button detected on Tribe Mine (march already gathering); "
                    "closed card and transitioning to ENV_CHECK.",
                )
            if decision != "gather" or gather_match is None:
                return _close_occupied_tribe_card(
                    session,
                    "Gather/Recall buttons not detected on Tribe Mine; "
                    "closed card and transitioning to ENV_CHECK.",
                )

            log(
                State.DISPATCH,
                f"Gather button confirmed (conf={gather_match.confidence:.3f}, no Recall); "
                "proceeding with departure.",
            )
            if not actions.click_template("gather", retries=1):
                return _abort_dispatch("btn_gather.png not clickable."), 0, False

            actions.interruptible_sleep(0.8)
            if vision.find_template("gather").found:
                actions.click_template("gather", retries=0)
                actions.interruptible_sleep(0.8)

            actions.wait_if_loading_spinner()
            actions.check_stop()
            dt_match, best_conf, target_thresh = _wait_for_dispatch_troops()
            if dt_match is not None and dt_match.center is not None:
                log(
                    State.DISPATCH,
                    f"'Dispatch Troops' matched (conf={dt_match.confidence:.3f}, "
                    f"thresh={target_thresh:.2f}); clicking...",
                )
                dt_width = int(dt_match.bbox[2]) if dt_match.bbox is not None else 218
                actions.human_click(*dt_match.center, target_width=dt_width)
                actions.interruptible_sleep(random.uniform(0.8, 1.2))
            else:
                os.makedirs("logs", exist_ok=True)
                cv2.imwrite("logs/tribe_dispatch_miss.png", vision.capture_full_screen())
                log(
                    State.DISPATCH,
                    f"'Dispatch Troops' missed after 3.5s (best_conf={best_conf:.3f}, "
                    f"thresh={target_thresh:.2f}, saved logs/tribe_dispatch_miss.png).",
                )
                actions.press_key("esc", post_delay=0.6)
                if not vision.template_exists("btn_search_icon.png"):
                    actions.press_key("esc", post_delay=0.6)
                session.tribe_mine_occupied = True
                session.last_tribe_mine_attempt = time.time()
                session.is_tribe_mine_dispatch = False
                return State.ENV_CHECK, 0, False
        else:
            gather_match = _wait_for_gather(timeout=2.5, poll_interval=0.3)
            if gather_match is None or gather_match.center is None:
                log(
                    State.DISPATCH,
                    "Resource node not spawned (btn_gather.png not found); "
                    "resetting via Inner City (Space) and restarting from ENV_CHECK.",
                )
                actions.toggle_map(post_delay=0.0)
                actions.interruptible_sleep(2.5)
                return State.ENV_CHECK, 0, False

            actions.human_click(gather_match.center[0], gather_match.center[1])
            actions.interruptible_sleep(random.uniform(0.8, 1.2))

        if not actions.click_template("create", retries=2):
            updated_failures = create_failures + 1
            _abort_dispatch("btn_create.png not found.")
            if updated_failures >= 2:
                sleep_s = random.uniform(config.QUEUE_CHECK_MIN, config.QUEUE_CHECK_MAX)
                log(
                    State.DISPATCH,
                    f"btn_create.png missing twice in a row; treating queue as full. "
                    f"Sleeping {sleep_s:.1f}s...",
                )
                actions.interruptible_sleep(sleep_s)
                return State.ENV_CHECK, 0, False
            return State.ENV_CHECK, updated_failures, False

        actions.interruptible_sleep(random.uniform(0.8, 1.2))

        if dry_run:
            march_match = vision.find_template(config.TEMPLATES["march"])
            if not march_match.found:
                return _abort_dispatch("[DRY-RUN] btn_march.png not found."), 0, False

            target_desc = f"Tribe Mine ({resource or 'resource'})" if is_tribe else (resource or "resource")
            log(
                State.DISPATCH,
                f"[DRY-RUN] Verified btn_march.png (confidence={march_match.confidence:.3f}) "
                f"for {target_desc}; pressing Esc instead of marching.",
            )
            if is_tribe:
                session.tribe_mine_occupied = True
            actions.press_escape(post_delay=(0.3, 0.5))
            actions.press_escape(post_delay=(0.3, 0.5))
            actions.interruptible_sleep(random.uniform(1.5, 2.5))
            return State.ENV_CHECK, 0, True

        if not actions.click_template("march", retries=2):
            return _abort_dispatch("btn_march.png not found."), 0, False

        if is_tribe:
            session.tribe_mine_occupied = True
            log(State.DISPATCH, f"Dispatched march to Tribe Mine ({resource or 'resource'}).")
        else:
            log(State.DISPATCH, f"Dispatched march to Level {config.TARGET_RESOURCE_LEVEL} {resource or 'mine'}.")
        actions.interruptible_sleep(random.uniform(1.5, 2.5))
        return State.ENV_CHECK, 0, True
    finally:
        session.is_tribe_mine_dispatch = False


def run_bot(*, dry_run: bool = False, max_cycles: int = 0) -> None:
    """Execute the Viking Rise gathering FSM until F8, Ctrl+C, or max_cycles."""
    config.validate_config()
    vision.enable_dpi_awareness()
    actions.reset_kill_switch()
    actions.register_kill_switch()

    mode_label = "DRY-RUN" if dry_run else "LIVE"
    log(State.STARTUP, f"Starting Viking Rise bot ({mode_label} mode). Press {config.KILL_SWITCH_KEY.upper()} to stop.")

    state = State.STARTUP
    selected_resource: str | None = None
    completed_cycles = 0
    consecutive_create_failures = 0
    rotation_index = 0
    session = BotSession()

    try:
        while not actions.is_stopped():
            actions.check_stop()

            if state == State.STARTUP:
                state = handle_startup()
            elif state == State.ENV_CHECK:
                state = handle_env_check()
            elif state == State.CHECK_QUEUE:
                state, selected_resource = handle_check_queue(session)
            elif state == State.SEARCH:
                state, selected_resource = handle_search(rotation_index)
            elif state == State.DISPATCH:
                was_tribe = session.is_tribe_mine_dispatch
                state, consecutive_create_failures, dispatched = handle_dispatch(
                    selected_resource,
                    dry_run=dry_run,
                    create_failures=consecutive_create_failures,
                    session=session,
                )
                selected_resource = None
                if dispatched:
                    if not was_tribe and config.MARCH_RESOURCE_ORDER:
                        rotation_index = (rotation_index + 1) % len(
                            config.MARCH_RESOURCE_ORDER
                        )
                    completed_cycles += 1
                    if max_cycles > 0 and completed_cycles >= max_cycles:
                        log(State.DISPATCH, f"Reached max_cycles={max_cycles}; stopping.")
                        break
    except actions.KillSwitchError:
        log("SHUTDOWN", f"{config.KILL_SWITCH_KEY.upper()} kill-switch triggered.")
    except KeyboardInterrupt:
        log("SHUTDOWN", "KeyboardInterrupt received.")
    finally:
        actions.unregister_kill_switch()
        log("SHUTDOWN", "Bot exited cleanly.")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Viking Rise automated Level 10 resource gathering bot."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run full flow up to btn_march.png and press Esc instead of marching.",
    )
    parser.add_argument(
        "--max-cycles",
        type=int,
        default=0,
        help="Optional limit on completed dispatch cycles (0 = run continuously).",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    run_bot(dry_run=args.dry_run, max_cycles=args.max_cycles)
