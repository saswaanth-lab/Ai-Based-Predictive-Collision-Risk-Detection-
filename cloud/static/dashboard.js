const $ = id => document.getElementById(id);
const NAMES = ["SAFE", "CAUTION", "HIGH RISK"];
const SIGNS = ["", "CAUTION – PEDESTRIAN AREA", "SLOW DOWN – PEDESTRIAN CROSSING"];
let sites = [], prevLevels = {};

function make(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
async function get(url) {
  const res = await fetch(url, {credentials: "same-origin"});
  if (res.status === 401) { location.href = "/login"; throw new Error("login"); }
  if (!res.ok) throw new Error(res.status);
  return res.json();
}
function beep() {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const osc = ctx.createOscillator(); osc.frequency.value = 880;
    osc.connect(ctx.destination); osc.start(); osc.stop(ctx.currentTime + 0.4);
  } catch (e) {}
}
function ago(sec) {
  if (sec < 90) return sec + " s ago";
  if (sec < 5400) return Math.round(sec / 60) + " min ago";
  return Math.round(sec / 3600) + " h ago";
}
function activeSite() {
  const id = $("siteSel").value;
  if (id) return sites.find(s => s.id === id);
  return sites.find(s => s.online && s.running) || sites.find(s => s.online) || sites[0];
}

function renderSites() {
  const box = $("sites"); box.innerHTML = "";
  $("noSites").style.display = sites.length ? "none" : "block";
  const chosen = $("siteSel").value;
  for (const s of sites) {
    const card = make("div", "site" + (chosen === s.id ? " sel" : ""));
    const top = make("div", "top");
    top.appendChild(make("b", "", s.name));
    top.appendChild(make("span", "pill " + (s.online ? "on" : "off"), s.online ? "Online" : "Offline"));
    card.appendChild(top);
    const row = make("div", "", "");
    row.style.marginTop = "8px";
    if (s.online && s.running) row.appendChild(make("span", "pill l" + s.level, NAMES[s.level]));
    else row.appendChild(make("span", "pill off", s.online ? "Idle" : "No signal"));
    card.appendChild(row);
    card.appendChild(make("div", "meta", s.online && s.running
      ? `${s.fps} FPS · ${s.peds} pedestrians · ${s.vehicles} vehicles`
      : "Last seen " + ago(s.age)));
    card.addEventListener("click", () => {
      $("siteSel").value = chosen === s.id ? "" : s.id; refresh();
    });
    box.appendChild(card);
  }
}

function fillSiteSelect() {
  const sel = $("siteSel"), keep = sel.value;
  const ids = [...sel.options].slice(1).map(o => o.value).join();
  if (ids === sites.map(s => s.id).join()) return;
  while (sel.options.length > 1) sel.remove(1);
  for (const s of sites) { const o = make("option", "", s.name); o.value = s.id; sel.appendChild(o); }
  sel.value = keep;
}

function renderView() {
  const s = activeSite();
  const banner = $("banner");
  $("viewTitle").textContent = "Near-live view" + (s ? " – " + s.name : "");
  if (!s || !s.online) {
    banner.textContent = s ? "OFFLINE" : "–"; banner.className = "banner off";
    $("sign").textContent = ""; $("frame").style.display = "none"; $("ph").style.display = "block";
    $("ph").textContent = s ? "This site is offline." : "No site connected yet.";
    return;
  }
  if (!s.running) {
    banner.textContent = "IDLE (camera not running)"; banner.className = "banner off";
    $("sign").textContent = "";
  } else {
    banner.textContent = NAMES[s.level]; banner.className = "banner" + (s.level ? " l" + s.level : "");
    $("sign").textContent = SIGNS[s.level];
    $("sign").style.color = s.level === 2 ? "var(--high)" : "var(--caution)";
  }
}
function refreshFrame() {
  const s = activeSite();
  if (!s || !s.online || !s.running || document.hidden) return;
  const img = $("frame");
  img.onload = () => { img.style.display = "block"; $("ph").style.display = "none"; };
  img.onerror = () => { img.style.display = "none"; $("ph").style.display = "block"; $("ph").textContent = "No picture yet."; };
  img.src = "/api/frame/" + encodeURIComponent(s.id) + "?t=" + Date.now();
}

