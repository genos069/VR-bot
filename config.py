"""Configuration for the Viking Rise resource gathering bot."""

import os
from pathlib import Path
import sys

from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Paths & Environment Loading
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"

load_dotenv(BASE_DIR / ".env")

VALID_RESOURCES: set[str] = {"gold", "stone", "lumber", "food"}
VALID_TRIBE_MINE_MODES: set[str] = {"off", "hybrid", "only"}
_DEFAULT_VRLAUNCHER_PATH: str = (
    r"C:\Program Files (x86)\Viking Rise\Launcher\VRLauncher.exe"
)
_DEFAULT_RESOURCE_PRIORITY: list[str] = ["gold", "stone", "lumber", "food"]
_DEFAULT_MARCH_RESOURCE_ORDER: list[str] = ["gold", "lumber", "stone", "food"]
_DEFAULT_TRIBE_MINE_RESOURCES: list[str] = ["gold", "stone", "lumber", "food"]


def _get_env_or_default(name: str, default: str) -> str:
    """Return environment value if key exists, else ``default``."""
    if name in os.environ:
        return os.environ[name].strip()
    return default


def _parse_float_safe(name: str, default: float) -> float:
    """Parse float for import-time initialization without raising."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


_BOOL_TRUE = {"1", "true", "yes", "on"}
_BOOL_FALSE = {"0", "false", "no", "off"}


def _parse_bool_safe(name: str, default: bool) -> bool:
    """Parse boolean for import-time initialization without raising."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    norm = raw.strip().lower()
    if norm in _BOOL_TRUE:
        return True
    if norm in _BOOL_FALSE:
        return False
    return default


def _validate_bool_env(name: str, default: bool, errors: list[str]) -> bool | None:
    """Parse and validate a boolean environment variable."""
    default_str = "true" if default else "false"
    raw = _get_env_or_default(name, default_str)
    norm = raw.lower()
    if norm in _BOOL_TRUE:
        return True
    if norm in _BOOL_FALSE:
        return False
    errors.append(
        f"[CONFIG ERROR] {name}={raw!r} must be a boolean (true/false) in .env."
    )
    return None


def _parse_resource_tokens(raw: str) -> list[str]:
    """Split, strip, and lowercase comma-separated resource tokens."""
    return [part.strip().lower() for part in raw.split(",") if part.strip()]


def _safe_initial_resources(name: str, default: list[str], *, dedupe: bool) -> list[str]:
    """Best-effort resource list for import time; strict checks run in validate_config()."""
    raw = os.getenv(name)
    if raw is None:
        return list(default)
    tokens = [t for t in _parse_resource_tokens(raw) if t in VALID_RESOURCES]
    if not tokens:
        return list(default)
    return list(dict.fromkeys(tokens)) if dedupe else tokens[:4]


def _validate_resource_env(
    name: str, default: list[str], errors: list[str]
) -> list[str] | None:
    """Parse and validate a comma-separated resource env var."""
    raw = _get_env_or_default(name, ",".join(default))
    entries = _parse_resource_tokens(raw)
    if not entries:
        errors.append(
            f"[CONFIG ERROR] {name} is empty in .env. "
            f"Valid options: {', '.join(sorted(VALID_RESOURCES))}."
        )
        return None
    invalid = [item for item in entries if item not in VALID_RESOURCES]
    if invalid:
        errors.append(
            f"[CONFIG ERROR] Invalid resource(s) in {name} in .env: "
            f"{invalid}. Valid options: {', '.join(sorted(VALID_RESOURCES))}."
        )
        return None
    return entries


def _validate_float_range(
    min_name: str,
    max_name: str,
    min_default: str,
    max_default: str,
    errors: list[str],
    *,
    allow_zero: bool = True,
) -> tuple[float, float] | None:
    """Parse and validate a numeric ``min <= max`` environment range."""
    raw_min = _get_env_or_default(min_name, min_default)
    raw_max = _get_env_or_default(max_name, max_default)
    val_min: float | None = None
    val_max: float | None = None

    try:
        val_min = float(raw_min)
    except ValueError:
        errors.append(
            f"[CONFIG ERROR] {min_name}={raw_min!r} is not a valid number in .env."
        )
    try:
        val_max = float(raw_max)
    except ValueError:
        errors.append(
            f"[CONFIG ERROR] {max_name}={raw_max!r} is not a valid number in .env."
        )

    if val_min is None or val_max is None:
        return None

    lower_ok = val_min >= 0 if allow_zero else val_min > 0
    cmp_sym = "<=" if allow_zero else "<"
    if not lower_ok or val_min > val_max:
        errors.append(
            f"[CONFIG ERROR] Invalid range in .env: require "
            f"0 {cmp_sym} {min_name} ({val_min}) <= {max_name} ({val_max})."
        )
        return None
    return val_min, val_max


