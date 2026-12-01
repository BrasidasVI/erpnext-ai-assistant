# Voice Assistant for ERPNext

Status: the dictation box, recorder, local speech server and Send are built (local only, not hosted). The headless step
(Phase 2) works with the Claude CLI for testing. Quote review (Phase 5) creates leads and
draft quotations after Confirm. Other records are changed as described under Phase 9. What is left is in [TODO.md](../TODO.md).
Last updated: 2026-11-30

## Goal

A solo contractor runs ERPNext on his own server and uses it mainly on a tablet. He taps one
floating button, dictates into a text box, checks the text and hits **Send**. The system works out
the task and carries it out: capture a lead, build an estimate, explain the software or (later)
change records. He checks the result on the page itself.

An estimate is an ERPNext **Quotation**. No new estimate record type is needed.

## Decisions

- **Custom Frappe app in its own public repo**, installed beside stock ERPNext and Frappe. No fork.
  Business-specific changes go in a second, private app if they are ever needed.
- **Codex headless**, signed in with a ChatGPT workspace. No API key needed.
- **Bring your own AI credential**, so other people can use the app.
- **Text box and Send, with a built-in recorder.** Typing and third-party dictation apps work in the
  same box. The server never stores audio. The tablet keeps it only until its text is back.
- **Speech:** Whisper large-v3 (8-bit, faster-whisper) in its own container, behind the OpenAI
  `/v1/audio/transcriptions` interface. Server URL, model and key are in Dictation Settings, so
  OpenAI or Groq is a settings change; other paid services need a small adapter.
- **Nothing is acted on until Send.**
- **Auto is the only permission mode** once a task is defined.
- **Version checks run on version bumps, not on a schedule.**
- Code editing by voice is deferred (see the end).
- **One quote per job**, with an internal breakdown by item and by room. What the client sees is his choice.
- **Tax, rounding and layout** belong to the business and are set in ERPNext.
- **AI provider:** text has to go to one, or the assistant cannot work. Each business uses its own supported sign-in.
- **Transcripts are deleted once the review is confirmed.** They only lead to the records, which stay.

Working name: `erpnext-ai-assistant` (app module `desk_dictation`). Plans live in this repo: active ones
in `plans/`, finished ones in `plans/completed/`.

## Workflow

```text
1. Tap the button            it expands sideways into a text box, focused
2. Dictate                   with Record, or any Android dictation app or keyboard
3. Review                    he fixes the text, then taps Send
4. Research (read-only)      Codex determines the task and gathers context silently
     └─ needs more?          it ends its turn with a question; he answers; back to 4
5. Perform                   the app grants limited access and the task runs
     └─ lead or quotation    full-page dialog for review, then Confirm
6. Check                     the result is shown on its page; Next ... Done, or Finish all
```

## Architecture

```text
ERPNext + Frappe (stock, pinned tags)
└─ voice app: button, dialogs, task records, policy checks, writes
     ├─ speech server container (Whisper)
     └─ read-only gateway (in the app) <─ runner ─ AI CLI
          the runner asks for work, so it needs no open port
```

- **Platform:** `v16.61.0`, which needs Frappe >=16.60.0,<17. Do not build on `develop`.
- **Isolation:** the app runs inside Frappe's process and database, so a bad release of it can
  still break pages or migrations. Codex runs in a separate container, so its failure must not
  take ERPNext down.
- **No upstream edits.** Use Frappe hooks, the app's own record types and public APIs. Do not
  override ERPNext classes or methods.
- **Reach:** the button loads through Frappe's desk. It will not appear on separate front ends
  such as `/banking` or on website pages.
- **AI providers:** provider interface from the start, Codex adapter first, plus a fake adapter for
  tests. Credentials are encrypted, kept out of logs and the repo, and never shared between
  installations. An OpenAI API key adapter can follow.
- **Codex:** `codex exec --sandbox read-only --output-schema`.
- Tell anyone installing the app what data goes to their AI provider.

## Dictation and the text box

The dictation app types into the focused field. What each app can type into is poorly documented,
so Phase 0 tests it on the actual tablet. Until those results are in, build the box to these rules:

- A plain multi-line `<textarea>` in the main page. No rich-text editor, `contenteditable`, iframe
  or closed shadow root. Not a password, number, phone, email or search field.
- Has a visible label. Focus it on the tap that opens it.
- Accept text however it arrives (typed, inserted, pasted) and read the value on **Send**. Do not
  depend on key presses. Do not reformat, replace or rebuild the box while text is arriving.
