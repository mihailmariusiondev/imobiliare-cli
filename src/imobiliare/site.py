"""Parse public listing transport. Supported adapter shapes are checked before use."""
import html
from html.parser import HTMLParser
import json
import math
import re
import unicodedata
from urllib.parse import urljoin

from .client import Failure, ORIGIN, public_url

CATEGORIES = {"apartments": "apartamente", "houses": "case-vile", "land": "terenuri"}
TRANSACTIONS = {"sale": "vanzare", "rent": "inchirieri"}
ALIASES = {
    "title": ("title", "name"),
    "listing_code": ("listing_code", "code", "reference"),
    "price": ("price.amount", "price.value", "price", "offers.price", "amount"),
    "currency": ("currency", "price.currency", "priceCurrency", "offers.priceCurrency"),
    "price_per_m2": ("price_per_m2", "price_per_sqm", "pricePerSqm", "pricePerMeter"),
    "price_period": ("price_period", "pricePeriod", "price.period"),
    "previous_price": ("previous_price", "previousPrice", "price.previousPrice", "oldPrice", "price.old"),
    "price_history": ("price_history", "priceHistory", "price.history"),
    "usable_m2": ("usable_m2", "usable_surface_m2", "usableSurface", "usableArea", "floorSize.value", "surface_m2"),
    "built_m2": ("built_m2", "built_surface_m2", "builtSurface", "builtArea"),
    "land_m2": ("land_m2", "land_area_m2", "landArea"),
    "rooms": ("rooms", "roomCount", "numberOfRooms"),
    "floor": ("floor", "floorLevel"),
    "total_floors": ("total_floors", "totalFloors", "numberOfFloors"),
    "year_built": ("year_built", "yearBuilt", "constructionYear"),
    "county": ("county.name", "county", "location.county.name", "location.county", "address.addressRegion"),
    "city": ("city.name", "city", "location.city.name", "location.city", "address.addressLocality"),
    "neighbourhood": ("neighbourhood", "neighborhood", "zone", "area", "location.zone.name", "location.area"),
    "address": ("street_address", "streetAddress", "address.streetAddress", "location.address", "address"),
    "latitude": ("latitude", "lat", "geo.latitude", "location.latitude", "location.lat"),
    "longitude": ("longitude", "lng", "lon", "geo.longitude", "location.longitude", "location.lng"),
    "seller_type": ("seller_type", "sellerType", "advertiserType", "agency_business_type"),
    "date_created": ("date_created", "createdAt", "created_at", "dateCreated"),
    "date_published": ("date_published", "publishedAt", "published_at", "datePublished"),
    "date_refreshed": ("date_refreshed", "refreshedAt", "refreshed_at", "republishedAt", "republished_at"),
    "date_modified": ("date_modified", "modifiedAt", "updated_at", "dateModified"),
    "views": ("views", "view_count", "viewCount"),
    "photos": ("photos", "images", "image"),
    "description": ("description",),
}
ROW_FIELDS = ("id", "source_url", "retrieved_utc", *ALIASES, "price_per_m2_source", "public_fields")
NUMERIC = {"price", "previous_price", "price_per_m2", "usable_m2", "built_m2", "land_m2",
           "rooms", "floor", "total_floors", "year_built", "latitude", "longitude", "views"}
LIST_KEYS = ("listings", "ads", "adverts", "offers", "properties", "results", "searchResults")
# Not on a result card, or only on some ads (a price change, a rent): empty there is no sign of a changed page.
NOT_ON_CARDS = {"listing_code", "price_period", "previous_price", "price_history", "built_m2", "latitude", "longitude",
                "date_created", "date_published", "date_refreshed", "date_modified", "views"}
SENSITIVE = re.compile(
    r"token|secret|password|csrf|cookie|session|authorization|e-?mail|phone|contact|account|^user$|^agent$|"
    r"^owner$|^agency$|credential|api.?key|^auth$|^viewer$|^errors$|tracking|analytics|captcha|bearer", re.I
)


class ResponseDrift(Failure):
    def __init__(self, field, problem):
        super().__init__(4, "drift", f"Required field {field} {problem}")
        self.field = field