def validate_config() -> None:
    """Validate .env configuration and exit cleanly on [CONFIG ERROR]."""
    global VRLAUNCHER_PATH, ACTION_DELAY_MIN, ACTION_DELAY_MAX, PRE_CLICK_DELAY
    global QUEUE_CHECK_MIN, QUEUE_CHECK_MAX, FULL_QUEUE_SLEEP
    global HUMAN_MOUSE_ENABLED, MOUSE_SPEED_SCALE
    global RESOURCE_PRIORITY, MARCH_RESOURCE_ORDER
    global TRIBE_MINE_MODE, TRIBE_MINE_RESOURCES, TRIBE_MINE_RECHECK_SECONDS
    global TRIBE_SCROLL_SETTLE_MIN, TRIBE_SCROLL_SETTLE_MAX

    errors: list[str] = []
    warnings: list[str] = []

    # 1. VRLAUNCHER_PATH
    launcher_path = _get_env_or_default("VRLAUNCHER_PATH", _DEFAULT_VRLAUNCHER_PATH)
    if not launcher_path:
        errors.append(
            "[CONFIG ERROR] VRLAUNCHER_PATH is empty. Please set it in .env."
        )
    elif not launcher_path.lower().endswith(".exe"):
        errors.append(
            f"[CONFIG ERROR] VRLAUNCHER_PATH must point to a .exe file "
            f"(got {launcher_path!r}). Please fix it in .env."
        )
    elif not os.path.isfile(launcher_path):
        errors.append(
            f"[CONFIG ERROR] VRLAUNCHER_PATH does not exist: {launcher_path!r}. "
            "Please update VRLAUNCHER_PATH in .env."
        )

    # 2. ACTION_DELAY_MIN / ACTION_DELAY_MAX and QUEUE_CHECK_MIN / QUEUE_CHECK_MAX
    action_delays = _validate_float_range(
        "ACTION_DELAY_MIN", "ACTION_DELAY_MAX", "0.15", "0.35", errors, allow_zero=True
    )
    queue_delays = _validate_float_range(
        "QUEUE_CHECK_MIN", "QUEUE_CHECK_MAX", "10.0", "15.0", errors, allow_zero=False
    )

    human_mouse = _validate_bool_env("HUMAN_MOUSE_ENABLED", True, errors)
    raw_speed = _get_env_or_default("MOUSE_SPEED_SCALE", "1.0")
    speed_scale: float | None = None
    try:
        speed_scale = float(raw_speed)
    except ValueError:
        errors.append(
            f"[CONFIG ERROR] MOUSE_SPEED_SCALE={raw_speed!r} is not a valid number in .env."
        )
    else:
        if not (0.5 <= speed_scale <= 2.0):
            errors.append(
                f"[CONFIG ERROR] MOUSE_SPEED_SCALE={speed_scale} must be between "
                "0.5 and 2.0 in .env."
            )

    # 3. MARCH_RESOURCE_ORDER (order preserved, repeats allowed, max 4)
    march_entries = _validate_resource_env(
        "MARCH_RESOURCE_ORDER", _DEFAULT_MARCH_RESOURCE_ORDER, errors
    )
    if march_entries is not None and len(march_entries) > 4:
        warnings.append(
            f"[CONFIG WARNING] MARCH_RESOURCE_ORDER has {len(march_entries)} entries; "
            f"only the first 4 entries will be used: {march_entries[:4]}."
        )
        march_entries = march_entries[:4]

    # 4. RESOURCE_PRIORITY (deduplicated preserving order)
    priority_entries = _validate_resource_env(
        "RESOURCE_PRIORITY", _DEFAULT_RESOURCE_PRIORITY, errors
    )
    if priority_entries is not None:
        deduped_priority = list(dict.fromkeys(priority_entries))
        if len(deduped_priority) < len(priority_entries):
            warnings.append(
                f"[CONFIG WARNING] Removed duplicate entries from RESOURCE_PRIORITY "
                f"-> {deduped_priority}."
            )
        priority_entries = deduped_priority

    # 5. Tribe Resource Center settings
    raw_tribe_mode = _get_env_or_default("TRIBE_MINE_MODE", "hybrid").lower()
    tribe_mode: str | None = None
    if raw_tribe_mode not in VALID_TRIBE_MINE_MODES:
        errors.append(
            f"[CONFIG ERROR] TRIBE_MINE_MODE={raw_tribe_mode!r} must be one of "
            f"{sorted(VALID_TRIBE_MINE_MODES)} in .env."
        )
    else:
        tribe_mode = raw_tribe_mode

    tribe_resources = _validate_resource_env(
        "TRIBE_MINE_RESOURCES", _DEFAULT_TRIBE_MINE_RESOURCES, errors
    )
    if tribe_resources is not None:
        deduped_tribe = list(dict.fromkeys(tribe_resources))
        if len(deduped_tribe) < len(tribe_resources):
            warnings.append(
                f"[CONFIG WARNING] Removed duplicate entries from TRIBE_MINE_RESOURCES "
                f"-> {deduped_tribe}."
            )
        tribe_resources = deduped_tribe

    raw_recheck = _get_env_or_default("TRIBE_MINE_RECHECK_SECONDS", "600")
    tribe_recheck: float | None = None
    try:
        tribe_recheck = float(raw_recheck)
    except ValueError:
        errors.append(
            f"[CONFIG ERROR] TRIBE_MINE_RECHECK_SECONDS={raw_recheck!r} is not a valid number in .env."
        )
    else:
        if tribe_recheck < 30:
            errors.append(
                f"[CONFIG ERROR] TRIBE_MINE_RECHECK_SECONDS={tribe_recheck} must be >= 30 in .env."
            )

    tribe_settle = _validate_float_range(
        "TRIBE_SCROLL_SETTLE_MIN",
        "TRIBE_SCROLL_SETTLE_MAX",
        "1.5",
        "2.0",
        errors,
        allow_zero=True,
    )

    for warn in warnings:
        print(warn, flush=True)

    if errors:
        for err in errors:
            print(err, file=sys.stderr, flush=True)
        raise SystemExit(1)

    assert action_delays is not None and queue_delays is not None
    assert human_mouse is not None and speed_scale is not None
    assert march_entries is not None and priority_entries is not None
    assert tribe_mode is not None and tribe_resources is not None
    assert tribe_recheck is not None and tribe_settle is not None
    delay_min, delay_max = action_delays
    queue_min, queue_max = queue_delays
    settle_min, settle_max = tribe_settle
    VRLAUNCHER_PATH = launcher_path
    ACTION_DELAY_MIN = delay_min
    ACTION_DELAY_MAX = delay_max
    PRE_CLICK_DELAY = (delay_min, delay_max)
    QUEUE_CHECK_MIN = queue_min
    QUEUE_CHECK_MAX = queue_max
    FULL_QUEUE_SLEEP = (queue_min, queue_max)
    HUMAN_MOUSE_ENABLED = human_mouse
    MOUSE_SPEED_SCALE = speed_scale
    MARCH_RESOURCE_ORDER = march_entries
    RESOURCE_PRIORITY = priority_entries
    TRIBE_MINE_MODE = tribe_mode
    TRIBE_MINE_RESOURCES = tribe_resources
    TRIBE_MINE_RECHECK_SECONDS = tribe_recheck
    TRIBE_SCROLL_SETTLE_MIN = settle_min
    TRIBE_SCROLL_SETTLE_MAX = settle_max