- Normal paste must work: Wispr Flow copies to the clipboard if insertion fails.
- A second dictation must add to the box, not replace it.
- The button can be moved and starts at bottom left, because Wispr Flow's bubble defaults to the
  right edge. It must not cover Save, Confirm or the review bar.
- Save the text as it changes, so it survives closing the app. Empty text cannot be sent.

Wispr Flow documents that it skips password, card, numeric and phone fields. So in the quote
dialog, dictated changes go through this text box ("change the third line to 12"). Do not rely on
dictating into quantity, price or phone fields.

Dictation apps may rewrite words or numbers, and the mod never sees the audio. Codex matches
near-miss names against ERPNext and asks when unsure. The recorder sends the names in Dictation
Settings as a glossary sentence, because a bare list of names had no effect in testing. The user should turn off training on his
dictations and add client and product names to the app's dictionary.

### Recording

- Records until a minute of silence (at most an hour), and transcribes as it goes in pieces cut at pauses.
- Silence is judged by level above the background noise, and by a minute of pieces without words, so a
  noisy site does not keep it running.
- Each piece is stored in the browser (IndexedDB) as it is recorded and deleted once its text is back.
  Without a signal it waits and retries; after a reload or crash it is picked up again.
- The screen is kept awake. A browser may still stop recording when the tablet is locked or the app is
  in the background: check on the tablet.

### Candidate apps

| App | Text entry | Cost as listed | Notes |
|---|---|---|---|
| Wispr Flow | Floating bubble | Free 3,000 words/week on Android; Pro $15, or $12 billed annually | Tablet not optimized; online; 5-minute limit; trains by default for new users |
| Superwhisper | Floating button | Free; Pro price unclear, possibly $8.49/month | 3,000 free words of Pro features |
| Aqua Voice | Floating button | 2,000 free words; about $12, or $10 billed annually | Browsers listed as supported; online |
| Typeless | Not confirmed | Free weekly allowance; $30, or $12 billed annually | Personal dictionary on Free |
| Gboard | Keyboard | Free | Baseline |
| FUTO Keyboard / Voice Input | Keyboard (Voice Input not confirmed) | One-time license | Fully offline |

Willow Voice had only a waitlist for Android. Read 2026-11-28; check current limits before testing.

Wispr Flow, Superwhisper and Aqua use accessibility access. Wispr Flow says it reads on-screen
content, so it could see client records. Check each app's privacy settings.

## Interface conventions

Match Frappe v16's current look, so the app blends in:

- **Components:** Espresso, through `frappe.ui.button`, `badge` and `alert`. `btn-*` and
  `indicator-pill` are the old set. Solid is for the main action only.
- **Tokens, never fixed colors:** `--surface-*`, `--ink-*`, `--outline-*`, `--spacing` (4 px steps),
  `--radius*`, `--shadow-*`, `--text-*`. Dark mode then works without extra rules.
- **Fields:** `frappe.ui.FieldGroup`, so links, currency and dates behave as in forms.
- **Pages:** `frappe.ui.make_app_page`, with actions in the page header. Cards use `frappe-card`.
- **Icons:** Lucide names through `frappe.utils.icon`.
- **Touch:** Frappe's 28-32 px controls are raised to 44 px when `pointer: coarse`.
- **Layers:** the box is 1060: above dialogs (1050), below toasts (2000). It stays inside
  `.main-section` and above the phone tab bar.
- **Text:** sentence-case labels, all through `__()`. Tabs, 110 columns.
- **Branding** (company name, logo, colors) belongs in site settings, never in this repo.

## Routing

- Runs only after **Send**, on the text he sent.
- Codex infers the task type. A lead or estimate request is classified and extracted in one call.
- One dictation can produce several tasks, shown as a checklist.
- The transcript decides the task. The open page is not assumed to be relevant.
- Screen context (page, record ID, unsaved values) is captured when the box opens. Codex
  fetches it with `get_screen_context` only when the words need it ("this", "her").
- Names spoken in the transcript override the open page.
- On a review page, related instructions apply to that draft. Unrelated ones start a new task.
- If Codex needs more, it ends its turn with a question instead of guessing. He answers in the same
  box. The question and state are saved on the Task, so he can answer later.
- Unsupported requests are saved and marked "not available".

## Data and permissions

### Research mode (read-only)

- Codex may read anything the dictating user can read, without prompts.
- Never readable: passwords, API tokens, `site_config.json`, encryption keys.
- Access goes through a gateway in the app, which reuses Frappe's MCP read tools: record type search,
  schema, list, count and get, plus `get_screen_context`, the manual and
  `make_pdf`. No other write or method tool exists in it.
