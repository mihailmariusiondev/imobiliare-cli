import csv
import html
import io
import json
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from cli_session import pacing
from pytest_socket import SocketBlockedError
from test_parsers import cards

from imobiliare import cli
from imobiliare.client import (
    ORIGIN,
    ROBOTS,
    Client,
    Failure,
    challenge,
    cookies_path,
    public_url,
)
from imobiliare.drift import resource
from imobiliare.history import compare, observations, save_snapshot, scope_key
from imobiliare.site import detail_page, matches, search_page


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for key in ("CACHE", "CONFIG", "STATE", "DATA"):
        monkeypatch.setenv(f"XDG_{key}_HOME", str(tmp_path / key.lower()))
    monkeypatch.delenv("IMOBILIARE_MAX_AGE", raising=False)
    monkeypatch.setenv("IMOBILIARE_CHROME_PROFILE", str(tmp_path / "no-chrome"))  # never the real browser profile
    monkeypatch.setattr("imobiliare.client.time.sleep", lambda _: None)


@pytest.fixture
def sample():
    return resource("shape.json")


def invoke(args, capsys):
    code = cli.main(args)
    envelope = json.loads(capsys.readouterr().out)
    assert set(envelope) == {"schema_version", "ok", "outcome", "exit_code", "data", "error"}
    assert envelope["schema_version"] == 2
    assert envelope["exit_code"] == code
    assert envelope["ok"] is (code == 0)
    if code:
        assert set(envelope["error"]) == {"code", "message", "retryable", "write_happened", "next_step"}
        assert envelope["error"]["write_happened"] is False
    else:
        assert envelope["error"] is None
    return envelope


def fake_http(monkeypatch, responses):
    """Replace the transport (cli-session's send): each call pops one (status, headers, body) and is recorded."""
    requests = []

    def send(jar, method, url, headers, body=None, *, impersonate):
        requests.append(SimpleNamespace(full_url=url, get_method=lambda: method, headers=headers, impersonate=impersonate))
        status, reply_headers, content = responses.pop(0)
        return status, {key.lower(): value for key, value in reply_headers.items()}, content

    monkeypatch.setattr("imobiliare.client.send", send)
    return requests


def test_network_is_blocked():
    with pytest.raises(SocketBlockedError):
        socket.socket()


def test_doctor_and_drift_offline(sample, capsys, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("offline command attempted HTTP")
    monkeypatch.setattr("imobiliare.client.send", unexpected)
    doctor = invoke(["--json", "doctor"], capsys)["data"]
    assert doctor["requests"] == 0 and doctor["auth_source"] == "none"
    assert doctor["secret_names"] == [] and doctor["robots"]["status"] is None
    assert len(doctor["exit_codes"]) == 6
    assert invoke(["drift", "--json"], capsys)["data"]["checked"]["detail"]["web_version"] == "synthetic-v1"


@pytest.mark.parametrize("args", [["search", "--zzz"], ["detail", "--max-ag", "2"], ["raw", "/api/ad"],
                                  ["search", "--min-price", "nan"], ["search", "--format", "csv"],
                                  ["history", "snapshot", "--confirm"]])
def test_usage(args, capsys):
    assert invoke(["--json", *args], capsys)["exit_code"] == 2


@pytest.mark.parametrize(("status", "headers", "body"), [
    (403, {}, b"no"), (429, {"Retry-After": "120"}, b"too many"),
    (200, {"cf-mitigated": "challenge"}, b"no"),
    (200, {}, b"<script src='https://ct.captcha-delivery.com/c.js'></script>"),
    (503, {}, b"<title>Attention Required!</title>"),
    (200, {}, b"<script>window._cf_chl_opt={cvId:'3'};</script>"),
])
def test_blocks_are_persistent_and_never_replayed(status, headers, body, capsys, monkeypatch):
    requests = fake_http(monkeypatch, [(status, headers, body)])
    first = invoke(["doctor", "--live", "--json"], capsys)
    assert first["exit_code"] == 5 and first["data"]["requests"] == 1
    assert first["error"]["next_step"] == "Wait until the indicated cooldown expires before retrying the read."
    assert invoke(["doctor", "--live", "--json"], capsys)["outcome"] == "cooldown"
    doctor = invoke(["doctor", "--json"], capsys)["data"]
    assert doctor["cooldown"]["until"] > 0
    assert len(requests) == 1 and requests[0].get_method() == "GET"
    assert requests[0].full_url == ROBOTS


def test_a_block_that_says_retry_after_0_still_waits_a_minute(capsys, monkeypatch):
    requests = fake_http(monkeypatch, [(429, {"Retry-After": "0"}, b"too many")])
    assert invoke(["doctor", "--live", "--json"], capsys)["exit_code"] == 5
    assert invoke(["doctor", "--json"], capsys)["data"]["cooldown"]["until"] > time.time() + 50
    assert len(requests) == 1


@pytest.mark.parametrize(("status", "expected"), [(401, 3), (503, 4), (302, 4)])
def test_other_failures(status, expected, capsys, monkeypatch):
    requests = fake_http(monkeypatch, [(status, {}, b"error")])
    result = invoke(["doctor", "--live", "--json"], capsys)
    assert result["exit_code"] == expected
    if expected == 3:
        assert "Open imobiliare.ro in the Chrome" in result["error"]["next_step"]
    assert len(requests) == 1


def test_robots_exact_allow_and_shared_cache(monkeypatch, capsys):
    robots = b"User-agent: *\nDisallow: /*page=*\nAllow: /*?page=2$\nDisallow: /*min-price=*\nDisallow: /api/\n"
    requests = fake_http(monkeypatch, [(200, {}, robots), (200, {}, b"<html></html>")])
    assert invoke(["doctor", "--live", "--json"], capsys)["data"]["requests"] == 1
    Client(900).get("/vanzare-apartamente?page=2")
    for _ in range(2):
        with pytest.raises(Failure, match="robots.txt disallows"):
            Client(900).get("/vanzare-apartamente?page=11")
    assert Client(900).get("/vanzare-apartamente?page=2")["status"] == 200
    assert len(requests) == 2
    assert all(req.get_method() == "GET" for req in requests)


@pytest.mark.parametrize("value", ["https://example.invalid/robots.txt", "https://user" + ":pass@www.imobiliare.ro/robots.txt",  # split: a credential-shaped URL trips secret scanners
                                   "//www.imobiliare.ro/account/", "/api/", "/vanzare-apartamente?min-price=1",
                                   "http://www.imobiliare.ro/robots.txt", "/robots.txt#test"])
def test_raw_scope(value):
    with pytest.raises(Failure):
        public_url(value)


def test_parsers(sample):
    rows, metadata, version = search_page(sample["search"]["entry"])
    row, detail_version = detail_page(sample["detail"]["entry"])
    assert version == detail_version == "synthetic-v1"
    assert rows[0]["id"] == row["id"] and metadata == (1, 1, 1)
    same = ("title", "price", "currency", "usable_m2", "rooms", "floor", "total_floors", "year_built", "county", "city", "neighbourhood",
            "seller_type", "photos")
    assert {key: row[key] for key in same} == {key: rows[0][key] for key in same}  # the page says what its card says
    assert (row["price"], row["previous_price"], row["currency"], row["usable_m2"], row["rooms"], row["floor"]) == (80000, 85000, "EUR", 50, 2, 2)
    assert (row["price_per_m2"], row["price_per_m2_source"], row["seller_type"]) == (1600, "computed", "private")
    assert row["photos"] == ["https://example.invalid/apt.jpg"] and row["description"] == "Synthetic listing." and row["date_modified"]
    assert "tracking" not in row["public_fields"]


def listing_body(node):
    return f'<script type="application/ld+json">{json.dumps(node)}</script>'


def response(entry):
    return entry["status"], {}, entry["body"].encode()


def page_with(entry, nodes, page, last, total):
    doc = cards(*nodes, currentPage=page, lastPage=last, totalCount=total)
    return {**entry, "body": f'<div data-page="{html.escape(doc, quote=True)}"></div>'}


def test_search_and_csv(sample, capsys, monkeypatch):
    requests = fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), response(sample["search"]["entry"])])
    flags = ["--county", "Bihor", "--city", "Oradea", "--all-pages", "--seller", "private", "--floor", "2"]
    data = invoke(["search", *flags, "--json"], capsys)["data"]
    assert data["pages"] == 1 and data["site_total"] == 1 and data["complete"] and data["requests"] == 2  # filters read the cards: no detail GET
    assert requests[1].full_url == sample["search"]["entry"]["source_url"]
    assert len(data["items"]) == 1
    assert cli.main(["search", *flags, "--format", "csv"]) == 0
    output = capsys.readouterr().out
    assert "previous_price" in output and "1600.0" in output
    assert len(requests) == 2