class Page(HTMLParser):
    def __init__(self, entry):
        super().__init__(convert_charrefs=True)
        self.url = entry["source_url"]
        self.utc = entry["retrieved_utc"]
        self.payload = None
        self.jsonld = []
        self.links = []
        self.script = None
        self.parts = []
        body = entry["body"]
        if body.lstrip().startswith("{"):
            self.payload = load_json(body)
        else:
            self.feed(body)
            self.close()
        if isinstance(self.payload, dict) and "props" in self.payload:
            self.props = self.payload["props"]
            if isinstance(self.props, dict):
                self.props = self.props.get("pageProps", self.props)
        else:
            self.props = self.payload

    def handle_starttag(self, tag, items):
        attr = dict(items)
        if tag in ("a", "link") and attr.get("href"):
            self.links.append((attr["href"], (attr.get("rel") or "").lower().split()))
        if attr.get("data-page") and self.payload is None:
            self.payload = load_json(attr["data-page"])
        if tag == "script":
            if attr.get("id") == "__NEXT_DATA__" or attr.get("type") == "application/ld+json":
                self.script = "next" if attr.get("id") == "__NEXT_DATA__" else "ld"
                self.parts = []

    def handle_data(self, data):
        if self.script:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.script:
            value = load_json("".join(self.parts))
            if self.script == "next" and self.payload is None:
                self.payload = value
            if self.script == "ld" and value is not None:
                self.jsonld.append(value)
            self.script = None

    @property
    def version(self):
        if isinstance(self.payload, dict):
            return self.payload.get("version") or self.payload.get("buildId")
        return None


def load_json(value):
    try:
        return json.loads(value)
    except ValueError:
        return None


def sanitized(value):
    if isinstance(value, dict):
        return {key: sanitized(item) for key, item in value.items() if not SENSITIVE.search(key)}
    if isinstance(value, list):
        return [sanitized(item) for item in value]
    return value


def dig(data, path):
    for part in path.split("."):
        if not isinstance(data, dict):
            return None
        data = data.get(part)
    return data


def number(value, *, thousands=False):
    if type(value) is int:
        return value
    if type(value) is float:
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        value = re.sub(r"\s+", "", value).replace("€", "").replace("m²", "")
        if "," in value:
            value = value.replace(".", "").replace(",", ".") if value.rfind(",") > value.rfind(".") else value.replace(",", "")
        elif thousands and re.fullmatch(r"-?\d{1,3}(\.\d{3})+", value):
            value = value.replace(".", "")
        if re.fullmatch(r"-?\d+(\.\d+)?", value):
            try:
                result = float(value) if "." in value else int(value)
                return result if math.isfinite(result) else None
            except (ValueError, OverflowError):
                return None
    return None


def first(data, aliases, validate=lambda value: value):
    for key in aliases:
        value = validate(dig(data, key))
        if value is not None and value != "":
            return value
    return None


def string(value):
    return value if isinstance(value, str) else None


def floor_number(value):
    if isinstance(value, str):
        if value.casefold().strip() == "parter":
            return 0
        match = re.fullmatch(r"(?:etaj\s+)?(-?\d+)(?:\s*/\s*\d+)?", value.strip(), re.I)
        if match:
            try:
                return int(match[1])
            except ValueError:
                return None
    return number(value)


def photo_urls(value):
    if value is None:
        return None
    photos = value if isinstance(value, list) else [value]
    urls = []
    for photo in photos:
        url = first(photo, ("url", "src", "contentUrl", "original")) if isinstance(photo, dict) else photo
        if isinstance(url, str) and url.startswith(("https://", "http://")) and url not in urls:
            urls.append(url)
    return urls


def listing_url(value):
    if isinstance(value, str):
        try:
            return public_url(value, detail=True)
        except Failure:
            pass
    return None


def entity_url(node):
    return first(node, ("url", "href", "canonicalUrl", "permalink", "link", "item.url", "item.@id"),
                 listing_url)


def listing_id(url):
    return url.rsplit("-", 1)[-1]


