#!/usr/bin/env python3
"""Footage sorter.

  import-photos [--days 14] [--limit 200]   copy recent videos from the Photos app into footage/inbox
  sheets                                     make contact sheets of everything in footage/inbox
  apply <labels.json>                        move clips into footage/sorted/<category>/ and index them
  list                                       print the footage index summary

Workflow for Claude: import → sheets → look at footage/_sheets/sheet_*.jpg → write labels.json
({"clip_id": {"category": "...", "note": "...", "keep": true}}) → apply.
"""
import argparse, json, shutil, subprocess, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, VIDEO_EXT, ffmpeg, run, probe, load, save, slug  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

INBOX = ROOT / "footage" / "inbox"
SORTED = ROOT / "footage" / "sorted"
SHEETS = ROOT / "footage" / "_sheets"
THUMBS = ROOT / "footage" / "_thumbs"
CATEGORIES = ["talking-head", "broll-campus", "broll-friends", "outfit-grwm", "travel",
              "food", "events", "screen-recording", "aesthetic-detail", "remakes", "junk"]


def import_photos(days, limit):
    """Export recent videos from Photos via AppleScript (asks once for Automation permission)."""
    INBOX.mkdir(parents=True, exist_ok=True)
    script = f'''
    set outFolder to POSIX file "{INBOX}" as alias
    set cutoff to (current date) - ({days} * days)
    with timeout of 3600 seconds
    tell application "Photos"
        set ms to (every media item whose its date > cutoff)
        set fns to filename of every media item whose its date > cutoff
        set vids to {{}}
        repeat with i from (count of fns) to 1 by -1
            set fn to item i of fns
            if fn ends with ".MOV" or fn ends with ".mov" or fn ends with ".MP4" or fn ends with ".mp4" or fn ends with ".M4V" then
                set end of vids to item i of ms
                if (count of vids) ≥ {limit} then exit repeat
            end if
        end repeat
        if (count of vids) > 0 then export vids to outFolder with using originals
        return count of vids
    end tell
    end timeout'''
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=3600)
    if r.returncode != 0:
        print("Photos export failed:", r.stderr.strip())
        print("If it says 'not authorized', allow Claude to control Photos in System Settings > "
              "Privacy & Security > Automation, then run again.")
        sys.exit(1)
    print(f"exported {r.stdout.strip()} videos from the last {days} days into footage/inbox")


def clip_id(p):
    return slug(p.stem) + "-" + str(int(p.stat().st_size) % 100000)


def frames(path, dur, n=4, height=240):
    """Grab n frames as PIL images."""
    out = []
    tmp = SHEETS / "_tmp.jpg"
    for i in range(n):
        t = max(0.0, dur * (i + 0.5) / n - 0.05) if dur else 0
        try:
            run([ffmpeg(), "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", path,
                 "-frames:v", "1", "-vf", f"scale=-2:{height}", tmp])
            out.append(Image.open(tmp).convert("RGB").copy())
        except Exception:
            pass
    tmp.unlink(missing_ok=True)
    return out


def make_sheets():
    SHEETS.mkdir(parents=True, exist_ok=True)
    THUMBS.mkdir(parents=True, exist_ok=True)
    for old in SHEETS.glob("sheet_*.jpg"):
        old.unlink()
    clips = sorted([p for p in INBOX.iterdir() if p.suffix.lower() in VIDEO_EXT])
    if not clips:
        print("footage/inbox is empty")
        return
    font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 22)
    manifest, rows = {}, []
    for p in clips:
        dur, w, h, _, audio = probe(p)
        cid = clip_id(p)
        fr = frames(p, dur)
        if not fr:
            continue
        fr[len(fr) // 2].save(THUMBS / f"{cid}.jpg", quality=80)
        manifest[cid] = {"file": p.name, "duration": round(dur, 1), "w": w, "h": h, "audio": audio}
        rows.append((cid, fr, dur, audio))
    per = 6
    for s in range(0, len(rows), per):
        chunk = rows[s:s + per]
        rw = 4 * 140 + 260
        sheet = Image.new("RGB", (rw * 1 + 20, len(chunk) * 300 + 20), "white")
        d = ImageDraw.Draw(sheet)
        for i, (cid, fr, dur, audio) in enumerate(chunk):
            y = 10 + i * 300
            d.text((10, y + 4), f"{cid}", fill="black", font=font)
            d.text((10, y + 30), f"{dur:.0f}s {'sound' if audio else 'no audio'}", fill="#555", font=font)
            x = 10
            for im in fr:
                im.thumbnail((200, 220))
                sheet.paste(im, (x, y + 30 + 28))
                x += im.width + 6
        out = SHEETS / f"sheet_{s // per + 1:02d}.jpg"
        sheet.save(out, quality=82)
    (SHEETS / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"{len(rows)} clips → {len(list(SHEETS.glob('sheet_*.jpg')))} sheets in footage/_sheets/")
    print("categories:", ", ".join(CATEGORIES))


def apply(labels_path):
    manifest = json.loads((SHEETS / "manifest.json").read_text())
    labels = json.loads(Path(labels_path).read_text())
    index = load("footage.json", [])
    moved = 0
    for cid, lab in labels.items():
        if cid not in manifest:
            print("unknown clip id", cid)
            continue
        cat = lab["category"] if lab.get("category") in CATEGORIES else "junk"
        src = INBOX / manifest[cid]["file"]
        if not src.exists():
            continue
        dest_dir = SORTED / cat
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        if dest.exists():
            dest = dest_dir / f"{src.stem}-{cid[-5:]}{src.suffix}"
        shutil.move(str(src), dest)
        index = [x for x in index if x["id"] != cid]
        index.append({"id": cid, "category": cat, "path": str(dest.relative_to(ROOT)),
                      "thumb": f"footage/_thumbs/{cid}.jpg", "duration": manifest[cid]["duration"],
                      "note": lab.get("note", ""), "added": time.strftime("%Y-%m-%d"), "used_in": []})
        moved += 1
    save("footage.json", index)
    print(f"sorted {moved} clips")


def summary():
    index = load("footage.json", [])
    from collections import Counter
    for cat, n in Counter(x["category"] for x in index).most_common():
        print(f"{cat:18} {n}")
    print("inbox:", len([p for p in INBOX.iterdir() if p.suffix.lower() in VIDEO_EXT]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("import-photos"); a.add_argument("--days", type=int, default=14); a.add_argument("--limit", type=int, default=200)
    sub.add_parser("sheets")
    b = sub.add_parser("apply"); b.add_argument("labels")
    sub.add_parser("list")
    args = ap.parse_args()
    if args.cmd == "import-photos":
        import_photos(args.days, args.limit)
    elif args.cmd == "sheets":
        make_sheets()
    elif args.cmd == "apply":
        apply(args.labels)
    else:
        summary()