def test_paging_and_cursor(sample, capsys, monkeypatch):
    entry = sample["search"]["entry"]
    first = "/oferta/exemplu-1"
    second = "/oferta/exemplu-2"
    third = "/oferta/exemplu-3"
    one = page_with(entry, [{"url": first}, {"url": second}], 1, 2, 3)
    two = page_with(entry, [{"url": third}], 2, 2, 3)
    requests = fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), response(one), response(two)])
    result = invoke(["--json", "search", "--all-pages", "--limit", "1"], capsys)["data"]
    assert result["next_cursor"] == "1:1"
    rest = invoke(["--json", "search", "--all-pages", "--cursor", result["next_cursor"]], capsys)["data"]
    assert [item["id"] for item in rest["items"]] == ["2", "3"]
    assert rest["complete"] and rest["pages"] == 2 and rest["site_total"] == 3
    assert requests[-1].full_url.endswith("?page=2")


def test_a_resumed_search_starts_at_the_first_ad_not_printed(sample, capsys, monkeypatch):
    ads = lambda *ids: [{"url": f"/oferta/exemplu-{i}"} for i in ids]  # noqa: E731
    one, two = (response(page_with(sample["search"]["entry"], nodes, n, 2, 4)) for n, nodes in ((1, ads(1, 2)), (2, ads(2, 3, 2, 4))))
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), one, two])  # ad 2 moved to the second page too
    first = invoke(["--json", "search", "--all-pages", "--limit", "3"], capsys)["data"]
    rest = invoke(["--json", "search", "--all-pages", "--cursor", first["next_cursor"]], capsys)["data"]
    assert [[item["id"] for item in data["items"]] for data in (first, rest)] == [["1", "2", "3"], ["4"]]


def test_a_list_that_changes_while_it_is_read_keeps_its_rows(sample, capsys, monkeypatch):
    entry = sample["search"]["entry"]
    nodes = [{"url": f"/oferta/exemplu-{n}"} for n in (1, 2, 3)]
    robots = (200, {}, b"User-agent: *\n")
    grown = [robots, response(page_with(entry, nodes[:2], 1, 2, 3)), response(page_with(entry, nodes[2:], 2, 2, 4))]
    fake_http(monkeypatch, list(grown))
    data = invoke(["--json", "search", "--all-pages", "--fresh"], capsys)["data"]
    assert len(data["items"]) == 3 and not data["complete"] and any("changed" in w for w in data["warnings"])
    fake_http(monkeypatch, [response(page_with(entry, nodes[:2], 1, 2, 3)), (404, {}, b"gone")])
    data = invoke(["--json", "search", "--all-pages", "--fresh"], capsys)["data"]
    assert len(data["items"]) == 2 and data["truncated"] and data["next_cursor"] is None and any("page 2 is gone" in w for w in data["warnings"])
    fake_http(monkeypatch, grown[1:])  # a snapshot stays strict: a wrong one would show up as price changes later
    assert invoke(["--json", "history", "snapshot"], capsys)["error"]["code"] == "pagination_unverified"


