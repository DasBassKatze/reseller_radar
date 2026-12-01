"""Client for the documented Rest-App listing feeds."""
import http.client
import json
import re
from contextlib import closing
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit

from filters import PLATFORMS

HOST = "rest-app.net"
FEEDS = {"avito.ru": "/api/ads", "auto.ru": "/api-auto-ru/ads"}
AVITO_CATEGORIES = {
    "avtomobili": 9,
    "zapchasti_i_aksessuary": 10,
    "bytovaya_tehnika": 21,
    "nastolnye_kompyutery": 31,
    "audio_i_video": 32,
    "telefony": 84,
    "igry_pristavki_i_programmy": 97,
    "noutbuki": 98,
    "tovary_dlya_kompyutera": 101,
}
PAGE_SIZE = 50
MAX_PAGES = 20
MAX_BODY = 4_000_000
MOSCOW = timezone(timedelta(hours=3))


def scope(platform, url):
    """Translate simple search URLs while preserving custom HTML-only filters."""
    if platform == "auto.ru" and url == PLATFORMS[platform][1]:
        return "", "", None
    if platform != "avito.ru":
        return None
    parts = urlsplit(url)
    match = re.fullmatch(r"/([a-z0-9_-]+)/([a-z0-9_]+)/?", parts.path)
    params = parse_qs(parts.query, keep_blank_values=True)
    terms = params.get("q", [""])
    if not match or parts.fragment or params.keys() - {"q"} or len(terms) != 1 or len(terms[0]) > 150:
        return None
    region, category = match.groups()
    if category in AVITO_CATEGORIES:
        return region, terms[0].strip(), AVITO_CATEGORIES[category]
    return None


class RestApp:
    def __init__(self, login, token):
        self.login = login
        self.token = token

    def request(self, path, **params):
        query = urlencode(dict(params, login=self.login, token=self.token))
        # Fixed HTTPS host and endpoint, with no redirects or environment proxy.
        with closing(http.client.HTTPSConnection(HOST, timeout=15)) as conn:
            conn.request("GET", path + "?" + query, headers={"Accept": "application/json",
                                                            "User-Agent": "ResellerRadar/1.0"})
            response = conn.getresponse()
            if response.status in (403, 429):
                raise HTTPError(HOST, response.status, "Rest-App: HTTP " + str(response.status),
                                response.headers, None)
            if response.status in (400, 401):
                raise ValueError(f"Rest-App: HTTP {response.status}. Проверьте доступ API и настройки.") from None
            if response.status != 200:
                raise ValueError(f"Rest-App: HTTP {response.status}.")
            body = response.read(MAX_BODY + 1)
        if len(body) > MAX_BODY:
            raise ValueError("Rest-App: слишком большой ответ.")
        try:
            result = json.loads(body)
        except (ValueError, RecursionError):
            raise ValueError("Rest-App: ответ не в формате JSON.") from None
        if not isinstance(result, dict) or result.get("status") != "ok" or not isinstance(result.get("data"), list):
            raise ValueError("Rest-App: API вернул ошибку или неожиданный формат. Проверьте доступ и лимиты.")
        return [row for row in result["data"] if isinstance(row, dict)]

    def feed(self, platform, category, term, minutes, end, checkpoint=None):
        until = datetime.fromtimestamp(end, MOSCOW)
        since = until - timedelta(minutes=min(1450, minutes + 10))
        params = {"date1": since.strftime("%Y-%m-%d %H:%M:%S"),
                  "date2": until.strftime("%Y-%m-%d %H:%M:%S")}
        if platform == "avito.ru":
            params["category_id"] = category
            if term:
                params["q"] = term
        rows = []
        for offset in range(0, MAX_PAGES * PAGE_SIZE, PAGE_SIZE):
            if checkpoint:
                checkpoint()
            chunk = self.request(FEEDS[platform], **params, limit=PAGE_SIZE, offset=offset)
            rows.extend(chunk)
            if len(chunk) < PAGE_SIZE:
                return rows, False
        return rows, True

    def avito_card(self, identifier):
        records = self.request("/api/ad", avito_id=identifier)
        return next((row for row in records if str(row.get("avito_id")) == identifier), None)


def text(row, key, limit=300):
    value = row.get(key)
    return value.strip()[:limit] if isinstance(value, str) else ""


def images(row):
    values = row.get("images")
    if isinstance(values, str):
        values = values.split(",")
    if not isinstance(values, list):
        return []
    return [value.strip() for value in values[:40] if isinstance(value, str)]


def demo(row):
    return row.get("url") == "hidden_in_demo" or row.get("avito_id") == "hidden_in_demo"