- `make_pdf` is the one exception to read-only: it attaches a private PDF to an existing record that the user
  can read, print and change. At most 5 per dictation, only for new dictations, never a change to a field.
- Each task gets a random grant that lasts 6 minutes and ends with the task. Calls run as the person
  who dictated, in a read-only database transaction. No user API key is stored.
- The runner can reach ERPNext only with its own token and the grant. On the laptop, its container's
  network must allow only the gateway and the AI provider.
- ERPNext and Frappe source are mounted read-only, without site files.
- Send likely client matches and relevant catalog items up front to reduce round trips.
- Frappe's MCP server is on by default on new sites and can write. Turn it off (System Settings > AI
  Agents). The gateway does not need it.

### Perform mode

- No permission prompts. The server, not Codex, grants write access limited to the task's actions,
  records and fields, with a short expiry. Each task gets its own grant.
- Codex stops if it needs more than the grant, or if the record changed after it was read.
- Expose specific actions, not a generic method call.

| Never performed automatically | Behavior |
|---|---|
| Send, submit, cancel, delete, record a payment | Prepare it and open the page; he taps the real button |
| Create a Lead or Quotation from dictation | Full-page dialog, then **Confirm** |
| Read secrets, change code, change permissions | Not available |

## Build estimate

One room at a time: fill in or dictate, review, confirm, next room.

- The **Room Checklists** tile on the desktop apps screen opens a room-type picker. **Open checklist** takes
  the user to the editable room form.
- **Build estimate** grows the box to show a room's topics: tabs for the room type, tabs for its sections,
  and short bullets as reminders. The open tab tells the assistant what kind of room it is.
- **Open room form** copies the selected template into a private, blank walkthrough without queuing AI. The
  form keeps all sections on one page and saves answers as they are typed or selected from the template choices.
  **Dictate answers** adds to the same room. Unfinished rooms reopen from My Tasks.
- **Edit topics** changes them in place and stops the microphone. Each topic is a Room Question record.
  Rooms already dictated keep their own copy. Topics stay readable without a signal.
- The assistant files what was said under the topics and ignores other people and side talk. Topics not
  mentioned stay blank. A number that was not said is flagged.
- **Review Room** shows every topic with **To verify** and **N/A**. Dictating there changes only what is
  said, with Undo. **Confirm room** adds it to a new or open estimate (a Quote Draft).
- Only then are the reviewed answers turned into unpriced quote lines. Items to verify are listed on the
  estimate as "not a firm price yet". Room records are internal and never printed on the quote.
- **House rules** are Estimate Rule records: plain words that go with every task, and optionally a check in
  code (countertop quartz -> sink mount undermount) that fills a blank and flags a conflict. Not a skill,
  because an AI may not load one, and records work with any provider.
- Room types, topics and rules belong to the site, never to this repo (`dev/load-rooms.sh`).

Not built: the internal breakdown by item and by room (lines carry the room only in their text),
photos and sketches on a room, job codes linked to ERPNext, reopening a confirmed room, prices
from measurements.

## Quote intake

| Outcome | Result after Confirm |
|---|---|
| Lead only | Lead |
| Lead and estimate | Lead and draft Quotation |
| Existing client | Draft Quotation for that client |

- Codex infers whether an estimate is wanted. ERPNext matching decides whether the client exists;
  uncertain matches are asked about in the dialog.
- He can switch the outcome during review without losing data.
- Rates come from ERPNext price lists, never from the model. Missing contact details, quantities
  and prices stay blank and flagged. Never guess.
- Quotation lines need a name, quantity and unit. A catalog item is optional.
- A Quotation can be addressed to a Lead. ERPNext creates the Customer when it becomes a
  Sales Order.

### Full-page dialog

- Backed by a saved Quote Draft with its own URL, so a refresh or a day's delay loses nothing.
- Landscape: sent text and questions on the left, contact and lines on the right. Portrait: stacked.
- Large tap targets, one card per line item.
- Edit by hand or dictate a change through the text box. For dictated changes, send the current draft (with manual
  edits) and the new text; Codex returns only the changes. Highlight them, offer Undo and
  pause editing while the update runs.
- Edits autosave.

### Confirm

1. Recheck client matches.
2. Flag price changes instead of silently replacing reviewed prices.
3. Create the records through normal ERPNext validation, all or nothing.
4. Ignore repeat taps.
5. Add the company's default sales tax, as ERPNext's own form does in the browser.

