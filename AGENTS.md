# Guia do projeto

- Trabalhe a partir da raiz com Python 3.10 ou superior. A aplicação usa a biblioteca padrão.
- Em `mtg_tracker/`, `arena_paths.py` localiza os arquivos do Arena, `tracker.py` importa logs para o SQLite, `telemetry.py` identifica partidas e decks e `opponent.py` identifica cartas observadas.
- No mesmo pacote, `analytics.py` concentra consultas e estatísticas, `server.py` atende requisições HTTP e `painel.py` monta o HTML.
- A interface em `web/` atende ao painel ao vivo e à exportação estática. Confira os dois modos ao alterá-la.
- Os atalhos Windows da raiz usam `scripts/python_local.cmd`. Para importar uma vez, execute `python -m mtg_tracker.tracker`.
- Rode `python -m unittest discover -s tests -v`. Defina `MTG_TEST_HTTP=1` para incluir HTTP local. O teste da interface usa Node.js 20+.
- Preserve a compatibilidade com bases SQLite existentes. Use dados sintéticos nos testes e mantenha dados pessoais fora do Git.
