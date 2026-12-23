"use strict";

const TIMEOUT_MS = 60000;

const EXAMPLES = [
  ["Sales", "What was July revenue?"],
  ["Sales", "Show revenue by region"],
  ["Inventory", "Summarize recorded inventory levels."],
  ["Trend", "Show the trend analysis for sales revenue."],
  ["Policy", "What is the inventory reorder policy?"],
  ["Orders", "Reorder anything low in WH-B"],
];

const TOOL_NAMES = {
  sql: "Database",
  rag: "Policy documents",
  calculator: "Calculator",
  data_analysis: "Trend analysis",
  stock: "Stock levels",
  purchase_orders: "Purchase orders",
};

const thread = $("thread");
const form = $("composer");
const input = $("question");
const send = $("send");
let turnCount = 0;
let busy = false;
// What the last answer measured. The server needs it to understand "and for Europe?".
let context = null;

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
      const p = el("p", /^(Measured|Source): /.test(lines[0]) ? "note" : "");
      p.innerHTML = lines.map(inline).join("<br>");
      root.appendChild(p);
    }
  }
  return root;
}

// ---------- data view (chart and table) ----------

// Figures that explain the main one. They are shown beside it, never as part of a name.
const SIDE_FIGURES = {
  share_percent: (value) => `${value.toFixed(2)}% of total`,
  percent_change: (value) => `${value > 0 ? "+" : ""}${value.toFixed(2)}%`,
};
const TIME_COLUMNS = ["month", "quarter", "year"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// 2025-08 becomes "Aug 2025" and 2025-Q3 becomes "Q3 2025".
function groupName(value) {
  const month = /^(\d{4})-(\d\d)$/.exec(value);
  if (month) return `${MONTHS[month[2] - 1]} ${month[1]}`;
  const quarter = /^(\d{4})-(Q\d)$/.exec(value);
  return quarter ? `${quarter[2]} ${quarter[1]}` : formatValue(value);
}

const figure = (value, column) => (isMoney(column) ? "$" : "") + formatValue(value, column);

function short(value, column) {
  const text = value.toLocaleString("en-US", { notation: "compact", maximumFractionDigits: 1 });
  return isMoney(column) ? `$${text}` : text;
}

// One figure over time. The columns start at zero, so their heights can be compared.
function buildColumns(rows, value, column, side) {
  const highest = Math.max(...rows.map((row) => row[value]));
  const points = rows.map((row) => ({ name: groupName(row[0]), row }));
  return chart(`${label(column)} over time`, points, highest, (number) => short(number, column), (root, x, y, slot) => {
    const width = Math.min(24, slot - 2);
    points.forEach(({ row }, i) => {
      root.appendChild(topRounded("mark series", x(i) - width / 2, y(0), width, y(0) - y(row[value])));
    });
  }, ({ row }) => {
    const lines = [["series", label(column), figure(row[value], column)]];
    if (side >= 0 && row[side] !== null) lines.push(["none", "on the one before", SIDE_FIGURES.percent_change(row[side])]);
    return lines;
  });
}

function buildBars(columns, rows, value, names, side) {
  const max = Math.max(...rows.map((row) => Math.abs(row[value]))) || 1;
  const box = el("div");
  const bars = box.appendChild(el("div", "bars"));
  const shown = rows.slice(0, 15);
  for (const row of shown) {
    const line = bars.appendChild(el("div", "bar-row"));
    const name = names.map((i) => groupName(row[i])).join(", ");
    line.appendChild(el("span", "bar-label", name)).title = name;
    const fill = line.appendChild(el("div", "bar-track")).appendChild(el("div", "bar-fill" + (row[value] < 0 ? " neg" : "")));
    fill.style.width = `${(Math.abs(row[value]) / max) * 100}%`;
    const extra = side >= 0 && row[side] !== null ? ` (${SIDE_FIGURES[columns[side]](row[side])})` : "";
    line.appendChild(el("span", "bar-value", figure(row[value], columns[value]) + extra));
  }
  if (rows.length > shown.length) {
    box.appendChild(el("p", "data-note", `Showing ${shown.length} of ${rows.length}. The table has all of them.`));
  }
  return box;
}

// Choose the picture for a result, or none if a table says it better.
function buildChart(columns, rows) {
  const numeric = columns.map((_, i) => rows.every((row) => typeof row[i] === "number"));
  const side = columns.findIndex((name) => name in SIDE_FIGURES);
  const others = columns.map((_, i) => i).filter((i) => i !== side);
  const values = others.filter((i) => numeric[i]);
  // "Europe, 2025" next to "Europe, 2026" is easier to compare than all of 2025 first.
  const period = columns.indexOf("period");
  const names = [...others.filter((i) => !numeric[i] && i !== period), ...(period < 0 ? [] : [period])];
  if (values.length !== 1 || !names.length) return null;
  const [value] = values;
  const title = `${label(columns[value])} by ${names.map((i) => columns[i].replace(/_/g, " ")).join(" and ")}`;
  const overTime = names.length === 1 && TIME_COLUMNS.includes(columns[names[0]]);
  if (overTime && rows.length > 5 && rows.every((row) => row[value] >= 0)) {
    return { title, node: buildColumns(rows, value, columns[value], side) };
  }
  // Periods keep their order. Everything else is easier to compare from high to low.
  const list = overTime ? rows : [...rows].sort((a, b) => (period < 0 ? b[value] - a[value]
    : names.length > 1 ? String(a[names[0]]).localeCompare(String(b[names[0]])) : 0));
  return { title, node: buildBars(columns, list, value, names, side) };
}

function renderData(item) {
  const { columns, rows } = item;
  const section = el("div", "data");
  const head = section.appendChild(el("div", "data-head"));
  const titleNode = head.appendChild(el("span", "data-title"));
  const table = buildTable(columns, rows);
  const bars = item.view === "table" ? null : buildChart(columns, rows);
  titleNode.textContent = bars ? bars.title
    : `${item.summary || "Result"} · ${rows.length.toLocaleString("en-US")} row${rows.length === 1 ? "" : "s"}`;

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

  const sources = evidence.filter((item) => !item.columns && (item.excerpt || item.summary));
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
    if (item && Array.isArray(item.columns) && Array.isArray(item.rows) && item.rows.length > (item.view === "table" ? 0 : 1)) {
      body.appendChild(renderData(item));
    }
  }
  if ((data.order_ids || []).length) {
    const link = body.appendChild(el("a", "button-link", "Review the draft orders"));
    link.href = `/orders.html#${data.order_ids[0]}`;
  }
  body.appendChild(renderExtras(data, elapsed));
}

