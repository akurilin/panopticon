<img src="panopticon/assets/app_icon_128.png" align="right" width="96" alt="Panopticon eye">

# Panopticon — now with Orwell mode!

You opened Reddit to look up a compiler error. Now you're reading about a stranger's kitchen remodel.

Or maybe your code is still on screen. You picked up your phone to check one text, and twenty minutes later you're still doomscrolling.

Panopticon lives in your Mac's menu bar. It checks your screens against your goal and nudges you when you drift. Turn on **Orwell Mode** and it also uses camera snapshots to spot phone use. Nothing gets blocked or closed.

**Every check runs offline on your Mac.** No cloud AI or telemetry.

![Panopticon’s menu bar icon and focus reminder above a Twitter feed. The reminder says “The feed can wait. Close the tab and get back to your task.”](docs/panopticon-demo.png)

## What counts as a distraction?

Click the eye in the menu bar and choose **Set Current Context / Goal…**. Try something like this.

> I'm fixing a bug. Give me room to read docs, watch tutorials, and ask for help. Nudge me if I start scrolling through news or gossip.

Panopticon looks at what you're doing across all displays, with extra attention to the frontmost window. When the evidence is unclear, it stays quiet.

- **Work** includes coding, office tasks, learning, research, and whiteboarding. Dictation counts too. Panopticon spots the recording widget without accessing your microphone.
- **Social** counts as productive time. It covers email, group chats, and direct messages.
- **Audio apps** are neutral. If you play music while coding or scrolling, Panopticon judges the coding or scrolling.
- **Public feeds and unrelated news** can trigger a reminder. Opening a Reddit thread to solve that compiler error is fine.

Choose **Snooze 5 Minutes** for a short break. **Stop Watching** pauses checks until you choose **Start Watching**. Both settings survive a restart.

## Catch phone scrolling with Orwell Mode

**Off by default.** Choose **Orwell Mode (Camera)** from the eye menu and allow camera access. Under **Camera**, pick a device or leave **Automatic** on to prefer the built-in camera. Panopticon remembers both settings.

Each focus check takes one snapshot, then releases the camera. Checks continue while you're idle and pause when you stop watching, snooze, lock your Mac, or put the displays to sleep.

Scrolling through bad news on your phone while a build runs? Panopticon can nudge you even before the build finishes. Looking down alone doesn't count. A snapshot can't tell a quick check from a long scroll.

Panopticon keeps camera frames out of diagnostic archives. Logs can still mention phone use.

## View your focus history

Choose **View Analytics…** from the eye menu. Here's a sample workday.

![Panopticon’s Analytics window showing an eight-hour timeline, an 87% focus rate, five reminders, and time by activity.](docs/panopticon-analytics.png)

- **Timeline** opens on the last 24 hours. Scroll to zoom, drag to pan, and click a block for its activity and duration. Diamonds mark reminders.
- **Time by activity** totals the visible part of the timeline.
- **Week** and **Month** show daily totals. Click a bar to open that day.

**Focus rate** is productive time divided by productive plus distracted time. If you work for 45 minutes and scroll for 15, your focus rate is 75%. Social time and waiting for an active agent or build count as productive. Breaks, idle time, and uncertain checks stay out of the calculation.

Durations are estimates between checks. History includes activity labels that may reveal private details. To clear it, quit Panopticon and delete `~/Library/Application Support/Panopticon/history.sqlite3`.

## Get started

You'll need macOS, Apple's Command Line Tools (`xcode-select --install`), and [Homebrew](https://brew.sh/) or [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/akurilin/panopticon.git
cd panopticon
./setup
open Panopticon.app
```

Setup can reuse a local llama.cpp server. The default model download is **44.1 GB**. Run `./setup --compact` for **3.3 GB**.

Allow Screen Recording in **System Settings → Privacy & Security**, then set your goal from the eye menu.

**Privacy** — Setup uses the internet. Choose **Show Log in Finder** to find diagnostic logs and up to 1 GB of screenshots. Review them before sharing.

[Setup guide, model choices, and settings →](SETUP.md)
