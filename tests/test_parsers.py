"""Parser checks across supported transports and command-line spellings."""

import json

import pytest

from imobiliare.cli import make_parser, query_filters
from imobiliare.client import Failure, ORIGIN
from imobiliare.site import detail_page, number, search_page


@pytest.mark.parametrize(("args", "expected"), [
    (["search"], {"transaction": "sale", "category": "apartments", "cursor": (1, 0), "all_pages": False,
                  "details": False, "fresh": False, "max_age": None, "format": None, "limit": None}),
    (["--json", "search", "--transaction", "rent", "--category", "houses", "--county", "Arad", "--city", "Ineu",
      "--min-price", "0", "--max-price", "901.5", "--min-surface", "12.5", "--max-surface", "80.5",
      "--rooms", "2", "--floor", "-1", "--seller", "agency", "--currency", "ron",
      "--cursor", "2:4", "--limit", "7", "--all-pages", "--details", "--fresh", "--max-age", "0", "--format", "jsonl"],
     {"json": True, "transaction": "rent", "category": "houses", "county": "Arad", "city": "Ineu",
      "min_price": 0.0, "max_price": 901.5, "min_surface": 12.5, "max_surface": 80.5, "rooms": 2,
      "floor": -1, "seller": "agency", "currency": "RON", "cursor": (2, 4), "limit": 7,
      "all_pages": True, "details": True, "fresh": True, "max_age": 0, "format": "jsonl"}),
    (["search", "--transaction", "sale", "--category", "apartments"],
     {"transaction": "sale", "category": "apartments"}),
    (["search", "--cursor", "999999999", "--seller", "private", "--currency", "eur"],
     {"cursor": (999999999, 0), "seller": "private", "currency": "EUR"}),
    (["history", "--json", "snapshot", "--category", "land", "--details", "--format", "csv"],
     {"json": True, "history_command": "snapshot", "category": "land", "details": True, "format": "csv"}),
    (["history", "show", "202", "--json"], {"json": True, "history_command": "show", "id": "202"}),
    (["history"], {"history_command": None}),
    (["detail", "/oferta/example-202", "--max-age", "2"], {"url": "/oferta/example-202", "max_age": 2}),
    (["raw", "/robots.txt", "--fresh"], {"url": "/robots.txt", "fresh": True}),
    (["diff", "--json", "--county", "Arad"], {"json": True, "county": "Arad"}),
    (["doctor", "--live"], {"live": True}),
    (["selftest"], {"live": False}),
    (["drift", "--url", "/oferta/example-202", "--live"], {"url": "/oferta/example-202", "live": True}),
])
def test_flag_values(args, expected):
    parser = make_parser()
    options = parser.parse_args(args)
    assert parser.prog == "imobiliare"
    assert options.command == next(arg for arg in args if not arg.startswith("--"))
    assert {name: vars(options)[name] for name in expected} == expected


@pytest.mark.parametrize(("args", "message"), [
    ([], "required"),
    (["--jso", "doctor"], "unrecognized arguments: --jso"),
    (["search", "--zzz"], "unrecognized arguments: --zzz"),
    (["history", "snapshot", "--detail"], "unrecognized arguments: --detail"),
    (["doctor", "--liv"], "unrecognized arguments: --liv"),
    (["detail"], "required"),
    (["raw"], "required"),
    (["history", "show"], "required"),
    (["search", "--max-age", "-1"], "nonnegative integer"),
    (["search", "--max-age", "invalid"], "nonnegative integer"),
    (["search", "--category", "flat"], "invalid choice"),
    (["search", "--transaction", "lease"], "invalid choice"),
    (["search", "--seller", "other"], "invalid choice"),
    (["search", "--currency", "GBP"], "invalid choice"),
    (["search", "--floor", "second"], "invalid int value"),
    (["search", "--format", "yaml"], "invalid choice"),
    *[(["search", "--cursor", value], "expected the next_cursor returned by search")
      for value in ("0", "1:0", "1:", "1:0001", "1000000000", "1:1000000000", "-1", "1:2:3", " 1")],
])
def test_reject_invalid_flags(args, message):
    with pytest.raises(Failure, match=message) as failure:
        make_parser().parse_args(args)
    assert (failure.value.status, failure.value.code) == (2, "usage")
    if "--cursor" in args or "--max-age" in args:
        assert str(failure.value).endswith(message)


