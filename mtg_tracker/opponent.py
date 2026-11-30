"""Cartas adversárias observadas: informação visível e quantidades conservadoras."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import re
import sqlite3
from . import arena_paths

ALGORITHM_VERSION = 1
CARD_TYPES = {"GameObjectType_Card", "GameObjectType_SplitCard", "GameObjectType_RevealedCard"}


def migrate(db):
    db.executescript(
        """
    CREATE TABLE IF NOT EXISTS opponent_observed_cards (
      match_id TEXT NOT NULL REFERENCES matches(match_id), game_number INTEGER NOT NULL,
      card_key TEXT NOT NULL, arena_id INTEGER NOT NULL, origin TEXT NOT NULL,
      min_copies INTEGER NOT NULL CHECK(min_copies>=1), first_seen TEXT, last_seen TEXT,
      evidence_event_id TEXT REFERENCES events(event_id),
      PRIMARY KEY(match_id,game_number,card_key,origin));
    CREATE TABLE IF NOT EXISTS opponent_scan_state (
      match_id TEXT PRIMARY KEY REFERENCES matches(match_id), fingerprint TEXT NOT NULL,
      algorithm_version INTEGER NOT NULL, scanned_at TEXT NOT NULL);
    """
    )


class Catalog:
    def __init__(self):
        paths = arena_paths.catalog_candidates()
        self.path = paths[0] if paths else None
        self.signature = self.path.name if self.path else "catalog-unavailable"
        self.db, self.cache = None, {}

    def resolve(self, arena_id):
        if arena_id in self.cache:
            return self.cache[arena_id]
        result = {"card_key": "arena:" + str(arena_id), "arena_id": arena_id, "is_token": False}
        try:
            if self.path and self.db is None:
                self.db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
                self.db.row_factory = sqlite3.Row
            row = (
                self.db.execute("SELECT * FROM Cards WHERE GrpId=? LIMIT 1", (arena_id,)).fetchone()
                if self.db
                else None
            )
            if row:
                result["is_token"] = bool(row["IsToken"])
                linked = [int(v) for v in re.findall(r"\d+", str(row["LinkedFaceGrpIds"] or ""))]
                faces = [row]
                for face in linked:
                    other = self.db.execute(
                        "SELECT * FROM Cards WHERE GrpId=? LIMIT 1", (face,)
                    ).fetchone()
                    if other:
                        faces.append(other)
                primary = min(faces, key=lambda r: (not bool(r["IsPrimaryCard"]), r["GrpId"]))
                title = primary["InterchangeableTitleId"] or primary["TitleId"]
                if type(title) is int and title > 0:
                    result = {
                        "card_key": f"title:{title}:rebalanced:{int(bool(primary['IsRebalanced']))}",
                        "arena_id": primary["GrpId"],
                        "is_token": bool(row["IsToken"]),
                    }
        except (OSError, sqlite3.Error, KeyError, ValueError):
            pass
        self.cache[arena_id] = result
        return result

    def close(self):
        if self.db:
            self.db.close()


def details(annotation):
    return {v.get("key"): v.get("valueInt32", []) for v in annotation.get("details", [])}


class ObservedGame:
    def __init__(self, local_seat, resolve):
        self.local_seat, self.resolve = local_seat, resolve
        self.objects, self.zones, self.parents = {}, {}, {}
        self.records, self.witnesses, self.generated = {}, {}, set()
        self.sequence = 0

    def root(self, value):
        path = []
        while value in self.parents and self.parents[value] != value:
            path.append(value)
            value = self.parents[value]
        for item in path:
            self.parents[item] = value
        return value

    def union(self, old, new):
        a, b = self.root(old), self.root(new)
        if a != b:
            self.parents[b] = a

    def visible(self, obj):
        return obj.get("visibility") == "Visibility_Public" or (
            obj.get("visibility") == "Visibility_Private"
            and self.local_seat in obj.get("viewers", [])
        )

    def eligible(self, obj):
        return (
            obj.get("ownerSeatId") == 3 - self.local_seat
            and obj.get("type") in CARD_TYPES
            and self.visible(obj)
        )

    def update(self, state, event_id, when):
        self.sequence += 1
        annotations = state.get("annotations", []) + state.get("persistentAnnotations", [])
        for annotation in annotations:
            kinds = annotation.get("type", [])
            values = details(annotation)
            if "AnnotationType_ObjectIdChanged" in kinds:
                old, new = values.get("orig_id", []), values.get("new_id", [])
                if old and new:
                    self.union(old[0], new[0])
            if "AnnotationType_CopiedObject" in kinds or any("Conjur" in str(t) for t in kinds):
                self.generated.update(annotation.get("affectedIds", []))
        if state.get("type") == "GameStateType_Full":
            self.objects, self.zones = {}, {}
        for zone in state.get("zones", []):
            zid = zone.get("zoneId")
            if zid is not None:
                # Zone updates describe the current repeated membership. Omitted means empty.
                self.zones[zid] = {
                    **self.zones.get(zid, {}),
                    **zone,
                    "objectInstanceIds": zone.get("objectInstanceIds", []),
                }
        for incoming in state.get("gameObjects", []):
            iid = incoming.get("instanceId")
            if iid is None:
                continue
            previous = self.objects.get(iid, {})
            obj = {**previous, **incoming}
            if "visibility" in incoming:
                obj["viewers"] = incoming.get("viewers", [])
            self.objects[iid] = obj
            if incoming.get("isCopy") or incoming.get("isConjured"):
                self.generated.add(iid)
        for iid in state.get("diffDeletedInstanceIds", []):
            self.objects.pop(iid, None)
        for iid, obj in self.objects.items():
            if not self.eligible(obj):
                continue
            cid = obj.get("grpId")
            if cid is None:
                cid = obj.get("overlayGrpId")
            if type(cid) is not int or cid <= 0:
                continue
            info = self.resolve(cid)
            if info.get("is_token"):
                continue
            if iid not in self.records:
                self.records[iid] = {
                    **info,
                    "first_seen": when,
                    "last_seen": when,
                    "sequence": self.sequence,
                    "event": event_id,
                }
            else:
                self.records[iid]["last_seen"] = when or self.records[iid]["last_seen"]
        active = set()
        for zone in self.zones.values():
            for iid in zone.get("objectInstanceIds", []):
                obj = self.objects.get(iid, {})
                if (
                    iid in self.records
                    and self.eligible(obj)
                    and obj.get("type") != "GameObjectType_RevealedCard"
                ):
                    # An obsolete membership in another zone cannot prove another copy.
                    if obj.get("zoneId") is None or obj.get("zoneId") == zone.get("zoneId"):
                        active.add(iid)
        if active:
            self.witnesses.setdefault(frozenset(active), (event_id, when))

    def rows(self):
        physical = defaultdict(list)
        for iid, record in self.records.items():
            physical[self.root(iid)].append(record)
        generated = {self.root(v) for v in self.generated}
        grouped = {}
        by_root = {}
        for root, records in physical.items():
            first = min(records, key=lambda r: r["sequence"])
            origin = "generated_or_copied" if root in generated else "observed"
            k = (first["card_key"], origin)
            by_root[root] = k
            times = [r["first_seen"] for r in records if r["first_seen"]]
            lasts = [r["last_seen"] for r in records if r["last_seen"]]
            entry = grouped.setdefault(
                k,
                {
                    "card_key": k[0],
                    "arena_id": first["arena_id"],
                    "origin": origin,
                    "min_copies": 1,
                    "first_seen": min(times) if times else None,
                    "last_seen": max(lasts) if lasts else None,
                    "evidence_event_id": first["event"],
                },
            )
            if times:
                entry["first_seen"] = min([entry["first_seen"] or min(times), *times])
            if lasts:
                entry["last_seen"] = max([entry["last_seen"] or max(lasts), *lasts])
        # Resolve all aliases after the entire history, including late identity-change events.
        for witness, (event_id, when) in self.witnesses.items():
            roots = {self.root(iid) for iid in witness}
            counts = Counter(by_root[root] for root in roots if root in by_root)
            for k, n in counts.items():
                if n > grouped[k]["min_copies"]:
                    grouped[k]["min_copies"] = n
                    grouped[k]["evidence_event_id"] = event_id
        return list(grouped.values())


def rebuild(db, match_ids=None, resolve=None):
    catalog = Catalog()
    resolver = resolve or catalog.resolve
    changed = 0
    try:
        matches = list(
            db.execute("SELECT match_id,local_seat,best_of FROM matches WHERE local_seat IN (1,2)")
        )
        for match in matches:
            mid, seat, best_of = match
            if match_ids is not None and mid not in match_ids:
                continue
            identities = list(
                db.execute(
                    "SELECT event_id FROM events WHERE match_id=? AND kind LIKE 'GREMessageType_%' ORDER BY event_id",
                    (mid,),
                )
            )
            fingerprint = hashlib.sha256(
                json.dumps(
                    [
                        ALGORITHM_VERSION,
                        catalog.signature,
                        seat,
                        best_of,
                        [r[0] for r in identities],
                    ]
                ).encode()
            ).hexdigest()
            old = db.execute(
                "SELECT fingerprint FROM opponent_scan_state WHERE match_id=?", (mid,)
            ).fetchone()
            if old and old[0] == fingerprint:
                continue
            events = list(
                db.execute(
                    """SELECT event_id,payload_json,event_time,source_line,rowid FROM events
                WHERE match_id=? AND kind LIKE 'GREMessageType_%'
                ORDER BY event_time,source_line,rowid""",
                    (mid,),
                )
            )
            games = {}
            number = 1 if best_of == 1 else None
            pending = []
            for eid, payload, when, line, rowid in events:
                obj = json.loads(payload)
                state = obj.get("gameStateMessage", {})
                if not state:
                    continue
                info = state.get("gameInfo", {})
                actual = info.get("gameNumber")
                if type(actual) is int and actual > 0:
                    number = actual
                if number is None:
                    pending.append((state, eid, when))
                    continue
                game = games.setdefault(number, ObservedGame(seat, resolver))
                for previous in pending:
                    game.update(*previous)
                pending.clear()
                game.update(state, eid, when)
            db.execute("DELETE FROM opponent_observed_cards WHERE match_id=?", (mid,))
            for number, game in games.items():
                for row in game.rows():
                    db.execute(
                        "INSERT INTO opponent_observed_cards VALUES (?,?,?,?,?,?,?,?,?)",
                        (
                            mid,
                            number,
                            row["card_key"],
                            row["arena_id"],
                            row["origin"],
                            row["min_copies"],
                            row["first_seen"],
                            row["last_seen"],
                            row["evidence_event_id"],
                        ),
                    )
            db.execute(
                "INSERT INTO opponent_scan_state VALUES (?,?,?,?) ON CONFLICT(match_id) DO UPDATE SET fingerprint=excluded.fingerprint,algorithm_version=excluded.algorithm_version,scanned_at=excluded.scanned_at",
                (mid, fingerprint, ALGORITHM_VERSION, datetime.now(timezone.utc).isoformat()),
            )
            changed += 1
        return changed
    finally:
        catalog.close()
