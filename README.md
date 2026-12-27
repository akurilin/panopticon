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

The starter goal covers coding, email, office work, learning, and research. Change it anytime from the **eye in the menu bar**. Taking a break? Snooze for 5 minutes or pause until you're ready. Both survive a restart.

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

**Privacy note** — Setup and model downloads use the internet. Local diagnostic logs can include URLs and descriptions of your activity, so review them before sharing.

[Setup guide, model choices, and settings →](SETUP.md)
