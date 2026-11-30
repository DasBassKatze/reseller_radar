import hashlib
from itertools import zip_longest
from urllib.error import HTTPError
import http.client
import ipaddress
import socket
from urllib.parse import quote
from repairs import estimate
from filters import distance, listing_point, select_car, searches, vehicle_title
import json
import logging
import logging.handlers
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from getpass import getpass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
os.chdir(os.environ.get("RADAR_DATA",ROOT))
os.umask(0o077)
CONF = Path("settings.json")
LOG = logging.handlers.RotatingFileHandler("radar.log", maxBytes=500000, backupCount=3, encoding="utf8")
logging.basicConfig(level=logging.INFO, handlers=[LOG], format="%(asctime)s %(message)s")
SITES = {"drom.ru": r"/\d+\.html$", "auto.ru": r"/cars/(?:used|new)/sale/.+/\d+[-\w]*/?$",
         "avito.ru": r"/[^/]+_\d+/?$"}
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
    raise ValueError("Нужна HTTPS-ссылка на Дром, Авито или Авто.ру")


def flags(text):
    clean = re.sub(r"\s+", " ", text.lower().replace("ё", "е"))
    clean = re.sub(r"\bне (?:на разбор\w*|по запчастям|на запчасти|в залоге)|\b(?:запрет на рег\w+(?: действия)?|ограничения на регистрацию) отсутствует\b", "", clean)
    return [f"{label} («{m.group()}»)" for label, rule in RULES.items() if (m := re.search(rule, clean))]


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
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
        if prop == "description" or any(x in marker for x in ["item-view/item-description", "bulletin-description", "cardescription__text", "cardescriptionhtml"]):
            key = "description"
        if prop == "price" or "item-view/item-price" in marker:
            key = "price"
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
        for _, key in reversed(self.stack):
            if key:
                self.fields.setdefault(key, []).append(data)
                break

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
    for _ in range(4):
        if site(url)!=domain:
            raise ValueError("Перенаправление на другой сайт")
        parts=urlsplit(url)
        conn=MarketConnection(parts.hostname,timeout=15)
        try:
            path=quote(parts.path or "/",safe="/%:@-._~!$&'()*+,;=")
            if parts.query:
                path+="?"+quote(parts.query,safe="=&%:+-._~!$'()*,;/?@")
            conn.request("GET",path,headers={"User-Agent":"ListingRadar/1.0","Accept-Language":"ru"})
            response=conn.getresponse()
            if response.status in (301,302,303,307,308) and response.getheader("Location"):
                url=urljoin(url,response.getheader("Location"))
                continue
            if response.status!=200:
                raise HTTPError(url,response.status,"HTTP "+str(response.status),response.headers,None)
            raw=response.read(6000001)
            if len(raw)>6000000:
                raise ValueError("Слишком большая страница")
            parser=Page()
            parser.feed(raw.decode(response.headers.get_content_charset() or "utf-8","replace"))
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