def listing_row(node, url, utc):
    row = {"id": listing_id(url), "source_url": url, "retrieved_utc": utc}
    for key, aliases in ALIASES.items():
        if key == "floor":
            validate = floor_number
        elif key in {"price", "previous_price"}:
            def validate(value):
                return number(value, thousands=True)
        elif key in NUMERIC:
            validate = number
        elif key == "photos":
            validate = photo_urls
        elif key == "price_history":
            def validate(value):
                return sanitized(value) if isinstance(value, list) else None
        else:
            validate = string
        row[key] = first(node, aliases, validate)
    row["price_per_m2_source"] = "published" if row["price_per_m2"] is not None else None
    area = priced_area(row)
    if row["price_per_m2"] is None and row["price"] is not None and area and area > 0:
        row["price_per_m2"] = round(row["price"] / area, 2)
        row["price_per_m2_source"] = "computed"
    seller = (row["seller_type"] or "").casefold()
    if seller in {"individual", "private", "c2c", "owner", "particular", "proprietar"} or node.get("is_private_seller") is True:
        row["seller_type"] = "private"
    elif seller in {"agency", "agentie", "agenție", "agent", "business", "b2c"}:
        row["seller_type"] = "agency"
    if row["description"]:
        row["description"] = html.unescape(row["description"])
    row["public_fields"] = sanitized(node)
    return row


def priced_area(row):
    """The area a price per m² refers to. An ad with rooms is a building: its land says nothing about it."""
    return row["usable_m2"] or (None if row["rooms"] else row["land_m2"])


def objects(values):
    """Traverse JSON-LD containers and their top-level graph, not recommendations."""
    for value in values:
        if isinstance(value, list):
            yield from objects(value)
        elif isinstance(value, dict):
            yield value
            yield from objects(value.get("@graph", []))


def pagination(containers, page, warnings):
    meta = {}
    nested = [dig(node, key) for node in containers for key in ("pagination", "meta")]
    for node in [*containers, *nested]:
        if not isinstance(node, dict):
            continue
        for name, aliases, validate in (
            ("total", ("total", "totalCount", "totalResults", "numberOfItems"), number),
            ("last", ("last_page", "lastPage", "totalPages", "pageCount"), number),
            ("current", ("current_page", "currentPage"), number),
            ("next", ("next_page_url", "nextPageUrl", "nextUrl"), string),
            ("has_next", ("hasMorePages", "hasNextPage"), lambda value: value if isinstance(value, bool) else None),
        ):
            value = first(node, aliases, validate)
            if value is not None:
                meta.setdefault(name, value)
        if "next_page_url" in node and node["next_page_url"] is None:
            meta.setdefault("has_next", False)
        links = node.get("links")
        if isinstance(links, dict) and "next" in links:
            link = links["next"]
            if isinstance(link, str):
                meta.setdefault("has_next", bool(link))
                if link:
                    meta.setdefault("next", link)
            elif link is None or link is False:
                meta.setdefault("has_next", False)
    next_link = next((url for url, rel in page.links if "next" in rel), meta.get("next"))
    fields = {"next": next_link, "total": meta.get("total"), "last": meta.get("last"),
              "current": meta.get("current"), "has_next": meta.get("has_next")}
    known = fields["last"] is not None and fields["current"] is not None  # then a missing next link is no gap
    warn_optional({k: v for k, v in fields.items() if not (known and k in ("next", "has_next"))}, "search.pagination", warnings)
    return tuple(fields.values())


def warn_optional(fields, prefix, warnings):
    if warnings is not None:
        for field, value in fields.items():
            if value is None or value == "" or value == []:
                warnings.add(f"{prefix}.{field}")


def lead(label):
    found = re.match(r"\d[\d.,]*", label) if isinstance(label, str) else None
    return number(found[0], thousands=True) if found else None