# ---------------------------------------------------------------------------
# Launcher & Process Names
# ---------------------------------------------------------------------------
VRLAUNCHER_PATH: str = (
    os.getenv("VRLAUNCHER_PATH", "").strip() or _DEFAULT_VRLAUNCHER_PATH
)
LAUNCHER_PROCESS_NAME: str = "VRLauncher.exe"
GAME_WINDOW_TITLE: str = "Viking Rise"
GAME_CLIENT_PROCESS_NAMES: tuple[str, ...] = ("VikingRise.exe",)
GAME_PROCESS_NAMES: tuple[str, ...] = ("VRlauncher.exe", "VikingRise.exe")

# ---------------------------------------------------------------------------
# Display & Screen Geometry (1920x1080 Borderless Windowed)
# ---------------------------------------------------------------------------
MONITOR_INDEX = 1
SCREEN_WIDTH = 1920
SCREEN_HEIGHT = 1080
SCREEN_CENTER_X = SCREEN_WIDTH // 2
SCREEN_CENTER_Y = SCREEN_HEIGHT // 2

# ---------------------------------------------------------------------------
# Static Screen Regions (mss format: {"top", "left", "width", "height"})
# ---------------------------------------------------------------------------
MARCH_COUNTER_REGION: dict[str, int] = {
    "top": 190,
    "left": 1785,
    "width": 90,
    "height": 55,
}

