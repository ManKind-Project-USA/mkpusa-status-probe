# mkpusa-status-probe

An outside view of MKP USA infrastructure, run from GitHub Actions so it keeps
working when AWS does not. It is the backstop for
[mkpusa-status](https://github.com/ManKind-Project-USA/mkpusa-status), whose
collector runs inside AWS.

Every 5 minutes the probe:

1. Requests each public URL in [`targets.json`](targets.json), with one retry.
2. Optionally checks that the main status page's `status.json` is fresh.
3. Decides an AWS verdict: `up`, `degraded` or `down`.
4. Publishes `outside.json` to GitHub Pages. The status page and widgets fall
   back to it when CloudFront is unreachable.
5. Opens an issue labelled `aws-down` while AWS looks down, and closes it on recovery.
6. Reads the public status pages of our providers (AWS, Cloudflare, GitHub, Auth0,
   Stripe, Givebutter, Google Cloud, InMotion Hosting), so the status page can mark
   an outage as provider-side. AWS's own feed also tells the `aws-down` alert
   whether a failure is likely AWS-side or ours.

## Provider kinds

| Kind | Reads | Notes |
| --- | --- | --- |
| `statuspage` | `/api/v2/status.json`, `status.indicator` | Atlassian Statuspage (GitHub, Cloudflare). `minor` flickers, so it maps to degraded |
| `instatus` | `/v3/summary.json`, `page.status` | Instatus (Givebutter) |
| `gcp` | `incidents.json`, incidents with no `end` | Google Cloud; `match` filters by product |
| `stripe` | `status.stripe.com/current`, `largestatus` | |
| `cachet` | `/api/components` (Cachet 3) or `/api/v1/components` (Cachet 2), worst component | InMotion Hosting; `match` filters by name |
| `feed` | RSS or Atom items newer than `window_hours`, not marked resolved | AWS, Auth0. A heuristic: feeds carry no state |

A page that cannot be read makes its provider `unknown`, never `down`.

This repository is public so its Actions minutes are free. It must hold no
secrets and probe only public URLs.

## Setup

- Settings, Pages, Source: **GitHub Actions**.
- Fill in `colo` in `targets.json` with the public CiviCRM and Drupal URLs.
- Set `status_json_url` once the status site has its address.

## Limits

GitHub may delay or skip scheduled runs under load, so a missing run is not an
alert. `keepalive.yml` commits once a month, because GitHub disables schedules in
public repositories after 60 days without activity.

## Run locally

    python3 probe.py targets.json site
    python3 -m unittest discover -s tests
