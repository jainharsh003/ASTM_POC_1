"use strict";

const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const parseDay = (iso) => { const [y, m, d] = iso.split("-").map(Number); return new Date(y, m - 1, d); };
const short = (iso) => { if (!iso) return "–"; const d = parseDay(iso); return `${String(d.getDate()).padStart(2, "0")} ${MONTHS[d.getMonth()]}`; };
const long = (iso) => { const d = parseDay(iso); return `${DAYS[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`; };

const STATUS = {
  due_now: ["Due: ticket on next run", "b-warn"],
  ticket_open: ["IAM ticket raised", "b-info"],
  upcoming: ["Upcoming", "b-warn"],
  healthy: ["Healthy", "b-ok"],
  data_error: ["Data issue", "b-bad"],
  stale: ["Stale row", "b-bad"],
  inactive: ["Inactive", "b-grey"],
  excluded: ["Excluded", "b-grey"],
  other_team: ["Other team", "b-grey"],
};
const FILTERS = {
  all: () => true,
  action: (a) => ["due_now", "ticket_open", "upcoming"].includes(a.status),
  healthy: (a) => a.status === "healthy",
  ignored: (a) => ["inactive", "excluded", "other_team", "data_error", "stale"].includes(a.status),
};

let state = null;
let filter = "all";
let lastEventId = 0;
let lastKpis = {};
let busy = false;

async function api(path, method = "GET") {
  const res = await fetch(path, { method, headers: { Accept: "application/json" } });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch { /* keep statusText */ }
    throw new Error(detail);
  }
  return res.json();
}

async function act(path) {
  if (busy) return;
  busy = true;
  document.querySelectorAll("button").forEach((b) => (b.disabled = true));
  try { render(await api(path, "POST")); }
  catch (e) { showBanner(e.message); }
  finally { busy = false; document.querySelectorAll("button").forEach((b) => (b.disabled = false)); }
}

function showBanner(text) {
  const el = $("banner");
  el.hidden = !text;
  el.textContent = text || "";
}

async function poll() {
  try { render(await api("/api/state")); }
  catch (e) { setStatus("error", "Service not reachable"); }
  finally { setTimeout(poll, 1500); }
}

function setStatus(kind, text) {
  $("status").className = `status ${kind}`;
  $("status-text").textContent = text;
}

function countdown() {
  if (!state) return;
  const demo = state.mode === "demo";
  if (state.last_error) return setStatus("error", "Last run failed: see activity");
  if (demo && !state.demo.playing) return setStatus("", "Automation paused");
  if (!state.next_run) return setStatus("running", "Automation running");
  const secs = Math.max(0, Math.round((new Date(state.next_run) - new Date()) / 1000));
  if (demo) return setStatus("running", secs <= 0 ? "Running cycle…" : `Running · next day in ${secs}s`);
  const when = new Date(state.next_run);
  const sameDay = when.toDateString() === new Date().toDateString();
  setStatus("running", `Running · next run ${sameDay ? "today" : when.toLocaleDateString(undefined, { weekday: "short" })} ${when.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`);
}

function render(s) {
  state = s;
  const demo = s.mode === "demo";
  showBanner(s.source_error ? `Account list could not be read: ${s.source_error}` : "");

  $("mode-pill").textContent = demo ? "DEMO · SIMULATED CLOCK" : "LIVE";
  $("mode-pill").className = demo ? "pill" : "pill live";
  $("date-label").textContent = demo ? "Simulated date" : "Today";
  $("today").textContent = long(s.today);
  $("day-count").textContent = demo ? `Day ${s.demo.day} of the demo` : `Daily run at ${s.schedule}`;
  $("demo-controls").hidden = !demo;
  $("btn-reset").hidden = !demo;
  if (demo) {
    $("btn-play").textContent = s.demo.playing ? "Pause automation" : "Start automation";
    document.querySelectorAll("[data-speed]").forEach((b) => b.classList.toggle("on", Number(b.dataset.speed) === s.demo.tick_seconds));
    $("hint").textContent = `Demo: each tick is one day. The automation raises tickets ${s.config.lead_days} days before expiry; a simulated IAM engineer resets passwords ${s.demo.iam_turnaround_days} days after a ticket is raised; the automation then updates the list by itself. You can also close a ticket yourself in ServiceNow.`;
  } else {
    $("hint").textContent = "Live: runs at startup and every day at the scheduled time. Close tickets in ServiceNow; the next run updates the list automatically.";
  }
  countdown();

  renderKpis(s.kpis);
  renderPipeline(s.pipeline);
  renderAccounts(s.accounts);
  renderEvents(s.events);
  renderTickets(s.tickets);
  renderOutlook(s.timeline, s.today, s.config.lead_days);
  renderNotifications(s.notifications, s.config.team);
  renderRuns(s.runs);
  renderRules(s.config);
  $("catalog").textContent = s.config.catalog_item;
}

