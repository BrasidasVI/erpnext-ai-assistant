# Voice Assistant for ERPNext

Status: planning. Nothing is built yet.
Last updated: 2026-11-28

## Goal

A solo contractor runs ERPNext on his own server and uses it mainly on a tablet. He taps one
floating button, speaks, checks the transcript and hits **Send**. The system works out the task
and carries it out: capture a lead, build an estimate, explain the software or (later) change
records. He checks the result on the page itself.

An estimate is an ERPNext **Quotation**. No new estimate record type is needed.

## Decisions

- **Custom Frappe app in its own public repo**, installed beside stock ERPNext and Frappe. No fork.
  Business-specific changes go in a second, private app if they are ever needed.
- **Codex headless**, signed in with his ChatGPT Business workspace. He does not need an API key.
- **Bring your own AI credential**, so other people can use the app.
- **Transcript review before Send.** Nothing is acted on until he sends it.
- **Auto is the only permission mode** once a task is defined.
- **Version checks run on version bumps, not on a schedule.**
- Code editing by voice is deferred (see the end).

Working name: `desk-dictation` (app module `desk_dictation`). Plans live in this repo: active ones
in `plans/`, finished ones in `plans/completed/`.

## Workflow

```text
1. Tap the button            it expands sideways and records
2. Stop                      audio uploads; local speech-to-text transcribes
3. Clean                     Codex lightly cleans the transcript
4. Review                    he edits or re-records, then taps Send
5. Research (read-only)      Codex determines the task and gathers context silently
     └─ needs more?          it ends its turn with a question; he answers; back to 5
6. Perform                   the app grants limited access and the task runs
     └─ lead or quotation    full-page dialog for review, then Confirm
7. Check                     the result is shown on its page; Next ... Done, or Finish all
```

## Architecture

```text
ERPNext + Frappe (stock, pinned tags)
└─ voice app: button, dialogs, task records, policy checks, writes
     ├─ speech-to-text container (GPU)
     └─ Codex runner container
          └─ reads through: read-only proxy ─> Frappe MCP ─> ERPNext
```

- **Platform:** `v16.61.0`, which needs Frappe >=16.60.0,<17. Do not build on `develop`.
- **Isolation:** the app runs inside Frappe's process and database, so a bad release of it can
  still break pages or migrations. Speech-to-text and Codex run in separate containers, so
  their failure must not take ERPNext down.
- **No upstream edits.** Use Frappe hooks, the app's own record types and public APIs. Do not
  override ERPNext classes or methods.
- **Reach:** the button loads through Frappe's desk. It will not appear on separate front ends
  such as `/banking` or on website pages.
- **AI providers:** provider interface from the start, Codex adapter first, plus a fake adapter for
  tests. Credentials are encrypted, kept out of logs and the repo, and never shared between
  installations. An OpenAI API key adapter can follow.
- **Codex:** `codex exec --sandbox read-only --output-schema`.
- **Speech-to-text:** self-hosted and swappable, with a fake adapter for tests. Default:
  Qwen3-ASR-1.7B (see below).
- Tell anyone installing the app what data goes to their AI provider.

## Speech-to-text model

Default: [Qwen3-ASR-1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B), Apache-2.0, bf16, offline
(not streaming), pinned to a model revision. It is not the lowest-error model listed. It is the
best fit for 8 GB, vocabulary hints and manageable setup.

| Model | English mean WER (%) | Fits 8 GB | Vocabulary hints | Decision |
|---|---|---|---|---|
| Qwen3-ASR-1.7B | 5.76 | Likely (~4 GB weights) | Yes, `context` argument | **Default** |
| Cohere Transcribe 03-2026 (2B) | 5.42 | Likely (~4 GB weights) | None found | Comparison; gated download, recommends VAD |
| MOSS-Transcribe-preview-2B | 4.87 | Likely (~4.8 GB weights) | None found | Preview, custom code |
| ARK-ASR-3B | 4.76 | Unlikely unquantized (~8 GB) | None found | Custom code |
| Nemotron 3.5 Transcribe (34B) | 4.71 | No | Yes, in prompt | Too large |
| faster-whisper large-v3-turbo | Not compared | Yes | Yes | Baseline and fallback |

