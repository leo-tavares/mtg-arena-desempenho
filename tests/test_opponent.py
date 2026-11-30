import json
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

from test_evolution import Fixture
from mtg_tracker import analytics
from mtg_tracker.opponent import ObservedGame, rebuild


def resolver(cid):
    return {"card_key": "card:" + str(cid), "arena_id": cid, "is_token": False}


def card(iid, cid=10, owner=1, visibility="Visibility_Public", zone=28, **extra):
    return {
        "instanceId": iid,
        "grpId": cid,
        "overlayGrpId": cid,
        "ownerSeatId": owner,
        "controllerSeatId": owner,
        "type": "GameObjectType_Card",
        "visibility": visibility,
        "zoneId": zone,
        **extra,
    }


def state(objects, ids=None, **extra):
    return {
        "type": "GameStateType_Full",
        "gameObjects": objects,
        "zones": [
            {
                "zoneId": 28,
                "objectInstanceIds": ids if ids is not None else [o["instanceId"] for o in objects],
            }
        ],
        **extra,
    }


class ObservationTests(unittest.TestCase):
    def test_catalog_token_flag_excludes_card_shaped_token(self):
        g = ObservedGame(
            2, lambda cid: {"card_key": str(cid), "arena_id": cid, "is_token": cid == 10}
        )
        g.update(state([card(1, 10), card(2, 20)]), "tokens", None)
        self.assertEqual([r["arena_id"] for r in g.rows()], [20])

    def test_public_private_owner_hidden_tokens_and_abilities(self):
        g = ObservedGame(2, resolver)
        objects = [
            card(1),
            card(2, 20, visibility="Visibility_Private", viewers=[2]),
            card(3, 30, visibility="Visibility_Private", viewers=[1]),
            card(4, 0, overlayGrpId=999),
            card(5, 40, owner=2, controllerSeatId=1),
            card(6, 50, controllerSeatId=2),
            card(7, 60, type="GameObjectType_Token"),
            card(8, 70, type="GameObjectType_Ability"),
            card(
                9,
                80,
                type="GameObjectType_RevealedCard",
                visibility="Visibility_Private",
                viewers=[2],
            ),
        ]
        g.update(state(objects), "event1", None)
        rows = g.rows()
        self.assertEqual({r["arena_id"] for r in rows}, {10, 20, 50, 80})
        self.assertTrue(all(r["min_copies"] == 1 for r in rows))

    def test_changes_of_zone_and_late_alias_do_not_inflate(self):
        g = ObservedGame(2, resolver)
        g.update(state([card(1), card(2)]), "before_alias", None)
        g.update(
            {
                "type": "GameStateType_Diff",
                "annotations": [
                    {
                        "type": ["AnnotationType_ObjectIdChanged"],
                        "details": [
                            {"key": "orig_id", "valueInt32": [1]},
                            {"key": "new_id", "valueInt32": [2]},
                        ],
                    }
                ],
                "diffDeletedInstanceIds": [1],
                "zones": [{"zoneId": 28, "objectInstanceIds": [2]}],
            },
            "after_alias",
            None,
        )
        self.assertEqual(g.rows()[0]["min_copies"], 1)

    def test_returning_without_alias_is_conservative_and_simultaneous_copies_count(self):
        g = ObservedGame(2, resolver)
        g.update(state([card(1)]), "first", None)
        g.update(
            {
                "type": "GameStateType_Diff",
                "diffDeletedInstanceIds": [1],
                "gameObjects": [card(2)],
                "zones": [{"zoneId": 28, "objectInstanceIds": [2]}],
            },
            "returned",
            None,
        )
        self.assertEqual(g.rows()[0]["min_copies"], 1)
        g.update(
            {
                "type": "GameStateType_Diff",
                "gameObjects": [card(3)],
                "zones": [{"zoneId": 28, "objectInstanceIds": [2, 3]}],
            },
            "two_copies",
            None,
        )
        self.assertEqual(g.rows()[0]["min_copies"], 2)

    def test_empty_zone_update_clears_stale_membership(self):
        g = ObservedGame(2, resolver)
        g.update(state([card(1)]), "first", None)
        g.update(
            {
                "type": "GameStateType_Diff",
                "gameObjects": [card(2, zone=29)],
                "zones": [{"zoneId": 28}, {"zoneId": 29, "objectInstanceIds": [2]}],
            },
            "new",
            None,
        )
        self.assertEqual(g.rows()[0]["min_copies"], 1)

    def test_transform_and_overlay_do_not_create_another_card(self):
        g = ObservedGame(2, resolver)
        g.update(state([card(1, 10)]), "front", None)
        g.update(
            {"type": "GameStateType_Diff", "gameObjects": [card(1, 10, overlayGrpId=20)]},
            "overlay",
            None,
        )
        g.update({"type": "GameStateType_Diff", "gameObjects": [card(1, 20)]}, "back", None)
        self.assertEqual([(r["arena_id"], r["min_copies"]) for r in g.rows()], [(10, 1)])

    def test_generated_and_copied_cards_are_separate(self):
        g = ObservedGame(2, resolver)
        g.update(
            state(
                [card(1), card(2, isConjured=True), card(3)],
                annotations=[{"type": ["AnnotationType_CopiedObject"], "affectedIds": [3]}],
            ),
            "created",
            None,
        )
        rows = {r["origin"]: r["min_copies"] for r in g.rows()}
        self.assertEqual(rows, {"observed": 1, "generated_or_copied": 2})

    def test_printings_share_canonical_identity(self):
        g = ObservedGame(
            2,
            lambda cid: {
                "card_key": "same-printing-independent-card",
                "arena_id": 10,
                "is_token": False,
            },
        )
        g.update(state([card(1, 10), card(2, 11)]), "two_printings", None)
        self.assertEqual(len(g.rows()), 1)
        self.assertEqual(g.rows()[0]["min_copies"], 2)

    def test_local_seat_one_and_withdrawn_private_visibility(self):
        g = ObservedGame(1, resolver)
        g.update(
            state(
                [
                    card(1, 10, owner=2, visibility="Visibility_Private", viewers=[1]),
                    card(2, 0, owner=2, visibility="Visibility_Private", viewers=[1]),
                ]
            ),
            "peek",
            None,
        )
        g.update(
            {
                "type": "GameStateType_Diff",
                "gameObjects": [card(2, 20, owner=2, visibility="Visibility_Private")],
            },
            "hidden_again",
            None,
        )
        self.assertEqual({r["arena_id"] for r in g.rows()}, {10})


