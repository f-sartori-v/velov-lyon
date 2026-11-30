/* Vélo'v station stress: maps 1-3. Reads pre-computed JSON in data/ (built by
   src/build_web.py); map 3 reads data/now.json or the live GBFS feed. No computation
   heavier than a neighbourhood mean happens here. */
(() => {
  "use strict";
  const GBFS_STATUS = "https://download.data.grandlyon.com/files/rdata/jcd_jcdecaux.jcdvelov/station_status.json";
  const WD = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const WD_LONG = { Mon: "Monday", Tue: "Tuesday", Wed: "Wednesday", Thu: "Thursday", Fri: "Friday", Sat: "Saturday", Sun: "Sunday" };
  const ZONE_RADIUS_M = 400, ZONE_MIN = 0.4;
  const $ = (s) => document.querySelector(s);
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const fmtPct = (x) => x == null ? "–" : Math.round(x * 100) + " %";
  const fmt1 = (x) => x == null ? "–" : (Math.round(x * 10) / 10).toString();
  const hh = (h) => String(h).padStart(2, "0") + ":00";

  const state = { tab: "m1", wd: "Fri", hr: 8, m2mode: "e", links: false, zones: true };
  let META, ST, map, stationLayer, linkLayer, zoneLayer, tiles;
  const wdCache = {};
  let nowTimer = null;

  /* ------------------------------------------------------------ colours */
  const occRamp = () => ["--occ-0", "--occ-1", "--occ-2", "--occ-mid", "--occ-3", "--occ-4", "--occ-5"].map(css);
  const RED = ["#fbd3d0", "#f6aca6", "#ee7d76", "#e34948", "#b52a2a", "#7f1d1d"];
  const BLUE = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#1c5cab", "#104281"];
  function stepColor(ramp, x) {            // x in [0,1] -> ramp step
    if (x == null || isNaN(x)) return null;
    return ramp[Math.min(ramp.length - 1, Math.floor(x * ramp.length))];
  }
  function occColor(o) {                    // diverging around 0.5
    if (o == null) return css("--axis");
    const r = occRamp();
    const t = META.thresholds;
    if (o < t.empty) return r[0];
    if (o > t.full) return r[6];
    const k = Math.min(4, Math.floor((o - t.empty) / ((t.full - t.empty) / 5)));
    return r[1 + k];
  }

  /* ------------------------------------------------------------ helpers */
  function haversine(a, b, c, d) {
    const R = 6371000, r = Math.PI / 180;
    const x = Math.sin((c - a) * r / 2) ** 2 + Math.cos(a * r) * Math.cos(c * r) * Math.sin((d - b) * r / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(x));
  }
  const tip = $("#tip");
  function showTip(html, ev) {
    tip.innerHTML = html; tip.hidden = false;
    const x = Math.min(ev.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
    const y = Math.min(ev.clientY + 14, window.innerHeight - tip.offsetHeight - 8);
    tip.style.left = x + "px"; tip.style.top = y + "px";
  }
  const hideTip = () => { tip.hidden = true; };

  async function getWd(wd) {
    if (!wdCache[wd]) wdCache[wd] = fetch(`data/wd_${wd}.json`).then((r) => r.json());
    return wdCache[wd];
  }

  /* ------------------------------------------------------------ setup */
  async function init() {
    META = await fetch("data/meta.json").then((r) => r.json());
    const s = META.stations;
    ST = s.id.map((id, i) => ({ id, name: s.name[i], lat: s.lat[i], lon: s.lon[i], cap: s.cap[i] }));
    // neighbours within ZONE_RADIUS_M, for stress zones
    ST.forEach((a, i) => { a.nb = []; ST.forEach((b, j) => { if (haversine(a.lat, a.lon, b.lat, b.lon) <= ZONE_RADIUS_M) a.nb.push(j); }); });

    const t = META.thresholds, LK = META.links, m = META.manifest;
    const set = (cls, v) => document.querySelectorAll(cls).forEach((e) => { e.textContent = v; });
    set(".p-max", LK.max_min); set(".p-det", LK.detour); set(".p-kmh", LK.bike_kmh); set(".p-tau", LK.tau_min);
    set(".p-e", Math.round(t.empty * 100)); set(".p-f", Math.round(t.full * 100));
    set(".p-t", Math.round(t.trend * 100)); set(".p-n", t.min_days_solid); set(".p-age", t.now_max_age_min);
    $("#src-window").textContent = `${m.profile_window.start.slice(0, 10)} to ${m.data_last_snapshot.slice(0, 16).replace("T", " ")} (${m.days_used.length} days)`;

    const sel = $("#wd");
    WD.forEach((w) => {
      const n = m.days_per_weekday[w] || 0;
      const o = document.createElement("option");
      o.value = w; o.textContent = n ? `${WD_LONG[w]} (${n} d)` : `${WD_LONG[w]} (no data yet)`;
      o.disabled = !n; sel.appendChild(o);
    });
    sel.value = state.wd;
    sel.onchange = () => { state.wd = sel.value; render(); };
    const hr = $("#hr");
    hr.value = state.hr;
    hr.oninput = () => { state.hr = +hr.value; render(); };
    $("#links").onchange = (e) => { state.links = e.target.checked; render(); };
    $("#zones").onchange = (e) => { state.zones = e.target.checked; render(); };
    document.querySelectorAll('input[name="m2mode"]').forEach((r) => { r.onchange = () => { state.m2mode = r.value; render(); }; });
    document.querySelectorAll(".tabs button").forEach((b) => { b.onclick = () => setTab(b.dataset.tab); });
    $("#now-refresh").onclick = () => renderNow(true);

    map = L.map("map", { preferCanvas: true, zoomSnap: 0.5, scrollWheelZoom: false }).setView([45.758, 4.855], 12.5);
    // OpenStreetMap standard tiles (no key; tile usage policy: low traffic, attribution, Referer),
    // drawn in grey by CSS so the data stays in front
    tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, className: "basemap",
      attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors · Vélo&#39;v data: Métropole de Lyon / JCDecaux, Licence Ouverte 2.0',
    }).addTo(map);
    zoneLayer = L.layerGroup().addTo(map);
    linkLayer = L.layerGroup().addTo(map);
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

  /* ------------------------------------------------------------ coverage chart */
  function drawCoverage() {
    const c = META.coverage, cw = 5, ch = 9, gapW = 50, padL = 28, padT = 18;
    const byDate = {};
    c.date.forEach((d, i) => { (byDate[d] = byDate[d] || new Array(24).fill(null))[c.hour[i]] = { s: c.snapshots[i], p: c.period[i] }; });
    const monday = (d) => { const x = new Date(d + "T12:00:00"); x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); return x.toISOString().slice(0, 10); };
    const weeks = [...new Set(Object.keys(byDate).map(monday))].sort();
    const active = weeks.filter((w) => Object.keys(byDate).some((d) => monday(d) === w && byDate[d].some((v) => v && v.s > 0)));
    const blockW = 24 * cw, blockH = 7 * ch;
    let x = padL, parts = [];
    const lv = (s) => s <= 0 ? "--lv0" : s / 60 < 0.5 ? "--lv1" : s / 60 < 0.9 ? "--lv2" : "--lv3";
    active.forEach((w, k) => {
      const ws = new Date(w + "T12:00:00");
      parts.push(`<text x="${x}" y="11">${ws.toLocaleDateString("en-GB", { day: "2-digit", month: "short" })}</text>`);
      for (let d = 0; d < 7; d++) {
        const day = new Date(ws); day.setDate(ws.getDate() + d);
        const key = day.toISOString().slice(0, 10), row = byDate[key];
        for (let h = 0; h < 24; h++) {
          const v = row && row[h];
          const fill = v ? css(lv(v.s)) : css("--lvx");
          parts.push(`<rect class="c" x="${x + h * cw}" y="${padT + d * ch}" width="${cw - 0.5}" height="${ch - 0.5}" fill="${fill}"${v && v.p === "pilot" ? ' opacity="0.45"' : ""} data-d="${key}" data-h="${h}" data-s="${v ? v.s : ""}" data-p="${v ? v.p : ""}" data-wd="${WD[d]}"></rect>`);
        }
      }
      parts.push(`<text x="${x}" y="${padT + blockH + 11}">0</text><text x="${x + 12 * cw - 6}" y="${padT + blockH + 11}">12</text>`);
      x += blockW;
      if (k + 1 < active.length) {
        const skipped = weeks.indexOf(active[k + 1]) - weeks.indexOf(w) - 1;
        if (skipped) parts.push(`<text class="gapnote" x="${x + 6}" y="${padT + blockH / 2 + 3}">⋯ ${skipped} wk ⋯</text>`);
        x += skipped ? gapW : 10;
      }
    });
    WD.forEach((w, d) => parts.push(`<text x="0" y="${padT + d * ch + ch - 0.5}" >${w}</text>`));
    parts.push(`<rect id="cov-sel" class="sel" width="${cw}" height="${ch}" x="-10" y="-10"></rect>`);
    const W = x + 4, H = padT + blockH + 14;
    $("#cov-chart").innerHTML = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img">${parts.join("")}</svg>`;
    const m = META.manifest;
    $("#cov-total").textContent = `${m.coverage_snapshots.toLocaleString("en")} snapshots · ${m.coverage_status_rows.toLocaleString("en")} station records (changes only) · pilot Oct 2026, continuous from 5 Nov · weekday public holidays excluded from the profiles`;
    $("#cov-chart").scrollLeft = 1e6;   // narrow screens: start at the most recent weeks
    const svg = $("#cov-chart svg");
    svg.addEventListener("mousemove", (ev) => {
      const r = ev.target.closest("rect.c"); if (!r) return hideTip();
      const s = r.dataset.s, pct = s === "" ? "outside collection span" : `${s} snapshots, ${Math.round(Math.min(1, s / 60) * 100)} % of the hour`;
      showTip(`<b>${r.dataset.wd} ${r.dataset.d} ${hh(+r.dataset.h)}</b><br>${pct}${r.dataset.p === "pilot" ? " (pilot, not in profiles)" : ""}`, ev);
    });
    svg.addEventListener("mouseleave", hideTip);
    svg.addEventListener("click", (ev) => {
      const r = ev.target.closest("rect.c"); if (!r || !(META.manifest.days_per_weekday[r.dataset.wd] > 0)) return;
      state.wd = r.dataset.wd; state.hr = +r.dataset.h; $("#wd").value = state.wd; $("#hr").value = state.hr; render();
    });
  }
  function markCoverage() {
    const rs = document.querySelectorAll(`#cov-chart rect.c[data-wd="${state.wd}"][data-h="${state.hr}"]`);
    document.querySelectorAll("#cov-chart rect.hl").forEach((e) => e.remove());
    rs.forEach((r) => {
      if (!r.dataset.s) return;
      const hl = document.createElementNS("http://www.w3.org/2000/svg", "rect");
      ["x", "y", "width", "height"].forEach((a) => hl.setAttribute(a, r.getAttribute(a)));
      hl.setAttribute("class", "sel hl"); r.parentNode.appendChild(hl);
    });
  }

  /* ------------------------------------------------------------ maps 1 and 2 */
  async function render() {
    if (state.tab === "m3") return;
    $("#hr-out").textContent = `${hh(state.hr)}–${hh((state.hr + 1) % 24)}`;
    const data = await getWd(state.wd);
    const H = data.hours[state.hr];
    stationLayer.clearLayers(); linkLayer.clearLayers(); zoneLayer.clearLayers();
    if (!H) { $("#basis").textContent = "No data for this weekday yet."; legend(); return; }
    const nmax = Math.max(...H.n.filter((v) => v != null));
    $("#basis").textContent = `${WD_LONG[state.wd]} ${hh(state.hr)}–${hh((state.hr + 1) % 24)} · up to ${nmax} day${nmax > 1 ? "s" : ""} behind each value`;
    markCoverage();
    if (state.tab === "m1") renderM1(H); else renderM2(H);
    legend();
  }

  function stationTip(i, lines) {
    const s = ST[i];
    return `<b>${s.name}</b> <span class="muted">#${s.id} · ${s.cap} docks</span><br>${lines.join("<br>")}`;
  }

  function renderM1(H) {
    const ring = css("--surface");
    if (state.links) {
      const maxF = Math.max(...H.links.map((l) => l[2]), 0.01), col = css("--link");
      H.links.forEach(([i, j, f]) => {
        L.polyline([[ST[i].lat, ST[i].lon], [ST[j].lat, ST[j].lon]], { color: col, weight: 0.6 + 4 * f / maxF, opacity: 0.55, interactive: false }).addTo(linkLayer);
      });
    }
    ST.forEach((s, i) => {
      if (H.n[i] == null) return;
      const act = (H.a[i] || 0) + (H.p[i] || 0);
      const mk = L.circleMarker([s.lat, s.lon], {
        radius: 2.5 + Math.sqrt(act) * 1.1, fillColor: occColor(H.o[i]), fillOpacity: 0.9, color: ring, weight: 1,
      }).addTo(stationLayer);
      mk.bindTooltip(stationTip(i, [
        `Bikes ${fmt1(H.b[i])} · free docks ${fmt1(H.d[i])} (occupancy ${fmtPct(H.o[i])})`,
        `Arrivals ${fmt1(H.a[i])} / h · departures ${fmt1(H.p[i])} / h`,
        `<span class="muted">${H.n[i]} day${H.n[i] > 1 ? "s" : ""} behind these means</span>`,
      ]), { sticky: true });
    });
  }

  function renderM2(H) {
    const key = state.m2mode, ramp = key === "e" ? RED : BLUE, tkey = key === "e" ? "te" : "tf";
    const t = META.thresholds, ring = css("--surface");
    if (state.zones) {
      const zc = key === "e" ? RED[3] : BLUE[3];
      ST.forEach((s, i) => {
        const v = s.nb.map((j) => H[key][j]).filter((x) => x != null);
        if (v.length < 2) return;
        const m = v.reduce((a, b) => a + b, 0) / v.length;
        if (m >= ZONE_MIN && H[key][i] >= ZONE_MIN) {
          L.circle([s.lat, s.lon], { radius: ZONE_RADIUS_M * 0.75, stroke: false, fillColor: zc, fillOpacity: 0.07 + 0.12 * (m - ZONE_MIN) / (1 - ZONE_MIN), interactive: false }).addTo(zoneLayer);
        }
      });
    }
    ST.forEach((s, i) => {
      if (H.n[i] == null) return;
      const v = H[key][i], tr = H[tkey][i];
      const solid = H.n[i] >= t.min_days_solid;
      const trending = tr != null && tr >= t.trend && v < 0.5;
      const mk = L.circleMarker([s.lat, s.lon], {
        radius: 3 + 4 * (v || 0), fillColor: v ? stepColor(ramp, v) : css("--occ-mid"),
        fillOpacity: solid ? 0.9 : 0.35, color: trending ? ramp[5] : ring, weight: trending ? 2 : 1,
        dashArray: trending ? "3 2" : null,
      }).addTo(stationLayer);
      if (trending) L.circleMarker([s.lat, s.lon], { radius: 7 + 4 * (v || 0), fill: false, color: ramp[4], weight: 1.5, dashArray: "3 3", interactive: false }).addTo(stationLayer);
      const lbl = key === "e" ? "empty" : "full";
      mk.bindTooltip(stationTip(i, [
        `${key === "e" ? "Empty" : "Full"} ${fmtPct(v)} of the open time (${key === "e" ? "full" : "empty"} ${fmtPct(H[key === "e" ? "f" : "e"][i])})`,
        tr == null ? "Next hour: no data" : `Next hour: ${tr >= 0 ? "+" : ""}${Math.round(tr * 100)} points ${lbl}${trending ? ` · <b>${key === "e" ? "emptying" : "filling"}</b>` : ""}`,
        `<span class="muted">${H.n[i]} day${H.n[i] > 1 ? "s" : ""} behind this value${solid ? "" : " (few: faded)"}</span>`,
      ]), { sticky: true });
    });
  }

  /* ------------------------------------------------------------ map 3 */
  async function loadNow() {
    const maxAge = META.thresholds.now_max_age_min * 60;
    try {
      const r = await fetch("data/now.json", { cache: "no-store" });
      if (r.ok) {
        const j = await r.json();
        if (Date.now() / 1000 - j.last_updated <= maxAge) return { ...j, source: "collection database" };
      }
    } catch (e) { /* no local snapshot: fall through to the live feed */ }
    const g = await fetch(GBFS_STATUS, { cache: "no-store" }).then((r) => r.json());
    const st = {};
    g.data.stations.forEach((s) => {
      const fl = (s.is_installed ? 1 : 0) | (s.is_renting ? 2 : 0) | (s.is_returning ? 4 : 0);
      st[s.station_id] = [s.num_bikes_available, s.num_docks_available, fl];
    });
    return { last_updated: g.last_updated, stations: st, source: "live GBFS feed" };
  }

  function nowClass(b, d, fl) {
    const t = META.thresholds;
    if (fl !== 7) return "closed";
    const o = b + d > 0 ? b / (b + d) : null;
    if (b === 0 || (o != null && o < t.empty)) return "empty";
    if (d === 0 || (o != null && o > t.full)) return "full";
    return "balanced";
  }
  const NOW_COL = () => ({ empty: RED[4], full: BLUE[4], balanced: css("--occ-mid"), closed: css("--ink") });

  async function renderNow(force) {
    if (state.tab !== "m3") return;
    stationLayer.clearLayers(); linkLayer.clearLayers(); zoneLayer.clearLayers();
    let snap;
    try { snap = await loadNow(); } catch (e) {
      $("#now-info").innerHTML = `Could not read a snapshot (${e.message}).`; legend(); return;
    }
    const when = new Date(snap.last_updated * 1000).toLocaleString("en-GB", { timeZone: "Europe/Paris", dateStyle: "medium", timeStyle: "short" });
    const cnt = { empty: 0, full: 0, balanced: 0, closed: 0 }, col = NOW_COL(), ring = css("--surface");
    ST.forEach((s) => {
      const v = snap.stations[s.id]; if (!v) return;
      const [b, d, fl] = v, c = nowClass(b, d, fl); cnt[c]++;
      L.circleMarker([s.lat, s.lon], { radius: 4 + Math.sqrt(s.cap) * 0.8, fillColor: col[c], fillOpacity: c === "balanced" ? 0.75 : 0.95, color: ring, weight: 1 })
        .bindTooltip(`<b>${s.name}</b> <span class="muted">#${s.id}</span><br>${b} bikes · ${d} free docks · <b>${c}</b>`, { sticky: true })
        .addTo(stationLayer);
    });
    $("#now-info").innerHTML = `Snapshot <b>${when}</b> (Europe/Paris) <span class="badge">source: ${snap.source}</span> · ${cnt.empty} empty · ${cnt.full} full · ${cnt.closed} closed`;
    legend(cnt);
  }

  /* ------------------------------------------------------------ legend */
  function legend(cnt) {
    const el = $("#legend"), t = META.thresholds;
    if (state.tab === "m1") {
      const r = occRamp();
      el.innerHTML = `<b>Mean occupancy</b><div class="ramp">${r.map((c) => `<i style="background:${c}"></i>`).join("")}</div>
        <div class="ends"><span>empty</span><span>full</span></div>
        <div class="row"><span class="dot" style="background:var(--occ-mid);width:6px;height:6px"></span><span class="dot" style="background:var(--occ-mid);width:14px;height:14px"></span> size: arrivals + departures</div>
        ${state.links ? `<div class="row"><span class="line"></span> potential link (estimate)</div>` : ""}`;
    } else if (state.tab === "m2") {
      const e = state.m2mode === "e", ramp = e ? RED : BLUE;
      el.innerHTML = `<b>Share of time ${e ? "empty (no bike)" : "full (no dock)"}</b><div class="ramp">${ramp.map((c) => `<i style="background:${c}"></i>`).join("")}</div>
        <div class="ends"><span>0 %</span><span>100 %</span></div>
        <div class="row"><span class="ringd" style="border-color:${ramp[4]}"></span> ${e ? "emptying" : "filling"}: +${Math.round(t.trend * 100)} points next hour</div>
        <div class="row"><span class="dot" style="background:${ramp[3]};opacity:.35"></span> fewer than ${t.min_days_solid} days of data</div>
        ${state.zones ? `<div class="row"><span class="dot" style="background:${ramp[3]};opacity:.18;width:16px;height:16px"></span> stress zone (400 m)</div>` : ""}`;
    } else {
      const col = NOW_COL();
      el.innerHTML = `<b>Station now</b>` + ["empty", "full", "balanced", "closed"].map((k) =>
        `<div class="row"><span class="dot" style="background:${col[k]}"></span> ${k}${cnt ? ` (${cnt[k]})` : ""}</div>`).join("") +
        `<div class="muted" style="margin-top:4px">empty: 0 bikes or &lt; ${Math.round(t.empty * 100)} %; full: 0 docks or &gt; ${Math.round(t.full * 100)} %</div>`;
    }
  }

  init().catch((e) => { document.body.insertAdjacentHTML("beforeend", `<p class="panel">Could not load the data: ${e.message}</p>`); });
})();
