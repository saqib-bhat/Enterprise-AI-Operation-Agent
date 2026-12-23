"use strict";

// The page is served by the API itself, so requests go to the same origin.
const API = "";
const TIMEOUT_MS = 60000;

const EXAMPLES = [
  ["Sales", "What was July revenue?"],
  ["Sales", "Show revenue by region"],
  ["Inventory", "Summarize recorded inventory levels."],
  ["Trend", "Show the trend analysis for sales revenue."],
  ["Policy", "What is the inventory reorder policy?"],
  ["Policy", "What does the returns policy say about refunds?"],
];

const TOOL_NAMES = {
  sql: "Database",
  rag: "Policy documents",
  calculator: "Calculator",
  data_analysis: "Trend analysis",
};

const MONEY_WORDS = ["cost", "revenue", "price", "amount", "sales", "profit", "expense"];

const $ = (id) => document.getElementById(id);
const thread = $("thread");
const form = $("composer");
const input = $("question");
const send = $("send");
let turnCount = 0;
let busy = false;

// ---------- small helpers ----------

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function label(name) {
  return String(name).replace(/_/g, " ").trim().replace(/\b\w/g, (c) => c.toUpperCase());
}

function formatValue(value, column = "") {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") {
    const money = MONEY_WORDS.some((word) => String(column).toLowerCase().includes(word));
    const digits = money || !Number.isInteger(value) ? 2 : 0;
    return value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  }
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

const icon = {
  check: '<svg viewBox="0 0 20 20"><path d="M5 10.5l3.2 3L15 7"/></svg>',
  alert: '<svg viewBox="0 0 20 20"><path d="M10 6.5v4.5M10 14h.01"/><circle cx="10" cy="10" r="7"/></svg>',
  clock: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="7"/><path d="M10 6.5V10l2.5 1.5"/></svg>',
};

function chip(text, kind, iconName) {
  const node = el("span", "chip" + (kind ? " " + kind : ""));
  node.innerHTML = (iconName ? icon[iconName] : "") + escapeHtml(text);
  return node;
}

// ---------- answer text ----------

// The agent writes a small subset of Markdown: paragraphs, "- " lists and **bold**.
function inline(text) {
  return escapeHtml(text).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
}

function renderMarkdown(text) {
  const root = el("div", "md");
  for (const block of String(text).trim().split(/\n\s*\n/)) {
    const lines = block.split("\n").filter((line) => line.trim());
    if (!lines.length) continue;
    if (lines.every((line) => line.startsWith("- "))) {
      const list = el("ul");
      for (const line of lines) list.appendChild(el("li")).innerHTML = inline(line.slice(2));
      root.appendChild(list);
    } else if (lines.length === 1 && /^\*\*[^*]+\*\*$/.test(lines[0])) {
      root.appendChild(el("p", "heading", lines[0].slice(2, -2)));
    } else {
      const p = el("p", lines[0].startsWith("Measured:") ? "note" : "");
      p.innerHTML = lines.map(inline).join("<br>");
      root.appendChild(p);
    }
  }
  return root;
}

// ---------- data view (chart and table) ----------

function buildTable(columns, rows) {
  const numeric = columns.map((_, i) => rows.every((row) => row[i] === null || typeof row[i] === "number"));
  const wrap = el("div", "table-wrap");
  const table = wrap.appendChild(el("table"));
  const head = table.appendChild(el("thead")).appendChild(el("tr"));
  columns.forEach((column, i) => head.appendChild(el("th", numeric[i] ? "n" : "", label(column))));
  const body = table.appendChild(el("tbody"));
  for (const row of rows) {
    const tr = body.appendChild(el("tr"));
    columns.forEach((column, i) => tr.appendChild(el("td", numeric[i] ? "n" : "", formatValue(row[i], column))));
  }
  return wrap;
}

function buildBars(columns, rows) {
  const valueIndex = columns.findLastIndex((_, i) => rows.every((row) => typeof row[i] === "number"));
  if (valueIndex < 0 || columns.length < 2) return null;
  const labelIndexes = columns.map((_, i) => i).filter((i) => i !== valueIndex);
  const shown = rows.slice(0, 15);
  const max = Math.max(...shown.map((row) => Math.abs(row[valueIndex]))) || 1;

  const box = el("div");
  const bars = box.appendChild(el("div", "bars"));
  for (const row of shown) {
    const value = row[valueIndex];
    const line = bars.appendChild(el("div", "bar-row"));
    const name = labelIndexes.map((i) => formatValue(row[i], columns[i])).join(" · ");
    const nameNode = line.appendChild(el("span", "bar-label", name));
    nameNode.title = name;
    const fill = line.appendChild(el("div", "bar-track")).appendChild(el("div", "bar-fill" + (value < 0 ? " neg" : "")));
    fill.style.width = `${(Math.abs(value) / max) * 100}%`;
    line.appendChild(el("span", "bar-value", formatValue(value, columns[valueIndex])));
  }
  if (rows.length > shown.length) {
    box.appendChild(el("p", "data-note", `Showing the first ${shown.length} of ${rows.length} rows. The table has all of them.`));
  }
  return { node: box, title: label(columns[valueIndex]) };
}

