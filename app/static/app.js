(() => {
  "use strict";

  const state = {
    metric: "loot_res",
    sort: "score",
    dir: "desc",
    q: "",
    tribes: [],
    tribeList: [],
    tribeQuery: "",
    hideZero: false,
    offset: 0,
    limit: 50,
    status: null,
    detail: null,
    detailMetric: "loot_res",
    view: "leaderboard",
    guilds: null,
    guildSort: "combined",
    guildDir: "desc",
    guildQuery: "",
    guildHideZero: false,
    loading: false,
  };

  const $ = (id) => document.getElementById(id);
  let pendingReload = false;
  const nf = new Intl.NumberFormat("en-US");
  const compact = new Intl.NumberFormat("en-US", {
    notation: "compact",
    maximumFractionDigits: 1,
  });

  const METRIC_COLORS = {
    loot_res: "#e5b353",
    scavenge: "#45d19b",
    combined: "#58a6ff",
  };
  const METRIC_WORDS = {
    loot_res: "plundered",
    scavenge: "gathered",
    combined: "combined",
  };

  const fmt = (v) => (v === null || v === undefined ? "—" : nf.format(v));
  const fmtCompact = (v) => (v === null || v === undefined ? "—" : compact.format(v));

  function esc(value) {
    return String(value === null || value === undefined ? "" : value).replace(
      /[&<>"']/g,
      (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
    );
  }

  async function api(path, options = {}) {
    const res = await fetch(path, {
      headers: { Accept: "application/json" },
      ...options,
    });
    if (!res.ok) {
      let message = `${res.status} ${res.statusText}`;
      try {
        const body = await res.json();
        message = body.detail || body.message || message;
      } catch (_) {
        /* ignore */
      }
      throw new Error(message);
    }
    return res.json();
  }

  function toast(message, kind = "") {
    const box = $("toast");
    const el = document.createElement("div");
    el.className = "toast-item" + (kind ? " " + kind : "");
    el.textContent = message;
    box.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transition = "opacity .3s";
      setTimeout(() => el.remove(), 320);
    }, 4200);
  }

  function timeAgo(iso) {
    if (!iso) return "never";
    const then = Date.parse(iso);
    if (Number.isNaN(then)) return iso;
    const secs = Math.round((Date.now() - then) / 1000);
    if (secs < 45) return "just now";
    if (secs < 3600) return `${Math.round(secs / 60)} min ago`;
    if (secs < 86400) return `${Math.round(secs / 3600)} h ago`;
    return `${Math.round(secs / 86400)} d ago`;
  }

  function timeUntil(iso) {
    if (!iso) return "—";
    const ms = Date.parse(iso) - Date.now();
    if (Number.isNaN(ms)) return "—";
    if (ms <= 0) return "due now";
    const mins = Math.round(ms / 60000);
    if (mins < 60) return `in ${mins} min`;
    const hours = Math.round(ms / 3600000);
    if (hours < 48) return `in ${hours} h`;
    return `in ${Math.round(ms / 86400000)} d`;
  }

  function formatDate(iso) {
    if (!iso) return "—";
    const d = new Date(iso + "T00:00:00Z");
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleDateString("en-US", {
      month: "short",
      day: "numeric",
      year: "numeric",
      timeZone: "UTC",
    });
  }

  function formatDateTime(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString("en-US", {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      timeZone: "UTC",
      timeZoneName: "short",
    });
  }

  function shortDate(ts) {
    const d = new Date(ts);
    return d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  }

  function initial(name) {
    return (name || "?").trim().charAt(0).toUpperCase() || "?";
  }

  // ------------------------------------------------------------------ status

  function renderStatus(s) {
    const dot = $("statusDot");
    dot.className = "dot" + (s.running ? " busy" : s.last_error ? " error" : "");
    $("worldLabel").textContent = s.world;

    if (s.running) {
      $("lastUpdated").textContent = "Collecting data…";
    } else if (s.last_ok_poll && s.last_ok_poll.finished_at) {
      $("lastUpdated").textContent = "Updated " + timeAgo(s.last_ok_poll.finished_at);
    } else {
      $("lastUpdated").textContent = "No data yet";
    }

    $("statPlayers").textContent = fmt(s.players);
    const loot = s.metrics.loot_res;
    const scav = s.metrics.scavenge;
    $("statPlayersSub").textContent = `${fmt(loot.tracked)} with loot · ${fmt(scav.tracked)} with gather`;

    $("statLoot").textContent = fmtCompact(loot.total);
    $("statScav").textContent = fmtCompact(scav.total);

    const topText = (m) =>
      m.top_gainer
        ? `top 24h: ${m.top_gainer.name} +${fmt(m.top_gainer.delta_1d)}`
        : "best single day per player";
    $("statLootSub").textContent = topText(loot);
    $("statScavSub").textContent = topText(scav);

    $("statPolls").textContent = `${s.poll_interval_hours}h`;
    if (s.running) {
      $("statPollsSub").textContent = "refresh in progress…";
    } else if (s.next_poll_at) {
      $("statPollsSub").textContent = `poll interval · next ${timeUntil(s.next_poll_at)}`;
    } else {
      $("statPollsSub").textContent = "poll interval";
    }
  }

  async function loadStatus() {
    const s = await api("/api/status");
    state.status = s;
    renderStatus(s);
    if (state.guilds) renderGuilds();
    return s;
  }

  // ------------------------------------------------------------------ tribes

  async function loadTribes() {
    try {
      const data = await api("/api/tribes");
      state.tribeList = data.tribes || [];
      const existing = new Set(state.tribeList.map((t) => t.tag));
      state.tribes = state.tribes.filter((tag) => existing.has(tag));
      renderTribeOptions();
      updateTribeTrigger();
    } catch (_) {
      /* non fatal */
    }
  }

  function renderTribeOptions() {
    const query = state.tribeQuery.trim().toLowerCase();
    const options = state.tribeList.filter(
      (t) => !query || t.tag.toLowerCase().includes(query)
    );
    const container = $("tribeOptions");
    const empty = $("tribeEmpty");

    if (!options.length) {
      container.innerHTML = "";
      empty.classList.remove("hidden");
      return;
    }
    empty.classList.add("hidden");
    container.innerHTML = options
      .map(
        (t) => `
        <label class="multi-option">
          <input type="checkbox" value="${esc(t.tag)}" ${
          state.tribes.includes(t.tag) ? "checked" : ""
        }>
          <span class="tag">${esc(t.tag)}</span>
          <span class="n">${fmt(t.players)}</span>
        </label>`
      )
      .join("");
  }

  function updateTribeTrigger() {
    const count = state.tribes.length;
    const all = state.tribeList.length;
    const label = $("tribeTriggerLabel");
    const badge = $("tribeCount");

    if (!count || count === all) {
      label.textContent = "All tribes";
    } else if (count === 1) {
      label.textContent = state.tribes[0];
    } else if (count === 2) {
      label.textContent = `${state.tribes[0]}, ${state.tribes[1]}`;
    } else {
      label.textContent = `${state.tribes[0]} +${count - 1}`;
    }
    badge.textContent = String(count);
    badge.classList.toggle("hidden", count === 0 || count === all);
  }

  function positionTribePanel() {
    const trigger = $("tribeTrigger");
    const panel = $("tribePanel");
    const rect = trigger.getBoundingClientRect();
    const width = Math.max(rect.width, 300);
    let left = rect.left;
    if (left + width > window.innerWidth - 12) {
      left = window.innerWidth - width - 12;
    }
    panel.style.width = `${width}px`;
    panel.style.left = `${Math.max(12, left)}px`;
    const spaceBelow = window.innerHeight - rect.bottom - 12;
    const spaceAbove = rect.top - 12;
    if (spaceBelow < 280 && spaceAbove > spaceBelow) {
      panel.style.top = "auto";
      panel.style.bottom = `${window.innerHeight - rect.top + 6}px`;
    } else {
      panel.style.bottom = "auto";
      panel.style.top = `${rect.bottom + 6}px`;
    }
  }

  function toggleTribePanel(force) {
    const panel = $("tribePanel");
    const trigger = $("tribeTrigger");
    const open = typeof force === "boolean" ? force : panel.classList.contains("hidden");
    if (open) {
      state.tribeQuery = "";
      $("tribeSearch").value = "";
      renderTribeOptions();
      positionTribePanel();
      panel.classList.remove("hidden");
      trigger.setAttribute("aria-expanded", "true");
      setTimeout(() => $("tribeSearch").focus(), 0);
    } else {
      panel.classList.add("hidden");
      trigger.setAttribute("aria-expanded", "false");
    }
  }

  function closeTribePanel() {
    toggleTribePanel(false);
  }

  // ------------------------------------------------------------------ guilds

  async function loadGuilds() {
    try {
      const data = await api("/api/guilds");
      state.guilds = data;
      renderGuilds();
    } catch (err) {
      toast("Could not load guild ranking: " + err.message, "error");
    }
  }

  function guildSortValue(guild, key) {
    if (key === "tag") return (guild.tag || "").toLowerCase();
    return guild[key] === undefined ? 0 : guild[key];
  }

  function renderGuilds() {
    const data = state.guilds;
    const stats = $("guildStats");
    const tbody = $("guildTbody");

    if (!data || !data.guilds.length) {
      stats.innerHTML =
        '<div class="m-stat"><div class="k">Guilds</div><div class="v">0</div></div>' +
        '<div class="m-stat"><div class="k">Players in guilds</div><div class="v">0</div></div>' +
        '<div class="m-stat"><div class="k">Combined</div><div class="v">—</div></div>' +
        '<div class="m-stat"><div class="k">Top guild</div><div class="v">—</div></div>';
      tbody.innerHTML =
        '<tr><td colspan="9"><div class="empty">No guild data yet.</div></td></tr>';
      return;
    }

    const top = data.guilds[0];
    const unassigned = Math.max(
      0,
      (state.status ? state.status.players : 0) - data.totals.players
    );
    stats.innerHTML = `
      <div class="m-stat">
        <div class="k">Guilds</div>
        <div class="v">${fmt(data.totals.guilds)}</div>
        <div class="s">${fmt(data.totals.players)} players in guilds</div>
      </div>
      <div class="m-stat">
        <div class="k">Combined total</div>
        <div class="v" style="color:var(--gold)">${fmtCompact(data.totals.combined)}</div>
        <div class="s">${fmtCompact(data.totals.loot_res)} plundered · ${fmtCompact(
      data.totals.scavenge
    )} gathered</div>
      </div>
      <div class="m-stat">
        <div class="k">Top guild</div>
        <div class="v" style="color:var(--blue);font-size:20px">${esc(top.tag)}</div>
        <div class="s">${fmt(top.combined)} combined</div>
      </div>
      <div class="m-stat">
        <div class="k">No guild</div>
        <div class="v">${fmt(unassigned)}</div>
        <div class="s">players not counted</div>
      </div>
    `;

    const query = state.guildQuery.trim().toLowerCase();
    let rows = data.guilds.filter((g) => !query || g.tag.toLowerCase().includes(query));
    if (state.guildHideZero) rows = rows.filter((g) => g.combined > 0);

    rows = [...rows].sort((a, b) => {
      const av = guildSortValue(a, state.guildSort);
      const bv = guildSortValue(b, state.guildSort);
      if (av < bv) return state.guildDir === "asc" ? -1 : 1;
      if (av > bv) return state.guildDir === "asc" ? 1 : -1;
      return a.rank - b.rank;
    });

    document.querySelectorAll("#guildPanel th[data-gsort]").forEach((th) => {
      const key = th.dataset.gsort;
      th.classList.toggle("sorted", key === state.guildSort);
      const arrow = th.querySelector(".arrow");
      if (arrow) {
        arrow.textContent =
          key === state.guildSort ? (state.guildDir === "asc" ? "↑" : "↓") : "↕";
      }
    });

    if (!rows.length) {
      tbody.innerHTML =
        '<tr><td colspan="9"><div class="empty">No guilds match these filters.</div></td></tr>';
      return;
    }

    const maxCombined = Math.max(1, ...data.guilds.map((g) => g.combined));
    tbody.innerHTML = rows
      .map((g) => {
        const pct = Math.max(0, Math.min(100, (g.combined / maxCombined) * 100));
        const medal = g.rank <= 3 ? ` rank-${g.rank}` : "";
        return `
          <tr data-tag="${esc(g.tag)}">
            <td class="num"><span class="rank-badge${medal}">${g.rank}</span></td>
            <td><span class="tribe-pill">${esc(g.tag)}</span></td>
            <td class="num">${fmt(g.players)}</td>
            <td class="num">${fmt(g.points)}</td>
            <td class="num">${fmt(g.villages)}</td>
            <td class="num"><span class="score">${fmt(g.loot_res)}</span></td>
            <td class="num"><span class="score green">${fmt(g.scavenge)}</span></td>
            <td class="num">
              <div class="guild-combined">
                <span class="score" style="color:var(--blue)">${fmt(g.combined)}</span>
                <span class="bar-track"><span class="bar-fill" style="width:${pct}%"></span></span>
              </div>
            </td>
            <td class="num">${fmt(g.avg)}</td>
          </tr>`;
      })
      .join("");
  }

  function openGuild(tag) {
    state.tribes = [tag];
    state.q = "";
    $("search").value = "";
    updateTribeTrigger();
    state.offset = 0;
    setView("leaderboard");
    loadPlayers();
  }

  function setView(view) {
    state.view = view;
    document.querySelectorAll("[data-view]").forEach((tab) => {
      tab.classList.toggle("active", tab.dataset.view === view);
    });
    $("leaderboardPanel").classList.toggle("hidden", view !== "leaderboard");
    $("guildPanel").classList.toggle("hidden", view !== "guilds");
    $("viewHint").textContent =
      view === "leaderboard"
        ? "Per-player records & deltas"
        : "All guilds ranked by combined resources";
    if (view === "guilds" && !state.guilds) loadGuilds();
  }

  // ------------------------------------------------------------------ table
  function deltaHTML(v, title) {
    const tip = title ? ` title="${esc(title)}"` : "";
    if (v === null || v === undefined) return `<span class="none"${tip}>—</span>`;
    const cls = v > 0 ? "pos" : v < 0 ? "neg" : "";
    const sign = v > 0 ? "+" : "";
    return `<span class="delta ${cls}"${tip}>${sign}${nf.format(v)}</span>`;
  }

  function leaderboardHeaderHTML(label) {
    const sortable = (key, text) =>
      `<th class="num sortable" data-sort="${key}">${esc(text)} <span class="arrow">↕</span></th>`;
    if (state.metric === "combined") {
      return `<tr>
        <th class="num" style="width:52px">#</th>
        <th class="sortable" data-sort="name">Player <span class="arrow">↕</span></th>
        <th>Tribe</th>
        ${sortable("points", "Points")}
        ${sortable("villages", "Villages")}
        ${sortable("loot_res", "Plundered")}
        ${sortable("scavenge", "Gathered")}
        ${sortable("combined", "Combined")}
        ${sortable("delta_1d", "Δ 24h")}
        ${sortable("delta_7d", "Δ 7d")}
      </tr>`;
    }
    return `<tr>
      <th class="num" style="width:52px">#</th>
      <th class="sortable" data-sort="name">Player <span class="arrow">↕</span></th>
      <th>Tribe</th>
      ${sortable("points", "Points")}
      ${sortable("villages", "Villages")}
      ${sortable("score", label)}
      <th>Set on</th>
      ${sortable("delta_1d", "Δ 24h")}
      ${sortable("delta_7d", "Δ 7d")}
    </tr>`;
  }

  function renderTable(data) {
    const tbody = $("tbody");
    const combined = state.metric === "combined";
    const colspan = combined ? 10 : 9;

    $("leaderboardHead").innerHTML = leaderboardHeaderHTML(data.label);

    document.querySelectorAll("#leaderboardPanel thead th[data-sort]").forEach((th) => {
      const key = th.dataset.sort;
      th.classList.toggle("sorted", key === state.sort);
      const arrow = th.querySelector(".arrow");
      if (arrow) {
        arrow.textContent = key === state.sort ? (state.dir === "asc" ? "↑" : "↓") : "↕";
      }
    });

    if (!data.rows.length) {
      const running = state.status && state.status.running;
      const msg = running
        ? "Collecting initial data from en159… this can take a minute."
        : state.q || state.tribes.length || state.hideZero
        ? "No players match these filters."
        : "No data yet. The first poll starts automatically.";
      tbody.innerHTML = `<tr><td colspan="${colspan}"><div class="empty"><div class="big">${
        running ? "⏳" : "⚔"
      }</div>${esc(msg)}</div></td></tr>`;
      $("pagerInfo").textContent = "—";
      $("prevBtn").disabled = true;
      $("nextBtn").disabled = true;
      return;
    }

    const parts = [];
    data.rows.forEach((r, i) => {
      const rank = data.offset + i + 1;
      const d1tip = r.delta_1d_at
        ? `Compared with the ${formatDateTime(r.delta_1d_at)} poll`
        : "No ~24h baseline poll yet";
      const d7tip = r.delta_7d_at
        ? `Compared with the ${formatDateTime(r.delta_7d_at)} poll`
        : "No ~7d baseline poll yet";
      const playerCell = `
        <td>
          <div class="player-cell">
            <div class="avatar">${esc(initial(r.name))}</div>
            <div class="player-name" title="${esc(r.name)}">${esc(r.name)}</div>
          </div>
        </td>
        <td>${r.tribe ? `<span class="tribe-pill">${esc(r.tribe)}</span>` : '<span class="none">—</span>'}</td>
        <td class="num">${fmt(r.points)}</td>
        <td class="num">${fmt(r.villages)}</td>`;

      if (combined) {
        parts.push(`
          <tr data-id="${r.id}">
            <td class="idx num">${rank}</td>
            ${playerCell}
            <td class="num"><span class="score">${fmt(r.loot_res)}</span></td>
            <td class="num"><span class="score green">${fmt(r.scavenge)}</span></td>
            <td class="num"><span class="score" style="color:var(--blue)">${fmt(r.combined)}</span></td>
            <td class="num">${deltaHTML(r.delta_1d, d1tip)}</td>
            <td class="num">${deltaHTML(r.delta_7d, d7tip)}</td>
          </tr>
        `);
      } else {
        const isLoot = state.metric === "loot_res";
        parts.push(`
          <tr data-id="${r.id}">
            <td class="idx num">${rank}</td>
            ${playerCell}
            <td class="num"><span class="score${isLoot ? "" : " green"}">${fmt(r.score)}</span></td>
            <td><span class="date">${formatDate(r.record_date)}</span></td>
            <td class="num">${deltaHTML(r.delta_1d, d1tip)}</td>
            <td class="num">${deltaHTML(r.delta_7d, d7tip)}</td>
          </tr>
        `);
      }
    });
    tbody.innerHTML = parts.join("");

    const from = data.offset + 1;
    const to = data.offset + data.rows.length;
    $("pagerInfo").textContent = `Showing ${fmt(from)}–${fmt(to)} of ${fmt(data.total)} players`;
    $("prevBtn").disabled = data.offset <= 0;
    $("nextBtn").disabled = data.offset + data.limit >= data.total;
  }

  async function loadPlayers() {
    if (state.loading) {
      pendingReload = true;
      return;
    }
    state.loading = true;
    try {
      const params = new URLSearchParams({
        metric: state.metric,
        q: state.q,
        sort: state.sort,
        direction: state.dir,
        limit: String(state.limit),
        offset: String(state.offset),
        hide_zero: state.hideZero ? "true" : "false",
      });
      const allTribesSelected =
        state.tribeList.length > 0 && state.tribes.length === state.tribeList.length;
      if (state.tribes.length && !allTribesSelected) {
        for (const tag of state.tribes) params.append("tribe", tag);
      }
      const data = await api("/api/players?" + params.toString());
      renderTable(data);
    } catch (err) {
      toast("Could not load players: " + err.message, "error");
    } finally {
      state.loading = false;
      if (pendingReload) {
        pendingReload = false;
        loadPlayers();
      }
    }
  }

  // ------------------------------------------------------------------ modal

  function renderModal() {
    const d = state.detail;
    if (!d) return;
    const p = d.player;
    $("mName").textContent = p.name;
    $("mAvatar").textContent = initial(p.name);
    const tribe = p.tribe
      ? `<span class="tribe-pill">${esc(p.tribe)}</span>`
      : '<span class="none">no tribe</span>';
    $("mMeta").innerHTML = `
      <span>${tribe}</span>
      <span>· ${fmt(p.points)} points</span>
      <span>· ${fmt(p.villages)} villages</span>
      <span>· combined ${fmt(d.metrics.combined.score)}</span>
      ${p.rank ? `<span>· rank #${fmt(p.rank)}</span>` : ""}
      <span>· tracked since ${formatDate((p.first_seen || "").slice(0, 10))}</span>
    `;

    const metric = d.metrics[state.detailMetric];
    const color = METRIC_COLORS[state.detailMetric];
    const isCombined = state.detailMetric === "combined";
    const statTitle = isCombined
      ? "Combined total"
      : `Best day (${METRIC_WORDS[state.detailMetric]})`;
    const m1tip = metric.delta_1d_at
      ? `Compared with the ${formatDateTime(metric.delta_1d_at)} poll`
      : "No ~24h baseline poll yet";
    const m7tip = metric.delta_7d_at
      ? `Compared with the ${formatDateTime(metric.delta_7d_at)} poll`
      : "No ~7d baseline poll yet";
    $("mStats").innerHTML = `
      <div class="m-stat"><div class="k">${statTitle}</div><div class="v" style="color:${color}">${fmt(metric.score)}</div></div>
      <div class="m-stat"><div class="k">Record set on</div><div class="v">${formatDate(metric.record_date)}</div></div>
      <div class="m-stat"><div class="k">Δ 24h</div><div class="v">${deltaHTML(metric.delta_1d, m1tip)}</div></div>
      <div class="m-stat"><div class="k">Δ 7d</div><div class="v">${deltaHTML(metric.delta_7d, m7tip)}</div></div>
    `;

    document.querySelectorAll("[data-mmetric]").forEach((tab) => {
      const active = tab.dataset.mmetric === state.detailMetric;
      tab.classList.toggle("active", active);
      tab.classList.toggle("gold", active && state.detailMetric === "loot_res");
      tab.classList.toggle("green", active && state.detailMetric === "scavenge");
      tab.classList.toggle("blue", active && state.detailMetric === "combined");
    });

    $("mChartTitle").textContent = isCombined
      ? "Combined resources — record growth"
      : `${metric.label} — record growth`;
    $("mLegendDot").style.background = color;
    $("mLegendText").textContent = isCombined ? "plundered + gathered" : "best single day";
    if (isCombined) {
      const components = metric.components || {};
      const loot = components.loot_res || {};
      const scav = components.scavenge || {};
      $("mNote").textContent =
        `Combined = plundered record ${fmt(loot.score)} (${formatDate(loot.record_date)}) + ` +
        `gathered record ${fmt(scav.score)} (${formatDate(scav.record_date)}). ` +
        "The line is the sum of both records at each poll.";
    } else {
      $("mNote").textContent =
        "The line shows the player's best-day record as captured by each poll. Flat sections mean the record was not beaten. " +
        "Snapshot history starts when this tracker is first run; InnoGames does not provide historical daily totals.";
    }

    drawChart($("mChart"), metric.history, color);
  }

  function drawChart(container, series, color) {
    container.innerHTML = "";
    if (!series || series.length === 0) {
      container.innerHTML =
        '<div class="empty"><div class="big">📈</div>No history recorded yet.<br><span class="small">The tracker needs at least one poll.</span></div>';
      return;
    }

    const NS = "http://www.w3.org/2000/svg";
    const W = 780;
    const H = 260;
    const pad = { l: 66, r: 16, t: 18, b: 34 };
    const pts = series.map((p) => ({
      t: Date.parse(p.polled_at),
      v: p.score,
      raw: p,
    }));
    const maxV = Math.max(1, ...pts.map((p) => p.v));
    const minT = pts[0].t;
    const maxT = pts[pts.length - 1].t;
    const spanT = Math.max(1, maxT - minT);
    const x = (t) => pad.l + ((t - minT) / spanT) * (W - pad.l - pad.r);
    const y = (v) => pad.t + (1 - v / maxV) * (H - pad.t - pad.b);

    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("class", "chart");
    svg.style.height = "auto";

    const defs = document.createElementNS(NS, "defs");
    const grad = document.createElementNS(NS, "linearGradient");
    grad.setAttribute("id", "areaGrad");
    grad.setAttribute("x1", "0");
    grad.setAttribute("y1", "0");
    grad.setAttribute("x2", "0");
    grad.setAttribute("y2", "1");
    const stop1 = document.createElementNS(NS, "stop");
    stop1.setAttribute("offset", "0%");
    stop1.setAttribute("stop-color", color);
    stop1.setAttribute("stop-opacity", "0.22");
    const stop2 = document.createElementNS(NS, "stop");
    stop2.setAttribute("offset", "100%");
    stop2.setAttribute("stop-color", color);
    stop2.setAttribute("stop-opacity", "0");
    grad.append(stop1, stop2);
    defs.appendChild(grad);
    svg.appendChild(defs);

    const grid = 4;
    for (let i = 0; i <= grid; i++) {
      const val = (maxV * i) / grid;
      const yy = y(val);
      const line = document.createElementNS(NS, "line");
      line.setAttribute("x1", pad.l);
      line.setAttribute("x2", W - pad.r);
      line.setAttribute("y1", yy);
      line.setAttribute("y2", yy);
      line.setAttribute("stroke", "#1b2735");
      line.setAttribute("stroke-width", "1");
      line.setAttribute("vector-effect", "non-scaling-stroke");
      svg.appendChild(line);

      const label = document.createElementNS(NS, "text");
      label.setAttribute("x", pad.l - 8);
      label.setAttribute("y", yy + 3.5);
      label.setAttribute("text-anchor", "end");
      label.setAttribute("fill", "#5f7183");
      label.setAttribute("font-size", "10.5");
      label.textContent = compact.format(val);
      svg.appendChild(label);
    }

    const areaD =
      `M ${x(minT).toFixed(1)} ${y(0).toFixed(1)} ` +
      pts.map((p) => `L ${x(p.t).toFixed(1)} ${y(p.v).toFixed(1)}`).join(" ") +
      ` L ${x(maxT).toFixed(1)} ${y(0).toFixed(1)} Z`;
    const area = document.createElementNS(NS, "path");
    area.setAttribute("d", areaD);
    area.setAttribute("fill", "url(#areaGrad)");
    svg.appendChild(area);

    const lineD = pts
      .map((p, i) => `${i ? "L" : "M"} ${x(p.t).toFixed(1)} ${y(p.v).toFixed(1)}`)
      .join(" ");
    const path = document.createElementNS(NS, "path");
    path.setAttribute("d", lineD);
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", color);
    path.setAttribute("stroke-width", "2");
    path.setAttribute("stroke-linecap", "round");
    path.setAttribute("stroke-linejoin", "round");
    path.setAttribute("vector-effect", "non-scaling-stroke");
    svg.appendChild(path);

    const last = pts[pts.length - 1];
    const dot = document.createElementNS(NS, "circle");
    dot.setAttribute("cx", x(last.t));
    dot.setAttribute("cy", y(last.v));
    dot.setAttribute("r", "3.5");
    dot.setAttribute("fill", color);
    dot.setAttribute("stroke", "#0a1017");
    dot.setAttribute("stroke-width", "2");
    dot.setAttribute("vector-effect", "non-scaling-stroke");
    const title = document.createElementNS(NS, "title");
    title.textContent = `${formatDate(last.raw.record_date)} · ${fmt(last.v)}`;
    dot.appendChild(title);
    svg.appendChild(dot);

    const xTicks = [minT];
    if (maxT - minT > 86400000) xTicks.push(minT + (maxT - minT) / 2);
    if (maxT > minT) xTicks.push(maxT);
    xTicks.forEach((t, i) => {
      const text = document.createElementNS(NS, "text");
      text.setAttribute("x", x(t));
      text.setAttribute("y", H - 12);
      text.setAttribute("text-anchor", i === 0 ? "start" : i === xTicks.length - 1 ? "end" : "middle");
      text.setAttribute("fill", "#5f7183");
      text.setAttribute("font-size", "10.5");
      text.textContent = shortDate(t);
      svg.appendChild(text);
    });

    container.appendChild(svg);
  }

  async function openPlayer(id) {
    try {
      const d = await api(`/api/player/${id}?days=120`);
      state.detail = d;
      state.detailMetric = state.metric;
      renderModal();
      $("modal").classList.remove("hidden");
      document.body.style.overflow = "hidden";
      $("modalClose").focus();
    } catch (err) {
      toast("Could not load player: " + err.message, "error");
    }
  }

  function closeModal() {
    $("modal").classList.add("hidden");
    document.body.style.overflow = "";
    state.detail = null;
  }

  // ------------------------------------------------------------------ actions

  async function pollUntilIdle() {
    for (let i = 0; i < 100; i++) {
      await new Promise((r) => setTimeout(r, 3000));
      try {
        const s = await loadStatus();
        if (!s.running) {
          await Promise.all([loadTribes(), loadPlayers(), loadGuilds()]);
          toast("Data updated.", "ok");
          return;
        }
      } catch (_) {
        /* keep waiting */
      }
    }
  }

  async function refreshNow() {
    const btn = $("refreshBtn");
    if (btn.disabled) return;
    btn.disabled = true;
    btn.classList.add("spin");
    btn.textContent = "Refreshing";
    try {
      const r = await api("/api/refresh", { method: "POST" });
      toast(r.message, r.started ? "" : "error");
      if (r.started) await pollUntilIdle();
    } catch (err) {
      toast("Refresh failed: " + err.message, "error");
    } finally {
      btn.disabled = false;
      btn.classList.remove("spin");
      btn.textContent = "Refresh now";
    }
  }

  function setMetric(metric) {
    state.metric = metric;
    state.sort = metric === "combined" ? "combined" : "score";
    state.dir = "desc";
    state.offset = 0;
    document.querySelectorAll("[data-metric]").forEach((tab) => {
      const active = tab.dataset.metric === metric;
      tab.classList.toggle("active", active);
      tab.classList.toggle("gold", active && metric === "loot_res");
      tab.classList.toggle("green", active && metric === "scavenge");
      tab.classList.toggle("blue", active && metric === "combined");
    });
    $("exportBtn").href = `/api/export.csv?metric=${metric}`;
    loadPlayers();
  }

  // ------------------------------------------------------------------ wiring

  function bind() {
    document.querySelectorAll("[data-view]").forEach((tab) => {
      tab.addEventListener("click", () => setView(tab.dataset.view));
    });

    $("guildSearch").addEventListener("input", (e) => {
      state.guildQuery = e.target.value;
      renderGuilds();
    });

    $("guildHideZero").addEventListener("change", (e) => {
      state.guildHideZero = e.target.checked;
      renderGuilds();
    });

    document.querySelectorAll("#guildPanel th[data-gsort]").forEach((th) => {
      th.addEventListener("click", () => {
        const key = th.dataset.gsort;
        if (state.guildSort === key) {
          state.guildDir = state.guildDir === "desc" ? "asc" : "desc";
        } else {
          state.guildSort = key;
          state.guildDir = key === "tag" ? "asc" : "desc";
        }
        renderGuilds();
      });
    });

    $("guildTbody").addEventListener("click", (e) => {
      const tr = e.target.closest("tr[data-tag]");
      if (tr) openGuild(tr.dataset.tag);
    });

    document.querySelectorAll("[data-metric]").forEach((tab) => {
      tab.addEventListener("click", () => setMetric(tab.dataset.metric));
    });

    $("leaderboardTable").addEventListener("click", (e) => {
      const th = e.target.closest("th[data-sort]");
      if (!th) return;
      const key = th.dataset.sort;
      if (state.sort === key) {
        state.dir = state.dir === "desc" ? "asc" : "desc";
      } else {
        state.sort = key;
        state.dir = key === "name" ? "asc" : "desc";
      }
      state.offset = 0;
      loadPlayers();
    });

    let searchTimer = null;
    $("search").addEventListener("input", (e) => {
      clearTimeout(searchTimer);
      const value = e.target.value;
      searchTimer = setTimeout(() => {
        state.q = value.trim();
        state.offset = 0;
        loadPlayers();
      }, 250);
    });

    $("tribeTrigger").addEventListener("click", (e) => {
      e.stopPropagation();
      toggleTribePanel();
    });

    $("tribeSearch").addEventListener("input", (e) => {
      state.tribeQuery = e.target.value;
      renderTribeOptions();
    });

    $("tribeOptions").addEventListener("change", (e) => {
      const checkbox = e.target.closest('input[type="checkbox"]');
      if (!checkbox) return;
      const tag = checkbox.value;
      if (checkbox.checked) {
        if (!state.tribes.includes(tag)) state.tribes.push(tag);
      } else {
        state.tribes = state.tribes.filter((t) => t !== tag);
      }
      updateTribeTrigger();
      state.offset = 0;
      loadPlayers();
    });

    $("tribeClear").addEventListener("click", () => {
      state.tribes = [];
      renderTribeOptions();
      updateTribeTrigger();
      state.offset = 0;
      loadPlayers();
    });

    $("tribeSelectAll").addEventListener("click", () => {
      state.tribes = state.tribeList.map((t) => t.tag);
      renderTribeOptions();
      updateTribeTrigger();
      state.offset = 0;
      loadPlayers();
    });

    document.addEventListener("click", (e) => {
      const panel = $("tribePanel");
      if (panel.classList.contains("hidden")) return;
      if (panel.contains(e.target) || $("tribeTrigger").contains(e.target)) return;
      closeTribePanel();
    });

    window.addEventListener("resize", () => {
      if (!$("tribePanel").classList.contains("hidden")) positionTribePanel();
    });

    window.addEventListener(
      "scroll",
      (e) => {
        const panel = $("tribePanel");
        if (panel.classList.contains("hidden")) return;
        if (panel.contains(e.target)) return;
        positionTribePanel();
      },
      true
    );

    $("hideZero").addEventListener("change", (e) => {
      state.hideZero = e.target.checked;
      state.offset = 0;
      loadPlayers();
    });

    $("prevBtn").addEventListener("click", () => {
      state.offset = Math.max(0, state.offset - state.limit);
      loadPlayers();
    });

    $("nextBtn").addEventListener("click", () => {
      state.offset += state.limit;
      loadPlayers();
    });

    $("tbody").addEventListener("click", (e) => {
      const tr = e.target.closest("tr[data-id]");
      if (tr) openPlayer(Number(tr.dataset.id));
    });

    $("refreshBtn").addEventListener("click", refreshNow);
    $("modalClose").addEventListener("click", closeModal);
    $("modal").addEventListener("click", (e) => {
      if (e.target.id === "modal") closeModal();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeModal();
        closeTribePanel();
      }
    });

    document.querySelectorAll("[data-mmetric]").forEach((tab) => {
      tab.addEventListener("click", () => {
        state.detailMetric = tab.dataset.mmetric;
        renderModal();
      });
    });

    $("exportBtn").href = `/api/export.csv?metric=${state.metric}`;
  }

  async function init() {
    bind();
    try {
      await Promise.all([loadStatus(), loadTribes(), loadGuilds()]);
      await loadPlayers();
    } catch (err) {
      toast("Could not reach the tracker API: " + err.message, "error");
    }

    // Refresh the header/status periodically.
    setInterval(async () => {
      try {
        const s = await loadStatus();
        if (s.running) {
          $("lastUpdated").textContent = "Collecting data…";
        }
      } catch (_) {
        /* ignore */
      }
    }, 60000);

    // While the very first poll is running, update the empty table.
    let attempts = 0;
    const initialWatcher = setInterval(async () => {
      attempts += 1;
      if (attempts > 60) {
        clearInterval(initialWatcher);
        return;
      }
      try {
        const s = await loadStatus();
        if (!s.running && s.players > 0) {
          clearInterval(initialWatcher);
          await Promise.all([loadTribes(), loadPlayers(), loadGuilds()]);
        } else if (s.running) {
          await loadPlayers();
        }
      } catch (_) {
        /* ignore */
      }
    }, 5000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
