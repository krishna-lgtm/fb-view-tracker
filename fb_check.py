"""Facebook view checker for the Influencer View Tracker.

Every run: asks the Google Sheet (Apps Script web app) which Facebook videos are being
tracked, reads each one's public counts with yt-dlp, and posts the readings back.
Secrets come from GitHub Actions secrets: APPS_SCRIPT_URL, FB_SECRET.
Test mode: set TEST_URL to read one video and print it (no sheet needed).
"""
import json
import os
import re
import subprocess
import urllib.parse
import urllib.request


def check(link):
    p = subprocess.run(["yt-dlp", "--skip-download", "--no-warnings", "-J", link],
                       capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        lines = p.stderr.strip().splitlines() or ["yt-dlp failed"]
        return {"error": lines[-1][:200]}
    d = json.loads(p.stdout)
    if d.get("view_count") is None:
        return {"error": "no view count on the page"}
    return {"id": d.get("id"), "views": d.get("view_count"), "likes": d.get("like_count"),
            "comments": d.get("comment_count"), "posted": d.get("timestamp"),
            "shown": shown_views(d.get("title") or "")}


def shown_views(title):
    """Facebook puts the displayed count in the page title, e.g. '59K views · 913 reactions'."""
    m = re.search(r"([\d.,]+)\s*([KM]?)\s+views", title)
    if not m:
        return None
    n = float(m.group(1).replace(",", ""))
    return int(round(n * {"": 1, "K": 1_000, "M": 1_000_000}[m.group(2)]))


def main():
    test = os.environ.get("TEST_URL", "").strip()
    if test:
        for u in test.split():
            if os.environ.get("TEST_LIST"):
                p = subprocess.run(["yt-dlp", "--flat-playlist", "--playlist-end", "5", "--no-warnings",
                                    "--print", "%(id)s | %(timestamp)s | %(view_count)s | %(title).60s", u],
                                   capture_output=True, text=True, timeout=180)
                print("LIST", u, "->", (p.stdout.strip() or p.stderr.strip().splitlines()[-1:]))
            else:
                print("VIDEO", u, "->", json.dumps(check(u)))
        return
    url, key = os.environ["APPS_SCRIPT_URL"], os.environ["FB_SECRET"]
    with urllib.request.urlopen(url + "?key=" + urllib.parse.quote(key), timeout=60) as r:
        videos = json.load(r).get("videos", [])
    print(f"{len(videos)} Facebook video(s) to check")
    if not videos:
        return
    results = []
    for v in videos:
        res = check(v["link"])
        res["row"] = v["row"]
        results.append(res)
        print(v["row"], res.get("views"), res.get("error", ""))
    body = json.dumps({"key": key, "results": results}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        print(r.read().decode()[:200])


if __name__ == "__main__":
    main()
