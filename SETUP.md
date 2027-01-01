# Panopticon setup and reference

[Back to Panopticon](README.md)

## Quick start

You'll need macOS, Apple's Command Line Tools (`xcode-select --install`) and either [Homebrew](https://brew.sh/) or [uv](https://docs.astral.sh/uv/). From the project folder, run

```bash
./setup
open Panopticon.app
```

Setup installs locked Python dependencies in `.venv`, configures the backend and builds the app. It asks before installing missing tools with Homebrew or downloading model weights. If you already run a local server, start it before setup. Your saved `config.json` takes precedence and stays unchanged on reruns. New presets default to **Qwen4-35B-A3B with reasoning off**. For a smaller initial download, use `./setup --compact`.

1. Allow Panopticon under **System Settings → Privacy & Security → Screen & System Audio Recording**. Reopen the app if macOS asks. Browser automation prompts allow Panopticon to read the active tab.
2. Click the eye in the menu bar. Choose **Set Current Context / Goal…** to personalize the template.
3. Check the model status. Use **Test Notification** to preview a banner or **Check Now** to run a real screen check.

Keep the checkout in place. The app uses its local files and Python environment. Rerun `./setup` after moving the checkout or recreating `.venv`. For ordinary Python edits, just relaunch the app.

## Switch models

Open the eye menu and choose **Model**. The checkmark identifies your saved selection. Panopticon looks for the configured server first, then for a single other local llama.cpp listener. Use **Refresh Models** after starting a router or making changes outside the app.

| Model | Download including the projector | Intended use |
| --- | ---: | --- |
| [Qwen4-35B-A3B](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/tree/3260a77d6f04ad2a5b227b1915b6a1d148140fad) | 44.1 GB | Default, UD-Q5_K_XL in two shards |
| [Muse Glimmer 1.5](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF/tree/916bf4e6737f6e99751310a7d4c569f21da516aa) | 17.4 GB | Alternative local vision model |
| [Qwen3-VL 4B](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/tree/1cd86afb9a95c410a6038ab3b40d8b578c892266) | 3.3 GB | Compact option for smaller Macs |

- **Installed models** reuse the router's existing presets and settings. A single-model server can continue serving checks but needs router mode for switching. Custom models remain available through `config.json`.
- **Downloads** require a writable version 1 INI discoverable from the router's `--models-preset` argument. Confirm the size, source and preset path before proceeding. Monitoring continues during downloads. **Cancel Download** discards the partial file and keeps completed files. Panopticon verifies SHA-256 hashes, adds a new section and refreshes the router. Refreshing also applies any pending preset changes.
- **Switching** waits for the current check to finish. Panopticon leaves unrelated active models alone and asks llama.cpp to load the selection without forcing an unload. If busy, try again when the router is idle. A synthetic image verifies vision and JSON output before saving the new selection. If validation fails, the old selection stays saved and Panopticon makes one recovery attempt if the rejected model is the only one resident. Switching models leaves stopped or snoozed monitoring unchanged.

## Choose a local backend

**Already running llama.cpp?** Setup checks `http://127.0.0.1:8080` first. If it's free, setup looks for other local `llama-server` listeners. It reads model metadata without sending screenshots or loading a model. It prefers the dedicated `panopticon-qwen4` or `panopticon` preset, uses a sole vision model, or prompts you to pick one. A busy, incompatible or protected endpoint won't be replaced. For a specific server or model on first setup, use

```bash
./setup --server-url http://127.0.0.1:8181 --model my-vision-model
```

Use the server root without `/v1`. Choose a model that accepts images and supports structured JSON responses. Older builds may require an explicit model ID. After setup, change `server_url` and `model` in your local `config.json` to switch servers.

**Have a router that needs a vision preset?** Supply the version 1 INI passed to `llama-server --models-preset`. Setup previews a new preset section and asks before appending it. It preserves existing sections and never restarts the shared server. Restart the router yourself when ready, then run `./setup` again.

```bash
./setup --preset-file /path/to/models.ini
```

**Starting from scratch?** With no running server, setup offers to use `llama-server` from your PATH or install llama.cpp with Homebrew. Setup asks before downloading the default model and its matching vision projector. You can supply your own matching pair instead, including with `--preset-file`.

```bash
./setup --gguf /path/to/model.gguf --mmproj /path/to/mmproj.gguf
```

Setup briefly starts the new router to verify the preset. Panopticon then starts it on loopback as needed and stops it on normal quit. It runs offline with one slot, an 8,192-token context and idle sleep after five minutes. Check `panopticon-llama-server.log` in the macOS temporary directory for startup errors. No login service is installed.

## Privacy

Inference runs on your Mac. Use a trusted local server because it receives screenshots, window titles, browser context and your goal. Shared servers manage their own logs. Git ignores `logs/`, `config.json`, `config.state.json`, `.llama/`, `.venv/` and the built app. If you add a shared preset that uses downloaded weights, keep the files in `.llama/` in place.

The watcher writes `panopticon.log` directly in the macOS temporary directory (`$TMPDIR`). Logs can include URLs, goals, activity descriptions and reminder text. Each `event=check_images` entry names a timestamped ZIP beside the log. It contains display JPEGs and a bottom-center close-up for dictation detection. One-shot CLI checks also save these images. Skipped checks and synthetic model validation produce no archives.

With **Orwell Mode → Watch Camera** enabled, the local model also receives a camera snapshot. Panopticon keeps the frame in memory and excludes it from the ZIP. Each successful capture logs the device name under `event=camera_captured`. Phone distractions appear in the log and contribute to distracted time in analytics. The camera turns on briefly for each check, including scheduled checks during keyboard and mouse inactivity. This increases power use. Locking the screen or sleeping the displays suspends checks.

With **Listen to Microphone · 30s** enabled, **Mic** appears in the menu bar. Panopticon listens continuously while watching, even during keyboard and mouse inactivity. Each check uses up to the last 30 seconds, including shorter windows after startup or a microphone change. Apple Speech runs on-device in your default language. If unavailable, Panopticon skips speech and continues other checks. There is no cloud fallback.

The local model receives the transcript alongside your current screenshots and optional camera frame. Panopticon keeps audio and transcripts out of files, history and reminders. Logs can include the input name, whether speech was detected and a generic verdict. Shared servers manage their own logging. Nearby speech and media can be picked up. Let others know before enabling the microphone. The app does not identify speakers.

A speech reminder requires at least 10 seconds of recognized speech and a confident judgment that the user has gone off topic. Waiting for active work suppresses speech reminders. Switching microphones, turning listening off, stopping, snoozing, locking, sleeping or quitting clears the buffer.

Dictation through Aqua Voice, Wispr Flow, and similar tools counts as work by default. With microphone checks enabled, sustained personal dictation unrelated to your goal or work can trigger a reminder. The model considers the whole request, including examples and corrections, even if the recording widget has disappeared. Brief asides, background voices, and ambiguous topics should stay quiet.

The oldest archives are removed as needed to keep their combined size within 1 GB. Logs rotate at 5 MiB with five backups. There is no startup purge. macOS can remove temporary files independently. Analytics and settings remain persistent.

## Menu Bar Controls

- **Set Current Context / Goal…** — saves immediately to `config.json` and resets prior activity history so the new goal takes effect cleanly.
- **Orwell Mode** has two independent toggles, both off by default. **Watch Camera** checks for phone use. **Listen to Microphone · 30s** checks for off-topic conversation. Grant Camera, Microphone and Speech Recognition access as needed under **System Settings → Privacy & Security**.
- **Camera** and **Microphone** inside Orwell Mode let you choose devices. Automatic prefers the built-in camera and uses the system default microphone when listening starts. If a device you selected disconnects, other checks continue. Selecting a device alone never turns it on.
- **Check Now** includes enabled inputs only while watching. The `--once` CLI command always checks screens alone.
- **Stop Watching** shows a red square. Automatic checks stay off across relaunches and reboots until you choose **Start Watching**.
- **Snooze 5 Minutes** shows two gold pause bars and keeps its original end time, including time asleep or powered off. Choose **Resume Watching** to end it early. Panopticon saves the watching mode, snooze deadline, Orwell Mode toggles and selected device IDs in a local, Git-ignored `config.state.json` beside your settings. It removes the file when watching resumes with both inputs off and both devices set to Automatic.
- **Test Notification** — preview the custom floating Panopticon alert banner.
- **Show Log in Finder** — reveals the diagnostic log alongside the screenshot archives.
- **Open config.json** — edits to `config.json` reload automatically without restarting.
- **Quit Panopticon** — exits cleanly.

## Raycast

In **Raycast Settings → Script Commands**, click **+** beside **Script Folders** and add this checkout’s [`raycast` folder](raycast). Search for **Panopticon** or assign hotkeys. [Raycast’s Script Commands guide](https://manual.raycast.com/script-commands) covers setup.

- **Start Panopticon** launches the app if needed and resumes watching with your saved inputs.
- **Pause Panopticon for 5 Minutes** snoozes active monitoring. **Stop Panopticon** keeps the app open and stops automatic checks until you start again.
- **Panopticon Status** reports the current mode, including time left on a snooze. **Panopticon Check Now** requests one check using the same rules as the menu.
- **Panopticon Analytics** opens your focus history or brings the existing window forward. If the app is closed, it launches in its saved watching mode.
- **Quit Panopticon** exits the app and preserves the current mode.

The scripts talk directly to the menu bar app through a local macOS message port. You can also run them from Terminal, for example `./raycast/status.sh`.

## Useful CLI Commands

```bash
# Update your saved context from the terminal (reloaded automatically by running app)
uv run panopticon --set-context "Reviewing pull requests and learning about LLM inference"

# Run a single one-shot check and print JSON judgment + timings
uv run panopticon --once

# Run a single check and fire a notification if distracted
uv run panopticon --once --notify
```

The one-shot command uses the same confidence and waiting rules as the menu bar. Its JSON includes the original model verdict in `raw_status` and the final verdict in `status`. The watcher also logs the model verdict and category flags in `panopticon.log`.

### Preview the reminders

Edit the model instructions, tone examples and fixed reminders together in [panopticon/prompts.py](panopticon/prompts.py). Run the preview to compare them and flag messages over the word limit.

```sh
.venv/bin/python scripts/preview-reminders.py
.venv/bin/python scripts/preview-reminders.py --live
```

The first command works without a model. With the local router running, `--live` also asks your configured model to judge the README screenshot against two sample goals. Neither command captures your desktop, uses your camera or microphone, or fires a notification.

## Configuration (`config.json`)

- `context` adds your saved goal to the built-in baseline. Coding, email, office work, learning, and research still count as productive when you set a narrower goal.
- `server_url` / `model`: Loopback-only `llama-server` URL and model ID selected during setup. Background checks automatically defer if a different model is currently loaded on the router.
- `fast_poll_seconds` / `interval_seconds` control how often Panopticon checks the active app or tab (3 seconds) and screen changes (30 seconds). An app switch normally gets one poll to settle. A scheduled screen check still runs when due.
- `diff_threshold` defaults to `10.0` for a focused, productive browser tab with a known URL. All other screens use `secondary_diff_threshold` (default `5.0`), including apps without a URL and screens showing work in progress. The lower threshold also applies to the bottom center of each display so a small recording widget can trigger a check.
- `steady_productive_seconds` and `steady_distracted_seconds` set the fallback intervals (120 and 60 seconds). Completely static productive screens skip the fallback. While monitoring is active, waiting for an agent or build uses the distraction interval even if the screen stays still.
- `idle_threshold_seconds` pauses checks after 60 seconds without keyboard or mouse input by default. Panopticon keeps checking with Orwell Mode inputs active, during visible dictation and when a video player prevents display sleep. Once it detects dictation, it rechecks on the normal screen capture schedule even if the screen stays still.
- `notify_cooldown_seconds`: Cooldown between repeated nudges while staying distracted (default `60`; resets immediately once back on task).
- `image_max_width` / `secondary_image_max_width`: Resolution caps for the focused display (`1280`) vs. secondary display (`768`).
