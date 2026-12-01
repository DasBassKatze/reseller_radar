"""Authenticated, read-only searches in the Laximo.Search catalog."""
import base64
import http.client
import json
import re
from contextlib import closing
from urllib.parse import urlencode

HOST = "sws.laximo.ru"
PREFIX = "/us2/public"
RESPONSE_LIMIT = 1_000_000
VIN = re.compile(r"[A-HJ-NPR-Z0-9]{17}")
SETTINGS = ("laximo_login", "laximo_password")


class CatalogError(Exception):
    pass


def saved_credentials(db):
    values = dict(db.execute("select key,value from config where key in (?,?)", SETTINGS))
    return values.get(SETTINGS[0], ""), values.get(SETTINGS[1], "")


def request(credentials, path, **params):
    basic = base64.b64encode(":".join(credentials).encode("utf-8")).decode("ascii")
    resource = PREFIX + path + "?" + urlencode(dict(params, locale="ru_RU"))
    try:
        # Fixed origin and known endpoints. No redirects, retries, or request logging.
        with closing(http.client.HTTPSConnection(HOST, timeout=6)) as connection:
            connection.request("GET", resource, headers={"Accept": "application/json",
                                                          "Authorization": "Basic " + basic})
            response = connection.getresponse()
            if response.status in (401, 403):
                raise CatalogError("Laximo отклонил доступ. Проверьте настройки каталога.")
            if response.status == 429:
                raise CatalogError("Достигнут лимит Laximo. Повторите поиск позже.")
            if response.status != 200:
                raise CatalogError("Laximo временно не может выполнить запрос.")
            raw = response.read(RESPONSE_LIMIT + 1)
        if len(raw) > RESPONSE_LIMIT:
            raise ValueError
        payload = json.loads(raw)
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        raise CatalogError("Не удалось получить ответ от Laximo.") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise CatalogError("Laximo вернул неожиданный ответ.")
    return [record for record in payload["data"] if isinstance(record, dict)]


def fields(args):
    query, vin = args.get("q", ""), args.get("vin", "")
    if not isinstance(query, str) or not isinstance(vin, str):
        raise ValueError("Проверьте описание и VIN.")
    query, vin = query.strip(), vin.strip().upper()
    if not 2 <= len(query) <= 120 or len(vin) > 17:
        raise ValueError("Укажите название детали или артикул длиной от 2 до 120 символов.")
    if vin and not VIN.fullmatch(vin):
        raise ValueError("VIN должен содержать 17 латинских букв и цифр без I, O и Q.")
    if re.search(r"(?<![A-Z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Z0-9])", query.upper()):
        raise ValueError("Для VIN используйте отдельное поле.")
    if vin and args.get("consent") != "on":
        raise ValueError("Подтвердите отправку VIN в Laximo.")
    return query, vin


def string(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ""


def search(credentials, query, vin):
    params = {"query": query, "page": 0, "size": 20}
    label = ""
    if vin:
        cars = request(credentials, "/autoInfo/findByIdentString", identString=vin)
        indexed = {car["id"]: car for car in cars if type(car.get("id")) is int and car["id"] > 0
                   and car.get("state") == "success" and string(car.get("identString"), 32).upper() == vin}
        if len(indexed) != 1:
            raise CatalogError("В Laximo нет однозначной проиндексированной модификации для этого VIN. "
                               "Откройте Elcats или выполните поиск без VIN.")
        identifier, car = next(iter(indexed.items()))
        params["autoInfoId"] = identifier
        label = " ".join(filter(None, (string(car.get("brand"), 60), string(car.get("name"), 100))))
    rows = request(credentials, "/search/search", **params)
    parts = []
    for row in rows[:20]:
        article = string(row.get("oem"), 80)
        if not article:
            continue
        names = row.get("detailNames")
        names = [name for value in names[:20] if (name := string(value, 160))] if isinstance(names, list) else []
        replacements = row.get("replacements")
        crosses = []
        if isinstance(replacements, list):
            for entry in replacements[:30]:
                if isinstance(entry, dict):
                    reference = string(entry.get("replacementFor"), 80)
                    if reference and reference != article and reference not in crosses:
                        crosses.append(reference)
        parts.append({"article": article, "name": names[0] if names else "",
                      "brand": string(row.get("brand"), 80), "original": row.get("original") is True,
                      "crosses": crosses})
    return {"vehicle": label, "vin_matched": bool(vin), "parts": parts}
