import json
import os
import socket
import sqlite3
import time
import unittest
from unittest.mock import patch

import browser_reader
import radar


class BrowserReaderTest(unittest.TestCase):
    def test_browser_scope_rejects_noncanonical_hosts(self):
        for url in ("http://avito.ru/moskva", "https://avito.ru.example/moskva",
                    "https://www.avito.ru@127.0.0.1/moskva", "https://local.avito.ru/",
                    "https://auto.ru:9999/", "https://auto.ru\\@example.org/", "https://auto.ru:443/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                browser_reader.marketplace(url)
        self.assertEqual(browser_reader.marketplace("https://www.avito.ru/moskva/avtomobili"), "avito.ru")
        self.assertEqual(browser_reader.marketplace("https://auto.ru/cars/used/"), "auto.ru")

    def test_browser_transport_refuses_non_public_dns_before_connecting(self):
        addresses = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 443))]
        with patch.object(socket, "getaddrinfo", return_value=addresses), patch.object(socket, "socket") as connect:
            with self.assertRaises(OSError):
                browser_reader.open_public_tls("www.avito.ru")
        connect.assert_not_called()

    def test_browser_transport_feeds_existing_parser(self):
        url = "https://www.avito.ru/moskva/avtomobili/ford_123"
        html = '<h1>Ford Focus</h1><meta itemprop="price" content="650000"><p itemprop="description">Полное описание.</p>'
        with patch.object(browser_reader, "HTTPConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps({"status": 200, "url": url, "html": html}).encode()
            page = radar.fetch_browser(url)
        self.assertEqual(radar.listing_price(page), 650000)
        self.assertEqual(radar.seller_description(page), "Полное описание.")

    def test_browser_scan_uses_own_cooldown_without_falling_back(self):
        url = radar.PLATFORMS["avito.ru"][1]
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        radar.initialize(db)
        db.execute("insert into sub(id,uid,url) values(1,'42',?)", (url,))
        db.execute("insert into config values('rest_app_login','test@example.org')")
        db.execute("insert into config values('rest_app_token','test')")
        row = (1, "интерес", "Машины", url, 0, 0, 0, 0)
        cooldowns = {}
        with patch.dict(os.environ, {"RADAR_BROWSER": "1"}), \
                patch.object(radar, "fetch_browser", side_effect=radar.MarketplaceChallenge("Проверка")) as browser, \
                patch.object(radar, "fetch") as direct:
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, "Пауза"):
                    radar.scan(db, row, "", {}, cooldowns=cooldowns)
        browser.assert_called_once_with(url)
        direct.assert_not_called()
        until, reason = cooldowns["browser:avito.ru"]
        self.assertGreater(until, time.time())
        self.assertEqual(reason, "challenge")