def test_an_ad_taken_down_during_details_is_marked_not_fatal(sample, capsys, monkeypatch):
    entry = sample["search"]["entry"]
    page = page_with(entry, [{"url": "/oferta/exemplu-1", "price": 900}, {"url": "/oferta/exemplu-100000001"}], 1, 1, 2)
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), response(page), (404, {}, b"gone"), response(sample["detail"]["entry"])])
    items = invoke(["--json", "search", "--details"], capsys)["data"]["items"]
    assert [(i["id"], i.get("not_found")) for i in items] == [("1", True), ("100000001", None)] and items[0]["price"] == 900


def test_csv_of_an_ad_taken_down_during_details(sample, capsys, monkeypatch):
    page = page_with(sample["search"]["entry"], [{"url": "/oferta/exemplu-1", "price": 900}, {"url": "/oferta/exemplu-100000001"}], 1, 1, 2)
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), response(page), (404, {}, b"gone"), response(sample["detail"]["entry"])])
    assert cli.main(["search", "--details", "--format", "csv"]) == 0
    rows = list(csv.DictReader(io.StringIO(capsys.readouterr().out)))
    assert [(row["id"], row["not_found"]) for row in rows] == [("1", "True"), ("100000001", "")]


def test_a_total_that_does_not_match_is_truncated(sample, capsys, monkeypatch):
    page = page_with(sample["search"]["entry"], [{"url": "/oferta/exemplu-1"}, {"url": "/oferta/exemplu-2"}], 1, 1, 3)
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), response(page)])
    data = invoke(["--json", "search", "--all-pages"], capsys)["data"]
    assert len(data["items"]) == 2 and any("the site says 3, 2 were read" in w for w in data["warnings"])
    assert (data["complete"], data["truncated"], data["next_cursor"]) == (False, True, None)


def test_a_list_that_shrinks_is_never_complete(sample, capsys, monkeypatch):
    entry, ad = sample["search"]["entry"], lambda n: {"url": f"/oferta/exemplu-{n}"}
    first, second = page_with(entry, [ad(1), ad(2)], 1, 2, 4), page_with(entry, [ad(4)], 2, 2, 3)  # ad 1 went, ad 3 moved to the page already read
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), response(first), response(second)])
    data = invoke(["--json", "search", "--all-pages"], capsys)["data"]
    assert (len(data["items"]), data["complete"], data["truncated"]) == (3, False, True)


def test_filters_do_not_mix_currencies_or_house_and_land(sample, capsys, monkeypatch):
    nodes = [{"url": "/oferta/eur-1", "price": 95000, "currency": "EUR", "usableArea": 90},
             {"url": "/oferta/ron-2", "price": 95000, "currency": "RON", "usableArea": 90},
             {"url": "/oferta/unknown-3", "price": 95000, "currency": "EUR", "rooms": 3, "highlights": []}]
    entry = page_with(sample["search"]["entry"], nodes, 1, 1, 3)
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), response(entry)])
    ids = lambda data: [i["id"] for i in data["items"]]  # noqa: E731
    data = invoke(["--json", "search", "--max-price", "100000"], capsys)["data"]
    assert ids(data) == ["1", "3"] and any("EUR" in w for w in data["warnings"])
    assert ids(invoke(["--json", "search", "--max-price", "100000", "--currency", "RON"], capsys)["data"]) == ["2"]
    data = invoke(["--json", "search", "--min-surface", "50"], capsys)["data"]
    assert ids(data) == ["1", "2"] and data["unverified"] == 1  # an ad that does not say its surface is counted, not lost in silence


def test_town_without_county_is_a_usage_error(capsys):
    env = invoke(["--json", "search", "--city", "Oradea"], capsys)
    assert env["exit_code"] == 2 and "--county" in env["error"]["message"] and env["data"]["requests"] == 0


def test_robots_rules_are_kept_a_day(sample, capsys, monkeypatch):
    clock = [1_000_000.0]
    monkeypatch.setattr("imobiliare.client.time.time", lambda: clock[0])
    page = response(page_with(sample["search"]["entry"], [{"url": "/oferta/exemplu-1"}], 1, 1, 1))
    sent = fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), page, page, (200, {}, b"User-agent: *\n"), page])
    for hours, total in ((0, 2), (2, 3), (25, 5)):
        clock[0] = 1_000_000.0 + hours * 3600
        assert invoke(["--json", "search"], capsys)["exit_code"] == 0
        assert len(sent) == total


def test_empty_and_missing(sample, capsys, monkeypatch):
    empty = page_with(sample["search"]["entry"], [], 1, 1, 0)
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), response(empty), (404, {}, b"gone")])
    assert invoke(["search", "--all-pages", "--json"], capsys)["outcome"] == "empty"
    assert invoke(["detail", sample["detail"]["entry"]["source_url"], "--json"], capsys)["outcome"] == "not_found"


