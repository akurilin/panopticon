<img src="panopticon/assets/app_icon_128.png" align="right" width="96" alt="Panopticon eye">

# Panopticon

**A gentle nudge when you drift off task on your Mac.**

You open Reddit to look up a compiler error. Twenty minutes later, you're reading about a stranger's kitchen remodel.

Panopticon helps you catch that moment. It lives in your menu bar, checks what's on your screen against the goal you set, and gives you a small reminder when you wander. Nothing gets blocked or closed.

## What counts as a distraction?

Describe your goal in plain English. Here's one for a debugging session.

> I'm fixing a bug today. Give me room to read docs, watch tutorials, and ask for help. Nudge me if I start scrolling through news or gossip.

The same site can be useful one minute and a distraction the next. Panopticon looks at what you're doing and gives you the benefit of the doubt when it's unclear.

The starter goal covers coding, email, office work, learning, and research. Change it anytime from the **eye in the menu bar**. Taking a break? Snooze for 15 minutes or pause until you're ready. Both survive a restart.

## What happens to my screen?

A local AI model on your Mac reviews screenshots, window titles, and browser context. Screen checks work offline. Local logs can include URLs and descriptions of your activity.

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

[Setup guide, model choices, and settings →](SETUP.md)
