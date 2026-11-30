"""Base local do Arena. Python 3.10+, apenas biblioteca padrao."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from .painel import render_dashboard
from . import telemetry
from . import analytics
from . import opponent
from . import arena_paths
import re
import sqlite3
import time

ROOT = Path(__file__).resolve().parents[1]
LOCAL_TZ = timezone(timedelta(hours=-3))
MATCH_RE = re.compile(r"Connecting to matchId ([0-9a-f-]{36})", re.I)
DATE_RE = re.compile(r"(\d{1,2}/\d{1,2}/\d{4} \d{1,2}:\d{2}:\d{2}(?: [AP]M)?)")
DECODER = json.JSONDecoder()
PARSER_VERSION = 7
BEST_OF = {
    "MatchWinCondition_SingleElimination": 1,
    "MatchWinCondition_Best2of3": 3,
    "MatchWinCondition_Best3of5": 5,
}

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS sources (
 path TEXT PRIMARY KEY, sha256 TEXT, bytes INTEGER, detailed INTEGER,
 session_started_at TEXT, imported_at TEXT
);
CREATE TABLE IF NOT EXISTS importer_state (
 path TEXT PRIMARY KEY REFERENCES sources(path), version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS decks (
 deck_id TEXT PRIMARY KEY, main_cards_json TEXT NOT NULL, side_cards_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS matches (
 match_id TEXT PRIMARY KEY, session_started_at TEXT, started_at TEXT,
 ended_at TEXT, completed INTEGER NOT NULL DEFAULT 0,
 result TEXT CHECK(result IN ('win','loss','draw') OR result IS NULL),
 event_name TEXT, deck_id TEXT REFERENCES decks(deck_id),
 local_seat INTEGER, player_name TEXT, opponent_name TEXT,
 result_source TEXT, updated_at TEXT NOT NULL,
 format TEXT, best_of INTEGER, format_source TEXT, best_of_source TEXT
);
CREATE TABLE IF NOT EXISTS match_sources (
 match_id TEXT REFERENCES matches(match_id), path TEXT REFERENCES sources(path),
 PRIMARY KEY(match_id,path)
);
CREATE TABLE IF NOT EXISTS games (
 match_id TEXT REFERENCES matches(match_id), game_number INTEGER NOT NULL,
 result TEXT CHECK(result IN ('win','loss','draw') OR result IS NULL),
 winning_team INTEGER, result_type TEXT, reason TEXT,
 local_seat INTEGER, deck_id TEXT REFERENCES decks(deck_id),
 result_source TEXT, PRIMARY KEY(match_id,game_number)
);
CREATE TABLE IF NOT EXISTS events (
 event_id TEXT PRIMARY KEY, match_id TEXT REFERENCES matches(match_id),
 kind TEXT, event_time TEXT, payload_json TEXT NOT NULL,
 source_path TEXT REFERENCES sources(path), source_line INTEGER
);
DROP VIEW IF EXISTS performance_by_event;
CREATE VIEW performance_by_event AS
SELECT COALESCE(event_name,'desconhecido') AS event_name,
 COUNT(*) AS detected, COALESCE(SUM(result='win'),0) AS wins, COALESCE(SUM(result='loss'),0) AS losses,
 COALESCE(SUM(result='draw'),0) AS draws, SUM(result IS NULL) AS unknown,
 ROUND(100.0*SUM(result='win')/NULLIF(SUM(result IN ('win','loss')),0),2) AS win_rate
FROM matches GROUP BY event_name;
DROP VIEW IF EXISTS performance_by_deck;
CREATE VIEW performance_by_deck AS
SELECT deck_id, COUNT(*) AS detected,
 COALESCE(SUM(result='win'),0) AS wins, COALESCE(SUM(result='loss'),0) AS losses,
 SUM(result IS NULL) AS unknown,
 ROUND(100.0*SUM(result='win')/NULLIF(SUM(result IN ('win','loss')),0),2) AS win_rate
FROM matches GROUP BY deck_id;
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def local_date(text):
    match = DATE_RE.search(text)
    if match:
        for fmt in ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S"):
            try:
                return datetime.strptime(match[1], fmt).replace(tzinfo=LOCAL_TZ).isoformat()
            except ValueError:
                pass
    return None


def timestamp(value):
    if value is None:
        return None
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            number = int(value)
            if number > 10**16:  # .NET ticks
                date = datetime(1, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=number // 10)
            else:  # Arena protocol: milliseconds since Unix epoch
                date = datetime.fromtimestamp(number / 1000, timezone.utc)
        else:
            date = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if date.tzinfo is None:
                return None
        return date.astimezone(LOCAL_TZ).isoformat()
    except (ValueError, OverflowError, TypeError):
        return None


def clean(value):
    """Persist gameplay only, removing credential fields if a format adds them."""
    if isinstance(value, dict):
        return {
            k: clean(v)
            for k, v in value.items()
            if not re.search(r"token|password|secret|credential|authorization", k, re.I)
        }
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def objects(text):
    """Read prefixed or multiline JSON without treating nested JSON as new entries."""
    pos = 0
    while True:
        start = text.find("{", pos)
        if start < 0:
            return
        try:
            obj, length = DECODER.raw_decode(text[start:])
        except json.JSONDecodeError:
            # A truncated outer event must not be parsed as independent nested objects.
            newline = text.find("\n", start)
            if newline < 0:
                return
            next_marker = re.search(
                r"\n(?:\[\d+\] )?\[(?:UnityCrossThreadLogger|Client GRE)\]", text[start:]
            )
            if next_marker:
                pos = start + next_marker.start() + 1
                continue
            return
        yield start, start + length, obj
        pos = start + length


def unwrap(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return value
    if not isinstance(value, dict):
        return value
    for key in ("payloadObject", "payload", "Payload", "request"):
        if key in value:
            child = unwrap(value[key])
            if isinstance(child, dict):
                return child
    if isinstance(value.get("params"), dict):
        return unwrap(value["params"])
    return value


def result_for(result, seat):
    kind = str(result.get("result", ""))
    if kind == "ResultType_Draw":
        return "draw"
    winner = result.get("winningTeamId")
    # Unknown identity, cancellation, or unknown enum must never become a loss.
    if seat in (1, 2) and winner in (1, 2) and kind == "ResultType_WinLoss":
        return "win" if winner == seat else "loss"
    return None


def selected_deck_format(obj):
    """Only use an event's submitted deck, not the account's deck collection."""
    event = obj.get("EventName")
    summary, deck = obj.get("Summary"), obj.get("Deck")
    if not event or not isinstance(summary, dict) or not isinstance(deck, dict):
        return None
    attrs = summary.get("Attributes", [])
    fmt = next(
        (a.get("value") for a in attrs if isinstance(a, dict) and a.get("name") == "Format"), None
    )
    if not isinstance(fmt, str) or not fmt.strip():
        return None
    main = Counter()
    for entry in deck.get("MainDeck", []):
        if not isinstance(entry, dict):
            return None
        card, quantity = entry.get("cardId"), entry.get("quantity")
        if type(card) is not int or type(quantity) is not int or quantity <= 0:
            return None
        main[card] += quantity
    if not main:
        return None
    signature = json.dumps(dict(sorted(main.items())), sort_keys=True)
    return event, signature, fmt.strip()


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA busy_timeout=15000")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        columns = {r[1] for r in self.db.execute("PRAGMA table_info(matches)")}
        for name, kind in (
            ("format", "TEXT"),
            ("best_of", "INTEGER"),
            ("format_source", "TEXT"),
            ("best_of_source", "TEXT"),
        ):
            if name not in columns:
                self.db.execute(f"ALTER TABLE matches ADD COLUMN {name} {kind}")
        self.db.commit()
        telemetry.migrate(self.db)

    def match(self, match_id, **values):
        self.db.execute(
            "INSERT OR IGNORE INTO matches(match_id,updated_at) VALUES (?,?)", (match_id, now())
        )
        allowed = set(
            "session_started_at started_at ended_at completed result event_name deck_id local_seat player_name opponent_name result_source format best_of format_source best_of_source".split()
        )
        for key, value in values.items():
            if key not in allowed or value is None:
                continue
            if key in ("session_started_at", "started_at", "deck_id"):
                expression = f"{key}=COALESCE({key},?)"
            elif key == "completed":
                expression = "completed=MAX(completed,?)"
            else:
                expression = f"{key}=?"
            self.db.execute(
                f"UPDATE matches SET {expression},updated_at=? WHERE match_id=?",
                (value, now(), match_id),
            )

    def deck(self, data):
        def cards(values):
            if not isinstance(values, list) or not all(
                isinstance(v, int) and not isinstance(v, bool) for v in values
            ):
                return None
            return dict(sorted(Counter(values).items()))

        main = cards(data.get("deckCards"))
        side = cards(data.get("sideboardCards", []))
        if not main or side is None:
            return None
        main_json, side_json = json.dumps(main, sort_keys=True), json.dumps(side, sort_keys=True)
        key = hashlib.sha256((main_json + "/" + side_json).encode()).hexdigest()
        self.db.execute("INSERT OR IGNORE INTO decks VALUES (?,?,?)", (key, main_json, side_json))
        return key

    def event(self, match_id, kind, payload, event_time, path, line):
        text = json.dumps(clean(payload), ensure_ascii=False, sort_keys=True)
        key = hashlib.sha256((match_id + kind + text).encode()).hexdigest()
        self.db.execute(
            "INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?)",
            (key, match_id, kind, event_time, text, path, line),
        )

    def import_recovered(self, path):
        """Preserve facts read earlier when the original rotating log is no longer present."""
        if not path.exists():
            return
        raw = path.read_bytes()
        data = json.loads(raw)
        source = str(path.resolve())
        self.db.execute(
            "INSERT OR IGNORE INTO sources VALUES (?,?,?,?,?,?)",
            (source, hashlib.sha256(raw).hexdigest(), len(raw), 0, None, now()),
        )
        for row in data["matches"]:
            self.match(
                row["match_id"],
                session_started_at=row["session_started_at"],
                completed=row["completed"],
            )
            self.db.execute(
                "INSERT OR IGNORE INTO match_sources VALUES (?,?)", (row["match_id"], source)
            )
        self.db.commit()

    def import_file(self, path):
        path = Path(path)
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        source = str(path.resolve())
        old = self.db.execute("SELECT sha256 FROM sources WHERE path=?", (source,)).fetchone()
        version = self.db.execute(
            "SELECT version FROM importer_state WHERE path=?", (source,)
        ).fetchone()
        if old and old[0] == digest and version and version[0] == PARSER_VERSION:
            return False
        text = raw.decode("utf-8-sig", errors="replace")
        detail = re.search(r"DETAILED LOGS:\s*(ENABLED|DISABLED)", text)
        startup = re.search(r"Startup Timestamp:([^\r\n]+)", text)
        session = local_date(startup[1]) if startup else None
        self.db.execute(
            "INSERT INTO sources VALUES (?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET sha256=excluded.sha256,bytes=excluded.bytes,detailed=excluded.detailed,session_started_at=excluded.session_started_at,imported_at=excluded.imported_at",
            (
                source,
                digest,
                len(raw),
                int(detail[1] == "ENABLED") if detail else None,
                session,
                now(),
            ),
        )
        # Merge text markers and complete JSON entries in their original order.
        timeline = [(m.start(), "connect", m[1]) for m in MATCH_RE.finditer(text)]
        timeline += [
            (m.start(), "exit", local_date(m[0]))
            for m in re.finditer(r"^[^\r\n]*OnExitMatchScene[^\r\n]*", text, re.M)
        ]
        timeline += [(start, "json", (end, obj)) for start, end, obj in objects(text)]
        timeline.sort(key=lambda item: item[0])
        current, seat, deck = None, None, None
        player_names, player_events, game_decks = {}, {}, {}
        submitted_formats, match_formats = {}, {}
        current_game = 1
        completed = False

        def select_match(match_id):
            nonlocal current, seat, deck, current_game, completed, player_names, player_events, game_decks, match_formats
            if match_id != current:
                current, seat, deck, current_game, completed = match_id, None, None, 1, False
                player_names, player_events, game_decks = {}, {}, {}
                match_formats = submitted_formats.copy()
            self.match(current, session_started_at=session)
            self.db.execute("INSERT OR IGNORE INTO match_sources VALUES (?,?)", (current, source))

        def identity():
            if seat in (1, 2):
                self.match(
                    current,
                    local_seat=seat,
                    player_name=player_names.get(seat),
                    opponent_name=player_names.get(3 - seat),
                    event_name=player_events.get(seat),
                )
                event_name = player_events.get(seat)
                if not event_name:
                    event_name = self.db.execute(
                        "SELECT event_name FROM matches WHERE match_id=?", (current,)
                    ).fetchone()[0]
                metadata = match_formats.get(event_name)
                if metadata and deck:
                    main = self.db.execute(
                        "SELECT main_cards_json FROM decks WHERE deck_id=?", (deck,)
                    ).fetchone()
                    if main and main[0] == metadata[0]:
                        self.match(
                            current,
                            format=metadata[1],
                            format_source=f"{source} | EventSetDeck:{event_name}; composição conferida",
                        )
                # Late identification can resolve a result already stored by an earlier event.
                rows = self.db.execute(
                    "SELECT game_number,winning_team,result_type FROM games WHERE match_id=? AND result IS NULL",
                    (current,),
                ).fetchall()
                for row in rows:
                    value = result_for({"winningTeamId": row[1], "result": row[2]}, seat)
                    if value:
                        self.db.execute(
                            "UPDATE games SET result=?,local_seat=? WHERE match_id=? AND game_number=?",
                            (value, seat, current, row[0]),
                        )

        def save_results(results, event_time, number=None):
            game_results = [
                r for r in results if isinstance(r, dict) and r.get("scope") == "MatchScope_Game"
            ]
            for i, item in enumerate(game_results, 1):
                n = number if len(game_results) == 1 and number else i
                value = result_for(item, seat)
                known_deck = game_decks.get(n)
                self.db.execute(
                    """INSERT INTO games(match_id,game_number,result,winning_team,result_type,reason,local_seat,deck_id,result_source) VALUES (?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(match_id,game_number) DO UPDATE SET
                    result=COALESCE(excluded.result,games.result),
                    winning_team=COALESCE(excluded.winning_team,games.winning_team),
                    result_type=COALESCE(excluded.result_type,games.result_type),
                    reason=COALESCE(excluded.reason,games.reason),
                    local_seat=COALESCE(excluded.local_seat,games.local_seat),
                    deck_id=COALESCE(excluded.deck_id,games.deck_id)""",
                    (
                        current,
                        n,
                        value,
                        item.get("winningTeamId"),
                        item.get("result"),
                        item.get("reason"),
                        seat,
                        known_deck,
                        source,
                    ),
                )
            for item in results:
                if isinstance(item, dict) and item.get("scope") == "MatchScope_Match":
                    value = result_for(item, seat)
                    self.match(
                        current,
                        completed=1,
                        ended_at=event_time,
                        result=value,
                        result_source=source if value else None,
                    )

        for pos, kind, data in timeline:
            if kind == "connect":
                select_match(data)
                continue
            if kind == "exit":
                if current:
                    # This is an exit timestamp, only a fallback for a known completion.
                    row = self.db.execute(
                        "SELECT ended_at FROM matches WHERE match_id=?", (current,)
                    ).fetchone()
                    if completed and not row[0]:
                        self.match(current, ended_at=data)
                continue
            end, wrapper = data
            obj = unwrap(wrapper)
            if not isinstance(obj, dict):
                continue
            selection = selected_deck_format(obj)
            if selection:
                event_name, signature, selected_format = selection
                submitted_formats[event_name] = (signature, selected_format)
            when = timestamp(obj.get("timestamp")) or timestamp(wrapper.get("timestamp"))
            room = obj.get("matchGameRoomStateChangedEvent", {}).get("gameRoomInfo", {})
            config = room.get("gameRoomConfig", {})
            if config.get("matchId"):
                select_match(config["matchId"])
            if current is None:
                continue
            if config:
                player_names.update(
                    {
                        p.get("systemSeatId"): p.get("playerName")
                        for p in config.get("reservedPlayers", [])
                        if isinstance(p, dict)
                    }
                )
                player_events.update(
                    {
                        p.get("systemSeatId"): p.get("eventId")
                        for p in config.get("reservedPlayers", [])
                        if isinstance(p, dict) and p.get("eventId")
                    }
                )
                self.match(current, event_name=config.get("eventId"))
                identity()
            if room.get("stateType") == "MatchGameRoomStateType_Playing":
                self.match(current, started_at=when)
            if obj.get("new") == "MatchCompleted":
                completed = True
                self.match(current, completed=1)
            if completed and "lastLocalActivity" in obj:
                close_times = [
                    timestamp(v.get("time"))
                    for v in obj.get("lastLocalActivity", [])
                    if v.get("type") == "Close"
                ]
                close_times = [v for v in close_times if v]
                if close_times:
                    row = self.db.execute(
                        "SELECT ended_at FROM matches WHERE match_id=?", (current,)
                    ).fetchone()
                    if row[0] is None:
                        self.match(current, ended_at=min(close_times))
            messages = obj.get("greToClientEvent", {}).get("greToClientMessages", [])
            for message in messages:
                if not isinstance(message, dict):
                    continue
                seats = message.get("systemSeatIds", [])
                if len(seats) == 1 and seats[0] in (1, 2):
                    seat = seats[0]
                    identity()
                info = message.get("gameStateMessage", {}).get("gameInfo", {})
                actual_id = info.get("matchID")
                if actual_id and actual_id != current:
                    select_match(actual_id)
                    seat = seats[0] if len(seats) == 1 and seats[0] in (1, 2) else None
                    identity()
                if isinstance(info.get("gameNumber"), int) and info["gameNumber"] > 0:
                    current_game = info["gameNumber"]
                win_condition = info.get("matchWinCondition")
                if win_condition in BEST_OF:
                    self.match(
                        current,
                        best_of=BEST_OF[win_condition],
                        best_of_source=f"gameInfo.matchWinCondition:{win_condition}",
                    )
                deck_message = message.get("connectResp", {}).get("deckMessage")
                if isinstance(deck_message, dict):
                    deck = self.deck(deck_message)
                    if deck:
                        game_decks[current_game] = deck
                        self.match(current, deck_id=deck)
                        identity()
                if info.get("stage") == "GameStage_GameOver" and isinstance(
                    info.get("results"), list
                ):
                    save_results(info["results"], when, info.get("gameNumber"))
                if message.get("type") in (
                    "GREMessageType_GameStateMessage",
                    "GREMessageType_QueuedGameStateMessage",
                    "GREMessageType_ConnectResp",
                ):
                    self.event(
                        current,
                        message.get("type"),
                        message,
                        when,
                        source,
                        text.count("\n", 0, pos) + 1,
                    )
            final = room.get("finalMatchResult", {}).get("resultList")
            if isinstance(final, list):
                save_results(final, when)
                completed = True
                self.match(current, completed=1)
            if room:
                self.event(current, "match_room", room, when, source, text.count("\n", 0, pos) + 1)
        telemetry.enrich(self, timeline, source, session, text, unwrap, timestamp)
        opponent.rebuild(self.db)
        self.db.execute(
            "INSERT INTO importer_state VALUES (?,?) ON CONFLICT(path) DO UPDATE SET version=excluded.version",
            (source, PARSER_VERSION),
        )
        self.db.commit()
        return True

    def summary(self):
        def metrics(table):
            row = self.db.execute(
                f"SELECT COUNT(*), SUM(result='win'), SUM(result='loss'), SUM(result='draw'), SUM(result IS NULL) FROM {table}"
            ).fetchone()
            total, wins, losses, draws, unknown = [v or 0 for v in row]
            return dict(
                total=total,
                wins=wins,
                losses=losses,
                draws=draws,
                unknown=unknown,
                win_rate=round(100 * wins / (wins + losses), 2) if wins + losses else None,
            )

        return {
            "generated_at": now(),
            "timezone": "America/Sao_Paulo (UTC-03:00)",
            "matches": metrics("matches"),
            "games": metrics("games"),
            "completed_matches": self.db.execute(
                "SELECT COUNT(*) FROM matches WHERE completed=1"
            ).fetchone()[0],
            "by_event": [dict(r) for r in self.db.execute("SELECT * FROM performance_by_event")],
            "by_deck": [dict(r) for r in self.db.execute("SELECT * FROM performance_by_deck")],
            "sources": [
                dict(r)
                for r in self.db.execute(
                    "SELECT path,detailed,session_started_at FROM sources ORDER BY path"
                )
            ],
        }

    def export(self, destination):
        destination = Path(destination)
        destination.mkdir(parents=True, exist_ok=True)
        opponent.rebuild(self.db)
        self.db.commit()
        try:
            catalog = telemetry.enrich_cards(self.db)
        except (OSError, sqlite3.Error):
            self.db.rollback()
            catalog = {
                "available": False,
                "reason": "Catálogo local indisponível; metadados já capturados foram preservados.",
            }
        summary = self.summary()
        summary["catalog"] = catalog
        enriched = analytics.dataset(self.db)
        summary["statistics"] = enriched["summary"]
        (destination / "resumo.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        rows = enriched["matches"]
        (destination / "partidas.json").write_text(
            json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        render_dashboard(self.db, destination / "painel.html")
        return summary


def default_paths():
    return arena_paths.game_log_files()


def main():
    parser = argparse.ArgumentParser(description="Importa logs locais do MTG Arena para SQLite.")
    parser.add_argument("logs", nargs="*", type=Path)
    parser.add_argument("--db", type=Path, default=ROOT / "desempenho.sqlite")
    parser.add_argument(
        "--watch", action="store_true", help="Reimporta arquivos alterados ate Ctrl+C."
    )
    parser.add_argument("--interval", type=float, default=15)
    args = parser.parse_args()
    args.db.parent.mkdir(parents=True, exist_ok=True)
    store = Store(args.db)
    if not args.logs:
        store.import_recovered(ROOT / "historico-recuperado.json")
    stats = {}
    print(
        "Coleta local. Encerre com Ctrl+C." if args.watch else "Importando logs locais.", flush=True
    )
    try:
        while True:
            changed = False
            paths = args.logs or default_paths()
            for path in paths:
                try:
                    status = path.stat()
                    fingerprint = (status.st_size, status.st_mtime_ns)
                    if stats.get(str(path)) != fingerprint:
                        # Each file is atomic; a failure cannot leave half an import.
                        with store.db:
                            changed = store.import_file(path) or changed
                        stats[str(path)] = fingerprint
                except OSError as error:
                    print(
                        f"Arquivo indisponivel: {path.name}: {error.__class__.__name__}", flush=True
                    )
            if changed or not args.watch:
                data = store.export(args.db.parent)
                m = data["matches"]
                rate = f"{m['win_rate']}%" if m["win_rate"] is not None else "indisponivel"
                print(
                    f"{m['total']} partidas | {m['wins']} vitorias | {m['losses']} derrotas | {m['unknown']} sem resultado | taxa {rate}",
                    flush=True,
                )
                if paths and not any(s["detailed"] == 1 for s in data["sources"]):
                    print("Ative Logs detalhados na Conta do Arena e reinicie o jogo.", flush=True)
            if not args.watch:
                break
            time.sleep(max(args.interval, 1))
    except KeyboardInterrupt:
        print("Coleta encerrada. Dados preservados.")
    finally:
        store.db.close()


if __name__ == "__main__":
    main()
