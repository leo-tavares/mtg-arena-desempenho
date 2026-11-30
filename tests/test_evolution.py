import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from mtg_tracker import analytics
from mtg_tracker import server
from mtg_tracker import telemetry
from mtg_tracker.tracker import Store, result_for

class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.path = self.folder / "test.sqlite"
        self.store = Store(self.path)

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def log(self, lines, name="Player.log"):
        path = self.folder / name
        path.write_text(
            "\n".join(line if isinstance(line, str) else json.dumps(line) for line in lines),
            encoding="utf-8",
        )
        return path

    def gre(self, **message):
        return {
            "timestamp": "1578701120000",
            "greToClientEvent": {"greToClientMessages": [message]},
        }

    def room(self, mid, event="Ladder", final=None):
        info = {
            "gameRoomConfig": {
                "matchId": mid,
                "reservedPlayers": [
                    {
                        "systemSeatId": 1,
                        "teamId": 1,
                        "userId": "opponent",
                        "playerName": "Opponent",
                        "eventId": event,
                    },
                    {
                        "systemSeatId": 2,
                        "teamId": 2,
                        "userId": "you",
                        "playerName": "You",
                        "eventId": event,
                    },
                ],
            },
            "stateType": "MatchGameRoomStateType_Playing",
        }
        if final:
            info["stateType"] = "MatchGameRoomStateType_MatchCompleted"
            info["finalMatchResult"] = {"resultList": final}
        return {
            "timestamp": "1578701117000",
            "matchGameRoomStateChangedEvent": {"gameRoomInfo": info},
        }

    def selection(self, main=(10, 10, 20), name="Deck original", arena="stable-deck"):
        from collections import Counter

        return {
            "EventName": "Ladder",
            "Summary": {
                "DeckId": arena,
                "Name": name,
                "Attributes": [{"name": "Format", "value": "Standard"}],
            },
            "Deck": {
                "MainDeck": [{"cardId": cid, "quantity": n} for cid, n in Counter(main).items()]
            },
        }

    def full(self, mid, number=1):
        return self.gre(
            type="GREMessageType_GameStateMessage",
            systemSeatIds=[2],
            gameStateMessage={
                "type": "GameStateType_Full",
                "gameStateId": 1,
                "gameInfo": {
                    "matchID": mid,
                    "gameNumber": number,
                    "matchWinCondition": "MatchWinCondition_Best2of3",
                },
                "players": [
                    {"systemSeatNumber": 1, "lifeTotal": 20},
                    {"systemSeatNumber": 2, "lifeTotal": 20},
                ],
                "turnInfo": {"decisionPlayer": 2},
            },
        )

    def outcome(self, winner, scope="MatchScope_Game"):
        return {
            "scope": scope,
            "result": "ResultType_Draw" if winner is None else "ResultType_WinLoss",
            "winningTeamId": winner,
            "reason": "ResultReason_Concede",
        }

    def game_end(self, mid, number, results):
        return self.gre(
            type="GREMessageType_GameStateMessage",
            systemSeatIds=[2],
            gameStateMessage={
                "type": "GameStateType_Diff",
                "gameInfo": {
                    "matchID": mid,
                    "gameNumber": number,
                    "stage": "GameStage_GameOver",
                    "results": results,
                },
                "turnInfo": {"turnNumber": 7, "activePlayer": 1},
            },
        )

    def opening(self, mid, main=(10, 10, 20), number=1, mulligan=False):
        responses = (
            [
                {
                    "type": "ClientMessageType_MulliganResp",
                    "respId": 10,
                    "mulliganResp": {"decision": "MulliganOption_Mulligan"},
                }
            ]
            if mulligan
            else []
        )
        return [
            self.gre(
                type="GREMessageType_ConnectResp",
                systemSeatIds=[2],
                connectResp={"deckMessage": {"deckCards": list(main)}},
            ),
            self.full(mid, number),
            self.gre(
                type="GREMessageType_DieRollResultsResp",
                systemSeatIds=[1, 2],
                dieRollResultsResp={
                    "playerDieRolls": [
                        {"systemSeatId": 1, "rollValue": 20},
                        {"systemSeatId": 2, "rollValue": 1},
                    ]
                },
            ),
            self.gre(
                type="GREMessageType_MulliganReq",
                systemSeatIds=[2],
                mulliganReq={"mulliganType": "MulliganType_London"},
            ),
            *responses,
            {
                "type": "ClientMessageType_MulliganResp",
                "respId": 11,
                "mulliganResp": {"decision": "MulliganOption_AcceptHand"},
            },
            self.gre(
                type="GREMessageType_GameStateMessage",
                systemSeatIds=[2],
                gameStateMessage={
                    "type": "GameStateType_Diff",
                    "turnInfo": {"turnNumber": 1, "activePlayer": 2},
                },
            ),
        ]

    def one_match(
        self,
        mid="11111111-1111-1111-1111-111111111111",
        winner=2,
        main=(10, 10, 20),
        name="Deck original",
    ):
        final = [self.outcome(winner), self.outcome(winner, "MatchScope_Match")]
        return [
            "DETAILED LOGS: ENABLED",
            "Startup Timestamp: 01/10/2020 9:03:54 PM",
            self.selection(main, name),
            self.room(mid),
            *self.opening(mid, main),
            self.game_end(mid, 1, final),
            self.room(mid, final=final),
        ]


