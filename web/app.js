/* TireTempWindowLab 前端：原生 JS，无第三方依赖。
 * 所有数据来自 /api/*；本文件只负责渲染与交互，不做任何物理计算。
 */
"use strict";

const WHEEL_ORDER = ["FL", "FR", "RL", "RR"];
const WHEEL_CN = { FL: "左前", FR: "右前", RL: "左后", RR: "右后" };
const WHEEL_COLORS = { FL: "#38bdf8", FR: "#34d399", RL: "#fbbf24", RR: "#f472b6" };
const TREAD_DOMAIN = [20, 150];
const TREAD_WIN = [80, 110];

let meta = null;
let S = null;
let activePackId = null;
let playing = false;
let speedMul = 12;
let tickTimer = null;
let tickInFlight = false;
let benchLoaded = false;

const $ = (id) => document.getElementById(id);

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const resp = await fetch(path, opts);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok || data.error) throw new Error(data.error || `HTTP ${resp.status}`);
  return data;
}

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fmt(v, d = 1) { return v == null || Number.isNaN(v) ? "–" : Number(v).toFixed(d); }

function hexRgb(hex) {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
function mixColor(a, b, t) {
  const ca = hexRgb(a), cb = hexRgb(b);
  const c = ca.map((v, i) => Math.round(v + (cb[i] - v) * t));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}
function tempColor(t) {
  const stops = [[20, "#60a5fa"], [55, "#38bdf8"], [80, "#34d399"], [110, "#34d399"],
                 [125, "#fbbf24"], [140, "#f87171"], [160, "#ef4444"]];
  if (t <= stops[0][0]) return stops[0][1];
  for (let i = 0; i < stops.length - 1; i++) {
    const [t0, c0] = stops[i], [t1, c1] = stops[i + 1];
    if (t <= t1) return mixColor(c0, c1, (t - t0) / (t1 - t0));
  }
  return stops[stops.length - 1][1];
}
function tempClass(t) {
  if (t < 80) return "out-cold";
  if (t <= 110) return "in-win";
  return "out-hot";
}
function statusBadgeClass(status) {
  if (status === "温窗") return "badge-ok";
  if (status === "过热") return "badge-bad";
  if (status === "偏热") return "badge-warn";
  return "badge";
}

function activePack() {
  if (!S || !S.packs.length) return null;
  return S.packs.find((p) => p.pack_id === activePackId) || S.packs[0];
}

/* ------------------------------------------------------------ 场景条 */
function renderScenarioStrip() {
  const strip = $("scenario-strip");
  if (!meta) return;
  strip.innerHTML = meta.scenarios.map((sc) => {
    const active = S && S.scenario.id === sc.id ? " active" : "";
    const mode = sc.mode === "compare" ? "双胎组对照" : sc.mission ? "局内目标" : "专项练习";
    return `<button class="scenario-card${active}" data-id="${esc(sc.id)}">
      <div class="sc-title">${esc(sc.title)}</div>
      <div class="sc-tag">${esc(sc.tagline)}</div>
      <div class="sc-meta"><span class="pill hot">${mode}</span>
      <span class="pill">${sc.segment_count} 赛段 · ${Math.round(sc.duration_s)} s</span></div>
    </button>`;
  }).join("");
  strip.querySelectorAll(".scenario-card").forEach((btn) => {
    btn.addEventListener("click", () => loadScenario(btn.dataset.id));
  });
}

async function loadScenario(id) {
  const r = await api("/api/session/load", { scenario_id: id });
  S = r.state;
  activePackId = S.active_pack_id || S.packs[0].pack_id;
  renderAll();
  renderScenarioStrip();
  setPlaying(true);
}

/* ------------------------------------------------------------ 播放驱动 */
function setPlaying(p) {
  playing = p;
  $("btn-play").textContent = playing ? "▶ 播放中" : "▶ 播放";
  if (playing) {
    if (!tickTimer) tickTimer = setInterval(tickOnce, 200);
  } else if (tickTimer) {
    clearInterval(tickTimer);
    tickTimer = null;
  }
}

async function tickOnce() {
  if (tickInFlight || !playing) return;
  tickInFlight = true;
  try {
    const r = await api("/api/session/advance", { seconds: 0.25 * speedMul });
    S = r.state;
    if (!S.packs.some((p) => p.pack_id === activePackId)) activePackId = S.packs[0].pack_id;
    renderAll();
    if (S.status === "done") setPlaying(false);
  } catch (e) {
    console.error("advance failed", e);
  } finally {
    tickInFlight = false;
  }
}

async function control(body) {
  const r = await api("/api/session/control", body);
  S = r.state;
  if (!S.packs.some((p) => p.pack_id === activePackId)) activePackId = S.packs[0].pack_id;
  renderAll();
  renderScenarioStrip();
  return S;
}

/* ------------------------------------------------------------ 总渲染 */
function renderAll() {
  if (!S || !S.loaded) return;
  renderTransport();
  renderWheelCards();
  renderChart();
  renderEntryTable();
  renderTrack();
  renderEvents();
  renderMission();
  renderAdvisor();
  renderSlip();
  renderCompare();
  if (meta) $("badge-model").textContent = `模型 v${meta.model_version} · 包 v${meta.package_version}`;
}

function renderTransport() {
  const p = activePack();
  const dur = S.duration_s || 1;
  const pct = Math.min(100, (S.time_s / dur) * 100);
  $("lap-progress").style.width = `${pct}%`;
  $("time-text").textContent = `${fmt(S.time_s, 1)} / ${fmt(S.duration_s, 0)} s`;
  const seg = p && p.current_segment;
  if (seg) {
    $("segment-now").innerHTML = `● ${esc(seg.id)} · ${esc(seg.name)}
      <span class="seg-kind">${esc(seg.kind)} · 赛段进度 ${Math.round(seg.progress * 100)}%</span>`;
  } else {
    $("segment-now").textContent = "脚本已结束";
  }
  $("cold-left").textContent = p ? p.cold_sets_left : S.cold_sets_available;
  const action = S.controls && S.controls.pit_action;
  const taken = p && p.pit_action_taken;
  let txt = "当前停站策略：";
  if (taken === "swap_cold") txt += "已换唯一冷胎（库存 0）";
  else if (taken === "swap_denied") txt += "换胎被拒（冷胎库存 0）";
  else if (taken === "stay") txt += "保留轮胎 · 推迟换胎";
  else if (action === "swap_cold") txt += "已决策：到 PIT 换唯一冷胎";
  else txt += "参考默认（" + (S.scenario.id === "main_lap" ? "PIT 换冷胎" : "保留") + "）";
  $("decision-state").textContent = txt;
  $("pace-value").textContent = `${fmt(S.controls.pace ?? 1, 2)}×`;
  if (document.activeElement !== $("pace-slider")) $("pace-slider").value = S.controls.pace ?? 1;
}

/* ------------------------------------------------------------ 四轮卡片 */
function wheelCard(w, v) {
  const color = WHEEL_COLORS[w];
  const [d0, d1] = TREAD_DOMAIN;
  const dotPct = Math.max(0, Math.min(100, ((v.t_t - d0) / (d1 - d0)) * 100));
  const zoneLeft = ((TREAD_WIN[0] - d0) / (d1 - d0)) * 100;
  const zoneW = ((TREAD_WIN[1] - TREAD_WIN[0]) / (d1 - d0)) * 100;
  const sc = statusBadgeClass(v.status);
  return `<div class="wheel-card" style="--wc:${color}">
    <div class="wheel-head">
      <span class="wheel-name">${w}</span>
      <span class="wheel-pos">${WHEEL_CN[w]}</span>
      <span class="wheel-status ${sc}">${esc(v.status)}</span>
    </div>
    <div class="wheel-temp">
      <span class="tt" style="color:${tempColor(v.t_t)}">${fmt(v.t_t, 1)}</span><span class="unit">°C 胎面</span>
    </div>
    <div class="temp-bar">
      <span class="zone" style="left:${zoneLeft}%;width:${zoneW}%"></span>
      <span class="dot" style="left:${dotPct}%;background:${tempColor(v.t_t)}"></span>
    </div>
    <div class="bar-scale"><span>20</span><span>80 温窗</span><span>110</span><span>150</span></div>
    <div class="wheel-sub">
      <span>胎芯 <b style="color:${tempColor(v.t_c + 10)}">${fmt(v.t_c, 1)}°C</b></span>
      <span>μ <b>${fmt(v.mu, 3)}</b></span>
    </div>
  </div>`;
}

function renderWheelCards() {
  const grid = $("wheel-grid");
  if (S.packs.length === 1) {
    const p = S.packs[0];
    grid.innerHTML = `<div class="wheel-cards">${WHEEL_ORDER.map((w) => wheelCard(w, p.snapshot.wheels[w])).join("")}</div>`;
    return;
  }
  grid.innerHTML = S.packs.map((p) => `
    <div class="wheel-group">
      <div class="wheel-group-head">
        <span>${esc(p.title)}</span>
        <span class="wg-note">${p.pack_id} · μ_min ${fmt(p.snapshot.mu_min, 3)} · 胎面均值 ${fmt(p.snapshot.t_t_mean, 1)}°C / 胎芯均值 ${fmt(p.snapshot.t_c_mean, 1)}°C</span>
      </div>
      <div class="wheel-cards">${WHEEL_ORDER.map((w) => wheelCard(w, p.snapshot.wheels[w])).join("")}</div>
    </div>`).join("");
}

/* ------------------------------------------------------------ 温度曲线 */
function renderChart() {
  const canvas = $("temp-chart");
  const p = activePack();
  if (!p) return;
  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const cssW = canvas.clientWidth || 700;
  const cssH = 300;
  if (canvas.width !== Math.round(cssW * dpr)) {
    canvas.width = Math.round(cssW * dpr);
    canvas.height = Math.round(cssH * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, cssW, cssH);

  const L = 48, R = 16, T = 16, B = 26;
  const pw = cssW - L - R, ph = cssH - T - B;
  const hist = p.history || [];
  const tMax = Math.max(S.duration_s, hist.length ? hist[hist.length - 1].t : 1);
  const yMin = 20, yMax = 150;
  const X = (t) => L + (t / tMax) * pw;
  const Y = (v) => T + ph - ((Math.max(yMin, Math.min(yMax, v)) - yMin) / (yMax - yMin)) * ph;

  // 温窗带
  ctx.fillStyle = "rgba(96,165,250,0.07)";
  ctx.fillRect(L, Y(100), pw, Y(65) - Y(100));
  ctx.fillStyle = "rgba(52,211,153,0.13)";
  ctx.fillRect(L, Y(110), pw, Y(80) - Y(110));
  ctx.strokeStyle = "rgba(52,211,153,0.55)";
  ctx.setLineDash([4, 4]);
  [80, 110].forEach((v) => { ctx.beginPath(); ctx.moveTo(L, Y(v)); ctx.lineTo(L + pw, Y(v)); ctx.stroke(); });
  ctx.setLineDash([]);

  // 网格 + Y 轴标签
  ctx.font = "10px system-ui";
  ctx.fillStyle = "#7d8cab";
  ctx.textAlign = "right";
  [25, 50, 75, 100, 125, 150].forEach((v) => {
    ctx.strokeStyle = "rgba(43,56,82,0.7)";
    ctx.beginPath(); ctx.moveTo(L, Y(v)); ctx.lineTo(L + pw, Y(v)); ctx.stroke();
    ctx.fillText(String(v), L - 6, Y(v) + 3);
  });
  ctx.textAlign = "center";
  for (let t = 0; t <= tMax; t += Math.max(30, Math.round(tMax / 6 / 10) * 10)) {
    ctx.fillText(`${t}s`, X(t), cssH - 8);
  }

  // 入弯标记
  (p.readings || []).forEach((rd) => {
    const x = X(rd.time_s);
    ctx.strokeStyle = "rgba(255,176,32,0.5)";
    ctx.setLineDash([2, 3]);
    ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, T + ph); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#ffb020";
    ctx.font = "bold 10px system-ui";
    ctx.textAlign = "center";
    ctx.fillText(rd.corner, x, T + 10);
  });
  // PIT 标记
  (p.events || []).filter((e) => e.level === "pit" && /停站完成|停站决策|进入赛段 PIT/.test(e.text))
    .slice(0, 3).forEach((e) => {
      const x = X(e.time_s);
      ctx.strokeStyle = "rgba(248,113,113,0.7)";
      ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, T + ph); ctx.stroke();
      ctx.fillStyle = "#f87171";
      ctx.font = "bold 10px system-ui";
      ctx.textAlign = "center";
      ctx.fillText("PIT", x, T + 22);
    });

  // 胎面四轮曲线
  WHEEL_ORDER.forEach((w) => {
    ctx.strokeStyle = WHEEL_COLORS[w];
    ctx.lineWidth = 1.8;
    ctx.beginPath();
    hist.forEach((s, i) => {
      const x = X(s.t), y = Y(s.wheels[w].tt);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();
  });
  // 胎芯均值虚线
  ctx.strokeStyle = "#e2e8f0";
  ctx.lineWidth = 1.6;
  ctx.setLineDash([6, 4]);
  ctx.beginPath();
  hist.forEach((s, i) => {
    const x = X(s.t), y = Y(s.t_c_mean);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.stroke();
  ctx.setLineDash([]);

  // 当前时间线
  const xNow = X(S.time_s);
  ctx.strokeStyle = "rgba(255,255,255,0.85)";
  ctx.lineWidth = 1.2;
  ctx.beginPath(); ctx.moveTo(xNow, T); ctx.lineTo(xNow, T + ph); ctx.stroke();

  // 图例
  $("chart-legend").innerHTML = WHEEL_ORDER.map((w) =>
    `<span class="legend-item"><span class="legend-swatch" style="background:${WHEEL_COLORS[w]}"></span>${w} 胎面</span>`
  ).join("") + `<span class="legend-item"><span class="legend-swatch" style="background:#e2e8f0;height:0;border-top:2px dashed #e2e8f0"></span>胎芯均值</span>`;
}

/* ------------------------------------------------------------ 入弯表 */
function renderEntryTable() {
  const p = activePack();
  const head = $("entry-head"), body = $("entry-body");
  const readings = (p && p.readings) || [];
  head.innerHTML = `<th class="corner-id">入弯点</th><th>时刻</th>` +
    WHEEL_ORDER.map((w) => `<th>${w} · ${WHEEL_CN[w]}<br><span class="hint">胎面/胎芯/μ</span></th>`).join("");
  if (!readings.length) {
    body.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center;padding:18px">
      车辆进入 Measured 入弯点后，这里同步显示四轮入弯温度。</td></tr>`;
    return;
  }
  body.innerHTML = readings.map((rd) => {
    const cells = WHEEL_ORDER.map((w) => {
      const v = rd.wheels[w];
      return `<td>
        <div class="cell-tt ${tempClass(v.t_t)}">${fmt(v.t_t, 1)}°</div>
        <div class="cell-tc">芯 ${fmt(v.t_c, 1)}°</div>
        <div class="cell-mu">μ ${fmt(v.mu, 3)}</div>
      </td>`;
    }).join("");
    return `<tr><td class="corner-id">${esc(rd.corner)}</td>
      <td class="cell-tc">${fmt(rd.time_s, 1)}s</td>${cells}</tr>`;
  }).join("");
}

/* ------------------------------------------------------------ 赛道示意 */
function renderTrack() {
  const path = $("track-path");
  const markers = $("track-markers");
  const car = $("track-car");
  if (!path || !path.getTotalLength) return;
  const total = path.getTotalLength();
  const segs = S.track_segments || [];
  const durations = [];
  let acc = 0;
  const startFrac = {};
  segs.forEach((s) => { startFrac[s.id] = acc / (S.duration_s || 1); acc += s.duration_s; durations.push(s.duration_s); });

  const markerHtml = [];
  const p = activePack();
  (p && p.readings || []).forEach((rd) => {
    const f = startFrac[rd.corner];
    if (f == null) return;
    const pt = path.getPointAtLength(Math.min(1, f) * total);
    markerHtml.push(`<g class="track-marker measure" transform="translate(${pt.x},${pt.y})">
      <circle r="11"></circle><text y="3.5">${esc(rd.corner)}</text></g>`);
  });
  segs.filter((s) => s.kind === "pit").forEach((s) => {
    const f = (startFrac[s.id] + 0.5 * s.duration_s / (S.duration_s || 1));
    const pt = path.getPointAtLength(Math.min(1, f) * total);
    markerHtml.push(`<g class="track-marker pit" transform="translate(${pt.x},${pt.y})">
      <circle r="10"></circle><text y="3.5">PIT</text></g>`);
  });
  markers.innerHTML = markerHtml.join("");

  const carF = Math.min(1, S.time_s / (S.duration_s || 1));
  const cp = path.getPointAtLength(carF * total);
  car.setAttribute("cx", cp.x);
  car.setAttribute("cy", cp.y);
}

function renderEvents() {
  const p = activePack();
  const log = $("event-log");
  const events = (p && p.events) || [];
  log.innerHTML = events.slice(-40).map((e) =>
    `<div class="ev ${esc(e.level)}">${fmt(e.time_s, 1)}s · ${esc(e.text)}</div>`).join("");
  log.scrollTop = log.scrollHeight;
}

/* ------------------------------------------------------------ 局内目标 */
function renderMission() {
  const m = S.mission;
  const none = $("mission-none");
  const blocks = ["mission-score-row", "mission-bar", "milestone-list", "mission-situation", "corner-score-bars"];
  if (!m) {
    blocks.forEach((id) => { const e = $(id); if (e) e.style.display = "none"; });
    if (none) none.hidden = false;
    return;
  }
  blocks.forEach((id) => { const e = $(id); if (e) e.style.display = ""; });
  if (none) none.hidden = true;
  $("mission-score").textContent = fmt(m.score, 1);
  $("mission-grade").textContent = m.grade;
  $("mission-progress").textContent = `${Math.round(m.progress)}%`;
  $("mission-progress").parentElement.style.setProperty("--p", m.progress);
  $("mission-bar").style.width = `${m.progress}%`;
  $("milestone-list").innerHTML = m.milestones.map((ms) =>
    `<li class="${ms.done ? "done" : ""}"><span class="mk">${ms.done ? "✓" : ""}</span>
      <span><b>${esc(ms.name)}</b><br><span class="hint">${esc(ms.detail)}</span></span></li>`).join("");
  $("mission-situation").textContent = m.situation;
  $("corner-score-bars").innerHTML = m.explanations.map((e) =>
    `<div class="cs-row"><span>${esc(e.corner)}</span>
      <div class="cs-track"><div class="cs-fill" style="width:${Math.round(e.corner_score * 100)}%"></div></div>
      <span class="cs-val">${fmt(e.corner_score * 100, 0)}</span></div>`).join("");
}

/* ------------------------------------------------------------ 车队建议 */
function forecastCard(title, fc, cls) {
  if (!fc) return `<div class="fc-card ${cls}"><b>${title}</b><span class="muted">无库存</span></div>`;
  return `<div class="fc-card ${cls}"><b>${title}</b>
    <div class="kv"><span>预测入弯 μ 最低</span><span>${fc.mu_entry_min ?? "–"}</span></div>
    <div class="kv"><span>首末衰减</span><span>${fc.mu_decay == null ? "–" : fc.mu_decay}</span></div>
    <div class="kv"><span>入弯最高胎面</span><span>${fc.t_t_entry_max ?? "–"}°C</span></div>
    <div class="kv"><span>越界入弯点</span><span>${fc.out_of_window_corners ?? "–"}</span></div>
  </div>`;
}

function adviceBlock(adv, title) {
  if (!adv) return "";
  if (adv.error) return `<div class="adv-pack"><div class="adv-pack-title">${esc(title)}</div>
    <div class="verdict bad">建议计算失败：${esc(adv.error)}</div></div>`;
  const cls = adv.action === "pit_now_swap_cold" ? "pit" : adv.action === "no_cold_set" ? "none" : "stay";
  return `<div class="adv-pack">
    ${title ? `<div class="adv-pack-title">${esc(title)}</div>` : ""}
    <div class="adv-action ${cls}">
      <span class="adv-cn">${esc(adv.action_cn)}</span>
      <span class="adv-conf">置信度 ${Math.round((adv.confidence || 0) * 100)}% · 冷胎库存 ${adv.cold_sets_left ?? 0}</span>
    </div>
    <ul class="adv-reasons">${(adv.reasons || []).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
    <div class="forecast-grid">
      ${forecastCard("保留当前胎 · 预测", adv.forecast_keep, "keep")}
      ${forecastCard("换唯一冷胎 · 预测", adv.forecast_swap, "swap")}
    </div>
  </div>`;
}

function renderAdvisor() {
  const body = $("advisor-body");
  const a = S.advisor;
  if (!a) { body.innerHTML = `<div class="muted">该场景不产生进站建议（冷却轨迹专项）。</div>`; return; }
  if (a.packs) {
    body.innerHTML = a.packs.map((v) => adviceBlock(v.advice, v.pack_title)).join("");
  } else {
    body.innerHTML = adviceBlock(a, "");
  }
}

/* ------------------------------------------------------------ 滑移判模 */
function renderSlip() {
  const panel = $("slip-panel");
  const sc = S.slip_check;
  if (!sc) { panel.hidden = true; return; }
  panel.hidden = false;
  const body = $("slip-body");
  if (!sc.ready) { body.innerHTML = `<p class="muted">${esc(sc.message || "等待初弯…")}</p>`; return; }
  const ok2 = sc.two_node_passes;
  body.innerHTML = `
    <p class="hint">遥测来源：${esc(sc.telemetry.source)}</p>
    <div class="slip-grid">
      <div class="slip-cell"><div class="v">${fmt(sc.observed_slip, 3)}</div><div class="k">实测初弯滑移</div></div>
      <div class="slip-cell"><div class="v" style="color:var(--ok)">${fmt(sc.two_node.slip, 4)}</div><div class="k">双节点预测（误差 ${fmt(sc.two_node.error, 4)}）</div></div>
      <div class="slip-cell"><div class="v" style="color:var(--bad)">${fmt(sc.surface_only.slip, 4)}</div><div class="k">表面单值预测（误差 ${fmt(sc.surface_only.error, 4)}）</div></div>
    </div>
    <div class="verdict ${ok2 && sc.surface_is_worse ? "good" : "bad"}">
      ${ok2 && sc.surface_is_worse
        ? "✓ 双节点（胎面+胎芯）预测命中遥测，且显著优于表面温度单值模型——出站后应使用初弯滑移判模。"
        : "当前状态下双节点预测未达容差，详见断言 C10。"}
    </div>`;
}

/* ------------------------------------------------------------ 对照面板 */
function renderCompare() {
  const panel = $("compare-panel");
  const cmp = S.compare;
  if (!cmp) { panel.hidden = true; return; }
  panel.hidden = false;
  const toggle = $("pack-toggle");
  toggle.innerHTML = cmp.rows.map((r) =>
    `<button class="btn btn-sm pack-tab ${r.pack_id === activePackId ? "active" : ""}" data-pack="${esc(r.pack_id)}">
      ${r.rank === 1 ? "🥇" : "②"} ${esc(r.pack_title)}</button>`).join("");
  toggle.querySelectorAll(".pack-tab").forEach((b) => b.addEventListener("click", () => {
    activePackId = b.dataset.pack; renderAll();
  }));
  const row = cmp.rows.find((r) => r.pack_id === activePackId) || cmp.rows[0];
  const midTt = row.mid_t_tread || {};
  const midTc = row.mid_t_core || {};
  $("compare-body").innerHTML = `
    <div class="cmp-row ${row.rank === 1 ? "best" : ""}">
      <div class="cmp-head">
        <span class="cmp-title">${esc(row.pack_title)}</span>
        <span class="rank-badge ${row.rank === 1 ? "" : "r2"}">${row.rank}</span>
      </div>
      <div class="cmp-kv">
        <span>初始胎面/胎芯</span><b>${row.initial.t_t} / ${row.initial.t_c}°C</span>
        <span>CC_A 入弯 μ_min</span><b>${row.start_mu_min ?? "–"}</span>
        <span>CC_B 入弯 μ_min</span><b>${row.mid_mu_min ?? "–"}</span>
        <span>同弯 μ 衰减</span><b>${row.mu_decay_through_corner ?? "–"}</span>
        <span>CC_B 四轮胎面</span><b>${WHEEL_ORDER.map((w) => fmt(midTt[w], 0)).join("/")}°</span>
        <span>CC_B 四轮胎芯</span><b>${WHEEL_ORDER.map((w) => fmt(midTc[w], 0)).join("/")}°</span>
      </div>
      <table class="ub-table">
        <thead><tr><th>能量上界（绝热重放）</th><th>CC_B入口 max</th><th>弯末 max</th><th>上界 μ_min</th></tr></thead>
        <tbody>
          <tr><td>胎面 °C</td><td>${row.ub_cc_b_entry_max_tt}</td><td>${row.ub_end_max_tt}</td><td rowspan="2">${row.ub_end_mu_min}</td></tr>
          <tr><td>胎芯 °C</td><td>${row.ub_cc_b_entry_max_tc}</td><td>${row.ub_end_max_tc}</td></tr>
        </tbody>
      </table>
    </div>
    <p class="hint">上界 = 关闭全部散热的绝热重放；合作热网络保证真实温度不超过上界，且上界处排序仍为
      <b style="color:var(--ok)">${esc(cmp.best_pack_id)}</b> 最优。完整断言见 C07。</p>`;
}

/* ------------------------------------------------------------ 断言报告 */
function renderReport(report) {
  if (!report || !report.summary) return;
  const s = report.summary;
  const sum = $("checks-summary");
  sum.textContent = `共 ${s.total} 项：通过 ${s.passed} · 失败 ${s.failed} · 耗时 ${report.duration_s}s`;
  sum.className = `checks-summary ${s.all_passed ? "all-pass" : "has-fail"}`;
  $("checks-list").innerHTML = report.checks.map((c) => `
    <div class="check-item ${c.ok ? "pass" : "fail"}">
      <button class="check-head" type="button">
        <span class="check-id">${esc(c.id)}</span>
        <span class="check-title">${esc(c.title)}</span>
        <span class="check-mark">${c.ok ? "PASS" : "FAIL"}</span>
      </button>
      <div class="check-body">
        <div class="kvline"><span class="lbl">需求：</span>${esc(c.requirement)}</div>
        <div class="kvline"><span class="lbl">期望：</span>${esc(c.expected)}</div>
        <div class="kvline"><span class="lbl">实际：</span>${esc(c.actual)}</div>
        ${c.tolerance ? `<div class="kvline"><span class="lbl">判据：</span>${esc(c.tolerance)}</div>` : ""}
        ${c.detail ? `<div class="kvline"><span class="lbl">说明：</span>${esc(c.detail)}</div>` : ""}
        ${c.metrics && Object.keys(c.metrics).length ? `<pre>${esc(JSON.stringify(c.metrics, null, 2))}</pre>` : ""}
      </div>
    </div>`).join("");
  $("checks-list").querySelectorAll(".check-head").forEach((h) => {
    h.addEventListener("click", () => h.parentElement.classList.toggle("open"));
  });
  renderActualOutputs(report.actual_outputs || {});
  const v = report.provenance_brief && report.provenance_brief.snapshot_verify;
  if (v) setSnapshotBadge(v);
}

function renderActualOutputs(ao) {
  const box = $("actual-outputs");
  let html = `<h3>本次实际输出（随报告保存于 outputs/check_report.json）</h3>`;
  if (ao.reference_four_wheel_entry_temps_fine) {
    const table = ao.reference_four_wheel_entry_temps_fine;
    html += `<h3>参考圈 · 细分热步实际四轮入弯温度（°C / μ）</h3>
      <div class="table-scroll"><table class="entry-table"><thead><tr>
        <th class="corner-id">入弯</th>${WHEEL_ORDER.map((w) => `<th>${w}</th>`).join("")}</tr></thead><tbody>`;
    Object.entries(table).forEach(([corner, wheels]) => {
      html += `<tr><td class="corner-id">${esc(corner)}</td>` + WHEEL_ORDER.map((w) => {
        const v = wheels[w];
        return `<td><div class="cell-tt ${tempClass(v.tt)}">${fmt(v.tt, 2)}</div>
          <div class="cell-tc">芯 ${fmt(v.tc, 2)}</div><div class="cell-mu">μ ${fmt(v.mu, 3)}</div></td>`;
      }).join("") + `</tr>`;
    });
    html += `</tbody></table></div>
      <p class="hint">细分热步 vs 冻结预期最大温度偏差：${ao.fine_vs_expected_max_temp_diff_c} °C（断言容差 0.25 °C）。</p>`;
  }
  if (ao.mission_strategy_scores) {
    html += `<h3>局内目标 · 操作策略实际得分</h3><div class="checks-list">` +
      ao.mission_strategy_scores.map((p) => `
        <div class="check-item pass"><div class="check-head" style="cursor:default">
          <span class="check-title">${esc(p.name)}</span>
          <span class="check-mark">${p.score} 分 · ${esc(p.grade)}</span></div></div>`).join("") + `</div>`;
  }
  if (ao.pit_exit_slip_discrimination) {
    const s = ao.pit_exit_slip_discrimination;
    html += `<h3>出站初弯滑移判模实际值</h3>
      <p class="situation">实测 ${s.observed_slip} ｜ 双节点 ${s.slip_two_node}（误差 ${s.two_node_error}）
      ｜ 表面单值 ${s.slip_surface_only}（误差 ${s.surface_error}）｜ 区分间隔 ${s.discrimination_gap}</p>`;
  }
  if (ao.cooling_settle) {
    const c = ao.cooling_settle;
    html += `<h3>冷却轨迹稳定时间（均值）</h3>
      <p class="situation">胎面稳定 ${c.tread_settle_s} s ｜ 胎芯稳定 ${c.core_settle_s} s ｜ 滞后 ${c.settle_lag_s} s
      ｜ 胎面稳定时胎芯残温 ${c.core_residual_at_tread_settle_c}°C ｜ 末端 Tt ${c.end_t_t_mean} / Tc ${c.end_t_c_mean}°C</p>`;
  }
  box.innerHTML = html;
}

async function runChecks() {
  const btn = $("btn-run-checks");
  btn.disabled = true;
  btn.textContent = "断言运行中（约数秒）…";
  $("checks-summary").textContent = "正在执行 C01–C15 …";
  try {
    const r = await api("/api/check");
    renderReport(r.report);
  } catch (e) {
    $("checks-summary").className = "checks-summary has-fail";
    $("checks-summary").textContent = `断言执行失败：${e.message}`;
  } finally {
    btn.disabled = false;
    btn.textContent = "运行全部断言（15 项）";
  }
}

/* ------------------------------------------------------------ 试车台 */
function setSnapshotBadge(v) {
  const b = $("badge-snapshot");
  if (!v || v.snapshot_present === false) {
    b.textContent = "原值快照未生成（python3 main.py freeze）";
    b.className = "badge badge-warn";
    return;
  }
  if (v.ok) {
    b.textContent = "原值快照 ✓ 台账/哈希一致";
    b.className = "badge badge-ok";
  } else {
    b.textContent = `原值快照差异：${(v.changed_files || []).length} 文件 / ${(v.ledger_mismatches || []).length} 台账`;
    b.className = "badge badge-bad";
  }
}

async function loadBench() {
  if (benchLoaded) return;
  benchLoaded = true;
  try {
    const b = await api("/api/bench");
    setSnapshotBadge(b.snapshot_verify);
    $("ledger-body").innerHTML = b.ledger.map((it) =>
      `<tr><td><code>${esc(it.key)}</code></td><td>${esc(it.value)}</td>
       <td>${esc(it.unit || "")}</td><td>${esc(it.meaning)}<br><span class="hint">出处：${esc(it.source)}</span></td></tr>`).join("");
    const g = b.git || {};
    $("bench-provenance").innerHTML = `
      <div><b>项目：</b>${esc(b.sources[0] ? "TireTempWindowLab" : "")} · 模型 ${esc(P_MODEL())}</div>
      <div><b>Git：</b>${esc(g.commit_short || "无提交")} ${esc(g.commit_subject || "")}
        （工作区未提交条目 ${g.uncommitted_entries ?? 0}）</div>
      <div><b>快照：</b>${esc(b.snapshot_path)}</div>
      <div><b>参考输入 SHA：</b><code>${esc((b.reference_input_sha256 || "缺失").slice(0, 16))}…</code></div>
      <div><b>预期值 SHA：</b><code>${esc((b.expected_temps_sha256 || "缺失").slice(0, 16))}…</code></div>
      <div><b>来源清单：</b>${(b.sources || []).map((s) => `「${esc(s.name)}」`).join(" ")}</div>`;
    const checks = (b.snapshot_verify && b.snapshot_verify.hash_checks) || [];
    $("hash-list").innerHTML = checks.map((h) => `
      <div class="hash-row">
        <span><code>${esc(h.file)}</code></span>
        <code title="${esc(h.current_sha256 || "")}">${esc((h.current_sha256 || "缺失").slice(0, 12))}</code>
        <span class="${h.match ? "hash-ok" : "hash-bad"}">${h.match ? "✓" : "变更"}</span>
      </div>`).join("");
    $("ledger-filter").addEventListener("input", (e) => {
      const q = e.target.value.trim().toLowerCase();
      $("ledger-body").querySelectorAll("tr").forEach((tr) => {
        tr.style.display = tr.textContent.toLowerCase().includes(q) ? "" : "none";
      });
    });
  } catch (e) {
    $("bench-verify").textContent = `试车台加载失败：${e.message}`;
  }
}
function P_MODEL() { return (meta && meta.model_version) || ""; }

async function benchReplay() {
  const btn = $("btn-replay");
  btn.disabled = true;
  $("replay-result").textContent = "重放中…";
  try {
    const r = await api("/api/bench/replay");
    $("replay-result").innerHTML = `✓ ${esc(r.message)}（最大偏差 ${r.max_temp_diff_vs_frozen_c} °C；` +
      `重放 ${r.replayed ? r.replayed.readings.length : 0} 个入弯点）`;
  } catch (e) {
    $("replay-result").textContent = `重放失败：${e.message}`;
  } finally {
    btn.disabled = false;
  }
}

/* ------------------------------------------------------------ 标签页 / 事件 */
function bindEvents() {
  $("btn-play").addEventListener("click", async () => {
    if (S && S.status === "done") { loadScenario(S.scenario.id); return; }
    await control({ action: "play" });
    setPlaying(true);
  });
  $("btn-pause").addEventListener("click", async () => {
    await control({ action: "pause" });
    setPlaying(false);
  });
  $("btn-step").addEventListener("click", async () => {
    setPlaying(false);
    await control({ action: "step", seconds: 1 });
  });
  $("btn-reset").addEventListener("click", async () => {
    setPlaying(false);
    await control({ action: "reset" });
    renderScenarioStrip();
    setPlaying(true);
  });
  $("sel-speed").addEventListener("change", (e) => { speedMul = Number(e.target.value); });
  $("pace-slider").addEventListener("change", async (e) => {
    await control({ action: "set_pace", pace: Number(e.target.value) });
  });
  $("btn-cool").addEventListener("click", () => control({ action: "add_cooling", seconds: 15 }));
  $("btn-pit-swap").addEventListener("click", () => control({ action: "decide_pit", pit_action: "swap_cold" }));
  $("btn-pit-stay").addEventListener("click", () => control({ action: "decide_pit", pit_action: "stay" }));
  $("btn-run-checks").addEventListener("click", runChecks);
  $("btn-replay").addEventListener("click", benchReplay);

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`tab-${btn.dataset.tab}`).classList.add("active");
      if (btn.dataset.tab === "bench") loadBench();
      if (btn.dataset.tab === "checks") renderChart();
    });
  });

  document.addEventListener("keydown", (e) => {
    if (e.code === "Space" && /^(BODY|HTML)$/.test(e.target.tagName)) {
      e.preventDefault();
      if (playing) { $("btn-pause").click(); } else { $("btn-play").click(); }
    }
  });
  let resizeT = null;
  window.addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(renderChart, 150); });

  setInterval(() => {
    const d = new Date();
    $("badge-clock").textContent = d.toLocaleTimeString("zh-CN", { hour12: false });
  }, 1000);
}

async function init() {
  bindEvents();
  try {
    meta = await api("/api/meta");
    $("badge-model").textContent = `模型 v${meta.model_version} · 包 v${meta.package_version}`;
    renderScenarioStrip();
  } catch (e) {
    $("badge-model").textContent = "后端连接失败：" + e.message;
  }
  try {
    const rep = await api("/api/report");
    if (rep && rep.summary) renderReport(rep);
  } catch (e) { /* 尚无报告 */ }
  try {
    const b = await api("/api/bench");
    setSnapshotBadge(b.snapshot_verify);
  } catch (e) { /* 试车台稍后加载 */ }
  await loadScenario("main_lap");
}

init();
