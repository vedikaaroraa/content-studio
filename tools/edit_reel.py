#!/usr/bin/env python3
"""Reel editor: clips in, a finished 9:16 reel out.

New edit:
  edit_reel.py clip1.mov [clip2.mov ...] --name my-first-reel --style talking-head \
      --hook "the one thing i wish i knew" [--hooks "alt 1|alt 2|alt 3"] \
      [--cut 4.0-6.5] [--trim-start 0.8] [--no-silence-cut]

Re-edit from notes (times are in the LAST RENDERED reel, the seconds you see):
  edit_reel.py --project my-first-reel --cut-out 12.3-13.1 --fix "captoins=>captions" --hook "new hook"

Outputs in edits/<name>/: <name>.mp4, trial_1..3.mp4, transcript.txt, captions.srt, project.json.
"""
import argparse, json, re, shutil, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, FONT_DIR, ffmpeg, run, probe, load, save, slug  # noqa: E402

W, H, FPS = 1080, 1920, 30


def styles():
    return {s["id"]: s for s in load("styles.json", [])}


# ---------- video steps ----------
def normalize(src, dst, each=None, start=None, mute=False):
    """Scale/crop to 9:16. each = keep only this many seconds (from `start`, or the middle of the clip)."""
    dur, w, h, rot, audio = probe(src)
    vf = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps={FPS},format=yuv420p"
    args = [ffmpeg(), "-y", "-loglevel", "error"]
    if each and dur > each:
        ss = start if start is not None else max(0.0, (dur - each) / 2)
        args += ["-ss", f"{ss:.2f}", "-t", f"{each:.2f}"]
    args += ["-i", src]
    if mute or not audio:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v:0", "-map", "1:a:0", "-shortest"]
    args += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
             "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "160k", dst]
    run(args)


def concat(parts, dst):
    """Join normalized clips with the concat filter (re-encode) so timestamps stay continuous.
    The concat demuxer with -c copy produced broken PTS on some clip mixes, which made cuts land wrong."""
    lst = dst.parent / "concat.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in parts))
    args = [ffmpeg(), "-y", "-loglevel", "error"]
    for p in parts:
        args += ["-i", str(p)]
    n = len(parts)
    fc = "".join(f"[{i}:v:0][{i}:a:0]" for i in range(n)) + f"concat=n={n}:v=1:a=1[v][a]"
    args += ["-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-r", "30",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "160k", str(dst)]
    run(args)


def detect_silence(src, noise_db, min_len):
    r = __import__("subprocess").run(
        [ffmpeg(), "-hide_banner", "-i", str(src), "-af", f"silencedetect=noise={noise_db}dB:d={min_len}",
         "-f", "null", "-"], capture_output=True, text=True)
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    return list(zip(starts, ends + [None] * (len(starts) - len(ends))))


def subtract(segs, cut):
    a, b = cut
    out = []
    for s, e in segs:
        if b <= s or a >= e:
            out.append((s, e))
            continue
        if a > s:
            out.append((s, a))
        if b < e:
            out.append((b, e))
    return out


def keep_segments(dur, silences, cuts, pad, trim_start, trim_end):
    segs = [(trim_start, dur - trim_end)]
    for s, e in silences:
        e = dur if e is None else e
        if e - s > 2 * pad:
            segs = subtract(segs, (s + pad, e - pad))
    for c in cuts:
        segs = subtract(segs, c)
    return [(round(s, 3), round(e, 3)) for s, e in segs if e - s > 0.15]


def render_cut(src, segs, dst):
    dur = probe(src)[0]
    if len(segs) == 1 and segs[0][0] < 0.05 and abs(segs[0][1] - dur) < 0.05:
        shutil.copy(src, dst)
        return
    n = len(segs)
    vs = "".join(f"[vs{i}]" for i in range(n))
    as_ = "".join(f"[as{i}]" for i in range(n))
    lines = [f"[0:v]split={n}{vs};" if n > 1 else "[0:v]null[vs0];",
             f"[0:a]asetpts=N/SR/TB,apad,asplit={n}{as_};" if n > 1 else "[0:a]asetpts=N/SR/TB,apad[as0];"]
    for i, (s, e) in enumerate(segs):
        lines.append(f"[vs{i}]trim={s}:{e},setpts=PTS-STARTPTS[v{i}];")
        lines.append(f"[as{i}]atrim={s}:{e},asetpts=PTS-STARTPTS,afade=t=in:d=0.02,afade=t=out:st={max(0, e - s - 0.03):.3f}:d=0.03[a{i}];")
    lines.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[v][a]")
    script = dst.parent / "cut_filter.txt"
    script.write_text("\n".join(lines))
    run([ffmpeg(), "-y", "-loglevel", "error", "-i", src, "-filter_complex_script", script,
         "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
         "-c:a", "aac", "-b:a", "160k", dst])


