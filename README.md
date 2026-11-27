# fb-view-tracker

Reads public Facebook video view counts every 5 minutes with [yt-dlp](https://github.com/yt-dlp/yt-dlp)
and sends them to a Google Sheet (Apps Script web app). Part of an influencer view tracker:
YouTube, Instagram and TikTok are checked inside the Google Sheet; Facebook is checked here.

No secrets or data are stored in this repo. The sheet link and password are GitHub Actions secrets.
