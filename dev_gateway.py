"""Локальний запуск без Docker: простий шлюз на стандартній бібліотеці Python.
Віддає фронтенд і проксує /api/<сервіс>/... на сервіси, запущені uvicorn на портах 8001–8005
(повторює маршрутизацію nginx з gateway/nginx.conf)."""
import http.server
import os
import urllib.error
import urllib.request

ROUTES = {"auth": 8001, "packing": 8002, "catalog": 8003, "analytics": 8004, "weather": 8005}
FRONT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "frontend")


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=FRONT, **k)

    def _proxy(self):
        parts = self.path.split("/", 3)  # ['', 'api', 'svc', 'rest']
        if len(parts) < 3 or parts[2] not in ROUTES:
            self.send_error(404); return
        url = f"http://127.0.0.1:{ROUTES[parts[2]]}/" + (parts[3] if len(parts) > 3 else "")
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {k: v for k, v in self.headers.items() if k.lower() in ("authorization", "content-type")}
        req = urllib.request.Request(url, data=body, headers=headers, method=self.command)
        try:
            resp = urllib.request.urlopen(req, timeout=10)
            status, data, ctype = resp.status, resp.read(), resp.headers.get("Content-Type", "application/json")
        except urllib.error.HTTPError as e:
            status, data, ctype = e.code, e.read(), e.headers.get("Content-Type", "application/json")
        except urllib.error.URLError:
            status, data, ctype = 503, b'{"detail":"service unavailable"}', "application/json"
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/api/"):
            return self._proxy()
        if not os.path.exists(os.path.join(FRONT, self.path.lstrip("/").split("?")[0])) or self.path == "/":
            self.path = "/index.html"
        return super().do_GET()

    do_POST = do_PATCH = do_DELETE = lambda self: self._proxy()


if __name__ == "__main__":
    print("TripPack: http://localhost:8080")
    http.server.ThreadingHTTPServer(("127.0.0.1", 8080), Handler).serve_forever()
