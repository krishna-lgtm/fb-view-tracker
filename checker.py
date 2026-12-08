"""TikTok + Facebook part of the Influencer View Tracker.

Every run (every 5 minutes):
  1. Asks the Google Sheet (Apps Script web app) what to do:
       track: TikTok / Facebook videos due for a reading
       watch: creators whose TikTok profile should be checked for a new Zobaze post
  2. Reads counts with yt-dlp, lists TikTok profiles with yt-dlp.
  3. Posts readings and newly found videos back to the sheet.
Secrets (GitHub Actions secrets): APPS_SCRIPT_URL, FB_SECRET, SLACK_TOKEN, SLACK_USER.
Also watches the sheet: if the sheet stops answering, or its own 5-minute timer stops, KK gets a Slack DM from here
(the sheet cannot report its own death).
Test mode: TEST_URL = space-separated links; TEST_LIST=1 lists profiles instead.
"""
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request


STATE = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "tracker_watch.json")
SHEET_TIMER_LATE_MIN = 12   # the sheet's timer runs every 5 minutes; 12 = it missed a run


def slack(text):
    token, user = os.environ.get("SLACK_TOKEN"), os.environ.get("SLACK_USER")
    print("ALERT:", text)
    if not token or not user:
        return
    req = urllib.request.Request("https://slack.com/api/chat.postMessage",
                                 data=json.dumps({"channel": user, "text": "[GitHub watchdog] " + text}).encode(),
                                 headers={"Content-Type": "application/json; charset=utf-8", "Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.load(r)
        if not d.get("ok"):
            print("slack error:", d.get("error"))
    except Exception as e:  # noqa: BLE001
        print("slack error:", e)


def load_state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {"sheet_fails": 0, "alerted": []}


def save_state(st):
    with open(STATE, "w") as f:
        json.dump(st, f)


def problem(st, key, text):
    """Alert once per problem; 'fixed' messages come from all_clear()."""
    if key not in st["alerted"]:
        slack(text)
        st["alerted"].append(key)


def all_clear(st, key, text):
    if key in st["alerted"]:
        slack(text)
        st["alerted"].remove(key)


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
    """Read once; if that fails quickly, wait 30 s and try once more, so a one-off hiccup
    from TikTok/Facebook does not cost a reading or send an alert. A slow failure (over
    60 s, e.g. a timeout) is not retried, so the 5-minute rhythm is kept."""
    started = time.time()
    res = read_once(link)
    if res.get("error") and time.time() - started < 60:
        print("retrying in 30 s after:", res["error"][:120])
        time.sleep(30)
        res = read_once(link)
    return res


FB_LIST_VIDEO = re.compile(r'\\"video_id\\":\\"(\d+)\\"')


def ytdlp_page(link, timeout=150):
    """yt-dlp details plus the raw page it read (Facebook keeps the play counts there)."""
    with tempfile.TemporaryDirectory() as tmp:
        p = subprocess.run(["yt-dlp", "--no-warnings", "--skip-download", "--write-pages", "-J", link],
                           capture_output=True, text=True, timeout=timeout, cwd=tmp)
        if p.returncode != 0:
            lines = p.stderr.strip().splitlines() or ["yt-dlp failed"]
            raise RuntimeError(lines[-1][:200])
        html = "".join(open(os.path.join(tmp, f), encoding="utf-8", errors="ignore").read()
                       for f in os.listdir(tmp) if f.endswith(".dump"))
    return json.loads(p.stdout), html


def fb_video_list(html):
    """{video id: play count} from the creator's video list on a Facebook video page.
    The list never includes the page's own video, so we read it from another video's page."""
    out, hits = {}, [(m.start(), m.group(1)) for m in FB_LIST_VIDEO.finditer(html)]
    for k, (pos, vid) in enumerate(hits):
        end = hits[k + 1][0] if k + 1 < len(hits) else pos + 6000
        m = re.search(r'"play_count":(\d+)', html[pos:min(end, pos + 6000)])
        if m and vid not in out:
            out[vid] = int(m.group(1))
    return out


def read_facebook(link):
    """Facebook: views from the video's own page (as before) plus plays from the creator's
    video list, read from another of her videos' pages (8 Dec 2026, per KK). Plays go to the
    sheet's "Plays (Facebook)" column, so if Facebook hides the view count we still have plays."""
    d, html = ytdlp_page(link)
    vid = str(d.get("id") or "")
    plays = None
    for other in [v for v in fb_video_list(html) if v != vid][:3]:
        try:
            _, h2 = ytdlp_page(f"https://www.facebook.com/watch/?v={other}")
        except Exception as e:  # noqa: BLE001 - try the next video in the list
            print("list page failed", other, str(e)[:120])
            continue
        plays = fb_video_list(h2).get(vid)
        if plays is not None:
            break
    if d.get("view_count") is None and plays is None:
        return {"error": "no view count on the page"}
    return {"id": vid, "views": d.get("view_count"), "likes": d.get("like_count"), "comments": d.get("comment_count"),
            "shares": d.get("repost_count"), "posted": d.get("timestamp"),
            "uploader": d.get("uploader") or d.get("channel"), "uploader_id": d.get("uploader_id"),
            "shown": plays}


def read_once(link):
    if "facebook.com" in link or "fb.watch" in link:
        try:
            return read_facebook(link)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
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
    st = load_state()
    try:
        with urllib.request.urlopen(url + "?key=" + urllib.parse.quote(key), timeout=60) as r:
            todo = json.load(r)
        if todo.get("error"):
            raise RuntimeError("sheet said: " + todo["error"])
    except Exception as e:  # noqa: BLE001
        st["sheet_fails"] += 1
        if st["sheet_fails"] >= 2:  # two 5-minute checks in a row
            problem(st, "sheet_down", f"The Google Sheet is not answering ({e}). No views are being saved for any channel. "
                                      "Check the sheet and Extensions → Apps Script → Executions.")
        save_state(st)
        raise SystemExit(f"sheet not answering: {e}")
    st["sheet_fails"] = 0
    all_clear(st, "sheet_down", "Fixed: the Google Sheet is answering again.")
    last_run = (todo.get("last_run") or 0) / 1000
    if last_run:
        late = (time.time() - last_run) / 60
        if late > SHEET_TIMER_LATE_MIN:
            problem(st, "sheet_timer", f"The sheet's 5-minute timer has not run for {late:.0f} minutes. "
                                       "Instagram and YouTube views are not being read, and the sheet's own alerts are off. "
                                       "Check Extensions → Apps Script → Triggers and Executions.")
        else:
            all_clear(st, "sheet_timer", "Fixed: the sheet's 5-minute timer is running again.")
    save_state(st)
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
