"""Copy videos straight off a USB-connected iPhone (no iCloud needed).

Uses pymobiledevice3 (the same AFC channel Finder uses). Read-only: nothing on the
phone is changed or deleted.

  list     --since 2026-12-15 [--until 2026-12-23] [--near LAT,LON,KM]
  download --since ... [--until ...] [--near LAT,LON,KM] [--out footage/inbox]

--near filters by the GPS tag inside each video (checked after copying; clips
that don't match are removed from the staging folder, never from the phone).
The phone must be unlocked and must have trusted this Mac.
"""
import argparse, asyncio, datetime as dt, math, os, re, shutil, sys, warnings

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(__file__))
from common import ROOT, ffmpeg  # noqa: E402

from pymobiledevice3.lockdown import create_using_usbmux  # noqa: E402
from pymobiledevice3.services.afc import AfcService  # noqa: E402

VIDEO = (".MOV", ".MP4", ".M4V")


async def aw(x):
    return (await x) if asyncio.iscoroutine(x) else x


def km(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def video_gps(path):
    import subprocess
    r = subprocess.run([ffmpeg(), "-hide_banner", "-i", path], capture_output=True, text=True)
    m = re.search(r"location(?:\.ISO6709)?\s*:\s*([+-]\d+\.\d+)([+-]\d+\.\d+)", r.stderr)
    return (float(m.group(1)), float(m.group(2))) if m else None


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["list", "download"])
    ap.add_argument("--since", required=True)
    ap.add_argument("--until")
    ap.add_argument("--near", help="LAT,LON,KM")
    ap.add_argument("--out", default=str(ROOT / "footage" / "inbox"))
    a = ap.parse_args()
    since = dt.datetime.fromisoformat(a.since)
    until = dt.datetime.fromisoformat(a.until) + dt.timedelta(days=1) if a.until else dt.datetime.now() + dt.timedelta(days=1)
    near = tuple(map(float, a.near.split(","))) if a.near else None

    try:
        ld = await aw(create_using_usbmux())
    except Exception as e:
        sys.exit(f"Couldn't reach the iPhone (unlock it and tap Trust): {e}")
    afc = AfcService(ld)
    dirs = sorted(d for d in await aw(afc.listdir("/DCIM")) if d.endswith("APPLE"))
    found = []
    for d in reversed(dirs):
        files = await aw(afc.listdir(f"/DCIM/{d}"))
        older = 0
        for f in files:
            if not f.upper().endswith(VIDEO):
                continue
            st = await aw(afc.stat(f"/DCIM/{d}/{f}"))
            when = st.get("st_birthtime") or st.get("st_mtime")
            if since <= when < until:
                found.append((when, d, f, st["st_size"]))
            elif when < since:
                older += 1
        if older and not any(x[1] == d for x in found):
            break  # folders are chronological; stop once a folder is all older
    found.sort()
    print(f"{len(found)} videos between {since:%b %d} and {until:%b %d}")

    if a.cmd == "list":
        for when, d, f, size in found:
            print(f"  {when:%Y-%m-%d %H:%M}  {d}/{f}  {size/1e6:.0f}MB")
        return

    stage = ROOT / "footage" / "_phone_staging"
    stage.mkdir(parents=True, exist_ok=True)
    os.makedirs(a.out, exist_ok=True)
    kept = 0
    for when, d, f, size in found:
        dst = os.path.join(a.out, f)
        if os.path.exists(dst):
            continue
        tmp = str(stage / f)
        data = await aw(afc.get_file_contents(f"/DCIM/{d}/{f}"))
        with open(tmp, "wb") as fh:
            fh.write(data)
        g = video_gps(tmp)
        ok = near is None or (g is not None and km(g, near[:2]) <= near[2])
        tag = f"{g[0]:.3f},{g[1]:.3f}" if g else "no-gps"
        print(f"  {'KEEP' if ok else 'skip'} {when:%m-%d %H:%M} {f} {size/1e6:.0f}MB {tag}")
        if ok:
            shutil.move(tmp, dst)
            kept += 1
        else:
            os.remove(tmp)
    print(f"copied {kept} clips to {a.out}")


if __name__ == "__main__":
    asyncio.run(main())