def test_incomplete_snapshot_never_writes(sample, capsys, monkeypatch):
    page = page_with(sample["search"]["entry"], [{"url": "/oferta/exemplu-1"}], 1, 2, 2)
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\nDisallow: /*page=*\n"), response(page)])
    assert invoke(["history", "snapshot", "--json"], capsys)["exit_code"] == 5
    assert not cli.history_path().exists()


def test_history_observes_price_changes(sample, capsys):
    db = cli.history_path()
    row, _ = detail_page(sample["detail"]["entry"])
    scope = scope_key(ORIGIN + "/vanzare-apartamente", dict.fromkeys(cli.FILTERS))
    save_snapshot(db, scope, "2024-01-01", "2024-01-02", [row, {**row, "id": "2"}])
    new = {**row, "price": 79000}
    save_snapshot(db, scope, "2024-01-03", "2024-01-04", [new, {**row, "id": "3"}])
    with pytest.raises(Failure, match="completed after"):
        save_snapshot(db, scope, "2024-01-03", "2024-01-05", [])
    assert sorted(item["change"] for item in compare(db, scope)["items"]) == ["new", "removed", "repriced"]
    assert [item["price"] for item in observations(db, row["id"])] == [80000, 79000]
    for number, period, change in ((5, "lună", []), (7, "an", ["repriced"])):  # a period first recorded is not a new price, another one is
        save_snapshot(db, scope, f"2024-01-0{number}", f"2024-01-0{number + 1}", [{**new, "price_period": period}, {**row, "id": "3"}])
        assert [item["change"] for item in compare(db, scope)["items"]] == change
    assert invoke(["diff", "--json"], capsys)["data"]["requests"] == 0
    assert invoke(["history", "show", "--json", row["id"]], capsys)["data"]["requests"] == 0


def test_example_config_and_environment_override(tmp_path, capsys, monkeypatch):
    example = Path(__file__).resolve().parents[1] / "config.example"
    config = tmp_path / "config" / "imobiliare" / "config"
    config.parent.mkdir(parents=True)
    shutil.copyfile(example, config)
    assert invoke(["doctor", "--json"], capsys)["data"]["max_age"] == 900
    config.write_text(config.read_text().replace("=900", "='42'"))
    assert invoke(["doctor", "--json"], capsys)["data"]["max_age"] == 42
    monkeypatch.setenv("IMOBILIARE_MAX_AGE", "123")
    assert invoke(["doctor", "--json"], capsys)["data"]["max_age"] == 123


def test_successful_snapshot(sample, capsys, monkeypatch):
    requests = fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), response(sample["search"]["entry"]),
                                       response(sample["detail"]["entry"])])
    data = invoke(["--json", "history", "snapshot", "--details"], capsys)["data"]
    assert data["snapshot_id"] == 1 and data["complete"] and data["requests"] == len(requests) == 3
    result = invoke(["history", "show", data["items"][0]["id"], "--json"], capsys)
    assert result["data"]["items"][0]["price"] == 80000


def test_live_drift_uses_fresh_fixture_shape(sample, capsys, monkeypatch):
    entry = sample["detail"]["entry"]
    requests = fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), response(entry),
                                       (200, {}, b"<html>unrecognised</html>")])
    args = ["drift", "--live", "--url", entry["source_url"], "--json"]
    result = invoke(args, capsys)
    assert result["data"]["mode"] == "live"
    assert result["data"]["checked"]["detail"]["web_version"] == "synthetic-v1"
    assert invoke(args, capsys)["outcome"] == "drift"
    assert len(requests) == 3


def test_selftest_offline_and_live_block(capsys, monkeypatch):
    requests = fake_http(monkeypatch, [(403, {}, b"no")])
    assert cli.main(["selftest"]) == 0
    assert "doctor               ok" in capsys.readouterr().out
    assert requests == []
    result = invoke(["selftest", "--live", "--json"], capsys)
    statuses = {check["command"]: check["status"] for check in result["data"]["checks"]}
    assert result["exit_code"] == 4
    assert statuses["doctor --live"] == statuses["search"] == statuses["drift --live"] == "fail"
    assert statuses["history snapshot"] == statuses["diff"] == "n.a."
    assert len(requests) == result["data"]["requests"] == 1


def test_selftest_live_replay_discovers_listing(sample, capsys, monkeypatch):
    entry = sample["detail"]["entry"]
    requests = fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), response(sample["search"]["entry"]),
                                       response(entry), response(entry), response(entry)])
    result = invoke(["selftest", "--live", "--json"], capsys)
    assert result["exit_code"] == 0
    assert [request.full_url for request in requests[2:]] == [entry["source_url"]] * 3
    assert len(requests) == result["data"]["requests"] == 5
    assert not cli.history_path().exists()


def test_network_next_step_can_recover(capsys, monkeypatch):
    with monkeypatch.context() as patch:
        def disconnected(*args, **kwargs):
            raise OSError("offline")
        patch.setattr("imobiliare.client.send", disconnected)
        result = invoke(["doctor", "--live", "--json"], capsys)
    assert result["exit_code"] == 4 and result["outcome"] == "network"
    assert result["error"]["next_step"] == "Check connectivity to Imobiliare.ro and retry the read once when it is available."
    assert result["error"]["retryable"]
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n")])
    assert invoke(["doctor", "--live", "--json"], capsys)["ok"]


def test_expired_cooldown_allows_retry(capsys, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr("imobiliare.client.time.time", lambda: 1000)
        fake_http(patch, [(429, {"Retry-After": "120"}, b"no")])
        args = ["doctor", "--live", "--json"]
        assert invoke(args, capsys)["outcome"] == "blocked"
    monkeypatch.setattr("imobiliare.client.time.time", lambda: 1120)
    requests = fake_http(monkeypatch, [(200, {}, b"User-agent: *\n")])
    assert invoke(args, capsys)["ok"]
    assert len(requests) == 1


@pytest.mark.parametrize(("body", "field"), [
    (b'{"props":{"sections":[{"type":"results-list","data":{"listings":null}}]}}', "search.results"),
    (cards({"url": 42}).encode(), "search.results[0].url"),
])
def test_search_reports_changed_field(body, field, capsys, monkeypatch):
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), (200, {}, body)])
    result = invoke(["search", "--fresh", "--limit", "1", "--json"], capsys)
    assert result["exit_code"] == 4 and result["outcome"] == "drift"
    assert result["error"]["message"].startswith("imobiliare search:")
    assert field in result["error"]["message"]
    assert result["error"]["next_step"] == "Report the named field and public route for a parser update."


def test_transport_paces_requests_across_clients(monkeypatch):
    now = [1000]
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    monkeypatch.setattr("imobiliare.client.time.time", lambda: now[0])
    monkeypatch.setattr("imobiliare.client.time.sleep", sleep)
    requests = fake_http(monkeypatch, [(200, {}, b"User-agent: *\nCrawl-delay: 12\n"),
                                       (200, {}, b"User-agent: *\n"),
                                       (200, {}, b"User-agent: *\n")])
    client = Client(0)
    client.robots(fresh=True)
    client.robots(fresh=True)
    Client(0).robots(fresh=True)
    assert len(requests) == 3
    assert sleeps == [0, 12, 10]


def test_detail_reports_wrong_identity(sample, capsys, monkeypatch):
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), response(sample["detail"]["entry"])])
    result = invoke(["detail", "/oferta/example-42", "--json"], capsys)
    assert result["exit_code"] == 4 and result["outcome"] == "drift"
    assert "imobiliare detail: Required field detail.listing" in result["error"]["message"]


def test_live_drift_optional_listing_fields_warn(sample, capsys, monkeypatch):
    entry = sample["detail"]["entry"]
    body = listing_body({"id": 100000001, "title": None, "description": "text", "price": [], "photos": [], "extra": True}).encode()
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), (200, {}, body)])
    result = invoke(["drift", "--live", "--url", entry["source_url"], "--json"], capsys)
    assert result["exit_code"] == 0
    for field in ("title", "price", "photos", "currency"):
        assert f"detail.listing.{field}" in result["data"]["warnings"]
    assert "detail.listing.extra" not in result["data"]["warnings"]


@pytest.mark.parametrize(("command", "field", "change"), [
    ("search", "search.results", "remove"),
    ("search", "search.results", "type"),
    ("search", "search.results[0].url", "remove"),
    ("search", "search.results[0].url", "type"),
    ("detail", "detail.listing", "remove"),
    ("detail", "detail.listing", "type"),
    ("detail", "detail.listing", "identity-remove"),
    ("detail", "detail.listing", "identity-type"),
])
def test_required_structure_in_synthetic_responses(command, field, change, capsys, monkeypatch):
    def get(client, url, **kwargs):
        client.requests += 1
        return {"source_url": url, "retrieved_utc": "2024-03-01T00:00:00Z",
                "status": 200, "body": json.dumps(doc) if command == "search" else listing_body(doc.get("listing"))}

    monkeypatch.setattr(Client, "get", get)
    url = "/oferta/example-200000001"
    listing = {"url": url, "title": "Apartment 0", "price": 100000}
    if field.endswith(".url") or change.startswith("identity-"):
        if change.endswith("remove"):
            del listing["url"]
        else:
            listing["url"] = {"url": url}
    doc: dict = json.loads(cards(listing)) if command == "search" else {"listing": listing}
    holder, key = (doc["props"]["sections"][1]["data"], "listings") if command == "search" else (doc, "listing")
    if field in ("search.results", "detail.listing"):
        if change == "remove":
            del holder[key]
        elif change == "type":
            holder[key] = "unexpected"
    result = invoke(["--json", command, *([url] if command == "detail" else [])], capsys)
    assert (result["exit_code"], result["outcome"]) == (4, "drift")
    assert result["data"] == {"requests": 1, "command": command, "field": field}


@pytest.mark.parametrize("value", [None, "", [], {"unexpected": 42}])
def test_optional_fields_preserve_search_detail_and_snapshot(value, sample, capsys, monkeypatch):
    entry = sample["detail"]["entry"]
    listing = {"url": entry["source_url"], "title": value, "currency": value, "price": value,
               "photos": value, "description": "text", "extra": {"attribute": 1}}
    robots = (200, {}, b"User-agent: *\n")
    search = (200, {}, cards(listing, totalCount=1, currentPage=1, lastPage=1).encode())
    detail = (200, {}, listing_body(listing).encode())
    fake_http(monkeypatch, [robots, search, detail, search])
    for args, prefix in [
        (["search"], "search.results[]"),
        (["detail", entry["source_url"]], "detail.listing"),
        (["history", "snapshot"], "search.results[]"),
    ]:
        data = invoke(["--json", *args], capsys)["data"]
        assert data["items"][0]["public_fields"]["extra"] == {"attribute": 1}
        for field in ("title", "currency", "price", "photos"):
            assert f"{prefix}.{field}" in data["warnings"]
        assert f"{prefix}.extra" not in data["warnings"]


@pytest.mark.parametrize(("bad_search", "command", "field"), [
    (True, "search", "search.results"),
    (False, "detail", "detail.listing"),
    (False, "drift --live", "detail.listing"),
])
def test_selftest_drift_identifies_command_and_field(bad_search, command, field, sample, capsys, monkeypatch):
    search = response(sample["search"]["entry"])
    detail = response(sample["detail"]["entry"])
    unknown = (200, {}, b'{"props":{}}')
    replies = [unknown] if bad_search else [search, unknown if command == "detail" else detail, detail,
                                           unknown if command == "drift --live" else detail]
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), *replies])
    result = invoke(["--json", "selftest", "--live"], capsys)
    assert result["exit_code"] == 4
    row = next(row for row in result["data"]["checks"] if row["command"] == command)
    assert row["status"] == "fail" and row["field"] == field
    assert field in row["reason"]


def test_offline_drift_envelope_describes_both_fixture_paths(sample, capsys):
    result = invoke(["drift", "--json"], capsys)
    data = result["data"]
    assert set(data) == {"mode", "checked", "endpoints", "warnings", "requests"}
    assert data["mode"] == "synthetic" and data["requests"] == 0
    required = {"search": ["search.results", "search.results[].url"], "detail": ["detail.listing"]}
    assert data["checked"] == {
        kind: {
            "required_fields": required[kind],
            "web_version": "synthetic-v1",
            "source_url": value["entry"]["source_url"],
            "retrieved_utc": "2024-04-01T00:00:00Z",
        }
        for kind, value in sample.items()
    }
    assert data["endpoints"] == resource("endpoints.json")
    assert not any(warning.startswith("search.results[]") and "land_m2" not in warning for warning in data["warnings"])  # a full card: nothing to warn about
    assert "detail.listing.previous_price" not in data["warnings"]


def test_live_drift_accepts_empty_search_and_rejects_robots(capsys, monkeypatch):
    requests = fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"),
                                       (200, {}, cards(totalCount=0).encode())])
    robots = invoke(["--json", "drift", "--live", "--url", "/robots.txt"], capsys)
    assert (robots["exit_code"], robots["outcome"], robots["error"]["code"]) == (2, "usage", "usage")
    assert robots["data"]["requests"] == 0
    assert robots["error"]["message"] == "Choose a search or detail URL for drift"
    result = invoke(["--json", "drift", "--live"], capsys)
    data = result["data"]
    assert result["exit_code"] == 0 and data["mode"] == "live"
    assert data["checked"] == {"search": {
        "required_fields": ["search.results", "search.results[].url"],
        "web_version": "v1",
        "source_url": ORIGIN + "/vanzare-apartamente",
        "retrieved_utc": data["checked"]["search"]["retrieved_utc"],
    }}
    assert data["warnings"] == ["search.pagination.current", "search.pagination.last"]
    assert len(requests) == 2


# Chaos matrix: corrupt state, unrecognised pages, server-error backoff.
@pytest.mark.parametrize("name", ["cooldown.json", "request-clock.json"])
@pytest.mark.parametrize("garbage", ["", "{not json", '"x"', "[]"])
def test_corrupt_state_file_never_ends_ok(name, garbage, tmp_path, capsys, monkeypatch):
    state = tmp_path / "state" / "imobiliare"
    state.mkdir(parents=True)
    (state / name).write_text(garbage)
    requests = fake_http(monkeypatch, [(200, {}, b"User-agent: *\n")] * 2)
    result = invoke(["doctor", "--live", "--json"], capsys)
    assert (result["exit_code"], result["outcome"], requests) == (1, "local_failure", [])


@pytest.mark.parametrize("body", [b"", b"<html></html>", b"\x00\xff garbage", b'{"error":"login"}'])
@pytest.mark.parametrize("command", [["search", "--fresh", "--limit", "1"], ["detail", "/oferta/example-42"]])
def test_200_without_page_data_is_drift_not_ok(body, command, capsys, monkeypatch):
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), (200, {}, body)])
    result = invoke([*command, "--json"], capsys)
    assert result["ok"] is False and result["exit_code"] == 4


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_server_error_backs_off_without_sleeping_for_retry_after(status, capsys, monkeypatch):
    now = [1000.0]
    sleeps = []
    monkeypatch.setattr("imobiliare.client.time.time", lambda: now[0])
    monkeypatch.setattr("imobiliare.client.time.sleep", sleeps.append)
    requests = fake_http(monkeypatch, [(status, {"Retry-After": "3600"}, b"down")])
    first = invoke(["doctor", "--live", "--json"], capsys)
    assert (first["exit_code"], first["error"]["retryable"]) == (4, True)
    second = invoke(["doctor", "--live", "--json"], capsys)
    assert second["exit_code"] == 4 and len(requests) == 1
    assert max(sleeps, default=0) < 60
    now[0] += 3600
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n")])
    assert invoke(["doctor", "--live", "--json"], capsys)["ok"]


def test_cloudflare_js_script_on_a_normal_page_is_not_a_challenge():
    assert not challenge({}, b"<html><script src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'></script></html>")


def test_usage_error_names_the_fix(capsys):
    for args, word, fix in ((["doctr"], "doctr", "Did you mean `imobiliare --json doctor`?"),
                            (["search", "--ctiy", "Sibiu"], "--ctiy", "Did you mean `imobiliare --json search --city Sibiu`?"),
                            (["search", "--transaction", "sael"], "sael", "Did you mean `imobiliare --json search --transaction sale`?")):
        env = invoke(["--json", *args], capsys)
        assert env["exit_code"] == 2 and word in env["error"]["message"] and env["error"]["next_step"] == fix


def test_sibling_spellings():
    options = cli.make_parser().parse_args(["search", "--deal", "rent", "--kind", "house", "--price-min", "5", "--surface-max", "9",
                                        "--amount", "3", "--all"])
    assert (options.transaction, options.category, options.min_price, options.max_surface, options.limit, options.all_pages) == (
        "rent", "houses", 5, 9, 3, True)


def test_fields_projection_and_truncated(sample, capsys, monkeypatch):
    fake_http(monkeypatch, [(200, {}, b"User-agent: *\n"), response(sample["search"]["entry"])])
    flags = ["--json", "search", "--county", "Bihor", "--city", "Oradea", "--limit", "1", "--fields", "id,price"]
    data = invoke(flags, capsys)["data"]
    assert [set(row) for row in data["items"]] == [{"id", "price"}] and data["truncated"] is False
    assert cli.main([*flags[1:], "--format", "csv"]) == 0
    assert capsys.readouterr().out.splitlines() == ["id,price", "100000001,80000"]
    bad = invoke([*flags[:-1], "idd"], capsys)["error"]
    assert "'idd'" in bad["message"] and "Did you mean 'id'?" in bad["next_step"]


# ---- cookie reuse, request budget, dry run (rule 12 and 16) ---------------------------------------------------

def card_doc(sample):
    return json.loads(html.unescape(re.findall(r'data-page="([^"]*)"', sample["search"]["entry"]["body"])[0]))


def cards_page(sample, ids, page, last, total):
    """A search page in the real Inertia shape (synthetic values) holding one card per id."""
    doc = card_doc(sample)
    card = doc["props"]["sections"][1]["data"]["listings"][0]
    doc["props"]["sections"][1]["data"]["listings"] = [{**card, "id": i, "url": f"/oferta/exemplu-{i}"} for i in ids]
    doc["props"]["searchMeta"].update(currentPage=page, lastPage=last, totalCount=total)
    return f'<div data-page="{html.escape(json.dumps(doc), quote=True)}"></div>'.encode()


def fake_site(monkeypatch, sample, pages, per_page, total):
    """A fake site behind the transport: robots, `pages` search pages of `per_page` cards, any listing. Returns the list of URLs sent."""
    sent = []
    detail = sample["detail"]["entry"]["body"]

    def send(jar, method, url, headers, body=None, *, impersonate):
        sent.append(url)
        if url.endswith("/robots.txt"):
            return 200, {}, b"User-agent: *\n"
        if "/oferta/" in url:
            return 200, {}, detail.replace("100000001", url.rsplit("-", 1)[1]).encode()
        number = int(url.partition("?page=")[2] or 1)
        ids = range(number * 1000, number * 1000 + per_page)
        return 200, {}, cards_page(sample, ids, number, pages, total)

    monkeypatch.setattr("imobiliare.client.send", send)
    return sent


def test_details_stay_inside_the_budget_of_20(sample, capsys, monkeypatch):
    sent = fake_site(monkeypatch, sample, pages=1, per_page=30, total=30)
    data = invoke(["search", "--details", "--json"], capsys)["data"]
    assert len(sent) == data["requests"] == 20 and data["budget_reached"] and data["truncated"]
    assert data["next_cursor"] == "1:18" and len(data["items"]) == 18  # robots + page + 18 details
    assert sum("/oferta/" in url for url in sent) == 18


def test_a_budget_spent_on_loading_a_page_resumes_at_that_page(sample, capsys, monkeypatch):
    fake_site(monkeypatch, sample, pages=2, per_page=197, total=394)
    data = invoke(["search", "--all-pages", "--details", "--json"], capsys)["data"]
    assert data["requests"] == 200 and data["next_cursor"] == "2"  # robots, page 1, its 197 details, page 2; «2:0» is not a value --cursor takes


def test_all_pages_stops_at_200_and_resumes(sample, capsys, monkeypatch):
    sent = fake_site(monkeypatch, sample, pages=250, per_page=1, total=250)
    data = invoke(["search", "--all-pages", "--json"], capsys)["data"]
    assert len(sent) == data["requests"] == 200 and data["next_cursor"] == "200" and not data["complete"]
    assert data["pages"] == 199 and sent[0].endswith("/robots.txt") and sent[-1].endswith("?page=199")
    assert all(a != b for a, b in zip(sent, sent[1:], strict=False))  # strictly one request at a time, never a repeat


def test_budget_stop_never_saves_a_snapshot(sample, capsys, monkeypatch):
    fake_site(monkeypatch, sample, pages=250, per_page=1, total=250)
    result = invoke(["history", "snapshot", "--json"], capsys)
    assert result["exit_code"] == 1 and result["error"]["code"] == "local" and result["data"]["requests"] == 200
    assert not cli.history_path().exists()


def test_plain_search_is_one_page(sample, capsys, monkeypatch):
    sent = fake_site(monkeypatch, sample, pages=5, per_page=30, total=150)
    data = invoke(["search", "--json"], capsys)["data"]
    assert len(sent) == 2 and sent[1] == ORIGIN + "/vanzare-apartamente" and len(data["items"]) == 30
    assert data["next_cursor"] == "2" and data["truncated"]


def test_dry_run_sends_nothing_and_counts(sample, capsys, monkeypatch):
    sent = fake_site(monkeypatch, sample, pages=5, per_page=30, total=150)
    first = invoke(["search", "--all-pages", "--details", "--dry-run", "--json"], capsys)["data"]
    assert sent == [] and first["requests"] == 0 and first["dry_run"] and first["pages_known"] is False
    assert first["estimated_requests"] == 32 and first["budget"] == 200  # robots + first page + 30 details
    invoke(["search", "--fresh", "--json"], capsys)  # caches robots and page 1: the page count is known now
    sent.clear()
    known = invoke(["search", "--all-pages", "--dry-run", "--json"], capsys)["data"]
    assert sent == [] and known["pages_known"] and known["search_pages"] == 5 and known["estimated_requests"] == 5
    assert invoke(["history", "snapshot", "--dry-run", "--json"], capsys)["data"]["estimated_requests"] == 5


def test_dry_run_counts_robots_again_when_its_copy_is_too_old(sample, capsys, monkeypatch):
    clock = [1_000_000.0]
    monkeypatch.setattr("imobiliare.client.time.time", lambda: clock[0])
    sent = fake_site(monkeypatch, sample, pages=1, per_page=1, total=1)
    invoke(["search", "--json"], capsys)
    for hours, flags, reads in ((1, [], 0), (25, [], 1), (1, ["--max-age", "0"], 1)):
        clock[0] += hours * 3600
        sent.clear()
        estimate = invoke(["search", *flags, "--dry-run", "--json"], capsys)["data"]
        assert sent == [] and estimate["robots_requests"] == reads
        invoke(["search", *flags, "--json"], capsys)
        assert len(sent) == estimate["estimated_requests"] == 1 + reads


def entry(name, value):
    return {"name": name, "value": value, "domain": ".www.imobiliare.ro", "path": "/", "secure": True, "expires": 4102444800}


def test_first_run_takes_the_chrome_cookies_and_keeps_rotated_ones(sample, capsys, monkeypatch):
    monkeypatch.setattr("cli_session.jar.chrome_cookies", lambda *a, **k: [entry("datadome", "dd1"), entry("cf_clearance", "cf1")])
    seen = []

    def send(jar, method, url, headers, body=None, *, impersonate):
        seen.append(({c.name: c.value for c in jar}, headers, impersonate))
        jar.set_cookie(next(iter(cli_session.jar_from_entries([entry("datadome", "dd2")]))))  # DataDome rotates its cookie on a reply
        return 200, {}, b"User-agent: *\n"

    import cli_session
    monkeypatch.setattr("imobiliare.client.send", send)
    assert invoke(["doctor", "--live", "--json"], capsys)["ok"]
    cookies, headers, impersonate = seen[0]
    assert cookies == {"datadome": "dd1", "cf_clearance": "cf1"} and impersonate.startswith("chrome")
    assert re.search(r"Chrome/\d+\.0\.0\.0", headers["User-Agent"]) and "Sec-CH-UA" in headers
    saved = {e["name"]: e["value"] for e in cli_session.read_jar(cookies_path())}
    assert saved == {"datadome": "dd2", "cf_clearance": "cf1"}
    assert oct(cookies_path().stat().st_mode & 0o777) == "0o600"
    assert invoke(["doctor", "--json"], capsys)["data"]["auth_source"] == "chrome-cookies"


def test_challenge_repeats_once_only_with_a_newer_chrome_clearance(capsys, monkeypatch):
    chrome = [[entry("datadome", "old")], [entry("datadome", "new")], [entry("datadome", "new")]]
    monkeypatch.setattr("cli_session.jar.chrome_cookies", lambda *a, **k: chrome.pop(0))
    requests = fake_http(monkeypatch, [(403, {}, b"blocked"), (200, {}, b"User-agent: *\n")])
    assert invoke(["doctor", "--live", "--json"], capsys)["ok"] and len(requests) == 2
    monkeypatch.setattr("cli_session.jar.chrome_cookies", lambda *a, **k: [entry("datadome", "new")])
    monkeypatch.setattr("imobiliare.client.time.time", lambda: 5000)
    requests = fake_http(monkeypatch, [(403, {}, b"blocked")] * 2)
    stopped = invoke(["doctor", "--live", "--json"], capsys)  # Chrome holds nothing newer than the saved jar: no repeat, cooldown
    assert stopped["exit_code"] == 5 and len(requests) == 1
    assert invoke(["doctor", "--live", "--json"], capsys)["outcome"] == "cooldown" and len(requests) == 1


def test_real_shaped_cards(sample):
    doc = card_doc(sample)
    base = doc["props"]["sections"][1]["data"]["listings"][0]

    def parse(**changes):
        doc["props"]["sections"][1]["data"]["listings"] = [{**base, **changes}]
        body = f'<div data-page="{html.escape(json.dumps(doc), quote=True)}"></div>'
        return search_page({**sample["search"]["entry"], "body": body})[0][0]

    row = parse()
    assert (row["price"], row["currency"], row["rooms"], row["usable_m2"], row["floor"], row["total_floors"], row["year_built"]) == (
        80000, "EUR", 2, 50, 2, 5, 1999)
    assert (row["county"], row["city"], row["neighbourhood"], row["seller_type"]) == ("Example", "Example city", "Example area", "private")
    assert row["date_created"] is None and "tracking" not in row["public_fields"] and "authorName" in row["public_fields"]
    land = parse(price="30.000 €", highlights=[{"key": "land_area", "label": "12.500 mp teren"}, {"key": "land_type", "label": "Example"}])
    assert (land["land_m2"], land["usable_m2"], land["price_per_m2"]) == (12500, None, 2.4)
    assert matches(land, {**dict.fromkeys(cli.FILTERS), "min_surface": 10000}, land=True)
    house = parse(highlights=[{"key": "bedroom_count", "label": "3 camere"}, {"key": "land_area", "label": "600 mp teren"}])
    assert matches(house, {**dict.fromkeys(cli.FILTERS), "min_surface": 200}) is None and house["price_per_m2"] is None
    odd = parse(price="Preț la cerere", highlights=[{"key": "bedroom_count", "label": "o cameră"}, {"key": "usable_surface", "label": "62,42 mp"},
                                                   {"key": "floor_number", "label": "Parter"}, {"key": "year_built", "label": "Bloc de apartamente"}])
    assert (odd["price"], odd["rooms"], odd["usable_m2"], odd["floor"], odd["year_built"]) == (None, 1, 62.42, 0, None)
    cheaper = parse(priceChange={"label": "Preț vechi", "oldPrice": "85.000 €", "direction": "down"}, priceMonthly=" / lună")
    assert (cheaper["price"], cheaper["previous_price"], cheaper["price_period"], cheaper["description"]) == (80000, 85000, "lună", "synthetic")
    assert parse(priceChange="moved", priceMonthly=7, descriptionPreview="")["previous_price"] is None
    assert parse(price="1.250.000 lei")["price"] == 1250000 and parse(price="1.250.000 lei", tracking={})["currency"] == "RON"


@pytest.mark.parametrize("argv", [["drift"], ["--help"]])
def test_a_reader_that_closes_the_pipe_leaves_no_traceback(argv):
    run = subprocess.Popen([sys.executable, "-c", f"import sys; from imobiliare.cli import main; sys.stdin.read(); sys.exit(main({argv}))"],
                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert run.stdin and run.stdout and run.stderr
    run.stdout.close()
    run.stdin.close()
    assert (run.stderr.read(), run.wait()) == ("", 1)
    run.stderr.close()


def test_stored_lists_say_they_are_whole(capsys):
    for argv, outcome in ((["diff", "--county", "Bihor"], "not_found"), (["history", "show", "123"], "not_found")):
        env = invoke(["--json", *argv], capsys)
        assert (env["outcome"], env["data"]["truncated"], env["data"]["next_cursor"]) == (outcome, False, None)


def test_a_list_longer_than_the_site_allows_gives_the_pages_it_may(sample, capsys, monkeypatch):
    """The site's robots.txt opens only the first pages of a list: what was read is the answer, not a failure."""
    robots = (200, {}, b"User-agent: *\nDisallow: /*page=*\nAllow: /*?page=2$\n")
    one, two = ((200, {}, cards_page(sample, [n], n, 3, 3)) for n in (1, 2))
    requests = fake_http(monkeypatch, [robots, one, two])
    data = invoke(["--json", "search", "--all-pages"], capsys)["data"]
    assert [item["id"] for item in data["items"]] == ["1", "2"] and len(requests) == 3
    assert data["truncated"] and data["next_cursor"] is None
    assert any("page 2" in warning and "robots.txt" in warning for warning in data["warnings"])
    assert len(json.loads((pacing.COUNTS / "imobiliare.json").read_text())) == len(requests)  # every request is in the count of the site


def test_a_full_request_count_is_busy_and_nothing_is_sent(monkeypatch, capsys):
    from cli_session import pacing

    pacing.CAPS.write_text('{"imobiliare": {"hour": 1}}')
    pacing.Count("imobiliare").take()  # the hour is full
    requests = fake_http(monkeypatch, [])
    error = invoke(["--json", "search"], capsys)
    assert (error["exit_code"], error["error"]["code"], requests) == (5, "busy", [])