@pytest.mark.parametrize(("args", "message"), [
    (["--min-price", "-0.01"], "price and surface bounds must be finite and nonnegative"),
    (["--max-price", "inf"], "price and surface bounds must be finite and nonnegative"),
    (["--min-surface", "nan"], "price and surface bounds must be finite and nonnegative"),
    (["--max-surface", "-1"], "price and surface bounds must be finite and nonnegative"),
    (["--min-price", "1", "--max-price", "0"], "minimum price exceeds maximum"),
    (["--min-surface", "2", "--max-surface", "1"], "minimum surface exceeds maximum"),
    (["--rooms", "0"], "rooms must be positive"),
])
def test_reject_invalid_filters(args, message):
    with pytest.raises(Failure, match=message) as failure:
        query_filters(make_parser().parse_args(["search", *args]))
    assert (failure.value.status, failure.value.code, str(failure.value)) == (2, "usage", message)


def test_keep_valid_filter_bounds():
    options = make_parser().parse_args(["search", "--min-price", "0", "--max-price", "0", "--min-surface", "1",
                                       "--max-surface", "1", "--rooms", "1", "--floor", "-1"])
    assert query_filters(options) == {"min_price": 0.0, "max_price": 0.0, "rooms": 1, "min_surface": 1.0,
                                     "max_surface": 1.0, "floor": -1, "seller": None, "currency": None}


@pytest.mark.parametrize(("value", "thousands", "expected"), [
    (True, False, None), (False, False, None), (float("inf"), False, None), (1, False, 1),
    (1.25, False, 1.25), (float("nan"), False, None), (" -2 ", False, -2), ("1.234", False, 1.234),
    ("€ 1.234.567", True, 1234567), ("1.234,5 €", False, 1234.5), ("1,234.50", False, 1234.5),
    ("1,5 m²", False, 1.5), ("1 234", True, 1234), ("-1.234", True, -1234), ("0", False, 0),
    ("1.2.3", True, None), ("1,234.567,89", False, None), ("1.234,567.89", False, None), ("1e3", False, None), ("no price", False, None), ({}, False, None),
    ("9" * 5000, False, None), ("9" * 400 + ".1", False, None), ("9" * 400, False, None),
])
def test_numeric_representations(value, thousands, expected):
    actual = number(value, thousands=thousands)
    assert actual == expected and type(actual) is type(expected)


URL = ORIGIN + "/oferta/example-42"
SEARCH = ORIGIN + "/vanzare-apartamente"
UTC = "2024-03-01T00:00:00Z"


def entry(url, body):
    return {"source_url": url, "retrieved_utc": UTC, "status": 200, "body": body}


@pytest.mark.parametrize(("make_body", "metadata", "version"), [
    (lambda node: json.dumps({"version": "inertia", "buildId": "fallback", "props": {"search": {
        "ads": {"data": None, "items": [node], "total": 1, "meta": {"currentPage": 2, "pageCount": 3}},
        "pagination": {"nextPageUrl": "?page=3", "hasNextPage": True}}}}),
     ("?page=3", 1, 3, 2, True), "inertia"),
    (lambda node: '<script id="__NEXT_DATA__">' + json.dumps({"buildId": "next", "props": {"pageProps": {
        "data": {"properties": [node], "totalResults": "1", "links": {"next": None}}}}}) + "</script>",
     (None, 1, None, None, False), "next"),
    (lambda node: '<link href="?page=2" rel="alternate NEXT"><script type="application/ld+json">null</script>'
     '<script type="application/ld+json">' + json.dumps([{"@graph": [
         {"@type": "ItemList", "itemListElement": [node], "numberOfItems": 3, "nextUrl": "?page=99"}]}])
     + "</script>",
     ("?page=2", 3, None, None, None), None),
])
def test_search_transports(make_body, metadata, version):
    warnings = set()
    node = {"item": {"url": URL, "name": "Riverside flat", "floorLevel": "parter", "sellerType": "AGENTIE",
                     "amount": "10025", "priceCurrency": "EUR", "landArea": 100, "description": "Near A &amp; B"}}
    rows, paging, web = search_page(entry(SEARCH, make_body(node)), warnings=warnings)
    assert paging == metadata and web == version
    assert len(rows) == 1
    row = rows[0]
    assert (row["id"], row["source_url"], row["retrieved_utc"]) == ("42", URL, UTC)
    assert (row["title"], row["price"], row["currency"], row["floor"], row["seller_type"]) == (
        "Riverside flat", 10025, "EUR", 0, "agency")
    assert (row["price_per_m2"], row["price_per_m2_source"], row["description"]) == (100.25, "computed", "Near A & B")
    assert row["public_fields"] == node["item"]
    assert "search.results[].title" not in warnings
    assert "search.results[].rooms" in warnings


