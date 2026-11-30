"""Metadados de decks, reconstrução dos jogos e snapshots do Arena."""

import copy
import hashlib
import json
import re
import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from . import opponent
from . import arena_paths


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def key(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def migrate(db):
    db.executescript(
        """
    CREATE TABLE IF NOT EXISTS logical_decks (
      logical_id TEXT PRIMARY KEY, account_id TEXT, arena_deck_id TEXT,
      name TEXT NOT NULL, source TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS deck_versions (
      version_id TEXT PRIMARY KEY, logical_id TEXT NOT NULL REFERENCES logical_decks(logical_id),
      composition_id TEXT NOT NULL REFERENCES decks(deck_id), name TEXT NOT NULL,
      created_at TEXT, UNIQUE(logical_id,composition_id));
    CREATE TABLE IF NOT EXISTS deck_version_tags (
      version_id TEXT NOT NULL REFERENCES deck_versions(version_id), tag TEXT NOT NULL,
      PRIMARY KEY(version_id,tag));
    CREATE TABLE IF NOT EXISTS deck_name_updates (
      logical_id TEXT PRIMARY KEY REFERENCES logical_decks(logical_id),
      name TEXT NOT NULL, event_time TEXT NOT NULL,
      source_path TEXT NOT NULL, source_position INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS cards (
      arena_id INTEGER PRIMARY KEY, name_pt TEXT, name_en TEXT, colors_json TEXT,
      types_json TEXT, mana_cost TEXT, catalog_version TEXT);
    CREATE TABLE IF NOT EXISTS game_decisions (
      decision_id TEXT PRIMARY KEY, match_id TEXT NOT NULL REFERENCES matches(match_id),
      game_number INTEGER NOT NULL, decision_type TEXT NOT NULL, request_id TEXT,
      decision TEXT NOT NULL, event_time TEXT, source_path TEXT, source_position INTEGER);
    CREATE TABLE IF NOT EXISTS rank_snapshots (
      snapshot_id TEXT PRIMARY KEY, account_id TEXT, season_ordinal INTEGER,
      rank_class TEXT, level INTEGER, step INTEGER, wins INTEGER, losses INTEGER,
      event_time TEXT, session_started_at TEXT, observed_at TEXT NOT NULL,
      source_path TEXT, source_position INTEGER, match_id TEXT REFERENCES matches(match_id));
    """
    )
    additions = {
        "matches": {
            "account_id": "TEXT",
            "deck_version_id": "TEXT REFERENCES deck_versions(version_id)",
            "season_ordinal": "INTEGER",
            "ranked": "INTEGER",
            "result_reason": "TEXT",
        },
        "games": {
            "deck_version_id": "TEXT REFERENCES deck_versions(version_id)",
            "on_play": "INTEGER",
            "mulligans": "INTEGER",
            "last_turn": "INTEGER",
            "started_at": "TEXT",
            "ended_at": "TEXT",
            "context_complete": "INTEGER",
            "context_source": "TEXT",
        },
    }
    for table, columns in additions.items():
        existing = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        for column, definition in columns.items():
            if column not in existing:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    db.execute("CREATE INDEX IF NOT EXISTS matches_version_idx ON matches(deck_version_id)")
    db.execute("CREATE INDEX IF NOT EXISTS games_match_idx ON games(match_id)")
    opponent.migrate(db)
    db.execute("PRAGMA user_version=6")
    db.commit()


def name_time(value):
    try:
        parsed = datetime.fromisoformat(str(value).strip('"').replace("Z", "+00:00"))
        return (
            parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")
            if parsed.tzinfo
            else None
        )
    except (ValueError, TypeError):
        return None


def remember_deck_name(db, logical_id, name, when, source, position):
    if not isinstance(name, str) or not name.strip() or not when:
        return
    db.execute(
        """INSERT INTO deck_name_updates VALUES (?,?,?,?,?)
        ON CONFLICT(logical_id) DO UPDATE SET name=excluded.name,event_time=excluded.event_time,
        source_path=excluded.source_path,source_position=excluded.source_position
        WHERE excluded.event_time>deck_name_updates.event_time""",
        (logical_id, name, when, source, position),
    )


def apply_deck_names(db):
    for row in db.execute("SELECT logical_id,name FROM deck_name_updates").fetchall():
        db.execute("UPDATE logical_decks SET name=? WHERE logical_id=?", (row[1], row[0]))
        db.execute("UPDATE deck_versions SET name=? WHERE logical_id=?", (row[1], row[0]))


def submitted_metadata(obj):
    event, summary, deck = obj.get("EventName"), obj.get("Summary"), obj.get("Deck")
    if not event or not isinstance(summary, dict) or not isinstance(deck, dict):
        return None
    main = Counter()
    for card in deck.get("MainDeck", []):
        if (
            not isinstance(card, dict)
            or type(card.get("cardId")) is not int
            or type(card.get("quantity")) is not int
            or card["quantity"] <= 0
        ):
            return None
        main[card["cardId"]] += card["quantity"]
    if not main:
        return None
    return event, {
        "signature": json.dumps(dict(sorted(main.items())), sort_keys=True),
        "arena_id": summary.get("DeckId"),
        "name": summary.get("Name"),
        "name_time": name_time(
            next(
                (
                    a.get("value")
                    for a in summary.get("Attributes", [])
                    if a.get("name") == "LastPlayed"
                ),
                None,
            )
        ),
        "format": next(
            (a.get("value") for a in summary.get("Attributes", []) if a.get("name") == "Format"),
            None,
        ),
    }


class Game:
    def __init__(self, number):
        self.number, self.state = number, {}
        self.full, self.first_player, self.last_turn = False, None, None
        self.started, self.ended, self.deck = None, None, None
        self.initial_mulligan, self.accepted = False, False
        self.mulligan_decisions = {}
        self.complete = False

    def update(self, incoming, when):
        if incoming.get("type") == "GameStateType_Full":
            self.state = copy.deepcopy(incoming)
            self.full = True
            self.started = self.started or when
        else:
            for name, value in incoming.items():
                if name in ("players", "gameObjects", "zones"):
                    identifier = {
                        "players": "systemSeatNumber",
                        "gameObjects": "instanceId",
                        "zones": "zoneId",
                    }[name]
                    records = {v.get(identifier): v for v in self.state.get(name, [])}
                    for record in value:
                        rid = record.get(identifier)
                        records[rid] = {**records.get(rid, {}), **copy.deepcopy(record)}
                    self.state[name] = list(records.values())
                elif isinstance(value, dict):
                    self.state[name] = {**self.state.get(name, {}), **copy.deepcopy(value)}
                else:
                    self.state[name] = copy.deepcopy(value)
            deleted = set(incoming.get("diffDeletedInstanceIds", []))
            if deleted:
                self.state["gameObjects"] = [
                    v
                    for v in self.state.get("gameObjects", [])
                    if v.get("instanceId") not in deleted
                ]
        turn = self.state.get("turnInfo", {})
        if type(turn.get("turnNumber")) is int and turn["turnNumber"] > 0:
            self.last_turn = max(self.last_turn or 0, turn["turnNumber"])
            if (
                self.first_player is None
                and turn["turnNumber"] == 1
                and turn.get("activePlayer") in (1, 2)
            ):
                self.first_player = turn["activePlayer"]
        if incoming.get("gameInfo", {}).get("stage") == "GameStage_GameOver":
            self.complete = True
            self.ended = self.ended or when

    @property
    def mulligans(self):
        if not (self.full and self.initial_mulligan and self.accepted):
            return None
        return sum(v == "MulliganOption_Mulligan" for v in self.mulligan_decisions.values())


class Enricher:
    def __init__(self, store, source, session, unwrap, timestamp):
        self.store, self.db, self.source, self.session = store, store.db, source, session
        self.unwrap, self.timestamp = unwrap, timestamp
        self.mid, self.seat, self.account = None, None, None
        self.players, self.selected, self.match_selected = {}, {}, {}
        self.games, self.number, self.logical = {}, 1, None
        self.pending_deck = None
        self.pending_rank, self.previous_rank, self.latest_rank = [], None, None
        self.completed_ranked = []
        self.rank_completions = set()
        self.renames = []

    def game(self):
        return self.games.setdefault(self.number, Game(self.number))

    def select(self, mid):
        if mid != self.mid:
            self.flush()
            self.mid, self.seat, self.players, self.games, self.number, self.logical = (
                mid,
                None,
                {},
                {},
                1,
                None,
            )
            self.pending_deck = None
            self.match_selected = self.selected.copy()

    def identity(self):
        if not self.mid or self.seat not in (1, 2):
            return
        player = self.players.get(self.seat, {})
        account = player.get("userId")
        if account:
            if self.account and self.account != account:
                self.previous_rank, self.latest_rank, self.completed_ranked = None, None, []
            self.account = account
            self.db.execute("UPDATE matches SET account_id=? WHERE match_id=?", (account, self.mid))
        if self.account:
            for obj, when, pos in self.pending_rank:
                self.rank(obj, when, pos)
            self.pending_rank.clear()
        row = self.db.execute(
            "SELECT event_name FROM matches WHERE match_id=?", (self.mid,)
        ).fetchone()
        event = player.get("eventId") or (row[0] if row else None)
        ranked = (
            1
            if event and "ladder" in event.lower()
            else (0 if event and "play" in event.lower() else None)
        )
        if ranked is not None:
            self.db.execute("UPDATE matches SET ranked=? WHERE match_id=?", (ranked, self.mid))
        if self.latest_rank and self.latest_rank.get("constructedSeasonOrdinal") is not None:
            self.db.execute(
                "UPDATE matches SET season_ordinal=? WHERE match_id=?",
                (self.latest_rank["constructedSeasonOrdinal"], self.mid),
            )
        meta = self.match_selected.get(event)
        for game in self.games.values():
            if not game.deck:
                continue
            composition = self.db.execute(
                "SELECT main_cards_json FROM decks WHERE deck_id=?", (game.deck,)
            ).fetchone()
            matching = meta and composition and meta["signature"] == composition[0]
            if matching:
                logical_id = key([self.account or "unknown", meta.get("arena_id") or game.deck])
                name = meta.get("name") or "Deck " + game.deck[:8]
                self.db.execute(
                    """INSERT INTO logical_decks VALUES (?,?,?,?,?) ON CONFLICT(logical_id)
                    DO UPDATE SET name=excluded.name,source=excluded.source""",
                    (
                        logical_id,
                        self.account,
                        meta.get("arena_id"),
                        name,
                        "capturado:EventSetDeck",
                    ),
                )
                self.logical = logical_id
                remember_deck_name(
                    self.db,
                    logical_id,
                    name,
                    meta.get("name_time"),
                    self.source,
                    meta.get("name_position", 0),
                )
            elif self.logical:
                logical_id = self.logical
                name = self.db.execute(
                    "SELECT name FROM logical_decks WHERE logical_id=?", (logical_id,)
                ).fetchone()[0]
            else:
                # No attribution to a similarly named deck without composition evidence.
                logical_id = key([self.account or "unknown", "composition", game.deck])
                name = "Deck " + game.deck[:8]
                self.db.execute(
                    "INSERT OR IGNORE INTO logical_decks VALUES (?,?,?,?,?)",
                    (logical_id, self.account, None, name, "derivado:composição"),
                )
            version = key([logical_id, game.deck])
            self.db.execute(
                """INSERT INTO deck_versions VALUES (?,?,?,?,?) ON CONFLICT(version_id)
                DO UPDATE SET name=excluded.name""",
                (version, logical_id, game.deck, name, self.session),
            )
            self.ensure_game(game.number)
            self.db.execute(
                "UPDATE games SET deck_version_id=?,deck_id=? WHERE match_id=? AND game_number=?",
                (version, game.deck, self.mid, game.number),
            )
            if game.number == 1:
                self.db.execute(
                    "UPDATE matches SET deck_version_id=?,deck_id=? WHERE match_id=?",
                    (version, game.deck, self.mid),
                )

    def ensure_game(self, number):
        self.db.execute(
            "INSERT OR IGNORE INTO games(match_id,game_number) VALUES (?,?)", (self.mid, number)
        )

    def flush(self):
        if not self.mid:
            return
        self.identity()
        for game in self.games.values():
            self.ensure_game(game.number)
            on_play = (
                int(game.first_player == self.seat)
                if game.first_player is not None and self.seat in (1, 2)
                else None
            )
            values = (
                on_play,
                game.mulligans,
                game.last_turn,
                game.started,
                game.ended,
                int(game.full),
                self.source,
                self.mid,
                game.number,
            )
            self.db.execute(
                """UPDATE games SET on_play=COALESCE(?,on_play),mulligans=COALESCE(?,mulligans),
                last_turn=MAX(COALESCE(last_turn,0),COALESCE(?,0)),
                started_at=COALESCE(started_at,?),ended_at=COALESCE(ended_at,?),
                context_complete=MAX(COALESCE(context_complete,0),?),context_source=?
                WHERE match_id=? AND game_number=?""",
                values,
            )
            self.db.execute(
                "UPDATE games SET last_turn=NULL WHERE match_id=? AND game_number=? AND last_turn=0",
                (self.mid, game.number),
            )

    def rank(self, obj, when, pos):
        if not self.account:
            self.pending_rank.append((obj, when, pos))
            return
        season = obj.get("constructedSeasonOrdinal")
        wins, losses = obj.get("constructedMatchesWon"), obj.get("constructedMatchesLost")
        if type(wins) is not int or type(losses) is not int or season is None:
            return
        matched = None
        previous = self.previous_rank
        if (
            previous
            and previous.get("constructedSeasonOrdinal") == season
            and len(self.completed_ranked) == 1
        ):
            mid, result = self.completed_ranked[0]
            delta = (
                wins - previous["constructedMatchesWon"],
                losses - previous["constructedMatchesLost"],
            )
            if (result == "win" and delta == (1, 0)) or (result == "loss" and delta == (0, 1)):
                matched = mid
        data = [
            self.account,
            season,
            obj.get("constructedClass"),
            obj.get("constructedLevel"),
            obj.get("constructedStep"),
            wins,
            losses,
        ]
        sid = key([self.session, data])
        self.db.execute(
            """INSERT INTO rank_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(snapshot_id) DO UPDATE SET match_id=COALESCE(excluded.match_id,rank_snapshots.match_id)""",
            (sid, *data, when, self.session, utc_now(), self.source, pos, matched),
        )
        self.previous_rank, self.latest_rank = obj, obj
        self.completed_ranked.clear()

    def complete(self):
        if not self.mid or self.mid in self.rank_completions:
            return
        row = self.db.execute(
            "SELECT ranked,result FROM matches WHERE match_id=?", (self.mid,)
        ).fetchone()
        if row and row[0] == 1 and row[1] in ("win", "loss", "draw"):
            self.completed_ranked.append((self.mid, row[1]))
            self.rank_completions.add(self.mid)

    def run(self, timeline, text):
        for pos, kind, data in timeline:
            if kind == "connect":
                self.select(data)
                continue
            if kind != "json":
                continue
            wrapper = data[1]
            obj = self.unwrap(wrapper)
            if not isinstance(obj, dict):
                continue
            when = self.timestamp(obj.get("timestamp")) or self.timestamp(wrapper.get("timestamp"))
            # Only a successful response confirms a rename; a request can fail.
            prefix = text[max(0, pos - 250) : pos]
            response = re.search(
                r"\[UnityCrossThreadLogger\](\d{1,2}/\d{1,2}/\d{4} \d{1,2}:\d{2}:\d{2}(?: [AP]M)?)\s*<== DeckUpsertDeckV3\([^\r\n]+\)\s*$",
                prefix,
            )
            if response and isinstance(obj.get("DeckId"), str) and isinstance(obj.get("Name"), str):
                for fmt in ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S"):
                    try:
                        date = datetime.strptime(response[1], fmt).replace(
                            tzinfo=timezone(timedelta(hours=-3))
                        )
                        self.renames.append(
                            (
                                obj["DeckId"],
                                obj["Name"],
                                name_time(date.isoformat()),
                                self.account,
                                pos,
                            )
                        )
                        break
                    except ValueError:
                        continue
            selection = submitted_metadata(obj)
            if selection:
                selection[1]["name_position"] = pos
                self.selected[selection[0]] = selection[1]
            if "constructedClass" in obj and "constructedMatchesWon" in obj:
                self.rank(obj, when, pos)
            room = obj.get("matchGameRoomStateChangedEvent", {}).get("gameRoomInfo", {})
            config = room.get("gameRoomConfig", {})
            if config.get("matchId"):
                self.select(config["matchId"])
            if not self.mid:
                continue
            for p in config.get("reservedPlayers", []):
                self.players[p.get("systemSeatId")] = p
            self.identity()
            typ = obj.get("type")
            if typ == "ClientMessageType_MulliganResp":
                game = self.game()
                decision = obj.get("mulliganResp", {}).get("decision")
                if decision in ("MulliganOption_AcceptHand", "MulliganOption_Mulligan"):
                    game.mulligan_decisions[
                        str(obj.get("respId", obj.get("gameStateId", key(obj))))
                    ] = decision
                    game.accepted = game.accepted or decision == "MulliganOption_AcceptHand"
                    request_id = str(obj.get("respId", obj.get("gameStateId", key(obj))))
                    self.db.execute(
                        "INSERT OR IGNORE INTO game_decisions VALUES (?,?,?,?,?,?,?,?,?)",
                        (
                            key([self.mid, self.number, request_id, decision]),
                            self.mid,
                            self.number,
                            "mulligan",
                            request_id,
                            decision,
                            when,
                            self.source,
                            pos,
                        ),
                    )
            if typ == "ClientMessageType_SubmitDeckResp":
                if self.games and self.game().complete:
                    self.number += 1
                deck = self.store.deck(obj.get("submitDeckResp", {}).get("deck", {}))
                if deck:
                    self.game().deck = deck
            for message in obj.get("greToClientEvent", {}).get("greToClientMessages", []):
                state = message.get("gameStateMessage", {})
                info = state.get("gameInfo", {})
                if info.get("matchID"):
                    self.select(info["matchID"])
                seats = message.get("systemSeatIds", [])
                if len(seats) == 1 and seats[0] in (1, 2):
                    self.seat = seats[0]
                if type(info.get("gameNumber")) is int and info["gameNumber"] > 0:
                    old_number = self.number
                    self.number = info["gameNumber"]
                    if self.number != old_number:
                        provisional = self.games.get(old_number)
                        if (
                            provisional
                            and not provisional.state
                            and not provisional.mulligan_decisions
                            and not provisional.initial_mulligan
                        ):
                            self.pending_deck = provisional.deck
                            del self.games[old_number]
                        if self.pending_deck:
                            self.game().deck = self.pending_deck
                            self.pending_deck = None
                deck_message = message.get("connectResp", {}).get("deckMessage")
                if isinstance(deck_message, dict):
                    deck = self.store.deck(deck_message)
                    if deck:
                        if self.games and self.game().complete:
                            self.pending_deck = deck
                        else:
                            self.game().deck = deck
                if state:
                    self.game().update(state, when)
                if message.get("type") == "GREMessageType_MulliganReq" and self.seat in seats:
                    game = self.game()
                    # The first request belongs to a complete captured opening sequence.
                    if game.full and not game.mulligan_decisions and not game.last_turn:
                        game.initial_mulligan = True
                self.identity()
                for result in info.get("results", []):
                    if result.get("scope") == "MatchScope_Match":
                        self.db.execute(
                            "UPDATE matches SET result_reason=? WHERE match_id=?",
                            (result.get("reason"), self.mid),
                        )
                        self.complete()
            for result in room.get("finalMatchResult", {}).get("resultList", []):
                if result.get("scope") == "MatchScope_Match":
                    self.db.execute(
                        "UPDATE matches SET result_reason=? WHERE match_id=?",
                        (result.get("reason"), self.mid),
                    )
                    self.complete()
        self.flush()
        for arena_id, name, when, account, pos in self.renames:
            account = account or self.account
            owners = {
                r[0]
                for r in self.db.execute(
                    "SELECT account_id FROM logical_decks WHERE arena_deck_id=? AND account_id IS NOT NULL",
                    (arena_id,),
                )
            }
            if not account and len(owners) == 1:
                account = next(iter(owners))
            if not account and len(owners) > 1:
                continue
            for row in self.db.execute(
                "SELECT logical_id FROM logical_decks WHERE arena_deck_id=? AND (account_id=? OR account_id IS NULL)",
                (arena_id, account),
            ).fetchall():
                remember_deck_name(self.db, row[0], name, when, self.source, pos)
        apply_deck_names(self.db)


def enrich(store, timeline, source, session, text, unwrap, timestamp):
    Enricher(store, source, session, unwrap, timestamp).run(timeline, text)


def catalog_candidates():
    return arena_paths.catalog_candidates()


def enrich_cards(db, catalog=None):
    paths = [Path(catalog)] if catalog else catalog_candidates()
    if not paths:
        return {"available": False, "reason": "Catálogo local não encontrado"}
    path = paths[0]
    version = path.name + "|original-locale-v2"
    ids = set()
    for row in db.execute("SELECT main_cards_json,side_cards_json FROM decks"):
        for section in row:
            ids.update(int(v) for v in json.loads(section))
    ids.update(r[0] for r in db.execute("SELECT DISTINCT arena_id FROM opponent_observed_cards"))
    existing = {
        r[0] for r in db.execute("SELECT arena_id FROM cards WHERE catalog_version=?", (version,))
    }
    pending = ids - existing
    if not pending:
        return {"available": True, "cards": len(ids), "catalog": version}
    catalog_db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    catalog_db.row_factory = sqlite3.Row
    try:
        enums = {}
        for row in catalog_db.execute(
            """SELECT e.Type,e.Value,l.Loc FROM Enums e
            LEFT JOIN Localizations_ptBR l ON l.LocId=e.LocId AND l.Formatted=1
            WHERE e.Type IN ('Color','CardType')"""
        ):
            enums[(row[0], str(row[1]))] = row[2]

        def name(loc_id, lang):
            # The larger Formatted value is a search-folded spelling without accents.
            row = catalog_db.execute(
                f"SELECT Loc FROM Localizations_{lang} WHERE LocId=? ORDER BY Formatted ASC LIMIT 1",
                (loc_id,),
            ).fetchone()
            return row[0] if row else None

        for cid in pending:
            row = catalog_db.execute("SELECT * FROM Cards WHERE GrpId=? LIMIT 1", (cid,)).fetchone()
            if not row:
                continue
            colors = [
                int(v)
                for v in str(row["Colors"] or "").split(",")
                if v.isdigit() and 1 <= int(v) <= 5
            ]
            types = [enums.get(("CardType", v), v) for v in str(row["Types"] or "").split(",") if v]
            db.execute(
                """INSERT INTO cards VALUES (?,?,?,?,?,?,?) ON CONFLICT(arena_id) DO UPDATE SET
                name_pt=excluded.name_pt,name_en=excluded.name_en,colors_json=excluded.colors_json,
                types_json=excluded.types_json,mana_cost=excluded.mana_cost,catalog_version=excluded.catalog_version""",
                (
                    cid,
                    name(row["TitleId"], "ptBR"),
                    name(row["TitleId"], "enUS"),
                    json.dumps(colors),
                    json.dumps(types, ensure_ascii=False),
                    row["OldSchoolManaText"],
                    version,
                ),
            )
        db.commit()
        return {"available": True, "cards": len(ids), "catalog": version}
    finally:
        catalog_db.close()
