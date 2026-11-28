tags: kanboard, backend, frontend

# Kanboard Task Board

Pre-alpha foundation for a task board: a calendar with Plan/View/Edit
modes over real tasks on the self-hosted Kanboard instance's "Tasks"
project -- the same philosophy as Mealie's meal planner (talk to the real
service's API directly, no separate local data store), deliberately kept
much simpler since this is a first pass.

(Called "Chores" in earlier builds of this feature -- `TASKS_PROJECT_NAME`
in `scripts/kanboard_client.py` is "Tasks" now, but
`get_or_create_tasks_project()` also checks `LEGACY_PROJECT_NAMES` for a
pre-existing "Chores" project so nothing created before the rename gets
silently orphaned in favor of a brand new, empty "Tasks" project.)

## How it works

- `scripts/kanboard_client.py` talks to Kanboard's JSON-RPC API
  (`POST {KANBOARD_URL}/jsonrpc.php`, HTTP Basic auth as user `jsonrpc`
  with the API token) the same way `scripts/mealie_weekly_plan.py` talks
  to Mealie's REST API -- plain `requests` calls, no SDK, token re-read
  from disk on every call (`get_auth()`) so a freshly-pasted token works
  without a restart.
- `scripts/trigger_server.py` exposes this over HTTP for the dashboard,
  same `TRIGGER_SECRET`-gated `/api/*`/`/data/*` pattern as every other
  integration in this repo.
- `js/kanboard.js` is the frontend: calendar (plan/view/edit), task
  create/done/edit/delete, a "Today's tasks" panel mirroring Mealie's
  meal-of-the-day, and an "assigned to" field per task.

A dedicated **"Tasks" Kanboard project** is auto-created
(`get_or_create_tasks_project()`) if one by that name (or the legacy
"Chores" name) doesn't already exist -- no project-picker UI, matching
how Mealie needs no household/mealplan picker either.

## Where this diverges from Mealie's calendar, and why

Mealie's calendar assumes one meal per day. A day of tasks can have
zero, one, or several, so:

- `plannedMap[iso]` is a **list** of `{id, title, done, assignee,
  startTime, dueTime}`, not a single object.
- Plan mode is NOT Mealie's multi-day "select a week, then preview" flow
  (that shape exists in Mealie because one meal gets chosen per day
  across a week). Here it's a single-step form on the one day you
  clicked: task name, optional from/until time, recurrence, submit, done.
- View and Edit both show a **list** of that day's tasks (each with its
  own done-toggle in View, its own edit/delete in Edit), not a single
  item.
- All three modes center on "the one day you clicked," so unlike Mealie
  (which needs `viewSelectedIso`/`editSelectedIso`/`lastPlanClickedIso`
  plus carry-over logic to hand a day across mode switches), Kanboard
  uses one shared `selectedIso` that's simply never cleared on mode
  switch -- no carry-over logic needed at all. Deliberately simpler, not
  an oversight.
- The day panel (`#kb-mode-panel`) IS Mealie's fixed/floating,
  drag-resizable `#mode-panel` shell, byte-for-byte -- same badge, same
  resize handle, same persisted height/width, same mode-switcher-on-
  badge-click behavior (`renderModePanel()`/`startModePanelResize()` in
  `js/kanboard.js` are near-verbatim copies of their `js/mealie.js`
  counterparts, just targeting `#kb-mode-panel` and their own
  `kanboard_modePanelHeight`/`Width` localStorage keys). The two panels
  are deliberately two separate elements/copies of the logic rather than
  one shared element or a shared core.js component: a shared *element*
  would risk one tab's stray render call landing in the other tab's
  panel (see the DOM-id-prefixing note above), and a shared *component*
  was more refactor/retest risk than this pass needed given there are
  only two consumers so far -- `css/dashboard.css`'s `#mode-panel,
  #kb-mode-panel { ... }` selector groups are what actually keep the two
  *looking* identical without duplicating that CSS.

## Task vs. Event -- reusing Kanboard's own color_id, not a new field