6. List lines without a price; **Create anyway** goes past it. The server checks again on submit, and before
   a PDF is made from a draft. Only the listed lines are let through, for 5 minutes. ERPNext's own print
   button is not blocked.
7. Text that fits in a line's name is not repeated in its description. Valid-until follows ERPNext's default (one month if unset).
8. A dictated address with a city becomes an ERPNext Address of the lead or client, reusing one they have. For a
   client who already has another address, it goes in as the shipping address (where the work is). Without a city
   it is kept as a comment.

The Quotation stays a draft. He submits and sends it through the normal screens.

## Review flow after tasks run

- Open the first result, scroll to the change and highlight it.
- Bottom bar: position, one line per change, **Back**, **Undo**, **Next**.
- **Next** navigates to the next task's page. On the last task it becomes **Done**.
- **Finish all** is available at every step and ends the review without visiting each task.
- Finishing never confirms a pending Lead or Quotation and never discards unresolved tasks.
  Both remain in **My Tasks**.
- Pending Lead/Quotation reviews use **Confirm & Next**.
- Change lines are built by comparing the saved record before and after, not from Codex's text.
  No AI summary by default.
- Failed tasks show **Not done** or **Needs input** with a short reason. Dependent tasks wait.
- Undo warns instead of overwriting if the record changed since.
- The review position survives closing the app.

## "How do I do this?" answers

- Show a short answer on the relevant page, based on documentation and installed source.
- If the assistant can do the task itself, say so **first and again last**, each time with a way
  to have it do so.
- Exception: omit the offer when usage limits would prevent it.
- Offer only supported actions. For irreversible ones, offer to prepare them. Before Phase 9, the
  only supported action is lead and quotation intake.

## Stored records

| Record | Holds |
|---|---|
| Dictation | Draft and sent text, screen snapshot |
| Dictation Task (ERPNext already has a Task) | Type, status, pending question, result, links, before/after values |
| Quote Draft | Extracted fields, manual edits, revisions |
| Room Template, Room Question | Room types and their topics |
| Room Walkthrough | One dictated room: answers, what is to be verified, its estimate |
| Estimate Rule | House rules |

- Dictation statuses: draft, sent, failed, discarded.
- Task statuses: processing, needs input, needs review, done, failed, discarded.
- All records are included in backups.
- What was said is deleted when its review is confirmed, discarded or dismissed (`retention.py`). It stays while
  anything made from it is unfinished. Text in older backups goes when those backups do.

## Version bumps

The mod's repo gets the branch and worktree; ERPNext and Frappe stay untouched. A worktree only
isolates code, so each check also needs a running site.

1. Create branch and worktree `compat/vX.Y.Z` and set the ERPNext and Frappe tags to test.
2. Start a throwaway Docker stack with those tags and install the mod.
3. Restore a copy of the data and migrate it. First turn off outgoing email, the scheduler and
   other integrations on that copy.
4. Run the compatibility tests.
5. If they pass, record the version as supported. If not, fix the mod in that worktree.
6. Merge, back up production and deploy.

Compatibility tests cover only where the mod touches upstream:

- The button loads and stays in place across page changes.
- The MCP tools used by the gateway exist with the same inputs, and writes are still blocked.
  Watch this most: Frappe's MCP server is new.
- The Lead and Quotation fields we use exist, and their required fields have not changed.
- A saved sample transcript becomes a draft Quotation using the fake AI adapter.

**CI** runs on pull requests, on pushes to `compat/**`, and manually with chosen version tags. It
is not scheduled. It uses sample data and fake adapters only: no client data, no credentials, no
Codex usage. Steps involving real data run locally.

Because nothing polls for releases, watch ERPNext and Frappe releases on GitHub for security fixes.

## Phases

Each phase ends with a check someone can run. Do not start the next until it passes, except that
Phase 7 can start whenever the laptop is available. Every phase adds its tests to CI.

Phase 0 no longer blocks Phases 1-3, because the recorder is built in. It is still worth running if
he prefers a dictation app.

### Phase 0: dictation compatibility test

No mod yet. Purpose: choose a dictation app and settle the text box design.

Build: a temporary stock ERPNext on the developer's machine, and a test page with one of each field
(textarea, single-line text, `contenteditable`, number, phone), both plain and inside a fixed
panel and a dialog.

Hosting rules:
- Same ERPNext and Frappe tags as production. Made-up data only.
- Named Cloudflare Tunnel with an Access policy allowing only the two testers' emails. No quick
  (unauthenticated) tunnel and no router port forwarding. Bind ports to localhost.
