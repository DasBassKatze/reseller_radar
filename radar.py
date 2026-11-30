import hashlib
from itertools import zip_longest
from urllib.error import HTTPError
import http.client
import ipaddress
import socket
from urllib.parse import quote
from repairs import estimate
from filters import PLATFORMS, distance, listing_city_point, listing_entities, listing_point, select_car, searches, vehicle_title
import json
import logging
import logging.handlers
import os
import re
import secrets
import sqlite3
import sys
import tempfile
from contextlib import closing
import threading
import time
import traceback
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from getpass import getpass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
os.chdir(os.environ.get("RADAR_DATA",ROOT))
os.umask(0o077)
CONF = Path("settings.json")
LOG = logging.handlers.RotatingFileHandler("radar.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
log_level = os.getenv("RADAR_LOG_LEVEL", "INFO").upper()
levels = {"DEBUG": logging.DEBUG, "INFO": logging.INFO, "WARNING": logging.WARNING, "ERROR": logging.ERROR}
handlers = [LOG]
if sys.stderr is not None:
    handlers.append(logging.StreamHandler())
logging.basicConfig(level=levels.get(log_level, logging.INFO), handlers=handlers,
                    format="%(asctime)s %(levelname)-8s %(name)s %(message)s")
service_log = logging.getLogger("radar")
scan_log = logging.getLogger("radar.scan")
telegram_log = logging.getLogger("radar.telegram")


def failure_context(exc):
    frames = traceback.extract_tb(exc.__traceback__, limit=-3)
    locations = " > ".join(f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}" for frame in frames)
    code = getattr(exc, "code", None)
    status = f" HTTP={code}" if isinstance(code, int) else ""
    return f"{type(exc).__name__}{status} {locations}".strip()


SITES = {"drom.ru": r"/\d+\.html$", "auto.ru": r"/cars/(?:used|new)/sale/.+/\d+[-\w]*/?$",
         "avito.ru": r"/[^/]+_\d+/?$",
         "farpost.ru": r"/[^/]+/.+?/[\w%-]+-[0-9]{6,}\.html$",
         "youla.ru": r"/[^/]+/.+?/[\w%-]+-[a-f0-9]{24}/?$"}
RULES = {
    "разбор": r"\b(?:на разбор\w*|в разбор\w*|по запчастям|на запчасти|авторазбор\w*)\b",
    "документы": r"\b(?:без (?:док\w*|птс|стс)|(?:документ\w*|птс|стс) (?:нет|утерян\w*|отсутств\w*)|нет (?:документ\w*|птс|стс))\b",
    "залог": r"\b(?:в залоге|под залогом|залогов\w* авто\w*)\b",
    "регистрация": r"\b(?:запрет на рег\w*|вечн\w+ учет|на учет не (?:постав\w*|вста\w*)|ограничен\w* на рег\w*)\b",
}


def site(url):
    if not isinstance(url,str) or any(ord(c)<32 or c in "\\ " for c in url):
        raise ValueError("Некорректный адрес")
    parts = urlsplit(url)
    for domain in SITES:
        if parts.username is None and parts.password is None and parts.scheme == "https" and parts.port in (None,443) and not parts.username and (parts.hostname == domain or (parts.hostname or "").endswith("." + domain)):
            return domain
    raise ValueError("Нужна HTTPS-ссылка на поддерживаемую площадку")


def flags(text):
    clean = re.sub(r"\s+", " ", text.lower().replace("ё", "е"))
    clean = re.sub(r"\bне (?:на разбор\w*|по запчастям|на запчасти|в залоге)|\b(?:запрет на рег\w+(?: действия)?|ограничения на регистрацию) отсутствует\b", "", clean)
    return [f"{label} («{m.group()}»)" for label, rule in RULES.items() if (m := re.search(rule, clean))]


class Page(HTMLParser):
    def __init__(self, url=""):
        super().__init__()
        self.url = url
        self.domain = site(url) if url else ""
        self.unavailable = False
        self.links, self.meta, self.fields, self.stack = [], {}, {}, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        prop = a.get("itemprop") or a.get("property") or a.get("name")
        if prop and a.get("content"):
            self.meta[prop.lower()] = a["content"]
            if a.get("itemprop") == "description":
                self.meta["description:full"] = a["content"]
        if "data-map-lat" in a and "data-map-lon" in a:
            self.meta.update(latitude=a["data-map-lat"], longitude=a["data-map-lon"])
        key = "jsonld" if tag=="script" and a.get("type")=="application/ld+json" else None
        marker = str(a.get("data-marker") or a.get("data-ftid") or a.get("class") or "").lower()
        if prop and prop.lower() in ("vin", "vehicleidentificationnumber"):
            key = prop.lower()
        if prop == "description" or any(x in marker for x in ["item-view/item-description", "bulletin-description", "cardescription__text", "cardescriptionhtml"]):
            key = "description"
        if prop == "price" or marker in ("bulletin-price","item-view/item-price","item-view/item-price-value","cardprice__price"):
            key = "price"
        if prop == "addressLocality" or (self.domain == "drom.ru" and marker == "city"):
            key = "city"
        if self.domain == "farpost.ru":
            if a.get("data-field") in ("text", "hasDocuments"):
                key = "description" if a["data-field"] == "text" else "documents"
            if a.get("data-bulletin-price"):
                self.meta["price"] = a["data-bulletin-price"]
        if tag == "script" and self.domain == "youla.ru":
            key = key or "youla_script"
        if tag == "h1":
            key = "title"
        if tag not in {"meta","link","img","input","br","hr","source","area","base","col","embed","param","track","wbr"}:
            self.stack.append((tag, key))

    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        for tag, key in reversed(self.stack):
            if tag in ("style", "script", "template") and not key:
                break
            if key:
                if key == "youla_script":
                    self.read_youla(data)
                else:
                    self.fields.setdefault(key, []).append(data)
                break

    def read_youla(self, script):
        marker = "window.__YOULA_STATE__"
        if not script.lstrip().startswith(marker):
            return
        try:
            state, _ = json.JSONDecoder().raw_decode(script.split("=",1)[1].lstrip())
            products = state["entities"].get("products", [])
        except (IndexError, KeyError, TypeError, AttributeError, ValueError, RecursionError):
            return
        if not isinstance(products,list):
            return
        path = urlsplit(self.url).path.rstrip("/")
        identifier = re.search(r"-([a-f0-9]{24})$",path)
        for product in products:
            if not isinstance(product,dict):
                continue
            address = product.get("url")
            if isinstance(address,str):
                self.links.append(address)
            if not identifier or product.get("id") != identifier[1]:
                continue
            self.unavailable = bool(product.get("isSold") or product.get("isArchived"))
            for external, internal in (("name","title"),("description","description")):
                if isinstance(product.get(external),str):
                    self.fields[internal] = [product[external]]
            amount = product.get("discountedPrice")
            if type(amount) is not int:
                amount = product.get("price")
            if type(amount) is int and 0 <= amount <= 10**14:
                self.meta["price"] = f"{amount // 100}.{amount % 100:02d}"
            location = product.get("location")
            if isinstance(location,dict):
                for key in ("latitude","longitude"):
                    if type(location.get(key)) in (int,float):
                        self.meta[key] = str(location[key])

    def field(self, key):
        return " ".join(" ".join(self.fields.get(key, [])).split())


class MarketConnection(http.client.HTTPSConnection):
    def connect(self):
        addresses=socket.getaddrinfo(self.host,443,type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(addr[4][0]).is_global or ipaddress.ip_address(addr[4][0]).is_multicast for addr in addresses):
            raise ValueError("Адрес площадки недоступен")
        last_error=None
        for family,kind,proto,_,address in addresses:
            raw=socket.socket(family,kind,proto)
            raw.settimeout(self.timeout)
            try:
                raw.connect(address)
                self.sock=self._context.wrap_socket(raw,server_hostname=self.host)
                return
            except OSError as exc:
                raw.close()
                last_error=exc
        raise last_error


def fetch(url):
    domain=site(url)
    started=time.monotonic()
    for _ in range(4):
        if site(url)!=domain:
            raise ValueError("Перенаправление на другой сайт")
        parts=urlsplit(url)
        conn=MarketConnection(parts.hostname,timeout=15)
        try:
            path=quote(parts.path or "/",safe="/%:@-._~!$&'()*+,;=")
            if parts.query:
                path+="?"+quote(parts.query,safe="=&%:+-._~!$'()*,;/?@")
            conn.request("GET",path,headers={"User-Agent":"ResellerRadar/1.0","Accept-Language":"ru"})
            response=conn.getresponse()
            scan_log.debug("Ответ площадки domain=%s status=%s elapsed_ms=%d", domain, response.status, (time.monotonic()-started)*1000)
            if response.status in (301,302,303,307,308) and response.getheader("Location"):
                url=urljoin(url,response.getheader("Location"))
                continue
            if response.status!=200:
                raise HTTPError(url,response.status,"HTTP "+str(response.status),response.headers,None)
            raw=response.read(6000001)
            if len(raw)>6000000:
                raise ValueError("Слишком большая страница")
            encoding = re.search(rb'<meta\s+charset=[\"\']?([a-z0-9_-]+)', raw[:8192], re.I)
            declared = encoding[1].decode('ascii') if encoding else None
            charset = response.headers.get_content_charset() or declared or ("windows-1251" if domain == "farpost.ru" else "utf-8")
            parser=Page(url)
            parser.feed(raw.decode(charset,"replace"))
            return parser
        finally:
            conn.close()
    raise ValueError("Слишком много перенаправлений")


def links(page, url):
    domain = site(url)
    result = []
    for href in page.links:
        full = urljoin(url, href).split("?")[0].split("#")[0]
        try:
            if site(full) == domain and re.search(SITES[domain], urlsplit(full).path) and full not in result:
                result.append(full)
        except ValueError:
            continue
    return result


def listing_price(page):
    offers = [item.get("price") for item in listing_entities(page)
              if item.get("@type") in ("Offer", "https://schema.org/Offer")
              and item.get("priceCurrency", "RUB") in ("RUB", "RUR")]
    for value in (page.meta.get("product:price:amount"), page.meta.get("price"), page.field("price"), *offers):
        if not isinstance(value, (str, int, float)):
            continue
        match = re.fullmatch(r"([0-9\s]+)(?:[.,]\d{1,2})?\s*(?:₽|руб\.?|RUB)?", str(value).strip(), re.I)
        digits = "".join(match[1].split()) if match else ""
        if 0 < len(digits) <= 12 and int(digits):
            return int(digits)
    return 0


def vehicle_vin(page):
    names = ("vehicleidentificationnumber", "vin")
    vins = [page.meta.get(name, "") for name in names]
    for name in names:
        vins.append(page.field(name))
    for node in listing_entities(page):
        vins.extend(node.get(field, "") for field in ("vehicleIdentificationNumber", "vin"))
    valid = {vin.strip().upper() for vin in vins if isinstance(vin, str)
             and re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin.strip().upper()) and len(set(vin.strip().upper())) >= 5
             and vin.strip()[-4:].isdigit()}
    return valid.pop() if len(valid) == 1 else ""