function renderKpis(k) {
  const cards = [
    ["monitored", "Accounts monitored", k.monitored, `${k.excluded} other-team / excluded ignored`],
    ["upcoming", "Due in the next 7 days", k.upcoming, "tickets go out automatically"],
    ["open_tickets", "Open IAM tickets", k.open_tickets, `${k.tickets_raised} raised in total`],
    ["passwords_reset", "Passwords reset", k.passwords_reset, `${k.completed_tickets} tickets completed by IAM`],
    ["expired", "Expired accounts", k.expired, k.expired === 0 ? "no service outages" : "needs attention", k.expired === 0 ? "good" : ""],
    ["minutes_saved", "Manual work avoided", fmtMinutes(k.minutes_saved), `est. ${k.minutes_per_ticket} min per ticket`],
  ];
  $("kpis").innerHTML = cards.map(([key, label, value, sub, cls]) => {
    const changed = lastKpis[key] !== undefined && lastKpis[key] !== value;
    return `<div class="kpi ${cls || ""} ${changed ? "flash" : ""}"><div class="k-label">${esc(label)}</div><div class="k-value">${esc(value)}</div><div class="k-sub">${esc(sub)}</div></div>`;
  }).join("");
  lastKpis = Object.fromEntries(cards.map(([key, , value]) => [key, value]));
}

function fmtMinutes(m) { return m >= 60 ? `${(m / 60).toFixed(m % 60 ? 1 : 0)} h` : `${m} min`; }

function renderPipeline(p) {
  const stages = [
    ["Read", p.listed, "SharePoint list", "all rows, every run"],
    ["Filter", p.team, "Team accounts", "other teams never ticketed"],
    ["Check", p.due, "In 5-day window", "expiry − 5 days, weekend-aware"],
    ["Raise", p.raised, "IAM tickets raised", "grouped, fixed template"],
    ["Track", p.completed, "Reset by IAM", "status polled in ServiceNow"],
    ["Update", p.list_updated, "List updated", "Last Reset + next expiry"],
  ];
  $("pipeline").innerHTML = stages.map(([step, value, label, desc]) =>
    `<li class="stage ${value > 0 ? "active" : ""}"><div class="s-step">${esc(step)}</div><div class="s-value">${esc(value)}</div><div class="s-label">${esc(label)}</div><div class="s-desc">${esc(desc)}</div></li>`
  ).join("");
}

function daysCell(a) {
  if (a.days === null || a.days === undefined) return `<td class="days-col"></td>`;
  const pct = Math.max(3, Math.min(100, (a.days / 90) * 100));
  const tone = a.days < 0 ? "bad" : a.status === "ticket_open" ? "info" : a.days <= 7 ? "warn" : "";
  return `<td class="days-col"><div class="days"><div class="bar ${tone}"><span style="width:${pct}%"></span></div><span class="n">${a.days}</span></div></td>`;
}

function ownerCell(owners) {
  const list = (owners || "").split(",").map((o) => o.trim()).filter(Boolean);
  if (!list.length) return "–";
  return esc(list[0]) + (list.length > 1 ? ` <span class="muted">+${list.length - 1}</span>` : "");
}

function renderAccounts(accounts) {
  const rows = accounts.filter(FILTERS[filter]);
  $("accounts").innerHTML = rows.length ? rows.map((a) => {
    const [label, cls] = STATUS[a.status] || [a.status, "b-grey"];
    const ignored = FILTERS.ignored(a);
    const badge = a.ritm ? `${label} · ${a.ritm}` : label;
    return `<tr class="${ignored ? "dim" : ""}">
      <td class="mono">${esc(a.name)}${a.last_ticket && !ignored ? `<span class="small">last reset ${esc(a.last_ticket)}</span>` : ""}</td>
      <td>${ignored ? "–" : esc((a.profile || "–").replace(/ Service Accounts$/, ""))}</td>
      <td title="${esc(a.owners)}" class="nowrap">${ownerCell(a.owners)}</td>
      <td>${a.expires ? short(a.expires) : "–"}</td>
      ${daysCell(a)}
      <td><span class="badge ${cls}">${esc(badge)}</span>${a.detail ? `<span class="small">${esc(a.detail)}</span>` : ""}</td>
    </tr>`;
  }).join("") : `<tr><td colspan="6" class="empty">Nothing in this view.</td></tr>`;
}

function renderEvents(events) {
  $("event-count").textContent = events.length ? `${events.length} most recent` : "";
  const maxId = events.reduce((m, e) => Math.max(m, e.id), 0);
  $("events").innerHTML = events.length ? events.map((e) =>
    `<li class="${esc(e.level)} ${lastEventId && e.id > lastEventId ? "new" : ""}"><span class="ic"></span><div><div class="msg">${esc(e.message)}</div><div class="when">${short(e.day)} · ${esc(e.kind.replace(/_/g, " "))}</div></div></li>`
  ).join("") : `<li class="empty">No activity yet. ${state.mode === "demo" ? "Press “Start automation”." : "The first run starts shortly."}</li>`;
  lastEventId = maxId;
}

