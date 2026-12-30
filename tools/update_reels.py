#!/usr/bin/env python3
"""Import your reel stats into data/reels.json (and scripts into data/scripts.json).

Usage:
  .venv/bin/python tools/update_reels.py <tracker.csv | tracker.xlsx | drive-download.json>

CSV: one row per reel, columns as in examples/reel-tracker-template.csv
(Posted, Type, Category, Reel (caption or topic), Link, Views, Viewers (reach),
Non-follower %, Likes, Comments, Saves, Shares, Follows, Notes).
XLSX: a "Reels" sheet with those columns, plus an optional "Scripts & topics" sheet.
The Google Drive connector's download result (JSON with base64 "content") also works.
"""
import csv
import base64, io, json, re, sys, zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}


def load_xlsx_bytes(path):
    raw = Path(path).read_bytes()
    if raw[:2] == b"PK":
        return raw
    d = json.loads(raw)
    return base64.b64decode(d["content"])


def col_idx(ref):
    letters = re.match(r"[A-Z]+", ref).group(0)
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_sheets(xbytes):
    z = zipfile.ZipFile(io.BytesIO(xbytes))
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
            shared.append("".join(t.text or "" for t in si.iter("{%s}t" % NS["m"])))
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = {r.get("Id"): r.get("Target") for r in rels}
    out = {}
    for s in wb.find("m:sheets", NS):
        rid = s.get("{%s}id" % NS["r"])
        p = target[rid].lstrip("/")
        p = p if p.startswith("xl/") else "xl/" + p
        root = ET.fromstring(z.read(p))
        rows = []
        for row in root.iter("{%s}row" % NS["m"]):
            vals = {}
            for c in row.findall("m:c", NS):
                t = c.get("t")
                v = c.find("m:v", NS)
                if t == "s" and v is not None:
                    val = shared[int(v.text)]
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter("{%s}t" % NS["m"]))
                else:
                    val = v.text if v is not None else ""
                vals[col_idx(c.get("r"))] = val
            if vals:
                rows.append([vals.get(i, "") for i in range(max(vals) + 1)])
        out[s.get("name")] = rows
    return out


def num(x):
    if x in (None, ""):
        return None
    try:
        return float(str(x).replace(",", "").replace("%", ""))
    except ValueError:
        return None


def excel_date(x):
    f = num(x)
    if f and f > 20000 and "-" not in str(x):
        import datetime
        return (datetime.date(1899, 12, 30) + datetime.timedelta(days=int(f))).isoformat()
    return str(x)


def as_records(rows):
    head = [h.strip() for h in rows[0]]
    return [dict(zip(head, r + [""] * (len(head) - len(r)))) for r in rows[1:] if any(r)]


def main(src):
    if str(src).lower().endswith(".csv"):
        with open(src, newline="", encoding="utf-8-sig") as fh:
            sheets = {"Reels": [row for row in csv.reader(fh)]}
    else:
        sheets = read_sheets(load_xlsx_bytes(src))
    reels = []
    for r in as_records(sheets["Reels"]):
        views = num(r.get("Views")) or 0
        follows = num(r.get("Follows"))
        nf = num(r.get("Non-follower %"))
        if nf is not None and nf <= 1:
            nf *= 100
        reels.append({
            "posted": excel_date(r.get("Posted")), "type": r.get("Type"),
            "category": r.get("Category"), "title": r.get("Reel (caption or topic)"),
            "link": r.get("Link"), "views": views, "reach": num(r.get("Viewers (reach)")),
            "nonfollower_pct": nf, "likes": num(r.get("Likes")),
            "comments": num(r.get("Comments")), "saves": num(r.get("Saves")),
            "shares": num(r.get("Shares")), "follows": follows,
            "follows_per_1k": round(follows / views * 1000, 1) if follows is not None and views else None,
            "notes": r.get("Notes", ""),
        })
    reels.sort(key=lambda x: x["posted"], reverse=True)
    (DATA / "reels.json").write_text(json.dumps(reels, indent=1))

    sp = DATA / "scripts.json"
    existing = json.loads(sp.read_text()) if sp.exists() else []
    by_topic = {s["topic"].lower(): s for s in existing}
    status_map = {"Posted": "posted", "Written": "written", "Idea": "idea"}
    for r in as_records(sheets.get("Scripts & topics") or [[]]):
        topic = r.get("Topic", "").strip()
        if not topic:
            continue
        s = by_topic.get(topic.lower(), {"id": re.sub(r"[^a-z0-9]+", "-", topic.lower()).strip("-")[:48]})
        s.update({
            "topic": topic, "status": status_map.get(r.get("Status"), s.get("status", "idea")),
            "posted": excel_date(r.get("Posted")) if r.get("Posted") else s.get("posted", ""),
            "type": r.get("Type") or s.get("type", ""),
            "question": r.get("Questions it answers", ""),
            "hook": r.get("Hook (first line)", "") or s.get("hook", ""),
            "script": r.get("Script", "") or s.get("script", ""),
            "link": r.get("Reel link", ""),
        })
        s.setdefault("trial_hooks", [])
        s.setdefault("caption", "")
        by_topic[topic.lower()] = s
    (DATA / "scripts.json").write_text(json.dumps(list(by_topic.values()), indent=1))
    print(f"reels: {len(reels)}  scripts: {len(by_topic)}")


if __name__ == "__main__":
    main(sys.argv[1])