class EvolutionTests(Fixture):
    def rename(self, name="Deck renomeado", date="01/13/2020 7:38:02 PM", arena="stable-deck"):
        return [
            f"[UnityCrossThreadLogger]{date}",
            "<== DeckUpsertDeckV3(rename-id)",
            {"DeckId": arena, "Name": name, "Attributes": []},
        ]

    def test_confirmed_rename_updates_history_without_new_match_or_version(self):
        old = self.log(self.one_match(), "old.log")
        self.store.import_file(old)
        version = self.store.db.execute("select version_id from deck_versions").fetchone()[0]
        analytics.save_tags(self.store.db, version, ["Control"])
        before = self.store.summary()["matches"]
        rename = self.log(self.rename(), "rename.log")
        self.store.import_file(rename)
        d = analytics.dataset(self.store.db)
        self.assertEqual(d["matches"][0]["deck_name"], "Deck renomeado")
        self.assertEqual(d["decks"][0]["version_id"], version)
        self.assertEqual(d["decks"][0]["tags"], ["Control"])
        self.assertEqual(self.store.summary()["matches"], before)
        self.store.db.execute("update importer_state set version=0")
        self.store.db.commit()
        self.store.import_file(old)
        self.store.import_file(rename)
        self.assertEqual(
            self.store.db.execute("select name from logical_decks").fetchone()[0], "Deck renomeado"
        )
        self.assertEqual(
            self.store.db.execute("select count(*) from deck_versions").fetchone()[0], 1
        )
        self.assertEqual(
            self.store.db.execute("select name from deck_versions").fetchone()[0], "Deck renomeado"
        )

    def test_rename_request_and_unrelated_deck_do_not_change_name(self):
        self.store.import_file(self.log(self.one_match()))
        lines = [
            "[UnityCrossThreadLogger]==> DeckUpsertDeckV3",
            {
                "id": "request-only",
                "request": json.dumps(
                    {
                        "Summary": {"DeckId": "stable-deck", "Name": "Failed"},
                        "ActionType": "Updated",
                    }
                ),
            },
            *self.rename(arena="different-deck"),
        ]
        self.store.import_file(self.log(lines, "unconfirmed.log"))
        self.assertEqual(
            self.store.db.execute("select name from logical_decks").fetchone()[0], "Deck original"
        )
        self.assertEqual(
            self.store.db.execute("select count(*) from deck_name_updates").fetchone()[0], 0
        )

    def test_name_uses_event_time_instead_of_import_order(self):
        self.store.import_file(self.log(self.one_match()))
        self.store.import_file(
            self.log(self.rename(name="Mais recente", date="01/13/2020 8:00:00 PM"), "new.log")
        )
        self.store.import_file(self.log(self.rename(name="Antigo"), "old-rename.log"))
        self.assertEqual(
            self.store.db.execute("select name from logical_decks").fetchone()[0], "Mais recente"
        )
        lines = self.one_match(
            mid="77777777-7777-7777-7777-777777777777", name="Nome da proxima partida"
        )
        lines[2]["Summary"]["Attributes"].append(
            {"name": "LastPlayed", "value": '"2020-01-14T09:00:00-03:00"'}
        )
        self.store.import_file(self.log(lines, "next.log"))
        self.assertEqual(
            self.store.db.execute("select name from logical_decks").fetchone()[0],
            "Nome da proxima partida",
        )

    def test_full_and_diff_reconstruct_without_resetting_omitted_fields(self):
        g = telemetry.Game(1)
        g.update(
            {
                "type": "GameStateType_Full",
                "players": [
                    {"systemSeatNumber": 1, "lifeTotal": 20},
                    {"systemSeatNumber": 2, "lifeTotal": 20},
                ],
                "gameObjects": [{"instanceId": 101, "grpId": 10}],
                "turnInfo": {"turnNumber": 1, "activePlayer": 2},
            },
            "2020-01-10T21:00:00-03:00",
        )
        g.update(
            {
                "type": "GameStateType_Diff",
                "players": [{"systemSeatNumber": 2, "lifeTotal": 15}],
                "diffDeletedInstanceIds": [101],
                "turnInfo": {"priorityPlayer": 1},
            },
            None,
        )
        self.assertEqual(g.first_player, 2)
        self.assertEqual(len(g.state["players"]), 2)
        self.assertEqual(g.state["players"][0]["lifeTotal"], 20)
        self.assertEqual(g.state["gameObjects"], [])
        self.assertEqual(g.state["turnInfo"]["activePlayer"], 2)

    def test_identity_initiative_and_zero_mulligans(self):
        self.store.import_file(self.log(self.one_match()))
        g = self.store.db.execute("select on_play,mulligans,last_turn from games").fetchone()
        self.assertEqual(tuple(g), (1, 0, 7))
        m = self.store.db.execute("select result,ranked from matches").fetchone()
        self.assertEqual(tuple(m), ("win", 1))

    def test_partial_opening_is_unknown_not_zero(self):
        mid = "22222222-2222-2222-2222-222222222222"
        lines = [
            self.room(mid),
            self.gre(
                type="GREMessageType_GameStateMessage",
                systemSeatIds=[2],
                gameStateMessage={
                    "type": "GameStateType_Diff",
                    "gameInfo": {"matchID": mid, "gameNumber": 1},
                    "turnInfo": {"turnNumber": 8, "activePlayer": 1},
                },
            ),
            {
                "type": "ClientMessageType_MulliganResp",
                "respId": 9,
                "mulliganResp": {"decision": "MulliganOption_AcceptHand"},
            },
        ]
        self.store.import_file(self.log(lines))
        row = self.store.db.execute("select on_play,mulligans,last_turn from games").fetchone()
        self.assertEqual(tuple(row), (None, None, 8))

    def test_one_mulligan_and_loss(self):
        mid = "33333333-3333-3333-3333-333333333333"
        final = [self.outcome(1), self.outcome(1, "MatchScope_Match")]
        lines = [
            self.selection(),
            self.room(mid),
            *self.opening(mid, mulligan=True),
            self.game_end(mid, 1, final),
        ]
        self.store.import_file(self.log(lines))
        self.assertEqual(self.store.db.execute("select mulligans from games").fetchone()[0], 1)
        self.assertEqual(self.store.summary()["matches"]["losses"], 1)
        self.assertEqual(
            self.store.db.execute("select count(*) from game_decisions").fetchone()[0], 2
        )

    def test_bo3_versions_sideboarding_and_score(self):
        mid = "44444444-4444-4444-4444-444444444444"
        results = []
        lines = [self.selection(), self.room(mid)]
        for n, main, winner in [(1, (10, 10, 20), 1), (2, (10, 20, 20), 2), (3, (10, 10, 20), 2)]:
            if n > 1:
                lines.append(
                    {
                        "type": "ClientMessageType_SubmitDeckResp",
                        "submitDeckResp": {"deck": {"deckCards": list(main)}},
                    }
                )
            lines.extend(self.opening(mid, main, n))
            results.append(self.outcome(winner))
            lines.append(self.game_end(mid, n, results[:]))
        lines.append(self.room(mid, final=results + [self.outcome(2, "MatchScope_Match")]))
        p = self.log(lines)
        self.store.import_file(p)
        self.store.import_file(self.log(lines, "copy.log"))
        d = analytics.dataset(self.store.db)
        self.assertEqual(d["summary"]["matches"]["wins"], 1)
        self.assertEqual(d["summary"]["games"]["total"], 3)
        self.assertEqual(d["matches"][0]["score"]["wins"], 2)
        self.assertEqual(d["matches"][0]["score"]["losses"], 1)
        self.assertEqual(len(d["decks"]), 2)
        self.assertEqual(len({v["logical_id"] for v in d["decks"]}), 1)
        self.assertEqual({g["game_number"] for g in d["matches"][0]["games"]}, {1, 2, 3})
        self.assertTrue(all(g["on_play"] == 1 for g in d["matches"][0]["games"]))

    def test_draw_and_unknown_enum(self):
        self.store.import_file(self.log(self.one_match(winner=None)))
        summary = analytics.dataset(self.store.db)["summary"]["matches"]
        self.assertEqual(summary["draws"], 1)
        self.assertIsNone(summary["win_rate"])
        self.assertIsNone(result_for({"result": "ResultType_Withdraw", "winningTeamId": 1}, 2))

    def test_deck_version_tags_and_filters_survive_reimport(self):
        first = self.one_match()
        second = self.one_match(
            mid="55555555-5555-5555-5555-555555555555",
            winner=1,
            main=(10, 20, 20),
            name="Nome atualizado",
        )
        p = self.log(first + second)
        self.store.import_file(p)
        d = analytics.dataset(self.store.db)
        self.assertEqual(len(d["decks"]), 2)
        self.assertEqual(len({v["logical_id"] for v in d["decks"]}), 1)
        version = next(m["deck_version_id"] for m in d["matches"] if m["result"] == "win")
        analytics.save_tags(self.store.db, version, [" Aggro ", "aggro", "Auras"])
        self.store.db.execute("update importer_state set version=0")
        self.store.db.commit()
        self.store.import_file(p)
        d = analytics.dataset(
            self.store.db,
            {
                "tag": "Aggro",
                "format": "Standard",
                "event": "Ladder",
                "best_of": "3",
                "from": "2020-01-10",
                "to": "2020-01-10",
            },
        )
        self.assertEqual(d["summary"]["matches"]["known"], len(d["matches"]))
        self.assertEqual(d["summary"]["matches"]["wins"], 1)
        self.assertEqual(
            (
                d["decks"][0]["tags"]
                if d["decks"][0]["version_id"] == version
                else d["decks"][1]["tags"]
            ),
            ["Aggro", "Auras"],
        )
        self.assertEqual(
            analytics.dataset(self.store.db, {"from": "2020-01-11"})["summary"]["matches"]["total"],
            0,
        )

    def test_rank_counter_is_separate_and_only_links_unambiguous_delta(self):
        rank = lambda wins: {
            "constructedSeasonOrdinal": 1,
            "constructedClass": "Gold",
            "constructedLevel": 2,
            "constructedMatchesWon": wins,
            "constructedMatchesLost": 7,
        }
        lines = [rank(12), *self.one_match(), rank(13)]
        self.store.import_file(self.log(lines))
        d = analytics.dataset(self.store.db)
        self.assertEqual(d["summary"]["matches"]["total"], 1)
        self.assertEqual(d["summary"]["rank"]["latest"]["wins"], 13)
        self.assertIsNotNone(d["summary"]["rank"]["latest"]["match_id"])
        self.store.import_file(
            self.log(
                [rank(12), *self.one_match(mid="66666666-6666-6666-6666-666666666666"), rank(17)],
                "gap.log",
            )
        )
        row = self.store.db.execute("select match_id from rank_snapshots where wins=17").fetchone()
        self.assertIsNone(row[0])

    def test_tags_validation_and_missing_catalog(self):
        self.store.import_file(self.log(self.one_match()))
        vid = self.store.db.execute("select version_id from deck_versions").fetchone()[0]
        with self.assertRaises(ValueError):
            analytics.save_tags(self.store.db, vid, ["x" * 65])
        with self.assertRaises(LookupError):
            analytics.save_tags(self.store.db, "missing", [])
        from unittest.mock import patch

        with patch("mtg_tracker.telemetry.catalog_candidates", return_value=[]):
            self.assertFalse(telemetry.enrich_cards(self.store.db)["available"])
        data = analytics.dataset(self.store.db)
        self.assertEqual(data["decks"][0]["color_coverage"]["missing"], 3)

    def test_export_does_not_execute_untrusted_deck_names(self):
        from mtg_tracker.painel import render_document

        self.store.import_file(
            self.log(self.one_match(name="Deck </script><script>alert(1)</script>"))
        )
        html = render_document(analytics.dataset(self.store.db))
        self.assertNotIn("Deck </script><script>", html)
        self.assertIn("Deck \\u003c/script>", html)


