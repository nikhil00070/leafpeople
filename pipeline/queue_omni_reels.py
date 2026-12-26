#!/usr/bin/env python3
"""Put finished Omni clips into the Instagram queue (leafpeople.app/instagram).

    python3 pipeline/queue_omni_reels.py            # add finished clips to the queue on this Mac
    python3 pipeline/queue_omni_reels.py --push     # same, then publish the queue to the website

Add --until 2027-01-31 to queue only the reels up to that date. Every push stores a full copy of the
site on Vercel's free 10 GB, so queue about a month at a time.

    python3 pipeline/queue_omni_reels.py --hold --push   # finish the clips not queued yet and park them
    python3 pipeline/queue_omni_reels.py --land 14       # queue parked reels dated in the next 14 days

Parked reels sit in reel_hold/, which is in the repo but not on the website. The daily "Publish to
Instagram" workflow runs --land 14, so they reach the queue two weeks ahead without anyone's help.

Each clip gets the house headline, a cover and the AI label, and takes its planned date from
omni_reels.json. The photo that held that date moves to the end of the queue; nothing is dropped.
Posted, past and today's posts are never touched. Safe to run again as more clips are finished.
Pushing matters: the daily auto-poster only sees what has been pushed.
"""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
POSTS = ROOT / "instagram" / "posts.json"
START = dt.date(2026, 6, 7)
HOLD = ROOT / "reel_hold"
CLIPS = Path(os.environ.get("OMNI_OUT") or ROOT / "_reel_masters" / "omni")
REELS = json.loads((ROOT / "pipeline" / "omni_reels.json").read_text(encoding="utf-8"))
CTA = "Follow @leafpeople.app for the rarest plants on earth, daily."
TAGS = ["#leafpeopleapp", "#aroids", "#rareplants", "#aroidsofinstagram", "#houseplant"]
CODE = ["pipeline/make_reels_omni.py", "pipeline/queue_omni_reels.py", "pipeline/omni_reels.json",
        "pipeline/post_to_instagram.py", ".github/workflows/instagram-publish.yml", ".vercelignore"]


def git(*a, check=True):
    return subprocess.run(["git", "-C", str(ROOT), *a], check=check, text=True, capture_output=True)


def finish(clip, lines, video, cover):
    """Scale to 1080x1920, show the headline (or several, one after another) and even out the sound."""
    import add_hook
    ff = add_hook.ffmpeg()
    video.parent.mkdir(parents=True, exist_ok=True)
    cover.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        args, last = [], "b"
        vf = "[0:v]scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920,setsar=1[b]"
        for i, (start, text) in enumerate(lines, 1):
            png = Path(td) / f"{i}.png"
            add_hook.make_overlay(text, png)
            args += ["-loop", "1", "-i", str(png)]
            end = lines[i][0] if i < len(lines) else 999
            fade = "format=rgba,fade=in:st=0.3:d=0.7:alpha=1" if i == 1 else "format=rgba"
            vf += (f";[{i}:v]{fade}[o{i}];[{last}][o{i}]overlay=0:0:shortest=1:"
                   f"enable='gte(t,{start})*lt(t,{end})'[v{i}]")
            last = f"v{i}"
        tmp = Path(td) / "out.mp4"
        subprocess.run([ff, "-y", "-v", "error", "-i", str(clip), *args, "-filter_complex",
                        vf + f";[{last}]format=yuv420p[v]", "-map", "[v]", "-map", "0:a?",
                        "-af", "loudnorm=I=-20:TP=-2:LRA=11", "-ar", "48000", "-c:v", "libx264", "-crf", "20",
                        "-preset", "medium", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(tmp)],
                       check=True)
        video.write_bytes(tmp.read_bytes())
    subprocess.run([ff, "-y", "-v", "error", "-ss", "2.2", "-i", str(video), "-frames:v", "1", "-q:v", "3",
                    str(cover)], check=True)