@pytest.mark.parametrize("key", ["listing", "ad", "advert", "property", "offer", "data.listing", "data.ad", "data.property"])
def test_detail_container_aliases(key):
    listing = {"id": 42, "photos": ["invalid", {"url": "https://example.invalid/1"},
                                    {"src": "http://example.invalid/2"}, {"contentUrl": "https://example.invalid/3"},
                                    {"original": "https://example.invalid/4"}, "https://example.invalid/1"],
               "floor": " -1 / 4 ", "price_per_sqm": 5.5, "is_private_seller": True,
               "priceHistory": [{"amount": 1200, "metadata": {"token": "redacted", "source": "web"}}]}
    props = listing
    for part in reversed(key.split(".")):
        props = {part: props}
    row, web = detail_page(entry(URL, json.dumps({"props": props, "version": "v2"})))
    assert row["id"] == "42" and row["source_url"] == URL and row["retrieved_utc"] == UTC and web == "v2"
    assert (row["floor"], row["seller_type"], row["price_per_m2"], row["price_per_m2_source"]) == (
        -1, "private", 5.5, "published")
    assert row["price_history"] == [{"amount": 1200, "metadata": {"source": "web"}}]
    assert row["public_fields"]["priceHistory"] == row["price_history"]
    assert row["photos"] == ["https://example.invalid/1", "http://example.invalid/2",
                             "https://example.invalid/3", "https://example.invalid/4"]


def test_detail_jsonld_prefers_the_requested_listing():
    graph = {"@graph": [None, {"url": URL, "@type": "WebPage"}, {"url": "/oferta/unrelated-43", "title": "other"},
                        {"propertyID": "42", "name": "wanted", "image": "https://example.invalid/photo",
                         "floorLevel": 1, "usableArea": -1, "offers": {"price": 100, "priceCurrency": "RON"}}]}
    row, web = detail_page(entry(URL, '<script type="application/ld+json">' + json.dumps(graph) + "</script>"))
    assert web is None and row["title"] == "wanted" and row["floor"] == 1
    assert row["photos"] == ["https://example.invalid/photo"]
    assert (row["price"], row["currency"], row["price_per_m2"], row["price_per_m2_source"]) == (100, "RON", None, None)


def test_invalid_optional_pagination_is_ignored_and_warns():
    body = {"search": {"results": [], "totalCount": {}, "lastPage": "", "currentPage": None,
                       "nextPageUrl": [], "hasNextPage": "false", "links": {"next": 1}}}
    warnings = set()
    assert search_page(entry(SEARCH, json.dumps(body)), warnings=warnings) == ([], (None,) * 5, None)
    assert warnings == {f"search.pagination.{key}" for key in ("next", "total", "last", "current", "has_next")}


def test_sparse_detail_keeps_richer_jsonld():
    body = ('<script id="__NEXT_DATA__">{"props":{"listing":{"id":42}}}</script>'
            '<script type="application/ld+json">{"identifier":"42","description":"More detail"}</script>')
    row, _ = detail_page(entry(URL, body))
    assert row["description"] == "More detail"


@pytest.mark.parametrize("key", ["listings", "ads", "adverts", "offers", "properties", "results", "searchResults"])
@pytest.mark.parametrize("container", ["direct", "nested"])
def test_search_collection_aliases(key, container):
    nodes = [{"canonicalUrl": URL, "title": "title"}]
    value = {"data": nodes, "totalCount": 1} if container == "nested" else nodes
    rows, metadata, _ = search_page(entry(SEARCH, json.dumps({key: value})))
    assert rows[0]["source_url"] == URL
    assert metadata == (None, 1 if container == "nested" else None, None, None, None)


@pytest.mark.parametrize("key", ["href", "canonicalUrl", "permalink", "link", "item.url", "item.@id"])
def test_listing_url_aliases(key):
    listing = URL
    for part in reversed(key.split(".")):
        listing = {part: listing}
    rows, _, _ = search_page(entry(SEARCH, json.dumps({"listings": [listing]})))
    assert rows[0]["id"] == "42" and rows[0]["source_url"] == URL


