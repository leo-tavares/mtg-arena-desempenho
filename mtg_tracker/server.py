"""Aplicativo pessoal: HTTP em loopback, API e coleta de logs a cada 15s."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sqlite3
import threading
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen
import webbrowser

from .analytics import dataset, read_db, save_tags
from .painel import render_document
from .tracker import Store, default_paths

ROOT = Path(__file__).resolve().parents[1]
APP_ID = "mtg-performance-local"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, db_path, interval=15):
        super().__init__(address, Handler)
        self.db_path = Path(db_path).resolve()
        self.csrf = secrets.token_urlsafe(32)
        self.interval = interval
        self.stop_collection = threading.Event()
        self.export_requested = threading.Event()
        self.collection = {"last_scan": None, "error": None, "interval_seconds": interval}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def host_ok(self):
        return self.headers.get("Host") in (
            f"127.0.0.1:{self.server.server_port}",
            f"localhost:{self.server.server_port}",
        )

    def respond(self, status, body, content_type="application/json; charset=utf-8"):
        payload = (
            json.dumps(body, ensure_ascii=False).encode("utf-8")
            if isinstance(body, (dict, list))
            else body.encode("utf-8")
        )
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if not self.host_ok():
            return self.respond(403, {"error": "Host não permitido."})
        url = urlsplit(self.path)
        if url.path == "/api/health":
            return self.respond(
                200, {"app": APP_ID, "version": 5, "collection": self.server.collection.copy()}
            )
        if url.path == "/favicon.ico":
            return self.respond(204, "", "image/x-icon")
        if url.path not in ("/", "/api/summary", "/api/matches", "/api/decks"):
            return self.respond(404, {"error": "Página não encontrada."})
        try:
            query = {k: values[-1] for k, values in parse_qs(url.query).items()}
            with closing(read_db(self.server.db_path)) as db:
                data = dataset(db, query if url.path != "/" else {})
            data["summary"]["collection"] = self.server.collection.copy()
            if url.path == "/":
                return self.respond(
                    200,
                    render_document(data, live=True, csrf=self.server.csrf),
                    "text/html; charset=utf-8",
                )
            if url.path == "/api/summary":
                return self.respond(200, data["summary"])
            if url.path == "/api/matches":
                return self.respond(
                    200,
                    {
                        "items": data["matches"],
                        "total": len(data["matches"]),
                        "generated_at": data["generated_at"],
                    },
                )
            return self.respond(200, {"items": data["decks"]})
        except ValueError as error:
            return self.respond(400, {"error": str(error)})
        except sqlite3.Error:
            return self.respond(
                503, {"error": "A base está ocupada. Tente atualizar em alguns segundos."}
            )

    def do_PUT(self):
        if not self.host_ok():
            return self.respond(403, {"error": "Host não permitido."})
        origin = self.headers.get("Origin")
        allowed_origin = f"http://{self.headers.get('Host')}"
        if origin and origin != allowed_origin:
            return self.respond(403, {"error": "Origem não permitida."})
        if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), self.server.csrf):
            return self.respond(403, {"error": "Reabra o painel para salvar as tags."})
        segments = urlsplit(self.path).path.strip("/").split("/")
        if len(segments) != 4 or segments[:2] != ["api", "deck-versions"] or segments[3] != "tags":
            return self.respond(404, {"error": "Versão não encontrada."})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 16384 or self.headers.get_content_type() != "application/json":
                raise ValueError("Requisição de tags inválida.")
            value = json.loads(self.rfile.read(size))
            with closing(sqlite3.connect(self.server.db_path, timeout=15)) as db:
                db.execute("PRAGMA foreign_keys=ON")
                tags = save_tags(db, segments[2], value.get("tags"))
            self.server.export_requested.set()
            return self.respond(200, {"version_id": segments[2], "tags": tags})
        except LookupError as error:
            return self.respond(404, {"error": str(error)})
        except (ValueError, AttributeError, TypeError) as error:
            return self.respond(400, {"error": str(error)})
        except sqlite3.Error:
            return self.respond(503, {"error": "Não foi possível salvar agora. Tente novamente."})

    def do_POST(self):
        if (
            not self.host_ok()
            or self.headers.get("Origin") not in (None, f"http://{self.headers.get('Host')}")
            or not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), self.server.csrf)
        ):
            return self.respond(403, {"error": "Ação não permitida."})
        if urlsplit(self.path).path != "/api/stop":
            return self.respond(404, {"error": "Ação não encontrada."})
        self.respond(200, {"stopped": True})
        threading.Thread(target=self.server.shutdown, daemon=True).start()


def collect(server):
    store = Store(server.db_path)
    fingerprints = {}
    first = True
    try:
        store.import_recovered(ROOT / "historico-recuperado.json")
        while not server.stop_collection.is_set():
            changed, errors = False, []
            for path in default_paths():
                try:
                    stat = path.stat()
                    value = (stat.st_size, stat.st_mtime_ns)
                    if fingerprints.get(str(path)) != value:
                        with store.db:
                            changed = store.import_file(path) or changed
                        fingerprints[str(path)] = value
                except (OSError, ValueError, sqlite3.Error, KeyError, TypeError) as error:
                    store.db.rollback()
                    errors.append(path.name + ": " + type(error).__name__)
            try:
                if first or changed or server.export_requested.is_set():
                    store.export(server.db_path.parent)
                    server.export_requested.clear()
                first = False
                server.collection.update(last_scan=now(), error="; ".join(errors) or None)
            except (OSError, ValueError, sqlite3.Error) as error:
                server.collection.update(
                    last_scan=now(), error="Exportação: " + type(error).__name__
                )
            server.stop_collection.wait(server.interval)
    finally:
        store.db.close()


def existing(port):
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/health", timeout=0.5) as response:
            return json.load(response).get("app") == APP_ID
    except (OSError, ValueError):
        return False


def main():
    parser = argparse.ArgumentParser(description="Painel local do MTG Arena")
    parser.add_argument("--db", type=Path, default=ROOT / "desempenho.sqlite")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    for port in range(args.port, args.port + 20):
        if existing(port):
            url = f"http://127.0.0.1:{port}"
            if args.open:
                webbrowser.open(url)
            print(url, flush=True)
            return
        try:
            server = LocalServer(("127.0.0.1", port), args.db)
            break
        except OSError:
            continue
    else:
        raise RuntimeError("Não há porta local disponível para o painel.")
    store = Store(args.db)
    store.db.close()
    url = f"http://127.0.0.1:{server.server_port}"
    (ROOT / "painel-url.txt").write_text(url, encoding="utf-8")
    worker = threading.Thread(target=collect, args=(server,), daemon=True)
    worker.start()
    print(url, flush=True)
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop_collection.set()
        server.server_close()
        worker.join(timeout=20)


if __name__ == "__main__":
    main()
