"""Provider-side status from public status pages and feeds.

Each provider in targets.json names a `kind` that says how to read its page.
A provider whose page cannot be read is `unknown`, never `down`: a missing
status page is not evidence of an outage.

States: up, maintenance, degraded, down, unknown.
"""
import datetime as dt
import json
import re
import xml.etree.ElementTree as ET

STATUSPAGE = {"none": "up", "minor": "degraded", "major": "down",
              "critical": "down", "maintenance": "maintenance"}
INSTATUS = {"UP": "up", "HASISSUES": "degraded", "UNDERMAINTENANCE": "maintenance"}
CACHET_COMPONENT = {1: "up", 2: "degraded", 3: "degraded", 4: "down"}
RANK = {"up": 0, "maintenance": 1, "unknown": 1, "degraded": 2, "down": 3}
RESOLVED = re.compile(r"\b(resolved|completed|fixed)\b", re.I)


def _matches(text, keywords):
    if not keywords:
        return True
    low = text.lower()
    return any(k.lower() in low for k in keywords)


def _parse_time(s):
    s = (s or "").strip()
    for fmt in (None, "%a, %d %b %Y %H:%M:%S %Z", "%a, %d %b %Y %H:%M:%S %z"):
        try:
            if fmt is None:
                t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
            else:
                t = dt.datetime.strptime(s, fmt)
            return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
        except ValueError:
            continue
    return None


def read_statuspage(body, p):
    ind = json.loads(body)["status"]["indicator"]
    state = STATUSPAGE.get(ind, "unknown")
    # Statuspage notes that `minor` flickers on localized events: report it,
    # but only count major or critical as the provider being down.
    return state, f"indicator {ind}"


def read_instatus(body, p):
    st = json.loads(body)["page"]["status"]
    return INSTATUS.get(st, "unknown"), f"page status {st}"


def read_gcp(body, p):
    """Google Cloud incidents.json: an incident with no `end` is ongoing."""
    active = []
    for inc in json.loads(body):
        if inc.get("end"):
            continue
        products = " ".join(x.get("title", "") for x in inc.get("affected_products", []))
        if _matches(products + " " + inc.get("external_desc", ""), p.get("match")):
            active.append(inc)
    if not active:
        return "up", "no ongoing incidents"
    worst = "down" if any(i.get("severity") == "high" for i in active) else "degraded"
    return worst, f"{len(active)} ongoing incident(s): {active[0].get('external_desc', '')[:120]}"


def read_stripe(body, p):
    doc = json.loads(body)
    large = str(doc.get("largestatus", "")).lower()
    state = "up" if large == "up" else ("down" if large == "down" else "degraded")
    return state, doc.get("message") or f"largestatus {large}"


def read_cachet(body, p):
    """Cachet components: worst component, optionally filtered by name.

    Handles Cachet 2 (`/api/v1/components`: data[].status is a number) and
    Cachet 3 (`/api/components`, JSON:API: data[].attributes.status.value).
    """
    comps = []
    for c in json.loads(body).get("data", []):
        a = c.get("attributes", c)
        if a.get("enabled") is False or not _matches(a.get("name", ""), p.get("match")):
            continue
        st = a.get("status")
        value = st.get("value") if isinstance(st, dict) else st
        human = st.get("human") if isinstance(st, dict) else a.get("status_name", st)
        comps.append((a.get("name"), CACHET_COMPONENT.get(value, "unknown"), human))
    if not comps:
        return "unknown", "no matching components"
    name, state, human = max(comps, key=lambda c: RANK[c[1]])
    return state, f"{name}: {human}"


def read_feed(body, p, now):
    """RSS or Atom: recent, unresolved items that match the keywords.

    Feeds have no machine-readable state, so this is a heuristic: an item
    newer than `window_hours` whose title does not say resolved counts as an
    open issue.
    """
    root = ET.fromstring(body)
    window = dt.timedelta(hours=p.get("window_hours", 6))
    items = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
    ns = "{http://www.w3.org/2005/Atom}"
    open_items = []
    for it in items:
        title = (it.findtext("title") or it.findtext(ns + "title") or "").strip()
        stamp = (it.findtext("pubDate") or it.findtext(ns + "updated")
                 or it.findtext(ns + "published"))
        text = " ".join(filter(None, [title, it.findtext("guid"), it.findtext("description"),
                                      it.findtext(ns + "id"), it.findtext(ns + "summary")]))
        when = _parse_time(stamp)
        if when is None or now - when > window:
            continue
        if RESOLVED.search(title) or not _matches(text, p.get("match")):
            continue
        open_items.append(title)
    if not open_items:
        return "up", f"no open items in the last {int(window.total_seconds() // 3600)} h"
    return "degraded", f"{len(open_items)} open item(s): {open_items[0][:120]}"


READERS = {"statuspage": read_statuspage, "instatus": read_instatus, "gcp": read_gcp,
           "stripe": read_stripe, "cachet": read_cachet}


def check(provider, fetch, timeout, now):
    """Return a provider result dict. `fetch(url, timeout)` -> (ok, status, ms, body)."""
    out = {"name": provider["name"], "kind": provider["kind"], "url": provider["url"],
           "page": provider.get("page", provider["url"])}
    ok, status, ms, body = fetch(provider["url"], timeout)
    out["ms"] = ms
    if not ok:
        out.update(state="unknown", detail=body if isinstance(body, str) else f"HTTP {status}")
        return out
    try:
        if provider["kind"] == "feed":
            state, detail = read_feed(body, provider, now)
        else:
            state, detail = READERS[provider["kind"]](body, provider)
    except Exception as e:
        state, detail = "unknown", f"unreadable: {type(e).__name__}: {e}"
    out.update(state=state, detail=detail)
    return out