function renderTickets(tickets) {
  $("tickets").innerHTML = tickets.length ? tickets.map((t) => {
    const closed = !!t.closed;
    const complete = (t.state || "").toLowerCase() === "closed complete";
    const cls = !closed ? "b-info" : complete ? "b-ok" : "b-bad";
    const urgent = t.title.startsWith("URGENT");
    return `<tr>
      <td class="mono">${esc(t.ritm)}<span class="small">${esc(t.request || "")}</span></td>
      <td>${urgent ? `<span class="badge b-warn">Catch-up</span> ` : ""}${esc(t.title.replace(/^URGENT - /, ""))}<span class="small">for ${esc(t.requested_for)}</span></td>
      <td title="${esc(t.accounts.join(", "))}">${t.accounts.length}</td>
      <td>${short(t.raised)}</td>
      <td>${short(t.due)}</td>
      <td><span class="badge ${cls}">${esc(t.state)}</span>${closed ? `<span class="small">${short(t.closed)}</span>` : ""}</td>
    </tr>`;
  }).join("") : `<tr><td colspan="6" class="empty">No tickets yet.</td></tr>`;
}

function renderOutlook(timeline, todayIso, leadDays) {
  const today = parseDay(todayIso);
  const counts = Object.fromEntries(timeline);
  const max = Math.max(1, ...timeline.map(([, n]) => n));
  const cols = [];
  for (let i = 0; i <= 45; i++) {
    const d = new Date(today); d.setDate(d.getDate() + i);
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    const n = counts[iso] || 0;
    cols.push(`<div class="col ${n === 0 ? "zero" : i <= leadDays ? "window" : ""}" title="${short(iso)}: ${n} account(s) expire"><span style="height:${(n / max) * 100}%"></span></div>`);
  }
  $("outlook").innerHTML = cols.join("");
  let axis = $("outlook").nextElementSibling;
  if (!axis || !axis.classList.contains("outlook-axis")) {
    axis = document.createElement("div"); axis.className = "outlook-axis"; $("outlook").after(axis);
  }
  axis.innerHTML = `<span>today</span><span>amber = inside the ${leadDays}-day ticket window</span><span>+45 days</span>`;
}

function renderNotifications(items, team) {
  $("notif-to").textContent = `to ${team.join(", ")}`;
  const open = new Set([...document.querySelectorAll("#notifications details[open]")].map((d) => d.dataset.id));
  $("notifications").innerHTML = items.length ? items.map((n) =>
    `<li><details data-id="${n.id}" ${open.has(String(n.id)) ? "open" : ""}><summary>${esc(n.subject)}<div class="meta">${short(n.day)} · email to ${esc(n.to)}</div></summary><pre>${esc(n.body)}</pre></details></li>`
  ).join("") : `<li class="empty">No notifications yet.</li>`;
}

function renderRuns(runs) {
  $("runs").innerHTML = runs.length ? runs.map((r) => `<tr>
    <td>${short(r.day)}</td><td>${esc(r.trigger)}</td><td>${r.raised}</td><td>${r.closed}</td><td>${r.failed}</td>
    <td><span class="badge ${r.ok ? "b-ok" : "b-bad"}">${r.ok ? "OK" : "Failed"}</span></td></tr>`
  ).join("") : `<tr><td colspan="6" class="empty">No runs yet.</td></tr>`;
}

function renderRules(c) {
  $("rules").innerHTML = `
    <dt>Team (owners)</dt><dd>${esc(c.team.join(", "))}</dd>
    <dt>Ticket raised</dt><dd>${c.lead_days} days before expiry${c.skip_weekends ? ", moved to Friday if on a weekend" : ""}</dd>
    <dt>Never ticketed</dt><dd class="mono">${esc(c.excluded_patterns.join(", ") || "–")} and any account not owned by the team</dd>
    <dt>Catalog item</dt><dd>${esc(c.catalog_item)} → ${esc(c.assignment_group)}</dd>
    <dt>Opened by</dt><dd>${esc(c.opened_by)}</dd>
    <dt>Ticket types</dt><dd>${c.profiles.map((p) => `<div class="profile"><strong>${esc(p.name)}</strong><span class="small muted">${esc(p.timing)}</span></div>`).join("")}</dd>`;
}

$("btn-play").addEventListener("click", () => act(state && state.demo && state.demo.playing ? "/api/demo/pause" : "/api/demo/play"));
$("btn-step").addEventListener("click", () => act("/api/demo/step"));
$("btn-run").addEventListener("click", () => act("/api/run-now"));
$("btn-reset").addEventListener("click", () => { if (confirm("Reset the demo? All demo tickets and history are cleared.")) act("/api/demo/reset"); });
document.querySelectorAll("[data-speed]").forEach((b) => b.addEventListener("click", () => act(`/api/demo/speed?seconds=${b.dataset.speed}`)));
$("filters").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-filter]");
  if (!b) return;
  filter = b.dataset.filter;
  document.querySelectorAll("#filters button").forEach((x) => x.classList.toggle("on", x === b));
  if (state) renderAccounts(state.accounts);
});

setInterval(countdown, 500);
poll();
