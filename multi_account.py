"""Multi-account rotation orchestrator wrapping main.run_bot() cleanly."""

from __future__ import annotations

import argparse

from dotenv import load_dotenv

import account_switcher
import actions
import config
import main
import vision

load_dotenv(config.BASE_DIR / ".env")
MAX_CAPTCHA_COUNT: int = account_switcher._load_int_env("MAX_CAPTCHA_COUNT", 3)


def run_farm_until_busy(dry_run: bool = False, sleep_limit: int = 3) -> str:
    """Run ``main.run_bot()`` until queues stay full for ``sleep_limit`` checks or F8/error halts.

    Returns ``'switch'`` when ``sleep_limit`` consecutive ``All marches busy``
    logs trigger rotation, or ``'stopped'`` if halted by F8 or a fatal error.
    """
    limit = max(1, int(sleep_limit))
    consecutive_sleeps = 0
    switch_requested = False
    orig_log = main.log

    def _wrapped_log(state: main.State | str, message: str) -> None:
        nonlocal consecutive_sleeps, switch_requested
        orig_log(state, message)

        if state == main.State.CHECK_QUEUE and "All marches busy. Sleeping" in message:
            consecutive_sleeps += 1
            if consecutive_sleeps >= limit:
                switch_requested = True
                actions.stop_event.set()
        elif (
            state in (main.State.SEARCH, main.State.DISPATCH)
            or "Active Tribe Mine located" in message
        ):
            consecutive_sleeps = 0

    main.log = _wrapped_log
    try:
        main.run_bot(dry_run=dry_run)
    finally:
        main.log = orig_log

    if switch_requested:
        # Re-arm F8 because main.run_bot() clears/unregisters hotkey in its finally block.
        actions.reset_kill_switch()
        actions.register_kill_switch()
        return "switch"

    return "stopped"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Viking Rise multi-account automated farming orchestrator."
    )
    parser.add_argument(
        "--csv",
        default="accounts.csv",
        help="Path to CSV with id,email,password columns (default: accounts.csv).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Forward --dry-run to main.run_bot() (verifies btn_march.png without marching).",
    )
    parser.add_argument(
        "--sleep-limit",
        type=int,
        default=3,
        help="Consecutive busy-queue sleeps before switching accounts (default: 3).",
    )
    parser.add_argument(
        "--loop",
        action="store_true",
        default=False,
        help="Repeat passes across the CSV continuously instead of a single pass.",
    )
    parser.add_argument(
        "--round-wait",
        type=float,
        default=300.0,
        help="Seconds to sleep between full passes when --loop is enabled (default: 300).",
    )
    parser.add_argument(
        "--switch-first",
        action="store_true",
        default=False,
        help="Switch to first CSV account before farming (default: farm open account first).",
    )
    parser.add_argument(
        "--test-switch-only",
        action="store_true",
        help="Test switching to the first switchable CSV account without farming.",
    )
    return parser.parse_args()


def _status_leaves_on_switch_screen(status: str) -> bool:
    """Return whether ``account_switcher.switch_to_account()`` stays in switch UI.

    Verified against ``account_switcher.py``:
    - ``'switched'``: reloads into main game HUD -> ``False``.
    - ``'already_logged_in'``: clicks ``confirm_blue`` back to SWITCH ACCOUNT -> ``True``.
    - ``'bad_email'`` / ``'bad_password'`` / ``'id_not_found'`` / ``'login_timeout'`` /
      ``'captcha_skipped'``: backtracks via ``back_arrow`` (up to 2x) / ``Esc``, leaving
      the webview or SWITCH ACCOUNT screen open rather than the main HUD -> ``True``.
    """
    return status in (
        "already_logged_in",
        "bad_email",
        "bad_password",
        "id_not_found",
        "login_timeout",
        "captcha_skipped",
    )


