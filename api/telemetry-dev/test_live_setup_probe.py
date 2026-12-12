import json
import unittest

import live_setup_probe as probe

SCRIPT = 'window.__INDEXR_BROWSER__ = Object.assign({"endpoint":"/_indexer/browser","sampleRate":1,"frontend":{"projectId":"web","revisionId":"rev_' + "a" * 32 + '"}}, {});'


def fake(routes):
    calls = []

    def http(method, url, headers, body):
        calls.append((method, url, headers, body))
        status, text = routes[(method, url.split("//", 1)[1].split("/", 1)[1])]
        return status, {}, text.encode()

    return http, calls


class ProbeTest(unittest.TestCase):
    def test_a_working_relay_gets_a_test_view_and_a_control_without_the_cookie(self):
        http, calls = fake({("GET", "_indexer/browser/script"): (200, SCRIPT), ("POST", "_indexer/browser"): (204, "")})
        result = probe.probe("https://shop.example.localhost/", "jwt", http=http, now_ms=1_000)
        self.assertEqual((result["script"]["state"], result["relay"]["state"]), ("ok", "ok"))
        self.assertEqual(result["frontend"], {"project_id": "web", "revision_id": "rev_" + "a" * 32})
        posts = [call for call in calls if call[0] == "POST"]
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0][2]["Cookie"], "jwt=live-verify")
        self.assertNotIn("Cookie", posts[1][2])
        self.assertEqual(posts[0][2]["Sec-Fetch-Site"], "same-origin")
        body = json.loads(posts[0][3])
        self.assertEqual(body["spans"][0]["route"], probe.TEST_ROUTE)
        self.assertEqual(body["frontend"], result["frontend"])
        self.assertEqual(body["spans"][0]["trace_id"], result["trace_id"])
        self.assertEqual(json.loads(posts[1][3])["spans"][0]["trace_id"], result["control_trace_id"])

    def test_a_gateway_404_is_told_apart_from_the_back_end_answering_404(self):
        http, _ = fake({("GET", "_indexer/browser/script"): (404, "404 page not found\n")})
        gateway = probe.probe("https://shop.example.localhost", http=http)
        self.assertEqual((gateway["script"]["state"], gateway["script"]["kind"], gateway["relay"]["state"]), ("fail", "gateway", "skipped"))
        http, _ = fake({("GET", "_indexer/browser/script"): (404, "<html>Not Found</html>")})
        self.assertEqual(probe.probe("https://shop.example.localhost", http=http)["script"]["kind"], "backend")

    def test_a_snippet_without_the_front_end_tag_is_still_probed_untagged(self):
        plain = 'window.__INDEXR_BROWSER__ = Object.assign({"endpoint":"/_indexer/browser","sampleRate":1}, {});'
        http, calls = fake({("GET", "_indexer/browser/script"): (200, plain), ("POST", "_indexer/browser"): (204, "")})
        result = probe.probe("http://localhost:8000", http=http)
        self.assertIsNone(result["frontend"])
        self.assertNotIn("frontend", json.loads([c for c in calls if c[0] == "POST"][0][3]))

    def test_the_relay_must_answer_204(self):
        http, _ = fake({("GET", "_indexer/browser/script"): (200, SCRIPT), ("POST", "_indexer/browser"): (500, "")})
        result = probe.probe("https://shop.example.localhost", http=http)
        self.assertEqual((result["relay"]["state"], result["trace_id"]), ("fail", None))

    def test_an_unreachable_address_is_a_failed_first_step(self):
        def down(*_):
            raise ConnectionRefusedError()
        result = probe.probe("http://localhost:9", http=down)
        self.assertEqual(result["script"]["state"], "fail")
        self.assertIn("could not be reached", result["script"]["reason"])

    def test_only_a_plain_http_address_is_used(self):
        for value in ("file:///etc/passwd", "ftp://x", "https://user:pw@host", "", None, "x" * 400):
            with self.assertRaises(probe.ProbeError):
                probe.base_url(value)
        self.assertEqual(probe.base_url("https://Shop.example.localhost:8443/path?x=1"), "https://shop.example.localhost:8443")


if __name__ == "__main__":
    unittest.main()
