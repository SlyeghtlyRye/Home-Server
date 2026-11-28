import sys
import re
import json
import random
import uuid
import requests
from collections import defaultdict
from datetime import date, timedelta
from config import HOST_IP, MEALIE_TOKEN_FILE

MEALIE_URL = f"http://{HOST_IP}:9000"
HISTORY_FILE = "/root/scripts/meal_history.json"


def get_headers():
    """Reads the token fresh from disk on every call, rather than once at
    import time. This means: (1) the backend can start up even before a
    token exists yet (first-time setup wizard), and (2) a newly-pasted
    token takes effect immediately, no service restart needed."""
    with open(MEALIE_TOKEN_FILE) as f:
        token = f.read().strip()
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def get_week_range(which):
    start = date.today() if which == "current" else date.today() + timedelta(days=7)
    end = start + timedelta(days=6)
    return start, end


def canonical_week_start(d):
    days_since_sunday = (d.weekday() + 1) % 7
    return d - timedelta(days=days_since_sunday)


def list_name_for(start):
    return f"Week of {start.isoformat()}"


# Mealie never refuses a recipe whose name is already taken -- it just
# saves it under a new slug and shows it as "Name (1)", "Name (2)", ...
# That's how the library ended up with eight copies of Instant Pot Chili.
# So duplicates are caught here instead: names are compared with that
# " (N)" suffix stripped, case and whitespace ignored.
_COPY_SUFFIX = re.compile(r"\s*\(\d+\)\s*$")


def normalize_recipe_name(name):
    return " ".join(_COPY_SUFFIX.sub("", name or "").split()).casefold()


class DuplicateRecipeError(ValueError):
    def __init__(self, existing):
        self.existing = existing
        super().__init__(f'"{existing["name"]}" is already in your recipes.')


def find_recipe_by_name(name, summaries=None):
    key = normalize_recipe_name(name)
    if summaries is None:
        summaries = get_recipe_summaries()
    return next((r for r in summaries if normalize_recipe_name(r["name"]) == key), None)


def create_recipe(name):
    """Raises DuplicateRecipeError instead of creating a second copy of a
    recipe that's already in the library."""
    existing = find_recipe_by_name(name)
    if existing:
        raise DuplicateRecipeError(existing)
    resp = requests.post(f"{MEALIE_URL}/api/recipes", headers=get_headers(), json={"name": name})
    resp.raise_for_status()
    slug = resp.json()
    detail = requests.get(f"{MEALIE_URL}/api/recipes/{slug}", headers=get_headers())
    detail.raise_for_status()
    data = detail.json()
    return data["id"], data["name"]


def create_recipe_from_structured(name, ingredient_lines, instruction_steps, org_url=None):
    """Creates a brand-new Mealie recipe directly from already-structured
    data (plain ingredient line strings, plain instruction step strings)
    -- no scraping, no guessing at page structure. Used by
    recipe_suggest.py for TheMealDB-sourced suggestions, where the
    source data is already clean. Replaced an earlier version of this
    feature that scraped arbitrary blog URLs through Mealie's generic
    create/url endpoint -- confirmed repeatedly, live, to be fragile
    (slow-page timeouts, 400s on unparseable page structures, and a
    site's own homepage "succeeding" with placeholder junk content) in
    ways that simply don't apply when the data arrives pre-structured.

    Read-modify-write against the full recipe object, same pattern as
    sync_recipe_ingredients() above -- Mealie's recipe update endpoint
    expects the complete recipe body, not a partial patch."""
    recipe_id, _ = create_recipe(name)
    match = next((r for r in get_recipe_summaries() if r["id"] == recipe_id), None)
    detail = requests.get(f"{MEALIE_URL}/api/recipes/{match['slug']}", headers=get_headers())
    detail.raise_for_status()
    recipe = detail.json()

    recipe["recipeIngredient"] = [
        {
            "quantity": None, "unit": None, "food": None,
            "note": text, "isFood": False, "disableAmount": True,
            "display": text, "title": None, "originalText": text,
            "referenceId": str(uuid.uuid4()),
        }
        for text in ingredient_lines
    ]
    recipe["recipeInstructions"] = [
        {"id": str(uuid.uuid4()), "title": "", "text": text, "ingredientReferences": []}
        for text in instruction_steps
    ]
    if org_url:
        recipe["orgURL"] = org_url

    put_resp = requests.put(f"{MEALIE_URL}/api/recipes/{match['slug']}", headers=get_headers(), json=recipe)
    if not put_resp.ok:
        requests.delete(f"{MEALIE_URL}/api/recipes/{match['slug']}", headers=get_headers())
        raise RuntimeError(f"Mealie rejected the recipe update: {put_resp.status_code} {put_resp.text[:300]}")
    return recipe_id, name


