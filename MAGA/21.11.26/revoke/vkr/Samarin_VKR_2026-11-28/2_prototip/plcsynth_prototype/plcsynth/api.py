"""REST-интерфейс микросервиса синтеза (стандартная библиотека Python, без внешних зависимостей).

  GET  /api/v1/health      -> {"status": "ok", "version": ...}
  GET  /api/v1/patterns    -> библиотека шаблонов
  POST /api/v1/synthesize  -> тело {"scheme": {...}, "user_logic": "...", "previous_code": "...",
                                    "formats": ["st", "plcopen"]}
                              ответ 200 {"ok", "st", "plcopen", "report"} или 422 с диагностикой
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__

MAX_BODY = 20 * 1024 * 1024


def handle_synthesize(payload: dict) -> tuple[int, dict]:
    from .synth import synthesize
    if not isinstance(payload, dict) or not isinstance(payload.get("scheme"), dict):
        return 400, {"error": "в теле запроса нужен объект scheme"}
    formats = payload.get("formats") or ["st", "plcopen"]
    allow_unknown = payload.get("allow_unknown", False)
    if not isinstance(allow_unknown, bool):
        return 400, {"error": "allow_unknown должен быть логическим значением"}
    r = synthesize(payload["scheme"], user_logic=payload.get("user_logic"),
                   previous_code=payload.get("previous_code"), plcopen="plcopen" in formats,
                   allow_unknown=allow_unknown)
    if r.st_code is None:
        return 422, {"ok": False, "diagnostics": [d.to_dict() for d in r.diagnostics]}
    body = {"ok": r.ok, "report": r.report}
    if "st" in formats:
        body["st"] = r.st_code
    if "plcopen" in formats:
        body["plcopen"] = r.plcopen_xml
    return 200, body


def handle_patterns() -> dict:
    from .patterns import DEFAULT_LIBRARY
    return {"patterns": [
        {"number": p.number, "id": p.pid, "title": p.title, "fb": p.fb,
         "variants": [{"name": v.name, "nodes": [{"role": n.role, "type": n.type} for n in v.nodes],
                       "edges": [{"from": e.src, "to": e.dst, "type": e.type} for e in v.edges]}
                      for v in p.variants],
         "params": [{"port": prm.port, "type": prm.iec_type, "source": prm.source} for prm in p.params]}
        for p in DEFAULT_LIBRARY]}


class Handler(BaseHTTPRequestHandler):
    server_version = f"plcsynth/{__version__}"

    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/v1/health":
            self._send(200, {"status": "ok", "version": __version__})
        elif self.path == "/api/v1/patterns":
            self._send(200, handle_patterns())
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/api/v1/synthesize":
            self._send(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            self._send(413 if length > MAX_BODY else 400, {"error": "пустое или слишком большое тело запроса"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as ex:
            self._send(400, {"error": f"тело запроса не JSON: {ex}"})
            return
        code, body = handle_synthesize(payload)
        self._send(code, body)

    def log_message(self, fmt, *args) -> None:  # тихий режим
        pass


def make_server(host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


def serve(host: str = "127.0.0.1", port: int = 8080) -> None:
    srv = make_server(host, port)
    print(f"plcsynth {__version__}: http://{host}:{port}/api/v1/  (Ctrl+C — остановить)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