def seller_description(page):
    return page.field("description") or page.meta.get("description:full", "")


def assess(page, subscription, db, vehicle, key):
    _, mode, name, _, cap, target, costs, minimum = subscription
    if page.unavailable:
        return "skip", "Объявление снято или продано."
    title = page.field("title") or page.meta.get("og:title", "")
    if not title or re.search("captcha|капча|доступ ограничен|проверка браузера", title, re.I):
        raise ValueError("Карточка недоступна")
    price = listing_price(page)
    if cap and price > cap:
        return "skip", f"Цена выше установленного лимита ({cap:,} ₽)."
    desc = seller_description(page)
    reasons = flags(title + ". " + page.field("documents") + ". " + (desc or page.meta.get("og:description", "")))
    if reasons:
        return "risk", ", ".join(reasons)
    missing = []
    if not desc:
        missing.append("нет полного описания")
    if not price:
        missing.append("не удалось прочитать цену")
    analysis, parts_cost, uncertain = estimate(db, vehicle[0], title, desc, vehicle[1:], key)
    if uncertain:
        missing.append("неполная оценка вложений")
    note = "\n"+analysis
    if target and price:
        margin = target - price - costs - parts_cost
        if mode == "перепродажа" and margin < minimum:
            return "skip", f"Расчётная прибыль {margin:,} ₽ ниже заданного минимума ({minimum:,} ₽)."
        note += f"\nРасчёт по твоему ориентиру: {target:,} − {price:,} − {costs:,} − {parts_cost:,} = {margin:,} ₽"
        basis = price + costs + parts_cost
        roi = 100 * margin / basis
        band = "убыток" if margin < 0 else "до 50 тыс. ₽" if margin < 50000 else "50–149 тыс. ₽" if margin < 150000 else "от 150 тыс. ₽"
        rating = "убыточно" if roi < 0 else "низкая доходность" if roi < 10 else "выгодно" if roi < 20 else "очень выгодно"
        if missing:
            note += f"\nПрибыль до неучтённых затрат: {margin:,} ₽ ({roi:.1f}%). Категория и выгодность: недостаточно данных."
        else:
            note += f"\nТеоретическая прибыль: {margin:,} ₽ · категория: {band}\nДоходность: {roi:.1f}% · {rating} (оценка по заданным расходам)"
    else:
        note += "\nТеоретическая прибыль и выгодность: недостаточно данных о цене покупки или продажи."
    card = f"{name} · {title[:180]}\n" + (f"{price:,} ₽" if price else "Цена неизвестна") + note
    if missing:
        return "review", card + "\nУточнить: " + ", ".join(missing)
    return "ok", card + "\nВ тексте стоп-признаки не найдены."


