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
        resource = {a["key"]: next(iter(a["value"].values())) for a in payload["resourceSpans"][0]["resource"]["attributes"]}
        self.assertEqual((resource["indexer.project_id"], resource["indexer.revision_id"], resource["indexer.schema.version"]),
                         ("web", "rev_1", "indexer-telemetry-v2"))
        self.assertIs(resource["indexer.code_dirty"], False)         # the collector's privacy filter drops spans without it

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
        self.assertTrue(lv.extension_origin("moz-extension://0a1b2c3d-4e5f-6789-abcd-ef0123456789"))
        for origin in ("", "https://shop.example.localhost", "http://localhost:3000", "chrome-extension://short", "chrome-extension://" + "A" * 32,
                       "moz-extension://" + "a" * 32, "moz-extension://0A1B2C3D-4e5f-6789-abcd-ef0123456789", "moz-extension://0a1b2c3d-4e5f-6789-abcd-ef0123456789/x"):
            self.assertFalse(lv.extension_origin(origin), origin)

    def test_two_apps_on_localhost_are_two_sites(self):
        self.sites.register("localhost:3000", "admin", "rev_a", ["/users/:id"])
        self.sites.register("localhost:5173", "store", "rev_s", ["/orders/:id"])
        self.assertEqual(self.handle(self.batch(view(), origin="http://localhost:5173")), 1)
        resource = {a["key"]: a["value"] for a in self.sent[0]["resourceSpans"][0]["resource"]["attributes"]}
        self.assertEqual(resource["indexer.project_id"], {"stringValue": "store"})
        self.assertEqual(self.sites.lookup("localhost:3000")[0]["project_id"], "admin")
        self.assertIsNone(self.sites.lookup("localhost:8080"))               # an unregistered port is not guessed
        self.assertEqual(self.sites.lookup(lv.site_key("https://shop.example.localhost:4200/x"))[0]["project_id"], "web")

    def test_registering_with_a_port_replaces_the_same_projects_portless_entry(self):
        self.sites.register("localhost", "store", "rev_1", ["/"])
        self.sites.register("localhost:3000", "admin", "rev_2", ["/"])
        self.assertIsNotNone(self.sites.lookup("localhost"))                 # another project's entry stays
        self.sites.register("localhost:5173", "store", "rev_2", ["/"])
        self.assertIsNone(self.sites.lookup("localhost"))

    def test_registration_checks_its_input_and_survives_a_new_instance(self):
        for args in (("Bad Host", "web", "r", []), ("x.test:port", "web", "r", []), ("x.test", "bad id", "r", []), ("x.test", "web", "r;", []), ("x.test", "web", "r", "no")):
            with self.assertRaises(ValueError):
                self.sites.register(*args)
        again = lv.LiveSites(self.sites.path)
        site, matcher = again.lookup("shop.example.localhost")
        self.assertEqual((site["project_id"], matcher.match("/orders/7")), ("web", "/orders/:id"))
        self.assertIsNone(again.lookup("other.test"))


if __name__ == "__main__":
    unittest.main()


class ForwardTest(unittest.TestCase):
    def test_the_port_is_tried_first_then_the_collector_container(self):
        calls = []
        original = (lv._post_http, lv._post_docker)
        try:
            lv._post_http, lv._post_docker = (lambda body: calls.append("port") or False), (lambda body: calls.append("docker") or True)
            self.assertTrue(lv._post({"resourceSpans": []}))
            self.assertEqual((calls, lv.STATS["via"]), (["port", "docker"], "docker"))
            calls.clear()
            lv._post_http = lambda body: calls.append("port") or True
            self.assertTrue(lv._post({"resourceSpans": []}))
            self.assertEqual((calls, lv.STATS["via"]), (["port"], "port"))
            lv._post_http, lv._post_docker = (lambda body: False), (lambda body: False)
            self.assertFalse(lv._post({"resourceSpans": []}))
            self.assertIn("not reachable", lv.STATS["last_error"])
        finally:
            lv._post_http, lv._post_docker = original

    def test_counters_follow_what_was_forwarded(self):
        directory = tempfile.TemporaryDirectory()
        sites = lv.LiveSites(Path(directory.name) / "s.json")
        sites.register("shop.test", "web", "rev_1", ["/**"])
        before = dict(lv.STATS)
        raw = json.dumps({"v": 1, "origin": "https://shop.test", "spans": [view()]}).encode()
        lv.handle_views(raw, EXT, sites, send=lambda payload: True, now_ms=NOW)
        lv.handle_views(raw, EXT, sites, send=lambda payload: False, now_ms=NOW)
        self.assertEqual((lv.STATS["received"] - before["received"], lv.STATS["forwarded"] - before["forwarded"], lv.STATS["failed"] - before["failed"]), (2, 1, 1))
        directory.cleanup()


class ListingTest(unittest.TestCase):
    def test_sites_can_be_listed_and_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            sites = lv.LiveSites(Path(directory) / "s.json")
            sites.register("b.test", "web", "rev_2", ["/", "/x"])
            sites.register("a.test", "web", "rev_1", ["/"])
            self.assertEqual(sites.listing(), [{"host": "a.test", "project_id": "web", "revision_id": "rev_1", "routes": 1},
                                               {"host": "b.test", "project_id": "web", "revision_id": "rev_2", "routes": 2}])
            self.assertTrue(sites.remove("a.test"))
            self.assertFalse(sites.remove("a.test"))
            self.assertIsNone(sites.lookup("a.test"))
            self.assertEqual([s["host"] for s in lv.LiveSites(sites.path).listing()], ["b.test"])
