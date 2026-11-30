"""Consultas compartilhadas pelo painel, API e exportação estática."""

from collections import defaultdict
from datetime import datetime, timedelta
import json
import sqlite3

COLOR_CODES = {1: "W", 2: "U", 3: "B", 4: "R", 5: "G"}
COLOR_NAMES = {1: "Branco", 2: "Azul", 3: "Preto", 4: "Vermelho", 5: "Verde"}
REASONS = {
    "ResultReason_Concede": "Desistência",
    "ResultReason_Timeout": "Tempo esgotado",
    "ResultReason_Life": "Pontos de vida",
    "ResultReason_Poison": "Veneno",
    "ResultReason_Decking": "Biblioteca vazia",
}


def read_db(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)
    db.row_factory = sqlite3.Row
    return db


def metrics(rows):
    rows = list(rows)
    counts = {
        name: sum(r.get("result") == code for r in rows)
        for name, code in (("wins", "win"), ("losses", "loss"), ("draws", "draw"))
    }
    decided = counts["wins"] + counts["losses"]
    return {
        "total": len(rows),
        **counts,
        "known": sum(counts.values()),
        "unknown": len(rows) - sum(counts.values()),
        "win_rate": round(100 * counts["wins"] / decided, 2) if decided else None,
    }


def average(values):
    values = [v for v in values if v is not None]
    return {"value": round(sum(values) / len(values), 2) if values else None, "n": len(values)}


def seconds(start, end):
    if not start or not end:
        return None
    try:
        duration = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
        return round(duration, 2) if duration >= 0 else None
    except ValueError:
        return None


def group_metrics(rows, get_key):
    groups = defaultdict(list)
    for row in rows:
        groups[get_key(row)].append(row)
    return [{"key": k, **metrics(v)} for k, v in groups.items()]


def deck_data(db):
    metadata = {r["arena_id"]: dict(r) for r in db.execute("SELECT * FROM cards")}
    tags = defaultdict(list)
    for row in db.execute(
        "SELECT version_id,tag FROM deck_version_tags ORDER BY tag COLLATE NOCASE"
    ):
        tags[row[0]].append(row[1])
    versions, logical = {}, {}
    for row in db.execute(
        """SELECT v.*,l.name AS deck_name,l.arena_deck_id,l.account_id,l.source,
        d.main_cards_json,d.side_cards_json FROM deck_versions v
        JOIN logical_decks l USING(logical_id) JOIN decks d ON d.deck_id=v.composition_id
        ORDER BY v.created_at,v.version_id"""
    ):
        v = dict(row)
        v["tags"], v["main"], v["sideboard"] = tags[v["version_id"]], [], []
        colors, resolved, missing = set(), 0, 0
        for raw, target in (
            (v.pop("main_cards_json"), v["main"]),
            (v.pop("side_cards_json"), v["sideboard"]),
        ):
            for arena_id, quantity in json.loads(raw).items():
                card = metadata.get(int(arena_id))
                if card:
                    # Cards with hybrid costs legitimately contribute multiple colors.
                    card_colors = json.loads(card["colors_json"])
                    item = {
                        "arena_id": int(arena_id),
                        "quantity": quantity,
                        "name": card["name_pt"] or card["name_en"] or "Carta " + arena_id,
                        "name_en": card["name_en"],
                        "colors": [COLOR_CODES[c] for c in card_colors],
                        "types": json.loads(card["types_json"]),
                        "mana": card["mana_cost"],
                        "available": True,
                    }
                    if target is v["main"]:
                        colors.update(card_colors)
                        resolved += quantity
                else:
                    item = {
                        "arena_id": int(arena_id),
                        "quantity": quantity,
                        "name": "Carta " + arena_id,
                        "name_en": None,
                        "colors": [],
                        "types": [],
                        "mana": None,
                        "available": False,
                    }
                    if target is v["main"]:
                        missing += quantity
                target.append(item)
            target.sort(key=lambda c: c["name"].casefold())
        v["colors"] = [COLOR_CODES[c] for c in sorted(colors)]
        v["color_names"] = [COLOR_NAMES[c] for c in sorted(colors)]
        v["color_coverage"] = {"resolved": resolved, "missing": missing}
        v["main_count"] = sum(c["quantity"] for c in v["main"])
        v["side_count"] = sum(c["quantity"] for c in v["sideboard"])
        versions[v["version_id"]] = v
        group = logical.setdefault(
            v["logical_id"], {"logical_id": v["logical_id"], "name": v["deck_name"], "versions": []}
        )
        group["versions"].append(v["version_id"])
    return versions, list(logical.values())


