# Details

It never ends a program, needs no admin rights and sends nothing anywhere.

## Our numbers

One MacBook Pro (M5 Pro, 48 GB) running local AI in December 2026, counted by macOS and by the drive itself.

| Internal SSD | Written | Of it swap |
|---|---|---|
| Before, 17 to 24 Dec, seven days | 4.96 TB | 2.18 TB |
| 24 Dec, the day of the repairs | 461 GB | 116 GB |
| 25 Dec | 120 GB | 13 GB |

WriteBrake did not do this alone. Its numbers showed which of our own programs wrote too much, and we repaired them. A guard of the same design, built into our assistant, paused programs before memory ran out.

**Live tests, 26 Dec.** A program that wrote 5 MB a second, with the limits set low for the test, was paused after 32 seconds. A program that filled the memory was paused with 4.8 GiB left and no swap so far. Seconds later an AI model loaded into the rest, and macOS swapped 16.7 GB: pausing stops growth, it frees nothing. That is what `when_low` below is for.

## Use

| Command | Answer |
|---|---|
| `writebrake now` | Who writes to the SSD right now? |
| `writebrake today` | Today's writes per program, swap, least room |
| `writebrake budget` | How much can the SSD take a day, and where is today? |
| `writebrake drives` | What did every drive write, today and in its whole life? |
| `writebrake status` | What is paused, what happened? |
| `writebrake on` / `off` | Pause programs / only watch |
| `writebrake resume` | Let everything paused go on now |
| `writebrake config` | The settings and where they are |

## How it decides

**Memory, every second.** Room is free memory plus the file cache macOS can drop at once. Below 3 GiB, or falling so fast that it will be gone in seconds, the worker program that grew most in the last 20 seconds is paused. It goes on when 7 GiB are free, at the latest after 15 minutes.

**Writes, every two seconds.** A program that wrote more than 2 GB in 10 minutes, two minutes in a row, is paused for 10 minutes. The drive's own counter has to agree. Writes to external drives and disk images are taken off, and so is every byte in doubt.

**The day.** A slow writer never trips the rule above, so the whole day has a limit too. We plan with 300 TB per TB of drive, half of what makers of consumer drives usually promise; Apple publishes no number, so this is a careful assumption. What is left is spread over `years` (10). A normal day gets 80 % of that pace, and downloads raise the limit by their own size, up to twice the pace. Example: 1 TB, 30 TB written, ten years: 59 GB on a normal day, 147 GB at most. Over the limit you get one notification with names; nothing is paused for it. Add your own download programs or folders with `downloads`.

**Loaded and stuck.** When macOS has swapped 3 GB while memory is short, the largest worker program is paused even if it no longer grows. If none may be paused, the largest programs are named.

**Who can be paused.** Only worker programs of your user: Python, Node, ffmpeg, Blender, compilers, downloads. Apps, macOS, shells, databases, backups, MCP servers and coding agents are reported and left alone. Add your own with `may_pause` and `never_pause`.

**Free memory for real.** Pausing stops growth, it frees nothing. Name a command that does, and WriteBrake runs it when memory gets low:

```json
{ "pause": true, "when_low": "ollama stop gemma3" }
```

## Naming the culprit

Under a large writer, `now` and `today` list the program inside it and the folder on the internal SSD, for example:

```
   20.6 GB  backup.py
         about 20.5 GB  cp → ~/Library/CloudStorage/OneDrive-Personal/Backups
```

It looks every two seconds at the files open for writing, so a file that is written and closed in between shows the program without its folder. Folder names stay on your Mac, in the `days` folder. File names and arguments are never saved.

## Culprits we found

| Writer | Per day | What helped |
|---|---|---|
| Chrome, `segmentation_platform/ukm_db`: a 20 MB statistics file, rewritten all day | 2 to 4 GB | No safe fix yet. Do not switch it off with `--disable-features=SegmentationPlatformUkmEngine`: Chrome 159 crashes seconds after the start |
| Swap, two AI programs loaded at once | up to 98 GB | Load one after the other; `when_low` |
| A nightly backup built on the internal SSD | about 35 GB | Build it on an external drive, send only changes |

## Drives

`drives.json` lists every drive, internal and external. [Jarvis Switch](https://github.com/mertegemencaliskan/jarvis-switch) shows it in the menu bar and on the phone. The whole-life total comes from the drive itself and needs `brew install smartmontools`; many USB cases do not pass it on, then WriteBrake counts from the first day it saw the drive.

## Limits

- macOS sometimes swaps on its own, and a program can fill gigabytes within a second. These cases are recorded, not prevented.
- A paused program answers nobody. Network connections can time out.
- A job paused in the foreground of a terminal goes on in the background. Type `fg` to get it back.
- If the watcher itself is force-quit, paused programs go on at its next start, or with `writebrake resume`.
- Per-program numbers come from an undocumented macOS counter and may change with an update. macOS cannot prove which drive took each program's bytes, so what is uncertain is shown as "without a name".
- Drive totals start on the day WriteBrake first sees the drive. Around midnight, after a restart or while the watcher is off, they are estimates.
- Tested on one Mac: M5 Pro, macOS 27.2.1. About 1% of one processor core, 25 MB of memory.

## Others worth knowing

- [writewake](https://github.com/glnarayanan/writewake) explains your SSD's health and history, and used the same macOS counter before us. If you only want to understand your writes, take it.
- [oomguard](https://github.com/trentshaines/oomguard) and [macos-oom-guard](https://github.com/fl4p/macos-oom-guard) end the biggest job before a Mac freezes.
- [SSDGuard](https://github.com/holdmycolor/SSDGuard) pauses one known Antigravity log problem.

## Test

```sh
python3 -B tests/test_writebrake.py
```

The tests only pause programs they start themselves.