WER is word error rate; lower is better. Figures come from model cards and the
[Open ASR Leaderboard](https://huggingface.co/datasets/hf-audio/open-asr-leaderboard) listing read
on 2026-11-28. Many are self-reported, use different snapshots and come from benchmark audio, not
job-site dictation. Memory is estimated from weight size, not measured.

The `context` argument is in the Qwen source but not in its README, and no published measurement of
its effect was found. Phase 2 decides whether Qwen stays the default.

## Capture and transcript

- One floating button in a bottom corner of every desk page. It must not cover Save, Confirm or
  the review bar.
- Tapping it expands it horizontally into the recorder. The same bubble shows the transcript,
  **Send**, questions and progress.
- The microphone needs HTTPS.
- Audio stays on the tablet until the server confirms the upload. After that he can close the app;
  the unsent transcript is waiting when he returns.
- **Vocabulary:** pass a short list of relevant client and catalog names as hints. A long list may
  hurt accuracy, so do not send the whole catalog.
- Skip silent recordings instead of transcribing noise.
- **Light cleaning only:** fix punctuation, filler words and obvious trade terms. Do not rephrase
  or change numbers or names. The raw transcript is one tap away.
- If cleaning changes a number, fall back to the raw transcript and say so.
- The cleaning call gets no tools and no record access, and treats the transcript as data.
- If Codex is slow, fails or is out of usage, show the raw transcript. He can still edit it, and
  it stays saved if it cannot be sent.
- He can type or re-record instead of editing.
- Measure whether short dictations need the cleaning pass at all.

## Routing

- Runs only after **Send**, on the text he sent.
- Codex infers the task type. A lead or estimate request is classified and extracted in one call.
- One dictation can produce several tasks, shown as a checklist.
- The transcript decides the task. The open page is not assumed to be relevant.
- Screen context (page, record ID, unsaved values) is captured when recording starts. Codex
  fetches it with `get_screen_context` only when the words need it ("this", "her").
- Names spoken in the transcript override the open page.
- On a review page, related instructions apply to that draft. Unrelated ones start a new task.
- If Codex needs more, it ends its turn with a question instead of guessing. He answers in the same
  bubble by voice or typing. The question and state are saved on the Task, so he can answer later.
- Unsupported requests are saved and marked "not available".

## Data and permissions

### Research mode (read-only)

- Codex may read anything the dictating user can read, without prompts.
- Never readable: passwords, API tokens, `site_config.json`, encryption keys.
- Access goes through a proxy in front of Frappe's built-in MCP server (`/api/v2/mcp`). The proxy
  holds the user's token and allows only record type discovery, schema, list, count and get tools,
  plus `get_screen_context`. Create, update, delete and method calls are blocked.
- The runner cannot reach ERPNext except through the proxy.
- ERPNext and Frappe source are mounted read-only, without site files.
- Send likely client matches and relevant catalog items up front to reduce round trips.
- Frappe's guide says MCP is enabled by default on new sites. Keep it off (System Settings >
  AI Agents) until the proxy is in place.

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
- Landscape: transcript and questions on the left, contact and lines on the right. Portrait: stacked.
- Large tap targets, one card per line item.
- Edit by hand or dictate a change. For dictated changes, send the current draft (with manual
  edits) and the new transcript; Codex returns only the changes. Highlight them, offer Undo and
  pause editing while the update runs.
- Edits autosave.

### Confirm

1. Recheck client matches.
2. Flag price changes instead of silently replacing reviewed prices.
3. Create the records through normal ERPNext validation, all or nothing.
4. Ignore repeat taps.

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
- Offer only supported actions. For irreversible ones, offer to prepare them. Before Phase 8, the
  only supported action is lead and quotation intake.

## Stored records

| Record | Holds |
|---|---|
| Dictation | Audio, raw, cleaned and sent transcripts, screen snapshot |
| Task | Type, status, pending question, result, links, before/after values |
| Quote Draft | Extracted fields, manual edits, revisions |

