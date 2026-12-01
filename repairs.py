import json
import re
import statistics
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

PARTS = {
    'бампер': r'бампер\w*', 'фара': r'фар(?:а|у|ы|е|ой)?', 'капот': r'капот\w*',
    'крыло': r'крыл(?:о|а|ья|у|е)', 'дверь': r'двер(?:ь|и|ей)', 'радиатор': r'радиатор\w*',
    'сцепление': r'сцеплени\w*', 'стартер': r'стартер\w*', 'генератор': r'генератор\w*',
    'лобовое стекло': r'лобов\w* стекл\w*', 'амортизатор': r'амортизатор\w*',
    'двигатель': r'(?:двигател\w*|мотор\w*)', 'коробка передач': r'(?:коробк\w*(?: передач)?|акпп|мкпп)',
}
QUAL = {'передний':'передн', 'задний':'задн', 'левый':'лев', 'правый':'прав'}
NEED = re.compile(r'из вложений|из минусов|замена|под замен|на замен|требу|нужно|надо|нужен|нужна|заменить|поменять|не работа|неисправ|разбит|сломан|отсутств|тресну|теч[её]т|повреж|стучит|ремонтировать',re.I)
DONE = re.compile(r'не требует|не нуждается|не нужно|не надо|замен[её]н|поменял|заменил|поменян|отремонтирован|уже замен|после замены',re.I)
ROMAN = dict(zip("i ii iii iv v vi vii viii ix x".split(),map(str,range(1,11))))

def norm(text):
    return ' '.join(ROMAN.get(x,x) for x in re.findall(r'[а-яa-z0-9]+',text.lower().replace('ё','е')))

def phrase(text, term):
    return bool(term and (' '+norm(term)+' ') in (' '+norm(text)+' '))

ALIASES={'ford':('форд',),'focus':('фокус',),'mercedes benz':('мерседес бенц','мерседес','mercedes'),'toyota':('тойота',),'camry':('камри',),'volkswagen':('фольксваген',),'polo':('поло',),'kia':('киа',),'rio':('рио',),'hyundai':('хендай','хендэ'),'solaris':('солярис',),'renault':('рено',),'logan':('логан',),'lada':('лада',),'granta':('гранта',),'vesta':('веста',),'skoda':('шкода',),'octavia':('октавия',),'bmw':('бмв',),'opel':('опель',),'astra':('астра',),'nissan':('ниссан',),'qashqai':('кашкай',)}
ALIASES.update({
    'haval': ('хавал', 'хавейл', 'хавэйл'),
    'jolion': ('джолион', 'джулион'),
    'geely': ('джили',),
    'monjaro': ('монжаро', 'монджаро'),
    'coolray': ('кулрей', 'кулрэй'),
    'chery': ('чери',),
    'tiggo': ('тигго',),
    'omoda': ('омода',),
    'rapid': ('рапид',),
    'creta': ('крета',),
    'duster': ('дастер',),
    'tucson': ('туссан', 'тусон'),
})

def cartext(text):
    text=norm(text)
    for base,aliases in ALIASES.items():
        for alias in aliases:
            if not (base.startswith(alias+' ') and re.search(r'\b'+base+r'\b',text)):
                text=re.sub(r'\b'+alias+r'\b',base,text)
    return text

def from_title(title):
    text=cartext(title)
    for brand in ('ford','toyota','volkswagen','kia','hyundai','renault','lada','skoda','opel','nissan','bmw','audi','honda','mazda','mitsubishi','subaru','chevrolet','peugeot','citroen','volvo'):
        m=re.search(r'\b'+brand+r'\s+([a-zа-я0-9-]+)\s+(?:mk\s*)?([1-9]|10)\b',text)
        if m:
            return brand,m[1],m[2]
    return ('','','')

def compatible(text, car):
    text=cartext(text)
    brand,model,gen = map(cartext,car)
    if not all(car) or not all(phrase(text,x) for x in (brand,model)):
        return False
    line = norm(text)
    g = re.escape(norm(gen))
    return bool(re.search(r'\b'+re.escape(norm(model))+r'\s+(?:(?:mk|поколение)\s*)?'+g+r'\b',line) or
                re.search(r'\b'+g+r'\s*(?:поколени\w*|generation)\b',line) or
                (not norm(gen).isdigit() and phrase(text,gen)))