function renderData(item) {
  const { columns, rows } = item;
  const section = el("div", "data");
  const head = section.appendChild(el("div", "data-head"));
  const titleNode = head.appendChild(el("span", "data-title"));
  const table = buildTable(columns, rows);
  const bars = buildBars(columns, rows);
  titleNode.textContent = `${item.summary || "Result"} · ${rows.length.toLocaleString("en-US")} rows`;

  if (!bars) {
    section.appendChild(table);
    return section;
  }

  const tabs = head.appendChild(el("div", "tabs"));
  tabs.setAttribute("role", "tablist");
  const views = { Chart: bars.node, Table: table };
  const holder = section.appendChild(el("div"));
  for (const name of Object.keys(views)) {
    const button = tabs.appendChild(el("button", "", name));
    button.type = "button";
    button.setAttribute("role", "tab");
    button.addEventListener("click", () => {
      tabs.querySelectorAll("button").forEach((b) => b.setAttribute("aria-selected", String(b === button)));
      holder.replaceChildren(views[name]);
    });
  }
  tabs.firstChild.click();
  return section;
}

// ---------- sources and details ----------

function detailsBlock(title, count, children) {
  const block = el("details");
  const summary = block.appendChild(el("summary", "", title));
  if (count !== undefined) summary.appendChild(el("span", "count", `${count}`));
  const body = block.appendChild(el("div", "detail-body"));
  children.forEach((child) => body.appendChild(child));
  return block;
}

function renderSource(item) {
  const box = el("div", "source");
  const head = box.appendChild(el("div", "source-head"));
  head.appendChild(el("span", "source-doc", item.document || label(item.source || "Source")));
  const meta = [item.section, item.page !== undefined && item.page !== null ? `page ${item.page}` : ""].filter(Boolean);
  if (meta.length) head.appendChild(el("span", "source-meta", meta.join(" · ")));
  const text = String(item.excerpt || item.summary || "").trim();
  if (text) box.appendChild(el("blockquote", "", text));
  const also = (item.also_in || [])
    .filter((ref) => ref && ref.document)
    .map((ref) => ref.document + (ref.page !== undefined && ref.page !== null ? ` (page ${ref.page})` : ""));
  if (also.length) box.appendChild(el("p", "also", "Also in: " + also.join(", ")));
  return box;
}

function renderExtras(data, elapsed) {
  const extra = el("div", "extra");
  const evidence = (data.evidence || []).filter((item) => item && typeof item === "object");

  const sources = evidence.filter((item) => item.source !== "sql" && (item.excerpt || item.summary));
  if (sources.length) extra.appendChild(detailsBlock("Sources", sources.length, sources.map(renderSource)));

  const queries = evidence.filter((item) => item.source === "sql");
  const verification = data.verification || {};
  const checks = [];
  for (const query of queries) {
    const parts = [];
    if (query.summary) parts.push(query.summary);
    if (query.row_count !== undefined && query.row_count !== null) parts.push(`${query.row_count.toLocaleString("en-US")} rows`);
    if (query.columns && query.columns.length) parts.push("columns " + query.columns.map(label).join(", "));
    const line = el("p", "kv");
    line.innerHTML = "<span>Query:</span> " + escapeHtml(parts.join(" · "));
    checks.push(line);
  }
  const result = el("p", "kv");
  result.innerHTML = `<span>Verification:</span> ${verification.ok ? "passed" : "no verified answer"}` +
    (verification.attempts !== undefined ? ` after ${escapeHtml(verification.attempts)} attempt${verification.attempts === 1 ? "" : "s"}` : "");
  checks.push(result);
  if ((verification.reasons || []).length) checks.push(listOf(verification.reasons));
  const timings = Object.entries(data.latency || {}).map(([name, seconds]) => {
    const value = Number(seconds);
    return `${label(name)}: ${Number.isFinite(value) ? value.toFixed(3) + " s" : seconds}`;
  });
  timings.push(`Round trip: ${(elapsed / 1000).toFixed(2)} s`);
  checks.push(listOf(timings));
  extra.appendChild(detailsBlock("Checks and timing", undefined, checks));

  if ((data.errors || []).length) {
    extra.appendChild(detailsBlock("Warnings", data.errors.length, [listOf(data.errors)]));
  }
  return extra;
}

function listOf(items) {
  const list = el("ul", "plain-list");
  items.forEach((item) => list.appendChild(el("li", "", String(item))));
  return list;
}

// ---------- conversation ----------

