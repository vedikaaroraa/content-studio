# content studio

A content team for short-form video creators, run by Claude Code on your own laptop.

You film and approve. Claude does the rest: writes scripts in your voice, edits your clips into finished reels, sorts your footage, makes trial versions with different hooks, and ranks every reel by **follows per 1,000 views** so you know what to make more of.

I'm not a CS person. I built this with Claude Code to run my own Instagram, and this is a clean copy of it.

## What's in it

| Part | What it does |
|---|---|
| `tools/edit_reel.py` | Clips in, finished 9:16 reel out. Cuts pauses, transcribes on your laptop with Whisper, burns in captions in a saved style, adds the hook, renders 3 trial versions with different hooks. Re-edits from notes like `@3.2s: cut this pause`. |
| `tools/sort_footage.py` | Imports clips from macOS Photos or a folder, makes contact sheets, and files each clip (talking head, b-roll, travel, food, junk...) after Claude looks at them. |
| `tools/phone_import.py` | Optional: copies videos straight off an iPhone over USB (read-only). |
| `tools/update_reels.py` | Imports your reel stats from a CSV or spreadsheet and computes follows per 1K views. |
| `tools/make_carousel.py` | Turns a JSON spec into 1080x1350 carousel slides. |
| `dashboard/` | A local dashboard: what's working, calendar, scripts, styles, edits, footage, trial reels. |
| `brain/` | Your voice, rules, story bank, audience and pillars. Claude reads these before every job, so scripts sound like you and only use true facts. |
| `CLAUDE.md` | The operating manual Claude follows in this folder. |

Nothing ever posts for you. Posting stays manual.

## Setup (macOS)

You need [Claude Code](https://claude.com/claude-code) and Python 3.9+.

```bash
git clone https://github.com/vedikaaroraa/content-studio.git
cd content-studio
bash setup.sh
```

Then:
1. Fill in the files in `brain/` (or ask Claude to interview you and fill them in).
2. Put your name and handle in `data/profile.json`.
3. Optional: export your reel stats to a CSV like `examples/reel-tracker-template.csv` and run `.venv/bin/python tools/update_reels.py your-file.csv`.
4. Double-click `Open Studio.command` to open the dashboard.

## Using it

Open Claude Code in this folder and say what you want in plain words:

- "write me a script about the free program i got into"
- "edit the clips in footage/inbox with the talking-head style"
- "@3.2s cut this pause, and make the hook shorter"
- "sort my footage from the last 2 weeks"
- "make 3 trial hooks for the new reel"
- "what's working? refresh my stats"

The first edit downloads the Whisper "small" model (about 460 MB) into `models/`. Everything runs locally.

## Editing styles

Saved in `data/styles.json`: talking-head, walk-and-talk, vibe (b-roll with music), desk-explainer, lifestyle-vlog, pop (numbered cards, stat pills, punch-in zooms, sound effects; see `examples/cards.json`), and TikTok Sans versions. Paste any creator's reel and ask Claude to add a style like it.

## License

MIT. TikTok Sans fonts are under the SIL Open Font License.