class ObservationIntegrationTests(Fixture):
    def test_backfill_from_archived_events_idempotence_and_statistics(self):
        mid = "77777777-7777-7777-7777-777777777777"
        lines = self.one_match(mid=mid)
        lines.insert(
            -2,
            self.gre(
                type="GREMessageType_GameStateMessage",
                systemSeatIds=[2],
                gameStateMessage={
                    **state([card(100, 58437), card(101, 58437)]),
                    "gameInfo": {"matchID": mid, "gameNumber": 1},
                },
            ),
        )
        source = self.log(lines)
        self.store.import_file(source)
        before = analytics.dataset(self.store.db)
        vid = before["matches"][0]["deck_version_id"]
        analytics.save_tags(self.store.db, vid, ["Control"])
        self.store.db.execute("delete from opponent_scan_state")
        self.store.db.execute("delete from opponent_observed_cards")
        self.assertEqual(rebuild(self.store.db), 1)
        self.store.db.commit()
        self.assertEqual(rebuild(self.store.db), 0)
        after = analytics.dataset(self.store.db)
        self.assertEqual(before["summary"]["matches"], after["summary"]["matches"])
        self.assertEqual(
            after["matches"][0]["games"][0]["opponent_deck_status"], "observed_partial"
        )
        self.assertEqual(after["matches"][0]["opponent_cards"][0]["min_copies"], 2)
        self.assertEqual(after["decks"][0]["tags"], ["Control"])
        self.store.import_file(self.log(lines, "duplicate.log"))
        self.assertEqual(
            self.store.db.execute("select count(*) from opponent_observed_cards").fetchone()[0], 1
        )
        # Catálogo sintético: não depende da instalação local do jogo.
        catalog = self.folder / "catalogo.mtga"
        with closing(sqlite3.connect(catalog)) as db:
            db.executescript(
                """
                CREATE TABLE Cards(GrpId INTEGER, TitleId INTEGER, Colors TEXT, Types TEXT, OldSchoolManaText TEXT);
                CREATE TABLE Enums(Type TEXT, Value INTEGER, LocId INTEGER);
                CREATE TABLE Localizations_ptBR(LocId INTEGER, Formatted INTEGER, Loc TEXT);
                CREATE TABLE Localizations_enUS(LocId INTEGER, Formatted INTEGER, Loc TEXT);
                INSERT INTO Cards VALUES(58437, 123, '1', '', '{W}');
                INSERT INTO Localizations_ptBR VALUES(123, 1, 'Carta de exemplo');
                INSERT INTO Localizations_enUS VALUES(123, 1, 'Example card');
            """
            )
            db.commit()
        with patch("mtg_tracker.telemetry.catalog_candidates", return_value=[catalog]):
            self.store.export(self.folder)
        export = json.loads((self.folder / "partidas.json").read_text(encoding="utf-8"))
        self.assertEqual(export[0]["games"][0]["opponent_cards"][0]["min_copies"], 2)
        self.assertEqual(
            self.store.db.execute("select name_pt from cards where arena_id=58437").fetchone()[0],
            "Carta de exemplo",
        )

    def test_bo3_union_uses_maximum_not_sum_and_keeps_games_separate(self):
        mid = "88888888-8888-8888-8888-888888888888"
        lines = [self.selection(), self.room(mid)]
        for n, objects in [
            (1, [card(100, 58437), card(101, 58437)]),
            (2, [card(200, 58437), card(201, 70762)]),
        ]:
            lines.extend(self.opening(mid, number=n))
            lines.append(
                self.gre(
                    type="GREMessageType_GameStateMessage",
                    systemSeatIds=[2],
                    gameStateMessage={
                        **state(objects),
                        "gameInfo": {"matchID": mid, "gameNumber": n},
                    },
                )
            )
            lines.append(self.game_end(mid, n, [self.outcome(2)]))
        self.store.import_file(self.log(lines))
        m = analytics.dataset(self.store.db)["matches"][0]
        self.assertEqual(len(m["games"]), 2)
        self.assertEqual(len(m["games"][0]["opponent_cards"]), 1)
        self.assertEqual(len(m["games"][1]["opponent_cards"]), 2)
        self.assertEqual(sorted(c["min_copies"] for c in m["opponent_cards"]), [1, 2])
        self.assertEqual(m["opponent_observed_distinct"], 2)

    def test_no_evidence_means_unavailable_not_empty_complete_deck(self):
        self.store.import_file(self.log(self.one_match()))
        m = analytics.dataset(self.store.db)["matches"][0]
        self.assertEqual(m["opponent_deck_status"], "unavailable")
        self.assertEqual(m["games"][0]["opponent_cards"], [])


if __name__ == "__main__":
    unittest.main()
