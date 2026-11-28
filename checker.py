"""TikTok + Facebook part of the Influencer View Tracker.

Every run (every 5 minutes):
  1. Asks the Google Sheet (Apps Script web app) what to do:
       track: TikTok / Facebook videos due for a reading
       watch: creators whose TikTok profile should be checked for a new Zobaze post
  2. Reads counts with yt-dlp, lists TikTok profiles with yt-dlp.
  3. Posts readings and newly found videos back to the sheet.
Secrets (GitHub Actions secrets): APPS_SCRIPT_URL, FB_SECRET.
Test mode: TEST_URL = space-separated links; TEST_LIST=1 lists profiles instead.
"""
import json
import os
import re
import subprocess
import urllib.parse
import urllib.request


def ytdlp_json(args, timeout=150):
    p = subprocess.run(["yt-dlp", "--no-warnings", "--skip-download"] + args,
                       capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        lines = p.stderr.strip().splitlines() or ["yt-dlp failed"]
        raise RuntimeError(lines[-1][:200])
    return json.loads(p.stdout)


def shown_views(title):
    """Facebook puts the displayed count in the page title, e.g. '59K views · 913 reactions'."""
    m = re.search(r"([\d.,]+)\s*([KM]?)\s+views", title or "")
    if not m:
        return None
    n = float(m.group(1).replace(",", ""))
    return int(round(n * {"": 1, "K": 1_000, "M": 1_000_000}[m.group(2)]))


def read_video(link):
    try:
        d = ytdlp_json(["-J", link])
    except Exception as e:  # noqa: BLE001 - report any failure as a reading error
        return {"error": str(e)}
    if d.get("view_count") is None:
        return {"error": "no view count on the page"}
    return {"id": d.get("id"), "views": d.get("view_count"), "likes": d.get("like_count"),
            "comments": d.get("comment_count"), "shares": d.get("repost_count"),
            "posted": d.get("timestamp"), "uploader": d.get("uploader") or d.get("channel"), "uploader_id": d.get("uploader_id"),
            "shown": shown_views(d.get("title")) if "facebook" in link else None}


def tiktok_latest(handle, n=8):
    d = ytdlp_json(["--flat-playlist", "--playlist-end", str(n), "-J", f"https://www.tiktok.com/@{handle}"])
    out = []
    for e in d.get("entries") or []:
        vid = e.get("id")
        out.append({"id": vid, "posted": e.get("timestamp"),
                    "text": " ".join(str(e.get(k) or "") for k in ("title", "description")),
                    "link": e.get("url") or f"https://www.tiktok.com/@{handle}/video/{vid}"})
    return out


def main():
    test = os.environ.get("TEST_URL", "").strip()
    if test:
        for u in test.split():
            if os.environ.get("TEST_LIST"):
                handle = u.rstrip("/").split("@")[-1]
                n = int(os.environ.get("TEST_N") or 3)
                if n <= 3:
                    print("LIST", u, "->", json.dumps(tiktok_latest(handle)[:3])[:600])
                else:  # full profile dump for creator research
                    d = ytdlp_json(["--flat-playlist", "--playlist-end", str(n), "-J", f"https://www.tiktok.com/@{handle}"], timeout=400)
                    keep = ("id", "timestamp", "duration", "view_count", "like_count", "comment_count", "repost_count",
                            "save_count", "title", "description", "track", "uploader", "channel")
                    print("PROFILE", json.dumps({k: d.get(k) for k in ("id", "title", "description", "channel", "uploader", "channel_follower_count")}))
                    for e in d.get("entries") or []:
                        print("POST", json.dumps({k: e.get(k) for k in keep}, ensure_ascii=False))
            else:
                print("VIDEO", u, "->", json.dumps(read_video(u)))
        return

    url, key = os.environ["APPS_SCRIPT_URL"], os.environ["FB_SECRET"]
    with urllib.request.urlopen(url + "?key=" + urllib.parse.quote(key), timeout=60) as r:
        todo = json.load(r)
    if todo.get("error"):
        raise SystemExit("sheet said: " + todo["error"])
    keyword = (todo.get("keyword") or "zobaze").lower()
    track, watch = todo.get("track", []), todo.get("watch", [])
    print(f"{len(track)} video(s) to read, {len(watch)} TikTok profile(s) to watch")

    found = []
    for w in watch:
        try:
            for v in tiktok_latest(w["tiktok"]):
                if (v["posted"] or 0) >= w["from"] and keyword in v["text"].lower():
                    found.append({"creator": w["creator"], "link": v["link"], "id": v["id"], "posted": v["posted"]})
        except Exception as e:  # noqa: BLE001
            print("watch error", w["tiktok"], e)

    results = []
    for t in track:
        res = read_video(t["link"])
        res["row"] = t["row"]
        results.append(res)
        print(t["row"], t["channel"], res.get("views"), res.get("error", ""))

    if not found and not results:
        return
    body = json.dumps({"key": key, "results": results, "found": found}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        print("sheet:", r.read().decode()[:200])


if __name__ == "__main__":
    main()