def connect():
    db = sqlite3.connect("radar.sqlite", timeout=30)
    db.execute("pragma journal_mode=WAL")
    return db


def initialize(db):
    db.executescript("""
    create table if not exists sub(id integer primary key, mode, name, url, cap, target, costs, minimum, active default 1, status default 'ожидает', due default 0, failures default 0);
    create table if not exists item(sid, url, state, card, sent default 0, unique(sid,url));
    create table if not exists config(key primary key,value);
    """)

    with db:
        for field in ('uid','brand','model','gen'):
            if field not in {r[1] for r in db.execute("pragma table_info(sub)")}:
                db.execute(f"alter table sub add column {field} text default ''")
        columns={r[1] for r in db.execute("pragma table_info(sub)")}
        for field,definition in {"rules":"text default '[]'", "minutes":"integer default 45","lat":"real","lon":"real","radius":"real default 0","revision":"integer default 0","source_urls":"text default '{}'"}.items():
            if field not in columns:
                db.execute(f"alter table sub add column {field} {definition}")
        if "minutes" not in columns:
            db.execute("update sub set minutes=case when url like '%avito.ru/%' then coalesce((select cast(value as integer) from config where key='avito_minutes'),45) else 10 end")
        if 'retry' not in {r[1] for r in db.execute("pragma table_info(item)")}:
            db.execute("alter table item add column retry real default 0")
        item_columns = {r[1] for r in db.execute("pragma table_info(item)")}
        for field, definition in (("price","integer default 0"),("vin","text default ''"),
                                  ("checked","real default 0"),("price_notice","integer default 0"),
                                  ("title","text default ''"),("description","text default ''")):
            if field not in item_columns:
                db.execute(f"alter table item add column {field} {definition}")
        db.executescript("""
        create table if not exists price_history(item_id integer, price integer, observed real);
        create index if not exists price_history_item on price_history(item_id,observed desc);
        create table if not exists vin_delivery(uid text, vin text, price integer, state text, primary key(uid,vin));
        create table if not exists member(uid text primary key);
        create table if not exists ticket(digest text primary key,kind,uid,expires);
        create table if not exists quote(uid,brand,model,gen,part,price,source,created,unique(uid,brand,model,gen,part,source));
        create table if not exists prices(key primary key,ts,payload);
        """)
        db.execute("insert or ignore into member select value from config where key='owner'")
        db.execute("update sub set uid=(select value from config where key='owner') where uid='' and exists(select 1 from config where key='owner')")


