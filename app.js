(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const esc = (value) =>
    String(value ?? "").replace(
      /[&<>"']/g,
      (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
    );
  const fields = [
    "from",
    "to",
    "deck",
    "version",
    "tag",
    "format",
    "event",
    "best_of",
    "ranked",
    "season",
    "result",
  ];
  const advanced = ["version", "tag", "format", "best_of", "ranked", "season"];
  const views = {
    overview: ["Visão geral", "Um olhar sobre as suas partidas."],
    matches: ["Partidas", "O histórico completo, no seu ritmo."],
    decks: ["Decks", "Suas listas e o desempenho de cada versão."],
    evolution: ["Evolução", "Compare os resultados ao longo do tempo."],
  };
  const labels = { win: "Vitória", loss: "Derrota", draw: "Empate" };
  const colorNames = { W: "Branco", U: "Azul", B: "Preto", R: "Vermelho", G: "Verde" };
  const rate = (value) =>
    value == null ? "—" : Number(value).toLocaleString("pt-BR", { maximumFractionDigits: 1 }) + "%";
  const number = (value) =>
    value == null ? "—" : Number(value).toLocaleString("pt-BR", { maximumFractionDigits: 1 });
  const duration = (value) =>
    value == null
      ? "—"
      : Math.floor(Math.round(value) / 60) +
        "min " +
        String(Math.round(value) % 60).padStart(2, "0") +
        "s";
  const stamp = (value) =>
    value
      ? new Intl.DateTimeFormat("pt-BR", {
          dateStyle: "short",
          timeStyle: "short",
          timeZone: "America/Sao_Paulo",
        }).format(new Date(value))
      : "—";
  const queueLabel = (event, ranked) =>
    event === "Ladder"
      ? "Ranqueada"
      : event === "Play"
        ? "Casual"
        : [event, ranked === 1 ? "Ranqueada" : ranked === 0 ? "Não ranqueada" : null]
            .filter(Boolean)
            .join(" · ") || "Não identificado";
  const type = (row) =>
    [row.format, queueLabel(row.event_name, row.ranked), row.best_of ? "BO" + row.best_of : null]
      .filter(Boolean)
      .join(" · ");
  const icon = (name) => '<svg class="icon" aria-hidden="true"><use href="#i-' + name + '"/></svg>';
  const outcome = (result) =>
    '<span class="outcome ' +
    esc(result || "muted") +
    '">' +
    esc(labels[result] || "Sem resultado") +
    "</span>";
  const mana = (colors) =>
    colors?.length
      ? '<span class="mana" aria-label="Cores das cartas: ' +
        esc(colors.map((c) => colorNames[c] || c).join(", ")) +
        '">' +
        colors
          .map(
            (c) =>
              '<span class="mana-symbol mana-' +
              esc(c) +
              '" aria-hidden="true">' +
              esc(c) +
              "</span>",
          )
          .join("") +
        "</span>"
      : "";
  const tags = (values) =>
    values.map((t) => '<span class="tag">' + esc(t) + "</span>").join("") ||
    '<span class="small muted">Sem tags</span>';
  const timeOf = (m) => m.started_at || m.ended_at || m.session_started_at;
  const timeLabel = (m) =>
    stamp(timeOf(m)) + (!m.started_at && !m.ended_at && timeOf(m) ? " (sessão)" : "");
  let data = BOOTSTRAP.data,
    page = 0,
    view = "overview",
    loading = false,
    pending = false,
    pendingForce = false,
    refreshTimer = null,
    stopped = false,
    detailId = null,
    menuOpen = false;
  const pageSize = 50,
    selected = Object.fromEntries(new URLSearchParams(location.search));
  for (const field of fields) if (selected[field]) $("f-" + field).value = selected[field];
  const initialView = Object.hasOwn(views, selected.view) ? selected.view : "overview";
  const filters = () =>
    Object.fromEntries(fields.map((k) => [k, $("f-" + k).value]).filter(([, v]) => v));
  function writeLocation() {
    if (BOOTSTRAP.live)
      history.replaceState(
        null,
        "",
        "?" + new URLSearchParams({ ...filters(), ...(view !== "overview" ? { view } : {}) }),
      );
  }
  // Estatísticas e filtros também funcionam na cópia HTML sem servidor.
  function basicMetrics(rows) {
    const wins = rows.filter((r) => r.result === "win").length,
      losses = rows.filter((r) => r.result === "loss").length,
      draws = rows.filter((r) => r.result === "draw").length;
    return {
      total: rows.length,
      wins,
      losses,
      draws,
      known: wins + losses + draws,
      unknown: rows.length - wins - losses - draws,
      win_rate: wins + losses ? (100 * wins) / (wins + losses) : null,
    };
  }
  function groups(rows, key) {
    const map = new Map();
    for (const r of rows) {
      const k = key(r);
      if (!map.has(k)) map.set(k, []);
      map.get(k).push(r);
    }
    return Array.from(map, ([key, items]) => ({ key, ...basicMetrics(items) }));
  }
  function mean(values) {
    values = values.filter((v) => v != null);
    return {
      value: values.length ? values.reduce((a, b) => a + b, 0) / values.length : null,
      n: values.length,
    };
  }
  function offlineFilter(f = filters()) {
    const rows = BOOTSTRAP.data.matches.filter((m) => {
      const date = (m.started_at || m.ended_at || m.session_started_at || "").slice(0, 10);
      if ((f.from && (!date || date < f.from)) || (f.to && (!date || date > f.to))) return false;
      for (const [query, column] of Object.entries({
        deck: "logical_id",
        version: "deck_version_id",
        format: "format",
        event: "event_name",
        best_of: "best_of",
        ranked: "ranked",
        season: "season_ordinal",
      }))
        if (
          f[query] &&
          (f[query] === "unknown" ? m[column] != null : String(m[column]) !== f[query])
        )
          return false;
      if (f.tag && !m.tags.includes(f.tag)) return false;
      if ((f.result === "known" && !m.result) || (f.result === "unknown" && m.result)) return false;
      return !["win", "loss", "draw"].includes(f.result) || m.result === f.result;
    });
    const games = rows
        .flatMap((m) => m.games)
        .filter((g) => !f.version || g.deck_version_id === f.version),
      known = games.filter((g) => g.result);
    const s = {
      ...BOOTSTRAP.data.summary,
      matches: basicMetrics(rows),
      games: basicMetrics(games),
      filters: f,
      avg_duration_seconds: mean(rows.filter((m) => m.completed).map((m) => m.duration_seconds)),
      avg_final_turn: mean(known.map((g) => g.last_turn)),
      avg_mulligans: mean(known.map((g) => g.mulligans)),
      on_play: basicMetrics(known.filter((g) => g.on_play === 1)),
      on_draw: basicMetrics(known.filter((g) => g.on_play === 0)),
      initiative_unknown: games.filter((g) => g.on_play == null).length,
      mulligans: groups(known, (g) => g.mulligans),
      seasonal: groups(rows, (m) => m.season_ordinal),
    };
    const date = (m) =>
      (m.started_at || m.ended_at || m.session_started_at || "").slice(0, 10) || "Não identificado";
    s.daily = groups(rows, date).sort((a, b) => String(a.key).localeCompare(String(b.key)));
    s.weekly = groups(rows, (m) => {
      const d = date(m);
      if (d === "Não identificado") return d;
      const t = new Date(d + "T12:00:00Z");
      t.setUTCDate(t.getUTCDate() - ((t.getUTCDay() + 6) % 7));
      return t.toISOString().slice(0, 10);
    }).sort((a, b) => String(a.key).localeCompare(String(b.key)));
    s.by_mode = groups(rows, (m) => JSON.stringify([m.format, m.event_name, m.best_of])).map(
      (g) => {
        const [format, event, best_of] = JSON.parse(g.key);
        return { ...g, format, event, best_of };
      },
    );
    s.by_deck = groups(rows, (m) => m.logical_id)
      .filter((g) => g.key)
      .map((g) => ({
        ...g,
        logical_id: g.key,
        name: rows.find((m) => m.logical_id === g.key).deck_name,
      }));
    return {
      ...BOOTSTRAP.data,
      summary: s,
      matches: rows,
      decks: BOOTSTRAP.data.decks.map((v) => ({
        ...v,
        stats: basicMetrics(rows.filter((m) => m.deck_version_id === v.version_id)),
      })),
    };
  }
  function options() {
    const o = data.summary.options;
    const choices = {
      format: o.formats.map((v) => [v, v]),
      event: o.events.map((v) => [v, queueLabel(v)]),
      season: o.seasons.map((v) => [String(v), String(v)]),
      deck: o.decks.map((v) => [v.id, v.name]),
      tag: o.tags.map((v) => [v, v]),
      version: o.versions
        .filter((v) => !$("f-deck").value || v.deck === $("f-deck").value)
        .map((v) => [v.id, v.name]),
    };
    for (const [name, values] of Object.entries(choices)) {
      const select = $("f-" + name),
        old = select.value || selected[name] || "";
      select.innerHTML =
        '<option value="">' +
        (name === "deck" || name === "format" ? "Todos" : "Todas") +
        "</option>" +
        values
          .map(([id, label]) => '<option value="' + esc(id) + '">' + esc(label) + "</option>")
          .join("");
      select.value = values.some(([id]) => id === old) ? old : "";
      delete selected[name];
    }
  }
  function stat(title, value, detail, tone = "") {
    return (
      '<div class="stat"><p class="stat-title">' +
      esc(title) +
      '</p><p class="value ' +
      tone +
      '">' +
      esc(value) +
      '</p><p class="small">' +
      esc(detail) +
      "</p></div>"
    );
  }
  // Renderização das telas e dos detalhes de cada partida.
  function renderStats() {
    const s = data.summary,
      m = s.matches;
    $("stats").innerHTML =
      stat("Vitórias", m.wins, "no período selecionado", "win") +
      stat("Derrotas", m.losses, "no período selecionado", "loss") +
      stat(
        "Taxa de vitória",
        rate(m.win_rate),
        "Amostra: " + (m.wins + m.losses) + " confrontos decididos",
      );
    $("sample-note").textContent =
      m.total +
      " partidas no filtro · " +
      m.draws +
      " empates · " +
      m.unknown +
      " sem resultado. Resultados desconhecidos ficam fora da taxa de vitória.";
    $("match-summary").textContent =
      m.wins + " vitórias · " + m.losses + " derrotas · " + rate(m.win_rate) + " de vitória";
    $("context").innerHTML =
      stat(
        "Começando",
        rate(s.on_play.win_rate),
        s.on_play.wins + " V · " + s.on_play.losses + " D · n=" + s.on_play.known,
      ) +
      stat(
        "Jogando depois",
        rate(s.on_draw.win_rate),
        s.on_draw.wins + " V · " + s.on_draw.losses + " D · n=" + s.on_draw.known,
      ) +
      stat(
        "Turno final médio",
        number(s.avg_final_turn.value),
        "n=" + s.avg_final_turn.n + " jogos",
      ) +
      stat(
        "Mulligans próprios",
        number(s.avg_mulligans.value),
        "Média · n=" + s.avg_mulligans.n + " jogos",
      );
    $("mulligans").innerHTML =
      s.mulligans
        .map(
          (g) =>
            "<tr><td>" +
            esc(g.key == null ? "Não informado" : g.key) +
            "</td><td>" +
            g.known +
            "</td><td>" +
            g.wins +
            "</td><td>" +
            g.losses +
            "</td><td>" +
            rate(g.win_rate) +
            "</td></tr>",
        )
        .join("") ||
      '<tr><td colspan="5" class="empty">Sem jogos neste filtro. Experimente ampliar o período.</td></tr>';
    $("modes").innerHTML =
      s.by_mode
        .map(
          (g) =>
            "<tr><td>" +
            esc(g.format || "Não identificado") +
            "</td><td>" +
            esc(queueLabel(g.event)) +
            "</td><td>" +
            esc(g.best_of ? "BO" + g.best_of : "—") +
            "</td><td>" +
            g.wins +
            "</td><td>" +
            g.losses +
            "</td><td>" +
            g.draws +
            "</td><td>" +
            g.unknown +
            "</td><td>" +
            rate(g.win_rate) +
            "</td></tr>",
        )
        .join("") || '<tr><td colspan="8" class="empty">Nenhuma partida neste filtro.</td></tr>';
    const count = advanced.filter((k) => $("f-" + k).value).length;
    $("advanced-count").textContent = count;
    $("advanced-count").hidden = !count;
  }
  function renderRecent() {
    $("recent-matches").innerHTML =
      data.matches
        .slice(0, 5)
        .map(
          (m) =>
            '<article class="recent-row"><div><div class="recent-deck">' +
            mana(m.colors) +
            "<strong>" +
            esc(m.deck_name || "Deck não identificado") +
            '</strong></div><p class="recent-subline">' +
            esc(type(m)) +
            '</p></div><p class="recent-opponent">' +
            esc(m.opponent_name ? "Contra " + m.opponent_name : "Oponente não informado") +
            '</p><p class="recent-date">' +
            esc(timeLabel(m)) +
            '</p><div class="recent-outcome">' +
            outcome(m.result) +
            '<button class="recent-action" type="button" data-detail="' +
            esc(m.match_id) +
            '" aria-label="Detalhes da partida contra ' +
            esc(m.opponent_name || "oponente não informado") +
            '">' +
            icon("arrow") +
            "</button></div></article>",
        )
        .join("") ||
      '<p class="empty">Nenhuma partida neste filtro. Altere o período ou limpe os filtros para consultar o histórico.</p>';
    $("recent-count").textContent = data.matches.length
      ? "Exibindo " +
        Math.min(5, data.matches.length) +
        " de " +
        data.matches.length +
        " partidas na seleção."
      : "";
  }
  function renderMatches() {
    const total = data.matches.length;
    page = Math.max(0, Math.min(page, Math.ceil(total / pageSize) - 1));
    $("match-count").textContent = total + (total === 1 ? " partida" : " partidas") + " no filtro";
    $("matches").innerHTML =
      data.matches
        .slice(page * pageSize, (page + 1) * pageSize)
        .map((m) => {
          const score = m.score
              ? m.score.wins +
                "–" +
                m.score.losses +
                (m.score.draws ? " · " + m.score.draws + " E" : "")
              : "—",
            observed = m.opponent_observed_distinct || 0,
            generated = m.opponent_generated_distinct || 0;
          const action =
            observed || generated
              ? '<button class="opponent-action" type="button" data-opponent="' +
                esc(m.match_id) +
                '">' +
                (observed ? "Ver cartas (" + observed + " diferentes)" : "Ver cartas geradas") +
                "</button>"
              : "";
          return (
            '<tr><td class="match-date">' +
            esc(timeLabel(m)) +
            '</td><td class="match-deck"><div class="deck-name">' +
            mana(m.colors) +
            "<span>" +
            esc(m.deck_name || "Não identificado") +
            '</span></div></td><td class="match-type">' +
            esc(type(m)) +
            '</td><td class="match-opponent">' +
            esc(m.opponent_name || "Oponente não informado") +
            action +
            '</td><td class="match-result">' +
            outcome(m.result) +
            '</td><td class="match-score">' +
            score +
            '</td><td class="match-duration">' +
            duration(m.duration_seconds) +
            '</td><td class="match-actions"><button type="button" data-detail="' +
            esc(m.match_id) +
            '">Detalhes</button></td></tr>'
          );
        })
        .join("") ||
      '<tr><td colspan="8" class="empty">Nenhuma partida neste filtro. Amplie o período ou limpe os filtros.</td></tr>';
    $("page-label").textContent = total
      ? "Página " + (page + 1) + " de " + Math.ceil(total / pageSize)
      : "0 partidas";
    $("previous").disabled = page === 0;
    $("next").disabled = (page + 1) * pageSize >= total;
  }
  function cards(items) {
    return (
      '<div class="table-wrap"><table><thead><tr><th>Qtd.</th><th>Carta</th><th>Tipo</th></tr></thead><tbody>' +
      items
        .map(
          (c) =>
            "<tr><td>" +
            c.quantity +
            "</td><td>" +
            esc(c.name) +
            (c.name_en && c.name_en !== c.name
              ? '<div class="small muted">' + esc(c.name_en) + "</div>"
              : "") +
            "</td><td>" +
            esc(c.types.join(" · ") || "Não informado") +
            "</td></tr>",
        )
        .join("") +
      "</tbody></table></div>"
    );
  }
  function copyArea(kind, id, game) {
    const attrs =
      kind === "deck"
        ? 'data-copy-deck="' + esc(id) + '"'
        : 'data-copy-opponent="' + esc(id) + '" data-copy-game="' + esc(game) + '"';
    const label = kind === "deck" ? "Copiar decklist" : "Copiar cartas observadas";
    return (
      '<div class="copy-deck-area"><button type="button" class="copy-deck" ' +
      attrs +
      ">" +
      label +
      '</button><p class="small muted copy-deck-status" role="status" aria-live="polite"></p><div class="copy-fallback" hidden></div></div>'
    );
  }
  // Exportação de listas: o deck próprio é completo; o adversário é parcial.
  function decklistText(version) {
    if (!version || !version.main?.length)
      throw new Error("A lista deste deck não está disponível.");
    function lines(cards) {
      return cards
        .map((card) => {
          const candidate = card.name_en || card.name;
          if (
            !card.available ||
            typeof candidate !== "string" ||
            !candidate.trim() ||
            candidate.trim() === "Carta " + card.arena_id ||
            /[\r\n]/.test(candidate) ||
            !Number.isInteger(card.quantity) ||
            card.quantity <= 0
          )
            throw new Error(
              "Algumas cartas não têm nome disponível; não é possível copiar a lista completa.",
            );
          return card.quantity + " " + candidate.trim();
        })
        .join("\n");
    }
    const main = lines(version.main),
      side = lines(version.sideboard || []);
    return "Deck\n" + main + (side ? "\n\nSideboard\n" + side : "");
  }
  function opponentListText(match, number) {
    const game = match?.games.find((g) => g.game_number === number);
    if (!game) throw new Error("Não há informações deste jogo.");
    const observed = game.opponent_cards || [],
      generated = game.opponent_generated_cards || [];
    if (!observed.length && !generated.length)
      throw new Error("Não há cartas observadas neste jogo.");
    const render = (cards) =>
      cards
        .map((card) => "≥ " + card.min_copies + " " + (card.name || "Carta " + card.arena_id))
        .join("\n");
    return (
      "Cartas observadas do oponente — LISTA PARCIAL (jogo " +
      number +
      ")\nQuantidades mínimas comprovadas; não representa o deck completo.\n" +
      (observed.length ? render(observed) : "Nenhuma carta da lista original identificada.") +
      (generated.length
        ? "\n\nCartas geradas ou copiadas — não confirmadas no deck original:\n" + render(generated)
        : "")
    );
  }
  async function copyText(button, text) {
    const area = button.closest(".copy-deck-area"),
      status = area.querySelector(".copy-deck-status"),
      fallback = area.querySelector(".copy-fallback");
    fallback.hidden = true;
    fallback.textContent = "";
    try {
      if (!navigator.clipboard?.writeText) throw new Error("Área de transferência indisponível.");
      await navigator.clipboard.writeText(text);
      status.textContent = "Copiado. No Arena, abra Decks e clique em Importar.";
      if (button.hasAttribute("data-copy-opponent")) status.textContent = "Lista parcial copiada.";
    } catch (error) {
      status.textContent =
        "Não foi possível copiar automaticamente. Selecione o texto abaixo e copie com Ctrl+C.";
      const label = document.createElement("label");
      label.textContent = "Texto para copiar";
      const input = document.createElement("textarea");
      input.readOnly = true;
      input.rows = 8;
      input.value = text;
      input.setAttribute("aria-label", "Texto para copiar");
      input.style.cssText =
        "width:100%;max-width:100%;font:inherit;color:inherit;background:var(--surface);border:1px solid var(--control-line);border-radius:8px;padding:8px;";
      label.appendChild(input);
      fallback.appendChild(label);
      fallback.hidden = false;
      input.focus();
      input.select();
    }
  }
  function openState(root) {
    return new Map(
      Array.from(root.querySelectorAll("details[data-persist]")).map((d) => [
        d.dataset.persist,
        d.open,
      ]),
    );
  }
  function restoreState(root, state) {
    for (const d of root.querySelectorAll("details[data-persist]"))
      if (state.has(d.dataset.persist)) d.open = state.get(d.dataset.persist);
  }
  function renderDecks(force) {
    if (
      document.activeElement?.closest("#decks .copy-deck-area") ||
      (!force && document.activeElement?.closest(".tag-editor"))
    )
      return;
    const root = $("decks"),
      expanded = openState(root),
      f = filters(),
      logical = new Map();
    for (const v of data.decks.filter(
      (v) =>
        (!f.deck || v.logical_id === f.deck) &&
        (!f.version || v.version_id === f.version) &&
        (!f.tag || v.tags.includes(f.tag)),
    )) {
      if (!logical.has(v.logical_id)) logical.set(v.logical_id, []);
      logical.get(v.logical_id).push(v);
    }
    root.innerHTML =
      Array.from(logical, ([id, versions]) => {
        const head = versions[0],
          stats = basicMetrics(data.matches.filter((m) => m.logical_id === id)),
          colors = Array.from(new Set(versions.flatMap((v) => v.colors))).sort(
            (a, b) => "WUBRG".indexOf(a) - "WUBRG".indexOf(b),
          );
        return (
          '<article class="deck"><div class="deck-head"><div><h2>' +
          esc(head.deck_name) +
          "</h2>" +
          mana(colors) +
          '<p class="small muted">Cores das cartas' +
          (versions.some((v) => v.color_coverage.missing) ? " · metadados incompletos" : "") +
          '</p></div><div class="deck-stats"><p><span class="win">' +
          stats.wins +
          ' V</span> · <span class="loss">' +
          stats.losses +
          " D</span> · " +
          stats.draws +
          ' E</p><p class="small muted">' +
          rate(stats.win_rate) +
          " · n=" +
          stats.known +
          ' com resultado</p></div></div><details class="deck-versions" data-persist="deck-' +
          esc(id) +
          '"><summary>' +
          versions.length +
          (versions.length === 1 ? " versão registrada" : " versões registradas") +
          "</summary>" +
          versions
            .map(
              (v) =>
                '<section class="deck-version" data-version="' +
                esc(v.version_id) +
                '"><div class="version-head"><div><h3>Versão ' +
                esc(v.version_id.slice(0, 8)) +
                '</h3><p class="small muted">' +
                v.main_count +
                " cartas · " +
                v.side_count +
                ' no sideboard</p></div><p class="small muted">' +
                v.stats.wins +
                " V · " +
                v.stats.losses +
                " D · " +
                v.stats.draws +
                " E · " +
                rate(v.stats.win_rate) +
                "</p></div><div>" +
                tags(v.tags) +
                '</div><details data-persist="tags-' +
                esc(v.version_id) +
                '"><summary>Editar tags desta versão</summary><div class="tag-editor"><label>Tags (separadas por vírgula)<input class="tags-input" value="' +
                esc(v.tags.join(", ")) +
                '" ' +
                (!BOOTSTRAP.live || stopped ? "disabled" : "") +
                ' placeholder="Aggro, Auras"></label><button class="save-tags" type="button" ' +
                (!BOOTSTRAP.live || stopped ? "disabled" : "") +
                '>Salvar tags</button></div><p class="tag-status" aria-live="polite">' +
                (!BOOTSTRAP.live ? "Edição disponível no painel local interativo." : "") +
                '</p></details><details data-persist="cards-' +
                esc(v.version_id) +
                '"><summary>Ver lista de cartas</summary>' +
                copyArea("deck", v.version_id) +
                '<div class="card-lists"><div><h3>Principal · ' +
                v.main_count +
                "</h3>" +
                cards(v.main) +
                "</div><div><h3>Sideboard · " +
                v.side_count +
                "</h3>" +
                (v.side_count
                  ? cards(v.sideboard)
                  : '<p class="small muted">Vazio na composição capturada.</p>') +
                "</div></div></details></section>",
            )
            .join("") +
          "</details></article>"
        );
      }).join("") ||
      '<p class="empty">Nenhum deck identificado nesta seleção. Limpe os filtros para ver os decks registrados.</p>';
    restoreState(root, expanded);
  }
  function renderEvolution() {
    const s = data.summary;
    $("evolution").innerHTML =
      s[$("period").value]
        .map(
          (g) =>
            "<tr><td>" +
            esc(g.key ?? "Não identificada") +
            "</td><td>" +
            g.known +
            "</td><td>" +
            g.wins +
            "</td><td>" +
            g.losses +
            "</td><td>" +
            g.draws +
            "</td><td>" +
            g.unknown +
            "</td><td>" +
            rate(g.win_rate) +
            "</td></tr>",
        )
        .join("") || '<tr><td colspan="7" class="empty">Sem partidas neste filtro.</td></tr>';
    $("deck-comparison").innerHTML =
      s.by_deck
        .map(
          (d) =>
            "<tr><td>" +
            esc(d.name) +
            "</td><td>" +
            d.known +
            "</td><td>" +
            d.wins +
            "</td><td>" +
            d.losses +
            "</td><td>" +
            rate(d.win_rate) +
            "</td></tr>",
        )
        .join("") || '<tr><td colspan="5" class="empty">Sem decks identificados.</td></tr>';
    const r = s.rank.latest,
      root = $("rank"),
      expanded = openState(root);
    root.innerHTML = r
      ? '<p class="rank-value">' +
        esc(r.rank_class || "Rank não informado") +
        " " +
        esc(r.level ?? "") +
        " · " +
        r.wins +
        " V / " +
        r.losses +
        ' D</p><p class="small muted">Temporada ' +
        esc(r.season_ordinal) +
        " · " +
        rate(r.wins + r.losses ? (100 * r.wins) / (r.wins + r.losses) : null) +
        ' nos contadores do Arena</p><details data-persist="rank-snapshots"><summary>Ver snapshots</summary><div class="table-wrap"><table><thead><tr><th>Horário disponível</th><th>Temporada</th><th>Rank</th><th>V</th><th>D</th><th>Associação</th></tr></thead><tbody>' +
        s.rank.snapshots
          .map(
            (r) =>
              "<tr><td>" +
              esc(stamp(r.event_time || r.session_started_at)) +
              (r.event_time ? "" : " (sessão)") +
              "</td><td>" +
              r.season_ordinal +
              "</td><td>" +
              esc(r.rank_class) +
              " " +
              esc(r.level ?? "") +
              "</td><td>" +
              r.wins +
              "</td><td>" +
              r.losses +
              "</td><td>" +
              (r.match_id ? "Uma partida identificada" : "Snapshot independente") +
              "</td></tr>",
          )
          .join("") +
        "</tbody></table></div></details>"
      : '<p class="empty">Nenhum snapshot de rank disponível.</p>';
    restoreState(root, expanded);
  }
  function observedCards(items) {
    if (!items?.length)
      return '<p class="small muted">Não há cartas identificadas nos registros deste jogo. Isso não significa que o deck esteja vazio.</p>';
    return (
      '<div class="table-wrap"><table><thead><tr><th>Mínimo visto</th><th>Carta</th></tr></thead><tbody>' +
      items
        .map(
          (c) =>
            '<tr><td class="nowrap">≥ ' +
            esc(c.min_copies) +
            "</td><td>" +
            esc(c.name) +
            (c.name_en && c.name_en !== c.name
              ? '<div class="small muted">' + esc(c.name_en) + "</div>"
              : "") +
            '<div class="small muted">' +
            esc(c.types.join(" · ")) +
            "</div></td></tr>",
        )
        .join("") +
      "</tbody></table></div>"
    );
  }
  function gameDecklists(m) {
    let markup =
      m.games.length > 1
        ? '<details data-persist="match-union"><summary>Cartas observadas no confronto · ' +
          (m.opponent_observed_distinct || 0) +
          ' diferentes</summary><p class="small muted">Lista parcial: une os nomes e usa o maior mínimo visto por jogo, sem somar cópias. Pode incluir cartas usadas após sideboard.</p>' +
          observedCards(m.opponent_cards || []) +
          "</details>"
        : "";
    return (
      markup +
      m.games
        .map((g) => {
          const candidates = data.decks.filter((v) => v.composition_id === g.deck_id),
            own =
              data.decks.find((v) => g.deck_version_id && v.version_id === g.deck_version_id) ||
              (!g.deck_version_id && candidates.length === 1 ? candidates[0] : null),
            generated = g.opponent_generated_cards || [];
          return (
            '<details class="game-decklists" data-persist="game-' +
            g.game_number +
            '"><summary>Jogo ' +
            g.game_number +
            ' · listas de cartas</summary><div class="duel-decks"><section><h3>Seu deck capturado</h3>' +
            (own
              ? "<p>" +
                esc(own.deck_name) +
                '</p><details data-persist="own-' +
                g.game_number +
                '"><summary>Ver ' +
                own.main_count +
                " cartas · versão " +
                esc(own.version_id.slice(0, 8)) +
                "</summary>" +
                copyArea("deck", own.version_id) +
                cards(own.main) +
                (own.side_count ? "<h3>Sideboard</h3>" + cards(own.sideboard) : "") +
                "</details>"
              : g.deck_id
                ? '<p class="small muted">Não foi possível identificar com segurança a versão deste jogo.</p>'
                : '<p class="small muted">A composição deste jogo não foi capturada.</p>') +
            '</section><section class="opponent-deck"><h3>Cartas observadas do oponente</h3><p class="partial-label">Lista parcial</p><p class="small muted">Quantidades mínimas comprovadas neste jogo. Cartas desconhecidas não são preenchidas.</p>' +
            ((g.opponent_cards || []).length || generated.length
              ? copyArea("opponent", m.match_id, g.game_number)
              : "") +
            observedCards(g.opponent_cards || []) +
            (generated.length
              ? '<details data-persist="generated-' +
                g.game_number +
                '"><summary>Geradas ou copiadas · ' +
                generated.length +
                ' diferentes</summary><p class="small muted">Não são integrantes confirmadas da lista original.</p>' +
                observedCards(generated) +
                "</details>"
              : "") +
            "</section></div></details>"
          );
        })
        .join("")
    );
  }
  function details(id, opponentFocus = false, refreshing = false) {
    const m = data.matches.find((m) => m.match_id === id);
    if (!m) return;
    const dialog = $("details"),
      scroll = dialog.scrollTop,
      expanded = openState(dialog);
    detailId = id;
    $("details-title").textContent =
      (labels[m.result] || "Sem resultado") + " · " + (m.opponent_name || "Oponente não informado");
    $("details-body").innerHTML =
      '<p class="match-description">' +
      esc(m.deck_name || "Deck não identificado") +
      " · " +
      esc(type(m)) +
      '</p><div class="match-context"><span>' +
      esc(timeLabel(m)) +
      "</span><span>Duração: " +
      duration(m.duration_seconds) +
      "</span><span>Encerramento: " +
      esc(m.reason_label || "Não informado") +
      '</span></div><div class="table-wrap"><table><thead><tr><th>Jogo</th><th>Resultado</th><th>Ordem</th><th>Mulligans</th><th>Turno final</th><th>Duração</th><th>Versão</th></tr></thead><tbody>' +
      m.games
        .map(
          (g) =>
            "<tr><td>" +
            g.game_number +
            "</td><td>" +
            esc(labels[g.result] || "Sem resultado") +
            "</td><td>" +
            esc(g.on_play == null ? "Não informado" : g.on_play ? "Começou" : "Jogou depois") +
            "</td><td>" +
            esc(g.mulligans ?? "Não informado") +
            "</td><td>" +
            esc(g.last_turn ?? "Não informado") +
            "</td><td>" +
            duration(g.duration_seconds) +
            "</td><td>" +
            esc(g.deck_version_id?.slice(0, 8) || "—") +
            "</td></tr>",
        )
        .join("") +
      "</tbody></table></div>" +
      (m.games.length ? "" : '<p class="empty">O log antigo não contém contexto dos jogos.</p>') +
      gameDecklists(m) +
      '<details class="analysis-section" data-persist="evidence"><summary>Informações do registro</summary><p class="evidence">Resultado: ' +
      esc(m.evidence.result) +
      " · Formato: " +
      esc(m.evidence.format) +
      " · Série: " +
      esc(m.evidence.best_of) +
      " · Nome do deck: " +
      esc(m.evidence.deck_name) +
      '</p><p class="evidence">Ordem e mulligans são derivados dos eventos. Dados ausentes não são zero. O turno final conta turnos alternados dos jogadores.</p><p><code>' +
      esc(m.match_id) +
      "</code></p></details>";
    if (refreshing) {
      restoreState(dialog, expanded);
      dialog.scrollTop = scroll;
    }
    if (!dialog.open) dialog.showModal();
    if (opponentFocus) {
      const first = dialog.querySelector(".game-decklists");
      if (first) first.open = true;
      dialog.querySelector(".opponent-deck")?.scrollIntoView({ block: "nearest" });
    }
  }
  // O extrato mantém uma fotografia independente dos filtros da tela principal.
  let reportSnapshot = null,
    reportBaseFilters = {},
    reportRequestId = 0;
  function reportVersion(game, decks) {
    if (game.deck_version_id)
      return decks.find((v) => v.version_id === game.deck_version_id) || null;
    const candidates = decks.filter((v) => game.deck_id && v.composition_id === game.deck_id);
    return candidates.length === 1 ? candidates[0] : null;
  }
  function reportList(items, quantity) {
    return items?.length
      ? "<ul>" +
          items
            .map(
              (c) =>
                "<li>" + esc(quantity(c)) + " " + esc(c.name || "Carta " + c.arena_id) + "</li>",
            )
            .join("") +
          "</ul>"
      : '<p class="small muted">Não disponível.</p>';
  }
  function openReport() {
    reportBaseFilters = { ...filters() };
    const options = data.summary.options;
    $("report-deck").innerHTML =
      '<option value="">Todos os decks</option>' +
      options.decks
        .map((d) => '<option value="' + esc(d.id) + '">' + esc(d.name) + "</option>")
        .join("");
    $("report-event").innerHTML =
      '<option value="">Todos os tipos</option>' +
      options.events
        .map(
          (event) => '<option value="' + esc(event) + '">' + esc(queueLabel(event)) + "</option>",
        )
        .join("");
    $("report-deck").value = reportBaseFilters.deck || "";
    $("report-event").value = reportBaseFilters.event || "";
    invalidateReport();
    $("report-dialog").showModal();
  }
  function invalidateReport() {
    reportRequestId++;
    reportSnapshot = null;
    $("report-csv").disabled = true;
    $("report-error").hidden = true;
    $("report-generate").disabled = false;
    $("report-generate").textContent = "Gerar extrato";
    $("report-body").removeAttribute("aria-busy");
    $("report-body").innerHTML =
      '<p class="empty">Escolha o nome do deck e o tipo de partida e clique em Gerar extrato. Período e filtros adicionais seguem a seleção da página.</p>';
  }
  function reportFilters() {
    const wanted = { ...reportBaseFilters },
      deck = $("report-deck").value,
      event = $("report-event").value;
    if (deck) wanted.deck = deck;
    else delete wanted.deck;
    if (event) wanted.event = event;
    else delete wanted.event;
    if (deck !== (reportBaseFilters.deck || "")) delete wanted.version;
    if (event !== (reportBaseFilters.event || "")) delete wanted.ranked;
    return wanted;
  }
  async function generateReport() {
    const requestId = ++reportRequestId,
      wanted = reportFilters();
    reportSnapshot = null;
    $("report-csv").disabled = true;
    $("report-error").hidden = true;
    $("report-generate").disabled = true;
    $("report-generate").textContent = "Gerando…";
    $("report-body").setAttribute("aria-busy", "true");
    $("report-body").innerHTML =
      '<p class="empty" role="status">Consultando as partidas da seleção…</p>';
    try {
      if (wanted.from && wanted.to && wanted.from > wanted.to)
        throw new Error("A data inicial deve vir antes da data final.");
      let result;
      if (BOOTSTRAP.live) {
        const query = new URLSearchParams(wanted).toString(),
          responses = await Promise.all(
            ["/api/summary", "/api/matches", "/api/decks"].map((url) => fetch(url + "?" + query)),
          );
        const [summary, matches, decks] = await Promise.all(
          responses.map(async (response) => {
            const body = await response.json();
            if (!response.ok) throw new Error(body.error || "Falha ao consultar as partidas.");
            return body;
          }),
        );
        result = {
          summary,
          matches: matches.items,
          decks: decks.items,
          generated_at: matches.generated_at,
        };
      } else result = offlineFilter(wanted);
      if (requestId !== reportRequestId) return;
      renderReport(result, wanted);
    } catch (error) {
      if (requestId !== reportRequestId) return;
      $("report-error").textContent = error.message + " Tente gerar o extrato novamente.";
      $("report-error").hidden = false;
      $("report-body").innerHTML =
        '<p class="empty">Não foi possível gerar o extrato desta seleção.</p>';
    } finally {
      if (requestId === reportRequestId) {
        $("report-generate").disabled = false;
        $("report-generate").textContent = "Gerar extrato";
        $("report-body").removeAttribute("aria-busy");
      }
    }
  }
  function renderReport(result, wanted) {
    reportSnapshot = JSON.parse(
      JSON.stringify({
        matches: result.matches,
        decks: result.decks,
        summary: result.summary,
        filters: wanted,
      }),
    );
    const options = result.summary.options,
      s = reportSnapshot.summary.matches,
      deckOption = options.decks.find((d) => d.id === wanted.deck)?.name || "Todos os decks",
      modeOption = wanted.event ? queueLabel(wanted.event) : "Todos os tipos";
    const additional = {
      version: "Versão",
      tag: "Tag",
      format: "Formato",
      best_of: "Série",
      ranked: "Ranqueada",
      season: "Temporada",
      result: "Resultado",
    };
    const names = {
      version: (value) => options.versions.find((v) => v.id === value)?.name || value,
      result: (value) =>
        ({
          win: "Vitórias",
          loss: "Derrotas",
          draw: "Empates",
          known: "Confirmados",
          unknown: "Sem resultado",
        })[value] || value,
      ranked: (value) => ({ 1: "Sim", 0: "Não", unknown: "Não identificada" })[value] || value,
      best_of: (value) => (value === "unknown" ? "Não identificada" : "BO" + value),
    };
    const extras = Object.entries(additional)
      .filter(([key]) => wanted[key])
      .map(([key, label]) => label + ": " + (names[key] ? names[key](wanted[key]) : wanted[key]));
    const scope = [
      "Deck: " + deckOption,
      "Modalidade: " + modeOption,
      "Período: " + (wanted.from || "início") + " a " + (wanted.to || "mais recente"),
      ...extras,
    ].join(" · ");
    reportSnapshot.scope = scope;
    const games = reportSnapshot.matches
      .map((m) => {
        const heading =
          esc(timeLabel(m)) +
          " · " +
          esc(m.deck_name || "Deck não identificado") +
          " · " +
          esc(m.opponent_name || "Oponente não informado") +
          " · " +
          esc(labels[m.result] || "Sem resultado");
        const list = m.games.length
          ? m.games
              .map((g) => {
                const own = reportVersion(g, reportSnapshot.decks),
                  observed = g.opponent_cards || [],
                  generated = g.opponent_generated_cards || [];
                return (
                  '<section class="report-game"><h3>Jogo ' +
                  esc(g.game_number) +
                  " · " +
                  esc(labels[g.result] || "Sem resultado") +
                  '</h3><div class="report-lists"><div><h4>Seu deck capturado' +
                  (own
                    ? " · " + esc(own.deck_name) + " · versão " + esc(own.version_id.slice(0, 8))
                    : "") +
                  "</h4>" +
                  (own
                    ? copyArea("deck", own.version_id) +
                      reportList(own.main, (c) => c.quantity) +
                      (own.sideboard?.length
                        ? '<p class="report-note small muted">Sideboard</p>' +
                          reportList(own.sideboard, (c) => c.quantity)
                        : "")
                    : '<p class="small muted">Não disponível.</p>') +
                  "</div><div><h4>Cartas observadas de " +
                  esc(m.opponent_name || "oponente não informado") +
                  '</h4><p class="partial-label">Lista parcial</p><p class="small muted">Quantidades mínimas observadas; não representam o deck completo.</p>' +
                  (observed.length || generated.length
                    ? copyArea("opponent", m.match_id, g.game_number)
                    : "") +
                  reportList(observed, (c) => "≥ " + c.min_copies) +
                  (generated.length
                    ? '<p class="report-note small muted">Geradas ou copiadas · não confirmadas no deck original</p>' +
                      reportList(generated, (c) => "≥ " + c.min_copies)
                    : "") +
                  "</div></div></section>"
                );
              })
              .join("")
          : '<p class="small muted">Listas por jogo não disponíveis para esta partida.</p>';
        return (
          '<details class="report-match"><summary>' +
          heading +
          '</summary><p class="small muted">' +
          esc(type(m)) +
          "</p>" +
          list +
          "</details>"
        );
      })
      .join("");
    $("report-body").innerHTML =
      '<p class="small muted">' +
      esc(scope) +
      '</p><p class="report-summary">' +
      s.total +
      " partidas · " +
      s.wins +
      " vitórias · " +
      s.losses +
      " derrotas · " +
      s.draws +
      " empates · " +
      s.unknown +
      " sem resultado · " +
      rate(s.win_rate) +
      ' de vitória</p><p class="small muted report-note">O extrato inclui todas as páginas. As listas adversárias são parciais. Para incluir dados novos, clique em Gerar extrato novamente.</p>' +
      (games
        ? '<button id="report-expand" class="text-button" type="button">Expandir todas as partidas</button>' +
          games
        : '<p class="empty">Nenhuma partida nesta seleção.</p>');
    $("report-csv").disabled = !reportSnapshot.matches.length;
  }
  function reportCSV() {
    if (!reportSnapshot) return;
    const rows = [
      [
        "Partida",
        "Data e hora",
        "Deck",
        "Versão",
        "Formato",
        "Modalidade",
        "Série",
        "Resultado da partida",
        "Oponente",
        "Jogo",
        "Resultado do jogo",
        "Seu deck principal",
        "Seu sideboard",
        "Cartas observadas do oponente (lista parcial; quantidades mínimas)",
        "Cartas geradas ou copiadas (não confirmadas no deck original)",
        "Filtros aplicados",
      ],
    ];
    const ownList = (cards) =>
      cards?.length ? cards.map((c) => c.quantity + " " + c.name).join("\n") : "Não disponível";
    const observedList = (cards) =>
      cards?.length
        ? cards.map((c) => "≥ " + c.min_copies + " " + c.name).join("\n")
        : "Não disponível";
    for (const m of reportSnapshot.matches) {
      for (const g of m.games.length ? m.games : [null]) {
        const v = g ? reportVersion(g, reportSnapshot.decks) : null;
        rows.push([
          m.match_id,
          timeLabel(m),
          m.deck_name || "Não identificado",
          v?.version_id || "Não disponível",
          m.format || "Não identificado",
          queueLabel(m.event_name, m.ranked),
          m.best_of ? "BO" + m.best_of : "Não identificado",
          labels[m.result] || "Sem resultado",
          m.opponent_name || "Não identificado",
          g?.game_number ?? "Não disponível",
          g ? labels[g.result] || "Sem resultado" : "Não disponível",
          v ? ownList(v.main) : "Não disponível",
          v
            ? v.sideboard?.length
              ? ownList(v.sideboard)
              : "Vazio na composição capturada"
            : "Não disponível",
          g ? observedList(g.opponent_cards) : "Não disponível",
          g ? observedList(g.opponent_generated_cards) : "Não disponível",
          reportSnapshot.scope,
        ]);
      }
    }
    const cell = (value) => {
      let text = String(value ?? "");
      if (/^[\s\uFEFF]*[=+@\-\t\r]/.test(text)) text = "'" + text;
      return '"' + text.replace(/"/g, '""') + '"';
    };
    const csv = "\ufeff" + rows.map((row) => row.map(cell).join(";")).join("\r\n");
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" })),
      link = document.createElement("a");
    link.href = url;
    link.download = "extrato-mtg-arena.csv";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  // Atualização periódica: preservar foco e expansões durante a renderização.
  function focusAnchor() {
    const active = document.activeElement,
      root = active?.closest("#recent-matches, #matches, #decks, #rank, #details-body");
    if (!root || active.closest(".copy-deck-area")) return null;
    let selector;
    if (active.matches("[data-detail]"))
      selector = '[data-detail="' + CSS.escape(active.dataset.detail) + '"]';
    else if (active.matches("[data-opponent]"))
      selector = '[data-opponent="' + CSS.escape(active.dataset.opponent) + '"]';
    else if (active.matches("[data-copy-deck]"))
      selector = '[data-copy-deck="' + CSS.escape(active.dataset.copyDeck) + '"]';
    else if (active.matches("[data-copy-opponent]"))
      selector =
        '[data-copy-opponent="' +
        CSS.escape(active.dataset.copyOpponent) +
        '"][data-copy-game="' +
        CSS.escape(active.dataset.copyGame) +
        '"]';
    else if (active.matches("summary") && active.parentElement.dataset.persist)
      selector =
        'details[data-persist="' +
        CSS.escape(active.parentElement.dataset.persist) +
        '"] > summary';
    else if (active.matches(".tags-input, .save-tags")) {
      const version = active.closest("[data-version]");
      if (version)
        selector =
          '[data-version="' +
          CSS.escape(version.dataset.version) +
          '"] ' +
          (active.matches(".tags-input") ? ".tags-input" : ".save-tags");
    }
    return { root: root.id, selector };
  }
  function render(force) {
    const focus = focusAnchor();
    renderStats();
    renderRecent();
    renderMatches();
    renderDecks(force);
    renderEvolution();
    if (
      $("details").open &&
      detailId &&
      !document.activeElement?.closest("#details-body .copy-deck-area")
    )
      details(detailId, false, true);
    if (focus) {
      const target = focus.selector && $(focus.root).querySelector(focus.selector);
      (target || $("page-title")).focus({ preventScroll: true });
    }
  }
  function closeMenu(restoreFocus = true) {
    menuOpen = false;
    $("sidebar").classList.remove("is-open");
    $("sidebar").removeAttribute("role");
    $("sidebar").removeAttribute("aria-modal");
    $("nav-backdrop").hidden = true;
    $("open-menu").setAttribute("aria-expanded", "false");
    $("main-content").inert = false;
    document.body.classList.remove("menu-open");
    if (restoreFocus) $("open-menu").focus();
  }
  function setView(name, focus = false) {
    view = Object.hasOwn(views, name) ? name : "overview";
    for (const key of Object.keys(views)) $("tab-" + key).hidden = key !== view;
    for (const b of $("app-nav").querySelectorAll("[data-view]")) {
      if (b.dataset.view === view) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    }
    $("page-title").textContent = views[view][0];
    $("page-description").textContent = views[view][1];
    if (menuOpen) closeMenu(false);
    writeLocation();
    if (focus) {
      $("page-title").focus({ preventScroll: true });
      window.scrollTo({ top: 0, behavior: "instant" });
    }
  }
  function collectionStatus() {
    const c = data.summary.collection;
    $("live-label").textContent = stopped
      ? "Coleta encerrada"
      : !BOOTSTRAP.live
        ? "Consulta estática"
        : c?.error
          ? "Falha na coleta"
          : "Coleta ativa";
    $("status-dot").className =
      "status-dot" + (stopped || !BOOTSTRAP.live ? " offline" : c?.error ? " error" : "");
    $("collection-status").textContent = stopped
      ? "Reabra abrir_tabela.cmd para continuar."
      : !BOOTSTRAP.live
        ? "Importação de " + stamp(data.generated_at)
        : c?.error
          ? c.error
          : "A cada 15 segundos. Verificado " + stamp(c?.last_scan || data.generated_at) + ".";
  }
  async function update(force = false) {
    if (stopped) return;
    if (loading) {
      pending = true;
      pendingForce = pendingForce || force;
      return;
    }
    loading = true;
    $("refresh").setAttribute("aria-busy", "true");
    try {
      const f = filters();
      if (f.from && f.to && f.from > f.to)
        throw new Error("A data inicial deve vir antes da data final.");
      if (BOOTSTRAP.live) {
        const q = new URLSearchParams(f).toString(),
          responses = await Promise.all(
            ["/api/summary", "/api/matches", "/api/decks"].map((url) => fetch(url + "?" + q)),
          );
        const [summary, matches, decks] = await Promise.all(
          responses.map(async (r) => {
            const body = await r.json();
            if (!r.ok) throw new Error(body.error || "Falha ao consultar a base.");
            return body;
          }),
        );
        if (stopped) return;
        data = {
          summary,
          matches: matches.items,
          decks: decks.items,
          generated_at: matches.generated_at,
        };
      } else data = offlineFilter();
      const before = JSON.stringify(filters());
      options();
      if (before !== JSON.stringify(filters())) {
        pending = true;
        pendingForce = true;
      }
      render(force);
      $("error").hidden = true;
      collectionStatus();
    } catch (error) {
      $("error").textContent =
        error.message + " Os últimos dados foram mantidos. Use Atualizar para tentar novamente.";
      $("error").hidden = false;
    } finally {
      loading = false;
      $("refresh").removeAttribute("aria-busy");
      if (pending && !stopped) {
        const next = pendingForce;
        pending = false;
        pendingForce = false;
        update(next);
      }
    }
  }
  for (const field of fields)
    $("f-" + field).addEventListener("change", () => {
      page = 0;
      if (field === "deck") {
        $("f-version").value = "";
        options();
      }
      writeLocation();
      update(true);
    });
  $("clear").addEventListener("click", () => {
    for (const f of fields) $("f-" + f).value = "";
    page = 0;
    writeLocation();
    update(true);
  });
  $("refresh").addEventListener("click", () => update(true));
  $("stop").hidden = !BOOTSTRAP.live;
  $("stop").addEventListener("click", async () => {
    $("stop").disabled = true;
    $("stop").textContent = "Encerrando…";
    try {
      const response = await fetch("/api/stop", {
        method: "POST",
        headers: { "X-CSRF-Token": BOOTSTRAP.csrf },
      });
      if (!response.ok) throw new Error("Não foi possível encerrar a coleta.");
      stopped = true;
      clearInterval(refreshTimer);
      $("stop").textContent = "Coleta encerrada";
      $("refresh").disabled = true;
      for (const input of document.querySelectorAll(
        ".tags-input,.save-tags,.filters input,.filters select,.filters button",
      ))
        input.disabled = true;
      collectionStatus();
    } catch (error) {
      $("stop").disabled = false;
      $("stop").textContent = "Encerrar coleta";
      $("error").textContent = error.message;
      $("error").hidden = false;
    }
  });
  $("previous").addEventListener("click", () => {
    page--;
    renderMatches();
  });
  $("next").addEventListener("click", () => {
    page++;
    renderMatches();
  });
  $("period").addEventListener("change", renderEvolution);
  document.addEventListener("click", (event) => {
    const target = event.target.closest("[data-view]");
    if (target) setView(target.dataset.view, true);
  });
  $("open-menu").addEventListener("click", () => {
    menuOpen = true;
    $("sidebar").classList.add("is-open");
    $("sidebar").setAttribute("role", "dialog");
    $("sidebar").setAttribute("aria-modal", "true");
    $("main-content").inert = true;
    $("nav-backdrop").hidden = false;
    document.body.classList.add("menu-open");
    $("open-menu").setAttribute("aria-expanded", "true");
    $("close-menu").focus();
  });
  $("close-menu").addEventListener("click", () => closeMenu());
  $("nav-backdrop").addEventListener("click", () => closeMenu());
  document.addEventListener("keydown", (event) => {
    if (!menuOpen) return;
    if (event.key === "Escape") {
      event.preventDefault();
      closeMenu();
    }
    if (event.key === "Tab") {
      const nodes = Array.from(
          $("sidebar").querySelectorAll("button:not([hidden]):not(:disabled)"),
        ).filter((n) => n.getClientRects().length),
        first = nodes[0],
        last = nodes[nodes.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  });
  window.matchMedia("(min-width: 960px)").addEventListener("change", (e) => {
    if (e.matches && menuOpen) closeMenu(false);
  });
  for (const id of ["matches", "recent-matches"])
    $(id).addEventListener("click", (event) => {
      const b = event.target.closest("[data-detail],[data-opponent]");
      if (b) details(b.dataset.detail || b.dataset.opponent, Boolean(b.dataset.opponent));
    });
  $("close-details").addEventListener("click", () => $("details").close());
  $("details").addEventListener("close", () => {
    detailId = null;
  });
  $("report-open").addEventListener("click", openReport);
  $("report-close").addEventListener("click", () => $("report-dialog").close());
  $("report-dialog").addEventListener("close", invalidateReport);
  $("report-csv").addEventListener("click", reportCSV);
  $("report-form").addEventListener("submit", (event) => {
    event.preventDefault();
    generateReport();
  });
  for (const id of ["report-deck", "report-event"])
    $(id).addEventListener("change", invalidateReport);
  $("report-body").addEventListener("click", (event) => {
    if (event.target.id !== "report-expand") return;
    const entries = $("report-body").querySelectorAll(".report-match"),
      open = Array.from(entries).some((entry) => !entry.open);
    for (const entry of entries) entry.open = open;
    event.target.textContent = open ? "Recolher todas as partidas" : "Expandir todas as partidas";
  });
  $("decks").addEventListener("click", async (event) => {
    const button = event.target.closest(".save-tags");
    if (!button || !BOOTSTRAP.live || stopped) return;
    const article = button.closest("[data-version]"),
      version = article.dataset.version,
      status = article.querySelector(".tag-status");
    button.disabled = true;
    status.textContent = "Salvando…";
    try {
      const response = await fetch("/api/deck-versions/" + version + "/tags", {
        method: "PUT",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": BOOTSTRAP.csrf },
        body: JSON.stringify({
          tags: article
            .querySelector(".tags-input")
            .value.split(",")
            .map((t) => t.trim())
            .filter(Boolean),
        }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Falha ao salvar.");
      await update(true);
      const updated = document.querySelector('[data-version="' + version + '"] .tag-status');
      if (updated) updated.textContent = "Tags salvas nesta versão.";
    } catch (error) {
      status.textContent = error.message;
      button.disabled = false;
    }
  });
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-copy-deck],[data-copy-opponent]");
    if (!button) return;
    try {
      const source = button.closest("#report-dialog") && reportSnapshot ? reportSnapshot : data;
      const text = button.hasAttribute("data-copy-deck")
        ? decklistText(source.decks.find((v) => v.version_id === button.dataset.copyDeck))
        : opponentListText(
            source.matches.find((m) => m.match_id === button.dataset.copyOpponent),
            Number(button.dataset.copyGame),
          );
      copyText(button, text);
    } catch (error) {
      button.closest(".copy-deck-area").querySelector(".copy-deck-status").textContent =
        error.message;
    }
  });
  $("footer-mode").textContent = BOOTSTRAP.live
    ? "Coleta e atualização a cada 15 segundos. Tags são preservadas ao reimportar logs."
    : "Consulta sem servidor. Para coletar e editar tags, abra abrir_tabela.cmd; para gerar outra cópia, execute atualizar.cmd.";
  options();
  setView(initialView);
  render(true);
  collectionStatus();
  update();
  if (BOOTSTRAP.live) refreshTimer = setInterval(() => update(), 15000);
})();