def assess(page, subscription, db, vehicle, key):
    _, mode, name, _, cap, target, costs, minimum = subscription
    title = page.field("title") or page.meta.get("og:title", "")
    if not title or re.search("captcha|капча|доступ ограничен|проверка браузера", title, re.I):
        raise ValueError("Карточка недоступна")
    price_text = page.meta.get("product:price:amount") or page.meta.get("price") or page.field("price")
    match = re.fullmatch(r"([\d\s\xa0]+)(?:[.,]00?)?\s*(?:₽|руб\.?)?", price_text.strip())
    price = int("".join(match[1].split())) if match else 0
    if cap and price > cap:
        return "skip", ""
    desc = page.field("description") or page.meta.get("description:full","")
    reasons = flags(title + ". " + (desc or page.meta.get("og:description", "")))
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
            return "skip", ""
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
        for field,definition in {"rules":"text default '[]'", "minutes":"integer default 45","lat":"real","lon":"real","radius":"real default 0","revision":"integer default 0"}.items():
            if field not in columns:
                db.execute(f"alter table sub add column {field} {definition}")
        if "minutes" not in columns:
            db.execute("update sub set minutes=case when url like '%avito.ru/%' then coalesce((select cast(value as integer) from config where key='avito_minutes'),45) else 10 end")
        if 'retry' not in {r[1] for r in db.execute("pragma table_info(item)")}:
            db.execute("alter table item add column retry real default 0")
        db.executescript("""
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


def scan(db, row, key, search_pages, revision=None):
    vehicle=db.execute("select uid,brand,model,gen,rules,lat,lon,radius,revision from sub where id=?",(row[0],)).fetchone()
    if not vehicle or (revision is not None and revision!=vehicle[8]):
        return "Подборка изменилась"
    sid, url = row[0], row[3]
    rules=json.loads(vehicle[4])
    pages=[]
    feed_errors=[]
    for feed in searches(url,rules,site(url)):
        try:
            if feed not in search_pages:
                search_pages[feed]=links(fetch(feed),feed)
            if search_pages[feed]:
                pages.append(search_pages[feed])
            else:
                feed_errors.append("пустая выдача или недоступная разметка")
        except (OSError,ValueError,http.client.HTTPException) as exc:
            feed_errors.append(str(exc)[:100])
            if getattr(exc,"code",None) in (403,429):
                break
    if not pages:
        raise ValueError("; ".join(dict.fromkeys(feed_errors))[:160] or "Нет доступных карточек")
    urls=list(dict.fromkeys(u for group in zip_longest(*pages) for u in group if u))
    count = errors = missing_geo = 0
    for link in urls:
        if db.execute("select 1 from item where sid=? and url=?", (sid, link)).fetchone():
            continue
        time.sleep(3)
        try:
            page=fetch(link)
            title=vehicle_title(page)
            car=select_car(title,rules)
            km=None
            state,card="skip",""
            if car is not None:
                if vehicle[7]:
                    loc=listing_point(page)
                    if loc:
                        km=distance(vehicle[5:7],loc)
                    else:
                        missing_geo+=1
                if not vehicle[7] or (km is not None and km<=vehicle[7]):
                    profile=(vehicle[0],*car) if rules else vehicle[:4]
                    state,card=assess(page,row,db,profile,key)
                    if km is not None and card:
                        card+=f"\nДо точки поиска: {km:.1f} км по прямой."
        except Exception as exc:
            if getattr(exc, "code", None) in (403,429):
                raise
            errors += 1
            if errors >= 4:
                break
            continue
        with db:
            db.execute("insert or ignore into item(sid,url,state,card) select ?,?,?,? where exists(select 1 from sub where id=? and active=1 and revision=?)", (sid,link,state,card,sid,vehicle[8]))
        count += 1
        if count == 15:
            break
    return f"прочитано новых {count}, ошибок выдачи {len(feed_errors)}, ошибок карточек {errors}, без координат {missing_geo}, в выдаче {len(urls)}"


def worker(key):
    db = connect()
    while True:
        now=time.time()
        batch=db.execute("select id,mode,name,url,cap,target,costs,minimum,minutes,revision,failures from sub where active=1 and due<=? order by due",(now,)).fetchall()
        search_pages={}
        for entry in batch:
            row,minutes,revision,old_failures=entry[:8],*entry[8:]
            failures=0
            try:
                status=scan(db,row,key,search_pages,revision)
            except Exception as exc:
                failures=old_failures+1
                status=str(exc)[:160]
            delay=max(minutes*60,min(3600,300*2**min(failures,4)))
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
    start_web(cfg,connect,site,issue,redeem,digest)
    threading.Thread(target=worker,args=(cfg.get("brave_key",""),),daemon=True).start()
    def api(method, **params):
        req=Request(f"https://api.telegram.org/bot{cfg['token']}/{method}", data=urlencode(params).encode())
        with urlopen(req, timeout=25) as resp:
            return json.load(resp)["result"]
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
                        logging.info("Не удалось подтвердить нажатие в Telegram")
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
                pending=db.execute("select item.rowid,card,item.url,sub.uid,state from item join sub on sub.id=sid join member on member.uid=sub.uid where state in ('ok','review') and sent=0 and active=1 and retry<=? order by item.rowid limit 5",(time.time(),)).fetchall()
                for rid,card,url,uid,state in pending:
                    try:
                        send(uid,("Нужна проверка\n" if state=="review" else "Подходит\n")+card+"\n"+url)
                    except (OSError,ValueError) as exc:
                        logging.warning("Ошибка доставки: %s",type(exc).__name__)
                        with db:
                            db.execute("update item set retry=? where rowid=?",(time.time()+300,rid))
                        continue
                    with db:
                        db.execute("update item set sent=1 where rowid=?", (rid,))
        except Exception as exc:
            logging.warning("Telegram: %s",type(exc).__name__)
            time.sleep(15)


if __name__=="__main__":
    if "--setup" in sys.argv:
        if not CONF.exists():
            token=getpass("Токен от BotFather (ввод скрыт): ").strip()
            if not re.fullmatch(r"\d+:[\w-]+",token):
                sys.exit("Некорректный формат токена")
            CONF.write_text(json.dumps({"token":token,"pin":secrets.token_hex(8)}),encoding="utf8")
        print("Отправь своему боту: /start",json.loads(CONF.read_text())["pin"])
    else:
        run(json.loads(CONF.read_text(encoding="utf8")))
