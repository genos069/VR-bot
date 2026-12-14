"""Safe interactive test script for Milestone 2 (actions.py).

Verifies:
  1. Global F8 emergency kill-switch responsiveness during interruptible_sleep.
  2. Safe keyboard wrappers: toggle_map() [Space], open_search() [S],
     and press_escape() [Esc], without clicking Gather/Create/March.
  3. Optional popup ad dismissal (dismiss_ads) and launcher check.

Usage:
    python tools/test_actions.py
    python tools/test_actions.py --all
    python tools/test_actions.py --kill-switch
    python tools/test_actions.py --keys
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import actions
import config
import vision


def test_kill_switch(timeout_seconds: float = 10.0) -> bool:
    """Verify that pressing F8 immediately aborts interruptible_sleep."""
    print("\n--- Test 1: F8 Kill-Switch Responsiveness ---")
    actions.reset_kill_switch()
    actions.register_kill_switch()
    print(f"Press {config.KILL_SWITCH_KEY.upper()} within {timeout_seconds:.0f}s to test emergency stop...")

    start = time.monotonic()
    try:
        actions.interruptible_sleep(timeout_seconds)
    except actions.KillSwitchError:
        elapsed = time.monotonic() - start
        print(f"[PASS] F8 stopped sleep in {elapsed:.3f}s (stop_event={actions.is_stopped()}).")
        actions.reset_kill_switch()
        return True

    print(f"[WARN] {config.KILL_SWITCH_KEY.upper()} was not pressed within {timeout_seconds:.0f}s.")
    return False


def test_keyboard_shortcuts() -> bool:
    """Safely test toggle_map (Space), open_search (S), and press_escape (Esc)."""
    print("\n--- Test 2: Keyboard Shortcuts (Space -> S -> Esc) ---")
    actions.reset_kill_switch()
    actions.register_kill_switch()

    if not actions.focus_game_window():
        print(
            f"[FAIL] Could not find visible '{config.GAME_WINDOW_TITLE}' window. "
            "Open Viking Rise first (or run launcher test)."
        )
        return False

    print("[OK] Focused Viking Rise window. Starting in 2s (press F8 anytime to abort)...")
    try:
        actions.interruptible_sleep(2.0)

        print("1) Calling toggle_map() [Space]...")
        actions.toggle_map()
        on_world_map = vision.template_exists(config.TEMPLATES["search_icon"])
        print(f"   btn_search_icon visible after Space: {on_world_map}")

        if not on_world_map:
            print("   Toggling Space once more to ensure World Map view...")
            actions.toggle_map()
            on_world_map = vision.template_exists(config.TEMPLATES["search_icon"])
            print(f"   btn_search_icon visible after 2nd Space: {on_world_map}")

        print("2) Calling open_search() [S]...")
        actions.open_search()
        actions.interruptible_sleep(0.5)
        search_open = vision.template_exists(config.TEMPLATES["search_go"])
        print(f"   btn_search_go visible after 'S': {search_open}")

        print("3) Calling press_escape() [Esc] to close search menu...")
        actions.press_escape()
        actions.interruptible_sleep(0.5)
        still_open = vision.template_exists(config.TEMPLATES["search_go"])
        print(f"   btn_search_go still visible after Esc: {still_open}")

        ok = on_world_map and search_open and not still_open
        print("[PASS] Keyboard shortcuts verified." if ok else "[WARN] Shortcuts ran, check visual state above.")
        return ok
    except actions.KillSwitchError:
        print("[ABORTED] Stopped by F8 during keyboard test.")
        actions.reset_kill_switch()
        return False


def test_launcher_and_ads(allow_launch: bool = False) -> None:
    """Check game status (optionally launch) and dismiss any visible popup ads."""
    print("\n--- Test 3: Game Process & Ad Dismissal ---")
    actions.reset_kill_switch()
    actions.register_kill_switch()

    running = actions.is_game_running()
    print(f"Game/launcher currently running: {running}")
    if not running and allow_launch:
        print(f"Launching {config.VRLAUNCHER_PATH}...")
        launched = actions.ensure_game_running()
        print(f"ensure_game_running() returned: {launched}")

    if actions.focus_game_window():
        actions.interruptible_sleep(0.5)
        closed = actions.dismiss_ads(max_attempts=10)
        print(f"dismiss_ads() closed {closed} popup(s).")
    else:
        print("Game window not visible; skipping dismiss_ads().")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Safe interactive verification for Milestone 2 (actions.py)."
    )
    parser.add_argument("--all", action="store_true", help="Run kill-switch and keyboard shortcut tests.")
    parser.add_argument("--kill-switch", action="store_true", help="Test F8 kill-switch responsiveness.")
    parser.add_argument("--keys", action="store_true", help="Test Space, S, and Esc in-game.")
    parser.add_argument("--ads", action="store_true", help="Test dismiss_ads() on visible popups.")
    parser.add_argument("--launch", action="store_true", help="Allow launching VRLAUNCHER_PATH during --ads.")
    return parser.parse_args()


def run_interactive_menu() -> None:
    """Interactive menu when no CLI flags are provided."""
    while True:
        print("\n=== Milestone 2 Action Verification ===")
        print("  1. Test F8 kill-switch responsiveness")
        print("  2. Test keyboard shortcuts (Space -> S -> Esc)")
        print("  3. Test dismiss_ads() on visible popups")
        print("  4. Check/launch vrlauncher + dismiss_ads()")
        print("  5. Run Tests 1 + 2")
        print("  q. Quit")

        choice = input("Choice: ").strip().lower()
        if choice == "1":
            test_kill_switch()
        elif choice == "2":
            test_keyboard_shortcuts()
        elif choice == "3":
            test_launcher_and_ads(allow_launch=False)
        elif choice == "4":
            test_launcher_and_ads(allow_launch=True)
        elif choice == "5":
            if test_kill_switch():
                test_keyboard_shortcuts()
        elif choice in {"q", "quit", "exit"}:
            break
        else:
            print("Invalid choice.")


def main() -> None:
    vision.enable_dpi_awareness()
    args = parse_args()

    try:
        if not any([args.all, args.kill_switch, args.keys, args.ads]):
            run_interactive_menu()
            return

        if args.all or args.kill_switch:
            test_kill_switch()
        if args.all or args.keys:
            test_keyboard_shortcuts()
        if args.ads:
            test_launcher_and_ads(allow_launch=args.launch)
    finally:
        actions.unregister_kill_switch()


if __name__ == "__main__":
    main()