def card(node):
    """Flatten a search result card (display strings and an analytics block) into the fields listing_row reads. shortcut: only the
    highlights seen on sale cards (rooms, surface, land, floor, year) are mapped, upgrade when rent cards show others."""
    if not isinstance(node, dict):
        return node
    facts = {h.get("key"): h.get("label") for h in node.get("highlights") or [] if isinstance(h, dict)}
    track = dig(node, "tracking.ga4Item")
    track = track if isinstance(track, dict) else {}

    def known(value):
        return value if isinstance(value, str) and value != "not applicable" else None

    rooms = re.match(r"(o|\d+)\s+camer", facts.get("bedroom_count") or "", re.I)
    floors = re.search(r"/\s*(\d+)", facts.get("floor_number") or "")
    year = re.match(r"\d{4}\b", facts.get("year_built") or "")
    shown = node.get("price")
    currency = dig(node, "tracking.currency") or ("EUR" if "€" in str(shown) else "RON" if re.search(r"lei|ron", str(shown), re.I) else None)
    county = known(track.get("propertyCounty"))
    place = [part.strip() for part in str(node.get("location") or "").rsplit(",", 1)]  # "Area, City": the display text keeps the diacritics
    derived = {"price": lead(shown), "currency": currency, "rooms": rooms and (1 if rooms[1].lower() == "o" else int(rooms[1])),
               "usable_m2": lead(facts.get("usable_surface")), "land_m2": lead(facts.get("land_area")), "floor": facts.get("floor_number"),
               "total_floors": floors and int(floors[1]), "year_built": year and int(year[0]),
               "county": county and re.sub(r"^Judetul\s+", "", county), "city": place[1] if len(place) > 1 else known(track.get("propertyCity")),
               "neighbourhood": place[0] if len(place) > 1 else known(track.get("propertyArea")), "seller_type": known(track.get("sellerType")),
               "previous_price": lead(dig(node, "priceChange.oldPrice")), "description": node.get("descriptionPreview") or None,
               "price_period": string(node.get("priceMonthly")) and node["priceMonthly"].strip(" /")}
    # createdAt is a relative label ("Azi", "Ieri"), not a date
    return {**{k: v for k, v in node.items() if k != "createdAt"}, **{k: v for k, v in derived.items() if v is not None}}


def section(props, kind):
    return next((part.get("data") for part in props.get("sections") or [] if isinstance(part, dict) and part.get("type") == kind), None)


def search_page(entry, *, warnings=None):
    page = Page(entry)
    props = page.props if isinstance(page.props, dict) else {}
    containers = [props]
    payload_rows = None
    listings = dig(section(props, "results-list"), "listings")
    if isinstance(listings, list):
        payload_rows = [card(node) for node in listings]
        containers.insert(0, props.get("searchMeta"))
    for root in (props, dig(props, "search"), dig(props, "data")) if payload_rows is None else ():
        if not isinstance(root, dict):
            continue
        if root is not props:
            containers.append(root)
        for key in LIST_KEYS:
            value = root.get(key)
            if isinstance(value, dict):
                rows = first(value, ("data", "items", *LIST_KEYS))
                if isinstance(rows, list):
                    containers.insert(0, value)
                    payload_rows = rows
                    break
            if isinstance(value, list):
                payload_rows = value
                break
        if payload_rows is not None:
            break
    if payload_rows is None:
        for node in objects(page.jsonld):
            if node.get("@type") == "ItemList" and isinstance(node.get("itemListElement"), list):
                containers.insert(0, node)
                payload_rows = node["itemListElement"]
                break
    if payload_rows is None:
        raise ResponseDrift("search.results", "is missing or is not an array")
    rows = []
    for index, node in enumerate(payload_rows):
        if not isinstance(node, dict) or not (url := entity_url(node)):
            raise ResponseDrift(f"search.results[{index}].url", "is missing or invalid")
        item = node.get("item")
        row = listing_row(item if isinstance(item, dict) else node, url, page.utc)
        warn_optional({field: row[field] for field in ALIASES if field not in NOT_ON_CARDS}, "search.results[]", warnings)
        rows.append(row)
    return rows, pagination(containers, page, warnings), page.version


def detail_page(entry, *, warnings=None):
    page = Page(entry)
    expected = listing_id(page.url)
    props = page.props if isinstance(page.props, dict) else {}
    price = dig(section(props, "title"), "price")
    items = dig(props, "viewItem.ecommerce.items")
    # The page shows the ad's price, place and facts in sections shaped like a search card; its JSON-LD has the text and the dates.
    shown = {**(price if isinstance(price, dict) else {}), "location": dig(section(props, "title"), "address"),
             "highlights": dig(section(props, "summary"), "items"), "images": dig(section(props, "gallery"), "photos"),
             "tracking": {"currency": dig(props, "viewItem.ecommerce.currency"), "ga4Item": items[0] if isinstance(items, list) and items else None}}
    row = None
    for node in objects(page.jsonld):
        url = entity_url(node)
        node_id = first(node, ("id", "listing_id", "listingId", "propertyID", "identifier"))
        if (url and listing_id(url) == expected) or (not url and str(node_id) == expected):
            parsed = listing_row(node, page.url, page.utc)
            # A bare JSON-LD reference can point to the page without describing a listing.
            if parsed["title"] or parsed["description"] or parsed["price"] is not None:
                row = listing_row(card({**node, **{key: value for key, value in shown.items() if value is not None}}), page.url, page.utc)
                break
    if row is None:
        raise ResponseDrift("detail.listing", "is missing or does not identify the requested listing")
    warn_optional({field: row[field] for field in ALIASES}, "detail.listing", warnings)
    return row, page.version