A Plan/Edit toggle lets a task be created/edited as a "Task" (chores,
errands) or an "Event" (date night, brunch -- anything the household
wants to put on the shared calendar that isn't a chore). This is
deliberately the lightest possible version: no new data model, no
attendees/location, just a visual distinction between two kinds of
calendar entry.

Implemented entirely with Kanboard's own native `color_id` task field,
which this project wasn't using before:
- `scripts/kanboard_client.py`'s `EVENT_COLOR_ID = "purple"` -- a task
  is left at Kanboard's own default color (never set explicitly); an
  event gets `color_id` set to this on create/update.
- `get_tasks_in_range()` reads it back as a derived `"type": "event"` or
  `"type": "task"` field, so callers (the frontend, the `.ics` feed)
  never need to know Kanboard's color internals, just the one string.
- `create_task()`/`create_recurring_tasks()`/`update_task()` all take an
  optional `task_type` ("task" by default). `update_task()` always sends
  `color_id` explicitly (unlike create, which omits it for a plain
  task) -- flipping an existing event back to a task needs an explicit
  color change either way, there's no "leave it as whatever it already
  was" case for an edit form that always submits full current values.
- Shown with a small &#x1F389; marker and a distinct color
  (`--color-event`) everywhere a task's title appears: the calendar grid,
  the View/Plan/Edit panels, and the subscribable `.ics` feed's event
  title (`_kanboard_task_event()` in `trigger_server.py`) -- so an event
  stands out the same way in every place a task would otherwise look
  identical to a chore.

## Schedule -- a toggle inside Plan mode, for several days at once

Plan mode has a second way to work, switched with a Quick Add /
Schedule toggle (`kb-plan-submode`). Both create the same thing -- a
Task or an Event on a day, through the same `/api/kanboard-create-task`
call. Quick Add is one day with the full options (repeat every N days,
weekly...); Schedule spreads single items across several selected days.

**Saved tasks & events** (stored as "chore buckets" by
`scripts/chore_buckets.py` -- the data and API names stayed, only the
people-facing name changed, since "bucket" read as a separate concept
from a task) are names worth not retyping: Sweeping, Trash, Date Night.
Both Quick Add's and Schedule's name boxes are the same type-ahead combo
(`savedComboHtml()`): typing suggests saved items with their Task/Event
tag; picking one fills in its type and any saved times (only into empty
time boxes). Any other name can just be typed -- there's no need to save
something first.

**Lives in the floating mode panel's header row, not the calendar
header.** The toggle only matters while Plan mode's panel is actually
open, so it sits next to the `mode-panel-badge` there instead of on
the calendar itself (visible in View/Edit too, where the toggle would
mean nothing) -- same change, same reasoning, as Mealie's identical
Schedule/Quick Add toggle (`docs/mealie.md`).

- **Day selection uses Mealie's week-block mechanic.** A click starts a
  7-day block, a click outside the selection adds another block, and a
  click on a selected day includes/excludes it (`scheduleDays`, an
  `{iso: included}` map, the same shape as Mealie's `weekSelection.days`,
  drawn with the same `.included`/`.excluded` day classes). This replaced
  an earlier one-day-per-click multi-select: adding a single day is
  Quick Add's job, matching Mealie's Schedule/Quick Add split.
  Clicking days during step 2 keeps the rows in sync (excluded days drop
  their row, newly included ones get a blank row) instead of being ignored.
- **Two steps in the same panel**: select days -> "Schedule N Days" ->
  each day (`scheduleDayHtml()`) gets one or more rows
  (`scheduleRowHtml()`), "+ Add" for another and a trash button to
  remove one: name combo, Task/Event radios, assignee combo, from/until
  times, and a "Save for next time" checkbox (on by default) that only
  shows while the typed name isn't saved yet. Blank rows are skipped.
  "Confirm & Create" creates one task per named row, then adds each new,
  ticked name to the saved list once (a new name used on three days is
  saved once). A name that matches a saved one case-insensitively is
  created with the saved spelling.
- **Auto Schedule pre-fills step 2** (`autoFillPicks()`). Each saved
  item's `perWeek` (gear popover, "Auto Schedule settings": 0, 1/2 or
  1-7) is placed that many times in each 7-day week of the selection
  (`scheduleWeeks()` cuts each unbroken run of selected days into 7s
  from its first day, which gives back the clicked blocks). Copies
  already on the calendar that week count toward the total, and the
  rest are spread evenly over the week's included days, choosing the
  spacing that keeps days least crowded. **1/2 = every other week**:
  placed once only if neither that week nor the 7 days before it has it
  (by title, case-insensitive) -- the week before can be one this same
  Schedule just filled, so a 3-week selection gets it in weeks 1 and 3.
  `buildSchedule()` fetches `/data/kanboard-range-tasks` from a week
  before the first block, since the month view may not cover it. The
  rows are only a suggestion: nothing is created until Confirm.
- **Typed values survive re-renders.** Row state lives in
  `schedulePicks[iso]` (a list of rows per day), and `snapshotScheduleFromDom()` copies the DOM
  back into it at the top of every `renderModePanel()` and before
  confirming -- so e.g. adding a saved item from the gear mid-schedule
  redraws the rows without wiping what was typed on other days.