@pytest.mark.parametrize("key", ["id", "listing_id", "listingId", "propertyID", "identifier"])
def test_detail_identity_aliases(key):
    row, _ = detail_page(entry(URL, json.dumps({"listing": {key: "42", "amount": 0}})))
    assert row["id"] == "42" and row["price"] == 0


@pytest.mark.parametrize(("key", "value", "index"), [
    ("totalCount", 0, 1), ("totalResults", "0", 1), ("numberOfItems", 1, 1),
    ("lastPage", 4, 2), ("totalPages", 4, 2), ("pageCount", 4, 2), ("currentPage", 1, 3),
    ("next_page_url", "?page=2", 0), ("nextPageUrl", "?page=2", 0), ("nextUrl", "?page=2", 0), ("hasMorePages", False, 4),
    ("hasNextPage", True, 4), ("next_page_url", None, 4),
])
def test_pagination_aliases(key, value, index):
    _, paging, _ = search_page(entry(SEARCH, json.dumps({"listings": [], key: value})))
    assert paging[index] == (False if value is None else int(value) if value == "0" else value)


@pytest.mark.parametrize(("pointer", "expected"), [
    ("?page=2", ("?page=2", None, None, None, True)),
    ("", (None, None, None, None, False)),
    (False, (None, None, None, None, False)),
    (None, (None, None, None, None, False)),
    ({"url": "?page=2"}, (None, None, None, None, None)),
])
def test_pagination_links(pointer, expected):
    _, paging, _ = search_page(entry(SEARCH, json.dumps({"listings": [], "links": {"next": pointer}})))
    assert paging == expected


def test_invalid_or_nonlisting_payloads_report_drift():
    for html in ('{', '<div data-page="invalid"></div>', '<script id="__NEXT_DATA__">[]</script>',
                 '<script type="application/ld+json">{"@type":"BreadcrumbList","itemListElement":[]}</script>',
                 '{"props":[]}', '{"listings":[7]}', '{"listings":[{"url":"https://example.invalid/oferta/a-42"}]}'):
        with pytest.raises(Failure, match="Required field search.results") as failure:
            search_page(entry(SEARCH, html))
        assert (failure.value.status, failure.value.code) == (4, "drift")


def test_help_describes_flags_on_each_command():
    parser = make_parser()
    commands = parser._subparsers._group_actions[0]
    summaries = {
        "doctor": "inspect local configuration, paths, cooldown and robots status",
        "drift": "check packaged shapes or one live search or detail page",
        "selftest": "check read commands offline or on public pages",
        "search": "search listings with local filters",
        "detail": "read one listing by its public URL",
        "raw": "GET a public route and inspect its redacted page payload",
        "history": "work with local listing observations",
        "diff": "compare the latest two snapshots of the same search",
    }
    assert parser.description == "Read public Imobiliare.ro listings."
    assert list(commands.choices) == list(summaries)
    assert {action.dest: action.help for action in commands._choices_actions} == summaries
    assert {name: sub.description for name, sub in commands.choices.items()} == summaries
    history = commands.choices["history"]._subparsers._group_actions[0]
    assert {action.dest: action.help for action in history._choices_actions} == {
        "snapshot": "observe one complete search and save it locally",
        "show": "read the local observation series for one listing ID",
    }
    assert {name: sub.description for name, sub in history.choices.items()} == {
        action.dest: action.help for action in history._choices_actions
    }
    help_by_flag = {
        "--json": "print one versioned JSON envelope",
        "--format": "export rows on stdout",
        "--county": "Romanian county name or slug",
        "--city": "Romanian city name or slug",
        "--rooms": "exact room count",
        "--floor": "exact floor, zero for ground",
        "--seller": "seller type",
        "--currency": "price currency",
        "--min-price": "min price",
        "--max-price": "max price",
        "--min-surface": "min surface",
        "--max-surface": "max surface",
        "--fresh": "ignore cached HTTP responses",
        "--max-age": "maximum cache age in seconds",
        "--live": "perform a small live read",
        "--url": "search or detail URL for --live",
        "--limit": "cap rows, default 30 (one page) without --all-pages",
        "--cursor": "resume at a returned next_cursor",
        "--all-pages": "follow allowed pages to the end",
        "--details": "fetch detail for each listing",
        "id": "listing ID",
    }
    for sub in (parser, *commands.choices.values(), *history.choices.values()):
        for action in sub._actions:
            flag = next(iter(action.option_strings), action.dest)
            if flag in help_by_flag:
                expected = help_by_flag[flag]
                if flag == "--details" and sub is history.choices["snapshot"]:
                    expected = "make extra listing reads to include detail fields in SQLite"
                assert action.help == expected


