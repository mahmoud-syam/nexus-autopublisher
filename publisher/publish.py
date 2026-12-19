"""Nexus Dev auto-publisher.

Reads content/schedule.json, publishes every item whose time has come to the
Facebook Page and the linked Instagram business account, and records results
in content/published.json so nothing is posted twice.

Secrets (GitHub → Settings → Secrets and variables → Actions):
  META_PAGE_TOKEN   long-lived Page access token
Variables:
  MEDIA_BASE_URL    public base URL of this repo's GitHub Pages site
"""
import json, os, sys, time, datetime as dt
import urllib.request, urllib.parse, urllib.error

API = "https://graph.facebook.com/v26.0"
TOKEN = os.environ.get("META_PAGE_TOKEN", "")
BASE = os.environ.get("MEDIA_BASE_URL", "").rstrip("/")
DRY = os.environ.get("DRY_RUN") == "1"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHED = os.path.join(ROOT, "content", "schedule.json")
DONE = os.path.join(ROOT, "content", "published.json")
CAIRO = dt.timezone(dt.timedelta(hours=2))
LINKS = os.path.join(ROOT, "content", "links.json")


def with_booking(item, page, plat):
    """Replace {{booking}} in the caption with the Page's booking line for this platform,
    and {{link_ar}} / {{link_en}} with the Page's site link line for this platform and language.
    The link itself lives in content/links.json, so it can be changed in one place."""
    cap = item.get("caption", "")
    if not any(k in cap for k in ("{{booking}}", "{{link_ar}}", "{{link_en}}")):
        return item
    try:
        cfg = json.load(open(LINKS)).get(page) or {}
    except Exception as e:
        print(f"ERR content/links.json: {e}")
        cfg = {}
    line = (cfg.get(plat) or "").replace("{url}", cfg.get("url", "")) if cfg.get("url") else ""
    cap = cap.replace("{{booking}}", line)
    for lang in ("ar", "en"):
        ln = ((cfg.get("site_link") or {}).get(lang) or {})
        url = ln.get("url", "")
        text = (ln.get(plat) or "").replace("{url}", url) if url else ""
        cap = cap.replace("{{link_" + lang + "}}", text)
    while "\n\n\n" in cap:
        cap = cap.replace("\n\n\n", "\n\n")
    return dict(item, caption=cap.strip())


def call(method, path, params=None, host=API, headers=None):
    params = dict(params or {})
    params["access_token"] = TOKEN
    data = urllib.parse.urlencode(params).encode()
    url = f"{host}/{path.lstrip('/')}"
    if method == "GET":
        req = urllib.request.Request(url + "?" + data.decode(), headers=headers or {})
    else:
        req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"{method} {path} -> {e.code}: {body[:600]}")


def media_url(rel):
    return f"{BASE}/{urllib.parse.quote(rel)}"


def wait_ig(container, tries=40, delay=10):
    for _ in range(tries):
        s = call("GET", container, {"fields": "status_code,status"})
        code = s.get("status_code")
        if code in ("FINISHED", "PUBLISHED"):
            return
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"IG container {container} {code}: {s.get('status')}")
        time.sleep(delay)
    raise RuntimeError(f"IG container {container} timed out")


# ---------------- Instagram ----------------
VALIDATE = os.environ.get("VALIDATE") == "1"

def ig_publish(ig, item):
    t, files, cap = item["type"], item["files"], item.get("caption", "")
    if t == "image":
        c = call("POST", f"{ig}/media", {"image_url": media_url(files[0]), "caption": cap})["id"]
    elif t == "carousel":
        kids = [call("POST", f"{ig}/media", {"image_url": media_url(f), "is_carousel_item": "true"})["id"] for f in files]
        for k in kids:
            wait_ig(k, tries=12, delay=5)
        c = call("POST", f"{ig}/media", {"media_type": "CAROUSEL", "children": ",".join(kids), "caption": cap})["id"]
    elif t == "reel":
        p = {"media_type": "REELS", "video_url": media_url(files[0]), "caption": cap, "share_to_feed": "true"}
        if item.get("cover"):
            p["cover_url"] = media_url(item["cover"])
        c = call("POST", f"{ig}/media", p)["id"]
    elif t == "story":
        f = files[0]
        key = "video_url" if f.endswith(".mp4") else "image_url"
        c = call("POST", f"{ig}/media", {"media_type": "STORIES", key: media_url(f)})["id"]
    else:
        raise ValueError(t)
    wait_ig(c)
    if VALIDATE:
        return f"validated container {c} (not published)"
    return call("POST", f"{ig}/media_publish", {"creation_id": c})["id"]