- Change the Administrator password, turn off signup and MCP, and give the contractor a normal
  user. Nothing from this machine is mounted into the containers.
- Stop the tunnel when testing ends and delete the site afterwards.

For each candidate app, on the actual tablet in Chrome and as an installed home-screen app:
- [ ] Inserts into each field on the test page; note which fail.
- [ ] Inserts into ERPNext: Lead text fields, Quotation line description, quantity, phone, notes.
- [ ] A second dictation adds to text already there.
- [ ] Works in a fixed panel and a dialog, in portrait and landscape, with the keyboard open.
- [ ] If insertion fails, pasting works.
- [ ] Its floating button does not block ours or ERPNext's Save.
- [ ] Reads the same five job descriptions (names, materials, measurements, prices, a long one) and
      errors in names and numbers are counted.
- [ ] Free limit, dictionary and privacy settings noted.

Pass when:
- [ ] At least one app reliably inserts into a textarea on his tablet, and the box rules above are
      updated from the results.
- [ ] He picks an app he is happy to use. If none works, reconsider a built-in recorder.

### Phase 1: app skeleton and test stack

Built, including the CI workflow. `dev/ci.sh`, which it runs, passes locally in a clean stack; the workflow
itself has not run, because the repo has no remote yet.

Build: app skeleton in this repo, disposable Docker stack on pinned tags, the three record
types, provider interfaces with fake adapters, CI.

Pass when:
- [ ] One command starts a clean site with the app installed.
- [ ] Installing and uninstalling the app leaves ERPNext working.
- [ ] A record of each type can be created, and another user cannot read it.
- [ ] CI passes with no secrets configured.

### Phase 2: headless proof

Built: Dictation Task record, queue, gateway, output schema, runner with Claude and Codex adapters.
The Codex runner loads the signed-in account's model catalog at startup and offers the efforts supported by each model.
The runner and server validate model and effort together. Claude can still be selected in runner configuration.
On a development site, a user service can run `dev/runner.sh --serve` after the token is registered. Once `deploy/setup.sh` has run,
the runner is a container, `--serve` refuses to start, and updates go through `deploy/update.sh`. See AGENTS.md for both.
The local Compose stack uses `restart: unless-stopped` for its long-running containers. The configurator exits after setup.
Seven made-up dictations gave the expected result with the Claude CLI, including a misheard client
name, "this client", several tasks in one, a vague request and instructions hidden in a record.

Still open: the signed-in Codex suite on a throwaway ERPNext site, the runner container with a restricted network, and Codex's own
read-only shell (it must find nothing to read in that container).

Decided: follow-up turns resend saved state; CLI sessions are not kept.

Build: Codex runner container, read-only gateway, output schema. No interface.

Pass when:
- [ ] A headless run using the access token works inside Docker with Codex's sandbox on.
- [ ] MCP calls do not stall waiting for approval.
- [ ] It reads a client record and requests screen context.
- [ ] It returns draft JSON that matches the schema.
- [ ] Create, update, delete and method calls are rejected by the gateway.
- [ ] The runner cannot reach ERPNext directly, read site files or read secrets.
- [ ] A record the user cannot open is not returned.

Decide here: whether remaining usage can be detected.

### Phase 3: text box and Send

Built, plus the recorder (see Recording below).
Checked in desktop Chrome only; the tablet checks below are open.

Build: button, expanding text box, autosave, **Send**. Sending only saves.

Pass when:
- [ ] With the app chosen in Phase 0, dictate, edit and Send work on his tablet in portrait and
      landscape, and so do typing and pasting.
- [ ] A second dictation adds to the first, and a long one is not cut off.
- [ ] The button covers no Save or Confirm control, can be moved and survives page changes.
- [ ] Losing the network or closing the app before Send keeps the text.
- [ ] Tapping Send twice sends once.
- [ ] With Codex stopped, sent text is kept and ERPNext still works.

### Phase 4: routing and questions

Built. `dev/check-ai.sh` runs 13 fixed dictations through the real AI; all pass with the Claude CLI. Answers
resume the task with every earlier question and answer. A question about a dictated quote change applies
nothing until it is answered. Open: the tablet and a signed-in Codex run.

Build: task determination, silent context gathering, follow-up questions, checklist, **My Tasks**.
No writes to ERPNext business records.

