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
        self.assertEqual(self.db.execute('select state from item order by url').fetchall(),[('ok',),('skip',),('skip',),('skip',)])

    def test_dns_rejection(self):
        with patch.object(radar.socket,'getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]), self.assertRaises(ValueError):
            radar.MarketConnection('www.avito.ru').connect()


if __name__=='__main__':
    unittest.main()
