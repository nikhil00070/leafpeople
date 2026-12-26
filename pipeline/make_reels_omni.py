#!/usr/bin/env python3
"""Generate Leaf People reels with Gemini Omni 1.2 Flash (replaces the dead Replicate Veo route).

    python3 pipeline/make_reels_omni.py --check     # free: confirms the key and model work
    python3 pipeline/make_reels_omni.py             # the four test clips, one at a time, then stops
    python3 pipeline/make_reels_omni.py 18          # just one, by its number in the sheet
    python3 pipeline/make_reels_omni.py --all       # every reel not made yet, in posting order

Reads GEMINI_API_KEY from .env and never prints it. Never posts, queues or commits anything.
Clips and cost log: _reel_masters/omni/ (gitignored). A clip that already exists is skipped,
so re-running does not pay twice. Delete or rename a clip to make it again.
"""
import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get("OMNI_OUT") or ROOT / "_reel_masters" / "omni")
LOG = OUT / "costs.json"
API = os.environ.get("OMNI_API", "https://generativelanguage.googleapis.com/v1beta")
MODEL = "gemini-omni-1.2-flash"
SECONDS, RES = 8, "720p"
EST = 5792 * SECONDS * 12 / 1e6      # 720p = 5,792 tokens a second at $12 per million
MAX_TESTS, MAX_ALL = 3.00, 35.00      # stops before passing these, counted across all runs

REFS = ["b3-06", "b3-04", "b3-10"]   # Mindo, Borneo, Kauai
STYLE = ("Use the reference images only for mood, light, color and closeness of framing. Do not copy "
         "their people, places or objects. Fill the whole vertical frame, with no black bars. ")
END = " No music, no speech. No text, no logos, no black bars. Natural hands, no warping or morphing."

REELS = json.loads((ROOT / "pipeline" / "omni_reels.json").read_text(encoding="utf-8"))   # every reel, in date order
CLIPS = {r["n"]: r for r in REELS}
TESTS = [1, 18, 26, 33]


def key():
    k = os.environ.get("GEMINI_API_KEY", "")
    f = ROOT / ".env"
    if not k and f.exists():
        for line in f.read_text(encoding="utf-8-sig").splitlines():
            name, _, val = line.strip().removeprefix("export ").partition("=")
            if name.strip() == "GEMINI_API_KEY":
                k = val.strip().strip("\"'\u201c\u201d\u2018\u2019")
    if not k:
        sys.exit("No GEMINI_API_KEY found in .env")
    return k


class Refused(Exception):
    """Google turned down one request, usually a safety filter; other clips can still go ahead."""


def call(url, k, body=None, timeout=900):
    req = urllib.request.Request(url, headers={"x-goog-api-key": k, "Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        msg = e.read().decode("utf-8", "replace").replace(k, "[key hidden]")
        if e.code == 400 and body is not None:
            raise Refused(msg[:600]) from None
        sys.exit(f"Google said no ({e.code}):\n{msg[:1500]}\nFinished clips are safe. Run the same command to continue.")


def image(path):
    return {"type": "image", "mime_type": "image/jpeg", "data": base64.b64encode(path.read_bytes()).decode()}


def reference_images(reel):
    """Small, text-free copies: stills from the best past reels for mood, or Nik's own plant photos."""
    folder = ROOT / "_reel_masters" / "omni-refs"
    names = [f"{r}.jpg" for r in REFS] if reel["mood"] else [Path(p).name for p in reel["photos"]]
    missing = [n for n in names if not (folder / n).exists()]
    if missing:
        sys.exit(f"Reference pictures missing from {folder}: {missing}")
    return [image(folder / n) for n in names]


def find_video(node):
    if isinstance(node, dict):
        if (node.get("type") == "video" or str(node.get("mime_type", "")).startswith("video/")) \
                and (node.get("data") or node.get("uri")):
            return node
        node = list(node.values())
    if isinstance(node, list):
        for v in node:
            hit = find_video(v)
            if hit:
                return hit
    return None


def download(video, k):
    if video.get("data"):
        return base64.b64decode(video["data"])
    uri = video["uri"]
    if not uri.startswith(API.split("/v1beta")[0] + "/"):
        sys.exit("Unexpected download address; stopped so the key is not sent there.")
    file_url = uri.split(":download")[0]
    for _ in range(60):
        state = json.loads(call(file_url, k, timeout=60)).get("state")
        if state == "ACTIVE":
            break
        if state == "FAILED":
            sys.exit("Google failed to process the finished video.")
        time.sleep(5)
    return call(file_url + ":download?alt=media", k)


def main(argv):
    k = key()
    call(f"{API}/models/{MODEL}", k, timeout=60)
    print(f"Key works. Model {MODEL} is available.")
    if "--check" in argv:
        return
    everything = "--all" in argv
    want = [r["n"] for r in REELS] if everything else ([int(a) for a in argv if a.isdigit()] or TESTS)
    if any(n not in CLIPS for n in want):
        sys.exit("Reel numbers run from 1 to 55.")
    limit = MAX_TESTS if want == TESTS else MAX_ALL
    OUT.mkdir(parents=True, exist_ok=True)
    log = json.loads(LOG.read_text()) if LOG.exists() else []
    refused = 0
    for n in want:
        reel = CLIPS[n]
        name, dst = reel["slug"], OUT / f"{n:02d}-{reel['slug']}.mp4"
        spent = sum(x["est_usd"] for x in log)
        if dst.exists():
            print(f"#{n}: already made, skipping.")
            continue
        if spent + EST > limit:
            sys.exit(f"Stopped at about ${spent:.2f}: the next clip would pass the ${limit:.2f} limit.")
        content = reference_images(reel)
        content.append({"type": "text", "text": (STYLE if reel["mood"] else "") + reel["prompt"] + END})
        entry = {"clip": n, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "est_usd": round(EST, 3), "status": "sent"}
        log.append(entry)                       # logged before sending, so a dropped connection still counts
        LOG.write_text(json.dumps(log, indent=2))
        print(f"#{n} {name}: generating, this can take a few minutes...", flush=True)
        try:
            res = json.loads(call(f"{API}/interactions", k, {
                "model": MODEL, "input": content,
                "response_format": {"type": "video", "aspect_ratio": "9:16", "resolution": RES,
                                    "duration": f"{SECONDS}s", "delivery": "uri"}}))
        except Refused as e:
            entry.update(status="refused", est_usd=0)
            LOG.write_text(json.dumps(log, indent=2))
            print(f"#{n} was refused, moving on: {e}")
            refused += 1
            if refused == 3:
                sys.exit("Three refusals, so something is wrong. Stopped before spending more.")
            continue
        entry.update(status=res.get("status"), id=res.get("id"), usage=res.get("usage"))
        LOG.write_text(json.dumps(log, indent=2))
        video = find_video(res.get("steps") or res.get("outputs") or [])
        if not video:
            entry["status"] = "no video"
            LOG.write_text(json.dumps(log, indent=2))
            print(f"#{n}: no video came back (status {res.get('status')}); a safety filter may have blocked it. "
                  "Moving on.")
            continue
        dst.write_bytes(download(video, k))
        entry["status"] = "saved"
        LOG.write_text(json.dumps(log, indent=2))
        print(f"#{n} saved. Running total: about ${sum(x['est_usd'] for x in log):.2f}")
    print(f"\nDone. Nothing was posted or queued.\nClips: {OUT}")
    if sys.platform == "darwin":
        subprocess.run(["open", str(OUT)])


if __name__ == "__main__":
    main(sys.argv[1:])
