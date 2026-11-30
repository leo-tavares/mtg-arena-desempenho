"""Localização dos logs e do catálogo instalado do MTG Arena no Windows."""

import os
from pathlib import Path


def player_log_dir():
    """Diretório dos logs de usuário; MTGA_LOG_DIR permite usar outro local."""
    override = os.environ.get("MTGA_LOG_DIR")
    if override:
        return Path(override).expanduser()
    profile = Path(os.environ.get("USERPROFILE") or Path.home())
    return profile / "AppData" / "LocalLow" / "Wizards Of The Coast" / "MTGA"


def install_dirs():
    """Retorna os locais padrão ou o diretório indicado em MTGA_INSTALL_DIR."""
    override = os.environ.get("MTGA_INSTALL_DIR")
    if override:
        return [Path(override).expanduser()]
    result = []
    program_files = os.environ.get("PROGRAMFILES(X86)")
    if program_files:
        result.append(Path(program_files) / "Steam" / "steamapps" / "common" / "MTGA")
    for name in ("PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(name)
        if base:
            result.append(Path(base) / "Wizards of the Coast" / "MTGA")
    return result


def game_log_files():
    files = [player_log_dir() / "Player-prev.log", player_log_dir() / "Player.log"]
    for root in install_dirs():
        directory = root / "MTGA_Data" / "Logs" / "Logs"
        if directory.is_dir():
            files.extend(sorted(directory.glob("*.log")))
    return [path for path in files if path.is_file()]


def catalog_candidates():
    files = []
    for root in install_dirs():
        directory = root / "MTGA_Data" / "Downloads" / "Raw"
        if directory.is_dir():
            files.extend(directory.glob("Raw_CardDatabase_*.mtga"))
    return sorted(files, key=lambda path: path.stat().st_mtime, reverse=True)