def get_recipe_summaries():
    resp = requests.get(f"{MEALIE_URL}/api/recipes", headers=get_headers(), params={"perPage": -1})
    resp.raise_for_status()
    return resp.json()["items"]


def get_recipe_ids():
    return [(r["id"], r["name"]) for r in get_recipe_summaries()]


def get_recipe_detail(recipe_id):
    match = next((r for r in get_recipe_summaries() if r["id"] == recipe_id), None)
    if not match:
        raise ValueError(f"recipe {recipe_id} not found")
    resp = requests.get(f"{MEALIE_URL}/api/recipes/{match['slug']}", headers=get_headers())
    resp.raise_for_status()
    data = resp.json()
    ingredients = [
        ing.get("display") or ing.get("note") or ing.get("originalText") or "(ingredient)"
        for ing in (data.get("recipeIngredient") or [])
    ]
    instructions = [
        (step.get("text") or step.get("title") or "").strip()
        for step in (data.get("recipeInstructions") or [])
    ]
    return {
        "id": data.get("id"),
        "name": data.get("name"),
        "image": data.get("image"),
        "ingredients": ingredients,
        "instructions": [s for s in instructions if s],
    }


def create_mealplan_entry(entry_date, recipe_id):
    body = {
        "date": entry_date.isoformat(),
        "entryType": "dinner",
        "title": "",
        "text": "",
        "recipeId": recipe_id,
    }
    resp = requests.post(f"{MEALIE_URL}/api/households/mealplans", headers=get_headers(), json=body)
    if not resp.ok:
        print(f"  FAILED creating entry for {entry_date}: {resp.status_code} {resp.text}")
    resp.raise_for_status()


def get_mealplan_entries(start, end):
    resp = requests.get(
        f"{MEALIE_URL}/api/households/mealplans",
        headers=get_headers(),
        params={"start_date": start.isoformat(), "end_date": end.isoformat(), "perPage": 100},
    )
    resp.raise_for_status()
    return resp.json()["items"]


def get_planned_dates_in_range(start, end):
    entries = get_mealplan_entries(start, end)
    return sorted({e["date"] for e in entries})


def swap_meals(date_a, date_b):
    """Swaps (or moves, if one side is empty) the meals planned on two days.
    Deliberately mealplan-only -- it never touches the shopping list, since
    that list only ever grows (see add_recipe_to_list) and has no way to
    subtract a recipe's ingredients. Re-adding both recipes on every swap
    would silently double their ingredients for same-week swaps."""
    start, end = min(date_a, date_b), max(date_a, date_b)
    entries = get_mealplan_entries(start, end)
    by_date = {e["date"]: e for e in entries}
    entry_a = by_date.get(date_a.isoformat())
    entry_b = by_date.get(date_b.isoformat())
    recipe_a = (entry_a or {}).get("recipe") or {}
    recipe_b = (entry_b or {}).get("recipe") or {}

    if entry_a:
        delete_mealplan_entry(entry_a["id"])
    if entry_b:
        delete_mealplan_entry(entry_b["id"])
    if recipe_b.get("id"):
        create_mealplan_entry(date_a, recipe_b["id"])
    if recipe_a.get("id"):
        create_mealplan_entry(date_b, recipe_a["id"])

    return {
        "a": {"date": date_a.isoformat(), "recipeName": recipe_b.get("name")},
        "b": {"date": date_b.isoformat(), "recipeName": recipe_a.get("name")},
    }


def get_available_weeks(weeks_back=8, weeks_forward=12):
    today = date.today()
    range_start = canonical_week_start(today) - timedelta(weeks=weeks_back)
    range_end = canonical_week_start(today) + timedelta(weeks=weeks_forward) + timedelta(days=6)
    entries = get_mealplan_entries(range_start, range_end)
    weeks = {canonical_week_start(date.fromisoformat(e["date"])) for e in entries}
    weeks.add(canonical_week_start(today))
    return sorted(weeks)