# ---------------- Facebook Page ----------------
def fb_publish(page, item):
    t, files, cap = item["type"], item["files"], item.get("caption", "")
    if t == "image":
        return call("POST", f"{page}/photos", {"url": media_url(files[0]), "caption": cap})["id"]
    if t == "carousel":
        ids = [call("POST", f"{page}/photos", {"url": media_url(f), "published": "false"})["id"] for f in files]
        p = {"message": cap}
        for i, x in enumerate(ids):
            p[f"attached_media[{i}]"] = json.dumps({"media_fbid": x})
        return call("POST", f"{page}/feed", p)["id"]
    if t == "reel":
        start = call("POST", f"{page}/video_reels", {"upload_phase": "start"})
        vid = start["video_id"]
        call("POST", vid, host="https://rupload.facebook.com/video-upload/v26.0",
             headers={"Authorization": f"OAuth {TOKEN}", "file_url": media_url(files[0])})
        for _ in range(30):  # wait until upload is processed
            st = call("GET", vid, {"fields": "status"}).get("status", {})
            if st.get("uploading_phase", {}).get("status") == "complete":
                break
            time.sleep(5)
        call("POST", f"{page}/video_reels", {"upload_phase": "finish", "video_id": vid,
                                              "video_state": "PUBLISHED", "description": cap})
        return vid
    if t == "story":
        f = files[0]
        if f.endswith(".mp4"):
            return None  # FB video stories need a separate upload flow; IG only
        ph = call("POST", f"{page}/photos", {"url": media_url(f), "published": "false"})["id"]
        return call("POST", f"{page}/photo_stories", {"photo_id": ph}).get("post_id")
    raise ValueError(t)


DEFAULT_PAGE = os.environ.get("FB_PAGE_ID", "1406439575897273")  # Nexus Dev


def main():
    global TOKEN
    if not TOKEN or not BASE:
        print("Setup not finished: META_PAGE_TOKEN secret or MEDIA_BASE_URL variable missing. Skipping."); return
    sched = json.load(open(SCHED))
    # Posts you add yourself go in content/manual.json (same format), so schedule.json stays untouched.
    manual = os.path.join(ROOT, "content", "manual.json")
    if os.path.exists(manual):
        try:
            sched += json.load(open(manual))
        except Exception as e:
            print(f"ERR content/manual.json is not valid JSON, skipping it: {e}")
    done = json.load(open(DONE)) if os.path.exists(DONE) else {}
    now = dt.datetime.now(CAIRO)
    late = dt.timedelta(hours=float(os.environ.get("MAX_LATE_HOURS", "2")))
    due = [i for i in sched if i["id"] not in done and now - late <= dt.datetime.fromisoformat(i["when"]) <= now]
    if VALIDATE:  # test the next 24h of posts on Instagram without publishing
        due = [i for i in sched if i["id"] not in done and now <= dt.datetime.fromisoformat(i["when"]) <= now + dt.timedelta(hours=float(os.environ.get("VALIDATE_HOURS", "48")))]
    if not due and os.environ.get("CHECK") != "1":
        print("Nothing due."); return
    # The secret is a system-user token that can reach several Pages (Nexus Dev, DENTOX, ...).
    # Each schedule item may name its Page with "page"; items without it go to DEFAULT_PAGE.
    master = TOKEN
    accts = call("GET", "me/accounts", {"fields": "id,name,access_token,instagram_business_account"}).get("data", [])
    by_id = {a["id"]: a for a in accts}
    if os.environ.get("CHECK") == "1":
        for a in accts:
            ig = (a.get("instagram_business_account") or {}).get("id")
            TOKEN = a["access_token"]
            lim = call("GET", f"{ig}/content_publishing_limit", {"fields": "quota_usage,config"}) if ig else "IG not linked"
            print(f"Page {a.get('name')} ({a['id']}) · IG {ig} · limit {lim}")
        print("Connection OK."); return
    groups = {}
    for item in due:
        groups.setdefault(item.get("page", DEFAULT_PAGE), []).append(item)
    for page, items in groups.items():
        pg = by_id.get(page)
        if not pg:
            print(f"ERR page {page} is not available to the bot token; skipping {len(items)} item(s)")
            continue
        TOKEN = pg["access_token"]
        ig = (pg.get("instagram_business_account") or {}).get("id")
        print(f"Page {pg.get('name')} ({page}) · IG {ig}")
        for item in sorted(items, key=lambda i: i["when"]):
            rec = {"at": now.isoformat(), "type": item["type"], "page": page}
            plats = ["instagram"] if VALIDATE else item.get("platforms", ["facebook", "instagram"])
            for plat in plats:
                try:
                    if DRY:
                        rec[plat] = "dry-run"; continue
                    it = with_booking(item, page, plat)
                    if plat == "instagram":
                        if not ig: raise RuntimeError("Instagram is not linked to the Page")
                        rec[plat] = ig_publish(ig, it)
                    else:
                        rec[plat] = fb_publish(page, it)
                    print(f"OK  {item['id']} → {plat}: {rec[plat]}")
                except Exception as e:
                    rec[plat + "_error"] = str(e)[:500]
                    print(f"ERR {item['id']} → {plat}: {e}")
            if VALIDATE:
                continue
            done[item["id"]] = rec
            json.dump(done, open(DONE, "w"), indent=2, ensure_ascii=False)
        TOKEN = master

if __name__ == "__main__":
    main()
