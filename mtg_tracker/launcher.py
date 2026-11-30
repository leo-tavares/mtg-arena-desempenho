"""Inicia o painel em segundo plano usando o Python que abriu este arquivo."""

from pathlib import Path
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parents[1]
    subprocess.Popen(
        [sys.executable, "-m", "mtg_tracker.server", "--open"],
        cwd=root,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


if __name__ == "__main__":
    main()
