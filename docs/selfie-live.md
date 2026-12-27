# Selfie Live

Hold Right Command for normal dictation. Tap Option + Right Command to start or stop Live. Hover over Selfie under the camera for activity, or click the character. The controls leave the target app focused.

![Selfie expressions](../art/selfie-island.gif)

## Faster turns and corrections

Live starts a tentative local transcript after 160 ms of silence in short speech. Resuming speech invalidates it. A recognized short command can end after 320 ms of quiet, ordinary speech after 700 ms and longer requests after 1.1 s. The 32 s buffer includes lead-in and silence. Split longer instructions into turns. Screen questions still need short audio. A requested app switch can happen during planning. Clicks wait for a complete plan and the current permission check.

Say **Wait** or **Подожди** to stop pending Live steps, or “Wait, actually, the other tab” to redirect. This works when exactly one other tab exists in the current browser window. It cannot undo a completed action or recall a request already handed to chat. Escape still stops the session.

## Teach a Live workflow

Press **⌘Space** and search for **Live workflows**, or choose **Workflows → Live workflows**. The same editor opens from **Widgets** and the Guide. Choose **Use example** to preview the research workflow or **New workflow** to start with an app. Add, remove or reorder steps and optionally summarize the final screen. Saving in the editor never executes a step. Select any saved workflow to rename it, change its actions, or choose **Delete** and confirm. The voice command appears under its name.

To teach by voice, start Live with **⌥ + Right ⌘**.

1. Say “Learn workflow research” or “Создай сценарий обзор”.
2. Demonstrate with Live voice commands, for example “Find the tab about neuroscience” followed by “Scroll to sources”. Each command acts immediately. Manual mouse and keyboard actions are not recorded.
3. Say “Finish workflow” or “Заверши сценарий”. Check the actions, then “Save workflow” or “Discard workflow” («Сохрани сценарий» or «Отмени сценарий»).
4. Say “Run workflow research with robotics” or “Запусти сценарий обзор с робототехникой”. Match by title or domain. “List workflows” shows saved names. “Delete workflow research” requires delete permission.

The local file live-workflows.json stores up to five steps per workflow, including app focus, with at most one variable tab topic. Labels, names and calculator expressions are saved literally. Avoid sensitive values. Replays recheck permissions and targets. If the target is ambiguous, execution stops. A missed outcome is never an instruction to repeat a click.

## Measuring responsiveness

Selflayer writes local timings to `~/Library/Application Support/com.antonvice.murmur/runtime.log`. The two Live duration fields omit speech and window titles.

- `speech_end_to_first_verified_ms` runs from the final voiced microphone buffer to the first action the native helper verified. This includes queueing and approvals.
- `dispatch_to_receipt_ms` covers the whole dispatched action turn, including planning. It starts later and can end later. Do not subtract these counters to estimate speech latency.

For a repeatable check, compare the same short command in the same window several times, keeping cold starts separate. Check the resulting scroll position or active tab. A model proposal alone is insufficient.

The early transcript and streaming approach draws on [Freefall’s early transcription](https://github.com/walidboulanouar/freefall/blob/main/src/freefall/audio/early.py) and [planner loop](https://github.com/walidboulanouar/freefall/blob/main/src/freefall/brain/loop.py). Selflayer uses its existing local models and Mac accessibility controls.

## Choosing permissions

Open the Selflayer menu → Keyboard Shortcuts → Settings. Finish any current recording before changing **Selfie Live · Autonomy**.

| Setting | Inspect and navigate | Write or press a button | Delete or close |
| --- | --- | --- | --- |
| Read only (default) | Allow | Block | Block |
| Ask for changes | Allow | Ask | Ask |
| Ask for deletes | Allow | Allow | Ask |
| Approve all | Allow | Allow | Allow |

A suggestion inferred from a different label always needs confirmation and is blocked in read-only mode. Each approval covers one pending action and expires after 30 seconds. Cancel skips that action and the rest of its plan. Stop Live cancels the session including queued speech. Navigation includes opening apps, selecting tabs, scrolling, focusing fields and using Calculator. A generic button can do more than its label suggests. Prefer **Ask for changes** over **Ask for deletes** on unfamiliar websites. Permissions govern Live actions only. They do not sandbox apps, scheduled workflows, Telegram, or direct keyboard shortcuts.

## Try it

1. Say “Open Calculator”, then “Seven plus five equals”. Check the number on the Calculator display.
2. In Chrome, ask “What can I click?” Try “Click the second one” on a harmless page. Changing tabs or changing the list invalidates the reference.
3. In **Ask for changes**, request a visible button. Check the app and proposed control, then choose **Allow once** or **Cancel**. When a click has no observable effect, Selfie stops the chain. A changed page is evidence of a UI transition only.
4. Enable **S1 cleanup** and **Adapt S1 to the active app** to use email or chat style in supported native apps. Code editors and terminals recognized by Selflayer bypass cleanup. Websites use the default style.

Selfie uses Accessibility first. It can highlight a unique text match in the foreground window with local OCR when screen recording access is available. Click that spot yourself. Secure fields and unsupported windows require manual interaction.

## Private Telegram agenda

The Hermes bridge answers “What do I have on the calendar today?”, “Что у меня в календаре завтра?” and “My agenda next 7 days” using calendars synced to macOS. The reply contains dates, times, and titles. Looking up an agenda needs Selflayer running, a connected private Telegram owner, a separate calendar grant, and Calendar access for Selflayer. Type `calendar:` in Punk Bar to check Mac access. The bridge cannot add or delete events.

Manage the extra grant locally with `python3 -B scripts/hermes_memory.py calendar-on` or `calendar-off`. Disconnecting memory revokes both. No prior Telegram task needs to be resumed to use the agenda.
