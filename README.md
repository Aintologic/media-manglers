<div align="center">

<img src="assets/Video%20Mangler.png" alt="Media Manglers" width="128">

# Media Manglers

**Mangle yer media.** A Windows app that turns long, narrated recordings into
transcripts, screenshots, clips, packages and edited videos that you *and* your
AI agent can work with.

[![Version v0.11.0 beta](https://img.shields.io/badge/version-v0.11.0%20beta-1f8fbf)](https://github.com/Aintologic/media-manglers/releases/tag/v0.11.0)
[![License](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078d4)](#download-and-documentation)

**[Download](https://github.com/Aintologic/media-manglers/releases)** ·
**[Documentation](docs/README.md)** ·
**[Report a bug or request a feature](https://github.com/Aintologic/media-manglers/issues)**

<img src="docs/workbench/images/workbench-home.png" alt="Video Mangler Workbench home screen" width="900">

</div>

## What it does

Media Manglers turns long videos into things you and your AI agent can work with.
Everything runs **locally on your PC**. Your recordings are **only read, never
changed**, and nothing leaves your computer unless you turn on an AI mode.

The **Video Mangler Workbench** has four features on one engine:

- **Package any video for AI** (*working*). Any video, a file or a web link,
  racing or not: screenshots, a transcript and clips in a package an AI can
  review, even when the video itself is too big to upload.
- **Find my bug reports** (*working*). Narrate bugs while you use your software,
  press one button, and paste a ready prompt into Claude Code or Codex. Your agent
  reads the package on your PC, drafts the issues, and opens them only after you
  approve.
- **Watch the raw bin** (*working*). A library of every recording in your
  recordings folders: what is in each one, how much is idle, and what you
  decided to keep. The Review Media Inbox reviews new recordings and remembers
  which are done. The app only marks; it never moves or deletes a recording.
- **AI Video Editor** (*working*). Turn a long race recording into a
  story-driven video ready for YouTube. Your AI agent edits; you watch each
  version, say what to change, and export the one you like. Your private
  camera areas are always blurred.

**The engine behind them:** it finds the audio track with your voice, writes
it down with Whisper, spells your own words your way, and leaves out lines
Whisper makes up. It then takes the screenshots and clips and builds the
package. A built-in player lets you double-click any recording to watch it
with its transcript following along and a waveform of every audio track. Also
included: searchable transcripts and catalogs of whole archive folders.

## Download and documentation

- **Download:** get `VideoManglerWorkbench-v0.11.0-windows-x64.zip` from
  [Releases](https://github.com/Aintologic/media-manglers/releases), extract the
  whole zip to a short folder, and run `VideoManglerWorkbench.exe`. It is a beta
  for Windows 10 and 11. The app also needs FFmpeg, Python with Whisper and, for
  web videos, yt-dlp: **Settings > Dependencies** shows what is missing and where
  to get each one. From the next release on there are two editions that bring
  their own tools; see [Installing Media Manglers on Windows](#installing-media-manglers-on-windows).
- **Every feature in one guide:** the [feature guide](docs/workbench/FEATURE_GUIDE.md)
  says what each feature is for, how to start it, what you get, and its limits.
- **Documentation:** every guide, from [getting started](docs/workbench/GETTING_STARTED.md)
  to [troubleshooting](docs/workbench/TROUBLESHOOTING.md), is listed on the
  [documentation home](docs/README.md). The same guides open from **Help** inside the app.
- **What's new:** [v0.11.0 release notes](docs/release-notes/RELEASE_NOTES_v0.11.0.txt).
- **Quality testing:** [benchmark program](docs/benchmarks/BENCHMARK_PROGRAM.md).
- **Build it yourself:** [build and test from a fresh clone](tools/gui/README.md) on
  Windows 10 or 11.

## Installing Media Manglers on Windows

This describes the editions from the next release (v0.12.0) on. The current
release, v0.11.0, is the ZIP above.

There are two editions. Both include everything Media Manglers needs, so you do
not have to install Python, FFmpeg or anything else yourself.

- **Portable ZIP.** Extract it to any folder and start
  `VideoManglerWorkbench.exe`. Nothing is installed, and nothing is written next
  to the program. The portable edition needs no installation, but its settings
  and downloads are kept in your Windows user profile, not in the ZIP folder, so
  they do not travel with the folder; both editions share them.
- **Installer.** Run the installer. It installs for your Windows account only,
  needs no administrator rights, and adds a Start menu entry and a desktop
  shortcut. To update, run the newer installer. To repair, run the same
  installer again. To uninstall, use Settings > Apps.

**First launch.** Media Manglers asks once before downloading its
speech-recognition files (about 0.34 GB). They are saved in your user folder
(`%LOCALAPPDATA%\MediaManglers\addons`). Each speech model (for example
"medium", 1.5 GB) downloads only after you approve it. A model already in your
Whisper cache is reused.

**Tools already on your PC.** Media Manglers uses its own FFmpeg and its own
private Python. A tool path you choose in Settings > Dependencies always wins. A
Python you already have is used only when it can use your graphics card for
Whisper, or has the Argos translator, and Media Manglers says so on that row.
Media Manglers never installs or changes anything in your own Python or in other
programs.

**Your data.** Settings live in `%APPDATA%\MediaManglers\workbench`. The
library, logs and cache live in `%LOCALAPPDATA%\MediaManglers\Workbench`. Both
editions use the same folders, so run only one at a time. Uninstalling keeps your
data unless you tick "Also remove my settings and library". To remove the
portable edition, delete its folder; its downloaded speech files stay in
`%LOCALAPPDATA%\MediaManglers\addons` until you delete them.

**Windows warnings.** This release is not signed. If Windows SmartScreen says
"Windows protected your PC", choose **More info**, then **Run anyway**. On PCs
where Windows' Smart App Control is on, Windows may block this release;
compatibility with Smart App Control has not been verified yet.

## Support and feedback

Use [GitHub Issues](https://github.com/Aintologic/media-manglers/issues) for bugs
and feature requests. Include the version shown in the bottom-left of the
Workbench. Please do not post private recordings, credentials or confidential output.

## Why it exists

Media Manglers started as a way to review sim-racing footage with AI, then grew
a way to turn bugs you mention out loud into ready-to-file reports. It was built
by describing what it should do to AI and testing every step, with no
traditional programming background required. That's the AÏntologic idea:
describe it, build it.

## License

Free to download is not the same as "do anything you like". In short:

- **Code, documentation text and screenshots**: GNU **AGPL-3.0-or-later**.
  See [`LICENSE`](LICENSE).
- **Third-party parts** that the packaged Workbench bundles (Qt for Python, the
  FFmpeg libraries inside Qt, the Python runtime and others): their **own
  licenses**. See [`THIRD_PARTY_NOTICES.txt`](THIRD_PARTY_NOTICES.txt) and the
  [`licenses`](licenses/) folder.
- **Names and logos**: the AÏntologic name and logos; the Media Manglers,
  Video Mangler, Audio Mangler and Video Mangler Workbench names; and the app
  icons in [`assets/`](assets/) are **not** covered by the AGPL. See
  [`TRADEMARKS.md`](TRADEMARKS.md).

Copyright 2026 Media Manglers Contributors.
