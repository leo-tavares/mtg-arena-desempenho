"""O mesmo painel para HTTP local e exportação independente de servidor."""

import json
from pathlib import Path
from .analytics import dataset

WEB = Path(__file__).resolve().parents[1] / "web"


def render_document(data, live=False, csrf=None):
    bootstrap = json.dumps({"data": data, "live": live, "csrf": csrf}, ensure_ascii=False)
    bootstrap = bootstrap.replace("<", "\\u003c").replace("&", "\\u0026")
    document = (WEB / "app.html").read_text(encoding="utf-8")
    return (
        document.replace("/*__CSS__*/", (WEB / "app.css").read_text(encoding="utf-8"))
        .replace("/*__BOOTSTRAP__*/", bootstrap)
        .replace("/*__JS__*/", (WEB / "app.js").read_text(encoding="utf-8"))
    )


def render_dashboard(db, path):
    destination = Path(path)
    temporary = destination.with_suffix(".html.tmp")
    temporary.write_text(render_document(dataset(db)), encoding="utf-8")
    temporary.replace(destination)
