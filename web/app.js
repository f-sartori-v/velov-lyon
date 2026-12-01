/* Vélo'v station stress: maps 1-3. Reads pre-computed JSON in data/ (built by
   src/build_web.py); map 3 reads data/now.json or the live GBFS feed. The browser only
   displays: the heaviest step here is a neighbourhood mean for the stress zones. */
(() => {
  "use strict";
  const GBFS_STATUS = "https://download.data.grandlyon.com/files/rdata/jcd_jcdecaux.jcdvelov/station_status.json";
  const WD = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const WD_LONG = { Mon: "Monday", Tue: "Tuesday", Wed: "Wednesday", Thu: "Thursday", Fri: "Friday", Sat: "Saturday", Sun: "Sunday" };
  const ZONE_RADIUS_M = 400, ZONE_MIN = 0.4, RARE = 0.10;
  const $ = (s) => document.querySelector(s);
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const pct = (x) => x == null ? "–" : Math.round(x * 100) + " %";
  const n1 = (x) => x == null ? "–" : (Math.round(x * 10) / 10).toString();
  const hh = (h) => String(h).padStart(2, "0") + ":00";
  const days = (n) => `${n} day${n > 1 ? "s" : ""}`;

  const state = { tab: "m1", wd: "Fri", hr: 8, ze: true, zf: true };
  let META, ST, map, stationLayer, zoneLayer;
  const wdCache = {};
  let nowTimer = null;

  /* ------------------------------------------------------------ colours */
  const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  const mix = (a, b, t) => { const A = hex(a), B = hex(b); return "#" + A.map((v, i) => Math.round(v + (B[i] - v) * t).toString(16).padStart(2, "0")).join(""); };
  function ramp(stops, x) {                 // stops: [[pos, colour], ...] sorted by pos
    if (x == null || isNaN(x)) return css("--line");
    if (x <= stops[0][0]) return stops[0][1];
    for (let k = 1; k < stops.length; k++) {
      if (x <= stops[k][0]) { const [p0, c0] = stops[k - 1], [p1, c1] = stops[k]; return mix(c0, c1, (x - p0) / (p1 - p0)); }
    }
    return stops[stops.length - 1][1];
  }
  // occupancy: red (lack of bikes) -> light blue (working) -> purple (lack of docks)
  const occStops = () => {
    const t = META.thresholds;
    return [[0, css("--empty")], [t.empty, css("--empty-2")], [t.empty + 0.12, css("--ok")], [t.full - 0.12, css("--ok")], [t.full, css("--full-2")], [1, css("--full")]];
  };
  const occColor = (o) => ramp(occStops(), o);
  const shareColor = (kind, x) => ramp(kind === "e"
    ? [[RARE, css("--empty-2")], [1, css("--empty")]]
    : [[RARE, css("--full-2")], [1, css("--full")]], x);

  /* ------------------------------------------------------------ helpers */
  function haversine(a, b, c, d) {
    const R = 6371000, r = Math.PI / 180;
    const x = Math.sin((c - a) * r / 2) ** 2 + Math.cos(a * r) * Math.cos(c * r) * Math.sin((d - b) * r / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(x));
  }
  const tip = $("#tip");
  function showTip(html, ev) {
    tip.innerHTML = html; tip.hidden = false;
    tip.style.left = Math.min(ev.clientX + 14, innerWidth - tip.offsetWidth - 8) + "px";
    tip.style.top = Math.min(ev.clientY + 14, innerHeight - tip.offsetHeight - 8) + "px";
  }
  const hideTip = () => { tip.hidden = true; };
  const getWd = (wd) => (wdCache[wd] = wdCache[wd] || fetch(`data/wd_${wd}.json`).then((r) => r.json()));
  const ring = () => css("--surface");

  /* ------------------------------------------------------------ setup */
  async function init() {
    META = await fetch("data/meta.json").then((r) => r.json());
    const s = META.stations;
    ST = s.id.map((id, i) => ({ id, name: s.name[i], lat: s.lat[i], lon: s.lon[i], cap: s.cap[i] }));
    ST.forEach((a) => { a.nb = []; ST.forEach((b, j) => { if (haversine(a.lat, a.lon, b.lat, b.lon) <= ZONE_RADIUS_M) a.nb.push(j); }); });

    const t = META.thresholds, m = META.manifest;
    const set = (cls, v) => document.querySelectorAll(cls).forEach((e) => { e.textContent = v; });
    set(".p-e", Math.round(t.empty * 100)); set(".p-f", Math.round(t.full * 100));
    set(".p-t", Math.round(t.trend * 100)); set(".p-n", t.min_days_solid); set(".p-age", t.now_max_age_min);
    $("#src-window").textContent = `${m.days_used.length} collection days, ${m.days_used[0]} to ${m.days_used[m.days_used.length - 1]}`;

    const sel = $("#wd");
    WD.forEach((w) => {
      const n = m.days_per_weekday[w] || 0, o = document.createElement("option");
      o.value = w; o.textContent = n ? `${WD_LONG[w]} · ${days(n)}` : `${WD_LONG[w]} · no data yet`;
      o.disabled = !n; sel.appendChild(o);
    });
    sel.value = state.wd;
    sel.onchange = () => { state.wd = sel.value; render(); };
    $("#hr").value = state.hr;
    $("#hr").oninput = (e) => { state.hr = +e.target.value; render(); };
    $("#z-e").onchange = (e) => { state.ze = e.target.checked; render(); };
    $("#z-f").onchange = (e) => { state.zf = e.target.checked; render(); };
    document.querySelectorAll(".tabs button").forEach((b) => { b.onclick = () => setTab(b.dataset.tab); });
    $("#now-refresh").onclick = () => renderNow();

    map = L.map("map", { preferCanvas: true, zoomSnap: 0.5, scrollWheelZoom: false }).setView([45.758, 4.855], 12.5);
    // OpenStreetMap standard tiles (no key; OSMF tile usage policy), drawn in grey by CSS
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, className: "basemap",
      attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors · Vélo&#39;v data: Métropole de Lyon / JCDecaux, Licence Ouverte 2.0',
    }).addTo(map);
    zoneLayer = L.layerGroup().addTo(map);
    stationLayer = L.layerGroup().addTo(map);

    drawCoverage();
    setTab(location.hash.replace("#", "") || "m1");
  }

  function setTab(tab) {
    if (!["m1", "m2", "m3"].includes(tab)) tab = "m1";
    state.tab = tab;
    history.replaceState(null, "", "#" + tab);
    document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === tab));
    document.querySelectorAll("[data-for]").forEach((e) => { e.hidden = !e.dataset.for.split(" ").includes(tab); });
    clearInterval(nowTimer);
    if (tab === "m3") { renderNow(); nowTimer = setInterval(renderNow, 60000); } else render();
    setTimeout(() => map.invalidateSize(), 0);
  }

  /* ------------------------------------------------------------ coverage grid */
  function drawCoverage() {
    const c = META.coverage, hol = META.holidays || {};
    const byDate = {};
    c.date.forEach((d, i) => { (byDate[d] = byDate[d] || new Array(24).fill(null))[c.hour[i]] = c.snapshots[i]; });
    const dates = Object.keys(byDate).sort();
    const addDays = (d, k) => { const x = new Date(d + "T12:00:00Z"); x.setUTCDate(x.getUTCDate() + k); return x.toISOString().slice(0, 10); };
    const label = (d, opt) => new Date(d + "T12:00:00Z").toLocaleDateString("en-GB", { timeZone: "UTC", ...opt });
    const cov0 = css("--cov-0"), cov1 = css("--cov-1");
    const h = [`<span></span>`];
    for (let k = 0; k < 24; k++) h.push(`<span class="hx">${k % 3 === 0 ? String(k).padStart(2, "0") : ""}</span>`);
    let d = dates[0];
    const last = dates[dates.length - 1];
    const has = (x) => byDate[x] && byDate[x].some((v) => v > 0);
    while (d <= last) {
      if (!has(d)) {
        let e = d, n = 0;
        while (e <= last && !has(e)) { n++; e = addDays(e, 1); }
        const a = label(d, { day: "numeric", month: "short" }), b = label(addDays(e, -1), { day: "numeric", month: "short" });
        h.push(`<span class="lab gap">${n > 1 ? `${a} – ${b}` : a}</span><span class="gaprow">no collection (${days(n)})</span>`);
        d = e; continue;
      }
      const wd = WD[(new Date(d + "T12:00:00Z").getUTCDay() + 6) % 7];
      const cls = hol[d] && !["Sat", "Sun"].includes(wd) ? "hol" : ["Sat", "Sun"].includes(wd) ? "we" : "";
      h.push(`<span class="lab ${cls}" title="${hol[d] || ""}">${label(d, { weekday: "short", day: "numeric", month: "short" })}</span>`);
      for (let k = 0; k < 24; k++) {
        const s = byDate[d][k];
        const f = s == null ? null : Math.min(1, s / 60);
        const style = f ? `style="background:${mix(cov0, cov1, 0.15 + 0.85 * f)}"` : "";
        h.push(`<span class="c${f ? "" : " none"}" ${style} data-d="${d}" data-h="${k}" data-wd="${wd}" data-f="${f == null ? "" : f}" data-hol="${cls === "hol" ? 1 : ""}"></span>`);
      }
      d = addDays(d, 1);
    }
    const grid = $("#cov-grid");
    grid.innerHTML = h.join("");
    const mm = META.manifest;
    $("#cov-total").textContent = `${mm.coverage_snapshots.toLocaleString("en")} snapshots · ${mm.coverage_status_rows.toLocaleString("en")} station records`;
    grid.addEventListener("mousemove", (ev) => {
      const r = ev.target.closest(".c"); if (!r) return hideTip();
      const day = label(r.dataset.d, { weekday: "short", day: "numeric", month: "short" });
      const f = r.dataset.f;
      showTip(`<b>${day}, ${hh(+r.dataset.h)}</b><br>Minutes with a snapshot <b>${f === "" ? "0 %" : pct(+f)}</b>${r.dataset.hol ? "<br>Public holiday: not in the means" : ""}`, ev);
    });
    grid.addEventListener("mouseleave", hideTip);
    grid.addEventListener("click", (ev) => {
      const r = ev.target.closest(".c"); if (!r) return;
      if (!(META.manifest.days_per_weekday[r.dataset.wd] > 0)) return;
      state.wd = r.dataset.wd; state.hr = +r.dataset.h; $("#wd").value = state.wd; $("#hr").value = state.hr;
      if (state.tab === "m3") setTab("m1"); else render();
    });
    grid.scrollTop = grid.scrollHeight;
  }
  function markCoverage() {
    document.querySelectorAll("#cov-grid .c.sel").forEach((e) => e.classList.remove("sel"));
    document.querySelectorAll(`#cov-grid .c[data-wd="${state.wd}"][data-h="${state.hr}"]`).forEach((e) => { if (!e.dataset.hol) e.classList.add("sel"); });
  }

  /* ------------------------------------------------------------ maps 1 and 2 */
  async function render() {
    if (state.tab === "m3") return;
    $("#hr-out").textContent = `${hh(state.hr)}–${hh((state.hr + 1) % 24)}`;
    markCoverage();
    const data = await getWd(state.wd);
    const H = data.hours[state.hr];
    stationLayer.clearLayers(); zoneLayer.clearLayers();
    if (!H) { $("#basis").textContent = "No data for this weekday yet."; legend(); return; }
    const nmax = Math.max(...H.n.filter((v) => v != null));
    $("#basis").textContent = `Mean of up to ${days(nmax)}`;
    if (state.tab === "m1") renderM1(H); else renderM2(H);
    legend();
  }
  const head = (i) => `<b>${ST[i].name}</b> <span style="opacity:.6">#${ST[i].id} · ${ST[i].cap} docks</span>`;

  function renderM1(H) {
    ST.forEach((s, i) => {
      if (H.n[i] == null) return;
      const act = (H.a[i] || 0) + (H.p[i] || 0);
      L.circleMarker([s.lat, s.lon], { radius: 3 + Math.sqrt(act) * 1.15, fillColor: occColor(H.o[i]), fillOpacity: 0.92, color: ring(), weight: 1 })
        .bindTooltip(`${head(i)}<br>${n1(H.b[i])} bikes · ${n1(H.d[i])} free docks · occupancy ${pct(H.o[i])}<br>Arrivals ${n1(H.a[i])} / h · departures ${n1(H.p[i])} / h<br><span style="opacity:.6">Mean of ${days(H.n[i])}</span>`, { sticky: true })
        .addTo(stationLayer);
    });
  }

  function renderM2(H) {
    const t = META.thresholds;
    // zones: both kinds can be on at once
    [["e", state.ze, css("--empty")], ["f", state.zf, css("--full")]].forEach(([k, on, col]) => {
      if (!on) return;
      ST.forEach((s, i) => {
        const v = s.nb.map((j) => H[k][j]).filter((x) => x != null);
        if (v.length < 2 || H[k][i] == null || H[k][i] < ZONE_MIN) return;
        const m = v.reduce((a, b) => a + b, 0) / v.length;
        if (m >= ZONE_MIN) L.circle([s.lat, s.lon], { radius: 320, stroke: false, fillColor: col, fillOpacity: 0.08 + 0.14 * (m - ZONE_MIN) / (1 - ZONE_MIN), interactive: false }).addTo(zoneLayer);
      });
    });
    ST.forEach((s, i) => {
      if (H.n[i] == null) return;
      const e = H.e[i] || 0, f = H.f[i] || 0, k = e >= f ? "e" : "f", v = Math.max(e, f);
      const solid = H.n[i] >= t.min_days_solid;
      const fill = v < RARE ? css("--ok") : shareColor(k, v);
      const emptying = H.te[i] != null && H.te[i] >= t.trend && e < 0.5;
      const filling = H.tf[i] != null && H.tf[i] >= t.trend && f < 0.5;
      const r = 3.5 + 5 * v;
      L.circleMarker([s.lat, s.lon], { radius: r, fillColor: fill, fillOpacity: solid ? 0.92 : 0.35, color: ring(), weight: 1 })
        .bindTooltip(`${head(i)}<br>Empty <b>${pct(H.e[i])}</b> · full <b>${pct(H.f[i])}</b> of the open time` +
          (emptying ? `<br><b style="color:${css("--empty")}">Emptying</b>: +${Math.round(H.te[i] * 100)} points empty next hour` : "") +
          (filling ? `<br><b style="color:${css("--full")}">Filling</b>: +${Math.round(H.tf[i] * 100)} points full next hour` : "") +
          `<br><span style="opacity:.6">Mean of ${days(H.n[i])}${solid ? "" : " (few: faded)"}</span>`, { sticky: true })
        .addTo(stationLayer);
      if (emptying || filling) L.circleMarker([s.lat, s.lon], { radius: r + 3.5, fill: false, color: css(emptying ? "--empty" : "--full"), weight: 1.6, dashArray: "3 3", interactive: false }).addTo(stationLayer);
    });
  }

  /* ------------------------------------------------------------ map 3 */
  async function loadNow() {
    const maxAge = META.thresholds.now_max_age_min * 60;
    try {
      const r = await fetch("data/now.json", { cache: "no-store" });
      if (r.ok) { const j = await r.json(); if (Date.now() / 1000 - j.last_updated <= maxAge) return { ...j, source: "collection database" }; }
    } catch (e) { /* no local snapshot: use the live feed */ }
    const g = await fetch(GBFS_STATUS, { cache: "no-store" }).then((r) => r.json());
    const st = {};
    g.data.stations.forEach((s) => { st[s.station_id] = [s.num_bikes_available, s.num_docks_available, (s.is_installed ? 1 : 0) | (s.is_renting ? 2 : 0) | (s.is_returning ? 4 : 0)]; });
    return { last_updated: g.last_updated, stations: st, source: "live GBFS feed" };
  }
  function nowClass(b, d, fl) {
    const t = META.thresholds;
    if (fl !== 7) return "closed";
    const o = b + d > 0 ? b / (b + d) : null;
    if (b === 0 || (o != null && o < t.empty)) return "empty";
    if (d === 0 || (o != null && o > t.full)) return "full";
    return "ok";
  }
  const NOWCOL = () => ({ empty: css("--empty"), ok: css("--ok"), full: css("--full"), closed: css("--closed") });
  const NOWLAB = { empty: "lack of bikes", ok: "working", full: "lack of docks", closed: "closed" };

  async function renderNow() {
    if (state.tab !== "m3") return;
    let snap;
    try { snap = await loadNow(); } catch (e) { $("#now-info").textContent = `Could not read a snapshot (${e.message}).`; return; }
    stationLayer.clearLayers(); zoneLayer.clearLayers();
    const when = new Date(snap.last_updated * 1000).toLocaleString("en-GB", { timeZone: "Europe/Paris", weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
    const cnt = { empty: 0, ok: 0, full: 0, closed: 0 }, col = NOWCOL();
    ST.forEach((s) => {
      const v = snap.stations[s.id]; if (!v) return;
      const [b, d, fl] = v, c = nowClass(b, d, fl); cnt[c]++;
      L.circleMarker([s.lat, s.lon], { radius: 3.5 + Math.sqrt(s.cap) * 0.7, fillColor: col[c], fillOpacity: 0.92, color: ring(), weight: 1 })
        .bindTooltip(`<b>${s.name}</b> <span style="opacity:.6">#${s.id}</span><br>${b} bikes · ${d} free docks<br><b>${NOWLAB[c]}</b>`, { sticky: true })
        .addTo(stationLayer);
    });
    $("#now-info").innerHTML = `Snapshot <b class="mono">${when}</b> <span class="muted">(Europe/Paris)</span><span class="badge">source: ${snap.source}</span>`;
    legend(cnt);
  }

  /* ------------------------------------------------------------ legend */
  function legend(cnt) {
    const el = $("#legend"), t = META.thresholds;
    const grad = (stops) => `linear-gradient(90deg, ${stops.map(([p, c]) => `${c} ${Math.round(p * 100)}%`).join(", ")})`;
    if (state.tab === "m1") {
      el.innerHTML = `<h3>Mean occupancy</h3><div class="bar" style="background:${grad(occStops())}"></div>
        <div class="ax"><span>0 %</span><span>50 %</span><span>100 %</span></div>
        <div class="row"><span class="dot" style="background:var(--empty)"></span>lack of bikes (&lt; ${Math.round(t.empty * 100)} %)</div>
        <div class="row"><span class="dot" style="background:var(--ok)"></span>working</div>
        <div class="row"><span class="dot" style="background:var(--full)"></span>lack of docks (&gt; ${Math.round(t.full * 100)} %)</div>
        <div class="row"><span class="dot" style="background:var(--ok);width:6px;height:6px"></span><span class="dot" style="background:var(--ok);width:14px;height:14px"></span>size: arrivals + departures</div>`;
    } else if (state.tab === "m2") {
      el.innerHTML = `<h3>Share of time in stress</h3>
        <div class="bar" style="background:${grad([[0, css("--empty-2")], [1, css("--empty")]])}"></div><div class="ax"><span>empty 10 %</span><span>100 %</span></div>
        <div class="bar" style="background:${grad([[0, css("--full-2")], [1, css("--full")]])}"></div><div class="ax"><span>full 10 %</span><span>100 %</span></div>
        <div class="row"><span class="dot" style="background:var(--ok)"></span>rarely in stress (&lt; 10 %)</div>
        <div class="row"><span class="ringd" style="border-color:var(--empty)"></span>emptying · <span class="ringd" style="border-color:var(--full)"></span>filling</div>
        <div class="row"><span class="dot" style="background:var(--empty);opacity:.35"></span>fewer than ${t.min_days_solid} days</div>
        <div class="row"><span class="zone" style="background:var(--empty)"></span><span class="zone" style="background:var(--full)"></span>stress zones (400 m)</div>`;
    } else {
      const col = NOWCOL();
      el.innerHTML = `<h3>Station now</h3>` + ["empty", "ok", "full", "closed"].map((k) =>
        `<div class="row"><span class="dot" style="background:${col[k]}"></span>${NOWLAB[k]}<span class="spacer"></span><span class="mono">${cnt ? cnt[k] : ""}</span></div>`).join("") +
        `<div class="row muted" style="font-size:11px">empty: 0 bikes or &lt; ${Math.round(t.empty * 100)} % · full: 0 docks or &gt; ${Math.round(t.full * 100)} %</div>`;
    }
  }

  init().catch((e) => { document.body.insertAdjacentHTML("beforeend", `<p class="panel">Could not load the data: ${e.message}</p>`); });
})();
