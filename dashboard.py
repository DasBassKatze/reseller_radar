import csv
import io
import hashlib
import hmac
import json
import re
import logging
import sqlite3
import threading
import time
from contextlib import closing
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from filters import CATALOG, CITIES, GENERATIONS, PHOTO_CSP, PLATFORMS, POPULAR, criteria, parse_ranges, point
from repairs import PARTS, QUAL, cartext
import parts_catalog

web_log = logging.getLogger("radar.web")
PHOTO_DIR = Path(__file__).with_name("generation_photos")
GENERATION_PHOTOS = json.loads((PHOTO_DIR / "manifest.json").read_text(encoding="utf-8"))
GENERATION_ASSETS = {
    "/generation-photos/" + image + ".webp": PHOTO_DIR / (image + ".webp")
    for models in GENERATION_PHOTOS.values() for photos in models.values() for image in photos.values()
}


def listing_page(db, uid, query, site):
    def value(key):
        return query.get(key, [''])[0].strip()

    def source(url):
        try:
            return site(url)
        except ValueError:
            return ''

    db.row_factory = sqlite3.Row
    db.create_function('listing_source', 1, source, deterministic=True)
    db.create_function('fold_text', 1, str.casefold, deterministic=True)
    conditions = ["sub.uid=?", "item.state='ok'"]
    params = [uid]
    for key, column in (('platform','listing_source(item.url)'), ('status','item.state'), ('sub','sub.id')):
        selected = value(key)
        if selected:
            conditions.append(column+'=?')
            params.append(int(selected) if key=='sub' else selected)
    if term := value('q')[:120]:
        conditions.append("instr(fold_text(coalesce(nullif(item.title,''),item.card)),?)>0")
        params.append(term.casefold())
    where = ' from item join sub on sub.id=item.sid where '+' and '.join(conditions)
    page_size = 24
    count = db.execute('select count(*)'+where, params).fetchone()[0]
    pages = max(1, (count+page_size-1)//page_size)
    page = max(1, min(int(value('page') or 1), pages))
    records = db.execute("""select item.rowid as item_id,item.url,item.state,item.title,item.description,
                                   item.price,item.card,item.checked,item.recheck,item.photos,item.year,sub.name,listing_source(item.url) as platform"""
                         +where+' order by item.rowid desc limit ? offset ?',
                         (*params,page_size,(page-1)*page_size))
    listings = [dict(record) for record in records]
    for listing in listings:
        listing['photos'] = json.loads(listing['photos'] or '[]')
        listing['history'] = [list(row) for row in db.execute(
            'select price,observed from price_history where item_id=? order by observed desc,rowid desc limit 10',
            (listing['item_id'],))]
    return {'listings':listings, 'total':count, 'page':page, 'pages':pages}


PART_COLUMNS = "rowid as id,brand,model,gen,part,price,source,created,description,article,analogs"


def part_vin_key(db, uid, value):
    vin = value.upper()
    if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
        raise ValueError("VIN должен содержать 17 латинских букв и цифр без I, O и Q.")
    secret = bytes.fromhex(db.execute("select value from config where key='parts_vin_secret'").fetchone()[0])
    return hmac.new(secret, f"{uid}:{vin}".encode(), hashlib.sha256).hexdigest()


def part_rows(db, uid, term='', vin=''):
    def code(value):
        return re.sub(r"[^a-z0-9а-яё]", "", value.casefold())
    db.row_factory = sqlite3.Row
    db.create_function("fold_part", 1, str.casefold, deterministic=True)
    db.create_function("part_code", 1, code, deterministic=True)
    sql = f"select {PART_COLUMNS} from quote where uid=?"
    params = [uid]
    if vin:
        sql += " and vin_key=?"
        params.append(part_vin_key(db,uid,vin))
    if term:
        sql += """ and (instr(fold_part(brand||' '||model||' '||gen||' '||part||' '||description),?)>0
                    or (?<>'' and (instr(part_code(article),?)>0
                    or exists(select 1 from json_each(case when json_valid(analogs) then analogs else '[]' end)
                              where instr(part_code(value),?)>0))))"""
        normalized = code(term)
        params.extend([term.casefold(),normalized,normalized,normalized])
    return [dict(row) for row in db.execute(sql+" order by created desc,rowid desc limit 100",params)]


PART_INSERT = """insert into quote(uid,brand,model,gen,part,price,source,created,description,article,analogs,vin_key)
                 values(?,?,?,?,?,?,?,?,?,?,?,?)"""
PART_CONFLICT = " on conflict(uid,brand,model,gen,part,source)"
CSV_COLUMNS = {'brand','model','gen','part','price','source'}
CSV_OPTIONAL = {'qual','vin','description','article','analogs'}


def part_values(db, uid, args, created):
    def field(name, limit=120):
        value = args.get(name, '')
        if not isinstance(value, str) or len(value) > limit or '\x00' in value:
            raise ValueError(f'Некорректное поле {name}.')
        return value.strip()

    car = [cartext(field(name)) for name in ('brand','model','gen')]
    part = field('part')
    qualifiers = field('qual').split()
    if not all(car) or part not in PARTS or any(value not in QUAL for value in qualifiers):
        raise ValueError('Проверь марку, модель, поколение, название детали и расположение.')
    price = ''.join(field('price').split())
    if not re.fullmatch(r'[0-9]{1,13}',price) or not 0 < int(price) <= 10**12:
        raise ValueError('Укажи целую цену от 1 до 1 000 000 000 000 ₽.')
    source = field('source',1500)
    address = urlsplit(source)
    if (address.scheme!='https' or not address.hostname or address.username is not None
            or any(c.isspace() or c=='\\' or ord(c)<32 for c in source)):
        raise ValueError('Укажи HTTPS-ссылку на предложение.')
    part = ' '.join([part]+[key for key in QUAL if key in qualifiers])
    analogs = list(dict.fromkeys(code.strip() for code in re.split(r'[,\n;]+',field('analogs',800)) if code.strip()))
    if len(analogs)>15 or any(len(code)>80 for code in analogs):
        raise ValueError('Укажи до 15 аналогов, по 80 символов каждый.')
    vin = field('vin',17)
    key = part_vin_key(db,uid,vin) if vin else ''
    return (uid,*car,part,int(price),source,created,field('description',1000),field('article',80),
            json.dumps(analogs,ensure_ascii=False),key)


def import_parts(db, uid, payload):
    if not isinstance(payload,str) or not 0 < len(payload.encode('utf-8')) <= 131072:
        raise ValueError('Выбери CSV в UTF-8 размером до 128 КБ.')
    stream = io.StringIO(payload.lstrip('\ufeff'),newline='')
    delimiter = ';' if ';' in stream.readline() else ','
    stream.seek(0)
    reader = csv.reader(stream,delimiter=delimiter,strict=True)
    parsed = []
    created = time.time()
    try:
        headers = [field.strip().lower() for field in next(reader,[])]
        if (len(set(headers)) != len(headers) or not CSV_COLUMNS <= set(headers)
                or set(headers) - (CSV_COLUMNS | CSV_OPTIONAL)):
            raise ValueError('Проверь заголовок CSV по шаблону и убери повторяющиеся или неизвестные столбцы.')
        for row in reader:
            if not row or not any(cell.strip() for cell in row):
                continue
            if len(parsed) >= 500:
                raise ValueError('В одном файле может быть до 500 записей.')
            if len(row) != len(headers):
                raise ValueError(f'Строка {reader.line_num}: число столбцов не совпадает с заголовком.')
            try:
                parsed.append(part_values(db,uid,dict(zip(headers,row)),created))
            except ValueError as exc:
                raise ValueError(f'Строка {reader.line_num}: {exc}') from None
    except csv.Error:
        raise ValueError(f'Строка {reader.line_num}: нарушен формат CSV.') from None
    if not parsed:
        raise ValueError('В CSV нет записей.')
    added = db.executemany(PART_INSERT+PART_CONFLICT+" do nothing",parsed).rowcount
    return {'added':added,'duplicates':len(parsed)-added}


def start_web(cfg,connect,site,issue,redeem,digest):
    public=cfg.get('web_url','http://127.0.0.1:8787').rstrip('/')
    origin=urlsplit(public)
    if origin.scheme not in ('https','http') or not origin.netloc or origin.path:
        raise ValueError('web_url должен содержать адрес кабинета без пути')
    if origin.scheme=="http" and origin.hostname not in ("localhost","127.0.0.1","::1"):
        raise ValueError("Для удалённого кабинета укажите HTTPS-адрес обратного прокси.")
    allowed={origin.netloc.lower()}
    attempts={}
    guard=threading.Lock()
    catalog_slots = threading.BoundedSemaphore(2)
    catalog_requests = []
    class Server(ThreadingHTTPServer):
        slots=threading.BoundedSemaphore(24)
        def process_request(self,request,address):
            if not self.slots.acquire(blocking=False):
                web_log.warning("Лимит одновременных веб-запросов")
                self.shutdown_request(request)
                return
            request.settimeout(12)
            super().process_request(request,address)
        def process_request_thread(self,request,address):
            try:
                super().process_request_thread(request,address)
            finally:
                self.slots.release()

        def handle_error(self,request,address):
            web_log.debug("HTTP-соединение закрыто с ошибкой")

    class Handler(BaseHTTPRequestHandler):
        def handle_one_request(self):
            self.started = time.monotonic()
            super().handle_one_request()

        def log_request(self,code='-',size='-'):
            route = getattr(self,'path','').partition('?')[0]
            supported = {'/','/data','/listings','/radar.js','/radar.css','/garage.webp','/login','/logout',
                         '/sub','/recheck','/toggle','/parts-search','/catalog-search','/parts-import','/quote','/delquote','/invite','/revoke'}
            method = self.command if self.command in ('GET','POST') else 'other'
            level = logging.WARNING if isinstance(code,int) and code >= 500 else logging.DEBUG
            web_log.log(level,"HTTP method=%s route=%s status=%s elapsed_ms=%d",
                        method,route if route in supported else 'other',code,(time.monotonic()-self.started)*1000)

        def log_message(self,*args):
            pass

        def respond(self,status,data,cookie=None,mime=None):
            is_html=isinstance(data,bytes)
            body=data if is_html else json.dumps(data,ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type',mime if mime=='image/webp' else (mime or ('text/html' if is_html else 'application/json'))+'; charset=utf-8')
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('Content-Security-Policy',f"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' {PHOTO_CSP}; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            if origin.scheme=='https':
                self.send_header('Strict-Transport-Security','max-age=31536000')
            if cookie is not None:
                self.send_header('Set-Cookie','radar='+cookie+'; Path=/; HttpOnly; SameSite=Strict; Max-Age='+('604800' if cookie else '0')+('; Secure' if origin.scheme=='https' else ''))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.dispatch(False)

        def do_POST(self):
            self.dispatch(True)

        def dispatch(self,post):
            if self.headers.get('Host','').lower() not in allowed:
                return self.respond(403,{'error':'Недопустимый адрес кабинета'})
            if self.path=='/' and not post:
                return self.respond(200,Path(__file__).with_name('dashboard.html').read_bytes())
            assets={'/generation-photo-credits':'text/plain','/garage.webp':'image/webp','/radar.js':'application/javascript','/radar.css':'text/css'}
            if not post and self.path in assets:
                asset = PHOTO_DIR / 'ATTRIBUTION.md' if self.path=='/generation-photo-credits' else Path(__file__).with_name(self.path[1:])
                return self.respond(200,asset.read_bytes(),mime=assets[self.path])
            if not post and self.path in GENERATION_ASSETS:
                return self.respond(200, GENERATION_ASSETS[self.path].read_bytes(), mime='image/webp')
            try:
                args={}
                if post:
                    if self.headers.get('Origin')!=public or self.headers.get('Content-Type','').split(';')[0]!='application/json':
                        return self.respond(403,{'error':'Недопустимый запрос'})
                    size=int(self.headers.get('Content-Length',0))
                    max_size = 262144 if self.path=='/parts-import' else 16384
                    if not 0<size<=max_size:
                        raise ValueError('Недопустимый размер запроса')
                    args=json.loads(self.rfile.read(size))
                    if not isinstance(args,dict):
                        raise ValueError('Ожидался объект')
                cookie=SimpleCookie(self.headers.get('Cookie','')).get('radar')
                token=digest(cookie.value if cookie else '')
                with closing(connect()) as db, db:
                    if self.path=='/login' and post:
                        with guard:
                            now=time.monotonic()
                            ip=self.client_address[0]
                            if len(attempts)>=2048:
                                for k in list(attempts):
                                    if attempts[k][0]<=now:
                                        del attempts[k]
                            expiry,count=attempts.get(ip,(0,0))
                            if expiry<=now:
                                expiry,count=now+60,0
                            if count>=12 or (ip not in attempts and len(attempts)>=2048):
                                return self.respond(429,{'error':'Повторите вход через минуту'})
                            attempts[ip]=(expiry,count+1)
                        row=redeem(db,'login',str(args.get('code','')).strip())
                        if not row:
                            return self.respond(401,{'error':'Код истёк или уже использован. Отправь /web боту.'})
                        session=issue(db,'session',row[0],604800)
                        db.commit()
                        return self.respond(200,{},session)
                    row=db.execute("select member.uid from ticket join member using(uid) where digest=? and kind='session' and expires>?",(token,time.time())).fetchone()
                    if not row:
                        return self.respond(401,{'error':'Требуется вход'})
                    uid=row[0]
                    admin=bool(db.execute("select 1 from config where key='owner' and value=?",(uid,)).fetchone())
                    if not post and urlsplit(self.path).path=='/listings':
                        query = parse_qs(urlsplit(self.path).query, max_num_fields=12)
                        result = listing_page(db, uid, query, site)
                        return self.respond(200, result)
                    if not post and self.path=='/data':
                        db.row_factory=sqlite3.Row
                        def rows(sql):
                            return [dict(r) for r in db.execute(sql,(uid,))]
                        reports=rows("""select item.rowid as item_id,item.url,card,state,sub.name,sub.mode,price,vin
                            from item join sub on sid=id where uid=? and state='ok'
                            order by checked desc,item.rowid desc limit 100""")
                        for report in reports:
                            report['history']=[list(row) for row in db.execute(
                                'select price,observed from price_history where item_id=? order by observed desc,rowid desc limit 10',
                                (report.pop('item_id'),))]
                            vin=report.pop('vin')
                            report['vehicle']=digest(uid+':'+vin) if vin else ''
                        return self.respond(200,dict(uid=uid,admin=admin,catalog=CATALOG,popular=POPULAR,cities=CITIES,generations=GENERATIONS,generation_photos=GENERATION_PHOTOS,platforms=PLATFORMS,parts=list(PARTS),qual=list(QUAL),
                            laximo=all(parts_catalog.saved_credentials(db)),
                            subs=rows('select * from sub where uid=? order by id desc'),
                            items=reports,
                            quotes=part_rows(db,uid),
                            members=[r[0] for r in db.execute('select uid from member')] if admin else []))
                    if not post:
                        return self.respond(404,{})
                    def val(k,limit=120):
                        v=str(args.get(k,'')).strip()
                        if len(v)>limit:
                            raise ValueError('Слишком длинное значение')
                        return v
                    def number(k):
                        n=int(val(k) or 0)
                        if not 0<=n<=10**12:
                            raise ValueError('Проверьте сумму')
                        return n
                    if self.path=='/logout':
                        db.execute('delete from ticket where digest=?',(token,))
                        db.commit()
                        return self.respond(200,{},'')
                    if self.path=='/sub':
                        name, mode = val('name'), val('mode')
                        requested = args.get('sources')
                        if 'sources' not in args:
                            legacy_url = val('url', 2048)
                            requested = {val('platform') or site(legacy_url): legacy_url}
                        if not isinstance(requested, dict) or not requested:
                            return self.respond(400, {'error': 'Выбери хотя бы одну площадку'})
                        sources = {}
                        for platform, link in requested.items():
                            if platform not in PLATFORMS or not isinstance(link, str) or len(link) > 2048:
                                return self.respond(400, {'error': 'Проверь площадку и длину ссылки'})
                            url = link.strip() or PLATFORMS[platform][1]
                            try:
                                matches = site(url) == platform
                            except ValueError:
                                matches = False
                            if not matches:
                                return self.respond(400, {'error': f'Укажи HTTPS-ссылку на {PLATFORMS[platform][0]}'})
                            sources[platform] = url
                        primary_url = next(iter(sources.values()))
                        minutes=int(args.get('minutes',45))
                        if not 10<=minutes<=1440 or str(minutes)!=str(args.get('minutes',45)):
                            raise ValueError('Интервал от 10 до 1440 минут')
                        rules=json.dumps(criteria(args.get('rules',[])),ensure_ascii=False)
                        radius=float(args.get('radius') or 0)
                        if not 0<=radius<=20040:
                            raise ValueError('Недопустимый радиус')
                        lat,lon=point(args.get('lat'),args.get('lon')) if radius else (None,None)
                        try:
                            ranges = parse_ranges(args['ranges']) if 'ranges' in args else None
                        except ValueError as exc:
                            return self.respond(400, {'error': str(exc)})
                        if ranges is None:
                            sums = [number(k) for k in ('cap','target','costs','minimum')]
                        else:
                            buy = ranges.get('buy', (None, None))
                            sale = ranges.get('sale', (None, None))
                            costs = ranges.get('cost', (None, None))
                            profit = ranges.get('profit', (None, None))
                            sums = [buy[1] or 0, sale[0] or sale[1] or 0, costs[0] if costs[0] is not None else costs[1] or 0, profit[0] or 0]
                        car=[cartext(val(k)) for k in ('brand','model','gen')]
                        if not name or mode not in ('интерес','перепродажа') or (mode=='перепродажа' and not sums[1]) or (ranges is not None and 'profit' in ranges and not sums[1]) or (any(car) and not all(car)):
                            raise ValueError('Проверьте название, цену продажи и комплект полей автомобиля')
                        params=(name,mode,primary_url,*sums,*car,minutes,rules,lat,lon,radius,json.dumps(sources,ensure_ascii=False),None if ranges is None else json.dumps(ranges))
                        if val('id'):
                            updated=db.execute('update sub set name=?,mode=?,url=?,cap=?,target=?,costs=?,minimum=?,brand=?,model=?,gen=?,minutes=?,rules=?,lat=?,lon=?,radius=?,source_urls=?,ranges=?,revision=revision+1,due=0 where id=? and uid=?',(*params,number('id'),uid))
                            if not updated.rowcount:
                                return self.respond(404,{'error':'Подборка не найдена'})
                        else:
                            db.execute('insert into sub(name,mode,url,cap,target,costs,minimum,brand,model,gen,minutes,rules,lat,lon,radius,source_urls,ranges,uid) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(*params,uid))
                    elif self.path=='/recheck':
                        item_id = number('item_id')
                        row = db.execute("""select sub.id,sub.active,item.url,sub.url,sub.source_urls from item
                                            join sub on sub.id=item.sid where item.rowid=? and sub.uid=?""",(item_id,uid)).fetchone()
                        if not row:
                            return self.respond(404,{'error':'Объявление не найдено'})
                        sid, active, item_url, primary_url, sources = row
                        selected = json.loads(sources) or {site(primary_url): primary_url}
                        if not active or site(item_url) not in selected:
                            return self.respond(400,{'error':'Включи подборку и площадку для повторной проверки.'})
                        db.execute('update item set recheck=1 where rowid=?',(item_id,))
                        db.execute('update sub set due=0,revision=revision+1 where id=?',(sid,))
                    elif self.path=='/toggle':
                        db.execute('update sub set active=1-active,due=0,revision=revision+1 where uid=? and id=?',(uid,number('id')))
                    elif self.path=='/parts-search':
                        try:
                            result = part_rows(db,uid,val('q'),val('vin',17))
                        except ValueError as exc:
                            return self.respond(400,{'error':str(exc)})
                        return self.respond(200,{'quotes':result})
                    elif self.path=='/catalog-search':
                        try:
                            query, vin = parts_catalog.fields(args)
                        except ValueError as exc:
                            return self.respond(400, {'error': str(exc)})
                        credentials = parts_catalog.saved_credentials(db)
                        if not all(credentials):
                            return self.respond(503, {'error': 'Доступ к Laximo ещё не настроен.'})
                        with guard:
                            now = time.monotonic()
                            catalog_requests[:] = [(ts, owner) for ts, owner in catalog_requests if ts > now - 60]
                            if (len(catalog_requests) >= 12 or sum(owner == uid for _, owner in catalog_requests) >= 6
                                    or not catalog_slots.acquire(blocking=False)):
                                return self.respond(429, {'error': 'Повторите поиск в каталоге чуть позже.'})
                            catalog_requests.append((now, uid))
                        try:
                            result = parts_catalog.search(credentials, query, vin)
                        except parts_catalog.CatalogError as exc:
                            return self.respond(502, {'error': str(exc)})
                        finally:
                            catalog_slots.release()
                        return self.respond(200, result)
                    elif self.path=='/parts-import':
                        try:
                            result = import_parts(db,uid,args.get('csv'))
                        except ValueError as exc:
                            return self.respond(400,{'error':str(exc)})
                        db.commit()
                        return self.respond(200,result)
                    elif self.path=='/quote':
                        try:
                            # Older clients may send a numeric price instead of a string.
                            if type(args.get('price')) is int:
                                args['price'] = str(args['price'])
                            values = part_values(db,uid,args,time.time())
                        except ValueError as exc:
                            return self.respond(400,{'error':str(exc)})
                        db.execute(PART_INSERT+PART_CONFLICT+""" do update set
                                  price=excluded.price,created=excluded.created,description=excluded.description,
                                  article=excluded.article,analogs=excluded.analogs,
                                  vin_key=coalesce(nullif(excluded.vin_key,''),quote.vin_key)""",values)
                    elif self.path=='/delquote':
                        db.execute('delete from quote where rowid=? and uid=?',(number('id'),uid))
                    elif self.path=='/invite' and admin:
                        code=issue(db,'invite',uid,86400)
                        db.commit()
                        return self.respond(200,{'invite':'/start '+code})
                    elif self.path=='/revoke' and admin and val('member')!=uid:
                        who=val('member')
                        db.execute('delete from member where uid=?',(who,))
                        db.execute('delete from ticket where uid=?',(who,))
                        db.execute('update sub set active=0 where uid=?',(who,))
                    else:
                        return self.respond(404,{})
                    db.commit()
                    return self.respond(200,{})
            except (ValueError,TypeError,OverflowError):
                self.respond(400,{'error':'Проверьте заполненные поля, суммы и адрес ссылки'})
            except sqlite3.Error as exc:
                web_log.error("Ошибка SQLite type=%s code=%s",type(exc).__name__,getattr(exc,"sqlite_errorcode",None))
                self.respond(503,{'error':'База временно занята'})
    server=Server((cfg.get('web_host','127.0.0.1'),int(cfg.get('web_port',8787))),Handler)
    web_log.info("Веб-кабинет запущен port=%s",server.server_port)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server
