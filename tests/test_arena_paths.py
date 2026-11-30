import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mtg_tracker import arena_paths


class ArenaPathsTests(unittest.TestCase):
    def test_custom_directories_find_logs_and_catalog(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            logs = root / "local logs"
            logs.mkdir()
            (logs / "Player.log").write_text("log", encoding="utf-8")
            install = root / "Steam Library" / "MTGA"
            game_logs = install / "MTGA_Data" / "Logs" / "Logs"
            game_logs.mkdir(parents=True)
            (game_logs / "game.log").write_text("log", encoding="utf-8")
            raw = install / "MTGA_Data" / "Downloads" / "Raw"
            raw.mkdir(parents=True)
            catalog = raw / "Raw_CardDatabase_test.mtga"
            catalog.write_text("example", encoding="utf-8")
            with patch.dict(
                os.environ, {"MTGA_LOG_DIR": str(logs), "MTGA_INSTALL_DIR": str(install)}
            ):
                self.assertEqual(arena_paths.install_dirs(), [install])
                self.assertEqual(
                    set(arena_paths.game_log_files()), {logs / "Player.log", game_logs / "game.log"}
                )
                self.assertEqual(arena_paths.catalog_candidates(), [catalog])

    def test_unavailable_paths_are_empty(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.dict(os.environ, {"MTGA_LOG_DIR": temporary, "MTGA_INSTALL_DIR": temporary}):
                self.assertEqual(arena_paths.game_log_files(), [])
                self.assertEqual(arena_paths.catalog_candidates(), [])


if __name__ == "__main__":
    unittest.main()