def main(argv):
    push, hold, land = "--push" in argv, "--hold" in argv, "--land" in argv
    until = argv[argv.index("--until") + 1] if "--until" in argv else "9999"
    if push:                                    # start from the live queue: the bot marks posts as posted there
        git("pull", "--rebase", "--autostash", "origin", "main")
    posts = json.loads(POSTS.read_text(encoding="utf-8"))
    today = dt.date.today()
    if land:
        until = (today + dt.timedelta(days=int(argv[argv.index("--land") + 1]))).isoformat()
    by_id = {p["id"]: p for p in posts}
    reserved = {r["date"] for r in REELS}
    files, added, late, moves, held = [], [], [], [], 0

    for r in REELS:
        clip = CLIPS / f"{r['n']:02d}-{r['slug']}.mp4"
        pid = f"omni-{r['n']:02d}"
        old = by_id.get(pid)
        if r["date"] > until or (old and old["status"] == "posted"):
            continue
        rel_v, rel_c = f"videos/instagram/{pid}.mp4", f"images/instagram/{pid}-cover.jpg"
        video, cover = ROOT / rel_v, ROOT / rel_c
        parked = [(HOLD / video.name, video), (HOLD / cover.name, cover)]
        if land:
            waiting = [(a, b) for a, b in parked if a.exists()]
            if not all(a.exists() or b.exists() for a, b in parked):
                continue
            moves += waiting
        elif not clip.exists():
            continue
        elif hold:
            if old:
                continue
            (hv, _), (hc, _) = parked
            if not hv.exists() or not hc.exists() or hv.stat().st_mtime < clip.stat().st_mtime:
                finish(clip, r.get("lines") or [[0, r["hook"]]], hv, hc)
            files += [str(hv.relative_to(ROOT)), str(hc.relative_to(ROOT))]
            held += 1
            print(f"  {r['date']}  #{r['n']:<2} {r['hook']}")
            continue
        elif not video.exists() or not cover.exists() or video.stat().st_mtime < clip.stat().st_mtime:
            finish(clip, r.get("lines") or [[0, r["hook"]]], video, cover)
        files += [rel_v, rel_c]
        if old:
            continue
        date = dt.date.fromisoformat(r["date"])
        if date <= today:
            late.append(r)
            continue
        taken = {p["date"] for p in posts}
        for p in posts:                         # move the photo holding this date to the first free day at the end
            if p["date"] == r["date"]:
                assert p["status"] != "posted", f"{r['date']} is already posted"
                if "img_ready" not in p:
                    p["img_ready"] = f"/images/ig_ready/d{p['day']:02d}.jpg"
                d = max(dt.date(2027, 1, 31), today)
                while d.isoformat() in taken or d.isoformat() in reserved:
                    d += dt.timedelta(days=1)
                p["date"], p["day"] = d.isoformat(), (d - START).days + 1
        post = {"id": pid, "day": (date - START).days + 1, "date": r["date"], "phase": "lifestyle",
                "branch": "model-reels", "status": "draft", "title": r["hook"], "image": f"/{rel_c}",
                "img_ready": f"/{rel_c}", "video": f"/{rel_v}", "reel": True, "ai_generated": True,
                "caption": r["caption"], "hashtags": list(TAGS), "cta": CTA, "hook": r["hook"],
                "metrics": {"likes": 0, "comments": 0, "saves": 0, "follows": 0, "reach": 0}}
        posts.append(post)
        by_id[pid] = post
        added.append(r)

    posts.sort(key=lambda p: p["day"])
    assert len({p["day"] for p in posts}) == len(posts), "two posts share a day"
    if added:
        POSTS.write_text(json.dumps(posts, indent=2) + "\n", encoding="utf-8")
    for a, b in moves:                          # after the queue is saved, so a stop here is picked up next run
        b.parent.mkdir(parents=True, exist_ok=True)
        a.replace(b)
        files.append(str(b.relative_to(ROOT)))
        if git("ls-files", "--", str(a.relative_to(ROOT))).stdout:      # record that it left reel_hold/
            files.append(str(a.relative_to(ROOT)))
    for r in added:
        print(f"  {r['date']}  #{r['n']:<2} {r['hook']}")
    for r in late:
        print(f"  NOT QUEUED #{r['n']} {r['hook']}: its date ({r['date']}) has passed. Change it in omni_reels.json.")
    print(f"{held} finished and parked. Each joins the queue by itself two weeks before its date." if hold
          else f"{len(added)} added to the queue, each with the AI label.")

    if push:
        git("add", "--", "instagram/posts.json", *CODE, *files)
        if git("diff", "--cached", "--quiet", check=False).returncode:
            git("commit", "-m", f"Instagram: park {held} reels to land by themselves" if hold
                else f"Instagram: queue {len(added)} AI-labelled reels")
        git("push", "origin", "HEAD:main")
        print("Pushed. The site updates in a minute or two: https://leafpeople.app/instagram")
    elif added:
        print("On this Mac only. Run again with --push to publish the queue.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except subprocess.CalledProcessError as e:
        sys.exit(f"Failed: {' '.join(map(str, e.cmd[:6]))}\n{e.stderr or ''}")
