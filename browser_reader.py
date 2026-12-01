"""Optional Chromium renderer for public Avito and Auto.ru pages."""
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import os
import re
import select
import socket
import socketserver
import threading
from urllib.parse import urlsplit

ORIGINS = {
    "avito.ru": {"avito.ru", "www.avito.ru", "m.avito.ru"},
    "auto.ru": {"auto.ru", "www.auto.ru", "m.auto.ru"},
}
ASSET_HOSTS = {"avito.ru": {"static.avito.ru"}, "auto.ru": {"yastatic.net", "static.auto.ru"}}
PORT = 8790
MAX_HTML = 6_000_000


def marketplace(url):
    if not isinstance(url, str) or not url or len(url) > 2048 or any(
            c.isspace() or c in "\\" or ord(c) < 32 or ord(c) == 127 for c in url):
        raise ValueError("Нужна публичная HTTPS-ссылка Авито или Авто.ру.")
    address = urlsplit(url)
    if address.scheme == "https" and address.netloc == address.hostname and address.port is None:
        for domain, hosts in ORIGINS.items():
            if address.hostname in hosts:
                return domain
    raise ValueError("Нужна публичная HTTPS-ссылка Авито или Авто.ру.")


def open_public_tls(host):
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    for _, _, _, _, addr in addresses:
        ip = ipaddress.ip_address(addr[0])
        if not ip.is_global or ip.is_multicast:
            raise OSError("Недопустимый сетевой адрес.")
    for family, kind, protocol, _, address in addresses:
        conn = socket.socket(family, kind, protocol)
        conn.settimeout(4)
        try:
            conn.connect(address)
            return conn
        except OSError:
            conn.close()
    raise OSError("Не удалось соединиться с площадкой.")


class Tunnel(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self):
        self.hosts = set()
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(("127.0.0.1", 0), ConnectHandler)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, address):
        # Do not log request lines, upstream URLs or exceptions.
        pass


