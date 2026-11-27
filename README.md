# fb-view-tracker

TikTok and Facebook part of an influencer view tracker. Every 5 minutes it asks a Google Sheet
(Apps Script web app) which videos are due and which TikTok profiles to watch, reads public counts
with [yt-dlp](https://github.com/yt-dlp/yt-dlp), and sends the readings back. Instagram and YouTube
are read inside the Google Sheet with the official APIs.

No secrets or data are stored in this repo. The sheet link and password are GitHub Actions secrets.