def get_week_meals(week_start):
    week_end = week_start + timedelta(days=6)
    entries = get_mealplan_entries(week_start, week_end)
    by_date = {e["date"]: e.get("recipe") for e in entries}
    days = []
    for i in range(7):
        d = week_start + timedelta(days=i)
        iso = d.isoformat()
        recipe = by_date.get(iso) or {}
        days.append({"date": iso, "recipeId": recipe.get("id"), "recipeName": recipe.get("name")})
    return days


def delete_mealplan_entry(entry_id):
    resp = requests.delete(f"{MEALIE_URL}/api/households/mealplans/{entry_id}", headers=get_headers())
    if not resp.ok:
        print(f"  FAILED deleting entry {entry_id}: {resp.status_code} {resp.text}")
    return resp.ok


def delete_mealplan_entries_before(cutoff):
    """Deletes every meal plan entry dated before `cutoff` (a date). Used
    by calendar_retention.py. get_mealplan_entries() returns at most one
    page (100), so this repeats until a fetch comes back empty; the
    round cap stops a loop if Mealie ever refuses a delete. Returns how
    many were removed."""
    start = date(2000, 1, 1)
    end = cutoff - timedelta(days=1)
    removed = 0
    for _ in range(50):
        entries = [e for e in get_mealplan_entries(start, end) if e["date"] < cutoff.isoformat()]
        if not entries:
            break
        for e in entries:
            if delete_mealplan_entry(e["id"]):
                removed += 1
    return removed


def create_shopping_list(name, extras=None):
    body = {"name": name, "extras": extras or {}}
    resp = requests.post(f"{MEALIE_URL}/api/households/shopping/lists", headers=get_headers(), json=body)
    resp.raise_for_status()
    return resp.json()["id"]


def find_shopping_list(name):
    resp = requests.get(f"{MEALIE_URL}/api/households/shopping/lists", headers=get_headers(), params={"perPage": 100})
    resp.raise_for_status()
    for item in resp.json()["items"]:
        if item["name"] == name:
            return item["id"]
    return None


def delete_shopping_list(list_id):
    resp = requests.delete(f"{MEALIE_URL}/api/households/shopping/lists/{list_id}", headers=get_headers())
    if not resp.ok:
        print(f"  FAILED deleting list {list_id}: {resp.status_code} {resp.text}")


def add_recipe_to_list(list_id, recipe_id):
    body = [{"recipeId": recipe_id, "recipeIncrementQuantity": 1}]
    resp = requests.post(f"{MEALIE_URL}/api/households/shopping/lists/{list_id}/recipe", headers=get_headers(), json=body)
    if not resp.ok:
        print(f"  FAILED adding recipe {recipe_id}: {resp.status_code} {resp.text}")


def create_shopping_item(list_id, text, recipe_id=None):
    body = {"shoppingListId": list_id, "note": text, "checked": False, "isFood": False, "quantity": 1}
    if recipe_id:
        # This is the same recipeReferences shape Mealie sets on items it
        # generates from a recipe's own ingredients (see the grouping code
        # in trigger_server.py's _fetch_list_detail()) -- setting it on a
        # manually-typed item is what makes it show up filed under that
        # meal in the "By Meal" view instead of falling into "Other".
        body["recipeReferences"] = [{"recipeId": recipe_id}]
    resp = requests.post(f"{MEALIE_URL}/api/households/shopping/items", headers=get_headers(), json=body)
    if not resp.ok:
        raise RuntimeError(f"Mealie rejected the new item: {resp.status_code} {resp.text}")
    return resp.json()