class ConnectHandler(socketserver.StreamRequestHandler):
    rbufsize = 0

    def handle(self):
        self.connection.settimeout(8)
        line = self.rfile.readline(512)
        match = re.fullmatch(rb"CONNECT ([a-z0-9.-]+):443 HTTP/1\.[01]\r\n", line)
        if not match or match[1].decode("ascii") not in self.server.hosts:
            self.connection.sendall(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
            return
        for _ in range(32):
            header = self.rfile.readline(4096)
            if header == b"\r\n":
                break
            if not header.endswith(b"\r\n"):
                return
        else:
            return
        try:
            upstream = open_public_tls(match[1].decode("ascii"))
        except OSError:
            self.connection.sendall(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
            return
        with upstream:
            self.connection.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            while True:
                ready, _, _ = select.select([self.connection, upstream], [], [], 20)
                if not ready:
                    return
                for source in ready:
                    packet = source.recv(65536)
                    if not packet:
                        return
                    target = upstream if source is self.connection else self.connection
                    target.sendall(packet)


def challenge_url(url):
    return bool(re.search(r"/(?:showcaptcha|checkcaptcha|captcha|challenge|blocked)(?:/|$)", urlsplit(url).path, re.I))


@contextmanager
def chrome():
    from playwright.sync_api import sync_playwright
    with Tunnel() as tunnel, sync_playwright() as pw:
        thread = threading.Thread(target=tunnel.serve_forever, daemon=True)
        thread.start()
        try:
            with pw.chromium.launch(
                headless=True,
                executable_path=os.getenv("RADAR_CHROMIUM") or None,
                proxy={"server": f"http://127.0.0.1:{tunnel.server_address[1]}", "bypass": "<-loopback>"},
                args=["--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"],
            ) as browser:
                yield browser, tunnel
        finally:
            tunnel.shutdown()
            thread.join()


def render(browser, tunnel, url):
    from playwright.sync_api import Error, TimeoutError
    domain = marketplace(url)
    if challenge_url(url):
        return {"challenge": True}
    tunnel.hosts = ORIGINS[domain] | ASSET_HOSTS[domain]
    context = browser.new_context(locale="ru-RU", service_workers="block", accept_downloads=False)
    detected = False

    def route_request(route):
        nonlocal detected
        request = route.request
        host = urlsplit(request.url).hostname
        if request.is_navigation_request():
            if host in ORIGINS[domain] and challenge_url(request.url):
                detected = True
                route.abort()
                return
            accepted = host in ORIGINS[domain]
        else:
            accepted = host in tunnel.hosts and request.resource_type not in ("media", "font", "image")
        if accepted and request.method in ("GET", "HEAD") and request.url.startswith("https://"):
            route.continue_()
        else:
            route.abort()

    def notice_challenge(request):
        nonlocal detected
        if request.is_navigation_request() and challenge_url(request.url):
            detected = True

    try:
        context.on("request", notice_challenge)
        context.route("**/*", route_request)
        context.route_web_socket("**/*", lambda ws: ws.close())
        page = context.new_page()
        response = page.goto(url, wait_until="domcontentloaded", timeout=14000)
        if not response:
            raise ValueError("Chromium не получил страницу.")
        if marketplace(page.url) != domain:
            raise ValueError("Перенаправление на другую площадку.")
        if response.status != 200:
            return {"status": response.status, "retry_after": response.header_value("retry-after")}
        if detected or challenge_url(page.url):
            return {"challenge": True}
        try:
            page.wait_for_selector(
                'meta[itemprop="price"], [itemprop="description"], [data-marker="item"], '
                '[data-marker*="item-description"], a[href*="/sale/"], a[href*="/avtomobili/"]',
                state="attached", timeout=2200)
        except TimeoutError:
            pass
        if detected or challenge_url(page.url):
            return {"challenge": True}
        if marketplace(page.url) != domain:
            raise ValueError("Перенаправление на другую площадку.")
        html = page.content()
        if len(html.encode()) > MAX_HTML:
            raise ValueError("Слишком большая страница.")
        return {"status": 200, "url": page.url, "html": html}
    except Error as exc:
        if detected:
            return {"challenge": True}
        if isinstance(exc, TimeoutError):
            raise ValueError("Истекло время ожидания страницы площадки.") from None
        if "ERR_TUNNEL_CONNECTION_FAILED" in str(exc):
            raise ValueError("Chromium не установил разрешённое HTTPS-соединение с площадкой.") from None
        raise ValueError("Chromium не смог открыть или отрисовать страницу.") from None
    finally:
        context.close()
        tunnel.hosts = set()


def fetch(url, make_page, check_page, challenge_error, *, host="browser", port=PORT):
    from urllib.error import HTTPError
    domain = marketplace(url)
    try:
        with closing(HTTPConnection(host, port, timeout=24)) as connection:
            connection.request("POST", "/render", json.dumps({"url": url}),
                               {"Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError("Браузерный сервис недоступен.")
            body = response.read(MAX_HTML * 6 + 4097)
        if len(body) > MAX_HTML * 6 + 4096:
            raise ValueError("Слишком большой ответ браузера.")
        result = json.loads(body)
    except OSError:
        raise ValueError("Не удалось подключиться к браузерному сервису.") from None
    if not isinstance(result, dict):
        raise ValueError("Неожиданный ответ браузера.")
    if result.get("challenge"):
        raise challenge_error("Площадка показала страницу проверки доступа.")
    status = result.get("status")
    if type(status) is int and status != 200:
        retry_after = result.get("retry_after")
        headers = {"Retry-After": retry_after} if isinstance(retry_after, str) else {}
        raise HTTPError(url, status, f"HTTP {status}", headers, None)
    if status != 200:
        raise ValueError("Chromium не смог прочитать страницу.")
    target, html = result.get("url"), result.get("html")
    if marketplace(target) != domain or not isinstance(html, str):
        raise ValueError("Неожиданный результат браузера.")
    page = make_page(target)
    page.feed(html)
    check_page(page)
    return page


def serve():
    with chrome() as (browser, tunnel):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                self.connection.settimeout(5)
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if self.path != "/render" or not 1 <= size <= 8192:
                        raise ValueError
                    data = json.loads(self.rfile.read(size))
                    if not isinstance(data, dict):
                        raise ValueError
                    data = render(browser, tunnel, data.get("url"))
                except (ValueError, OSError):
                    data = {"error": "Chromium не смог прочитать страницу."}
                body = json.dumps(data, ensure_ascii=False).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with HTTPServer(("0.0.0.0", PORT), Handler) as server:
            server.serve_forever()


if __name__ == "__main__":
    serve()