Pass when:
- [ ] A fixed set of transcripts is classified as expected, including several tasks in one.
- [ ] Speaking about client A while client B is open uses A; "this client" uses B.
- [ ] A vague request ends in a question, and answering it continues the task.
- [ ] A question can be answered a day later.
- [ ] Unsupported requests are saved as "not available".
- [ ] No Lead, Customer or Quotation was changed by any of these tests.

### Phase 5: quote intake

Built. Covered by automated tests, plus one real run in desktop Chrome with the Claude CLI. Open: the
tablet and a signed-in Codex run.

Build: extraction, full-page dialog, autosave, dictated edits with Undo, Confirm, **Confirm &
Next**, **Finish all** for drafts.

Pass when:
- [ ] All three outcomes create the right records, and switching outcome loses nothing.
- [ ] Nothing is created before Confirm; a double tap creates one set; a forced failure creates none.
- [ ] Missing prices and contact details stay blank and flagged.
- [ ] Prices match the price list, and a price changed before Confirm is flagged.
- [ ] A possible duplicate client is asked about.
- [ ] A dictated edit changes only what was asked, keeps manual edits and can be undone.
- [ ] A draft reopens from its URL after a refresh and the next day.
- [ ] **Finish all** leaves unconfirmed drafts in **My Tasks**.

### Phase 5b: build estimate

Built. Covered by automated tests and one run in desktop Chrome with the local speech model and the Claude
CLI, including a lost connection and a page closed while recording. Open: the tablet, a real microphone and
a signed-in Codex run.

Pass when:
- [ ] A real room is dictated on site, reviewed and added to an estimate, and then a second room.
- [ ] Recording lasts through a whole room and stops by itself, with tools running nearby.
- [ ] Losing the signal, locking the tablet and closing the app each lose no speech.
- [ ] Topics are edited on the tablet and the next room uses them.

### Phase 6: version bump check

Build: the compatibility tests, the worktree and restore scripts, `AGENTS.md` upgrade steps.

Pass when:
- [ ] Running the process against a newer tag gives a clear pass or fail.
- [ ] Removing a field or MCP tool the mod relies on makes the right test fail.
- [ ] The restored copy cannot send email.
- [ ] CI runs from `compat/**` and manually, and has no schedule.

### Phase 7: server and first real use

Build: the server setup under **Foundation**, then Phases 1–5 installed on it.

Pass when:
- [ ] The site is reachable only through Cloudflare Access, and the domain's email still works.
- [ ] It comes back by itself after a reboot with the lid closed.
- [ ] A backup restores onto a different machine.
- [ ] An upgrade and a rollback are rehearsed.
- [ ] He takes a real lead from dictation to a draft Quotation and reports what got in the way.

### Phase 8: explanations

Sources, in order:
1. **ERPNext's own manual**: the text of all 758 pages is in `desk_dictation/manual/erpnext`, with its download
   date. `dev/update-manual.py` refreshes it on version bumps. Frappe's policy of 2026-06-28 licenses its
   documentation as CC BY-SA; pictures are not included in that, so they are left out. The gateway tools
   `search_manual` and `read_manual` mean the AI needs no internet access.
2. **The installed site** (record fields and labels, through the existing tools). The manual has one current
   edition, not one per version, so field names are checked against what is installed.
3. **This app's own help**: `desk_dictation/manual/desk-dictation.md`. Update it with the app.
4. **Source code** only when those do not answer. Not built.

Every answer links to the page it came from, and says so when the manual does not cover the question. Built;
the offers to start a task are not.
Completed answers in My Tasks offer **Follow up** and **Dismiss**. Dismissing removes the card and keeps the saved answer
available as chat history.

Build: "how do I" answers about the software and code.

Pass when:
- [ ] Answers to a fixed set of questions match the installed version.
- [ ] The offer appears first and last when the task is supported, and not otherwise.
- [ ] The offer is omitted when usage is reported as exhausted.
- [ ] Accepting an offer starts that task. Asking a question alone changes nothing.

### Phase 8b: PDFs

Built: dictate "make a PDF of the quote for ...". The PDF is attached to the record. **Open PDF** and **Go to
Quotation** are in the dictation box and in My Tasks. Frappe needs `chromium_path` set to the browser already in
the image (`dev/compose.yaml`; do the same on his server).

### Formal proposals (deferred until the next meeting)

A proposal is a separate document from a quotation or estimate, with its own layout. The quotation layout waits for
his answers too. ERPNext has no proposal record: its manual treats a shared Quotation as the proposal, and Contract
(with templates) is the nearest other record. To settle: what it contains, whether it is made from a quotation and
must match its prices, revisions, signature, photos.

