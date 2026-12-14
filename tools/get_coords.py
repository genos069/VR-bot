"""Interactive helper to capture mss screen regions for config.py.

Usage:
    python tools/get_coords.py

Controls during capture:
    F9   Mark Top-Left corner, then mark Bottom-Right corner
    Esc  Cancel current capture
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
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

VK_F9 = 0x78
VK_ESCAPE = 0x1B


def get_cursor_pos() -> tuple[int, int]:
    """Return current physical cursor coordinates (x, y)."""
    pt = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def is_key_down(vk_code: int) -> bool:
    """Return True if the Windows virtual key is currently pressed."""
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk_code) & 0x8000)


def wait_for_key_release(vk_code: int) -> None:
    """Block briefly until the key is released to avoid duplicate triggers."""
    while is_key_down(vk_code):
        time.sleep(0.02)


def wait_for_corner(prompt: str) -> tuple[int, int] | None:
    """Display live mouse position until user presses F9 (or Esc to cancel)."""
    print(f"\n{prompt}")
    print("Move mouse to the target corner over Viking Rise and press F9 (Esc to cancel).")
    wait_for_key_release(VK_F9)
    wait_for_key_release(VK_ESCAPE)

    try:
        while True:
            x, y = get_cursor_pos()
            print(f"\r  Live cursor: ({x:4d}, {y:4d})   ", end="", flush=True)
            if is_key_down(VK_ESCAPE):
                wait_for_key_release(VK_ESCAPE)
                print("\nCancelled.")
                return None
            if is_key_down(VK_F9):
                wait_for_key_release(VK_F9)
                print(f"\n  Captured: ({x}, {y})")
                return x, y
            time.sleep(0.03)
    except KeyboardInterrupt:
        print("\nCancelled.")
        return None


def capture_region_interactive(region_name: str) -> None:
    """Guide the user through capturing Top-Left and Bottom-Right corners."""
    p1 = wait_for_corner(f"[{region_name}] Step 1/2: TOP-LEFT corner")
    if p1 is None:
        return

    p2 = wait_for_corner(f"[{region_name}] Step 2/2: BOTTOM-RIGHT corner")
    if p2 is None:
        return

    left = min(p1[0], p2[0])
    top = min(p1[1], p2[1])
    width = abs(p2[0] - p1[0])
    height = abs(p2[1] - p1[1])

    if width < 2 or height < 2:
        print(
            f"\nRegion too small ({width}x{height}). "
            "Please select two distinct corners."
        )
        return

    region = {"top": top, "left": left, "width": width, "height": height}
    print("\nCopy this into config.py:")
    print("-" * 50)
    print(f"{region_name}: dict[str, int] = {{")
    print(f'    "top": {top},')
    print(f'    "left": {left},')
    print(f'    "width": {width},')
    print(f'    "height": {height},')
    print("}")
    print("-" * 50)

    save_choice = input("Save a preview PNG to verify the crop? [y/N]: ").strip().lower()
    if save_choice == "y":
        preview_dir = ROOT_DIR / "tools" / "previews"
        preview_dir.mkdir(parents=True, exist_ok=True)
        frame, _, _ = vision.capture_screen(region=region)
        out_path = preview_dir / f"{region_name.lower()}.png"
        cv2.imwrite(str(out_path), frame)
        print(f"Saved preview image to: {out_path}")


def live_cursor_monitor() -> None:
    """Print live mouse coordinates until Esc or Ctrl+C."""
    print("\nLive cursor monitor (press Esc or Ctrl+C to stop)...")
    wait_for_key_release(VK_ESCAPE)
    try:
        while not is_key_down(VK_ESCAPE):
            x, y = get_cursor_pos()
            print(f"\r  Cursor: ({x:4d}, {y:4d})   ", end="", flush=True)
            time.sleep(0.03)
    except KeyboardInterrupt:
        pass
    wait_for_key_release(VK_ESCAPE)
    print("\nStopped.")


def print_monitor_info() -> None:
    """Print detected mss monitors for sanity checking resolution."""
    with mss.mss() as sct:
        print("Detected monitors (mss):")
        for idx, mon in enumerate(sct.monitors):
            marker = " <-- configured MONITOR_INDEX" if idx == config.MONITOR_INDEX else ""
            print(
                f"  [{idx}] {mon['width']}x{mon['height']} "
                f"at (left={mon['left']}, top={mon['top']}){marker}"
            )


def main() -> None:
    vision.enable_dpi_awareness()
    print("=== Viking Rise Region Coordinate Helper ===")
    print_monitor_info()

    while True:
        print("\nSelect an option:")
        print("  1. Capture MARCH_COUNTER_REGION")
        print("  2. Capture CENTER_ALERT_REGION")
        print("  3. Capture a custom region")
        print("  4. Live cursor coordinate monitor")
        print("  q. Quit")

        choice = input("Choice: ").strip().lower()
        if choice == "1":
            capture_region_interactive("MARCH_COUNTER_REGION")
        elif choice == "2":
            capture_region_interactive("CENTER_ALERT_REGION")
        elif choice == "3":
            custom_name = input("Region variable name (e.g. MY_REGION): ").strip()
            if custom_name:
                capture_region_interactive(custom_name.upper())
        elif choice == "4":
            live_cursor_monitor()
        elif choice in {"q", "quit", "exit"}:
            break
        else:
            print("Invalid choice.")


if __name__ == "__main__":
    main()
