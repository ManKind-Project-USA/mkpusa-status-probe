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