- Dictation statuses: uploading, transcribing, cleaning, ready to send, sent, failed, discarded.
- Task statuses: processing, needs input, needs review, done, failed, discarded.
- All records and audio files are included in backups.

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
- The MCP tools used by the proxy exist with the same inputs, and writes are still blocked.
  Watch this most: Frappe's MCP server is new.
- The Lead and Quotation fields we use exist, and their required fields have not changed.
- A saved sample transcript becomes a draft Quotation using the fake AI adapter.

**CI** runs on pull requests, on pushes to `compat/**`, and manually with chosen version tags. It
is not scheduled. It uses sample data and fake adapters only: no client data, no credentials, no
Codex usage. Steps involving real data run locally.

Because nothing polls for releases, watch ERPNext and Frappe releases on GitHub for security fixes.

## Phases

Each phase ends with a check someone can run. Do not start the next until it passes, except that
Phase 6 can start whenever the laptop is available. Every phase adds its tests to CI.

### Phase 0: app skeleton and test stack

Build: app skeleton in this repo, disposable Docker stack on pinned tags, the three record
types, provider interfaces with fake adapters, CI.

Pass when:
- [ ] One command starts a clean site with the app installed.
- [ ] Installing and uninstalling the app leaves ERPNext working.
- [ ] A record of each type can be created, and another user cannot read it.
- [ ] CI passes with no secrets configured.

### Phase 1: headless proof

Build: Codex runner container, read-only proxy, output schema. No interface.

Pass when:
- [ ] A headless run using the access token works inside Docker with Codex's sandbox on.
- [ ] MCP calls do not stall waiting for approval.
- [ ] It reads a client record and requests screen context.
- [ ] It returns draft JSON that matches the schema.
- [ ] Create, update, delete and method calls are rejected by the proxy.
- [ ] The runner cannot reach ERPNext directly, read site files or read secrets.
- [ ] A record the user cannot open is not returned.

Decide here: how follow-up turns work (resume the Codex session or resend saved state), and
whether remaining usage can be detected.

### Phase 2: capture, transcript and Send

Build: button, recorder, upload, speech-to-text, cleaning, transcript review, **Send**. Sending only saves.

Pass when:
- [ ] On the actual tablet, record, stop, edit and Send work in portrait and landscape.
- [ ] The button covers no Save or Confirm control and survives page changes.
- [ ] Dropping the network mid-upload loses no audio.
- [ ] Closing the app before Send keeps the transcript.
- [ ] Cleaning a fixed set of transcripts changes no numbers or names.
- [ ] With Codex stopped, the raw transcript appears; with speech-to-text stopped, ERPNext still works.
- [ ] The model runs on an 8 GB NVIDIA GPU, with peak memory recorded.
- [ ] On his recordings (job-site noise, client names, materials, measurements), Qwen with and
      without hints is compared with Cohere Transcribe and faster-whisper. Keep the best.
- [ ] Silence and background noise do not produce a transcript.
- [ ] Delay from Stop to transcript is measured with and without cleaning, on real recordings.

### Phase 3: routing and questions

Build: task determination, silent context gathering, follow-up questions, checklist, **My Tasks**.
No writes to ERPNext business records.

Pass when:
- [ ] A fixed set of transcripts is classified as expected, including several tasks in one.
- [ ] Speaking about client A while client B is open uses A; "this client" uses B.
- [ ] A vague request ends in a question, and answering by voice or typing continues it.
- [ ] A question can be answered a day later.
- [ ] Unsupported requests are saved as "not available".
- [ ] No Lead, Customer or Quotation was changed by any of these tests.

### Phase 4: quote intake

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

### Phase 5: version bump check

Build: the compatibility tests, the worktree and restore scripts, `AGENTS.md` upgrade steps.

Pass when:
- [ ] Running the process against a newer tag gives a clear pass or fail.
- [ ] Removing a field or MCP tool the mod relies on makes the right test fail.
- [ ] The restored copy cannot send email.
- [ ] CI runs from `compat/**` and manually, and has no schedule.

### Phase 6: server and first real use

Build: the server setup under **Foundation**, then Phases 0–4 installed on it.

