import json
import tempfile
import unittest
from pathlib import Path

import live_views_local as lv

NOW = 1_800_000_000_000
TRACE, SPAN = "a" * 32, "b" * 16
EXT = "chrome-extension://" + "a" * 32


def view(**extra):
    return {"type": "page", "trace_id": TRACE, "span_id": SPAN, "start_ms": NOW - 1000, "duration_ms": 900,
            "path": "/orders/42", "fcp_ms": 300, "cls": 0.0123, **extra}


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.sites = lv.LiveSites(Path(self.dir.name) / "live-sites.json")
        self.sites.register("shop.example.localhost", "web", "rev_1", ["/", "/orders", "/orders/:id", "/**"])
        self.sent = []

    def tearDown(self):
        self.dir.cleanup()

    def handle(self, body, **kw):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        return lv.handle_views(raw, EXT, self.sites, send=lambda payload: self.sent.append(payload) or True, now_ms=NOW, **kw)

    def batch(self, *spans, origin="https://shop.example.localhost:4200"):
        return {"v": 1, "origin": origin, "spans": list(spans)}

    def test_a_path_is_stored_as_its_route_template_and_never_as_the_path(self):
        self.assertEqual(self.handle(self.batch(view())), 1)
        payload = self.sent[0]
        text = json.dumps(payload)
        self.assertNotIn("/orders/42", text)
        span = payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        attributes = {a["key"]: a["value"] for a in span["attributes"]}
        self.assertEqual(attributes["browser.route"], {"stringValue": "/orders/:id"})
        self.assertEqual(attributes["browser.frontend.project_id"], {"stringValue": "web"})
        self.assertEqual(attributes["browser.vital.fcp_ms"], {"intValue": "300"})
        self.assertEqual(attributes["browser.vital.cls"], {"doubleValue": 0.012})
        self.assertEqual((span["name"], span["kind"], span["traceId"]), ("browser.page", 3, TRACE))
        self.assertEqual(span["endTimeUnixNano"], f"{NOW - 100}000000")
        resource = {a["key"]: a["value"]["stringValue"] for a in payload["resourceSpans"][0]["resource"]["attributes"]}
        self.assertEqual((resource["indexer.project_id"], resource["indexer.revision_id"], resource["indexer.schema.version"]),
                         ("web", "rev_1", "indexer-telemetry-v2"))

    def test_a_route_the_page_named_wins_and_unknown_hosts_are_ignored(self):
        self.assertEqual(self.handle(self.batch(view(route="/custom/:x", path=None))), 1)
        self.assertEqual(self.handle(self.batch(view(), origin="https://evil.example")), 0)
        self.assertEqual(len(self.sent), 1)

    def test_a_span_out_of_bounds_is_dropped_the_rest_kept(self):
        bad = [view(trace_id="0" * 32), view(span_id="xyz"), view(start_ms=NOW - 4_000_000), view(duration_ms=-1), view(type="error"),
               view(duration_ms=2_000_000), view(path="x" * 600), view(route="has\nnewline", path=None)]
        self.assertEqual(self.handle(self.batch(*bad, view())), 1)
        self.assertEqual(len(self.sent[0]["resourceSpans"][0]["scopeSpans"][0]["spans"]), 1)

    def test_bodies_that_are_too_big_or_not_a_batch_forward_nothing(self):
        self.assertEqual(self.handle(b"x" * (lv.MAX_BODY_BYTES + 1)), 0)
        self.assertEqual(self.handle(b"not json"), 0)
        self.assertEqual(self.handle({"v": 2, "spans": []}), 0)
        self.assertEqual(self.sent, [])

    def test_a_collector_that_is_down_forwards_nothing_and_does_not_raise(self):
        raw = json.dumps(self.batch(view())).encode()
        self.assertEqual(lv.handle_views(raw, EXT, self.sites, send=lambda payload: False, now_ms=NOW), 0)

    def test_only_a_well_formed_extension_origin_is_trusted(self):
        self.assertTrue(lv.extension_origin(EXT))
        for origin in ("", "https://shop.example.localhost", "http://localhost:3000", "chrome-extension://short", "chrome-extension://" + "A" * 32,
                       "moz-extension://" + "a" * 32):
            self.assertFalse(lv.extension_origin(origin), origin)

    def test_registration_checks_its_input_and_survives_a_new_instance(self):
        for args in (("Bad Host", "web", "r", []), ("x.test", "bad id", "r", []), ("x.test", "web", "r;", []), ("x.test", "web", "r", "no")):
            with self.assertRaises(ValueError):
                self.sites.register(*args)
        again = lv.LiveSites(self.sites.path)
        site, matcher = again.lookup("shop.example.localhost")
        self.assertEqual((site["project_id"], matcher.match("/orders/7")), ("web", "/orders/:id"))
        self.assertIsNone(again.lookup("other.test"))


if __name__ == "__main__":
    unittest.main()