function addTurn(question) {
  $("welcome")?.remove();
  const turn = $("turn-template").content.firstElementChild.cloneNode(true);
  turn.id = `turn-${++turnCount}`;
  turn.querySelector(".question-text").textContent = question;
  const body = turn.querySelector(".answer-body");
  body.innerHTML = '<div class="thinking"><span></span><span></span><span></span>Checking the data…</div>';
  thread.appendChild(turn);
  turn.scrollIntoView({ block: "start" });

  const item = el("li");
  const link = item.appendChild(el("button", "", question));
  link.type = "button";
  link.title = question;
  link.addEventListener("click", () => {
    turn.scrollIntoView({ block: "start" });
    $("sidebar").classList.remove("open");
  });
  $("history").appendChild(item);
  $("history-empty").hidden = true;
  return turn;
}

function showAnswer(turn, data, elapsed) {
  const chips = turn.querySelector(".chips");
  const ok = Boolean((data.verification || {}).ok);
  chips.appendChild(ok ? chip("Verified", "ok", "check") : chip("Not verified", "warn", "alert"));
  for (const tool of data.tools_used || []) chips.appendChild(chip(TOOL_NAMES[tool] || label(tool)));
  turn.querySelector(".answer-head").appendChild(chip(`${(elapsed / 1000).toFixed(1)} s`, "", "clock"));

  const body = turn.querySelector(".answer-body");
  body.replaceChildren(renderMarkdown(data.answer || "No answer was returned."));
  for (const item of data.evidence || []) {
    if (item && Array.isArray(item.columns) && Array.isArray(item.rows) && item.rows.length > 1) {
      body.appendChild(renderData(item));
    }
  }
  body.appendChild(renderExtras(data, elapsed));
}

function showError(turn, message) {
  turn.querySelector(".chips").appendChild(chip("Failed", "bad", "alert"));
  turn.querySelector(".answer-body").replaceChildren(el("p", "error-text", message));
}

function errorFor(status, retryAfter) {
  if (status === 429) return `You have asked too many questions in a short time. Try again in ${retryAfter || 60} seconds.`;
  if (status === 422) return "The request was rejected as invalid. Check the question and try again.";
  if (status === 500) return "The backend hit an internal error. The server log has the details.";
  return `The API returned HTTP ${status}.`;
}

async function ask(question) {
  if (busy) return;
  busy = true;
  send.disabled = true;
  const turn = addTurn(question);
  const started = performance.now();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    const response = await fetch(`${API}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: question }),
      signal: controller.signal,
    });
    if (response.status === 401) return toLogin();
    if (!response.ok) return showError(turn, errorFor(response.status, response.headers.get("Retry-After")));
    let data;
    try {
      data = await response.json();
    } catch {
      return showError(turn, "The backend returned a response that is not valid JSON.");
    }
    showAnswer(turn, data, performance.now() - started);
  } catch (error) {
    showError(turn, error.name === "AbortError"
      ? "The request timed out after 60 seconds. Try again, or check the backend."
      : "Could not reach the API. Check that the server is running.");
  } finally {
    clearTimeout(timer);
    busy = false;
    send.disabled = !input.value.trim();
    turn.scrollIntoView({ block: "start" });
  }
}

// ---------- account and status ----------

function toLogin() {
  location.replace("/login.html");
}

async function loadAccount() {
  const response = await fetch(`${API}/me`).catch(() => null);
  if (!response) return;
  if (response.status === 401) return toLogin();
  if (!response.ok) return;
  const user = await response.json();
  $("account-name").textContent = user.username;
  $("account-role").textContent = label(user.role);
  $("account").hidden = false;
  if (user.role === "admin") showModel();
}

async function showModel() {
  const config = await fetch(`${API}/config`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (config) {
    $("status-sub").textContent = config.provider === "groq"
      ? `Model: ${config.groq_model}`
      : "Rules only, no language model";
  }
}

async function checkStatus() {
  const dot = $("status-dot");
  try {
    const health = await fetch(`${API}/health`);
    if (!health.ok) throw new Error();
    dot.className = "dot ok";
    $("status-line").textContent = "API connected";
  } catch {
    dot.className = "dot down";
    $("status-line").textContent = "API not reachable";
    $("status-sub").textContent = "Start it with uvicorn and reload.";
  }
}

// ---------- wiring ----------

function resize() {
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 200)}px`;
  send.disabled = busy || !input.value.trim();
}

function submit() {
  const question = input.value.trim();
  if (!question || busy) return;
  input.value = "";
  resize();
  ask(question);
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  submit();
});

input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    submit();
  }
});
input.addEventListener("input", resize);

$("new-chat").addEventListener("click", () => location.reload());

$("sign-out").addEventListener("click", async () => {
  const response = await fetch(`${API}/logout`, { method: "POST" }).catch(() => null);
  if (response?.ok) toLogin();
});

$("menu").addEventListener("click", () => {
  const open = $("sidebar").classList.toggle("open");
  $("menu").setAttribute("aria-expanded", String(open));
});

for (const [kind, text] of EXAMPLES) {
  const button = el("button", "example");
  button.type = "button";
  button.append(el("span", "example-kind", kind), el("span", "example-text", text));
  button.addEventListener("click", () => ask(text));
  $("examples").appendChild(button);
}

resize();
loadAccount();
checkStatus();
thread.addEventListener("click", () => $("sidebar").classList.remove("open"));