def issue(db,kind,uid,seconds):
    token=secrets.token_urlsafe(24)
    db.execute("delete from ticket where expires<?",(time.time(),))
    db.execute("insert into ticket values(?,?,?,?)",(digest(token),kind,uid,time.time()+seconds))
    return token

def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()

def redeem(db,kind,token):
    if not db.in_transaction:
        db.execute("begin immediate")
    params=(digest(token),kind,time.time())
    row=db.execute("select uid from ticket where digest=? and kind=? and expires>?",params).fetchone()
    if row:
        db.execute("delete from ticket where digest=?",(params[0],))
    return row


def save_observation(db, sid, link, revision, state, card, price, vin, now, *, title="", description=""):
    with db:
        if not db.in_transaction:
            db.execute("begin immediate")
        if not db.execute("select 1 from sub where id=? and active=1 and revision=?", (sid,revision)).fetchone():
            return
        previous = db.execute("select rowid,state,price,price_notice,sent from item where sid=? and url=?", (sid,link)).fetchone()
        if previous:
            item_id, old_state, old_price, notice, sent = previous
            dropped = 0 < price < old_price
            entering = state in ("ok","review") and (old_state not in ("ok","review") or old_state == "review" and state == "ok")
            requeue = entering or (state in ("ok","review") and dropped)
            if requeue:
                sent = 0
                if dropped and not notice:
                    notice = old_price
            if state not in ("ok","review") or (notice and price >= notice):
                notice = 0
            db.execute("""update item set state=?,card=?,price=?,vin=coalesce(nullif(?,''),vin),checked=?,
                          title=coalesce(nullif(?,''),title),description=coalesce(nullif(?,''),description),
                          price_notice=?,sent=?,retry=case when ? then 0 else retry end where rowid=?""",
                       (state,card,price or old_price,vin,now,title,description,notice,sent,requeue,item_id))
        else:
            old_price = 0
            item_id = db.execute("insert into item(sid,url,state,card,price,vin,checked,title,description) values(?,?,?,?,?,?,?,?,?)",
                                 (sid,link,state,card,price,vin,now,title,description)).lastrowid
        if price and price != old_price:
            db.execute("insert into price_history values(?,?,?)",(item_id,price,now))


