# Viking Rise Resource Gathering Bot — Project Workflow & Progress

**Last Updated:** 2026-12-14  
**Specification:** [Agents.md](file:///c:/Projects/Project/VR-bot/Agents.md)

---

## Milestone Progress Overview

| Milestone | Scope | Status | Key Files |
| :--- | :--- | :--- | :--- |
| **M1 — Eyes** | Folder structure, dependencies, config, `mss` + OpenCV vision, coordinate & vision verification tools | **Complete (Verified 0.89–0.99)** | `requirements.txt`, `config.py`, `vision.py`, `tools/get_coords.py`, `tools/test_vision.py` |
| **M2 — Hands** | Global `F8` kill-switch (`stop_event`), `interruptible_sleep`, `check_stop`, `human_click`, `click_template`, `toggle_map`/`open_search`/`press_escape`, `ensure_game_running`, `dismiss_ads`, `tools/test_actions.py` | **Complete (Verified)** | `actions.py`, `tools/test_actions.py`, `config.py` |
| **M3 — Core Loop** | Full FSM loop (`STARTUP` → `ENV_CHECK` → `CHECK_QUEUE` → `SEARCH` → `DISPATCH`), `--dry-run`, timestamped logging, `try/finally` shutdown | **Ready for Testing** | `main.py` |
| **M4 — Alerts** | Consecutive failure counter (3 failures) & optional n8n webhook alerts | **Not Started** | `actions.py`, `main.py`, `config.py` |
| **Phase 2 — Remote & n8n** | Local API/polling, live push notifications, remote start/pause/stop, dynamic priority config | **Planned (Future)** | TBD |

---

## Detailed Checklist

### Milestone 1: Eyes (Screen Capture & Template Matching)
- [x] Create `templates/` and `tools/` directories
- [x] Create `requirements.txt` (`mss`, `opencv-python`, `numpy`, `pydirectinput-rgx`, `keyboard`, `requests`, `rapidocr-onnxruntime`, `python-dotenv`)
- [x] Create `.env`, `.env.example`, and `.gitignore`, and validate settings on startup via `config.validate_config()`
- [x] Create `config.py` with `1920x1080` geometry, regions, `RESOURCE_PRIORITY`, `MARCH_RESOURCE_ORDER`, `TEMPLATES` map (including `btn_launch_game.png`, `btn_ok.png`, `btn_close_ad.png`, `search_lvl_10.png`, `btn_resume_search.png`), thresholds, and timers
- [x] Create `vision.py` with DPI awareness, `mss` region/screen capture, alpha-safe template loading, `TM_CCOEFF_NORMED` matching, and lazy `RapidOCR` `read_march_counter()`
- [x] Create `tools/get_coords.py` to interactively capture `MARCH_COUNTER_REGION` and `CENTER_ALERT_REGION` (`F9` corners)
- [x] Create `tools/test_vision.py` to verify template detection and regions non-destructively
- [x] Set up `.venv` and install dependencies
- [x] Capture and crop `.png` UI templates into `templates/` (`17` templates currently present; `btn_resume_search.png` optional/not yet added)
- [x] Capture `MARCH_COUNTER_REGION` & `CENTER_ALERT_REGION` in `config.py`
- [x] Verify all templates & static regions in `test_vision.py` (0.89–0.99 confidence)

### Milestone 2: Hands (Input Automation & Safety)
- [x] Implement `actions.py` with `pydirectinput-rgx` and `trajectory.py` (Fitts's Law + Minimum Jerk + Cubic Bezier curves, `HUMAN_MOUSE_ENABLED`, `MOUSE_SPEED_SCALE`, `35–85ms` click hold)
- [x] Add global `F8` kill-switch (`stop_event`), `check_stop()`, and `interruptible_sleep(seconds)`
- [x] Add humanized mouse actions: `human_move(target_x, target_y, target_width=60)`, `human_click(x, y, jitter=3, target_width=60)` (`ACTION_DELAY_MIN`–`ACTION_DELAY_MAX` pre-delay, `35–85ms` press/release, `0.15–0.35s` post-delay), `click_template(...)` (passing matched template width), and `click_center()`
- [x] Add keyboard shortcuts with randomized hold/release timing: `press_key(key)`, `toggle_map()` (`space`), `open_search()` (`s`), and `press_escape()` (`esc`)
- [x] Add Level 10 `+` click helper (`click_level_plus` targeting `btn_level_plus.png`)
- [x] Add startup & ad dismissal helpers: `ensure_game_running()` (warm-start skip + `VRLauncher.exe` HSV saturation check + 90s UI wait with 30s/10s fallback) and HUD-guarded `dismiss_ads(max_attempts=6)` (`btn_ok.png` → `btn_close_ad*.png` → `Esc`)
- [x] Create `tools/test_actions.py` to safely verify `F8`, `Space`, `S`, and `Esc` without dispatching marches
- [x] Verify `F8` kill-switch and keyboard shortcuts (`Space -> S -> Esc`) in `tools/test_actions.py`

### Milestone 3: Core Loop (State Machine)
- [x] Implement `main.py` Finite State Machine:
  - [x] Startup validation (`config.validate_config()`) and `STARTUP` (`ensure_game_running()`, `focus_game_window()`, `dismiss_ads()`)
  - [x] `ENV_CHECK`: verify `btn_search_icon.png`, run `dismiss_ads()` if HUD obscured, toggle map (`Space` + `2.5–3.5s`), fallback to `btn_world_map.png`
  - [x] `CHECK_QUEUE`: read `X/Y` march counter from `MARCH_COUNTER_REGION` via `RapidOCR` (with `marches_full.png` fallback at `0.90`, `QUEUE_CHECK_MIN`–`QUEUE_CHECK_MAX` sleep if full)
  - [x] `SEARCH`: `open_search()` (`S`) → `MARCH_RESOURCE_ORDER` rotation + `RESOURCE_PRIORITY` fallback → `_ensure_level_10()` → `btn_search_go.png` → `0.8s` wait → not-found if `msg_not_found.png` OR `btn_search_go.png` still visible → `Esc` + `180–300s` sleep if all fail
  - [x] `DISPATCH`: wait `1.0–1.3s` → poll `btn_gather.png` (`0.3s` up to `2.5s`; if missing, `Space` + `2.5s` reset to `ENV_CHECK` without advancing rotation) → `btn_create.png` (`0.8–1.2s`, 2-strike queue-full `QUEUE_CHECK_MIN`–`QUEUE_CHECK_MAX` sleep) → `btn_march.png` (`1.5–2.5s`)
  - [x] Add `--dry-run` CLI flag, `--max-cycles`, timestamped console logging, and `try/finally` clean shutdown on `F8` / `Ctrl+C`
- [ ] **User Action:** Run `.venv\Scripts\python.exe main.py --dry-run --max-cycles 1` to watch a safe full cycle before live run

### Milestone 4: Alerts & Reliability
- [ ] Track consecutive dispatch failures (`MAX_CONSECUTIVE_FAILURES = 3`)
- [ ] Send alert via n8n webhook (`N8N_WEBHOOK_URL`) when stuck / CAPTCHA suspected

---

## Progress Log

- **2026-12-14 (M1):**
  - Initialized project structure (`templates/`, `tools/`, `requirements.txt`).
  - Implemented Milestone 1 modules (`config.py`, `vision.py`) and tools (`tools/get_coords.py`, `tools/test_vision.py`).
  - Created `workflow.md` to track milestone progress across sessions.
  - Verified all 14 templates and `MARCH_COUNTER_REGION` / `CENTER_ALERT_REGION` at 0.89–0.99 confidence.
- **2026-12-14 (M2):**
  - Created `.venv` with Python 3.11.9 and installed all required packages.
  - Updated `config.py` with `VRLAUNCHER_PATH`, `btn_close_ad.png`, `btn_level_plus.png`, `btn_search_go.png`, `btn_create.png`, and Level 10 settings.
  - Implemented `actions.py` with `stop_event`, `check_stop`, `interruptible_sleep`, `human_click`, `click_template(..., retries=2)`, `press_key` (randomized hold/release), `toggle_map`, `open_search`, `press_escape`, `click_level_plus`, `ensure_game_running`, and `dismiss_ads(max_attempts=10)`.
  - Created `tools/test_actions.py` and verified `F8` kill-switch + `Space -> S -> Esc` shortcuts in-game.
- **2026-12-14 (M3):**
  - Implemented `main.py` with the 5-state FSM (`STARTUP`, `ENV_CHECK`, `CHECK_QUEUE`, `SEARCH`, `DISPATCH`), `--dry-run` mode, `--max-cycles`, timestamped state logging, and clean `try/finally` shutdown.
  - Registered `"launch_game": "btn_launch_game.png"` (threshold `0.80`) in `config.py` and updated `ensure_game_running()` in `actions.py` to poll up to 60s for `btn_launch_game.png`, verify mean HSV saturation `S >= 80` (skipping grey/disabled state), click it via `human_click`, and wait up to 90s (polling every 2.0s) for in-game UI (`btn_close_ad.png`, `btn_world_map.png`, or `btn_search_icon.png`) before dismissing ads.
  - Registered `"search_lvl_10": "search_lvl_10.png"` (threshold `0.85`) in `config.py` and updated `SEARCH` in `main.py` (`_ensure_level_10`) to skip `+` clicks when already Level 10 (with fixed-click fallback if `search_lvl_10.png` is missing).
  - Added `rapidocr-onnxruntime` to `requirements.txt`, implemented lazy cached `RapidOCR` + `read_march_counter()` in `vision.py`, upgraded `CHECK_QUEUE` in `main.py` to parse dynamic `X/Y` march queues (with `0.90` template fallback), and added a 2-strike `btn_create.png` safety net in `DISPATCH`.
  - Updated `dismiss_ads(max_attempts=6)` in `actions.py` with a main-HUD guard (`btn_search_icon.png` or `btn_world_map.png`) and `Esc` fallback (`0.7–1.0s` delay) so popups clear without triggering the Exit Game dialog, and wired it into `ENV_CHECK` in `main.py` before `toggle_map()`.
  - Added `python-dotenv` to `requirements.txt`, created `.env`, `.env.example`, and `.gitignore`, refactored `config.py` to load/validate `VRLAUNCHER_PATH`, `ACTION_DELAY_MIN`/`MAX`, `RESOURCE_PRIORITY`, and `MARCH_RESOURCE_ORDER`, wired `ACTION_DELAY` into `actions.py`, and implemented dispatch rotation + fallback priority in `main.py`.
  - Updated `SEARCH` post-search check in `main.py` to wait `0.8s` and treat either `msg_not_found.png` or `btn_search_go.png` remaining visible as NOT FOUND with signal-specific logging.
  - Updated `DISPATCH` in `main.py` to check for `btn_gather.png` immediately after the camera pan wait and skip the `(960, 540)` center click when the tile is already auto-selected.
  - Added `config.validate_config()` (`VALID_RESOURCES`, `VRLAUNCHER_PATH` `.exe`/existence check, `MARCH_RESOURCE_ORDER` 4-entry slice warning, `RESOURCE_PRIORITY` deduplication warning, `0 <= ACTION_DELAY_MIN <= ACTION_DELAY_MAX`, clean `SystemExit(1)`) and wired it at the start of `main.py` before the kill-switch listener.
  - Registered `"ok_button": "btn_ok.png"` (threshold `0.85`) in `config.py`, prioritized `btn_ok.png` → `btn_close_ad*.png` → `Esc` in `dismiss_ads()` (`actions.py`), and ensured HUD-safe recovery to `ENV_CHECK` on mid-action `SEARCH`/`DISPATCH` button misses.
  - Raised `btn_close_ad*.png` threshold to `0.88`, enforced immediate `return 0` in `dismiss_ads()` when the main HUD is clear, and added 60s in-transit same-resource search cycling in `main.py` (`last_dispatched_resource` / `last_dispatch_time`).
  - Removed the `(960, 540)` center-click fallback in `DISPATCH` (`main.py`); now polls `btn_gather.png` every `0.3s` for up to `2.5s` and aborts directly to `ENV_CHECK` (without advancing rotation) if missing.
  - Replaced per-resource cooldowns with an Inner City `Space` reset (`actions.toggle_map()` + `2.5s` wait) when `btn_gather.png` is missing in `DISPATCH`, returning to `ENV_CHECK` without advancing `MARCH_RESOURCE_ORDER`.
  - Updated `ensure_game_running()` and `wait_for_in_game_ui()` in `actions.py` to skip the loading-screen wait on warm starts, detect `btn_ok.png` and `btn_close_ad*.png` on cold starts, and trigger fallback `dismiss_ads()` after 30s (retrying every 10s).
  - Kept clean `DISPATCH` flow (`btn_gather.png` polling + `Space` reset if missing, keeping `"resume_search": "btn_resume_search.png"` in `config.py`), with micro-drag, `has_incoming_march_line()`, `read_popup_coords()`, `MARCH_LINE_PIXEL_THRESHOLD`, and `recent_targets` removed.
  - Added `QUEUE_CHECK_MIN` (10.0s) / `QUEUE_CHECK_MAX` (15.0s) to `.env`, `.env.example`, and `config.validate_config()` (`0 < min <= max`), updated `CHECK_QUEUE` and 2-strike `DISPATCH` sleeps in `main.py`, and removed 60s in-transit cycling from `SEARCH`.
  - Created pure-math `trajectory.py` (`Point2D`, `SampledPoint`, `fitts_duration`, `minimum_jerk`, `generate_human_trajectory`), added `HUMAN_MOUSE_ENABLED` / `MOUSE_SPEED_SCALE` (`0.5–2.0`) to `.env`, `.env.example`, and `config.validate_config()`, and integrated `human_move()`, `35–85ms` press/release `human_click()`, and template-width forwarding in `actions.py`.
  - Registered `"retry_button": "btn_retry.png"` (threshold `0.85`) in `config.py`, implemented `handle_network_error(max_retries=3, retry_wait=5.0)` in `actions.py` (halting cleanly via `stop_event.set()` after 3 failed attempts), guarded `dismiss_ads()` and every 2.0s poll tick of `wait_for_in_game_ui()` against network popups, and added `handle_network_error(max_retries=3)` at the top of `ENV_CHECK` in `main.py`.
  - Updated `TEMPLATE_THRESHOLDS["btn_level_plus.png"]` in `config.py` to `0.86` to prevent false matches on gray dialog panels.
  - Updated `dismiss_ads(max_attempts=6, allow_escape=True)` (capping `Esc` at 1 press per call and supporting `allow_escape=False`), updated `wait_for_in_game_ui()` to poll every `1.5s` without `Esc` during startup loading, upgraded `handle_network_error(max_retries=3, reconnect_timeout=25.0)` with persistent `_network_retry_count` and real-UI reconnection polling, and reset `actions._network_retry_count = 0` upon HUD confirmation in `ENV_CHECK`.
  - Added `SPINNER_REGION = (880, 460, 160, 160)`, `SPINNER_CHECK_INTERVAL = 2.0`, and `SPINNER_MAX_WAIT = 30.0` in `config.py`, implemented `capture_region()` and annular white-spoke detector `is_loading_spinner_visible()` in `vision.py`, added `wait_if_loading_spinner()` and pre-input spinner guards in `human_click()`/`press_key()` in `actions.py`, and guarded `ENV_CHECK`, `CHECK_QUEUE`, `SEARCH`, and `DISPATCH` in `main.py`.
  - Added Tribe Resource Center ("Tribe Mine") gathering: `TRIBE_MINE_MODE`, `TRIBE_MINE_RESOURCES`, `TRIBE_MINE_RECHECK_SECONDS`, `TRIBE_SCROLL_SETTLE_MIN`/`MAX`, `TRIBE_CARD_COORD_REGIONS`, and 3 tribe templates (`0.82`) in `.env`, `.env.example`, and `config.py`; `has_blue_coord_link()` in `vision.py`; `open_tribe_menu()`, `drag_scroll_down()` with 1.5–2.0s inertia settle delay, and `navigate_to_tribe_mine()` in `actions.py`; and strict 1-march `BotSession` state tracking in `CHECK_QUEUE` and `DISPATCH` in `main.py`.
  - Updated Tribe tab templates in `config.py` (`tribe_territory_active`/`_inactive`, `tribe_res_center_active`/`_inactive` at `0.82`) and `_ensure_tab_active()` in `actions.py` (`navigate_to_tribe_mine()`) to skip already-active tabs and click inactive variants or coordinate fallbacks.
  - Updated `TRIBE_CARD_COORD_REGIONS` in `config.py` (`(540, 580, 350, 240)`, `(970, 580, 350, 240)`, `(1400, 580, 350, 240)`), replaced `has_blue_coord_link()` with centroid-returning `find_blue_coord_link()` in `vision.py`, updated `drag_scroll_down(1140, 760 -> 260)` and `navigate_to_tribe_mine()` click/logging in `actions.py`, and added post-load `Esc` fallback (`elapsed >= 35.0s`, every `4.0s`) in `wait_for_in_game_ui()`.
  - Registered `"dispatch_troops": "btn_dispatch_troops.png"` (threshold `0.85`) in `config.py` and added the intermediate REINFORCEMENTS `"Dispatch Troops"` click + capacity-full `Esc` fallback in `handle_dispatch()` (`main.py`).
  - Lowered `btn_close_ad.png` (`CLOSE_AD_CONFIDENCE`) threshold to `0.78` in `config.py`, added `capture_full_screen()` in `vision.py`, and updated `wait_for_in_game_ui()` in `actions.py` to call `focus_game_window()` once and save a one-time `logs/startup_ad.png` screenshot at `elapsed >= 35.0s` before fallback `Esc` when `close_ad` hasn't matched.
  - Increased cold-start `GAME_LOAD_TIMEOUT` to `110.0s` and fallback `Esc` grace threshold (`esc_fallback_after`) to `50.0s` in `config.py` / `actions.py`, and conditioned Tribe Mine departure in `DISPATCH` (`main.py`) on a `1.8s` `btn_gather.png` check (continuing `gather -> dispatch_troops -> create -> march` when found, or pressing `Esc`, sleeping `0.7s`, setting `tribe_mine_occupied = True` with timestamp, and returning cleanly to `ENV_CHECK` when `View`/`Recall` is shown instead).
  - Registered `"recall": "btn_recall.png"` (`0.82`) and raised `"btn_gather.png"` threshold to `0.88` in `config.py` (with template-key resolution in `vision.py`), and updated `DISPATCH` (`main.py`) to poll `recall` vs `gather` every `0.3s` for `1.8s`: if `recall` is found or `recall.conf >= gather.conf`, or neither appears, closes card via `Esc` + `0.7s` and returns to `ENV_CHECK` with `tribe_mine_occupied = True`; only dispatches (`gather -> dispatch_troops -> create -> march`) when `gather` is confirmed with no `recall`.
  - Restricted `TRIBE_MINE_MODE` strictly to `{"hybrid", "off"}` across `.env`, `.env.example`, `config.py` (`validate_config()`), and `main.py` (`handle_check_queue()` / `handle_dispatch()`), removing `"only"` mode and all sleep-instead-of-search branches.
  - Lowered `btn_dispatch_troops.png` threshold to `0.78` in `config.py`; added `_wait_for_dispatch_troops()` (`3.5s` poll tracking `best_conf`), dropped-`Gather` retry (`0.8s`), pre-poll spinner check, `logs/tribe_dispatch_miss.png` capture + 2-layer `Esc` cleanup returning `ENV_CHECK` on miss, and removed `tribe_mine_occupied = False` reset on unreadable OCR fallback in `main.py`.