def sync_recipe_ingredients(recipe_id, ingredient_texts):
    """Reconciles a recipe's ingredient list against a plain-text set --
    normally the current contents of that recipe's shopping-list group,
    after the user has added/removed items there by hand. Read-modify-
    write against the full recipe object: Mealie's recipe update endpoint
    expects the complete recipe body, not a partial patch, so this fetches
    it fresh, splices just the ingredient list, and PUTs the whole thing
    back otherwise untouched -- same pattern as syncthing_client.py's
    set_folder_paused()/set_rate_limits().

    Matching is by plain text (an ingredient's display/note/originalText,
    the same fallback chain get_recipe_detail() already uses to show
    ingredients) rather than structured quantity/unit/food -- a manually-
    typed shopping list item only ever has plain text, so there's nothing
    structured to match against symmetrically anyway. An existing
    ingredient whose text isn't in `ingredient_texts` is dropped (you
    removed it from the shopping list, so it comes out of the recipe
    too); a text with no matching existing ingredient is appended as a
    new plain-note one, the same kind of freeform entry Mealie's own UI
    creates when you type an ingredient without using its quantity/unit
    pickers.
    """
    match = next((r for r in get_recipe_summaries() if r["id"] == recipe_id), None)
    if not match:
        raise ValueError(f"recipe {recipe_id} not found")
    resp = requests.get(f"{MEALIE_URL}/api/recipes/{match['slug']}", headers=get_headers())
    resp.raise_for_status()
    recipe = resp.json()

    def ing_text(ing):
        return (ing.get("display") or ing.get("note") or ing.get("originalText") or "").strip()

    wanted = [t.strip() for t in ingredient_texts if t and t.strip()]
    wanted_set = set(wanted)
    existing = recipe.get("recipeIngredient") or []
    kept = [ing for ing in existing if ing_text(ing) in wanted_set]
    kept_texts = {ing_text(ing) for ing in kept}
    added = [
        {
            "quantity": None, "unit": None, "food": None,
            "note": text, "isFood": False, "disableAmount": True,
            "display": text, "title": None, "originalText": text,
            "referenceId": str(uuid.uuid4()),
        }
        for text in wanted if text not in kept_texts
    ]
    recipe["recipeIngredient"] = kept + added

    put_resp = requests.put(f"{MEALIE_URL}/api/recipes/{match['slug']}", headers=get_headers(), json=recipe)
    if not put_resp.ok:
        raise RuntimeError(f"Mealie rejected the recipe update: {put_resp.status_code} {put_resp.text[:300]}")
    return put_resp.json()


def delete_shopping_item(item_id):
    resp = requests.delete(f"{MEALIE_URL}/api/households/shopping/items/{item_id}", headers=get_headers())
    if not resp.ok:
        raise RuntimeError(f"Mealie rejected the delete: {resp.status_code} {resp.text}")


def set_shopping_item_checked(item_id, checked):
    resp = requests.get(f"{MEALIE_URL}/api/households/shopping/items/{item_id}", headers=get_headers())
    resp.raise_for_status()
    item = resp.json()
    item["checked"] = checked
    resp2 = requests.put(f"{MEALIE_URL}/api/households/shopping/items/{item_id}", headers=get_headers(), json=item)
    if not resp2.ok:
        raise RuntimeError(f"Mealie rejected the update: {resp2.status_code} {resp2.text}")
    return resp2.json()


