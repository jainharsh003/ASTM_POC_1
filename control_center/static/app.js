"use strict";

const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (iso) => iso ? new Date(iso + "T00:00:00").toLocaleDateString(undefined, { day: "2-digit", month: "short", year: "numeric" }) : "-";
const short = (iso) => iso ? new Date(iso + "T00:00:00").toLocaleDateString(undefined, { day: "2-digit", month: "short" }) : "-";

let state = null;
let filter = "all";
let seenEvents = new Set();
let lastKpis = {};
let busy = false;

const STATUS = {
  due: ["Ticket on next run", "b-warn"],
  ticket_open: ["Ticket open", "b-info"],
  reset_pending_resolve: ["Reset done: resolve ticket", "b-ok"],
  upcoming: ["Upcoming", "b-grey"],
  healthy: ["Healthy", "b-ok"],
  disabled: ["Disabled: no ticket", "b-grey"],
  never_expires: ["Never expires: audit", "b-grey"],
  data_error: ["Data issue", "b-bad"],
  outside_ou: ["Outside OU: ignored", "b-grey"],
};
const FILTERS = {
  all: () => true,
  window: (a) => a.status === "due" || a.status === "ticket_open" || a.status === "reset_pending_resolve",
  healthy: (a) => a.status === "healthy" || a.status === "upcoming",
  listed: (a) => ["disabled", "never_expires", "data_error", "outside_ou"].includes(a.status),
};