def retry_time(headers, now):
    value = (headers.get("Retry-After") or "").strip() if headers is not None else ""
    if value.isascii() and value.isdigit() and len(value) <= 9:
        return now + int(value)
    try:
        retry_after = parsedate_to_datetime(value)
        if retry_after.tzinfo is None:
            retry_after = retry_after.replace(tzinfo=timezone.utc)
        retry_at = retry_after.timestamp()
        if retry_at > now:
            return retry_at
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return now + 30 * 60


def scan(db, row, key, search_pages, revision=None, *, cooldowns=None):
    vehicle=db.execute("select uid,brand,model,gen,rules,lat,lon,radius,revision,source_urls from sub where id=?",(row[0],)).fetchone()
    if not vehicle or (revision is not None and revision!=vehicle[8]):
        return "Подборка изменилась"
    rules = json.loads(vehicle[4])
    sources = json.loads(vehicle[9]) or {site(row[3]): row[3]}
    scan_log.debug("Источники подборки id=%s: %s", row[0], ", ".join(sources))
    if cooldowns is None:
        cooldowns = {}
    statuses = []
    successful = False
    for platform, url in sources.items():
        name = PLATFORMS[platform][0]
        retry_at, code = cooldowns.get(platform, (0, None))
        if retry_at <= time.time():
            try:
                status = scan_platform(db, row, key, search_pages, vehicle, rules, platform, url)
                statuses.append(status if len(sources) == 1 else f"{name} — {status}")
                successful = True
                continue
            except (OSError, ValueError, http.client.HTTPException) as exc:
                scan_log.warning("Ошибка площадки id=%s domain=%s %s", row[0], platform, failure_context(exc))
                code = getattr(exc, "code", None)
                if code not in (429, 439):
                    statuses.append(f"{name} — {str(exc)[:160]}")
                    continue
                retry_at = retry_time(exc.headers, time.time())
                cooldowns[platform] = (retry_at, code)
        retry_label = datetime.fromtimestamp(retry_at, timezone.utc).strftime("%d.%m %H:%M UTC")
        statuses.append(f"{name} — HTTP {code}. Пауза до {retry_label}")
    summary = "\n".join(statuses)
    if not successful:
        raise ValueError(summary)
    return summary