@unittest.skipUnless(
    os.environ.get("MTG_TEST_HTTP") == "1",
    "HTTP habilitado na validação local fora do isolamento de rede",
)
class HttpTests(Fixture):
    def setUp(self):
        super().setUp()
        self.source = self.log(self.one_match())
        self.store.import_file(self.source)
        self.http = server.LocalServer(("127.0.0.1", 0), self.path)
        self.worker = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.worker.start()
        self.url = "http://127.0.0.1:" + str(self.http.server_port)

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.worker.join(3)
        super().tearDown()

    def request(self, path, body=None, headers=None):
        payload = json.dumps(body).encode() if body is not None else None
        h = {"Content-Type": "application/json", **(headers or {})}
        request = Request(
            self.url + path, data=payload, method="PUT" if body is not None else "GET", headers=h
        )
        with urlopen(request, timeout=5) as response:
            return json.load(response)

    def test_apis_share_filters_and_tags_persist(self):
        s = self.request("/api/summary?format=Standard&ranked=1")
        m = self.request("/api/matches?format=Standard&ranked=1")
        self.assertEqual(s["matches"]["total"], m["total"])
        self.assertIn("opponent_cards", m["items"][0]["games"][0])
        self.assertEqual(m["items"][0]["games"][0]["opponent_deck_status"], "unavailable")
        v = self.request("/api/decks")["items"][0]["version_id"]
        result = self.request(
            "/api/deck-versions/" + v + "/tags",
            {"tags": ["Control"]},
            {"X-CSRF-Token": self.http.csrf},
        )
        self.assertEqual(result["tags"], ["Control"])
        self.store.import_file(self.source)
        self.assertEqual(self.request("/api/summary?tag=Control")["matches"]["total"], 1)
        with urlopen(self.url, timeout=5) as response:
            html = response.read().decode()
            self.assertIn("Meu desempenho", html)
            self.assertIn("const BOOTSTRAP", html)

    def test_local_mutation_rejects_missing_token_and_foreign_origin(self):
        v = self.request("/api/decks")["items"][0]["version_id"]
        path = "/api/deck-versions/" + v + "/tags"
        with self.assertRaises(HTTPError) as rejected:
            self.request(path, {"tags": ["Bad"]})
        self.assertEqual(rejected.exception.code, 403)
        with self.assertRaises(HTTPError) as rejected:
            self.request(
                path,
                {"tags": ["Bad"]},
                {"X-CSRF-Token": self.http.csrf, "Origin": "https://example.com"},
            )
        self.assertEqual(rejected.exception.code, 403)
        self.assertEqual(self.request("/api/decks")["items"][0]["tags"], [])

    def test_filters_reject_invalid_dates_and_stop_requires_page_token(self):
        with self.assertRaises(HTTPError) as rejected:
            self.request("/api/summary?from=not-a-date")
        self.assertEqual(rejected.exception.code, 400)
        request = Request(self.url + "/api/stop", method="POST")
        with self.assertRaises(HTTPError) as rejected:
            urlopen(request, timeout=5)
        self.assertEqual(rejected.exception.code, 403)
        request = Request(
            self.url + "/api/stop", method="POST", headers={"X-CSRF-Token": self.http.csrf}
        )
        with urlopen(request, timeout=5) as response:
            self.assertTrue(json.load(response)["stopped"])


if __name__ == "__main__":
    unittest.main()