def extract(desc):
    needs, unknown = {}, []
    for clause in re.split(r'[.!?;\n]|,\s*(?=(?:но |нужно|надо|требует|заменил|поменял|заменен|заменён))|\s+но\s+',desc):
        clause = clause.strip()
        if not clause or DONE.search(clause) or not NEED.search(clause):
            continue
        found = False
        for part,pat in PARTS.items():
            for m in re.finditer(r'\b'+pat+r'\b',clause,re.I):
                # Only qualifiers immediately touching this part belong to it.
                adj=r'(?:(?:передн|задн|лев|прав)\w*\s*)'
                left=re.search(r'(?:\b'+adj+r'){1,2}$',clause[:m.start()].lower())
                right=re.match(r'\s+(?:'+adj+r'){1,2}',clause[m.end():].lower())
                nearby=' '.join(v.group() for v in (left,right) if v)
                key=' '.join([part]+[q for q,stem in QUAL.items() if stem in nearby])
                needs[key]=clause[:180]
                found=True
        if not found:
            unknown.append(clause[:160])
    return needs, unknown

def web_quotes(car,part,key):
    from html import unescape
    query='site:baza.drom.ru '+ ' '.join((*car,part))+' по цене'
    req=Request('https://api.search.brave.com/res/v1/web/search?'+urlencode({'q':query,'count':12}),headers={'X-Subscription-Token':key,'Accept':'application/json'})
    with urlopen(req,timeout=7) as r:
        hits=json.load(r).get('web',{}).get('results',[])
    rows={}
    for hit in hits:
        url=hit.get('url','')
        title=unescape(re.sub('<[^>]*>','',hit.get('title','')))
        if urlsplit(url).hostname!='baza.drom.ru' or not re.search(r'-g\d+\.html$',urlsplit(url).path):
            continue
        base=next((p for p in PARTS if part==p or part.startswith(p+' ')),None)
        if not base or not compatible(title,car) or not re.search(r'\b'+PARTS[base]+r'\b',title,re.I):
            continue
        if re.search(r'накладк|креплен|кронштейн|заглушк|ремкомплект|усилитель|рамка|стекло фары|корпус фары|решетка|решётка',title,re.I):
            continue
        if any(q in part.split() and stem not in title.lower() for q,stem in QUAL.items()):
            continue
        match=re.search(r'по цене\s*:?\s*([\d\s\xa0]+)\s*(?:₽|руб)',title,re.I)
        if match:
            val=int(''.join(match[1].split()))
            if val>0:
                rows[url]=val
    return [(v,u) for u,v in rows.items()]

def estimate(db, uid, title, desc, car, key, *, matched=False):
    needs,unknown=extract(desc)
    if not needs and not unknown:
        return 'Явных требований ремонта в доступном тексте не распознано.',0,False
    if not all(car):
        car=from_title(title)
    if not all(car):
        cars=db.execute('select distinct brand,model,gen from quote where uid=?',(uid,)).fetchall()
        matches=[c for c in cars if compatible(title+' '+desc,c)]
        if len(matches)==1:
            car=matches[0]
    car = tuple(map(cartext, car))
    verified = matched or compatible(title+' '+desc,car)
    identity=' '.join(x for x in car if x) or 'не определён'
    lines=['Автомобиль: '+identity+(' · совпадение в тексте' if verified else ' · поколение или модель требуют подтверждения')]
    total=0
    unresolved=bool(unknown)
    for part,evidence in needs.items():
        rows=[]
        label='личный каталог'
        if verified:
            rows=db.execute('select price,source from quote where uid=? and brand=? and model=? and gen=? and part=? and created>?',(uid,*car,part,time.time()-90*86400)).fetchall()
            if not rows and key:
                label='поисковая выдача Дрома'
                cachekey=json.dumps([*car,part],ensure_ascii=False)
                cached=db.execute('select payload from prices where key=? and ts>?',(cachekey,time.time()-86400)).fetchone()
                if cached:
                    rows=json.loads(cached[0])
                else:
                    try:
                        rows=web_quotes(car,part,key)
                        with db:
                            db.execute('insert or replace into prices values(?,?,?)',(cachekey,time.time(),json.dumps(rows)))
                    except (OSError,ValueError,KeyError):
                        label='поиск цены недоступен'
        lines.append(f'• {part.capitalize()} — «{evidence}»')
        if rows:
            vals=[v for v,_ in rows]
            typical=round(statistics.median(vals))
            total+=typical
            if re.search(r"\b(?:две|два|оба|обе|пара|комплект|[2-9]\s*шт)\b",evidence,re.I):
                unresolved=True
                lines.append("  Уточнить количество: расчёт за одну штуку.")
            lines.append(f'  {typical:,} ₽ за 1 шт. · {min(vals):,}–{max(vals):,} ₽ · источников {len(rows)} · {label}')
            lines.append('  '+min(rows,key=lambda r:abs(r[0]-typical))[1])
        else:
            unresolved=True
            lines.append('  Цена требует уточнения · '+label)
    lines += ['• Уточнить работу или деталь: «'+s+'»' for s in unknown]
    lines.append(f'Оценённые детали: {total:,} ₽. Количество, комплектация, артикул и стоимость работ требуют сверки.')
    return '\n'.join(lines),total,unresolved