- **Saved items have no assignee field** (`scripts/chore_buckets.py`) --
  explicitly requested: a chore is general, not tied to one person
  every time, so who's doing it is chosen fresh at placement time, the
  same way Reroll never locks in a particular assignee either.
- **Auto Schedule settings.** Each saved item can carry `perWeek`
  (0, 0.5 or 1-7; absent = 0), set from the gear popover's "Auto
  Schedule settings" list (`autoScheduleSettingsHtml()`, one select per
  item, saved on change via `/api/update-chore-bucket-per-week`, no full
  re-render so other boxes keep their edits). Schedule uses it, above.
- Saved items are managed in the gear popover's collapsible "Saved tasks
  & events" section (`savedItemsEditorHtml()`): rename and switch
  Task/Event in place (saved on change via `/api/update-chore-bucket`;
  names stay unique case-insensitively, and tasks already created keep
  their old title), delete, and add -- from the gear-icon Calendar Settings popover
  (`js/calendar-settings.js`), a Kanboard-only section gated the same
  `calendarKey === 'kanboard'` way `icalUrl()` already branches for its
  own feed path -- add/remove, same list-with-a-delete-button pattern
  this project already built once for Mealie's (since-removed)
  recipe-suggestion source list.
- **The panel now stays visible the whole time Plan mode is active**,
  even with nothing selected in either sub-mode -- it used to hide
  whenever no single day was `selectedIso`'d, which already couldn't
  work for Schedule (its selection is several days, not a single
  `selectedIso`), so Schedule was already special-cased to stay open
  via `scheduling = calendarMode === 'plan' && planSubMode ===
  'schedule'`. Quick Add now gets the same treatment for the toggle's
  sake: `visible = calendarMode === 'plan' || !!selectedIso`, with
  `planIdleBodyHtml()` filling the panel with a one-line hint
  ("Click a day...") whenever there's nothing selected yet. Closing
  the panel (`closePanel()`) resets whichever sub-mode's in-progress
  state exists (`selectedIso`, or `scheduleDays`/
  `schedulePicks`) but no longer forces a switch back to Quick Add --
  an earlier version of this had to, since only Quick Add's empty
  state used to hide the panel; now both sub-modes idle in place.
- **The panel's X hides the whole panel**, same as Mealie's:
  `closePanel()` sets `modePanelDismissed`, which `renderModePanel()`
  checks before anything else, and the next day click or mode switch
  clears it. The in-panel Cancel/Close round buttons call
  `closePanel(false)`, which only resets the selection.
- **Shared round buttons**: `roundBtn()` and the `ICON_*` glyphs live in
  `js/core.js`, so Mealie's mode-panel actions use the same
  ✓ / ▶ / ✕ / 🗑 buttons as Kanboard's.

## Recurrence: pre-materialized real tasks, not Kanboard's recurrence plugin

Kanboard's own recurring-task fields (`recurrence_status`/`trigger`/
`factor`/`timeframe`) only generate the *next* task when the current one
is closed in a specific column -- there's never more than one live task
for a series, which makes it impossible to show future occurrences on a
month calendar. Instead, planning a recurring task creates **N
independent real tasks up front**, each its own `createTask` call with
its own due date (`create_recurring_tasks()`) -- the same philosophy
Mealie uses for a "week" (N individual real mealplan entries; Mealie
itself has no concept of a week).

No series linkage is stored anywhere (no tags, no parent/child task
references) -- v1 treats every occurrence as fully independent the
moment it's created, so Edit and Delete only ever touch one occurrence,
the same as Mealie's Edit mode only ever touching one day. Editing or
deleting "the whole series" isn't a thing yet; re-running Plan later
creates more occurrences manually.

Default occurrence count for a recurring task is **8**, shown as an
editable field in the Plan form. "Every N days," "weekly," and "every N
weeks" are exposed as distinct radio options (matching how this was
asked for) but share one generator under the hood -- weekly is a fixed
interval of 7 days, "every N weeks" is `weeks * 7` with the count typed
in (this replaced an earlier fixed "every other week" option -- same
generator, just no longer hardcoded to N=2), both anchored to the day
you clicked.

Because creating up to ~8 tasks synchronously is fast, `/api/kanboard-
create-task` responds in the same request/response cycle -- no
background-job/poll infrastructure (`current_process`/`/data/status`)
like Mealie's commit flow needed for its slower recipe-creation +
shopping-list sync.

## Assigning a task to someone

