"""
calendar_retention.py -- how long Mealie's meal plan and Kanboard's tasks
keep past days. Anything older than the start of the month `months`
months ago is deleted: the default, 1, keeps last month and this month
(on Nov 28 that means Oct 1 onward). 0 keeps everything.

One household-wide setting shared by both calendars, the same as the
holiday country, set from either calendar's gear popover. Stored as
JSON in CALENDAR_SETTINGS_FILE (gitignored, read fresh on every call).

Runs as a daemon thread inside trigger_server.py: one purge a few
minutes after start, then once a day. Saving a new value from the
dashboard also purges right away. Only past dates are touched, never
today or later.
"""
import json
import threading
import time
from datetime import date

from config import CALENDAR_SETTINGS_FILE

ALLOWED_MONTHS = (0, 1, 2, 3, 6, 12)
DEFAULT_MONTHS = 1
STARTUP_DELAY = 300        # seconds; let Mealie/Kanboard finish starting
INTERVAL = 24 * 60 * 60    # seconds between purges

_lock = threading.Lock()   # one purge at a time (daily thread vs. a save)


def _load():
    try:
        with open(CALENDAR_SETTINGS_FILE) as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def get_retention_months():
    months = _load().get("retentionMonths", DEFAULT_MONTHS)
    return months if months in ALLOWED_MONTHS else DEFAULT_MONTHS


def set_retention_months(months):
    months = int(months)
    if months not in ALLOWED_MONTHS:
        raise ValueError(f"months must be one of {ALLOWED_MONTHS}")
    data = _load()
    data["retentionMonths"] = months
    with open(CALENDAR_SETTINGS_FILE, "w") as f:
        json.dump(data, f, indent=2)
    return months


def cutoff_date(months, today=None):
    """First day kept: the 1st of the month `months` months before
    today's month. None when months is 0 (keep everything)."""
    if not months:
        return None
    today = today or date.today()
    total = today.year * 12 + (today.month - 1) - months
    return date(total // 12, total % 12 + 1, 1)


def purge(months=None):
    """Deletes meals and tasks dated before the cutoff. Each calendar is
    purged separately, so one being down doesn't stop the other.
    Returns {"cutoff", "meals", "tasks", "errors"}."""
    import mealie_weekly_plan as mwp
    import kanboard_client as kbc

    months = get_retention_months() if months is None else months
    cutoff = cutoff_date(months)
    result = {"cutoff": cutoff.isoformat() if cutoff else None, "meals": 0, "tasks": 0, "errors": []}
    if cutoff is None:
        return result
    with _lock:
        try:
            result["meals"] = mwp.delete_mealplan_entries_before(cutoff)
        except Exception as e:
            result["errors"].append(f"meals: {e}")
        try:
            result["tasks"] = kbc.remove_tasks_due_before(cutoff)
        except Exception as e:
            result["errors"].append(f"tasks: {e}")
    errors = f"; errors: {'; '.join(result['errors'])}" if result["errors"] else ""
    print(f"calendar_retention: before {cutoff}: removed {result['meals']} meals, "
          f"{result['tasks']} tasks{errors}", flush=True)
    return result


def _loop():
    time.sleep(STARTUP_DELAY)
    while True:
        try:
            purge()
        except Exception as e:
            print(f"calendar_retention: purge failed: {e}", flush=True)
        time.sleep(INTERVAL)


def start():
    threading.Thread(target=_loop, name="calendar-retention", daemon=True).start()
