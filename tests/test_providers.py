import datetime as dt
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import providers as prov  # noqa: E402

NOW = dt.datetime(2026, 12, 10, 12, 0, tzinfo=dt.timezone.utc)


def fake_fetch(body, ok=True, status=200):
    return lambda url, timeout: (ok, status, 12, body)


def run(kind, body, **extra):
    p = {"name": "X", "kind": kind, "url": "https://example.invalid", **extra}
    return prov.check(p, fake_fetch(body), 5, NOW)


class Readers(unittest.TestCase):
    def test_statuspage(self):
        body = json.dumps({"status": {"indicator": "major", "description": "Partial outage"}}).encode()
        self.assertEqual(run("statuspage", body)["state"], "down")
        body = json.dumps({"status": {"indicator": "none"}}).encode()
        self.assertEqual(run("statuspage", body)["state"], "up")

    def test_instatus(self):
        body = json.dumps({"page": {"status": "HASISSUES"}}).encode()
        self.assertEqual(run("instatus", body)["state"], "degraded")

    def test_gcp_filters_by_product(self):
        body = json.dumps([
            {"end": None, "severity": "high", "external_desc": "BigQuery errors",
             "affected_products": [{"title": "BigQuery"}]},
            {"end": "2026-12-01T00:00:00Z", "severity": "high", "external_desc": "Old",
             "affected_products": [{"title": "Google Maps Platform"}]},
        ]).encode()
        self.assertEqual(run("gcp", body, match=["Maps"])["state"], "up")
        self.assertEqual(run("gcp", body)["state"], "down")

    def test_stripe(self):
        body = json.dumps({"largestatus": "up", "message": "All systems normal"}).encode()
        self.assertEqual(run("stripe", body)["state"], "up")

    def test_cachet(self):
        body = json.dumps({"data": [
            {"name": "Shared Hosting", "status": 4},
            {"name": "East Coast Data Center", "status": 2, "status_name": "Performance Issues"},
        ]}).encode()
        r = run("cachet", body, match=["Data Center"])
        self.assertEqual(r["state"], "degraded")

    def test_cachet3_jsonapi(self):
        body = json.dumps({"data": [
            {"id": "2", "type": "components", "attributes": {
                "name": "East Coast Data Center", "enabled": True,
                "status": {"human": "Major Outage", "value": 4}}},
            {"id": "5", "type": "components", "attributes": {
                "name": "Business Shared Servers", "enabled": True,
                "status": {"human": "Operational", "value": 1}}},
        ]}).encode()
        r = run("cachet", body, match=["Data Center"])
        self.assertEqual(r["state"], "down")
        self.assertIn("Major Outage", r["detail"])

    def test_rss_recent_unresolved_matching(self):
        rss = b"""<rss><channel>
          <item><title>Increased API error rates</title><pubDate>Thu, 10 Dec 2026 11:00:00 GMT</pubDate>
            <guid>https://status.aws.amazon.com/#ec2-us-east-2_1</guid></item>
          <item><title>[RESOLVED] Elevated latency</title><pubDate>Thu, 10 Dec 2026 11:30:00 GMT</pubDate>
            <guid>https://status.aws.amazon.com/#ec2-us-east-1_2</guid></item>
          <item><title>Old issue</title><pubDate>Mon, 01 Dec 2026 11:00:00 GMT</pubDate>
            <guid>https://status.aws.amazon.com/#ec2-us-east-2_3</guid></item>
        </channel></rss>"""
        self.assertEqual(run("feed", rss, match=["us-east-2"])["state"], "degraded")
        self.assertEqual(run("feed", rss, match=["eu-west-1"])["state"], "up")

    def test_atom(self):
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom">
          <entry><title>Login failures in US-3</title><updated>2026-12-10T10:00:00Z</updated></entry>
        </feed>"""
        self.assertEqual(run("feed", atom)["state"], "degraded")

    def test_unreachable_page_is_unknown_not_down(self):
        p = {"name": "X", "kind": "statuspage", "url": "https://example.invalid"}
        r = prov.check(p, fake_fetch("URLError: nope", ok=False, status=None), 5, NOW)
        self.assertEqual(r["state"], "unknown")

    def test_garbage_is_unknown(self):
        self.assertEqual(run("statuspage", b"<html>")["state"], "unknown")


if __name__ == "__main__":
    unittest.main()