async function api(path, method = "GET") {
  const res = await fetch(path, { method });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch (_) { /* ignore */ }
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

function showBanner(msg) {
  const b = $("banner");
  b.hidden = !msg;
  b.textContent = msg || "";
}

function ticketLink(number) {
  if (!number) return "";
  if (!state.portal) return `<span class="mono">${esc(number)}</span>`;
  return `<a class="mono ticket-link" href="/servicenow/ticket/${encodeURIComponent(number)}" target="iam-portal" title="Open in the IAM portal">${esc(number)} &#8599;</a>`;
}

function priorityBadge(p) {
  if (!p) return '<span class="muted">-</span>';
  const cls = { P1: "b-bad", P2: "b-warn", P3: "b-info", P4: "b-grey" }[p] || "b-grey";
  return `<span class="badge ${cls}">${esc(p)}</span>`;
}

function daysCell(a) {
  if (a.days === null || a.days === undefined) return '<span class="muted">-</span>';
  const t = state.config.threshold_days;
  const pct = Math.max(4, Math.min(100, (a.days / state.config.max_password_age_days) * 100));
  const cls = a.days < 0 ? "bad" : a.days <= 3 ? "bad" : a.days <= 7 ? "warn" : a.days <= t ? "info" : "";
  return `<div class="days"><div class="bar ${cls}"><span style="width:${a.days < 0 ? 100 : pct}%"></span></div><span class="n">${a.days}</span></div>`;
}

function render(s) {
  state = s;
  const demo = s.mode === "demo";
  $("mode-pill").textContent = demo ? "DEMO" : "LIVE";
  $("mode-pill").classList.toggle("live", !demo);
  $("date-label").textContent = demo ? "Simulated run date" : "Run date";
  $("today").textContent = fmt(s.today);
  $("day-count").textContent = demo ? `Day ${s.demo.day + 1}` : `daily at ${s.schedule}`;
  $("demo-controls").hidden = !demo;
  $("btn-reset").hidden = !demo;
  $("btn-play").textContent = demo && s.demo.playing ? "Pause" : "Start daily runs";
  document.querySelectorAll("[data-speed]").forEach((b) => b.classList.toggle("on", demo && Number(b.dataset.speed) === s.demo.tick_seconds));

  const status = $("status");
  const running = demo ? s.demo.playing : true;
  const err = s.last_error || s.source_error;
  status.className = "status " + (err ? "error" : running ? "running" : "");
  $("status-text").textContent = err ? "Attention: see banner"
    : demo ? (s.demo.playing ? `Running: one day every ${s.demo.tick_seconds}s` : (s.demo.processed_today ? "Paused" : "Ready: no run yet today"))
    : (s.next_run ? `Next run ${new Date(s.next_run).toLocaleString()}` : "Scheduled");
  showBanner(err ? (s.source_error ? `Account export: ${s.source_error}` : `Last run: ${s.last_error}`) : "");
  $("hint").textContent = demo
    ? (s.demo.auto_iam
        ? `Day 1 is ${fmt(s.demo.start)}. Automatic IAM resets and resolves tickets after ${s.demo.iam_turnaround_days} days.`
        : `Day 1 is ${fmt(s.demo.start)}. You are IAM: click a ticket number to open it in the IAM portal, request the password reset and resolve it. Then run the next day.`)
    : "Live: the job runs at startup and daily. Work the tickets in the IAM portal.";

  const latest = s.runs[0];
  $("latest-report").hidden = !latest || !latest.html;
  if (latest && latest.html) $("latest-report").href = latest.html;

  renderKpis(s.kpis);
  renderPipeline(s.pipeline, latest);
  renderAccounts();
  renderEvents(s.events);
  renderTickets(s.tickets, s.config);
  renderOutlook(s.timeline, s.today);
  renderNotifications(s.notifications);
  renderRuns(s.runs);
  renderWarnings(s.last_warnings);
  renderRules(s.config);
}

function renderKpis(k) {
  const items = [
    ["accounts", "Accounts in export", k.accounts, `${k.in_scope} in the service-account OU`],
    ["in_window", "Expiring ≤ 14 days", k.in_window, k.expired ? `${k.expired} already expired` : "incl. expired"],
    ["tickets_created", "Tickets created", k.tickets_created, `${k.runs} run(s) so far`],
    ["open_tickets", "Open at IAM", k.open_tickets ?? "-", "in the IAM queue"],
    ["duplicates_skipped", "Duplicates prevented", k.duplicates_skipped, "latest run (open ticket exists)"],
    ["no_owner", "Flagged: no owner", k.no_owner, "routed to default group"],
    ["excluded", "Excluded (listed)", k.excluded, "disabled / never expires"],
    ["warnings", "Data warnings", k.warnings, "latest run, run continued"],
  ];
  $("kpis").innerHTML = items.map(([key, label, value, sub]) => {
    const changed = lastKpis[key] !== undefined && lastKpis[key] !== value;
    const cls = key === "no_owner" && value ? "warn" : key === "duplicates_skipped" && value ? "good" : "";
    return `<div class="kpi ${cls} ${changed ? "flash" : ""}"><div class="k-label">${label}</div><div class="k-value">${esc(value)}</div><div class="k-sub">${esc(sub)}</div></div>`;
  }).join("");
  lastKpis = { ...k };
}

function renderPipeline(p, latest) {
  const stages = [
    ["1", "Read export", p.read, "directory export (CSV)"],
    ["2", "Validate & scope", p.valid, "service-account OU, data checks"],
    ["3", "Within 14 days", p.in_window, "90-day policy, priority P1-P4"],
    ["4", "Duplicate check", p.duplicates, "open ticket with same correlation ID"],
    ["5", "Tickets created", p.created, "IAM-Operations / default group"],
    ["6", "Owners notified", p.notified, "mock email with ticket number"],
  ];
  $("pipeline").innerHTML = stages.map(([n, label, v, desc]) =>
    `<li class="stage ${v ? "active" : ""}"><div class="s-step">Step ${n}</div><div class="s-value">${esc(v)}</div><div class="s-label">${label}</div><div class="s-desc">${desc}</div></li>`).join("");
  $("pipeline-note").textContent = latest ? `latest run: ${fmt(latest.day)} (${latest.trigger})` : "no run yet";
}

function renderAccounts() {
  const rows = state.accounts.filter(FILTERS[filter]);
  $("accounts").innerHTML = rows.map((a) => {
    const [label, cls] = STATUS[a.status] || [a.status, "b-grey"];
    const flags = (a.flags || []).map((f) => `<span class="badge ${f === "EXPIRED" ? "b-bad" : "b-warn"}">${esc(f.replace(/_/g, " ").toLowerCase())}</span>`).join(" ");
    const dim = ["disabled", "never_expires", "outside_ou"].includes(a.status) ? "dim" : "";
    const expired = a.days !== null && a.days !== undefined && a.days < 0 && (a.status === "due" || a.status === "ticket_open") ? "expired" : "";
    const owner = a.owner ? `${esc(a.owner)}<span class="small">${esc(a.owner_email)}</span>` : (a.status === "data_error" || a.status === "outside_ou" ? "" : '<span class="badge b-warn">no owner</span>');
    return `<tr class="${dim} ${expired}">
      <td class="mono">${esc(a.name)}<span class="small">${esc(a.application || "")}</span></td>
      <td>${owner}</td>
      <td class="nowrap">${a.expires ? short(a.expires) : "-"}<span class="small">${a.last_set ? "last set " + short(a.last_set) : ""}</span>${a.window && a.status !== "disabled" ? `<span class="small">ticket from ${short(a.window)}</span>` : ""}</td>
      <td>${daysCell(a)}</td>
      <td>${priorityBadge(a.priority)}</td>
      <td><span class="badge ${cls}">${label}</span> ${ticketLink(a.ticket)} ${flags}
          <span class="small">${esc(a.group && a.status !== "healthy" && a.status !== "upcoming" ? a.group : a.detail || "")}</span></td>
    </tr>`;
  }).join("") || '<tr><td colspan="6" class="empty">No accounts in this view</td></tr>';
}

function renderEvents(events) {
  $("event-count").textContent = `${events.length} recent`;
  $("events").innerHTML = events.map((e) => {
    const isNew = seenEvents.size && !seenEvents.has(e.id);
    return `<li class="${esc(e.level)} ${isNew ? "new" : ""}"><span class="ic"></span><div><div class="msg">${esc(e.message)}</div><div class="when">${fmt(e.day)}</div></div></li>`;
  }).join("") || '<li class="empty">Nothing yet. Start the daily runs.</li>';
  seenEvents = new Set(events.map((e) => e.id));
}

function renderTickets(tickets, cfg) {
  $("category").textContent = cfg.category;
  $("tickets").innerHTML = tickets.map((t) => {
    const stateCls = t.active ? "b-info" : "b-ok";
    const origin = t.seeded ? '<span class="small">existing (seed)</span>' : (state.created_on[t.number] ? `<span class="small">raised ${short(state.created_on[t.number])}</span>` : "");
    return `<tr class="${t.active ? "" : "dim"}">
      <td>${ticketLink(t.number)}${origin}</td>
      <td>${esc(t.priority)}</td>
      <td>${esc(t.short_description)}<span class="small">${esc(t.requested_for || "")}</span></td>
      <td>${esc(t.group)}</td>
      <td class="nowrap">${t.expiry ? short(t.expiry) : "-"}${t.new_expiry ? ` → <b>${short(t.new_expiry)}</b>` : ""}
          <span class="small">${t.new_expiry ? `reset ${short(t.reset_on)} · next ticket ${short(t.next_ticket)}` : (t.window ? `ticket window from ${short(t.window)}` : "")}</span></td>
      <td><span class="badge ${stateCls}">${esc(t.state)}</span></td>
    </tr>`;
  }).join("") || '<tr><td colspan="6" class="empty">No tickets</td></tr>';
}

function renderOutlook(timeline, today) {
  const start = new Date(today + "T00:00:00");
  const counts = Object.fromEntries(timeline);
  const days = [];
  for (let i = -7; i <= 45; i++) {
    const d = new Date(start); d.setDate(d.getDate() + i);
    const iso = d.toISOString().slice(0, 10);
    days.push([iso, counts[iso] || 0, i]);
  }
  const max = Math.max(1, ...days.map((d) => d[1]));
  const t = state.config.threshold_days;
  $("outlook").innerHTML = days.map(([iso, n, i]) =>
    `<div class="col ${i <= t ? "window" : ""} ${i < 0 ? "past" : ""} ${n ? "" : "zero"}" title="${iso}: ${n} expiring"><span style="height:${(n / max) * 100}%"></span></div>`).join("");
  $("outlook-axis").innerHTML = `<span>-7 d</span><span>today</span><span>+${t} d (window)</span><span>+45 d</span>`;
}

function renderNotifications(list) {
  $("notifications").innerHTML = list.map((n) =>
    `<li><details><summary>${esc(n.subject)}</summary><div class="meta">to ${esc(n.to)} · ${fmt(n.day)}</div><pre>${esc(n.body)}</pre></details></li>`).join("")
    || '<li class="empty">No notifications yet</li>';
}

function renderRuns(runs) {
  $("runs").innerHTML = runs.map((r) => {
    const c = r.counts || {};
    const excluded = (c.excluded_disabled || 0) + (c.excluded_password_never_expires || 0);
    return `<tr>
      <td class="nowrap">${fmt(r.day)}</td><td>${esc(r.trigger)}</td>
      <td>${c.ticket_created || 0}</td><td>${c.skipped_duplicate || 0}</td><td>${excluded}</td><td>${r.warnings}</td>
      <td>${r.ok ? '<span class="badge b-ok">OK</span>' : `<span class="badge b-bad" title="${esc(r.error || "")}">Failed: retried next run</span>`}</td>
      <td class="nowrap">${r.html ? `<a href="${r.html}" target="_blank" rel="noopener">HTML</a> · <a href="${r.csv}">CSV</a>` : "-"}</td>
    </tr>`;
  }).join("") || '<tr><td colspan="8" class="empty">No runs yet</td></tr>';
}

function renderWarnings(list) {
  $("warnings").innerHTML = list.map((w) => `<li>${esc(w)}</li>`).join("") || '<li class="empty">None</li>';
}

function renderRules(c) {
  const bands = c.priority_rules.map((r, i) => {
    const lo = i === 0 ? null : c.priority_rules[i - 1].max_days_left + 1;
    const text = lo === null ? (r.max_days_left < 0 ? "expired" : `≤ ${r.max_days_left} days`) : `${Math.max(lo, 0)}–${r.max_days_left} days`;
    return `${r.priority}: ${text}`;
  }).join(" · ");
  const rows = [
    ["Password policy", `${c.max_password_age_days} days max age`],
    ["Ticket when", `≤ ${c.threshold_days} days left (expired included)`],
    ["Priority", bands],
    ["Scope", `<span class="mono">${esc(c.service_account_ou)}</span>`],
    ["Excluded", "disabled, password never expires (listed in report)"],
    ["Assignment group", `${esc(c.assignment_group)}; no owner → ${esc(c.default_group)} (flagged)`],
    ["Category", esc(c.category)],
    ["Short description", `<span class="mono">${esc(c.short_description)}</span>`],
    ["Duplicate check", "correlation ID <span class=\"mono\">&lt;account_name&gt;_&lt;expiry_date&gt;</span> vs open tickets; closed tickets don't block"],
    ["Source / endpoint", `<span class="mono">${esc(c.source)}</span> → <span class="mono">${esc(c.endpoint)}</span> (${esc(c.table)})`],
  ];
  $("rules").innerHTML = rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
}

// ---- wiring -------------------------------------------------------------------------------------

$("btn-play").onclick = () => act(state && state.demo && state.demo.playing ? "/api/demo/pause" : "/api/demo/play");
$("btn-step").onclick = () => act("/api/demo/step");
$("btn-run").onclick = () => act("/api/run-now");
$("btn-reset").onclick = () => { if (confirm("Reset the demo to day 1?")) act("/api/demo/reset"); };
document.querySelectorAll("[data-speed]").forEach((b) => (b.onclick = () => act(`/api/demo/speed?seconds=${b.dataset.speed}`)));
document.querySelectorAll("#filters button").forEach((b) => (b.onclick = () => {
  filter = b.dataset.filter;
  document.querySelectorAll("#filters button").forEach((x) => x.classList.toggle("on", x === b));
  if (state) renderAccounts();
}));

async function poll() {
  try { if (!busy) render(await api("/api/state")); }
  catch (e) { $("status").className = "status error"; $("status-text").textContent = "Control center not reachable"; }
}
poll();
setInterval(poll, 1500);
