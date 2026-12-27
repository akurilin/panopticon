# Panopticon Agent Guidelines

- Do not add or maintain unit tests for now unless explicitly requested.
- It is safe to commit and push without asking for confirmation. After each completed batch of work, commit the changes with a clear, concise message and push the current branch to its upstream.
- Keep the project simple, lightweight, and 100% local (loopback `llama-server` router on `http://127.0.0.1:8080`).
- `Panopticon.app` embeds `.venv`'s `libpython` and loads Python modules and menu bar artwork from `panopticon/` at runtime. Python changes only need a relaunch. For menu bar or toast artwork, run `.venv/bin/python scripts/build-app.py --assets-only` before relaunching. Rebuild the bundle for changes to the Finder icon, `Info.plist`, launcher or Python environment. Re-signing may require renewed Screen Recording permission.
- Test UI changes in the background so Alex keeps keyboard and mouse focus. Use headless browsers or offscreen views. Ask before running a check that requires bringing a window forward or taking over the mouse or keyboard.
- After every completed change to the app, rebuild if needed, quit any running copy of this checkout's `Panopticon.app`, and relaunch in the background with `open -g "$PWD/Panopticon.app"`. Restart without asking, even during an active check. Verify the new process stays running and leave it open for immediate testing. Keep the shared `llama-server` running.
- **Rich diagnostic logs are always available for debugging, auditing, and proving behavior:**
  - `~/code/panopticon/logs/panopticon.log` (rotating, 5 MB × 5 backups): logs triggers, per-display pixel diffs, app/browser URL focus changes, settle skips, idle/router state transitions, capture/encode/inference timings, prompt/completion/cached tokens, `finish_reason`, reasoning length, verdicts, and toast fire/suppression events.
  - Check the local `llama-server` service log for prompt prefill and decode speeds (tokens/s) and model load/eviction events.
