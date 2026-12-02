# VaalAuras bug report logs

## Bug report template

1. Describe the issue as best as you can.
2. (Optional) Reproduction steps.
3. Attach a video (preferred) or a screenshot showcasing the issue.

Attach the VaalAuras session JSON from the same run when available. Save from
**Setup → Performance & Session → Save session log**, or choose
**Save log and quit** in the exit prompt. Save soon after reproducing the issue.
If possible, leave gameplay visible for five seconds to capture the next
HUD sample. Detection events work with the performance graph disabled.

VaalAuras saves up to 50 automatic incident reports across the session folders
under `logs/incidents`. The folder name uses the local launch time and date.
For example, a launch at 15:03 on 29 November 2026 uses
`session-1503-29112026`. Another launch in the same minute uses
`session-1503-29112026-2` if the first folder is still in use or contains
files. VaalAuras removes empty folders from previous sessions on launch.
Attach the JSON files that match the time of the issue. They contain the app
version, time, and failure details such as the affected slot or resource and
the active backend when available.
The files stay on the tester's machine until they share them.

Overlay and cooldown reports require a missing display for at least one
second during live gameplay. Resource OCR reports require two consecutive
five-second samples with at least five failures and an 80% failure rate in
each sample. Brief OCR misses and plausible values accepted by the app need
a tester report if they cause a visible problem. Backend failures, backend
fallbacks, and unhandled exceptions are recorded when detected. Native crash
dumps generate an incident when the tester next opens VaalAuras.

## How to triage a report

1. **Issue description.** Identify what the player expected, what they saw, and
   which part of the app was affected. For a skill, find its name and slot,
   then follow [overlay and cooldown checks](#overlay-missing-or-cooldown-absent).
   For a resource, find its name and compare the in-game and overlay values
   using the [resource checks](#wrong-stale-or-missing-resource-value).
   For slowdowns, errors, or crashes, start with [performance and failures](#performance-and-failures).
2. **Reproduction steps, if supplied.** Find the last step before the symptom
   and the first step that shows it. Look for nearby `status`, `area`, `screen`,
   or `overlay` changes. When steps are missing, use visible changes in the
   attachment or the player's approximate incident time to narrow the search.
3. **Video or screenshot.** In a video, note the playback time when the symptom
   begins, what the game HUD shows immediately beforehand, and whether the
   overlay recovers. A screenshot shows the visible state at one moment. To
   match either attachment to the [log timeline](#timeline), use a known clock
   time or a shared event such as an area transition. If several log events
   could match, state which interval you checked and what would confirm it.

In the triage summary, cite the relevant event kinds and `t_s` values, explain
what they show about the reported symptom, and flag any missing evidence that
prevents a diagnosis.

Start with `app_version`, `environment`, `gpus`, `monitors`, and `settings`. Settings
show the selected configuration at export. Use `backend` and `capture` events
to see what the app actually used and whether it fell back to another engine.
`active_engine` can be `Idle` if tracking ended before export.

## Timeline

`t_s` and sample `rel_s` are seconds since `session_started_utc`. Event `utc` is
the UTC clock time. Match the report time to nearby events, including those
just before the symptom. `events_overwritten` counts entries evicted from
the rolling history. `export_dropped` marks additional size-based omissions.
Recent records are retained. The JSON export is capped at 8,000,000 bytes.

## Overlay missing or cooldown absent

1. Check `status`, `overlay`, `area`, `screen`, and `capture`. `game_unfocused` means
   the game lacked focus. `gameplay_hud_blocked` means tracking is waiting
   for a usable gameplay HUD. `hideout_or_gray_skill_bar` is the automatic
   hideout rule. `manual_override` means the overlay was explicitly hidden.
2. Match `settings.skills.slots[].id` to `capture_layout` and `overlay_layout`.
   `skill_boxes` are detected capture regions. `unmapped_slots` lacked a
   matching HUD region. `cooldown_slots` lists the slots checked for a swipe.
   `glory_slots` are checked for a Glory meter instead. Check the slot's
   `enabled`, `cooldown`, `dynamic_cd`, and `detect_id` settings. `overlay_layout`
   shows which slots actually had a rendered tile.
3. Read `skill_cooldown` for that slot. `visual_dark` is the frame checker's
   signal. `native_swipe` is the tracker's observed swipe shape. `unmatched`
   can mean the ready-art baseline was missing or that the swipe pattern
   did not match. `tracker_active` means a cooldown swipe was latched.
   `display_signal` means the worker had timer or swipe data to publish.
   `skill_render` shows the indicators drawn per slot as `[swipe, text, glow]`.
   `skill_glory` records changes in dimming, whether the meter was readable,
   and whether it reached full. The percent is sampled at those transitions.
   The app observes the HUD. The log does not record button presses or
   establish whether the game accepted a cast.

## Wrong, stale, or missing resource value

Check `resource_calibration` for the labels and rows found in each search
zone. `capture_layout` lists the active strips and `overlay_layout` shows which
bars are displayed. `capture_box`, `skill_boxes`, and `resource_zones` are in
monitor-local pixels. `resource_strips` use `[top, bottom, left, right]` relative
to the search union, which can include skill regions as well as resource zones.

`hud_sample` summarizes the previous capture interval. A few `no_new_frame`
polls can be normal with DXcam. Sustained misses, especially with zero frames
or a watchdog recovery, point to capture trouble. `values` are the last kept
`[current, maximum]` pairs. `outcomes` lists `accepted`, `pending_confirmation`,
and `no_valid_pair` counts and the last candidate per resource. Compare the
candidate with `values`, `parse_fail_streaks`, and `last_accepted_age_s` before
troubleshooting the renderer.
A missing outcome can mean the crop was unchanged and reused. `export_snapshot`
shows the last kept values at save time. `display_age_s` follows the overlay's
freshness clock, which can be refreshed while a prior value is still held.

## Performance and failures

`samples_format` names the columns of `samples`. With the graph off, the log
still samples CPU, RAM, and available VRAM about every two seconds. A null
GPU percentage means it was not measured. Zero VRAM can also mean the
platform or backend could not report it. Use `performance_summary` and
`spikes_over_20ms` for worker stages and short spikes with the graph enabled.
Their counts refer to retained data. For errors, read `exception`, `error`, and
`frames` (`[source file, line, function]`) alongside the last backend and status.

If the app crashed before export, ask for `vaalauras_crash.log` in the logs
directory below. If the player already relaunched, also check
`vaalauras_crash.prev.log`. Match the crash timestamp to the reported incident.
Native crashes may have a thread dump without a timestamp. A crash file can
exist without a session JSON. The export embeds a bounded excerpt of the
current run's crash log when one is available.

- **Windows** `%LOCALAPPDATA%\VaalAuras\logs`
- **Linux** `$XDG_STATE_HOME/vaalauras/logs` (default `~/.local/state/vaalauras/logs`)

The session export includes hardware, monitor geometry, selected settings,
skill labels and bindings, and game resource values. It does not collect
screenshots, raw game chat, or typed keystrokes. Review exception text and
crash files for incidental paths or personal details before sharing.
