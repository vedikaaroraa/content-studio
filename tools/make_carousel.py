#!/usr/bin/env python3
"""Carousel builder: a JSON spec in, 1080x1350 PNG slides out (carousels/<name>/).

  make_carousel.py carousels/<name>.json

Spec:
{
  "name": "my-carousel",
  "theme": "cream" | "sky" | "night",
  "handle": "@yourhandle",
  "slides": [
    {"kind": "cover", "title": "3 things i wish i knew sooner", "sub": "from someone who learned the hard way", "photo": "optional/path.jpg"},
    {"kind": "point", "n": 1, "title": "start before you feel ready", "body": "one specific, honest sentence per slide works best."},
    {"kind": "end", "title": "save this for later", "body": "links in my bio"}
  ]
}
"""
import json, sys, textwrap
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parent.parent
W, H = 1080, 1350
SUP = "/System/Library/Fonts/Supplemental/"
THEMES = {
    "cream": {"bg": "#F6F1EA", "ink": "#1D1B19", "muted": "#7A7268", "accent": "#2F4A6D"},
    "sky":   {"bg": "#DCE8F5", "ink": "#14243A", "muted": "#5C6F86", "accent": "#FFFFFF"},
    "night": {"bg": "#15171C", "ink": "#F4EFE8", "muted": "#9A958E", "accent": "#C9B48A"},
}


def font(name, size):
    return ImageFont.truetype(SUP + name, size)


def wrap(draw, text, fnt, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if draw.textlength(t, font=fnt) <= width:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def block(draw, xy, text, fnt, fill, width, spacing=1.18):
    x, y = xy
    for line in wrap(draw, text, fnt, width):
        draw.text((x, y), line, font=fnt, fill=fill)
        y += int(fnt.size * spacing)
    return y


def slide(spec, s, i, total, t):
    img = Image.new("RGB", (W, H), t["bg"])
    if s.get("photo"):
        p = Image.open(Path(s["photo"]).expanduser())
        p = ImageOps.exif_transpose(p).convert("RGB")
        img = ImageOps.fit(p, (W, H))
        shade = Image.new("RGB", (W, H), "#000000")
        img = Image.blend(img, shade, 0.42)
        t = dict(t, ink="#FFFFFF", muted="#E6E1DA")
    d = ImageDraw.Draw(img)
    M = 96
    serif_b, serif, sans = "Georgia Bold.ttf", "Georgia.ttf", "Arial.ttf"
    if s["kind"] == "cover":
        y = H // 2 - 220
        y = block(d, (M, y), s["title"].lower(), font(serif_b, 92), t["ink"], W - 2 * M, 1.1)
        if s.get("sub"):
            block(d, (M, y + 30), s["sub"].lower(), font(serif, 46), t["muted"], W - 2 * M)
        d.text((M, H - 120), "swipe →", font=font(sans, 34), fill=t["muted"])
    elif s["kind"] == "point":
        d.text((M, 150), f"{s.get('n', i)}", font=font(serif_b, 150), fill=t["accent"] if not s.get("photo") else "#FFFFFF")
        y = block(d, (M, 380), s["title"].lower(), font(serif_b, 70), t["ink"], W - 2 * M, 1.12)
        block(d, (M, y + 40), s.get("body", "").lower(), font(sans, 44), t["muted"], W - 2 * M, 1.35)
    else:
        y = H // 2 - 120
        y = block(d, (M, y), s["title"].lower(), font(serif_b, 84), t["ink"], W - 2 * M, 1.1)
        if s.get("body"):
            block(d, (M, y + 30), s["body"].lower(), font(sans, 44), t["muted"], W - 2 * M)
    d.text((M, 70), spec.get("handle", "@yourhandle"), font=font(sans, 30), fill=t["muted"])
    d.text((W - M - 80, 70), f"{i}/{total}", font=font(sans, 30), fill=t["muted"])
    return img


def main(path):
    spec = json.loads(Path(path).read_text())
    t = THEMES.get(spec.get("theme", "cream"), THEMES["cream"])
    out = ROOT / "carousels" / spec["name"]
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("slide_*.png"):
        old.unlink()
    n = len(spec["slides"])
    for i, s in enumerate(spec["slides"], 1):
        slide(spec, s, i, n, t).save(out / f"slide_{i:02d}.png")
    idx_path = ROOT / "data" / "carousels.json"
    idx = json.loads(idx_path.read_text()) if idx_path.exists() else []
    idx = [c for c in idx if c["name"] != spec["name"]]
    idx.insert(0, {"name": spec["name"], "title": spec["slides"][0]["title"], "theme": spec.get("theme", "cream"),
                   "slides": [f"carousels/{spec['name']}/slide_{i:02d}.png" for i in range(1, n + 1)],
                   "status": spec.get("status", "draft")})
    idx_path.write_text(json.dumps(idx, indent=1))
    print(f"{n} slides → carousels/{spec['name']}/")


if __name__ == "__main__":
    main(sys.argv[1])
