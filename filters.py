"""Subscription search criteria and local vehicle catalog."""
import gzip
import json
import re
import math
from pathlib import Path
from repairs import cartext, compatible, phrase

PLATFORMS = {
    'avito.ru': ('Авито', 'https://www.avito.ru/rossiya/avtomobili'),
    'drom.ru': ('Дром', 'https://auto.drom.ru/'),
    'auto.ru': ('Авто.ру', 'https://auto.ru/cars/used/'),
    'farpost.ru': ('FarPost', 'https://www.farpost.ru/auto/sale/'),
    'youla.ru': ('Юла', 'https://youla.ru/all/auto'),
}
# Country is the historical origin of the marque. Trim and restyling are not generations.
CATALOG = {
    'Германия': {
        'Mercedes-Benz': {'C-Класс':'W202 W203 W204 W205 W206','E-Класс':'W210 W211 W212 W213 W214','S-Класс':'W220 W221 W222 W223','GLE':'W166 V167'},
        'BMW': {'3 серия':'E36 E46 E90 F30 G20','5 серия':'E39 E60 F10 G30 G60','X3':'E83 F25 G01 G45','X5':'E53 E70 F15 G05'},
        'Volkswagen':{'Golf':'IV V VI VII VIII','Passat':'B5 B6 B7 B8 B9','Tiguan':'I II III','Polo':'IV V VI'},
        'Audi':{'A4':'B5 B6 B7 B8 B9','A6':'C5 C6 C7 C8','Q5':'I II III'},'Opel':{'Astra':'G H J K L','Vectra':'A B C'}},
    'Япония': {'Toyota':{'Camry':'XV30 XV40 XV50 XV70 XV80','Corolla':'E120 E150 E170 E210','RAV4':'XA20 XA30 XA40 XA50'},'Nissan':{'Qashqai':'J10 J11 J12','X-Trail':'T30 T31 T32 T33'},'Mazda':{'3':'BK BL BM BP','6':'GG GH GJ'},'Honda':{'Civic':'VII VIII IX X XI','CR-V':'I II III IV V VI'},'Mitsubishi':{'Lancer':'IX X','Outlander':'I II III IV'},'Subaru':{'Forester':'SF SG SH SJ SK'},'Suzuki':{'Grand Vitara':'I II'},'Lexus':{'RX':'I II III IV V'}},
    'США': {'Ford':{'Focus':'I II III IV','Mondeo':'I II III IV V','Kuga':'I II III','Explorer':'III IV V VI'},'Chevrolet':{'Cruze':'I II','Tahoe':'II III IV V'},'Jeep':{'Grand Cherokee':'ZJ WJ WK WK2 WL'},'Tesla':{'Model 3':'','Model Y':''},'Dodge':{'Journey':''}},
    'Южная Корея': {'Kia':{'Rio':'I II III IV','Sportage':'I II III IV V','Ceed':'I II III'},'Hyundai':{'Solaris':'I II','Tucson':'I II III IV','Sonata':'V VI VII VIII'},'Genesis':{'G80':'I II'}},
    'Россия': {'LADA':{'Granta':'I','Vesta':'I','Kalina':'I II','Priora':'I','Niva Legend':''},'УАЗ':{'Патриот':'','Хантер':''},'ГАЗ':{'Волга':''}},
    'Франция': {'Renault':{'Logan':'I II III','Duster':'I II','Megane':'I II III IV'},'Peugeot':{'308':'I II III','408':''},'Citroen':{'C4':'I II III'}},
    'Чехия': {'Skoda':{'Octavia':'I II III IV','Superb':'I II III IV','Rapid':'I II'}},
    'Китай': {'Chery':{'Tiggo 7 Pro':'','Tiggo 8':''},'Geely':{'Coolray':'','Atlas':''},'Haval':{'Jolion':'','F7':'I II'},'Changan':{'CS55 Plus':''},'BYD':{'Song Plus':''},'Exeed':{'TXL':''}},
    'Швеция': {'Volvo':{'XC90':'I II','XC60':'I II','S60':'I II III'},'Saab':{'9-3':'I II'}},
    'Великобритания': {'Land Rover':{'Discovery':'I II III IV V','Range Rover':'I II III IV V'},'Jaguar':{'XF':'I II'},'MINI':{'Hatch':'R50 R56 F56'}},
    'Италия': {'Fiat':{'Panda':'I II III'},'Alfa Romeo':{'Giulia':''}},
    'Испания': {'SEAT':{'Leon':'I II III IV'}},
}
POPULAR = []
for country, brand, popular, models in json.loads(Path(__file__).with_name('car_catalog.json').read_text(encoding='utf-8')):
    if popular:
        POPULAR.append(brand)
    existing = CATALOG.setdefault(country, {}).setdefault(brand, {})
    for model in models:
        existing.setdefault(model, '')
