# Nexus Dev — Auto Publisher

Publishes Nexus Dev content to the Facebook Page and the linked Instagram business account on a schedule.

- `content/dayXX/` — media for each day (JPEG images, MP4 reels)
- `content/schedule.json` — what to post and when (Cairo time)
- `content/published.json` — log of what was posted (written by the bot)
- `publisher/publish.py` — the publisher (Meta Graph API v26.0)
- `.github/workflows/publish.yml` — runs every 15 minutes

## One-time setup
1. Settings → Pages → Deploy from branch `main` / root.
2. Settings → Secrets and variables → Actions:
   - Secret `META_PAGE_TOKEN` — long-lived Page access token
   - Variable `MEDIA_BASE_URL` — `https://mahmoud-syam.github.io/nexus-autopublisher`
3. Actions → "Publish due posts" → Run workflow with *Dry run* ticked to test.