def scan_platform(db, row, key, search_pages, vehicle, rules, platform, url):
    sid = row[0]
    started=time.monotonic()
    pages=[]
    feed_errors=[]
    for feed in searches(url,rules,platform):
        try:
            if site(feed) in ("youla.ru","farpost.ru") and re.search(SITES[site(feed)],urlsplit(feed).path):
                pages.append([feed])
                continue
            if feed not in search_pages:
                search_pages[feed]=links(fetch(feed),feed)
            if search_pages[feed]:
                pages.append(search_pages[feed])
            else:
                feed_errors.append("объявления отсутствуют в полученном HTML или выдача пуста")
        except (OSError,ValueError,http.client.HTTPException) as exc:
            scan_log.debug("Ошибка загрузки выдачи id=%s domain=%s %s", sid, platform, failure_context(exc))
            if getattr(exc, "code", None) in (429, 439):
                raise
            feed_errors.append(str(exc)[:100])
            if getattr(exc, "code", None) == 403:
                break
    if not pages:
        raise ValueError("; ".join(dict.fromkeys(feed_errors))[:160] or "Нет доступных карточек")
    urls=list(dict.fromkeys(u for group in zip_longest(*pages) for u in group if u))
    checked = {link: seen for link, seen in db.execute("select url,checked from item where sid=?", (sid,))}
    new_links = [link for link in urls if link not in checked][:15]
    old_links = sorted((link for link in urls if link in checked), key=checked.get)[:15]
    count = errors = missing_geo = 0
    for link in new_links + old_links:
        time.sleep(3)
        try:
            page=fetch(link)
            display_title = page.field("title") or page.meta.get("og:title", "")
            if not display_title or re.search(r"captcha|капча|доступ ограничен|проверка браузера|access denied", display_title, re.I):
                raise ValueError("Карточка недоступна")
            car = select_car(vehicle_title(page), rules)
            km = None
            approximate = False
            state, card = "skip", "Марка, модель или поколение не совпали с выбранными."
            if car is not None:
                if vehicle[7]:
                    loc = listing_point(page)
                    if not loc:
                        loc = listing_city_point(page)
                        approximate = bool(loc)
                    if loc:
                        km = distance(vehicle[5:7], loc)
                    else:
                        missing_geo += 1
                if vehicle[7] and km is None:
                    state, card = "incomplete", "Не удалось определить местоположение. Радиус не проверен."
                elif vehicle[7] and km > vehicle[7]:
                    basis = " по центру города" if approximate else ""
                    card = f"Расстояние{basis} {km:.1f} км превышает радиус {vehicle[7]:g} км."
                else:
                    profile = (vehicle[0], *car) if rules else vehicle[:4]
                    state, card = assess(page,row,db,profile,key)
                    if km is not None and card:
                        basis = "примерно, по центру города" if approximate else "по прямой"
                        card += f"\nДо точки поиска: {km:.1f} км ({basis})."
        except Exception as exc:
            scan_log.debug("Ошибка карточки id=%s domain=%s %s", sid, platform, failure_context(exc))
            if getattr(exc, "code", None) in (403, 429, 439):
                raise
            errors += 1
            if errors >= 4:
                break
            continue
        save_observation(db,sid,link,vehicle[8],state,card,listing_price(page),vehicle_vin(page),time.time(),
                         title=display_title[:300], description=seller_description(page)[:12000])
        count += 1
        scan_log.debug("Карточка обработана id=%s domain=%s status=%s", sid, platform, state)
    scan_log.info("Площадка проверена id=%s domain=%s examined=%s listing_errors=%s feed_errors=%s elapsed_ms=%d",
                  sid, platform, count, errors, len(feed_errors), (time.monotonic()-started)*1000)
    return f"проверено карточек {count}, ошибок выдачи {len(feed_errors)}, ошибок карточек {errors}, без координат {missing_geo}, в выдаче {len(urls)}"


def worker(key):
    db = connect()
    cooldowns = {}
    while True:
        now=time.time()
        batch=db.execute("select id,mode,name,url,cap,target,costs,minimum,minutes,revision,failures from sub where active=1 and due<=? order by due",(now,)).fetchall()
        search_pages={}
        for entry in batch:
            row,minutes,revision,old_failures=entry[:8],*entry[8:]
            failures=0
            scan_log.info("Начат опрос подборки id=%s", row[0])
            try:
                status=scan(db,row,key,search_pages,revision,cooldowns=cooldowns)
            except Exception as exc:
                failures=old_failures+1
                scan_log.warning("Опрос не завершён id=%s attempt=%s %s", row[0], failures, failure_context(exc))
                status=str(exc)[:1000]
            delay=max(minutes*60,min(3600,300*2**min(failures,4)))
            scan_log.debug("Следующий опрос id=%s delay_s=%s", row[0], delay)
            with db:
                db.execute("update sub set status=?,failures=?,due=? where id=? and active=1 and revision=?",(time.strftime("%H:%M")+" "+status,failures,time.time()+delay,row[0],revision))
        time.sleep(3)


