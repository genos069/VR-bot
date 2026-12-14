"""Verification tool to test template detection and regions without clicking.

Usage:
    python tools/test_vision.py
    python tools/test_vision.py --watch
    python tools/test_vision.py --template search_gold --save-debug
"""

from __future__ import annotations

import argparse
import ctypes
from pathlib import Path
import sys
import time

import cv2
import mss

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import config
import vision

VK_F8 = 0x77


def is_f8_pressed() -> bool:
    """Return True if F8 kill-switch is pressed."""
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(VK_F8) & 0x8000)
    except AttributeError:
        return False


def get_target_region(template_key: str) -> tuple[str, dict[str, int] | None]:
    """Return (region_label, region_dict_or_None) for a template key."""
    if template_key == "marches_full":
        return "MARCH_COUNTER_REGION", config.MARCH_COUNTER_REGION
    if template_key == "not_found":
        return "CENTER_ALERT_REGION", config.CENTER_ALERT_REGION
    return "FULL_SCREEN", None


def check_monitor_resolution() -> None:
    """Warn if the configured monitor resolution differs from config.py."""
    with mss.mss() as sct:
        if config.MONITOR_INDEX >= len(sct.monitors):
            print(
                f"[WARN] MONITOR_INDEX={config.MONITOR_INDEX} is invalid "
                f"(only {len(sct.monitors) - 1} monitor(s) found)."
            )
            return
        mon = sct.monitors[config.MONITOR_INDEX]
        if mon["width"] != config.SCREEN_WIDTH or mon["height"] != config.SCREEN_HEIGHT:
            print(
                f"[WARN] Monitor [{config.MONITOR_INDEX}] is {mon['width']}x{mon['height']}, "
                f"but config.py expects {config.SCREEN_WIDTH}x{config.SCREEN_HEIGHT}."
            )
        else:
            print(
                f"[OK] Monitor [{config.MONITOR_INDEX}] matches "
                f"{config.SCREEN_WIDTH}x{config.SCREEN_HEIGHT}."
            )


def select_templates(filter_value: str | None) -> dict[str, str]:
    """Return the subset of config.TEMPLATES matching --template if given."""
    if not filter_value:
        return config.TEMPLATES

    normalized = filter_value.strip().lower()
    selected = {
        key: fname
        for key, fname in config.TEMPLATES.items()
        if key.lower() == normalized or fname.lower() == normalized
    }
    if not selected:
        valid = ", ".join(config.TEMPLATES.keys())
        raise SystemExit(f"Unknown template '{filter_value}'. Valid keys: {valid}")
    return selected


def run_single_pass(
    templates_to_test: dict[str, str],
    threshold_override: float | None,
    save_debug: bool,
) -> None:
    """Run one detection pass across all selected templates and print a summary."""
    debug_canvas = None
    origin_x = 0
    origin_y = 0
    if save_debug:
        debug_canvas, origin_x, origin_y = vision.capture_screen(region=None)
        # Draw configured sub-regions for visual calibration.
        for label, reg, color in [
            ("MARCH_COUNTER_REGION", config.MARCH_COUNTER_REGION, (255, 200, 0)),
            ("CENTER_ALERT_REGION", config.CENTER_ALERT_REGION, (255, 128, 0)),
        ]:
            x1 = reg["left"] - origin_x
            y1 = reg["top"] - origin_y
            x2 = x1 + reg["width"]
            y2 = y1 + reg["height"]
            cv2.rectangle(debug_canvas, (x1, y1), (x2, y2), color, 2)
            cv2.putText(
                debug_canvas,
                label,
                (x1, max(20, y1 - 8)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                color,
                2,
            )

    header = (
        f"{'Key':<14} {'Template':<22} {'Region':<21} "
        f"{'Status':<16} {'Score':>7} {'Thresh':>7}  {'Center'}"
    )
    print(header)
    print("-" * len(header))

    for key, filename in templates_to_test.items():
        region_label, region = get_target_region(key)
        thresh = vision.get_threshold(filename, override=threshold_override)
        template_path = vision.resolve_template_path(filename)

        if not template_path.is_file():
            print(
                f"{key:<14} {filename:<22} {region_label:<21} "
                f"{'MISSING FILE':<16} {'-':>7} {thresh:>7.3f}  -"
            )
            continue

        try:
            res = vision.find_template(
                template_name=filename,
                region=region,
                threshold=thresh,
            )
        except ValueError as exc:
            print(
                f"{key:<14} {filename:<22} {region_label:<21} "
                f"{'SIZE ERROR':<16} {'-':>7} {thresh:>7.3f}  {exc}"
            )
            continue

        status = "MATCH" if res.found else "NO MATCH"
        center_str = f"{res.center}" if res.center else "-"
        print(
            f"{key:<14} {filename:<22} {region_label:<21} "
            f"{status:<16} {res.confidence:>7.3f} {thresh:>7.3f}  {center_str}"
        )

        if debug_canvas is not None and res.found and res.bbox is not None:
            bx, by, bw, bh = res.bbox
            dx = bx - origin_x
            dy = by - origin_y
            cv2.rectangle(debug_canvas, (dx, dy), (dx + bw, dy + bh), (0, 255, 0), 2)
            cv2.putText(
                debug_canvas,
                f"{key} ({res.confidence:.2f})",
                (dx, max(20, dy - 6)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (0, 255, 0),
                2,
            )

    if debug_canvas is not None:
        out_dir = ROOT_DIR / "tools" / "debug_output"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / "debug_capture.png"
        cv2.imwrite(str(out_file), debug_canvas)
        print(f"\nSaved annotated debug screenshot to: {out_file}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify Viking Rise template matching and static screen regions."
    )
    parser.add_argument(
        "-w",
        "--watch",
        action="store_true",
        help="Continuously poll every second (press F8 or Ctrl+C to stop).",
    )
    parser.add_argument(
        "-t",
        "--template",
        type=str,
        default=None,
        help="Test a single template key (e.g. search_gold) or filename.",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=None,
        help="Override confidence threshold for this test run.",
    )
    parser.add_argument(
        "--save-debug",
        action="store_true",
        help="Save an annotated screenshot to tools/debug_output/debug_capture.png.",
    )
    return parser.parse_args()


def main() -> None:
    vision.enable_dpi_awareness()
    args = parse_args()
    templates_to_test = select_templates(args.template)
    check_monitor_resolution()
    print()

    if not args.watch:
        run_single_pass(templates_to_test, args.threshold, args.save_debug)
        return

    print("Watch mode active. Press F8 or Ctrl+C to stop.\n")
    try:
        while not is_f8_pressed():
            run_single_pass(templates_to_test, args.threshold, args.save_debug)
            print()
            for _ in range(10):
                if is_f8_pressed():
                    break
                time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    print("Stopped watch mode.")


if __name__ == "__main__":
    main()
