"""One-off: swap the old Dentox site address for the new domain in captions already published.

MODE=list   only reads the Dentox Page's Facebook posts and videos and its Instagram media,
            and writes content/link-edit-report.json with every caption that holds OLD.
MODE=one    edits the first Facebook caption found, reads it back, records it.
MODE=all    edits every Facebook caption found (paced), then tries Instagram captions.
Only OLD -> NEW is changed; every other character of the caption stays as it is.
It stops at the first rate-limit or policy error from Meta.
"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import publish as P

PAGE = "1535208469675343"
OLD = "https://dentox-1fs.pages.dev/"
OLD_BARE = "dentox-1fs.pages.dev/"
NEW = "https://www.dentox.app/"
MODE = os.environ.get("MODE", "list")
PAUSE = float(os.environ.get("PAUSE", "20"))
REPORT = os.path.join(P.ROOT, "content", "link-edit-report.json")
STOP_CODES = {4, 17, 32, 368, 613, 9, 341}


def swap(text):
    return text.replace(OLD, NEW).replace(OLD_BARE, NEW.replace("https://", ""))


def pages(path, params):
    out, nxt = [], None
    while True:
        p = dict(params, limit=100)
        if nxt: p["after"] = nxt
        r = P.call("GET", path, p)
        out += r.get("data", [])
        nxt = (r.get("paging") or {}).get("cursors", {}).get("after")
        if not nxt or not r.get("data") or not (r.get("paging") or {}).get("next"):
            return out


def err_code(e):
    s = str(e)
    for c in STOP_CODES:
        if f'"code":{c},' in s.replace(" ", "") or f'"code":{c}}}' in s.replace(" ", ""):
            return c
    return None


def main():
    master = P.TOKEN
    accts = P.call("GET", "me/accounts", {"fields": "id,name,access_token,instagram_business_account"}).get("data", [])
    pg = {a["id"]: a for a in accts}[PAGE]
    P.TOKEN = pg["access_token"]
    ig = (pg.get("instagram_business_account") or {}).get("id")
    rep = {"mode": MODE, "facebook": [], "instagram": [], "stopped": None}

    posts = pages(f"{PAGE}/published_posts", {"fields": "id,message,created_time,permalink_url"})
    vids = pages(f"{PAGE}/videos", {"fields": "id,description,created_time,permalink_url"})
    fb = [{"kind": "post", "id": p["id"], "text": p.get("message", ""), "at": p.get("created_time"), "url": p.get("permalink_url")}
          for p in posts if OLD_BARE in p.get("message", "")]
    fb += [{"kind": "video", "id": v["id"], "text": v.get("description", ""), "at": v.get("created_time"), "url": v.get("permalink_url")}
           for v in vids if OLD_BARE in v.get("description", "")]
    media = pages(f"{ig}/media", {"fields": "id,caption,timestamp,permalink,media_type"}) if ig else []
    igs = [{"id": m["id"], "text": m.get("caption", ""), "at": m.get("timestamp"), "url": m.get("permalink"), "type": m.get("media_type")}
           for m in media if OLD_BARE in (m.get("caption") or "")]
    if MODE == "scan_soon":
        terms = ("قريبًا", "قريبا", "قريباً", "Coming soon", "coming soon", "COMING SOON", "soon for")
        hit = lambda t: [w for w in terms if w in (t or "")]
        rep = {"mode": MODE,
               "facebook_posts": [{"id": p["id"], "at": p.get("created_time"), "url": p.get("permalink_url"), "lines": [l for l in p.get("message", "").splitlines() if hit(l)]} for p in posts if hit(p.get("message"))],
               "facebook_videos": [{"id": v["id"], "at": v.get("created_time"), "url": v.get("permalink_url"), "lines": [l for l in v.get("description", "").splitlines() if hit(l)]} for v in vids if hit(v.get("description"))],
               "instagram": [{"id": m["id"], "at": m.get("timestamp"), "url": m.get("permalink"), "type": m.get("media_type"), "lines": [l for l in (m.get("caption") or "").splitlines() if hit(l)]} for m in media if hit(m.get("caption"))]}
        json.dump(rep, open(REPORT, "w"), indent=2, ensure_ascii=False)
        print({k: len(v) for k, v in rep.items() if isinstance(v, list)}); P.TOKEN = master; return
    rep["counts"] = {"fb_posts_scanned": len(posts), "fb_videos_scanned": len(vids), "ig_scanned": len(media),
                     "fb_with_old": len(fb), "ig_with_old": len(igs)}
    print(json.dumps(rep["counts"]))

    todo = fb[:1] if MODE == "one" else fb if MODE == "all" else []
    if MODE == "all":  # videos first: a reel's feed post usually follows its video's description
        todo = [x for x in fb if x["kind"] == "video"] + [x for x in fb if x["kind"] == "post"]
    for i, x in enumerate(todo):
        if x["kind"] == "post" and MODE == "all":
            cur = P.call("GET", x["id"], {"fields": "message"}).get("message", "")
            if OLD_BARE not in cur:
                rep["facebook"].append({"kind": "post", "id": x["id"], "at": x["at"], "ok": True, "followed_video": True})
                continue
            x["text"] = cur
        new = swap(x["text"])
        r = {"kind": x["kind"], "id": x["id"], "at": x["at"], "url": x["url"]}
        try:
            if x["kind"] == "video":
                P.call("POST", x["id"], {"description": new})
                back = P.call("GET", x["id"], {"fields": "description"}).get("description", "")
            else:
                P.call("POST", x["id"], {"message": new})
                got = P.call("GET", x["id"], {"fields": "message,full_picture"})
                back = got.get("message", "")
                r["has_picture"] = bool(got.get("full_picture"))
            r["ok"] = back == new
            r["only_link_changed"] = back == new and back != x["text"]
        except Exception as e:
            r["error"] = str(e)[:400]
            c = err_code(e)
            if c is not None:
                rep["stopped"] = f"Meta code {c}"; rep["facebook"].append(r); break
        rep["facebook"].append(r)
        print("FB", r.get("ok"), r.get("error", "")[:200])
        if i + 1 < len(todo): time.sleep(PAUSE)

    if MODE == "all" and not rep["stopped"]:
        for i, x in enumerate(igs):
            r = {"id": x["id"], "at": x["at"], "url": x["url"]}
            try:
                P.call("POST", x["id"], {"caption": swap(x["text"])})
                back = P.call("GET", x["id"], {"fields": "caption"}).get("caption", "")
                r["ok"] = back == swap(x["text"])
            except Exception as e:
                r["error"] = str(e)[:400]
                rep["instagram"].append(r)
                if i == 0:  # first refusal: Instagram does not take caption edits through the API
                    rep["instagram_note"] = "Instagram refused the first caption edit; the rest were not tried."
                    break
                if err_code(e) is not None:
                    rep["stopped"] = "instagram limit"; break
                continue
            rep["instagram"].append(r)
            time.sleep(PAUSE)
    else:
        rep["instagram"] = [{"id": x["id"], "at": x["at"], "url": x["url"]} for x in igs]
    if MODE == "list":
        rep["facebook"] = [{k: x[k] for k in ("kind", "id", "at", "url")} for x in fb]
    json.dump(rep, open(REPORT, "w"), indent=2, ensure_ascii=False)
    P.TOKEN = master


if __name__ == "__main__":
    main()