@pytest.mark.parametrize(("label", "normalized"), [
    *[(label, "private") for label in ("INDIVIDUAL", "PRIVATE", "C2C", "OWNER", "PARTICULAR", "PROPRIETAR")],
    *[(label, "agency") for label in ("AGENCY", "AGENTIE", "AGENȚIE", "AGENT", "BUSINESS", "B2C")],
])
def test_seller_labels_are_normalized(label, normalized):
    listing = {"id": 42, "seller_type": label}
    row, _ = detail_page(entry(URL, json.dumps({"listing": listing})))
    assert row["seller_type"] == normalized


def test_localized_prices_and_malformed_optional_history():
    listing = {"id": 42, "title": "", "name": "Ground-floor studio", "price": "€ 20.001",
               "previous_price": "21.000", "usableArea": 0.7, "address": "XXXX", "priceHistory": {"not": "a list"}}
    warnings = set()
    row, _ = detail_page(entry(URL, json.dumps({"listing": listing})), warnings=warnings)
    assert row["title"] == "Ground-floor studio"
    assert (row["price"], row["previous_price"], row["price_per_m2"]) == (20001, 21000, 28572.86)
    assert row["price_history"] is None and "detail.listing.price_history" in warnings
    assert row["address"] == "XXXX" and "detail.listing.address" not in warnings


def test_bare_jsonld_reference_is_not_a_listing():
    body = '<script type="application/ld+json">' + json.dumps({"@type": "WebPage", "url": URL}) + "</script>"
    with pytest.raises(Failure) as failure:
        detail_page(entry(URL, body))
    assert str(failure.value) == "Required field detail.listing is missing or does not identify the requested listing"


def test_first_sparse_detail_object_keeps_precedence():
    body = json.dumps({"listing": {"id": 42, "images": "https://example.invalid/first"},
                       "property": {"id": 42, "images": "https://example.invalid/second"}})
    row, _ = detail_page(entry(URL, body))
    assert row["photos"] == ["https://example.invalid/first"]


@pytest.mark.parametrize(("body", "diagnostic"), [
    ('{"props":[]}', "search.results is missing or is not an array"),
    ('{"listings":[{"url":"/vanzare-apartamente"}]}', "search.results[0].url is missing or invalid"),
    ('{"listings":[{"url":"/robots.txt"}]}', "search.results[0].url is missing or invalid"),
])
def test_search_rejects_non_listing_responses(body, diagnostic):
    with pytest.raises(Failure) as failure:
        search_page(entry(SEARCH, body))
    assert str(failure.value) == f"Required field {diagnostic}"


def test_payload_pagination_takes_precedence_over_outer_metadata():
    paginator = {"data": [{"url": URL}], "total": 1}
    wrapped = entry(SEARCH, " \n" + json.dumps({"listings": paginator, "total": 20}))
    _, paging, _ = search_page(wrapped)
    assert paging[1] == 1
    next_data = '<script id="__NEXT_DATA__">{"props":{"total":20}}</script>'
    ld = {"@type": "ItemList", "itemListElement": [{"url": URL}], "numberOfItems": 1}
    _, paging, _ = search_page(entry(SEARCH, next_data + '<script type="application/ld+json">'
                                      + json.dumps(ld) + "</script>"))
    assert paging[1] == 1


def test_html_payload_uses_first_source_and_only_navigation_links():
    from imobiliare.site import Page

    body = ('<script id="__NEXT_DATA__">{"version":"first"}</script>'
            '<script id="__NEXT_DATA__">{"version":"second"}</script>'
            '<script type="application/ld+json">null</script>'
            '<p href="ignored">No link</p><a>Missing link</a>'
            '<a href="?page=2" rel="NEXT other">Next</a><a href="?page=3">Other</a>')
    page = Page(entry(SEARCH, body))
    assert page.version == "first" and page.jsonld == []
    assert page.links == [("?page=2", ["next", "other"]), ("?page=3", [])]


def test_malformed_long_floor_is_an_optional_warning():
    listing = {"id": 42, "amount": 100, "floor": "Etaj " + "9" * 5000}
    warnings = set()
    row, _ = detail_page(entry(URL, json.dumps({"listing": listing})), warnings=warnings)
    assert row["floor"] is None
    assert "detail.listing.floor" in warnings