def load_catalog(name):
    with gzip.open(Path(__file__).with_name(name), 'rt', encoding='utf-8') as source:
        return json.load(source)


CITIES = load_catalog('city_catalog.json.gz')
GENERATIONS = load_catalog('vehicle_generations.json.gz')


def criteria(value):
    if not isinstance(value,list) or len(value)>40:
        raise ValueError('Не более 40 условий')
    result=[]
    for rule in value:
        if not isinstance(rule,list) or len(rule)!=4 or any(not isinstance(v,str) or len(v)>64 for v in rule):
            raise ValueError('Неверное условие')
        country,brand,model,gen=[v.strip() for v in rule]
        if (country and country not in CATALOG) or not (country or brand) or (model and not brand) or (gen and not model):
            raise ValueError('Проверьте марку и модель')
        if country and brand and brand not in CATALOG[country]:
            raise ValueError('Марка не соответствует стране')
        if gen.startswith('@') and not any(entry[0] == gen for entry in GENERATIONS.get(brand, {}).get(model, [])):
            raise ValueError('Поколение не соответствует модели')
        row=[country,brand,model,gen]
        if row not in result:
            result.append(row)
    return result

def catalogue_generation(text, make, model):
    entries = GENERATIONS.get(make, {}).get(model, [])
    years = {int(value) for value in re.findall(r'(?<!\d)(?:18[89]\d|19\d{2}|20[0-3]\d)(?!\d)', text)}
    has_year = len(years) == 1
    if has_year:
        year = next(iter(years))
        entries = [entry for entry in entries if entry[2] <= year and (not entry[3] or year <= entry[3])]
    explicit = [entry for entry in entries if entry[4] and compatible(text, (make, model, entry[4]))]
    if explicit:
        longest = max(len(entry[4]) for entry in explicit)
        entries = [entry for entry in explicit if len(entry[4]) == longest]
    elif not has_year:
        return None
    return entries[0] if len(entries) == 1 else None


def select_car(title, rules):
    if not rules:
        return ('','','')
    text=cartext(title)
    for country,brand,model,gen in sorted(rules,key=lambda r:sum(bool(s) for s in r),reverse=True):
        for make in ([brand] if brand else CATALOG[country]):
            if not phrase(text,cartext(make)):
                continue
            if model and not phrase(text,cartext(model)):
                continue
            if gen.startswith('@'):
                entry = catalogue_generation(text, make, model)
                if entry and gen == entry[0]:
                    return make, model, entry[4]
                continue
            if gen and not compatible(text,(make,model,gen)):
                continue
            return make,model,gen
    return None

def point(lat,lon):
    if lat is None or lon is None or lat=='' or lon=='':
        raise ValueError('Нужны широта и долгота')
    a,b=float(lat),float(lon)
    if not (-90<=a<=90 and -180<=b<=180):
        raise ValueError('Координаты вне диапазона')
    return a,b