function showError(turn, message) {
  turn.querySelector(".chips").appendChild(chip("Failed", "bad", "alert"));
  turn.querySelector(".answer-body").replaceChildren(el("p", "error-text", message));
}

function errorFor(status, retryAfter, reference) {
  if (status === 429) return `You have asked too many questions in a short time. Try again in ${retryAfter || 60} seconds.`;
  if (status === 422) return "The request was rejected as invalid. Check the question and try again.";
  if (status === 500) return `Something went wrong on the server. Reference: ${reference}`;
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
    const response = await fetch("/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: question, context }),
      signal: controller.signal,
    });
    if (response.status === 401) return toLogin();
    if (!response.ok) return showError(turn, errorFor(response.status, response.headers.get("Retry-After"),
      response.headers.get("X-Request-ID")));
    let data;
    try {
      data = await response.json();
    } catch {
      return showError(turn, "The backend returned a response that is not valid JSON.");
    }
    showAnswer(turn, data, performance.now() - started);
    // A refused question keeps the context, so that it can be asked again in other words.
    if (data.verification?.ok) context = data.context || null;
    input.placeholder = context ? "Ask a follow-up, for example: and for Europe?" : "Ask a question, for example: What was July revenue?";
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

// ---------- status ----------

async function showModel() {
  const config = await fetch("/config").then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (config) {
    $("status-sub").textContent = config.provider === "groq"
      ? `Model: ${config.groq_model}`
      : "Rules only, no language model";
  }
}

async function checkStatus() {
  const dot = $("status-dot");
  try {
    const health = await fetch("/health");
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

for (const [kind, text] of EXAMPLES) {
  const button = el("button", "example");
  button.type = "button";
  button.append(el("span", "example-kind", kind), el("span", "example-text", text));
  button.addEventListener("click", () => ask(text));
  $("examples").appendChild(button);
}

resize();
loadAccount().then((user) => {
  if (user?.role === "admin") showModel();
});
checkStatus();
thread.addEventListener("click", () => $("sidebar").classList.remove("open"));
