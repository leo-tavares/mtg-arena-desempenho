import importlib.util
import json
import sys
from pathlib import Path
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "tracker.py"
sys.path.insert(0, str(SOURCE.parent))
spec = importlib.util.spec_from_file_location("tracker", SOURCE)
tracker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tracker)


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = tracker.Store(self.root / "test.sqlite")

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def log(self, name, entries):
        path = self.root / name
        path.write_text("\n".join(entries), encoding="utf-8")
        return path

    def room(self, match_id, final=None):
        info = {
            "gameRoomConfig": {
                "matchId": match_id,
                "eventId": "Test_Bo3",
                "reservedPlayers": [
                    {"systemSeatId": 1, "playerName": "Opponent"},
                    {"systemSeatId": 2, "playerName": "You"},
                ],
            }
        }
        if final:
            info["finalMatchResult"] = {"resultList": final}
        return json.dumps({"matchGameRoomStateChangedEvent": {"gameRoomInfo": info}})

    def gre(self, **message):
        return json.dumps(
            {"payload": json.dumps({"greToClientEvent": {"greToClientMessages": [message]}})}
        )

    def test_basic_completed_is_unknown_not_loss(self):
        entries = [
            "DETAILED LOGS: DISABLED",
            "Startup Timestamp: 01/10/2020 7:59:18 PM",
            "Connecting to matchId 11111111-1111-1111-1111-111111111111",
            '{"old":"Playing","new":"MatchCompleted"}',
            '{"lastLocalActivity":[{"type":"Close","time":"2020-01-10T23:06:11Z"}]}',
            "01/10/2020 8:06:19 PM OnExitMatchScene",
        ]
        path = self.log("a.log", entries)
        self.store.import_file(path)
        self.store.import_file(path)
        self.store.import_file(self.log("copy.log", entries))
        summary = self.store.summary()
        self.assertEqual(summary["matches"]["total"], 1)
        self.assertEqual(summary["matches"]["unknown"], 1)
        self.assertIsNone(summary["matches"]["win_rate"])
        self.assertEqual(summary["completed_matches"], 1)
        row = self.store.db.execute("SELECT ended_at,started_at FROM matches").fetchone()
        self.assertEqual(row[0], "2020-01-10T20:06:11-03:00")
        self.assertIsNone(row[1])

    def test_bo3_and_seat_two_and_partial_log(self):
        mid = "22222222-2222-2222-2222-222222222222"
        game_results = [
            dict(scope="MatchScope_Game", result="ResultType_WinLoss", winningTeamId=n)
            for n in [1, 2, 2]
        ]
        entries = [
            "DETAILED LOGS: ENABLED",
            self.room(mid),
            self.gre(
                type="GREMessageType_ConnectResp",
                systemSeatIds=[2],
                connectResp={"deckMessage": {"deckCards": [10, 10, 20], "sideboardCards": [30]}},
            ),
            self.gre(
                type="GREMessageType_GameStateMessage",
                systemSeatIds=[2],
                gameStateMessage={
                    "gameInfo": {
                        "matchID": mid,
                        "gameNumber": 1,
                        "stage": "GameStage_GameOver",
                        "results": game_results[:1],
                    }
                },
            ),
        ]
        path = self.log("bo3.log", entries)
        self.store.import_file(path)
        self.assertEqual(self.store.summary()["games"]["losses"], 1)
        self.assertIsNone(self.store.summary()["matches"]["win_rate"])
        entries.append(
            self.room(
                mid,
                game_results
                + [dict(scope="MatchScope_Match", result="ResultType_WinLoss", winningTeamId=2)],
            )
        )
        path = self.log("bo3.log", entries)
        self.store.import_file(path)
        self.store.import_file(self.log("duplicate.log", entries))
        summary = self.store.summary()
        self.assertEqual(summary["matches"]["wins"], 1)
        self.assertEqual(summary["games"]["total"], 3)
        self.assertEqual(summary["games"]["wins"], 2)
        self.assertEqual(summary["games"]["losses"], 1)
        self.assertAlmostEqual(summary["games"]["win_rate"], 66.67)
        row = self.store.db.execute(
            "SELECT player_name,opponent_name,deck_id FROM matches"
        ).fetchone()
        self.assertEqual(tuple(row[:2]), ("You", "Opponent"))
        self.assertIsNotNone(row[2])
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM decks").fetchone()[0], 1)

    def test_seat_resets_between_matches_and_unknown_winner(self):
        one, two = "a" * 36, "b" * 36
        win = dict(scope="MatchScope_Match", result="ResultType_WinLoss", winningTeamId=1)
        path = self.log(
            "reset.log",
            [
                self.room(one),
                self.gre(type="GREMessageType_GameStateMessage", systemSeatIds=[1]),
                self.room(one, [win]),
                self.room(two, [win]),
            ],
        )
        self.store.import_file(path)
        summary = self.store.summary()["matches"]
        self.assertEqual(summary["wins"], 1)
        self.assertEqual(summary["unknown"], 1)
        self.assertIsNone(tracker.result_for(dict(result="ResultType_Aborted", winningTeamId=2), 1))
        self.assertIsNone(tracker.result_for(dict(result="ResultType_WinLoss"), 1))

    def test_truncated_outer_json_does_not_invent_games(self):
        text = '[UnityCrossThreadLogger] {"payload": {"greToClientEvent": {"bad": 1}\n'
        self.assertEqual(list(tracker.objects(text)), [])
        text += '[UnityCrossThreadLogger] {"new":"MatchCompleted"}\n'
        self.assertEqual([v[2] for v in tracker.objects(text)], [{"new": "MatchCompleted"}])

    def test_rotation_retains_history_and_scrubs_tokens(self):
        path = self.log(
            "Player.log", ["Connecting to matchId 11111111-1111-1111-1111-111111111111"]
        )
        self.store.import_file(path)
        path = self.log(
            "Player.log", ["Connecting to matchId 22222222-2222-2222-2222-222222222222"]
        )
        self.store.import_file(path)
        self.assertEqual(self.store.summary()["matches"]["total"], 2)
        self.assertEqual(
            tracker.clean({"accessToken": "secret", "ok": {"password": "bad", "card": 123}}),
            {"ok": {"card": 123}},
        )

    def test_real_room_shape_event_and_started_at(self):
        mid = "33333333-3333-3333-3333-333333333333"
        room = {
            "timestamp": "1578701117395",
            "matchGameRoomStateChangedEvent": {
                "gameRoomInfo": {
                    "stateType": "MatchGameRoomStateType_Playing",
                    "gameRoomConfig": {
                        "matchId": mid,
                        "reservedPlayers": [
                            {
                                "systemSeatId": 1,
                                "playerName": "Opponent",
                                "eventId": "OpponentQueue",
                            },
                            {"systemSeatId": 2, "playerName": "You", "eventId": "Ladder"},
                        ],
                    },
                }
            },
        }
        entries = [
            json.dumps(room),
            self.gre(
                type="GREMessageType_ConnectResp",
                systemSeatIds=[2],
                connectResp={"deckMessage": {"deckCards": [10, 20, 20]}},
            ),
        ]
        path = self.log("real-shape.log", entries)
        self.assertTrue(self.store.import_file(path))
        self.assertFalse(self.store.import_file(path))
        row = self.store.db.execute("select event_name,started_at from matches").fetchone()
        self.assertEqual(row[0], "Ladder")
        self.assertEqual(row[1], "2020-01-10T21:05:17.395000-03:00")
        self.store.db.execute("update importer_state set version=0")
        self.assertTrue(self.store.import_file(path))
        self.assertEqual(self.store.summary()["matches"]["total"], 1)

    def test_match_type_from_submitted_deck_and_protocol(self):
        mid = "44444444-4444-4444-4444-444444444444"
        submitted = {
            "EventName": "Test_Bo3",
            "Summary": {"Attributes": [{"name": "Format", "value": "Standard"}]},
            "Deck": {"MainDeck": [{"cardId": 10, "quantity": 2}, {"cardId": 20, "quantity": 1}]},
        }
        entries = [
            json.dumps(submitted),
            self.room(mid),
            self.gre(
                type="GREMessageType_ConnectResp",
                systemSeatIds=[2],
                connectResp={"deckMessage": {"deckCards": [10, 20, 10]}},
            ),
            self.gre(
                type="GREMessageType_GameStateMessage",
                systemSeatIds=[2],
                gameStateMessage={
                    "gameInfo": {
                        "matchID": mid,
                        "gameNumber": 1,
                        "matchWinCondition": "MatchWinCondition_Best2of3",
                    }
                },
            ),
        ]
        self.store.import_file(self.log("format.log", entries))
        row = self.store.db.execute("select format,best_of,format_source from matches").fetchone()
        self.assertEqual((row[0], row[1]), ("Standard", 3))
        self.assertIn("composição conferida", row[2])

    def test_unknown_type_not_guessed_from_game_count_or_wrong_deck(self):
        mid = "55555555-5555-5555-5555-555555555555"
        submitted = {
            "EventName": "Test_Bo3",
            "Summary": {"Attributes": [{"name": "Format", "value": "Standard"}]},
            "Deck": {"MainDeck": [{"cardId": 999, "quantity": 1}]},
        }
        entries = [
            json.dumps(submitted),
            self.room(mid),
            self.gre(
                type="GREMessageType_ConnectResp",
                systemSeatIds=[2],
                connectResp={"deckMessage": {"deckCards": [10, 20]}},
            ),
            self.gre(
                type="GREMessageType_GameStateMessage",
                systemSeatIds=[2],
                gameStateMessage={
                    "gameInfo": {
                        "matchID": mid,
                        "gameNumber": 1,
                        "stage": "GameStage_GameOver",
                        "results": [
                            {
                                "scope": "MatchScope_Game",
                                "result": "ResultType_WinLoss",
                                "winningTeamId": 2,
                            }
                        ],
                    }
                },
            ),
        ]
        self.store.import_file(self.log("unknown-format.log", entries))
        row = self.store.db.execute("select format,best_of from matches").fetchone()
        self.assertEqual(tuple(row), (None, None))
        self.assertIsNone(
            tracker.selected_deck_format(
                {"Summary": submitted["Summary"], "Deck": submitted["Deck"]}
            )
        )


if __name__ == "__main__":
    unittest.main()