### Photos

Built on ERPNext's own upload (`upload_file`, with its Optimize) and File records. Photos wait on the tablet until
uploaded, then attach to the dictation, room or quote draft, and on Confirm to the Lead or client and the Quotation,
named after their room. **Add photos** is also on Lead, Opportunity, Customer, Quotation and Project. A Lead's or
Opportunity's photos follow it. The AI sees up to 10 sent with a
request, through `get_photo` (a 1024 px copy), as context only. They are deleted when their draft or room is discarded.
Optimize fits a landscape photo in 1024 x 768 and keeps no
original; the size is a question for him. Captions and "use in proposal" wait for the proposal answers.

In the app it is called **AI Assistant**; the repo, code and record types keep the name Desk Dictation.

### Finding prices

Built: a line without a price is looked up in Found Price first (same words or catalog item, 30 days), then on the
web by a separate Price task. That task has web search and no way to reach ERPNext, sees only line descriptions, and runs
beside other work. Each price keeps its store, link, time, unit and whether it came from a page or a search result;
the runner checks that the number was in the text it read. A found price is a cost: it is offered, with an optional
markup, and used only when the user says so.

With a SerpApi key, the Price task has one ERPNext tool, `search_products`: Home Depot Canada for one store (if its
number is set), else Google Shopping. The AI writes a short query for each line and picks a result; price, store and link
are SerpApi's. Searches are cached a week, counted against the smaller of our limit and SerpApi's own, and logged. Quote line
text makes bad queries: raw lines returned stair runners and car parts; short ones worked (tested 2026-11-29).
An existing draft Quotation is reopened as a Quote Draft (`quotes/reopen.py`); Confirm updates it if it has not changed. A saved store page is read
again by plain code (robots.txt, public addresses only, one clear price in its product data). The same price again only
gets a new time; a different one is a new entry. Store Receipts (photo, PDF or email through ERPNext's own Email Account)
are read by the AI, checked by arithmetic, confirmed by the user, and saved as prices paid, which win. The AI reads a
receipt with no access but its pictures. OpenAI's Gmail connection was not used: nothing confirms it works unattended in
`codex exec`, and it would open the whole mailbox.

Tested 2026-11-29: Home Depot Canada, Rona, Home Hardware and Canac refuse automated page reads, also in a plain
Playwright browser; Timber Mart opens. Blocks are not worked around. Ideas: price from a screenshot or
receipt, importing supplier price files.

A found price is a material cost. The client's price is his decision on each quote: at cost, or a markup he types. The cost
stays shown beside it. Labour, including picking up materials, is never looked up.

My Tasks is a card over any page (dimmed page around it, **Close**, tap outside); reviews stay pages. Signing in opens the
My Tasks page (`default_app`, set on install if the site has none).

### Data questions and chat (Phase 9, steps 1 and 2)

Built. Kind `data` with three read tools: `find_reports`, `run_report` (Flow's own function; only reports that came with
ERPNext, on records the assistant may read) and `total_records` (count, sum, average over all matching records, as the
user). Numbers in an answer are compared with the numbers the tools returned; others are listed as "Check these numbers".
Records and reports are links, dropped if the user cannot open them.

Chat: a task can follow another one of the same user. The AI gets the earlier questions as it reworded them, answers and
records made, at most 8 turns; what was said is still deleted.

Never: Python, system structure, users, permissions, secrets, public chat. Sending, deleting, submitting and payments need
his tap.

### Changes to records (Phase 9, step 3)

Built (`changes.py`). The AI returns proposed changes; it has no write tool. The server checks each one against a list of
record types and field kinds, as the user, and saves it with ERPNext's own validation. `check_change` lets the AI check one
first. A record must have been read in the same task and not changed since. Before and after come from the saved record.

| Saved at once, with undo | Waits for a tap | Never |
|---|---|---|
| Fields, rows and comments on up to 5 draft records | New records; orders, invoices, item prices; a number he did not say; removing a row; after reading a file; when a Notification or Webhook would send something | Submit, cancel, delete, send, payment (prepared only); submitted records; users, permissions, settings |

Undo restores each value that is still what the assistant set. A created record is deleted only if untouched. The review bar
walks through changes on their own pages: Back, Undo, Next, Finish all, Done.

### Files, instructions, memory, document search (Phase 9, steps 4 and 5)

Built. Files sent with a request: PDF, Word, Excel, CSV, text, read on the server with Flow's extraction (OCR for scanned
pages). Files attached to records are indexed (Document Text) and found by keyword, each checked for permission when read.
Memory is one fact per record, sent with every request but not with web lookups or receipts. Saved Instructions are listed
and read when they apply. Both are per user, editable, and made only when asked.

