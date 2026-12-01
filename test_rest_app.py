import json
import sqlite3
import unittest
from unittest.mock import patch

import radar
import rest_app


class RestAppTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        radar.initialize(self.db)
        self.db.executemany("insert into config values(?,?)",
                            (("rest_app_login", "test@example.com"), ("rest_app_token", "test-token")))

    def test_scans_with_actual_subscription_filters_and_without_html(self):
        urls = {platform: radar.PLATFORMS[platform][1] for platform in ("avito.ru", "auto.ru")}
        rules = [["Германия", "BMW", "X5", ""]]
        self.db.execute("""insert into sub(id,uid,url,source_urls,rules,minutes,ranges)
                           values(1,'1',?,?,?,?,?)""",
                        (urls["avito.ru"], json.dumps(urls), json.dumps(rules), 60,
                         json.dumps({"year": [2017, 2021], "buy": [None, 2000000]})))
        avito_url = "https://www.avito.ru/msk/avtomobili/bmw_x5_123456"
        auto_url = "https://auto.ru/cars/used/sale/bmw/x5/123456-abcd/"
        car = {"marka": "BMW", "model": "X5", "year": 2019, "price": 1700000}
        avito = {**car, "url": avito_url, "title": "BMW X5 2019", "description": "Автомобиль в залоге.",
                 "images": "https://42.img.avito.st/image/1/a.jpg, https://bad.example/x.jpg"}
        auto = {**car, "url": auto_url.replace("https:", "http:"), "info": "Автомобиль обслужен.",
                "images": ["https://photo.auto.ru/photo/get-autoru-vos/42/a.jpg"], "vin": "WBA**************"}
        expired = {**auto, "url": auto_url.replace("123456", "123457"), "year": 2015}

        def request(path, **params):
            self.assertIn("date1", params)
            self.assertIn("date2", params)
            if path == "/api/ads":
                self.assertEqual(params["category_id"], 9)
                return [avito]
            self.assertEqual(path, "/api-auto-ru/ads")
            return [auto, expired]

        with patch.object(rest_app.RestApp, "request", side_effect=request), patch.object(radar, "fetch") as direct:
            status = radar.scan(self.db, (1, "интерес", "BMW", urls["avito.ru"], 0, 0, 0, 0), "", {})
        direct.assert_not_called()
        self.assertIn("Rest-App", status)
        rows = self.db.execute("select url,state,price,year,description,photos,vin from item").fetchall()
        found = {row[0]: row[1:] for row in rows}
        self.assertEqual(found[avito_url][:3], ("risk", 1700000, 2019))
        self.assertEqual(json.loads(found[avito_url][4]), ["https://42.img.avito.st/image/1/a.jpg"])
        self.assertEqual(found[auto_url][:4], ("ok", 1700000, 2019, "Автомобиль обслужен."))
        self.assertEqual(json.loads(found[auto_url][4]), auto["images"])
        self.assertFalse(found[auto_url][5])
        self.assertEqual(found[expired["url"].replace("http:", "https:")][0], "skip")

    def test_demo_cannot_create_fake_profit_or_notifications(self):
        feed = radar.PLATFORMS["auto.ru"][1]
        self.db.execute("insert into sub(id,uid,url) values(1,'1',?)", (feed,))
        sample = {"url": "hidden_in_demo", "price": 1, "info": "Текст", "marka": "Ford"}
        with patch.object(rest_app.RestApp, "request", return_value=[sample]), patch.object(radar, "fetch") as direct:
            with self.assertRaisesRegex(ValueError, "подменяет цены"):
                radar.scan(self.db, (1, "интерес", "Машины", feed, 0, 0, 0, 0), "", {})
        direct.assert_not_called()
        self.assertEqual(self.db.execute("select count(*) from item").fetchone()[0], 0)

    def test_scope_and_pagination_for_avito_goods(self):
        feed = "https://www.avito.ru/rossiya/telefony?q=iphone+13"
        _, term, category = rest_app.scope("avito.ru", feed)
        self.assertIsNone(rest_app.scope("avito.ru", feed + "&pmax=30000"))
        api = rest_app.RestApp("test@example.com", "test-token")
        with patch.object(api, "request", side_effect=[[{}] * 50, [{}]]) as request:
            rows, capped = api.feed("avito.ru", category, term, 90, 1796130000)
        self.assertEqual(len(rows), 51)
        self.assertFalse(capped)
        self.assertEqual([call.kwargs["offset"] for call in request.call_args_list], [0, 50])
        self.assertEqual(request.call_args.kwargs["category_id"], 84)
        self.assertEqual(request.call_args.kwargs["q"], "iphone 13")
        self.assertNotEqual(request.call_args.kwargs["date1"], request.call_args.kwargs["date2"])

    def test_rejects_foreign_card_domains(self):
        self.assertIsNone(radar.provider_page({"url": "https://auto.ru.example/cars/used/sale/a/b/123/"}, "auto.ru"))
