"""Compare parser contract against the packaged synthetic examples."""
from importlib.resources import files
import json

from .client import Failure, ORIGIN, public_url
from .site import detail_page, search_page


def resource(name):
    return json.loads(files("imobiliare").joinpath("data", name).read_text())


def drift(client, live_url=None):
    fixture = resource("shape.json")
    if live_url:
        url = public_url(live_url)
        kind = "detail" if "/oferta/" in url else "search"
        if url == ORIGIN + "/robots.txt":
            raise Failure(2, "usage", "Choose a search or detail URL for drift")
        entries = {kind: client.get(url, fresh=True)}
    else:
        entries = {kind: data["entry"] for kind, data in fixture.items()}
    checked = {}
    warnings = set()
    for kind, entry in entries.items():
        if kind == "detail":
            _, version = detail_page(entry, warnings=warnings)
        else:
            _, _, version = search_page(entry, warnings=warnings)
        checked[kind] = {"required_fields": fixture[kind]["required_fields"], "web_version": version,
                         "source_url": entry["source_url"], "retrieved_utc": entry["retrieved_utc"]}
    return {"mode": "live" if live_url else "synthetic", "checked": checked,
            "endpoints": resource("endpoints.json"), "warnings": sorted(warnings)}
