"""Verifica o extrato estático com uma partida e cartas inteiramente sintéticas."""

import json
from pathlib import Path
import shutil
import subprocess
import unittest

from mtg_tracker import analytics
from test_evolution import Fixture


class FrontendTests(Fixture):
    @unittest.skipUnless(shutil.which("node"), "Node.js necessário para o teste da interface")
    def test_report_uses_local_data_and_keeps_opponent_partial(self):
        self.store.import_file(self.log(self.one_match()))
        match_id = self.store.db.execute("SELECT match_id FROM matches").fetchone()[0]
        self.store.db.executemany(
            "INSERT INTO cards VALUES (?,?,?,?,?,?,?)",
            [
                (10, "Carta A", "Card A", "[]", "[]", "", "test"),
                (20, "Carta B", "Card B", "[]", "[]", "", "test"),
                (40, "Carta adversária", "Opponent card", "[]", "[]", "", "test"),
            ],
        )
        self.store.db.execute(
            "INSERT INTO opponent_observed_cards VALUES (?,?,?,?,?,?,?,?,?)",
            (match_id, 1, "card:40", 40, "observed", 2, None, None, None),
        )
        self.store.db.commit()
        payload = json.dumps(analytics.dataset(self.store.db), ensure_ascii=False)
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [shutil.which("node"), str(root / "tests" / "frontend_check.cjs")],
            input=payload,
            text=True,
            encoding="utf-8",
            capture_output=True,
            cwd=root,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