def slug(value):
    ascii_value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()
    result = re.sub(r"[^a-z0-9]+", "-", ascii_value).strip("-")
    if not result:
        raise Failure(2, "usage", "county and city must contain letters or digits")
    return result


def search_url(options):
    if options.city and not options.county:
        raise Failure(2, "usage", "--city needs --county: the site has no page for a town alone (example: --county Bihor --city Oradea)")
    path = f"/{TRANSACTIONS[options.transaction]}-{CATEGORIES[options.category]}"
    if options.county:
        county = slug(options.county)
        path += "/" + (county if county.startswith("judetul-") else "judetul-" + county)
    if options.city:
        path += "/" + slug(options.city)
    return ORIGIN + path


def matches(row, filters, land=False):
    """True, False, or None when the ad does not say what a filter asks (and no other filter rules it out)."""
    if filters["currency"] is None and (filters["min_price"], filters["max_price"]) != (None, None):
        filters = {**filters, "currency": "EUR"}  # 100000 RON is not 100000 EUR
    unknown = False
    for name, field, compare in (
        ("min_price", "price", lambda a, b: a >= b), ("max_price", "price", lambda a, b: a <= b),
        ("min_surface", "usable_m2", lambda a, b: a >= b), ("max_surface", "usable_m2", lambda a, b: a <= b),
        ("rooms", "rooms", lambda a, b: a == b), ("floor", "floor", lambda a, b: a == b),
        ("seller", "seller_type", lambda a, b: a == b), ("currency", "currency", lambda a, b: a.upper() == b),
    ):
        wanted, actual = filters[name], row[field]
        if field == "usable_m2" and land:
            actual = row["land_m2"] or actual
        if wanted is None:
            continue
        if actual is None:
            unknown = True
        elif not compare(actual, wanted):
            return False
    return None if unknown else True