The Plan form (and each row in Edit) has an "assigned to" combo box --
type to search existing people, or type a new name and it gets created,
the same "search existing, or create it on save" pattern as Mealie's
recipe combo box (`resolveNewRecipes()`), just for people instead of
recipes, and simpler: there's no separate `isNew` bookkeeping on the
frontend at all, since `get_or_create_person()` on the backend
(`scripts/kanboard_client.py`) handles the lookup-or-create itself from a
plain name string, nothing the frontend needs to pre-resolve.

"Person" means a real Kanboard user (`createUser`), so the task's real
`owner_id` reflects who it's assigned to if you open the real Kanboard
board -- not a tag or a note in the description. These users aren't
meant to ever log in: a random password and (assumed, unverified)
`disable_login_form: true` are the "don't actually function as a login"
signals. `js/kanboard.js` fetches the full list once per tab load
(`/data/kanboard-people` -> `loadPeople()`) for the combo's suggestions,
and refreshes it after any create/edit that included a name, in case it
was a new person.

## Setup

A Kanboard API token is required (`KANBOARD_TOKEN_FILE`, same read-fresh-
from-disk pattern as `MEALIE_TOKEN_FILE`), captured via the same
first-time setup wizard (`js/wizard.js`) as the Mealie token step --
`/data/setup-status` now also reports `kanboard_token_valid`, folded into
`setup_complete`.

## A real bug this already hit: trusting create*'s return value

`createProject` and `createUser`'s JSON-RPC results turned out not to
reliably be the new row's id -- on this install, `createTask` was
rejecting every task outright (`got False`) because `get_or_create_person()`
trusted `createUser`'s return value as the new user's id, and a wrong
`owner_id` fails Kanboard's own foreign-key check on create. Both
`get_or_create_tasks_project()` and `get_or_create_person()` now re-fetch
and look the row up by name/username afterward instead of trusting the
return value -- and `create_task()`'s error message, if `createTask`
still rejects something, now echoes back the exact params sent rather
than a bare "got False", so the next failure (whatever it turns out to
be) is diagnosable from the error popup alone.

That diagnostic immediately caught the next one: `createTask` still
rejected a well-formed request (`owner_id` now a confirmed-real user id)
with the same bare `False`. Kanboard's web UI only ever lets you assign a
task to a *member of that task's project* -- a brand new person created
by `get_or_create_person()` is a real user row, but was never added to
the one project this app creates tasks in, so assigning them likely fails
the same membership rule even though `owner_id` itself is valid.
`_ensure_project_member()` now calls `addProjectUser` before attaching a
new or existing person as `owner_id`, in both `create_task()` and
`update_task()`. Best-effort/silent on failure (wrong method name for
this Kanboard version, or already a member) -- this is a plausible fix
for a failure mode that's hard to fully confirm without the live
instance's exact version, not a verified-correct one yet.

**`date_due`'s format: confirmed against Kanboard v1.2.52's own source,
not assumed, after a first attempt that was actually wrong.** The real
story turned out to be more subtle than "pick the right format":

- `DateParser::getTimestamp()` (`app/Core/DateParser.php`) tries a list
  of format strings via PHP's `DateTime::createFromFormat()`, and plain
  ISO date (`'Y-m-d'`) is one of them -- so `_to_kb_date()`'s original
  `d.isoformat()` was correct all along. The apparent symptom (a newly
  created task's `date_due` coming back as "right now" instead of the
  requested day) wasn't Kanboard failing to parse the string -- it was
  `DateTime::createFromFormat('Y-m-d', ...)` only filling in the date
  fields the format mentions; since `'Y-m-d'` says nothing about time,
  hour/minute/second come out as whatever Kanboard's clock reads as
  "now". The actual calendar *day* was right the entire time -- this was
  misdiagnosed as broken because only the full timestamp was checked,
  not the date portion alone.
- A raw unix timestamp (int or numeric string) is **not** accepted --
  `createTask`/`updateTask` both reject it outright (bare `false`)
  before it reaches the date parser at all. `_to_kb_date()` briefly sent
  this (a regression introduced while chasing the misdiagnosis above)
  and has been reverted back to the plain ISO date string.
