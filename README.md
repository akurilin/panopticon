<img src="panopticon/assets/app_icon_128.png" align="right" width="96" alt="Panopticon eye">

# Panopticon

**A gentle nudge when you drift off task. 100% local and private on your Mac.**

Your screenshots, window titles, browser activity, and goals **stay on your Mac**. A vision model running on your computer reads the screen and decides whether you're still on task. Every check works offline, with no cloud AI or telemetry.

![Panopticon’s menu bar icon and focus reminder above a Twitter feed. The reminder says “The feed can wait. Close the tab and get back to your task.”](docs/panopticon-demo.png)

You open Reddit to look up a compiler error. Twenty minutes later, you're reading about a stranger's kitchen remodel.

Panopticon helps you catch that moment. It lives in your menu bar, checks what's on your screen against the goal you set, and gives you a small reminder when you wander. Nothing gets blocked or closed. It automatically adapts to as many displays as you have connected—capturing your active monitor at higher detail and secondary displays at a lighter resolution so multi-monitor setups stay fast and low-power.

## What counts as a distraction?

Describe your goal in plain English. Here's one for a debugging session.

> I'm fixing a bug today. Give me room to read docs, watch tutorials, and ask for help. Nudge me if I start scrolling through news or gossip.

The same site can be useful one minute and a distraction the next. Panopticon looks at what you're doing and gives you the benefit of the doubt when it's unclear.

On multiple displays, Panopticon focuses on the screen containing most of the front window. It uses the mouse position as a fallback. When a browser URL is unavailable, it checks the window ID and title for changes and skips reuse of earlier productive verdicts.

If you change pages during a check, Panopticon drops the old reminder. After two consecutive distracted checks on the same public X or Reddit feed, it can still remind you while you move between posts in that window. Switching to a direct message drops the feed reminder.

Audio apps are neutral, even when you're choosing music or adjusting a mixer. Spotify, audio meters, and similar tools alone stay out of your focus rate. If you code or scroll a social feed while music plays, Panopticon judges the coding or scrolling.

Dictating a prompt counts as work even before your words appear. Panopticon looks for a live recording widget on any display, with a closer look at the bottom center of each screen. It never accesses your microphone. An empty prompt and background music alone are no reason for a reminder.

Using a whiteboard or diagramming canvas counts as productive work regardless of your goal, even while you're thinking over a blank board. If you switch away, Panopticon judges the new activity even if the board is still visible.

Checking email and reading or replying to people in texts, group chats, and direct messages count as productive time labeled **Social**, whatever your goal. You can catch up on a WhatsApp group or read X DMs without a reminder. Scrolling the X or Reddit feed and reading the news still count as distractions.

Your goal adds to a baseline that always covers coding, office work, learning, and research. Even if your goal is interview practice, you can check your calendar, schedule meetings, manage files, and work on documents, spreadsheets, or slides. If you switch to a social feed, Panopticon judges the feed even when your calendar is still visible.

Change your goal anytime from the **eye in the menu bar**.

- **Stop Watching** shows a red square and turns off automatic checks until you choose **Start Watching**.
- **Snooze 5 Minutes** shows two gold pause bars. Checks resume automatically, or you can choose **Resume Watching** sooner.

Both settings survive a restart.

## Catch phone scrolling with Orwell Mode

**Orwell Mode is off by default.** Choose **Orwell Mode (Camera)** from the eye menu and allow camera access. A checkmark means it's on. Choose it again to turn it off. Panopticon remembers your choice across restarts.

Use **Camera** in the same menu to choose the input, even while Orwell Mode is off. **Automatic** prefers the Mac's built-in camera over external and virtual cameras like OBS. Choose a specific camera to keep using only that device. If you unplug it, screen checks continue until you reconnect it or choose another camera.

While watching, Panopticon takes one camera snapshot with each focus check, then releases the camera. Scheduled checks continue even when the screen stays still and you haven't touched the keyboard or mouse. Stopping, snoozing, locking the Mac or putting the displays to sleep pauses camera checks.

If you're clearly focused on your phone, Panopticon can remind you even with a work document open or an agent running. Looking down alone doesn't count. A snapshot can't tell a quick phone check from a long scroll.

The local model sees the camera image. Panopticon keeps it out of diagnostic archives. The log can still say “Using phone.”

## View your focus history

Choose **View Analytics…** from the eye menu. Click a colored block to highlight the whole interval and see its duration and activity. Click it again to clear the selection. Diamonds mark reminders. A distraction can last through several checks without another reminder.

**Timeline** opens on the last 24 hours. Scroll around the pointer to zoom in or out across days, months, or years. Drag left or right, hold **Shift** while scrolling, or scroll horizontally to pan. Nearby reminders share a diamond until you zoom in.

**Time by activity** updates as you pan and zoom. Each bar counts only the portion of each interval visible on the timeline. Work and Social appear first, followed by neutral states and then Distracted. The longest duration in view sets the chart scale.

**Week** and **Month** show daily totals. Select a bar to open that calendar day, or choose **Timeline** to return to your previous zoom.

Charts group time when monitoring was stopped or Panopticon was closed into one gray **Stopped/Off** category. Select a timeline block to see which happened.

**Focus rate** is productive time divided by productive plus distracted time. Charts split productive time into green **Work** and pink **Social**. The Social total is already included in Productive. Waiting for an active agent or build counts as productive and is shown separately within that total. Stopped, snoozed, away (idle, locked, or asleep), off, uncertain, and unknown time all stay out of the calculation.

Durations are estimates. Panopticon carries each judgment forward between checks. It marks time as unknown while waiting for a reliable check and estimates when the app was off from the last quit or checkpoint. The app checkpoints every 30 seconds while awake. Blank space falls outside recorded history.

History starts on first launch with analytics. The local database at `~/Library/Application Support/Panopticon/history.sqlite3` keeps intervals, productive labels, and reminder times until you delete it. Labels can include private details about your work. To clear this history, quit Panopticon and delete the database. Diagnostic logs are separate.

## Get started

You'll need macOS, Apple's Command Line Tools (`xcode-select --install`), and [Homebrew](https://brew.sh/) or [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/akurilin/panopticon.git
cd panopticon
./setup
open Panopticon.app
```

Setup can reuse a running llama.cpp server and asks before downloading a model. The default download is **44.1 GB**. For a **3.3 GB** option, run `./setup --compact` instead.

Allow Screen Recording in **System Settings → Privacy & Security**, then click the eye and choose **Set Current Context / Goal…**.

**Privacy note** — Setup and model downloads use the internet. Panopticon saves diagnostic logs and screenshots in the macOS temporary directory. Choose **Show Log in Finder** to locate them. The logs can contain URLs, goals, and activity descriptions. The screenshot archives can contain anything visible on any display. Review them before sharing.

Panopticon keeps up to 1 GB of screenshot archives, discarding the oldest first. Temporary files can survive restarts until macOS removes them. Analytics stays separate.

[Setup guide, model choices, and settings →](SETUP.md)