def load_history():
    try:
        with open(HISTORY_FILE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_history(hist):
    with open(HISTORY_FILE, "w") as f:
        json.dump(hist, f)


def filter_recent(recipes, history, cutoff_days=7):
    cutoff = date.today() - timedelta(days=cutoff_days)
    kept = []
    for rid, name in recipes:
        last = history.get(rid)
        if last is None or date.fromisoformat(last) < cutoff:
            kept.append((rid, name))
    return kept


def preview_dates(dates, avoid_repeats=True, overrides=None):
    overrides = overrides or {}
    recipes = get_recipe_ids()
    history = load_history() if avoid_repeats else {}
    pool = filter_recent(recipes, history) if avoid_repeats else recipes

    # Planning over a day that already has a meal shouldn't silently
    # replace it -- confirmed as unwanted: selecting a range that
    # includes an already-planned day used to roll a brand new random
    # pick over it every time. Now it just keeps what's already there.
    # An explicit override still wins over the existing plan, same as it
    # already won over a fresh random pick.
    existing_by_date = {}
    if dates:
        for e in get_mealplan_entries(min(dates), max(dates)):
            recipe = e.get("recipe") or {}
            if recipe.get("id"):
                existing_by_date[e["date"]] = (recipe["id"], recipe.get("name", "(unknown)"))

    picks = []
    used_ids = set()
    for d in dates:
        d_iso = d.isoformat()
        if d_iso in overrides:
            rid = overrides[d_iso]
            name = next((n for i, n in recipes if i == rid), "(unknown)")
            picks.append({"date": d_iso, "recipeId": rid, "recipeName": name})
            used_ids.add(rid)
            continue
        if d_iso in existing_by_date:
            rid, name = existing_by_date[d_iso]
            picks.append({"date": d_iso, "recipeId": rid, "recipeName": name})
            used_ids.add(rid)
            continue
        candidates = [r for r in pool if r[0] not in used_ids]
        if not candidates:
            candidates = [r for r in recipes if r[0] not in used_ids]
        if not candidates:
            candidates = recipes
        rid, name = random.choice(candidates)
        used_ids.add(rid)
        picks.append({"date": d_iso, "recipeId": rid, "recipeName": name})
    return picks


def reroll_pick(target_date, avoid_repeats=True, exclude_ids=None):
    # Reroll intentionally ignores the "avoid repeats" history filter --
    # that setting shapes the initial week generation, but a manual reroll
    # on one day should just offer any recipe not already shown elsewhere
    # in the current preview, no history-based narrowing.
    exclude_ids = set(exclude_ids or [])
    recipes = get_recipe_ids()
    candidates = [r for r in recipes if r[0] not in exclude_ids]
    if not candidates:
        candidates = recipes
    rid, name = random.choice(candidates)
    return {"date": target_date, "recipeId": rid, "recipeName": name}


def commit_picks(picks):
    dates = sorted(date.fromisoformat(p["date"]) for p in picks)
    start, end = dates[0], dates[-1]

    date_set = {p["date"] for p in picks}
    existing = get_mealplan_entries(start, end)
    for e in existing:
        if e["date"] in date_set:
            delete_mealplan_entry(e["id"])

    history = load_history()
    for p in picks:
        create_mealplan_entry(date.fromisoformat(p["date"]), p["recipeId"])
        history[p["recipeId"]] = p["date"]
    save_history(history)

    by_week = defaultdict(list)
    for p in picks:
        wk = canonical_week_start(date.fromisoformat(p["date"]))
        by_week[wk].append(p)

    created_lists = []
    for wk_start in sorted(by_week.keys()):
        wk_picks = by_week[wk_start]
        list_name = list_name_for(wk_start)
        list_id = find_shopping_list(list_name)
        if not list_id:
            list_id = create_shopping_list(list_name, extras={"week_start": wk_start.isoformat()})
        for p in wk_picks:
            add_recipe_to_list(list_id, p["recipeId"])
        created_lists.append(list_name)

    cleanup_stale_lists()
    return {"lists": created_lists, "count": len(picks)}


def clear_dates(dates):
    dates = sorted(dates)
    date_strs = {d.isoformat() for d in dates}
    start, end = dates[0], dates[-1]
    entries = get_mealplan_entries(start, end)
    matching = [e for e in entries if e["date"] in date_strs]
    print(f"Clearing {len(matching)} of {len(entries)} entries in range ({start} - {end}) matching selected days.")
    for entry in matching:
        delete_mealplan_entry(entry["id"])

    weeks_touched = sorted({canonical_week_start(d) for d in dates})
    for wk_start in weeks_touched:
        wk_end = wk_start + timedelta(days=6)
        remaining = get_mealplan_entries(wk_start, wk_end)
        if not remaining:
            list_name = list_name_for(wk_start)
            list_id = find_shopping_list(list_name)
            if list_id:
                delete_shopping_list(list_id)
                print(f"Deleted shopping list: {list_name}")
    print("Done.")


def cleanup_stale_lists(days=21):
    resp = requests.get(f"{MEALIE_URL}/api/households/shopping/lists", headers=get_headers(), params={"perPage": 100})
    resp.raise_for_status()
    cutoff = date.today() - timedelta(days=days)
    removed = []
    for item in resp.json()["items"]:
        m = re.match(r"^Week of (\d{4}-\d{2}-\d{2})$", item["name"])
        if m:
            list_date = date.fromisoformat(m.group(1))
            if list_date < cutoff:
                delete_shopping_list(item["id"])
                removed.append(item["name"])
    return removed


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: preview DATES | clear-dates DATES | cleanup")
        sys.exit(1)

    cmd = sys.argv[1]
    if cmd == "preview":
        dates = [date.fromisoformat(d) for d in sys.argv[2].split(",")]
        picks = preview_dates(dates)
        print(json.dumps(picks, indent=2))
    elif cmd == "clear-dates":
        dates = [date.fromisoformat(d) for d in sys.argv[2].split(",")]
        clear_dates(dates)
    elif cmd == "cleanup":
        removed = cleanup_stale_lists()
        print("Removed:", removed)
    else:
        print("Unknown command.")