def run_multi_account(args: argparse.Namespace) -> None:
    """Execute the multi-account rotation workflow."""
    config.validate_config()
    vision.enable_dpi_awareness()
    accounts = account_switcher.load_accounts(args.csv)
    total = len(accounts)

    actions.reset_kill_switch()
    actions.register_kill_switch()

    initial_farm_ran = False
    captcha_count = 0
    max_captcha_count = account_switcher._load_int_env(
        "MAX_CAPTCHA_COUNT", MAX_CAPTCHA_COUNT
    )
    farmed_ids: list[str] = []
    already_logged_in_ids: list[str] = []
    failed_ids: list[tuple[str, str]] = []
    on_switch_screen = False
    round_num = 1
    limit = max(1, int(args.sleep_limit))

    def _on_captcha_detected() -> int:
        nonlocal captcha_count
        captcha_count += 1
        return captcha_count

    try:
        if not args.test_switch_only and not args.switch_first:
            print(
                "[MULTI] Farming currently open account first (default; launching game via main.run_bot() if needed)...",
                flush=True,
            )
            outcome = run_farm_until_busy(
                dry_run=args.dry_run,
                sleep_limit=limit,
            )
            if outcome == "stopped":
                print(
                    f"[MULTI] Halted by {config.KILL_SWITCH_KEY.upper()} or fatal guard during initial farm.",
                    flush=True,
                )
                return

            actions.reset_kill_switch()
            actions.register_kill_switch()
            initial_farm_ran = True
            on_switch_screen = False
            print(
                f"[MULTI] Initial farm hit {limit} consecutive busy sleeps; "
                f"starting sequential CSV pass ({total} account(s)).",
                flush=True,
            )

        while not actions.is_stopped():
            switched_in_round = 0

            for idx, entry in enumerate(accounts, start=1):
                actions.check_stop()
                print(
                    f"[MULTI] [Account {idx}/{total} | ID={entry.id}] Switching...",
                    flush=True,
                )
                status = account_switcher.switch_to_account(
                    entry,
                    already_on_switch_screen=on_switch_screen,
                    on_captcha_detected=_on_captcha_detected,
                )
                on_switch_screen = _status_leaves_on_switch_screen(status)

                if status == "already_logged_in":
                    already_logged_in_ids.append(entry.id)
                    print(
                        f"[MULTI] [Account {idx}/{total} | ID={entry.id}] Already logged in; advancing to next CSV row.",
                        flush=True,
                    )
                    continue

                if status in ("bad_email", "bad_password", "id_not_found", "login_timeout"):
                    failed_ids.append((entry.id, status))
                    print(
                        f"[MULTI] [WARNING] [Account {idx}/{total} | ID={entry.id}] "
                        f"Switch skipped ({status}); advancing to next CSV row.",
                        flush=True,
                    )
                    continue

                if status == "captcha_skipped":
                    failed_ids.append((entry.id, status))
                    print(
                        f"[MULTI] [WARNING] [Account {idx}/{total} | ID={entry.id}] "
                        f"hCaptcha not cleared within wait window ({captcha_count}/{max_captcha_count}); "
                        "skipping to next CSV row.",
                        flush=True,
                    )
                    continue

                if status == "captcha_blocked":
                    failed_ids.append((entry.id, status))
                    print(
                        f"[MULTI] [ERROR] Bot-checker appeared {captcha_count} time(s) "
                        f"(exceeds MAX_CAPTCHA_COUNT={max_captcha_count}); halting bot cleanly.",
                        flush=True,
                    )
                    return

                if status == "failed":
                    failed_ids.append((entry.id, status))
                    print(
                        f"[MULTI] [ERROR] [Account {idx}/{total} | ID={entry.id}] "
                        "switch_to_account() returned 'failed' (unknown screen state); "
                        "stopping cleanly.",
                        flush=True,
                    )
                    return

                if status != "switched":
                    failed_ids.append((entry.id, status))
                    print(
                        f"[MULTI] [ERROR] [Account {idx}/{total} | ID={entry.id}] "
                        f"Unexpected switch status {status!r}; stopping cleanly.",
                        flush=True,
                    )
                    return

                switched_in_round += 1
                farmed_ids.append(entry.id)

                if args.test_switch_only:
                    print(
                        f"[MULTI] --test-switch-only succeeded for ID={entry.id}.",
                        flush=True,
                    )
                    return

                print(
                    f"[MULTI] [Account {idx}/{total} | ID={entry.id}] Starting farm...",
                    flush=True,
                )
                outcome = run_farm_until_busy(
                    dry_run=args.dry_run,
                    sleep_limit=limit,
                )
                if outcome == "switch":
                    actions.reset_kill_switch()
                    actions.register_kill_switch()
                    print(
                        f"[MULTI] [Account {idx}/{total} | ID={entry.id}] "
                        f"{limit} consecutive busy sleeps hit; moving to next ID.",
                        flush=True,
                    )
                else:
                    print(
                        f"[MULTI] Halted by {config.KILL_SWITCH_KEY.upper()} or fatal guard during ID={entry.id}.",
                        flush=True,
                    )
                    return

            if not args.loop:
                print("[MULTI] Single pass complete.", flush=True)
                break

            if switched_in_round == 0:
                print(
                    "[MULTI] [WARNING] Full round completed with zero 'switched' farms; "
                    "stopping --loop to avoid an infinite loop.",
                    flush=True,
                )
                break

            round_num += 1
            print(
                f"[MULTI] Pass complete. Waiting {args.round_wait:.0f}s before round {round_num}...",
                flush=True,
            )
            actions.interruptible_sleep(max(0.0, args.round_wait))
    except actions.KillSwitchError:
        print(f"[MULTI] {config.KILL_SWITCH_KEY.upper()} kill-switch triggered.", flush=True)
    except KeyboardInterrupt:
        print("[MULTI] KeyboardInterrupt received.", flush=True)
    finally:
        print(
            f"[MULTI] Summary: initial_farm_ran={initial_farm_ran}, "
            f"farmed_ids={farmed_ids}, "
            f"already_logged_in_ids={already_logged_in_ids}, "
            f"failed_ids={failed_ids}, "
            f"captcha_count={captcha_count}",
            flush=True,
        )
        actions.unregister_kill_switch()
        print("[MULTI] Multi-account orchestrator exited cleanly.", flush=True)


if __name__ == "__main__":
    run_multi_account(parse_args())
