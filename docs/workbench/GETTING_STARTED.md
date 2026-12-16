# Getting started

Media Manglers Workbench is a Windows app for people who record their screen
while they play and talk, sim racers for example. You say what you notice as
you go ("the fuel number should be bigger", "that pit light is wrong"), and the
app turns what you said into notes, screenshots and short video clips. An AI
coding assistant such as Claude Code or Codex then turns those into bug reports
for your projects, and asks you before it files any of them.

Everything happens on your own computer. Your recordings are only read: the
app never changes, moves or deletes them, and it uploads nothing.

## Install it

1. Open the [Media Manglers releases page](https://github.com/Aintologic/media-manglers/releases)
   and download the newest version. There are two kinds:
   - **The installer** (from v0.12.0) is the easiest. Run it. It installs for
     your Windows account only, needs no administrator rights, and puts
     **Video Mangler Workbench** in the Start menu and on the desktop. To
     update, run a newer installer. To remove it, use Windows Settings > Apps;
     your settings and library are kept unless you tick **Also remove my
     settings and library**.
   - **The portable ZIP** needs no installing. Extract the whole folder to
     where you keep programs, then open `VideoManglerWorkbench.exe` inside it.
     Keep the folder together: the program needs the files beside it.
2. Open the Workbench. The first time, it asks once whether to download its
   speech recognition files (about 0.34 GB). Choose **Download**; a bar at the
   top of the window shows how far it has got. Without them the app cannot
   write down what you said. See
   [the first start](DEPENDENCIES_SETUP.md#first-launch-setting-up-speech-recognition)
   for more.
3. If a tool the app needs is ever missing or out of date, the app says so and
   names the button to press. Otherwise you never need **Settings >
   Dependencies**.

## Tell it where your recordings are

Do this once. Open **Settings > General / Startup**:

- **Default input folder**: where your recordings are, for example the folder
  OBS records into.
- **Default output folder**: where the app saves what it makes. Choose a
  folder with plenty of free space. If a folder cannot be used, **Save
  settings** says why beside the button and saves nothing.
- Every folder has a **Browse…** button beside it, so you can pick the folder
  in a window instead of typing it.
- **Theme**: Dark, Light, or System to follow your Windows light or dark mode.

Then press **Save settings**.

## Find your bug reports

This is what most people use the app for.

![Home, with the Find my bug reports tile at the top](images/workbench-home.png)

1. On **Home**, press **Choose recordings** on the big **Find my bug reports**
   tile. (**Bugs** in the left rail goes to the same place.)
2. Add the recordings you talked in. **Add newest** adds your newest
   recordings and leaves out the ones you have already done, so you can press
   it after every session. **Add recordings…** lets you pick them yourself,
   and you can also drag them in from File Explorer. In the **Raw bin**, you
   can right-click recordings and choose **Find my bug reports** to bring them
   here.
3. Press **Find bug reports**. The app finds the audio track with your voice,
   writes down what you said, and takes screenshots and short clips around
   every moment you were talking. This takes a while. You can keep using your
   computer: **Pause** frees it up for a game, and **Stop** keeps everything
   finished so far, so **Continue** can pick up later.
4. When it is done, the screen lists what it found in each recording and says
   that the recordings were saved to your library as done. Press **Copy prompt
   for Claude Code** (or **Copy prompt for Codex**) and paste it into that
   assistant. It reads what you said, suggests the bug reports, and creates
   them only after you say yes. If you have not told the app which projects
   you work on, the assistant simply asks which project each one belongs to.
5. Press **Start over with other recordings**, just under that list, to go
   back to the list for your next batch.

The full guide, with every option, is
[Find my bug reports](FIND_BUG_REPORTS.md).

## Other things it can do

- **Raw bin** shows every recording in your recordings folders: what seems to
  be in it, how much of it is idle, and whether you decided to keep it. It
  only marks recordings; it never deletes one. See
  [the Raw bin](RAW_BIN_LIBRARY.md).
- The **built-in player** plays any recording with what you said shown line
  by line beside it. See [the built-in player](REVIEW_PLAYER.md).
- **AI Video Editor** makes a race video from a recording. See
  [the AI Video Editor](AI_VIDEO_EDITOR.md).
- **Review Media Inbox** works through new recordings a few at a time, so a
  big backlog can be done in small batches, and lines them up for your AI
  assistant. See [Review Media Inbox](REVIEW_NEW_VIDEOS.md).
- **New Review** holds the step-by-step reviews: a
  [Full Review](FULL_REVIEW.md) (a smaller copy of the video, screenshots, a
  transcript and more), [Transcript Only](TRANSCRIPT_ONLY.md) and
  [Archive Catalog](ARCHIVE_CATALOG.md).

[Every feature in one guide](FEATURE_GUIDE.md) says what each one is for and
what you get.

## Where things are kept

- What the app makes goes in your output folder. Find my bug reports uses a
  new dated folder inside it for every run.
- **History** lists every run, with its log.
- Your settings and your library (the list of your recordings and what you
  decided about them) are kept in your Windows user folder, not in the program
  folder, so updating the app keeps them.

## When something goes wrong

The app always says what happened and what to do next, on the screen where it
happened. If you want more help, [Troubleshooting](TROUBLESHOOTING.md) is
sorted by what you see. For example, if YouTube refuses to let the app
download a video, see
[YouTube blocked the download](TROUBLESHOOTING.md#youtube-blocked-the-download).

[Previous: Help landing](README.md) · [Back to Help](README.md) · [Next: Find my bug reports](FIND_BUG_REPORTS.md)