CENTER_ALERT_REGION: dict[str, int] = {
    "top": 270,
    "left": 450,
    "width": 1020,
    "height": 150,
}

SPINNER_REGION: tuple[int, int, int, int] = (880, 460, 160, 160)

# Tribe Resource Center card lower-half regions (x, y, w, h) at 1920x1080:
# Row 1 indices map 0 -> food, 1 -> lumber, 2 -> stone; Row 2 index 0 -> gold.
TRIBE_CARD_COORD_REGIONS: list[tuple[int, int, int, int]] = [
    (540, 580, 350, 240),
    (970, 580, 350, 240),
    (1400, 580, 350, 240),
]
TRIBE_ROW1_RESOURCES: tuple[str, str, str] = ("food", "lumber", "stone")

# ---------------------------------------------------------------------------
# Template Filenames (stored inside templates/)
# ---------------------------------------------------------------------------
TEMPLATES: dict[str, str] = {
    "launch_game": "btn_launch_game.png",
    "ok_button": "btn_ok.png",
    "close_ad": "btn_close_ad.png",
    "world_map": "btn_world_map.png",
    "marches_full": "marches_full.png",
    "search_icon": "btn_search_icon.png",
    "search_gold": "search_gold.png",
    "search_stone": "search_stone.png",
    "search_lumber": "search_lumber.png",
    "search_food": "search_food.png",
    "search_lvl_10": "search_lvl_10.png",
    "level_plus": "btn_level_plus.png",
    "search_go": "btn_search_go.png",
    "not_found": "msg_not_found.png",
    "gather": "btn_gather.png",
    "recall": "btn_recall.png",
    "dispatch_troops": "btn_dispatch_troops.png",
    "create": "btn_create.png",
    "march": "btn_march.png",
    "resume_search": "btn_resume_search.png",
    "retry_button": "btn_retry.png",
    "tribe_territory_btn": "btn_tribe_territory.png",
    "tribe_territory_active": "tab_tribe_territory_active.png",
    "tribe_territory_inactive": "tab_tribe_territory_inactive.png",
    "tribe_res_center_active": "tab_tribe_resource_center_active.png",
    "tribe_res_center_inactive": "tab_tribe_resource_center_inactive.png",
}

# ---------------------------------------------------------------------------
# Resource Priority Rotation & Level Settings (from .env)
# ---------------------------------------------------------------------------
RESOURCE_PRIORITY: list[str] = _safe_initial_resources(
    "RESOURCE_PRIORITY",
    _DEFAULT_RESOURCE_PRIORITY,
    dedupe=True,
)

MARCH_RESOURCE_ORDER: list[str] = _safe_initial_resources(
    "MARCH_RESOURCE_ORDER",
    _DEFAULT_MARCH_RESOURCE_ORDER,
    dedupe=False,
)

RESOURCE_TEMPLATES: dict[str, str] = {
    "gold": TEMPLATES["search_gold"],
    "stone": TEMPLATES["search_stone"],
    "lumber": TEMPLATES["search_lumber"],
    "food": TEMPLATES["search_food"],
}

TARGET_RESOURCE_LEVEL: int = 10
LEVEL_PLUS_CLICKS: int = 9  # Up to 9 clicks from Level 1 to reach Level 10
LEVEL_PLUS_CLICK_INTERVAL: tuple[float, float] = (0.08, 0.16)

# ---------------------------------------------------------------------------
# Vision / OpenCV Template Matching Settings
# ---------------------------------------------------------------------------
DEFAULT_CONFIDENCE: float = 0.80
CLOSE_AD_CONFIDENCE: float = 0.78
MATCH_GRAYSCALE: bool = False