def search(client, options, filters, *, snapshot=False):
    base = search_url(options)
    first_page, offset = (1, 0) if snapshot else options.cursor
    page_number = first_page
    seen, items, observed_versions = set(), [], set()
    total_seen, parsed, unverified = None, 0, 0
    warnings = set()
    if filters["currency"] is None and (filters["min_price"], filters["max_price"]) != (None, None):
        warnings.add("filter.price: compared in EUR, ads in RON left out (pass --currency RON for those)")
    fetch_details = getattr(options, "details", False)
    all_pages = snapshot or options.all_pages
    limit = None if snapshot else options.limit

    def outcome(cursor, complete, limited=False, budget=False):
        cursor = cursor and str(cursor).removesuffix(":0")  # the start of a page is that page: --cursor takes no «:0»
        return {"items": items[:limit], "site_total": total_seen, "unique_listings": len(seen),
                "unverified": unverified, "pages": parsed, "next_cursor": cursor, "complete": complete and not shifted, "limited": limited,
                "budget_reached": budget, "web_versions": sorted(observed_versions), "source_url": base, "warnings": sorted(warnings)}

    def out_of_budget(cursor):
        if snapshot:  # a snapshot is saved only when complete
            raise Failure(1, "local", f"Request budget of {client.budget} used up before the snapshot was complete")
        return outcome(cursor, False, budget=True)

    shifted = False
    while True:
        url = base if page_number == 1 else f"{base}?page={page_number}"
        if page_number > first_page and client.requests >= client.budget:
            return out_of_budget(str(page_number))
        entry = client.get(url, fresh=snapshot or options.fresh)
        if entry["status"] in (404, 410):
            if page_number > first_page and not snapshot:
                warnings.add(f"search.pagination: page {page_number} is gone, the list changed while it was read")
                return outcome(None, False)
            raise Failure(4, "search_route_missing", "The public search route was not found")
        rows, (link, total, last, current, has_next), version = search_page(entry, warnings=warnings)
        parsed += 1
        if version is not None:
            observed_versions.add(str(version))
        if current is not None and current != page_number:
            raise Failure(4, "pagination_unverified", "Search returned a different page number")
        if total is not None:
            if total_seen is not None and total_seen != total:
                if snapshot:
                    raise Failure(4, "pagination_unverified", "Reported total changed during pagination")
                warnings.add("search.pagination.total: changed while the list was read, an ad may be missing")
                shifted = True  # the counts can match again with an ad never read
            total_seen = total
        new = []  # with their place on the page: a resumed run cannot know which ads an earlier page repeated
        for position, row in enumerate(rows):
            if row["id"] not in seen:
                seen.add(row["id"])
                new.append((position, row))
        if page_number > first_page and not new:
            if not snapshot:
                warnings.add(f"search.pagination: page {page_number} brought nothing new, the list changed while it was read")
                return outcome(str(page_number), False)
            raise Failure(4, "pagination_unverified", "Search returned an empty or repeated continuation page")
        if offset and offset >= len(rows):
            raise Failure(4, "pagination_unverified", "Cursor offset exceeds the current page")
        new = [(position, row) for position, row in new if position >= offset]
        for index, (position, row) in enumerate(new):
            if fetch_details:
                if client.requests >= client.budget:
                    return out_of_budget(f"{page_number}:{position}")
                detailed = client.get(row["source_url"], fresh=snapshot or options.fresh)
                gone = detailed["status"] in (404, 410)
                if gone and snapshot:
                    raise Failure(4, "listing_disappeared", f"Listing {row['id']} disappeared during search", True)
                summary = row
                if gone:
                    row = {**summary, "not_found": True}
                    warnings.add("detail.listing: ads marked not_found were taken down during the search, only their card is shown")
                else:
                    detail, _ = detail_page(detailed, warnings=warnings)
                    row = {key: detail[key] if detail[key] is not None else summary[key] for key in ROW_FIELDS}
                    row["public_fields"] = {**summary["public_fields"], **detail["public_fields"]}
                if row["price_per_m2_source"] == "computed" or row["price_per_m2"] is None:
                    area = priced_area(row)
                    if row["price"] is not None and area and area > 0:
                        row["price_per_m2"] = round(row["price"] / area, 2)
                        row["price_per_m2_source"] = "computed"
            match = matches(row, filters, options.category == "land")
            unverified += match is None
            if match:
                items.append(row)
                if limit is not None and len(items) >= limit and index + 1 < len(new):
                    return outcome(f"{page_number}:{new[index + 1][0]}", False, limited=True)
        offset = 0
        has_more = bool(link) or has_next is True or (last is not None and page_number < last)
        known_end = has_next is False or (last is not None and page_number >= last)
        if first_page == 1 and total_seen is not None and len(seen) >= total_seen:
            known_end = True
        if link:
            try:
                next_url = public_url(urljoin(url, link))
            except Failure as exc:
                raise Failure(4, "pagination_unverified", "Unsupported next-page URL") from exc
            if next_url != f"{base}?page={page_number + 1}":
                raise Failure(4, "pagination_unverified", "Next-page link changed the search scope")
        if has_more and known_end:
            raise Failure(4, "pagination_unverified", "Conflicting pagination signals")
        if not has_more and not known_end and first_page == 1 and total_seen is not None:
            has_more = len(seen) < total_seen
        if not has_more and all_pages:
            if not known_end or (total_seen is not None and first_page == 1 and len(seen) != total_seen):
                if snapshot or not known_end:
                    raise Failure(4, "pagination_unverified", "Cannot verify the end or reconcile the listing total")
                warnings.add(f"search.pagination.total: the site says {total_seen}, {len(seen)} were read")
                return outcome(None, False)
        if not has_more or not all_pages or (limit is not None and len(items) >= limit):
            return outcome(str(page_number + 1) if has_more else None,
                           known_end and not has_more and (limit is None or len(items) <= limit),
                           limited=has_more and limit is not None and len(items) >= limit)
        page_number += 1
