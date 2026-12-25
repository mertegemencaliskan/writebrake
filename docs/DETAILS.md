# Details

It never ends a program, needs no admin rights and sends nothing anywhere.

Our numbers, before WriteBrake: 4.96 TB written, 2.18 TB of it swap. One MacBook Pro (M5 Pro, 48 GB) running local AI, seven days in December 2026, counted by macOS and by the drive itself.

## Use

| Command | Answer |
|---|---|
| `writebrake now` | Who writes to the SSD right now? |
| `writebrake today` | Today's writes per program, swap, least room |
| `writebrake drives` | What did every drive write, today and in its whole life? |
| `writebrake status` | What is paused, what happened? |
| `writebrake on` / `off` | Pause programs / only watch |
| `writebrake resume` | Let everything paused go on now |
| `writebrake config` | The settings and where they are |

## How it decides

**Memory, every second.** Room is free memory plus the file cache macOS can drop at once. Below 3 GB, or falling so fast that it will be gone in seconds, the worker program that grew most in the last 20 seconds is paused. It goes on when 7 GB are free, at the latest after 15 minutes.

**Writes, every two seconds.** A program that wrote more than 2 GB in 10 minutes, two minutes in a row, is paused for 10 minutes. The drive's own counter has to agree, so writes to external drives and mounted disk images do not count.

**Who can be paused.** Only worker programs of your user: Python, Node, ffmpeg, Blender, compilers, downloads. Apps, macOS, shells, databases, backups, MCP servers and coding agents are reported and left alone. Add your own with `may_pause` and `never_pause`.

**Free memory for real.** Pausing stops growth, it frees nothing. Name a command that does, and WriteBrake runs it when memory gets low:

```json
{ "pause": true, "when_low": "ollama stop gemma3" }
```

## Drives

`drives.json` lists every drive, internal and external. [Jarvis Switch](https://github.com/mertegemencaliskan/jarvis-switch) shows it in the menu bar and on the phone. The whole-life total comes from the drive itself and needs `brew install smartmontools`; many USB cases do not pass it on, then WriteBrake counts from the first day it saw the drive.

## Limits

- macOS sometimes swaps on its own, and a program can fill gigabytes within a second. These cases are recorded, not prevented.
- A paused program answers nobody. Network connections can time out.
- A job paused in the foreground of a terminal goes on in the background. Type `fg` to get it back.
- If the watcher itself is force-quit, paused programs go on at its next start, or with `writebrake resume`.
- Per-program numbers come from an undocumented macOS counter and may change with an update.
- Tested on one Mac: M5 Pro, macOS 27.2.1. About 1% of one processor core, 25 MB of memory.

## Others worth knowing

- [writewake](https://github.com/glnarayanan/writewake) explains your SSD's health and history, and used the same macOS counter before us. If you only want to understand your writes, take it.
- [oomguard](https://github.com/trentshaines/oomguard) and [macos-oom-guard](https://github.com/fl4p/macos-oom-guard) end the biggest job before a Mac freezes.
- [SSDGuard](https://github.com/holdmycolor/SSDGuard) pauses one known Antigravity log problem.

## Test

```sh
python3 tests/test_writebrake.py
```

The tests only pause programs they start themselves.
