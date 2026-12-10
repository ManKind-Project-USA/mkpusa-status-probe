#!/usr/bin/env python3
"""Outside probe for MKP USA status.

Probes public URLs from GitHub's runners (outside AWS), decides whether AWS
looks down, and writes site/outside.json for GitHub Pages. Standard library only.
"""
import concurrent.futures
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import providers as prov  # noqa: E402

USER_AGENT = "mkpusa-status-probe/1"


def now():
    return dt.datetime.now(dt.timezone.utc)


def fetch(url, timeout):
    """GET a URL once. Returns (ok, http_status, millis, body_or_error)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    start = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(1_000_000)
            ms = round((time.monotonic() - start) * 1000)
            return 200 <= resp.status < 400, resp.status, ms, body
    except urllib.error.HTTPError as e:
        ms = round((time.monotonic() - start) * 1000)
        return False, e.code, ms, f"HTTP {e.code}"
    except Exception as e:  # DNS, TLS, timeout, connection refused
        ms = round((time.monotonic() - start) * 1000)
        return False, None, ms, f"{type(e).__name__}: {e}"


def probe(target, timeout):
    """Probe with one retry, so a single dropped packet is not an outage."""
    for attempt in (1, 2):
        ok, status, ms, detail = fetch(target["url"], timeout)
        if ok:
            break
        if attempt == 1:
            time.sleep(2)
    result = {"name": target["name"], "url": target["url"], "ok": ok,
              "status": status, "ms": ms, "attempts": attempt,
              "primary": bool(target.get("primary"))}
    if not ok:
        result["error"] = detail if isinstance(detail, str) else f"HTTP {status}"
    return result


def check_status_json(url, max_age, timeout):
    """Is the main status page's data fresh? None when no URL is configured."""
    if not url:
        return None
    ok, status, ms, body = fetch(url, timeout)
    out = {"url": url, "ok": False, "status": status, "ms": ms}
    if not ok:
        out["error"] = body if isinstance(body, str) else f"HTTP {status}"
        return out
    try:
        doc = json.loads(body)
        stamp = doc.get("generatedAt") or doc.get("generated_at")
        generated = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        age = (now() - generated).total_seconds()
        out.update(generatedAt=stamp, ageSeconds=round(age), ok=age <= max_age)
        if age > max_age:
            out["error"] = f"status data is {round(age / 60)} min old"
    except Exception as e:
        out["error"] = f"unreadable status.json: {e}"
    return out


def main(config_path, out_dir):
    with open(config_path) as f:
        cfg = json.load(f)
    timeout = cfg.get("timeout_seconds", 10)
    groups = cfg.get("groups", {})

    jobs = [(g, t) for g, ts in groups.items() for t in ts]
    results = {g: [] for g in groups}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(probe, t, timeout): g for g, t in jobs}
        for fut in concurrent.futures.as_completed(futures):
            results[futures[fut]].append(fut.result())
    for g in results:
        results[g].sort(key=lambda r: r["name"])

    provider_cfg = cfg.get("providers", [])
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        provider_results = list(pool.map(
            lambda p: prov.check(p, fetch, timeout, now()), provider_cfg))
    aws_states = [r["state"] for r, p in zip(provider_results, provider_cfg) if p.get("aws")]

    status_check = check_status_json(cfg.get("status_json_url"),
                                     cfg.get("status_max_age_seconds", 600), timeout)

    aws = results.get("aws", [])
    aws_all_failed = bool(aws) and not any(r["ok"] for r in aws)
    status_stale = status_check is not None and not status_check["ok"]
    if aws_all_failed:
        verdict, reason = "down", "every AWS-hosted probe failed"
    elif status_stale and not any(r["ok"] for r in aws if r.get("primary")):
        verdict, reason = "down", "status data stale and the platform API is unreachable"
    elif status_stale or any(not r["ok"] for r in aws):
        verdict, reason = "degraded", "some AWS-hosted probes failed or status data is stale"
    else:
        verdict, reason = "up", "all AWS-hosted probes passed"

    if verdict != "up":
        if any(s in ("degraded", "down") for s in aws_states):
            reason += "; AWS's public status shows a matching issue, so likely AWS-side"
        elif aws_states and all(s == "up" for s in aws_states):
            reason += "; AWS's public status shows nothing, so likely on our side"
        else:
            reason += "; AWS's public status could not be read"

    report = {
        "schema": "outside.v1",
        "generatedAt": now().isoformat(timespec="seconds").replace("+00:00", "Z"),
        "runner": "github-actions",
        "run": os.environ.get("GITHUB_RUN_ID"),
        "aws": {"verdict": verdict, "reason": reason},
        "statusJson": status_check,
        "providers": provider_results,
        "groups": results,
    }

    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "outside.json"), "w") as f:
        json.dump(report, f, indent=2)
    with open(os.path.join(out_dir, "index.html"), "w") as f:
        f.write('<!doctype html><meta charset="utf-8"><title>MKP USA outside probe</title>'
                '<p>Machine-readable results: <a href="outside.json">outside.json</a></p>\n')

    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a") as f:
            f.write(f"verdict={verdict}\nreason={reason}\n")
            down = [r["name"] for r in provider_results if r["state"] in ("degraded", "down")]
            f.write(f"providers_with_issues={', '.join(down)}\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(f"### AWS: {verdict}\n{reason}\n\n| Group | Target | OK | Status | ms |\n|---|---|---|---|---|\n")
            for g, rs in results.items():
                for r in rs:
                    f.write(f"| {g} | {r['name']} | {'yes' if r['ok'] else 'no'} | {r['status']} | {r['ms']} |\n")
            f.write("\n### Providers\n| Provider | State | Detail |\n|---|---|---|\n")
            for r in provider_results:
                f.write(f"| [{r['name']}]({r['page']}) | {r['state']} | {r['detail']} |\n")
    print(json.dumps(report["aws"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "targets.json",
                  sys.argv[2] if len(sys.argv) > 2 else "site"))