def subscription_menu(db, uid, page=0):
    size = 8
    total = db.execute("select count(*) from sub where uid=?", (uid,)).fetchone()[0]
    if not total:
        return "Подписок пока нет. Создай подборку в веб-кабинете. Для входа отправь /web.", []
    page = min(page, (total - 1) // size)
    rows = db.execute("select id,name,active from sub where uid=? order by id limit ? offset ?", (uid,size,page*size))
    buttons = []
    for sid,name,active in rows:
        action = "Отключить" if active else "Включить"
        buttons.append([{"text": f"{action} · {name[:45]}", "callback_data": f"s:{sid}:{int(not active)}:{page}"}])
    nav = []
    if page:
        nav.append({"text":"Назад","callback_data":f"p:{page-1}"})
    if (page+1)*size < total:
        nav.append({"text":"Далее","callback_data":f"p:{page+1}"})
    if nav:
        buttons.append(nav)
    return f"Мои подписки · {total}. Выбери действие.", buttons


def subscription_click(db, uid, data):
    if not db.execute("select 1 from member where uid=?", (uid,)).fetchone():
        return "Доступ закрыт", None
    match = re.fullmatch(r"p:(\d{1,9})", data)
    if match:
        return "", int(match[1])
    match = re.fullmatch(r"s:(\d{1,18}):([01]):(\d{1,9})", data)
    if not match:
        return "Кнопка устарела", None
    sid, active, page = map(int, match.groups())
    found = db.execute("select active from sub where uid=? and id=?", (uid,sid)).fetchone()
    if not found:
        return "Подписка недоступна", None
    if found[0] != active:
        db.execute("update sub set active=?, due=0,revision=revision+1 where uid=? and id=?", (active,uid,sid))
    return ("Подписка включена" if active else "Подписка отключена"),page


def run(cfg):
    db=connect()
    initialize(db)
    for env_key, field in (("RADAR_WEB_HOST","web_host"),("RADAR_WEB_URL","web_url"),("RADAR_BRAVE_KEY","brave_key")):
        if os.environ.get(env_key):
            cfg[field]=os.environ[env_key]
    from dashboard import start_web
    service_log.info("ResellerRadar запущен level=%s", logging.getLevelName(logging.getLogger().level))
    start_web(cfg,connect,site,issue,redeem,digest)
    threading.Thread(target=worker,args=(cfg.get("brave_key",""),),daemon=True).start()
    def api(method, **params):
        req=Request(f"https://api.telegram.org/bot{cfg['token']}/{method}", data=urlencode(params).encode())
        started = time.monotonic()
        try:
            with urlopen(req, timeout=25) as resp:
                result = json.load(resp)["result"]
        except (OSError, ValueError, KeyError) as exc:
            telegram_log.debug("Ошибка API method=%s %s",method,failure_context(exc))
            raise
        telegram_log.debug("API выполнен method=%s elapsed_ms=%d", method, (time.monotonic()-started)*1000)
        return result
    def setting(key):
        row=db.execute("select value from config where key=?", (key,)).fetchone()
        return row[0] if row else ""
    def setval(key,value):
        db.execute("insert or replace into config values(?,?)",(key,str(value)))
    def send(chat, text):
        for i in range(0,len(text),3500):
            api("sendMessage",chat_id=chat,text=text[i:i+3500],disable_web_page_preview="true")
    while True:
        try:
            for update in api("getUpdates",offset=setting("offset") or 0,timeout=4,allowed_updates=json.dumps(["message","callback_query"])):
                callback = update.get("callback_query")
                if callback:
                    message = callback.get("message", {})
                    chat = message.get("chat", {})
                    uid = str(callback["from"]["id"])
                    notice, page = "Доступ закрыт", None
                    with db:
                        if chat.get("type") == "private" and str(chat.get("id")) == uid:
                            notice,page = subscription_click(db,uid,callback.get("data",""))
                        setval("offset",update["update_id"]+1)
                    try:
                        api("answerCallbackQuery", callback_query_id=callback["id"], text=notice)
                    except OSError:
                        telegram_log.warning("Не удалось подтвердить нажатие в Telegram")
                    if page is not None:
                        title,buttons = subscription_menu(db,uid,page)
                        try:
                            api("editMessageText",chat_id=uid,message_id=message["message_id"],text=title,reply_markup=json.dumps({"inline_keyboard":buttons}))
                        except HTTPError as exc:
                            if exc.code != 400:
                                raise
                    continue
                msg=update.get("message",{})
                chat=msg.get("chat",{})
                cid=str(chat.get("id",""))
                body=msg.get("text","")
                reply=""
                menu=False
                with db:
                    if chat.get("type")=="private" and body:
                        if not setting("owner") and secrets.compare_digest(body.encode(),("/start "+cfg["pin"]).encode()):
                            setval("owner",cid)
                            db.execute("insert or ignore into member values(?)",(cid,))
                            db.execute("update sub set uid=? where uid=''",(cid,))
                            menu=True
                        elif db.execute("select 1 from member where uid=?",(cid,)).fetchone():
                            if body=="/web":
                                reply="Вход на 10 минут. Открой "+cfg.get("web_url","http://127.0.0.1:8787")+" и введи код:\n"+issue(db,"login",cid,600)
                            else:
                                menu=True
                        elif body.startswith("/start ") and redeem(db,"invite",body[7:].strip()):
                            db.execute("insert into member values(?)",(cid,))
                            menu=True
                    setval("offset",update["update_id"]+1)
                if menu:
                    title,buttons=subscription_menu(db,cid)
                    api("sendMessage",chat_id=cid,text=title,reply_markup=json.dumps({"inline_keyboard":buttons}))
                if reply:
                    send(cid,reply)
            if setting("owner"):
                pending=db.execute("""select item.rowid,card,item.url,sub.uid,state,vin,price,price_notice,checked
                    from item join sub on sub.id=sid join member on member.uid=sub.uid
                    where state in ('ok','review') and sent=0 and active=1 and retry<=?
                    order by case when state='ok' then 0 else 1 end, case when price>0 then price else 1e15 end, item.rowid limit 5""",(time.time(),)).fetchall()
                for rid,card,url,uid,state,vin,price,notice,checked in pending:
                    if not db.execute("select 1 from item join sub on sid=id where item.rowid=? and checked=? and active=1 and sent=0",(rid,checked)).fetchone():
                        continue
                    delivered = db.execute("select price,state from vin_delivery where uid=? and vin=?",(uid,vin)).fetchone() if vin else None
                    if delivered and not (state == "ok" and delivered[1] == "review") and (not price or (delivered[0] and price >= delivered[0])):
                        with db:
                            db.execute("update item set sent=1,price_notice=0 where rowid=? and checked=?", (rid,checked))
                        continue
                    previous_price = notice or (delivered[0] if delivered else 0)
                    prefix = f"Цена снизилась: {previous_price:,} → {price:,} ₽\n" if 0 < price < previous_price else ""
                    try:
                        send(uid,prefix+("Нужна проверка\n" if state=="review" else "Подходит\n")+card+"\n"+url)
                    except (OSError,ValueError) as exc:
                        telegram_log.warning("Доставка отложена item_id=%s %s",rid,failure_context(exc))
                        with db:
                            db.execute("update item set retry=? where rowid=?",(time.time()+300,rid))
                        continue
                    with db:
                        db.execute("update item set sent=1,price_notice=0 where rowid=? and checked=?", (rid,checked))
                        if vin:
                            db.execute("insert or replace into vin_delivery values(?,?,?,?)",(uid,vin,price,state))
                    telegram_log.info("Отчёт доставлен item_id=%s status=%s",rid,state)
        except Exception as exc:
            telegram_log.warning("Опрос Telegram прерван %s",failure_context(exc))
            time.sleep(15)


def save_public_settings(settings):
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=CONF.parent, prefix=".settings-", delete=False
    ) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(settings, stream, ensure_ascii=False, indent=2)
            stream.close()
            os.replace(temporary, CONF)
        finally:
            temporary.unlink(missing_ok=True)