- The one thing that *was* a real bug: **Kanboard's container had no
  `TZ` set** (unlike Mealie's, which gets `TZ=${TIMEZONE}`), so it was
  almost certainly running in UTC while reading "now" to fill in that
  leftover time-of-day -- a real day-boundary mismatch risk right around
  local midnight. `docker-compose.yml`'s `kanboard` service now gets
  `TZ=${TIMEZONE}` too, matching Mealie.

All of this was confirmed empirically against the live instance (version
via `getVersion`, exact behavior via one-off `kanboard_client.rpc()`
calls over SSH) before landing the fix, rather than guessing another
format blind. A couple of real tasks got created with the wrong
date/time-of-day while diagnosing this -- worth deleting via Edit mode
if any are still sitting on the board (titles starting `diag-` are the
throwaway test ones from the SSH session, safe to delete outright).

**Final design: every write always sends an explicit date *and* time,
never a bare date.** A date-only write's "merges with Kanboard's own
current time" behavior is a real day-boundary risk right around local
midnight, so `_to_kb_datetime()` is now the *only* way any date field
gets written -- `_to_kb_date()`/date-only writes are gone entirely. A
task with no explicitly chosen time gets midnight (`NO_TIME = time(0,
0)`) as an explicit, unambiguous value instead of an implicit "whatever
time it happens to be." On the read side, `get_tasks_in_range()` treats
a due time of exactly `NO_TIME` as "no time was chosen" (shows nothing)
rather than as a real midnight deadline, so this convention stays
invisible to someone who never picks a time at all.

**The `TZ` env var confirmed NOT sufficient on its own -- Kanboard's
container parses naive datetime strings as UTC.** Empirically confirmed,
not theorized: a task planned for local midnight came back stored 6
hours off -- this device's exact UTC offset in October, not a random
drift, which rules out noise and confirms a real, consistent UTC
interpretation. Root cause: PHP reads its timezone from `date.timezone`
in `php.ini`, not automatically from the OS `TZ` variable the way Python
does, so the `docker-compose.yml` `TZ=${TIMEZONE}` addition alone doesn't
reach PHP's date functions. Fixed on this side instead of depending on
Kanboard's container config: `_to_kb_datetime()` now explicitly converts
the intended local time to its UTC equivalent (via `zoneinfo`, using the
same `TIMEZONE` from `scripts/config.py` everything else in this stack
already uses) *before* formatting the string Kanboard parses as UTC --
correct regardless of whether Kanboard's own timezone handling ever gets
fixed, since the conversion happens entirely on this side. The read path
(`_from_kb_datetime`'s `datetime.fromtimestamp()`) needed no change --
a Unix timestamp is an absolute moment in time, so it was already
converting back to local correctly; the bug was purely that the wrong
absolute moment got stored in the first place. Verified with an offline
simulation of the full write -> Kanboard-interprets-as-UTC -> read
round-trip before shipping this, not just reasoned about.

## Start/due times ("from" / "until")

The Plan form (and each row in Edit) has optional **From**/**Until**
`<input type="time">` fields, mapping onto Kanboard's real
`date_started`/`date_due` fields -- not a custom field, since Kanboard
already has two datetime fields per task that fit this naturally. Both
are optional and independent: a task can have neither (just a day, no
specific time), only a due time, only a start time, or both. For a
recurring task, the same from/until clock time applies to every
occurrence (`create_recurring_tasks()`'s `due_time`/`start_time`
params), only the date advances per occurrence.

`get_tasks_in_range()` returns `startTime`/`dueTime` as `"HH:MM"`
strings (or `null`) per task; `js/kanboard.js`'s `timeRangeLabel()`
renders that as "2:00 PM - 4:00 PM" / "From 2:00 PM" / "Until 4:00 PM" in
View, the daily "Today's tasks" panel, and next to each title in Plan's
"already on this day" preview list.

## Known gaps (intentional, for a later pass)

- No "edit the whole series," no skip-one-occurrence-without-deleting.
- `date_due`/`date_started`'s format is now confirmed (`'Y-m-d H:i'` --
  see "Final design" above); the `jsonrpc` auth username and
  `createUser`'s `disable_login_form` param are still unverified against
  the live instance's exact version.
- Resolved: Kanboard's container does NOT honor the `docker-compose.yml`
  `TZ` env var for its own date parsing -- confirmed by the 6-hour-exact
  offset, not guessed. Worked around entirely on this side (explicit
  UTC conversion in `_to_kb_datetime()`), so the `TZ` env var stays in
  `docker-compose.yml` as a reasonable general-purpose fix for whatever
  else in the container might read it, but nothing in this client
  depends on it anymore.
- `_ensure_project_member()`'s `addProjectUser` call is a plausible fix,
  not yet confirmed -- if assigning someone still rejects the task, that
  rules this theory out rather than confirming it.
- No visual distinction yet for "all tasks done" vs "something still
  open" on a calendar day beyond the task list itself.