def validate_filters(filters):
    allowed = {
        "from",
        "to",
        "format",
        "event",
        "best_of",
        "deck",
        "version",
        "tag",
        "season",
        "ranked",
        "result",
    }
    result = {k: str(v) for k, v in filters.items() if k in allowed and v not in (None, "", "all")}
    for field in ("from", "to"):
        if field in result:
            datetime.strptime(result[field], "%Y-%m-%d")
    if result.get("from") and result.get("to") and result["from"] > result["to"]:
        raise ValueError("A data inicial deve vir antes da data final.")
    if "best_of" in result and result["best_of"] not in ("1", "3", "5", "unknown"):
        raise ValueError("Série inválida.")
    if "ranked" in result and result["ranked"] not in ("1", "0", "unknown"):
        raise ValueError("Fila inválida.")
    if "result" in result and result["result"] not in ("win", "loss", "draw", "known", "unknown"):
        raise ValueError("Resultado inválido.")
    return result


def filter_row(row, f):
    date = (row.get("started_at") or row.get("ended_at") or row.get("session_started_at") or "")[
        :10
    ]
    if f.get("from") and (not date or date < f["from"]):
        return False
    if f.get("to") and (not date or date > f["to"]):
        return False
    mapping = {
        "format": "format",
        "event": "event_name",
        "best_of": "best_of",
        "deck": "logical_id",
        "version": "deck_version_id",
        "season": "season_ordinal",
        "ranked": "ranked",
    }
    for query, column in mapping.items():
        if query not in f:
            continue
        actual = row.get(column)
        if f[query] == "unknown":
            if actual is not None:
                return False
        elif str(actual) != f[query]:
            return False
    if f.get("tag") and f["tag"] not in row["tags"]:
        return False
    outcome = f.get("result")
    if outcome == "known" and row["result"] is None:
        return False
    if outcome == "unknown" and row["result"] is not None:
        return False
    if outcome in ("win", "loss", "draw") and row["result"] != outcome:
        return False
    return True


def opponent_data(db):
    metadata = {r["arena_id"]: dict(r) for r in db.execute("SELECT * FROM cards")}
    observed = defaultdict(lambda: {"observed": [], "generated_or_copied": []})
    for record in db.execute("SELECT * FROM opponent_observed_cards ORDER BY card_key"):
        r = dict(record)
        card = metadata.get(r["arena_id"], {})
        colors = json.loads(card.get("colors_json") or "[]")
        item = {
            "card_key": r["card_key"],
            "arena_id": r["arena_id"],
            "name": card.get("name_pt") or card.get("name_en") or "Carta " + str(r["arena_id"]),
            "name_en": card.get("name_en"),
            "colors": [COLOR_CODES[c] for c in colors],
            "types": json.loads(card.get("types_json") or "[]"),
            "min_copies": r["min_copies"],
            "origin": r["origin"],
            "first_seen": r["first_seen"],
            "last_seen": r["last_seen"],
            "evidence": {"identity": "capturado", "quantity": "mínimo derivado"},
            "available": bool(card),
        }
        observed[(r["match_id"], r["game_number"])][r["origin"]].append(item)
    for groups in observed.values():
        for cards in groups.values():
            cards.sort(key=lambda c: c["name"].casefold())
    return observed