def load_settings(db, *, setup=False):
    try:
        settings = json.loads(CONF.read_text(encoding="utf-8"))
    except FileNotFoundError:
        settings = {}
    except (ValueError, UnicodeError):
        raise SystemExit("Не удалось прочитать settings.json. Проверьте формат файла.") from None
    if not isinstance(settings, dict):
        raise SystemExit("Файл settings.json должен содержать JSON-объект.")
    had_legacy_fields = "token" in settings or "pin" in settings
    legacy_token = settings.pop("token", None)
    legacy_pin = settings.pop("pin", None)

    def credentials():
        return dict(db.execute("select key,value from config where key in ('telegram_token','telegram_pin')"))

    current = credentials()
    token = current.get("telegram_token") or legacy_token
    if not token and setup:
        token = getpass("Токен от BotFather (ввод скрыт): ").strip()
    if not token and not setup:
        raise SystemExit("Токен Telegram отсутствует. Сначала выполните radar.py --setup.")
    if not isinstance(token, str) or not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise SystemExit("Некорректный формат токена Telegram.")
    pin = legacy_pin if isinstance(legacy_pin, str) and re.fullmatch(r"[0-9a-f]{16}", legacy_pin) else secrets.token_hex(8)
    with db:
        db.executemany("insert or ignore into config values(?,?)",
                       (("telegram_token", token), ("telegram_pin", pin)))
    current = credentials()

    if had_legacy_fields:
        save_public_settings(settings)
    return {**settings, "token": current["telegram_token"], "pin": current["telegram_pin"]}


if __name__ == "__main__":
    setup = "--setup" in sys.argv
    with closing(connect()) as db:
        initialize(db)
        settings = load_settings(db, setup=setup)
        owner = db.execute("select 1 from config where key='owner'").fetchone()
    if setup:
        if owner:
            print("Токен сохранён в базе. Telegram уже привязан.")
        else:
            print("Отправь своему боту: /start", settings["pin"])
    else:
        run(settings)