### Scheduled runs (next)

They may change records unattended. See TODO.md.

### What a material is for

A line's description ends with it: "2x10x8 pressure-treated lumber - stair stringers". Left out of price searches. Parent and
child lines were considered and dropped: ERPNext's Product Bundle needs catalog Items, and Quotation lines have no parent.

### Phase 9: actions on existing records

Build: perform-mode grants, specific actions, the full review flow.

Pass when:
- [ ] A task cannot touch a record, field or action outside its grant, or use it after expiry.
- [ ] Send, submit, cancel, delete and payment are only prepared, even when asked for directly.
- [ ] Instructions hidden in a record's text cannot widen the grant.
- [ ] A record edited after it was read is not overwritten.
- [ ] Next, Back, Undo, Done and Finish all work across several pages and after closing the app.
- [ ] Change lines match the actual before and after values.

### Phase 10: open release

Build: installation docs, data disclosure, second provider adapter.

Pass when:
- [ ] Someone else installs it on a clean site from the docs, with their own credential.
- [ ] The repo and its history contain no secrets, price lists or client data.

Then post about it to gauge interest. An upstream PR is not a priority. License: GPL-3.0.

### Backlog

Home to-dos, shopping checklist for active jobs, latest estimate and proposal links.

Paid transcription if the local model is not good enough, e.g. ElevenLabs Scribe v3 (1.95% word errors
on Artificial Analysis, about $2.50 for 10 hours a month with name hints).

## Foundation

- Old gaming laptop: back up, check battery, install Ubuntu LTS (Server if
  dedicated; Desktop with sleep disabled and a non-admin login if he also uses the laptop), disable lid suspend,
  use wired networking. Cap charging at about 80% if the firmware allows and keep it ventilated.
- frappe_docker with a custom image pinned to release tags, containing ERPNext and the mod.
- Cloudflare Tunnel and Access: email allow list, MFA, token validation on the tunnel, ERPNext
  2FA. Check MX, SPF, DKIM and DMARC records before moving nameservers.
- Bind published ports to localhost or keep them inside Docker.
- Serve a web app manifest through the custom Frappe app. The tablet installs one app that launches
  `/desk` in a standalone window with AI Assistant available after sign-in. The manifest link needs
  `crossorigin="use-credentials"` behind Access. Verify installation and expired sign-in on the tablet
  through the deployed HTTPS address.
- Encrypted off-site backups of database, files and site config. Test a restore.
- Deploy by script. Roll back by restoring both the image and the database. A person approves
  production deploys.

## Code editing (deferred)

Not to be implemented until the contractor has been asked and says he wants it. If approved: a
toggle in the dictation feature, off by default and reset after each dictation; a separate
development copy; no production data, deploy access or push to the main branch; approval before
deployment. Until then, code is read-only.

## Open questions

- Can remaining Codex usage be detected? (Phase 2, used in 8)
- Should bulk changes be excluded from automatic actions? (Phase 9)
- How a walkthrough becomes a price, job codes and what a quotation shows differ by business. Keep the answers out of this repo.

## Assumptions to verify

- **Alberta time:** UTC-6 all year since 2026. Frappe 16.61's browser code still has the old rule, so
  `America/Edmonton` shows the wrong hour there. Use `America/Regina` until that is fixed upstream.
- 8 GB of GPU memory and 32 GB RAM are expected to cover the speech model, ERPNext, MariaDB, Redis, the runner and a
  throwaway test stack. Measure with the test stack running.
- Frappe MCP: the [official guide](https://docs.frappe.io/framework/guides-integration/mcp) says
  v16 or later. A third-party page puts it at v16.53.0.
- [Codex access tokens](https://learn.chatgpt.com/docs/enterprise/access-tokens) support Business
  workspaces for trusted automation, need admin enablement and should expire. Usage metering was
  not documented in the pages read.

## Separate Field Operations app

The sibling app in `electric_woods_field_ops/` handles private field capture and versioned site-visit packages. Its development log records the isolated environment, draft source mapping, test results and approval requirements. AI Assistant and its estimating tools keep their existing interfaces.

Bathroom Walkthrough R03 is configured on the separate pilot site from its fillable PDF. Template definitions and source-specific guidance stay with the site.

Field Operations pilot room photos support colored pen strokes and text labels. The app stores markup separately from the original private attachment.