def union_opponent_cards(games, field):
    union = {}
    for game in games:
        for card in game[field]:
            if card["card_key"] not in union:
                union[card["card_key"]] = dict(card)
            else:
                union[card["card_key"]]["min_copies"] = max(
                    union[card["card_key"]]["min_copies"], card["min_copies"]
                )
    return sorted(union.values(), key=lambda c: c["name"].casefold())


def dataset(db, filters=None):
    f = validate_filters(filters or {})
    versions, logical = deck_data(db)
    opponent_cards = opponent_data(db)
    games = defaultdict(list)
    for row in db.execute("SELECT * FROM games ORDER BY game_number"):
        g = dict(row)
        observations = opponent_cards[(g["match_id"], g["game_number"])]
        g["opponent_cards"] = observations["observed"]
        g["opponent_generated_cards"] = observations["generated_or_copied"]
        g["opponent_deck_status"] = (
            "observed_partial" if any(observations.values()) else "unavailable"
        )
        g["duration_seconds"] = seconds(g.get("started_at"), g.get("ended_at"))
        g["evidence"] = {
            "on_play": "derivado" if g.get("on_play") is not None else "indisponível",
            "mulligans": "derivado" if g.get("mulligans") is not None else "indisponível",
            "last_turn": "capturado" if g.get("last_turn") is not None else "indisponível",
        }
        games[g["match_id"]].append(g)
    all_rows = []
    for row in db.execute(
        "SELECT * FROM matches ORDER BY COALESCE(started_at,ended_at,session_started_at) DESC,match_id"
    ):
        m = dict(row)
        version = versions.get(m.get("deck_version_id"), {})
        m.update(
            logical_id=version.get("logical_id"),
            deck_name=version.get("deck_name"),
            colors=version.get("colors", []),
            tags=version.get("tags", []),
        )
        m["games"] = games[m["match_id"]]
        m["opponent_cards"] = union_opponent_cards(m["games"], "opponent_cards")
        m["opponent_generated_cards"] = union_opponent_cards(m["games"], "opponent_generated_cards")
        m["opponent_observed_distinct"] = len(m["opponent_cards"])
        m["opponent_generated_distinct"] = len(m["opponent_generated_cards"])
        m["opponent_deck_status"] = (
            "observed_partial"
            if m["opponent_cards"] or m["opponent_generated_cards"]
            else "unavailable"
        )
        known_games = [g for g in m["games"] if g["result"] is not None]
        m["score"] = metrics(known_games) if known_games else None
        m["duration_seconds"] = seconds(m["started_at"], m["ended_at"])
        m["reason_label"] = REASONS.get(m.get("result_reason"), m.get("result_reason"))
        m["evidence"] = {
            "result": "capturado" if m["result"] else "indisponível",
            "format": "derivado" if m["format"] else "indisponível",
            "best_of": "capturado" if m["best_of"] else "indisponível",
            "deck_name": "capturado" if version.get("arena_deck_id") else "indisponível",
        }
        all_rows.append(m)
    selected = [m for m in all_rows if filter_row(m, f)]
    selected_games = [
        g
        for m in selected
        for g in m["games"]
        if not f.get("version") or g.get("deck_version_id") == f["version"]
    ]
    context_games = [g for g in selected_games if g["result"] is not None]

    def period(row, mode):
        date = (
            row.get("started_at") or row.get("ended_at") or row.get("session_started_at") or ""
        )[:10]
        if not date:
            return "Não identificado"
        if mode == "week":
            d = datetime.strptime(date, "%Y-%m-%d").date()
            return (d - timedelta(days=d.weekday())).isoformat()
        return date

    summary = {
        "matches": metrics(selected),
        "games": metrics(selected_games),
        "completed_matches": sum(bool(m["completed"]) for m in selected),
        "avg_duration_seconds": average(m["duration_seconds"] for m in selected if m["completed"]),
        "avg_final_turn": average(g.get("last_turn") for g in context_games),
        "avg_mulligans": average(g.get("mulligans") for g in context_games),
        "on_play": metrics(g for g in context_games if g.get("on_play") == 1),
        "on_draw": metrics(g for g in context_games if g.get("on_play") == 0),
        "initiative_unknown": sum(g.get("on_play") is None for g in selected_games),
        "mulligans": group_metrics(context_games, lambda g: g.get("mulligans")),
        "daily": sorted(
            group_metrics(selected, lambda m: period(m, "day")), key=lambda g: g["key"]
        ),
        "weekly": sorted(
            group_metrics(selected, lambda m: period(m, "week")), key=lambda g: g["key"]
        ),
        "seasonal": group_metrics(selected, lambda m: m.get("season_ordinal")),
        "by_mode": [],
        "by_deck": [],
        "filters": f,
    }
    mode_groups = defaultdict(list)
    for m in selected:
        mode_groups[(m.get("format"), m.get("event_name"), m.get("best_of"))].append(m)
    summary["by_mode"] = [
        {"format": k[0], "event": k[1], "best_of": k[2], **metrics(v)}
        for k, v in mode_groups.items()
    ]
    for deck in logical:
        members = [m for m in selected if m.get("logical_id") == deck["logical_id"]]
        if members:
            summary["by_deck"].append(
                {"logical_id": deck["logical_id"], "name": deck["name"], **metrics(members)}
            )
    for vid, version in versions.items():
        version["stats"] = metrics(m for m in selected if m.get("deck_version_id") == vid)
    snapshots = [
        dict(r)
        for r in db.execute(
            """SELECT * FROM rank_snapshots
        ORDER BY COALESCE(event_time,session_started_at) DESC,source_position DESC"""
        )
    ]
    summary["rank"] = {
        "latest": snapshots[0] if snapshots else None,
        "snapshots": snapshots[:100],
        "scope": "Resumo informado pelo Arena; separado das partidas detalhadas e dos filtros de decks.",
    }
    summary["options"] = {
        "formats": sorted({m["format"] for m in all_rows if m["format"]}),
        "events": sorted({m["event_name"] for m in all_rows if m["event_name"]}),
        "seasons": sorted(
            {m["season_ordinal"] for m in all_rows if m["season_ordinal"] is not None}
        ),
        "decks": [{"id": d["logical_id"], "name": d["name"]} for d in logical],
        "versions": [
            {
                "id": v["version_id"],
                "deck": v["logical_id"],
                "name": v["name"] + " · " + v["version_id"][:8],
            }
            for v in versions.values()
        ],
        "tags": sorted({t for v in versions.values() for t in v["tags"]}, key=str.casefold),
    }
    return {
        "summary": summary,
        "matches": selected,
        "decks": list(versions.values()),
        "generated_at": db.execute("SELECT MAX(imported_at) FROM sources").fetchone()[0],
    }


def save_tags(db, version_id, tags):
    if not db.execute("SELECT 1 FROM deck_versions WHERE version_id=?", (version_id,)).fetchone():
        raise LookupError("Versão de deck não encontrada.")
    if (
        not isinstance(tags, list)
        or len(tags) > 20
        or any(not isinstance(t, str) or len(t.strip()) > 64 for t in tags)
    ):
        raise ValueError("Use até 20 tags de texto, com até 64 caracteres cada.")
    unique = {}
    for tag in tags:
        if tag.strip():
            unique.setdefault(tag.strip().casefold(), tag.strip())
    with db:
        db.execute("DELETE FROM deck_version_tags WHERE version_id=?", (version_id,))
        db.executemany(
            "INSERT INTO deck_version_tags VALUES (?,?)",
            [(version_id, tag) for tag in unique.values()],
        )
    return list(unique.values())
