# Panopticon — now with Orwell mode!

<img src="panopticon/assets/app_icon_128.png" align="right" width="96" alt="Panopticon eye">

**We're watching your screens.**<br>
**We're listening through your microphone.**<br>
**We're watching *you* through your camera.**<br>
**And we're judging you for getting distracted.**

You asked us to. You've been “almost done” with that article for six weeks.

Panopticon is a macOS focus app and a piece of performance art for one person. You play both the prisoner and the warden.

Tell the eye in your menu bar what you intend to accomplish. It checks every display. When it catches you slacking off, it sends you a sarcastic notification mocking your choice of distraction.

> You built a surveillance state to catch yourself scrolling cat photos. The article won't write itself.

Nothing gets blocked or closed. We trust you to do that yourself.

The microphone and camera are **off by default**. For the full experience, turn them both on in **[Orwell Mode](#orwell-mode)**.

The entire surveillance state runs offline on your Mac. No cloud AI or telemetry.

![Panopticon’s menu bar icon and focus reminder above a Twitter feed. The reminder says “The feed can wait. Close the tab and get back to your task.”](docs/panopticon-demo.png)

## What counts as a distraction?

Click the eye in the menu bar and choose **Set Current Context / Goal…**. Try something like this.

> I'm fixing a bug. Give me room to read docs, watch tutorials, and ask for help. Nudge me if I start scrolling through news or gossip.

Panopticon looks at what you're doing across all displays, with extra attention to the frontmost window. When the evidence is unclear, it stays quiet.

- **Work** includes coding, office tasks, learning, research, and whiteboarding. Dictation counts as work by default, even before the words appear on screen.
- **Social** counts as productive time. It covers email, group chats, and direct messages.
- **Audio apps** are neutral. If you play music while coding or scrolling, Panopticon judges the coding or scrolling.
- **Public feeds and unrelated news** can trigger a reminder. On Reddit to look up a compiler error? Carry on. Still there twenty minutes later reading about a stranger's kitchen remodel? The eye has concerns.

Choose **Snooze 5 Minutes** for a short break. **Stop Watching** pauses checks until you choose **Start Watching**. Both settings survive a restart. You can also [control Panopticon from Raycast](SETUP.md#raycast).

## Orwell Mode

Open **Orwell Mode** from the eye menu. Both inputs are **off by default**. Enable either or both and choose your devices there.

- **Watch Camera** takes one snapshot per check. Doomscrolling while a build runs? You can still get a nudge. Looking down alone doesn't count.
- **Listen to Microphone · 30s** transcribes the last 30 seconds on your Mac. Panopticon checks the speech against your goal, screens, and any camera snapshot. Dictating a test case about Disney World counts as work. Planning a personal vacation in the middle of debugging could earn a nudge.

**Mic** appears in the menu bar while listening. Nearby voices can be picked up, so let others know. Stop, snooze, lock your Mac, or sleep the displays to pause both inputs and clear the audio buffer. Panopticon doesn't save audio, transcripts, or camera snapshots.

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