function renderStats(st) {
  $("kHigh").textContent = st.high_24h; $("kCaution").textContent = st.caution_24h;
  $("kTotal").textContent = st.total; $("kOnline").textContent = sites.filter(s => s.online).length;
  const chart = $("chart"), labels = $("chartLabels");
  chart.innerHTML = ""; labels.innerHTML = "";
  const max = Math.max(1, ...st.hourly.map(h => h.high + h.caution));
  st.hourly.forEach((h, i) => {
    const hoursAgo = 23 - i;
    const when = new Date((st.now - hoursAgo * 3600) * 1000);
    const col = make("div", "col");
    col.title = `${when.getHours()}:00  –  ${h.high} high, ${h.caution} caution`;
    if (h.caution) { const d = make("div", "ca"); d.style.height = (h.caution / max * 100) + "%"; col.appendChild(d); }
    if (h.high) { const d = make("div", "hi"); d.style.height = (h.high / max * 100) + "%"; col.appendChild(d); }
    chart.appendChild(col);
    labels.appendChild(make("span", "", i % 4 === 0 ? when.getHours() + "h" : ""));
  });
}

function cell(row, text) { const td = make("td", "", text); row.appendChild(td); return td; }
function renderEvents(events) {
  const body = $("events"); body.innerHTML = "";
  const names = Object.fromEntries(sites.map(s => [s.id, s.name]));
  for (const e of events) {
    const tr = make("tr");
    cell(tr, new Date(e.ts * 1000).toLocaleString());
    cell(tr, names[e.site] || e.site); cell(tr, e.location);
    cell(tr, "").appendChild(make("span", "pill " + (e.level === "HIGH RISK" ? "h" : "c"), e.level));
    cell(tr, e.objects); cell(tr, e.ttc == null ? "–" : e.ttc.toFixed(1) + " s");
    const td = cell(tr, "");
    if (e.snapshot) {
      const a = make("a", "", "view"); a.href = "/snap/" + e.uid + ".jpg";
      a.target = "_blank"; a.rel = "noopener"; td.appendChild(a);
    } else td.textContent = "–";
    body.appendChild(tr);
  }
  if (!events.length) { const tr = make("tr"); const td = cell(tr, "No events yet."); td.colSpan = 7; td.className = "empty"; body.appendChild(tr); }
}

async function refresh() {
  if (document.hidden) return;
  const q = new URLSearchParams();
  if ($("siteSel").value) q.set("site", $("siteSel").value);
  if ($("levelSel").value) q.set("level", $("levelSel").value);
  try {
    sites = await get("/api/sites");
    fillSiteSelect(); renderSites(); renderView();
    const [stats, events] = await Promise.all([
      get("/api/stats?" + (q.has("site") ? "site=" + q.get("site") : "")),
      get("/api/events?" + q.toString())]);
    renderStats(stats); renderEvents(events);
    $("csv").href = "/events.csv?" + q.toString();
    $("updated").textContent = "Updated " + new Date().toLocaleTimeString();
    for (const s of sites) {
      if (s.online && s.running && s.level === 2 && prevLevels[s.id] !== 2 && $("sound").checked) beep();
      prevLevels[s.id] = s.online && s.running ? s.level : 0;
    }
  } catch (e) { $("updated").textContent = "Connection problem – retrying…"; }
}

$("siteSel").addEventListener("change", () => { refresh(); refreshFrame(); });
$("levelSel").addEventListener("change", refresh);
$("logout").addEventListener("click", async () => {
  await fetch("/logout", {method: "POST", credentials: "same-origin"}); location.href = "/login";
});
document.addEventListener("visibilitychange", () => { refresh(); refreshFrame(); });
refresh().then(refreshFrame);
setInterval(refresh, 5000);
setInterval(refreshFrame, 4000);
