import json
import sqlite3
import unittest
from unittest.mock import patch

from filters import criteria, distance, listing_point, point, select_car
import radar


class RadarFiltersTest(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        radar.initialize(self.db)
        self.addCleanup(self.db.close)

    def test_country_or_generation(self):
        rules=criteria([['Япония','','',''],['США','Ford','Focus','III']])
        self.assertIsNotNone(select_car('Toyota Camry',rules))
        self.assertIsNotNone(select_car('Форд Фокус 3',rules))
        self.assertIsNone(select_car('Ford Focus II',rules))
        self.assertIsNone(select_car('Ford Focus, 2013',rules))
        with self.assertRaises(ValueError):
            criteria([['Германия','Ford','','']])

    def test_geography(self):
        page=radar.Page()
        page.feed('<script type="application/ld+json">{"offers":{"availableAtOrFrom":{"geo":{"@type":"GeoCoordinates","latitude":55.75,"longitude":37.61}}}}</script>')
        self.assertEqual(listing_point(page),(55.75,37.61))
        self.assertAlmostEqual(distance((0,0),(0,1)),111.195,places=2)
        with self.assertRaises(ValueError):
            point('nan',30)

    def test_scan_enforces_filters_before_delivery(self):
        search='https://www.avito.ru/rossiya/avtomobili'
        rules=criteria([['США','Ford','Focus','III']])
        self.db.execute('insert into sub(id,uid,name,url,mode,rules,lat,lon,radius) values(1,?,?,?,?,?,?,?,?)',
                        ('1','Ford',search,'интерес',json.dumps(rules),55.75,37.61,10))
        row=(1,'интерес','Ford',search,0,0,0,0)
        def fake(url):
            page=radar.Page()
            if '?' in url:
                page.links=[search+'/car_'+str(i) for i in range(4)]
                return page
            i=int(url[-1])
            page.feed('<h1>Ford Focus '+('II' if i==3 else 'III')+'</h1><meta itemprop="price" content="600000"><div itemprop="description">Автомобиль в хорошем состоянии.</div>')
            if i!=2:
                page.meta.update(latitude=55.75 if i!=1 else 59,longitude=37.61)
            return page
        with patch.object(radar,'fetch',fake),patch.object(radar.time,'sleep'):
            status=radar.scan(self.db,row,'',{})
        self.assertIn('без координат 1',status)
        self.assertEqual(self.db.execute('select state from item order by url').fetchall(),[('ok',),('skip',),('incomplete',),('skip',)])

    def test_price_drop_revisits_previously_rejected_listing(self):
        feed='https://www.avito.ru/rossiya/avtomobili'
        listing=feed+'/ford_123'
        self.db.execute("insert into sub(id,uid,url) values(1,'1',?)",(feed,))
        row=(1,'перепродажа','Ford',feed,0,800000,30000,50000)
        price=750000
        def fetch(url):
            page=radar.Page()
            if url==feed:
                page.links=[listing]
            else:
                page.feed(f'<h1>Ford Focus</h1><meta itemprop="price" content="{price}">'
                          '<div itemprop="description">В хорошем состоянии</div>'
                          '<script type="application/ld+json">{"vehicleIdentificationNumber":"WF0KXXGCBKHM12345"}</script>')
            return page
        with patch.object(radar,'fetch',fetch),patch.object(radar.time,'sleep'):
            radar.scan(self.db,row,'',{})
            item_id,state,vin=self.db.execute('select rowid,state,vin from item').fetchone()
            self.assertEqual((state,vin),('skip','WF0KXXGCBKHM12345'))
            price=700000
            radar.scan(self.db,row,'',{})
            self.assertEqual(self.db.execute('select state,sent,price_notice from item').fetchone(),('ok',0,750000))
            self.db.execute('update item set sent=1,price_notice=0')
            radar.scan(self.db,row,'',{})
            self.assertEqual(self.db.execute('select sent from item').fetchone(),(1,))
            self.assertEqual(self.db.execute('select price from price_history where item_id=? order by rowid',(item_id,)).fetchall(),[(750000,),(700000,)])

    def test_youla_state_matches_card_id_and_reads_price(self):
        url='https://youla.ru/moskva/auto/ford-focus-6b0019f60aa1ed23080e9494'
        state={'entities':{'products':[{'id':'unrelated','name':'Другая карточка','price':200},
                                     {'id':url[-24:],'url':url,'name':'Ford Focus','price':65000000,
                                      'description':'Описание продавца'}]}}
        page=radar.Page(url)
        page.feed('<script>window.__YOULA_STATE__ = '+json.dumps(state)+'</script>')
        self.assertEqual(radar.links(page,url),[url])
        self.assertEqual(radar.listing_price(page),650000)
        self.assertEqual(page.field('description'),'Описание продавца')

    def test_farpost_document_marker(self):
        url='https://www.farpost.ru/dalnegorsk/auto/sale/prodazha-avtomobilja-139514596.html'
        page=radar.Page(url)
        page.feed('<h1>Honda Stream</h1><span data-bulletin-price="390000"></span>'
                  '<span data-field="hasDocuments">Без ПТС</span><p data-field="text">Описание</p>')
        self.assertEqual(radar.listing_price(page),390000)
        row=(1,'интерес','Honda',url,0,0,0,0)
        self.assertEqual(radar.assess(page,row,self.db,('1','','',''),'')[0],'risk')

    def test_generation_cards_filter_by_year_or_explicit_series(self):
        rules=criteria([['','Ford','Explorer','@2010-2015'],['','Ford','Explorer','@2005-2010']])
        self.assertEqual(select_car('Ford Explorer, 2012',rules),('Ford','Explorer','V'))
        self.assertEqual(select_car('Ford Explorer IV, 2010',rules),('Ford','Explorer','IV'))
        self.assertIsNone(select_car('Ford Explorer, 2010',rules))
        self.assertIsNone(select_car('Ford Explorer V Рестайлинг, 2016',rules))
        with self.assertRaises(ValueError):
            criteria([['','Ford','Explorer','@1990-1995']])

    def test_multiple_sources_keep_scanning_after_one_site_fails(self):
        avito='https://www.avito.ru/rossiya/avtomobili'
        drom='https://auto.drom.ru/'
        farpost='https://www.farpost.ru/auto/sale/'
        sources={'avito.ru':avito, 'drom.ru':drom, 'farpost.ru':farpost}
        self.db.execute("insert into sub(id,uid,url,source_urls) values(1,'1',?,?)",
                        (avito,json.dumps(sources)))
        row=(1,'интерес','Ford',avito,0,0,0,0)
        cards={'https://auto.drom.ru/ford/focus/1234567.html',
               'https://www.farpost.ru/vladivostok/auto/sale/ford-focus-1234567.html'}

        def fetch(url):
            if url == avito:
                raise radar.HTTPError(url,429,'Too many requests',None,None)
            page=radar.Page()
            if url in cards:
                page.feed('<h1>Ford Focus</h1><meta itemprop="price" content="600000">'
                          '<div itemprop="description">Хорошее состояние</div>')
            else:
                page.links=[link for link in cards if radar.site(link)==radar.site(url)]
            return page

        with patch.object(radar,'fetch',fetch),patch.object(radar.time,'sleep'):
            status=radar.scan(self.db,row,'',{})
        self.assertIn('Авито',status)
        self.assertIn('429',status)
        self.assertEqual({url for url, in self.db.execute("select url from item where state='ok'")},cards)

    def test_439_pauses_platform_across_subscriptions_and_honors_retry_after(self):
        avito = 'https://www.avito.ru/rossiya/avtomobili'
        listing = 'https://www.avito.ru/rossiya/avtomobili/ford_123'
        self.db.executemany("insert into sub(id,uid,url) values(?,'1',?)", [(1,avito),(2,avito)])
        row_a = (1,'интерес','Ford',avito,0,0,0,0)
        row_b = (2,'интерес','Ford',avito,0,0,0,0)
        cooldowns = {}

        def fetch(url):
            if url == listing:
                raise radar.HTTPError(url,439,'HTTP 439',{'Retry-After':'3600'},None)
            page = radar.Page()
            page.links = [listing]
            return page

        with patch.object(radar,'fetch',side_effect=fetch) as mocked_fetch, patch.object(radar.time,'sleep'), patch.object(radar.time,'time',return_value=1000):
            with self.assertRaisesRegex(ValueError,'Авито — HTTP 439'):
                radar.scan(self.db,row_a,'',{},cooldowns=cooldowns)
            self.assertEqual(cooldowns['avito.ru'],(4600,439))
            with self.assertRaisesRegex(ValueError,'HTTP 439. Пауза'):
                radar.scan(self.db,row_b,'',{},cooldowns=cooldowns)
            self.assertEqual(mocked_fetch.call_count,2)

    def test_drom_price_and_city_from_public_markup(self):
        page=radar.Page('https://auto.drom.ru/moscow/ford/focus/191538793.html')
        page.feed('<h1>Ford Focus</h1><div data-ftid="bulletin-price"><style>p{margin:0}</style>500 000 ₽</div>'
                  '<div data-ftid="city"><style>p{margin:0}</style><span>Город<!-- -->: </span><span>Москва</span></div>')
        self.assertEqual(radar.listing_price(page),500000)
        self.assertIsNotNone(radar.listing_city_point(page))

    def test_price_falls_back_to_structured_offer(self):
        page=radar.Page()
        page.feed('<meta itemprop="price" content="По запросу"><script type="application/ld+json">'
                  '{"@type":"Car","offers":{"@type":"Offer","price":610000,"priceCurrency":"RUB"}}</script>')
        self.assertEqual(radar.listing_price(page),610000)

    def test_year_price_and_profit_ranges(self):
        row=(1,'перепродажа','Ford','https://auto.drom.ru',0,0,0,0)
        page=radar.Page()
        page.feed('<h1>Ford Focus</h1><meta itemprop="vehicleModelDate" content="2011">'
                  '<meta itemprop="price" content="600000"><div itemprop="description">Хорошее состояние</div>')
        limits={'year':[2011,2015],'buy':[600000,700000],'sale':[750000,850000],
                'cost':[50000,100000],'profit':[100000,220000]}
        state,card=radar.assess(page,row,self.db,('1','','',''),'',ranges=limits)
        self.assertEqual(state,'review')
        self.assertIn('50,000–200,000 ₽',card)
        for key,bounds in [('year',[2012,None]),('buy',[600001,None]),('profit',[201000,None]),('profit',[None,49999])]:
            self.assertEqual(radar.assess(page,row,self.db,('1','','',''),'',ranges={**limits,key:bounds})[0],'skip')
        self.assertEqual(radar.assess(page,row,self.db,('1','','',''),'',ranges={**limits,'profit':[50000,200000]})[0],'ok')
        self.assertEqual(radar.assess(page,row,self.db,('1','','',''),'',ranges={'sale':[750000,None],'cost':[None,50000]})[0],'ok')

    def test_selected_photos_use_only_the_marketplace_image_hosts(self):
        page=radar.Page('https://auto.drom.ru/moscow/ford/focus/191538793.html')
        page.feed('<div data-ftid="bulletin-price">1,25 млн ₽</div>'
                  '<meta property="og:image" content="https://invalid.example/photo.jpg">'
                  '<a data-ga-stats-name="gallery-thumbnail" href="https://s12.auto.drom.ru/photo/v2/a/gen1200.jpg"></a>'
                  '<script type="application/ld+json">{"@type":"Car","image":{"url":"https://s12.auto.drom.ru/photo/v2/a/gen600.jpg"}}</script>')
        self.assertEqual(radar.listing_price(page),1250000)
        self.assertEqual(radar.listing_photos(page),['https://s12.auto.drom.ru/photo/v2/a/gen1200.jpg'])

    def test_challenge_page_is_not_an_empty_feed(self):
        page=radar.Page()
        page.feed('<title>Вы не робот?</title>')
        with self.assertRaises(radar.MarketplaceChallenge):
            radar.check_marketplace_page(page)

    def test_queued_photo_recheck_can_read_a_card_absent_from_feed(self):
        url='https://auto.drom.ru/'
        link='https://auto.drom.ru/moscow/ford/focus/191538793.html'
        photo='https://s12.auto.drom.ru/photo/v2/a/gen1200.jpg'
        self.db.execute("insert into sub(id,uid,url) values(1,'1',?)",(url,))
        self.db.execute("insert into item(sid,url,state,recheck) values(1,?,'ok',1)",(link,))
        page=radar.Page(link)
        page.feed(f'<h1>Ford Focus</h1><meta property="og:image" content="{photo}"><meta itemprop="price" content="500000">')
        with patch.object(radar,'fetch',side_effect=[radar.Page(url),page]), patch.object(radar.time,'sleep'):
            radar.scan(self.db,(1,'интерес','Ford',url,0,0,0,0),'',{})
        photos,recheck=self.db.execute('select photos,recheck from item').fetchone()
        self.assertEqual(json.loads(photos),[photo])
        self.assertEqual(recheck,0)

    def test_dns_rejection(self):
        with patch.object(radar.socket,'getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]), self.assertRaises(ValueError):
            radar.MarketConnection('www.avito.ru').connect()


if __name__=='__main__':
    unittest.main()
