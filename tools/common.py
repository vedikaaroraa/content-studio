"""Shared helpers for the content studio tools."""
import json, re, subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".hevc", ".3gp"}
FONT_DIR = str(Path(__file__).resolve().parent.parent / "assets" / "fonts")  # TikTok Sans; system fonts still load via CoreText


def ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def run(args, quiet=True):
    r = subprocess.run([str(a) for a in args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg failed:\n" + r.stderr[-2500:])
    return r


def probe(path):
    """Return (duration_seconds, width, height, rotation, has_audio) using ffmpeg -i."""
    r = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    err = r.stderr
    dur = 0.0
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    w = h = 0
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", err)
    if m:
        w, h = int(m.group(1)), int(m.group(2))
    rot = 0
    m = re.search(r"rotation of (-?[\d.]+)", err) or re.search(r"rotate\s*:\s*(-?\d+)", err)
    if m:
        rot = int(float(m.group(1)))
    if abs(rot) in (90, 270):
        w, h = h, w
    return dur, w, h, rot, "Audio:" in err


def load(name, default):
    p = DATA / name
    return json.loads(p.read_text()) if p.exists() else default


def save(name, obj):
    (DATA / name).write_text(json.dumps(obj, indent=1))


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:48] or "untitled"