def out_to_src(t, segs):
    """Map a time in the cut reel back to the joined source timeline."""
    acc = 0.0
    for s, e in segs:
        if t <= acc + (e - s):
            return s + (t - acc)
        acc += e - s
    return segs[-1][1]


# ---------- captions ----------
def transcribe(src, workdir):
    from faster_whisper import WhisperModel
    wav = workdir / "audio.wav"
    run([ffmpeg(), "-y", "-loglevel", "error", "-i", src, "-ac", "1", "-ar", "16000", wav])
    model = WhisperModel("small", device="cpu", compute_type="int8", download_root=str(ROOT / "models"))
    segments, info = model.transcribe(str(wav), word_timestamps=True, vad_filter=True)
    words = []
    for seg in segments:
        for w in seg.words or []:
            words.append({"w": w.word.strip(), "s": round(w.start, 2), "e": round(w.end, 2)})
    wav.unlink(missing_ok=True)
    return words


def ts_ass(t):
    h, r = divmod(max(t, 0), 3600)
    m, s = divmod(r, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def ts_srt(t):
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def ass_escape(s):
    return s.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", "\\N")


def chunk_words(words, n, max_gap=0.6):
    chunks, cur = [], []
    for w in words:
        if cur and (len(cur) >= n or w["s"] - cur[-1]["e"] > max_gap or cur[-1]["w"][-1:] in ".?!"):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


def hex_to_ass(h, alpha="00"):
    h = h.lstrip("#")
    return f"&H{alpha}{h[4:6]}{h[2:4]}{h[0:2]}"


def build_ass(words, st, hook, hook_secs, dur, path):
    c = st["captions"]
    hk = st["hook"]
    case = (lambda s: s.lower()) if c.get("case") == "lower" else (lambda s: s.upper()) if c.get("case") == "upper" else (lambda s: s)
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{c['font']},{c['size']},{hex_to_ass(c['color'])},&H000000FF,{hex_to_ass(c.get('outline_color', '#000000'))},&H64000000,{1 if c.get('bold', True) else 0},0,0,0,100,100,0,0,1,{c.get('outline', 3)},{c.get('shadow', 0)},{c.get('align', 2)},80,80,{c['margin_v']},1
Style: Hook,{hk['font']},{hk['size']},{hex_to_ass(hk['color'])},&H000000FF,{hex_to_ass(hk['box_color'], hk.get('box_alpha', '00'))},{hex_to_ass(hk['box_color'], hk.get('box_alpha', '00'))},{1 if hk.get('bold', True) else 0},0,0,0,100,100,0,0,{3 if hk.get('box', True) else 1},{18 if hk.get('box', True) else 1.6},{0 if hk.get('box', True) else 2.5},8,90,90,{hk['margin_v']},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    if hook:
        end = dur if hook_secs <= 0 else min(hook_secs, dur)
        ev.append(f"Dialogue: 1,{ts_ass(0)},{ts_ass(end)},Hook,,0,0,0,,{ass_escape(case(hook) if hk.get('follow_case') else hook)}")
    if c.get("enabled", True):
        for ch in chunk_words(words, c.get("words_per_line", 4)):
            text = " ".join(w["w"] for w in ch)
            if c.get("strip_punct", True):
                text = re.sub(r"[,.]+(\s|$)", r"\1", text)
            ev.append(f"Dialogue: 0,{ts_ass(ch[0]['s'])},{ts_ass(max(ch[-1]['e'], ch[0]['s'] + 0.3))},Cap,,0,0,0,,{ass_escape(case(text))}")
    Path(path).write_text(head + "\n".join(ev) + "\n")


def write_srt(words, path):
    out = []
    for i, ch in enumerate(chunk_words(words, 7), 1):
        out.append(f"{i}\n{ts_srt(ch[0]['s'])} --> {ts_srt(ch[-1]['e'])}\n{' '.join(w['w'] for w in ch)}\n")
    Path(path).write_text("\n".join(out))


def burn(base, ass, dst):
    esc = str(ass).replace(":", "\\:").replace("'", "\\'")
    run([ffmpeg(), "-y", "-loglevel", "error", "-i", base, "-vf", f"ass='{esc}':fontsdir={FONT_DIR}",
         "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-c:a", "copy", "-movflags", "+faststart", dst])


# ---------- tight cuts (word-level), speed, punch-in zooms ----------
def tight_segments(words, dur, cuts, trim_start, trim_end, silences=None, pre=0.06, post=0.09, gap=0.12):
    """Keep only the spoken words: every pause longer than `gap` is removed.
    A gap is only removed where the audio is actually quiet (silencedetect), because
    Whisper's word times are sometimes wrong (e.g. long numbers) and would clip real speech."""
    spans = []
    for w in words:
        s, e = max(0.0, w["s"] - pre), min(dur, w["e"] + post)
        if spans and s - spans[-1][1] < gap:
            spans[-1] = (spans[-1][0], max(spans[-1][1], e))
        else:
            spans.append((s, e))
    gaps = []
    edges = [trim_start] + [x for sp in spans for x in sp] + [dur - trim_end]
    for i in range(0, len(edges), 2):
        a, b = edges[i], edges[i + 1]
        if b > a:
            gaps.append((a, b))
    segs = [(trim_start, dur - trim_end)]
    for a, b in gaps:
        if silences is None:
            segs = subtract(segs, (a, b))
            continue
        for qs, qe in silences:
            qe = dur if qe is None else qe
            lo, hi = max(a, qs + 0.03), min(b, qe - 0.03)
            if hi - lo > 0.06:
                segs = subtract(segs, (lo, hi))
    for c in cuts:
        segs = subtract(segs, c)
    return [(round(s, 3), round(e, 3)) for s, e in segs if e - s > 0.08]


def remap_words(words, segs):
    """Move source-timeline word times onto the cut timeline; drop words that were cut."""
    out, acc, starts = [], 0.0, []
    for s, e in segs:
        starts.append(acc)
        acc += e - s
    for w in words:
        mid = (w["s"] + w["e"]) / 2
        for (s, e), a in zip(segs, starts):
            if s <= mid <= e:
                out.append({"w": w["w"], "s": round(a + max(w["s"], s) - s, 3), "e": round(a + min(w["e"], e) - s, 3)})
                break
    return out


def apply_fixes(words, fixes):
    for fix in fixes:
        a, b = fix.split("=>")
        aw_, bw_ = a.strip().lower().split(), b.strip().split()
        if len(aw_) == 1:
            for w in words:
                if w["w"].lower().strip(".,?!") == aw_[0]:
                    tail = w["w"][len(w["w"].rstrip(".,?!")):]
                    w["w"] = b.strip() + tail
            continue
        i, n = 0, len(aw_)
        while i + n <= len(words):
            if [x["w"].lower().strip(".,?!") for x in words[i:i + n]] == aw_:
                if len(bw_) == n:
                    for k in range(n): words[i + k]["w"] = bw_[k]
                else:
                    words[i]["w"] = " ".join(bw_); words[i]["e"] = words[i + n - 1]["e"]
                    del words[i + 1:i + n]
            i += 1
    return words


def speed_up(src, dst, speed):
    """Faster playback; atempo keeps the voice at the same pitch."""
    if abs(speed - 1.0) < 1e-3:
        shutil.copy(src, dst)
        return
    tempo = []
    s = speed
    while s > 2.0:
        tempo.append("atempo=2.0"); s /= 2.0
    tempo.append(f"atempo={s:.4f}")
    run([ffmpeg(), "-y", "-loglevel", "error", "-i", src, "-filter_complex",
         f"[0:v]setpts=PTS/{speed:.4f},fps={FPS}[v];[0:a]{','.join(tempo)}[a]", "-map", "[v]", "-map", "[a]",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-c:a", "aac", "-b:a", "160k", dst])


def norm(w):
    return re.sub(r"[^a-z0-9]", "", w.lower())


def find_phrase(words, phrase, after=0.0):
    p = [norm(x) for x in phrase.split()]
    ws = [norm(w["w"]) for w in words]
    for i in range(len(words) - len(p) + 1):
        if words[i]["s"] >= after - 1e-6 and ws[i:i + len(p)] == p:
            return i
    return None


def zoom_windows(words, cards, dur):
    """Jump-cut punch-ins: alternate framing every sentence, plus a harder punch on each stat."""
    wins, start, k = [], 0.0, 0
    for i, w in enumerate(words):
        end_sent = w["w"][-1:] in ".?!" or i == len(words) - 1
        if end_sent:
            e = words[i + 1]["s"] if i + 1 < len(words) else dur
            if k % 2 == 1:
                wins.append((start, e, 1.12))
            start, k = e, k + 1
    for c in cards:
        for stt in c.get("_stats", []):
            wins.append((stt["t"], min(stt["t"] + 0.7, dur), 1.22))
    return wins


def punch_zoom(src, dst, wins):
    if not wins:
        shutil.copy(src, dst)
        return
    z = "1"
    for s, e, f in sorted(wins, key=lambda x: x[2]):
        z = f"if(between(it,{s:.3f},{e:.3f}),{f},{z})"
    vf = (f"zoompan=z='{z}':d=1:x='iw/2-iw/zoom/2':y='ih*0.36-ih/zoom*0.36':s={W}x{H}:fps={FPS},"
          f"unsharp=5:5:0.6")
    script = Path(dst).parent / "zoom_filter.txt"
    script.write_text(f"[0:v]{vf}[v]")
    run([ffmpeg(), "-y", "-loglevel", "error", "-i", src, "-filter_complex_script", script, "-map", "[v]", "-map", "0:a",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-c:a", "copy", dst])


# ---------- dynamic "pop" captions + graphics ----------
def resolve_cards(words, cards):
    out, after = [], 0.0
    for c in cards:
        i = find_phrase(words, c["phrase"], after)
        if i is None:
            print("card phrase not found:", c["phrase"])
            continue
        cc = dict(c, t=words[i]["s"], _stats=[])
        after = cc["t"]
        for sdef in c.get("stats", []):
            j = find_phrase(words, sdef["phrase"], after)
            if j is not None:
                cc["_stats"].append({"text": sdef["text"], "t": words[j]["s"]})
        out.append(cc)
    for k, c in enumerate(out):
        c["end"] = out[k + 1]["t"] if k + 1 < len(out) else None
    return out


def build_ass_pop(words, st, hook, dur, path, cards, emphasis):
    c = st["captions"]
    yel, grn = hex_to_ass(c.get("highlight", "#FFE14D")), hex_to_ass(c.get("keyword", "#7CFF8A"))
    B = 1 if c.get("bold", True) else 0
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Pop,{c['font']},{c['size']},&H00FFFFFF,&H000000FF,&H00000000,&H96000000,{B},0,0,0,100,100,1,0,1,7,4,5,60,60,0,1
Style: Hook,{c['font']},66,&H00111111,&H000000FF,&H00FFFFFF,&H00FFFFFF,{B},0,0,0,100,100,0,0,3,22,0,8,70,70,0,1
Style: Card,{c['font']},58,&H00111111,&H000000FF,&H00FFFFFF,&H00FFFFFF,{B},0,0,0,100,100,0,0,3,16,0,8,60,60,0,1
Style: Num,{c['font']},44,&H00FFFFFF,&H000000FF,&H00111111,&H00111111,{B},0,0,0,100,100,0,0,3,16,0,8,60,60,0,1
Style: Stat,{c['font']},60,&H00111111,&H000000FF,{yel},{yel},{B},0,0,0,100,100,0,0,3,16,0,8,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    U = (lambda x: x.upper()) if c.get("case", "upper") == "upper" else (lambda x: x.lower())
    cap_y, card_y, stat_y = c.get("y", 1240), 230, 360
    first = cards[0]["t"] if cards else dur
    if hook:
        ev.append(f"Dialogue: 3,{ts_ass(0)},{ts_ass(max(first, 1.2))},Hook,,0,0,0,,"
                  f"{{\\an8\\pos(540,{card_y - 40})\\fscx85\\fscy85\\t(0,120,\\fscx100\\fscy100)}}{ass_escape(U(hook))}")
    for cd in cards:
        end = cd["end"] if cd["end"] is not None else dur
        mv = f"\\move(-300,{card_y},540,{card_y},0,180)"
        if cd.get("num"):
            label = f"{cd['num']}/{cd.get('of', len(cards))}"
            ev.append(f"Dialogue: 3,{ts_ass(cd['t'])},{ts_ass(end)},Num,,0,0,0,,{{\\an8\\pos(540,{card_y - 95})\\fscx60\\fscy60\\t(0,120,\\fscx100\\fscy100)}}{label}")
        ev.append(f"Dialogue: 3,{ts_ass(cd['t'])},{ts_ass(end)},Card,,0,0,0,,{{{mv}}}{ass_escape(U(cd['title']))}")
        stats = cd["_stats"]
        for k, s in enumerate(stats):
            se = stats[k + 1]["t"] if k + 1 < len(stats) else end
            ev.append(f"Dialogue: 4,{ts_ass(s['t'])},{ts_ass(se)},Stat,,0,0,0,,"
                      f"{{\\pos(540,{stat_y})\\fscx40\\fscy40\\t(0,110,\\fscx112\\fscy112)\\t(110,200,\\fscx100\\fscy100)}}{ass_escape(U(s['text']))}")
    emph = {norm(x) for x in emphasis}
    chunks, cur = [], []
    for w in words:
        clen = sum(len(x["w"]) + 1 for x in cur) + len(w["w"])
        if cur and (len(cur) >= c.get("words_per_line", 3) or clen > c.get("max_chars", 16)
                    or w["s"] - cur[-1]["e"] > 0.35 or cur[-1]["w"][-1:] in ".?!,"):
            chunks.append(cur); cur = []
        cur.append(w)
    if cur: chunks.append(cur)
    nexts = {id(w): (words[i + 1]["s"] if i + 1 < len(words) else dur) for i, w in enumerate(words)}
    for ch in chunks:
        toks = [U(re.sub(r"[,.!?]+$", "", w["w"])) for w in ch]
        for k, w in enumerate(ch):
            s = w["s"]
            e = ch[k + 1]["s"] if k + 1 < len(ch) else min(max(w["e"], s + 0.25), nexts[id(w)])
            parts = []
            for j, t in enumerate(toks):
                if j > k:
                    break  # words appear as they're spoken
                col = grn if norm(t) in emph else (yel if j == k else "&H00FFFFFF")
                sc = "\\fscx112\\fscy112" if (j == k and c.get("pop", True)) else "\\fscx100\\fscy100"
                parts.append(f"{{\\c{col}{sc}}}{ass_escape(t)}")
            anim = "\\fscx70\\fscy70\\t(0,90,\\fscx100\\fscy100)" if k == 0 else ""
            ev.append(f"Dialogue: 2,{ts_ass(s)},{ts_ass(e)},Pop,,0,0,0,,{{\\an5\\pos(540,{cap_y}){anim}}}" + " ".join(parts))
    Path(path).write_text(head + "\n".join(ev) + "\n")


def burn_pop(base, ass, dst, cards):
    """Burn captions and lay a soft whoosh under each card and a tick under each stat."""
    esc = str(ass).replace(":", "\\:").replace("'", "\\'")
    hits = [("w", cd["t"]) for cd in cards if cd.get("sfx", True)] + [("t", s["t"]) for cd in cards if cd.get("sfx", True) for s in cd["_stats"]]
    fc = [f"[0:v]ass='{esc}':fontsdir={FONT_DIR}[v]"]
    mix = ["[0:a]"]
    for i, (kind, t) in enumerate(hits):
        d = int(max(0, t - (0.12 if kind == "w" else 0)) * 1000)
        if kind == "w":
            fc.append(f"anoisesrc=d=0.32:c=pink:a=0.5:r=48000,highpass=f=700,lowpass=f=5000,"
                      f"afade=t=in:d=0.14,afade=t=out:st=0.14:d=0.18,volume=0.35,aformat=channel_layouts=stereo,adelay={d}|{d}[s{i}]")
        else:
            fc.append(f"sine=f=1250:d=0.07:r=48000,afade=t=out:st=0.01:d=0.06,volume=0.25,aformat=channel_layouts=stereo,adelay={d}|{d}[s{i}]")
        mix.append(f"[s{i}]")
    if hits:
        fc.append("".join(mix) + f"amix=inputs={len(mix)}:normalize=0:duration=first[a]")
        amap = "[a]"
    else:
        amap = "0:a"
    script = Path(dst).parent.parent / "_work" / "burn_filter.txt"
    script.parent.mkdir(exist_ok=True)
    script.write_text(";\n".join(fc))
    run([ffmpeg(), "-y", "-loglevel", "error", "-i", base, "-filter_complex_script", script, "-map", "[v]", "-map", amap,
         "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", dst])


# ---------- main ----------
def render(proj, outdir, rerun_transcribe):
    work = outdir / "_work"
    st = styles().get(proj["style"]) or list(styles().values())[0]
    joined = work / "joined.mp4"
    dur = probe(joined)[0]
    speed = float(proj.get("speed", 1.0))
    wf = outdir / "words.json"
    if proj.get("tight"):
        swf = work / "src_words.json"
        if not swf.exists():
            print("transcribing source…")
            swf.write_text(json.dumps(transcribe(joined, work)))
        src_words = json.loads(swf.read_text())
        segs = tight_segments(src_words, dur, proj["cuts"], proj["trim_start"], proj["trim_end"],
                              silences=detect_silence(joined, -32, 0.1))
        cut = work / "cut.mp4"
        render_cut(joined, segs, cut)
        words = remap_words(src_words, segs)
        loaded = False
    else:
        silences = detect_silence(joined, st["cut"]["noise_db"], st["cut"]["min_silence"]) if proj["silence_cut"] and st["cut"]["enabled"] else []
        segs = keep_segments(dur, silences, proj["cuts"], st["cut"]["pad"], proj["trim_start"], proj["trim_end"])
        cut = work / "cut.mp4"
        render_cut(joined, segs, cut)
        loaded = not (rerun_transcribe or not wf.exists())
        if not loaded:
            print("transcribing…")
            words = transcribe(cut, work)
        else:
            words = json.loads(wf.read_text())
    proj["segments"] = segs
    base = work / "base.mp4"
    speed_up(cut, base, speed)
    if proj.get("tight") or not loaded:
        words = [dict(w, s=round(w["s"] / speed, 3), e=round(w["e"] / speed, 3)) for w in words]
    words = apply_fixes(words, proj.get("fixes", []))
    wf.write_text(json.dumps(words))
    (outdir / "transcript.txt").write_text(" ".join(w["w"] for w in words))
    write_srt(words, outdir / "captions.srt")
    bdur = probe(base)[0]
    final = outdir / f"{proj['name']}.mp4"
    outs = [final]
    hooks = [proj["hook"]] + proj.get("trial_hooks", [])
    if st["captions"].get("mode") == "pop":
        cards = resolve_cards(words, proj.get("cards", []))
        zbase = work / "zoomed.mp4"
        punch_zoom(base, zbase, zoom_windows(words, cards, bdur) if st.get("zoom", True) else [])
        for i, h in enumerate(hooks):
            a = work / f"pop_{i}.ass"
            build_ass_pop(words, st, h, bdur, a, cards, proj.get("emphasis", []))
            dst = final if i == 0 else outdir / f"trial_{i}.mp4"
            burn_pop(zbase, a, dst, cards)
            if i: outs.append(dst)
    else:
        for i, h in enumerate(hooks):
            a = work / ("main.ass" if i == 0 else f"trial_{i}.ass")
            build_ass(words, st, h, st["hook"]["seconds"], bdur, a)
            dst = final if i == 0 else outdir / f"trial_{i}.mp4"
            burn(base, a, dst)
            if i: outs.append(dst)
    proj["duration"] = round(bdur, 1)
    proj["rendered"] = time.strftime("%Y-%m-%d %H:%M")
    (outdir / "project.json").write_text(json.dumps(proj, indent=1))
    edits = [e for e in load("edits.json", []) if e["name"] != proj["name"]]
    edits.insert(0, {"name": proj["name"], "file": str(final.relative_to(ROOT)), "duration": proj["duration"],
                     "hook": proj["hook"], "style": proj["style"], "rendered": proj["rendered"],
                     "trials": [str(o.relative_to(ROOT)) for o in outs[1:]], "status": proj.get("status", "review"),
                     "script_id": proj.get("script_id", "")})
    save("edits.json", edits)
    for o in outs:
        print("→", o.relative_to(ROOT))
    print(f"duration {bdur:.1f}s, removed {dur - bdur:.1f}s of silence/cuts")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clips", nargs="*")
    ap.add_argument("--name")
    ap.add_argument("--project")
    ap.add_argument("--style", default="talking-head")
    ap.add_argument("--hook", default=None)
    ap.add_argument("--hooks", default=None, help="trial reel hooks separated by |")
    ap.add_argument("--cut", action="append", default=[], help="a-b seconds in the source timeline")
    ap.add_argument("--cut-out", action="append", default=[], help="a-b seconds in the last rendered reel")
    ap.add_argument("--fix", action="append", default=[], help='caption fix "wrong=>right"')
    ap.add_argument("--trim-start", type=float, default=None)
    ap.add_argument("--trim-end", type=float, default=None)
    ap.add_argument("--no-silence-cut", action="store_true")
    ap.add_argument("--script-id", default="")
    ap.add_argument("--each", type=float, default=None, help="montage: keep N seconds of each clip")
    ap.add_argument("--starts", default=None, help="montage: comma-separated start second per clip")
    ap.add_argument("--mute", action="store_true", help="drop original audio (add music in Instagram)")
    ap.add_argument("--speed", type=float, default=None, help="playback speed, voice pitch kept (e.g. 1.25)")
    ap.add_argument("--tight", action="store_true", help="cut every pause between words (word-level)")
    ap.add_argument("--cards", default=None, help="JSON file with graphics cards + emphasis words (pop style)")
    a = ap.parse_args()
    pc = lambda xs: [tuple(float(v) for v in x.split("-")) for x in xs]

    if a.project:
        outdir = ROOT / "edits" / a.project
        proj = json.loads((outdir / "project.json").read_text())
        old = proj["segments"]
        retime = bool(a.cut_out) or a.no_silence_cut or a.style != proj["style"]
        sp = float(proj.get("speed", 1.0))
        for s, e in pc(a.cut_out):
            proj["cuts"].append((out_to_src(s * sp, old), out_to_src(e * sp, old)))
        if a.speed: proj["speed"] = a.speed; retime = True
        if a.tight: proj["tight"] = True; retime = True
        if a.cards:
            cj = json.loads(Path(a.cards).read_text())
            proj["cards"], proj["emphasis"] = cj.get("cards", []), cj.get("emphasis", [])
        proj["cuts"] += pc(a.cut)
        if a.hook is not None: proj["hook"] = a.hook
        if a.hooks: proj["trial_hooks"] = [h.strip() for h in a.hooks.split("|") if h.strip()]
        if a.trim_start is not None: proj["trim_start"] = a.trim_start; retime = True
        if a.trim_end is not None: proj["trim_end"] = a.trim_end; retime = True
        if a.no_silence_cut: proj["silence_cut"] = False
        if "--style" in sys.argv: proj["style"] = a.style
        proj["fixes"] = proj.get("fixes", []) + a.fix
        render(proj, outdir, rerun_transcribe=retime or bool(a.cut))
        return

    if not a.clips:
        ap.error("give clips or --project")
    name = slug(a.name or Path(a.clips[0]).stem)
    outdir = ROOT / "edits" / name
    work = outdir / "_work"
    work.mkdir(parents=True, exist_ok=True)
    parts = []
    starts = [float(x) for x in a.starts.split(",")] if a.starts else []
    for i, c in enumerate(a.clips):
        print(f"normalizing {Path(c).name}…")
        p = work / f"norm_{i}.mp4"
        normalize(Path(c).expanduser(), p, each=a.each, start=starts[i] if i < len(starts) else None, mute=a.mute)
        parts.append(p)
    concat(parts, work / "joined.mp4")
    proj = {"name": name, "clips": [str(Path(c).expanduser().resolve()) for c in a.clips], "style": a.style,
            "hook": a.hook or "", "trial_hooks": [h.strip() for h in (a.hooks or "").split("|") if h.strip()],
            "cuts": pc(a.cut), "trim_start": a.trim_start or 0.0, "trim_end": a.trim_end or 0.0,
            "silence_cut": not a.no_silence_cut, "fixes": a.fix, "script_id": a.script_id, "status": "review",
            "speed": a.speed or 1.0, "tight": a.tight}
    if a.cards:
        cj = json.loads(Path(a.cards).read_text())
        proj["cards"], proj["emphasis"] = cj.get("cards", []), cj.get("emphasis", [])
    render(proj, outdir, rerun_transcribe=True)


if __name__ == "__main__":
    main()