def distance(a,b):
    lat1,lon1,lat2,lon2=map(math.radians,(*a,*b))
    v=math.sin((lat2-lat1)/2)**2+math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 12742*math.asin(math.sqrt(min(1,max(v,0))))

def listing_entities(page):
    for chunk in page.fields.get('jsonld', []):
        try:
            root = json.loads(chunk)
        except (ValueError, RecursionError):
            continue
        stack = list(root) if isinstance(root, list) else [root]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                yield node
                for field in ('@graph', 'mainEntity', 'offers', 'itemOffered', 'geo',
                              'availableAtOrFrom', 'address', 'location', 'contentLocation'):
                    child = node.get(field)
                    if isinstance(child, list):
                        stack.extend(child)
                    elif isinstance(child, dict):
                        stack.append(child)


def listing_point(page):
    candidates=[(page.meta.get(a),page.meta.get(b)) for a,b in [('latitude','longitude'),('place:location:latitude','place:location:longitude')]]
    for node in listing_entities(page):
        if 'latitude' in node and 'longitude' in node:
            candidates.append((node['latitude'],node['longitude']))
    for pair in candidates:
        try:
            return point(*pair)
        except (TypeError,ValueError):
            continue
    return None

def locality_key(value):
    return value.casefold().replace('ё','е').strip()


CITY_CENTERS = {}
for label, coordinates in CITIES.items():
    city, _, region = label.partition(' · ')
    CITY_CENTERS.setdefault(locality_key(city), []).append((locality_key(region), coordinates))


def listing_city_point(page):
    localities = [(page.field('city'), ''), (page.meta.get('addresslocality',''), page.meta.get('addressregion',''))]
    localities.extend((node.get('addressLocality'), node.get('addressRegion')) for node in listing_entities(page))
    for city, region in localities:
        if not isinstance(city, str) or not city.strip():
            continue
        city = re.sub(r'^город\s*:\s*|^г\.\s*', '', city, flags=re.I)
        candidates = CITY_CENTERS.get(locality_key(city), [])
        if len(candidates) == 1:
            return candidates[0][1]
        if isinstance(region, str) and region.strip():
            exact = [point for name, point in candidates if name == locality_key(region)]
            if len(exact) == 1:
                return exact[0]
    return None


def searches(url, rules, platform):
    """A saved regional URL takes priority over generated platform feeds."""
    from urllib.parse import urlencode
    from re import fullmatch
    if url!=PLATFORMS[platform][1] or not rules:
        return [url]
    feeds=[]
    for _,brand,model,_ in rules:
        feed=url
        if brand and platform=='avito.ru':
            feed=url+'?'+urlencode({'q':(brand+' '+model).strip(),'s':104})
        elif brand and platform in ('drom.ru', 'auto.ru') and fullmatch('[a-zA-Z0-9]+',brand):
            prefix=brand.lower()+'/'
            if model and fullmatch('[a-zA-Z0-9]+',model):
                prefix+=model.lower()+'/'
            feed=('https://auto.drom.ru/'+prefix if platform=='drom.ru' else 'https://auto.ru/cars/'+prefix+'used/')
        if feed not in feeds:
            feeds.append(feed)
    return feeds


def vehicle_title(page):
    parts=[page.field('title') or page.meta.get('og:title','')]
    for key in ('brand','model','vehiclegeneration','generation','vehiclemodeldate','productiondate'):
        val=page.meta.get(key)
        if val:
            parts.append(val)
    for item in listing_entities(page):
        if item.get('@type') in ('Car','Vehicle','Product'):
            for key in ('name','model','vehicleModelDate','productionDate'):
                val = item.get(key)
                if isinstance(val, (str,int)):
                    parts.append(str(val))
    if page.meta.get('model') and page.meta.get('vehiclegeneration'):
        parts.append(page.meta['model']+' '+page.meta['vehiclegeneration'])
    return ' '.join(parts)