# Optional per-template confidence overrides (defaults to DEFAULT_CONFIDENCE).
TEMPLATE_THRESHOLDS: dict[str, float] = {
    "btn_launch_game.png": 0.80,
    "btn_ok.png": 0.85,
    "btn_close_ad.png": 0.78,
    "btn_level_plus.png": 0.86,
    "search_lvl_10.png": 0.85,
    "marches_full.png": 0.85,
    "msg_not_found.png": 0.80,
    "btn_retry.png": 0.85,
    "btn_gather.png": 0.88,
    "btn_recall.png": 0.82,
    "btn_dispatch_troops.png": 0.85,
    "btn_tribe_territory.png": 0.82,
    "tab_tribe_territory_active.png": 0.82,
    "tab_tribe_territory_inactive.png": 0.82,
    "tab_tribe_resource_center_active.png": 0.82,
    "tab_tribe_resource_center_inactive.png": 0.82,
}

# ---------------------------------------------------------------------------
# Timers & Humanization (seconds / pixels)
# ---------------------------------------------------------------------------
LAUNCHER_STARTUP_WAIT: float = 15.0
LAUNCHER_BUTTON_TIMEOUT: float = 60.0
GAME_LOAD_TIMEOUT: float = 110.0
AD_DISMISS_MAX_ATTEMPTS: int = 5
AD_CHECK_INTERVAL: tuple[float, float] = (0.8, 1.4)

MAP_TRANSITION_DELAY: tuple[float, float] = (2.0, 3.0)
QUEUE_CHECK_MIN: float = _parse_float_safe("QUEUE_CHECK_MIN", 10.0)
QUEUE_CHECK_MAX: float = _parse_float_safe("QUEUE_CHECK_MAX", 15.0)
FULL_QUEUE_SLEEP: tuple[float, float] = (QUEUE_CHECK_MIN, QUEUE_CHECK_MAX)
NOT_FOUND_CHECK_DELAY: float = 0.5
ALL_EMPTY_SLEEP: tuple[float, float] = (180.0, 300.0)
CAMERA_PAN_DELAY: tuple[float, float] = (1.0, 1.2)

ACTION_DELAY_MIN: float = _parse_float_safe("ACTION_DELAY_MIN", 0.15)
ACTION_DELAY_MAX: float = _parse_float_safe("ACTION_DELAY_MAX", 0.35)
SPINNER_CHECK_INTERVAL: float = 2.0
SPINNER_MAX_WAIT: float = 30.0

# ---------------------------------------------------------------------------
# Tribe Resource Center ("Tribe Mine") Settings (from .env)
# ---------------------------------------------------------------------------
TRIBE_MINE_MODE: str = (
    os.getenv("TRIBE_MINE_MODE", "hybrid").strip().lower() or "hybrid"
)
TRIBE_MINE_RESOURCES: list[str] = _safe_initial_resources(
    "TRIBE_MINE_RESOURCES",
    _DEFAULT_TRIBE_MINE_RESOURCES,
    dedupe=True,
)
TRIBE_MINE_RECHECK_SECONDS: float = _parse_float_safe("TRIBE_MINE_RECHECK_SECONDS", 600.0)
TRIBE_SCROLL_SETTLE_MIN: float = _parse_float_safe("TRIBE_SCROLL_SETTLE_MIN", 1.5)
TRIBE_SCROLL_SETTLE_MAX: float = _parse_float_safe("TRIBE_SCROLL_SETTLE_MAX", 2.0)
PRE_CLICK_DELAY: tuple[float, float] = (ACTION_DELAY_MIN, ACTION_DELAY_MAX)
POST_CLICK_DELAY: tuple[float, float] = (0.6, 1.1)
KEY_PRESS_DELAY: tuple[float, float] = (0.4, 0.8)
MOUSE_MOVE_DURATION: tuple[float, float] = (0.08, 0.18)
HUMAN_MOUSE_ENABLED: bool = _parse_bool_safe("HUMAN_MOUSE_ENABLED", True)
MOUSE_SPEED_SCALE: float = _parse_float_safe("MOUSE_SPEED_SCALE", 1.0)
CLICK_JITTER_PX: int = 3

# ---------------------------------------------------------------------------
# Safety & Notifications
# ---------------------------------------------------------------------------
KILL_SWITCH_KEY: str = "f8"
MAX_CONSECUTIVE_FAILURES: int = 3
N8N_WEBHOOK_URL: str = ""
