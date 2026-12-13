"""Page paths are named by the UI map's route templates (RFC live-screens-without-project-setup)."""

from projects.frontend.route_match import UNMATCHED, RouteMatcher


def test_the_most_specific_template_names_the_path():
    matcher = RouteMatcher(["/", "/orders", "/orders/new", "/orders/:id", "/orders/:id/lines/:line", "/**"])
    assert matcher.match("/") == "/"
    assert matcher.match("/orders") == "/orders"
    assert matcher.match("/orders/new") == "/orders/new"          # static beats a parameter
    assert matcher.match("/orders/42") == "/orders/:id"
    assert matcher.match("/orders/42/lines/7") == "/orders/:id/lines/:line"
    assert matcher.match("/orders/42/unknown") == "/**"           # a catch-all only wins when nothing else fits
    assert matcher.match("/orders/42?tab=lines#top") == "/orders/:id"
    assert matcher.match("/orders/") == "/orders"


def test_without_a_catch_all_an_unknown_path_is_unmatched_and_its_text_is_not_kept():
    matcher = RouteMatcher(["/orders/:id"])
    assert matcher.match("/customers/jane@example.com") == UNMATCHED
    assert RouteMatcher([]).match("/anything") == UNMATCHED


def test_file_based_templates():
    matcher = RouteMatcher(["/", "/blog/[slug]", "/docs/[...parts]", "/shop/[[...rest]]", "/blog/archive"])
    assert matcher.match("/blog/hello") == "/blog/[slug]"
    assert matcher.match("/blog/archive") == "/blog/archive"
    assert matcher.match("/docs/a/b/c") == "/docs/[...parts]"
    assert matcher.match("/shop") == "/shop/[[...rest]]"
    assert matcher.match("/shop/x/y") == "/shop/[[...rest]]"