Pass when:
- [ ] The site is reachable only through Cloudflare Access, and the domain's email still works.
- [ ] It comes back by itself after a reboot with the lid closed.
- [ ] A backup restores onto a different machine, audio included.
- [ ] An upgrade and a rollback are rehearsed.
- [ ] Speech-to-text is fast enough for him on the laptop, and stays so after an hour of use with
      the lid closed (heat).
- [ ] He takes a real lead from dictation to a draft Quotation and reports what got in the way.

### Phase 7: explanations

Build: "how do I" answers about the software and code.

Pass when:
- [ ] Answers to a fixed set of questions match the installed version.
- [ ] The offer appears first and last when the task is supported, and not otherwise.
- [ ] The offer is omitted when usage is reported as exhausted.
- [ ] Accepting an offer starts that task. Asking a question alone changes nothing.

### Phase 8: actions on existing records

Build: perform-mode grants, specific actions, the full review flow.

Pass when:
- [ ] A task cannot touch a record, field or action outside its grant, or use it after expiry.
- [ ] Send, submit, cancel, delete and payment are only prepared, even when asked for directly.
- [ ] Instructions hidden in a record's text cannot widen the grant.
- [ ] A record edited after it was read is not overwritten.
- [ ] Next, Back, Undo, Done and Finish all work across several pages and after closing the app.
- [ ] Change lines match the actual before and after values.

### Phase 9: open release

Build: installation docs, data disclosure, second provider adapter.

Pass when:
- [ ] Someone else installs it on a clean site from the docs, with their own credential.
- [ ] The repo and its history contain no secrets, price lists or client data.

Then post about it to gauge interest. An upstream PR is not a priority. License: GPL-3.0.

### Backlog

Home to-dos, shopping checklist for active jobs, latest estimate and proposal links, proposal
print format.

## Foundation

- Old gaming laptop: back up, check battery, install Ubuntu Server LTS, disable lid suspend,
  install the NVIDIA driver and container toolkit, use wired networking. Turn off the discrete
  GPU's gaming modes, cap charging at about 80% if the firmware allows and keep it ventilated.
- frappe_docker with a custom image pinned to release tags, containing ERPNext and the mod.
- Cloudflare Tunnel and Access: email allow list, MFA, token validation on the tunnel, ERPNext
  2FA. Check MX, SPF, DKIM and DMARC records before moving nameservers.
- Bind published ports to localhost or keep them inside Docker.
- The tablet app manifest needs `crossorigin="use-credentials"` behind Access; handle expired
  logins.
- Encrypted off-site backups of database, files and site config. Test a restore.
- Deploy by script. Roll back by restoring both the image and the database. A person approves
  production deploys.

## Code editing (deferred)

Not to be implemented until the contractor has been asked and says he wants it. If approved: a
toggle in the dictation feature, off by default and reset after each dictation; a separate
development copy; no production data, deploy access or push to the main branch; approval before
deployment. Until then, code is read-only.

## Open questions

| Question | Needed by |
|---|---|
| Can remaining Codex usage be detected? | Phase 1 (used in 7) |
| iPad or Android tablet? | Phase 2 |
| How long should audio be kept? | Phase 2 |
| Does he usually know the client before dictating? | Phase 4 |
| Laptop model, storage size and type, battery health, charger? | Phase 6 |
| Should bulk changes be excluded from automatic actions? | Phase 8 |
| Does he want code editing? | Deferred |

## Assumptions to verify

- Hardware reported: RTX 3070, 32 GB RAM, Ryzen 7 5800. In a laptop these are probably the RTX 3070
  Laptop GPU (8 GB) and Ryzen 7 5800H. Confirm with `nvidia-smi` and `lscpu`.
- 32 GB RAM is expected to cover ERPNext, MariaDB, Redis, the runner and a throwaway test stack.
  Measure with the test stack running.
- Frappe MCP: the [official guide](https://docs.frappe.io/framework/guides-integration/mcp) says
  v16 or later. A third-party page puts it at v16.53.0.
- [Codex access tokens](https://learn.chatgpt.com/docs/enterprise/access-tokens) support Business
  workspaces for trusted automation, need admin enablement and should expire. Usage metering was
  not documented in the pages read.
