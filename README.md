# Desk Dictation

A custom Frappe app that adds voice dictation to ERPNext. In the app it is called **AI Assistant**. Record or type, review, Send. An
optional assistant works out the task and prepares leads and quotes. Nothing is created until you Confirm. See [plans/voice-assistant.md](plans/voice-assistant.md) and [TODO.md](TODO.md). Finished
plans move to `plans/completed/`.

## Local test site

```bash
dev/up.sh                # build and start at http://localhost:8080
dev/reload.sh            # after editing the app
dev/test.sh              # run the tests on a throwaway site
dev/check-ai.sh          # run fixed dictations through the real AI (uses your CLI login)
dev/load-rooms.sh FILE    # add room types, topics and house rules from JSON kept outside this repo
dev/update-manual.py      # refresh the copy of ERPNext's manual
dev/down.sh              # stop (--delete also erases data and the model)
```

Use made-up data only, unless `deploy/setup.sh` has run ([deploy/README.md](deploy/README.md)). The Administrator password is in
`dev/.env`.

## Speech model

`stt/` runs Whisper large-v3 and downloads it (3.1 GB) on first start. The GPU is used when there is one.

- Smaller model: `STT_MODEL=whisper-large-v3-turbo dev/up.sh`, then set the same name in
  **Dictation Settings**.
- Other service: set the server URL, model and API key in **Dictation Settings**. Audio then goes to
  that service.
- A laptop with the NVIDIA Container Toolkit uses `compose.gpu.yaml` automatically. Cards that support it
  can set `STT_COMPUTE_TYPE=int8_float16`.

## Assistant (testing)

`dev/runner.sh` works out sent dictations with the Claude CLI under your own login. It reads through a
gateway that can only read and make PDFs (it proposes changes, the server makes them), and puts results in **My Tasks**, where its questions are answered. Leads and quotes open in **Review
Quote**; Confirm creates them as the signed-in user. Quotations stay drafts.
Small changes to existing records are saved by the server as the signed-in user, listed, and can be undone; others wait for a tap.
`RUNNER_PROVIDER=codex dev/runner.sh` uses the Codex CLI. Sign in as the user that runs it with
`codex login` and use the same `CODEX_HOME` for sign-in and the runner if you use a dedicated profile.
The runner loads the account's Codex model catalog at startup. Restart it after changing accounts.
`RUNNER_MODEL` and `RUNNER_EFFORT` can set the starting choices for the site. An optional
`RUNNER_MODELS=id=Label,id=Label` limits the Codex list to those models. Use
`RUNNER_PROVIDER=claude dev/runner.sh` to use Claude Code.

## Manual

`desk_dictation/manual/erpnext` is the text of ERPNext's manual, © Frappe Technologies Pvt. Ltd. and contributors,
under CC BY-SA. See its [LICENSE.md](desk_dictation/manual/erpnext/LICENSE.md). It answers "how do I" questions
together with this app's own page, [desk-dictation.md](desk_dictation/manual/desk-dictation.md).
