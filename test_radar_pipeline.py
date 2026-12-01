import json
import sqlite3
import time
import unittest
from unittest.mock import Mock, patch

import dashboard
import radar
import rest_app
from filters import GENERATIONS


class RadarPipelineTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        radar.initialize(self.db)

    def test_rest_app_scan_yields_web_card_and_telegram_report_with_estimated_profit(self):
        feed = radar.PLATFORMS["avito.ru"][1]
        url = feed + "/vesta_123"
        self.db.execute("insert into member values(?)", ("10",))
        self.db.executemany("insert into config values(?,?)",
                            (("rest_app_login", "catalog@example.com"), ("rest_app_token", "test-token")))
        car_rules = [["Россия", "LADA", "Vesta", "@2022-0"]]
        self.db.execute("insert into sub(id,uid,url,name,mode,rules) values(1,'10',?,'Vesta','перепродажа',?)",
                        (feed, json.dumps(car_rules)))
        saved = dashboard.part_values(self.db, "10", {
            "brand": "LADA", "model": "Vesta", "gen": "NG", "part": "фара",
            "price": "25 000", "source": "https://example.com/headlamp",
            "article": "A1", "analogs": "B2"
        }, time.time())
        self.db.execute(dashboard.PART_INSERT, saved)
        row = (1, "перепродажа", "Vesta", feed, 800000, 900000, 10000, 100000)
        photo = "https://42.img.avito.st/image/1/test.jpg"
        good = {"url": url, "title": "Лада Веста, 2023", "marka": "Lada", "model": "Vesta",
                "year": 2023, "price": 700000, "description": "Нужно заменить фару.", "images": photo}
        risk = {**good, "url": feed + "/vesta_456", "description": "Автомобиль в залоге."}
        skip = {**good, "url": feed + "/vesta_999", "price": 810000}
        with patch.object(rest_app.RestApp, "request", return_value=[good, risk, skip]):
            radar.scan(self.db, row, "", {})
        self.assertEqual(self.db.execute("select state from item order by url").fetchall(),
                         [("ok",), ("risk",), ("skip",)])
        web = dashboard.listing_page(self.db, "10", {}, radar.site)
        self.assertEqual(web["total"], 1)
        self.assertEqual(web["listings"][0]["photos"], [photo])
        self.assertEqual(dashboard.listing_page(self.db, "10", {"status": ["risk"]}, radar.site)["total"], 0)

        telegram = Mock()
        radar.deliver_reports(self.db, telegram)
        radar.deliver_reports(self.db, telegram)
        telegram.assert_called_once()
        user, message = telegram.call_args.args
        self.assertEqual(user, "10")
        self.assertIn("Теоретическая прибыль: 165,000 ₽", message)
        self.assertIn("очень выгодно", message)
        self.assertIn(url, message)
        self.assertNotIn(risk["url"], message)
        self.assertNotIn(skip["url"], message)

    def test_generation_photo_assets_match_catalogue_rows(self):
        for make, models in dashboard.GENERATION_PHOTOS.items():
            for model, images in models.items():
                with self.subTest(make=make, model=model):
                    self.assertLessEqual(images.keys(), {row[0] for row in GENERATIONS[make][model]})
                    for image in images.values():
                        content = dashboard.GENERATION_ASSETS[f"/generation-photos/{image}.webp"].read_bytes()
                        self.assertEqual(content[:4], b"RIFF")
                        self.assertEqual(content[8:12], b"WEBP")
