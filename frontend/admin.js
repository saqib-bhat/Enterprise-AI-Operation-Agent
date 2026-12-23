"use strict";

// The order is also the order of the stack, from the bottom up.
const OUTCOMES = [["ok", "Answered"], ["refused", "Refused"], ["errors", "Failed"]];
const REASONS = {
  unclear_wording: "The wording was not understood",
  not_in_the_data: "The data does not record it",
  not_in_the_documents: "The documents do not answer it",
  forecast: "Asked for a forecast",
  reading_not_confirmed: "The second check did not confirm the reading",
  failed_verification: "The answer did not pass verification",
  unknown_warehouse: "Unknown warehouse",
};
const STEPS = {
  understand: "Understand the question", model: "Language model", sql: "Database query", rag: "Policy search",
  calculator: "Calculator", data_analysis: "Trend analysis", evidence: "Collect evidence", verify: "Verify",
  write_answer: "Write the answer", stock: "Stock and orders",
};

let hours = 24;

const count = (value) => value.toLocaleString("en-US");
const time = (ms) => (ms === null || ms === undefined ? "—" : ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`);
const share = (part, whole) => (whole ? `${((part / whole) * 100).toFixed(1)}%` : "—");
const when = (value) => new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
const stepName = (name) => STEPS[name] || (name ? label(name) : "Outside a step");

function say(text, bad = false) {
  $("message").textContent = text;
  $("message").classList.toggle("error-text", bad);
}

async function get(path) {
  const response = await fetch(path).catch(() => null);
  if (response?.status === 401) return toLogin();
  if (response?.ok) return response.json();
  say(response ? `The server answered with status ${response.status}.` : "Could not reach the server.", true);
  return null;
}

function panel(title, note, ...children) {
  const box = el("section", "answer panel");
  box.appendChild(el("h2", "", title));
  if (note) box.appendChild(el("p", "kv", note));
  box.append(...children);
  return box;
}

function tableOrNote(columns, rows, empty) {
  return rows.length ? buildTable(columns, rows) : el("p", "orders-empty", empty);
}

function tile(name, value, note) {
  const box = el("div", "answer tile");
  box.append(el("div", "tile-name", name), el("div", "tile-value", value), el("div", "kv", note));
  return box;
}

// ---------- charts ----------

function svg(tag, attributes) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
}

// A round number at or above the highest value, so that the axis has clean labels.
function ceiling(value) {
  const size = 10 ** Math.floor(Math.log10(Math.max(value, 1)));
  return [1, 2, 4, 5, 10].map((step) => step * size).find((top) => top >= value);
}

// Every period of the range, also the ones without questions, so that gaps in time stay visible.
function periods(data) {
  const size = data.bucket_minutes * 60000;
  const known = new Map(data.timeline.map((point) => [Date.parse(point.start), point]));
  const last = Math.floor(Date.now() / size) * size;
  const list = [];
  for (let start = last - (Math.ceil((data.hours * 3600000) / size) - 1) * size; start <= last; start += size) {
    list.push({ ok: 0, refused: 0, errors: 0, median_ms: null, p95_ms: null, ...known.get(start), start });
  }
  return list;
}

function periodName(start, minutes) {
  const options = minutes < 1440 ? { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" } : { month: "short", day: "numeric" };
  return new Date(start).toLocaleString(undefined, options);
}

const WIDTH = 900, HEIGHT = 190, LEFT = 52, BOTTOM = 26, TOP = 10;

function chart(name, points, minutes, highest, format, draw, describe) {
  const wrap = el("div", "chart");
  const root = svg("svg", { viewBox: `0 0 ${WIDTH} ${HEIGHT}`, role: "img", "aria-label": `${name}. The table below has the figures.` });
  const top = ceiling(highest);
  const slot = (WIDTH - LEFT) / points.length;
  const x = (i) => LEFT + slot * (i + 0.5);
  const y = (value) => HEIGHT - BOTTOM - (value / top) * (HEIGHT - BOTTOM - TOP);
  for (const value of top < 2 ? [0, top] : [0, top / 2, top]) {
    root.appendChild(svg("line", { x1: LEFT, x2: WIDTH, y1: y(value), y2: y(value), class: "grid" }));
    root.appendChild(svg("text", { x: LEFT - 8, y: y(value) + 4, class: "axis end" })).textContent = format(value);
  }
  const every = Math.ceil(points.length / 6);
  points.forEach((point, i) => {
    if (i % every) return;
    root.appendChild(svg("text", { x: x(i), y: HEIGHT - 6, class: "axis middle" })).textContent = periodName(point.start, minutes);
  });
  draw(root, x, y, slot);

  const tip = el("div", "chart-tip");
  tip.hidden = true;
  const guide = root.appendChild(svg("line", { y1: TOP, y2: HEIGHT - BOTTOM, class: "guide", visibility: "hidden" }));
  points.forEach((point, i) => {
    const area = root.appendChild(svg("rect", { x: x(i) - slot / 2, y: 0, width: slot, height: HEIGHT - BOTTOM, fill: "transparent" }));
    area.addEventListener("pointerenter", () => {
      tip.replaceChildren(el("div", "kv", periodName(point.start, minutes)), ...describe(point).map(([kind, text, value]) => {
        const row = el("div", "tip-row");
        row.append(el("span", `key ${kind}`), el("strong", "", value), text);
        return row;
      }));
      tip.hidden = false;
      tip.style.left = `${(x(i) / WIDTH) * 100}%`;
      tip.classList.toggle("left", i > points.length / 2);
      guide.setAttribute("x1", x(i));
      guide.setAttribute("x2", x(i));
      guide.setAttribute("visibility", "visible");
    });
  });
  root.addEventListener("pointerleave", () => {
    tip.hidden = true;
    guide.setAttribute("visibility", "hidden");
  });
  wrap.append(root, tip);
  return wrap;
}

function legend(items) {
  const box = el("div", "legend");
  for (const [kind, text] of items) {
    const item = box.appendChild(el("span"));
    item.append(el("span", `key ${kind}`), text);
  }
  return box;
}

function countChart(points, minutes) {
  const highest = Math.max(...points.map((p) => p.ok + p.refused + p.errors));
  return chart("Questions over time by result", points, minutes, highest, count, (root, x, y, slot) => {
    const width = Math.min(24, slot - 2);
    points.forEach((point, i) => {
      let base = 0;
      const parts = OUTCOMES.filter(([key]) => point[key]);
      parts.forEach(([key], n) => {
        const from = y(base) - (base ? 2 : 0);
        base += point[key];
        const height = Math.max(from - y(base), 1);
        const round = n === parts.length - 1 ? Math.min(4, height, width / 2) : 0;
        const left = x(i) - width / 2;
        root.appendChild(svg("path", { class: `mark ${key}`, d: `M${left} ${from}v${round - height}q0 ${-round} ${round} ${-round}`
          + `h${width - 2 * round}q${round} 0 ${round} ${round}v${height - round}z` }));
      });
    });
  }, (point) => OUTCOMES.map(([key, text]) => [key, text, count(point[key])]));
}

function timeChart(points, minutes) {
  const highest = Math.max(...points.map((p) => p.p95_ms || 0));
  return chart("Response time over time", points, minutes, highest, time, (root, x, y) => {
    for (const key of ["p95_ms", "median_ms"]) {
      let path = "";
      points.forEach((point, i) => {
        if (point[key] === null) return;
        // The line breaks where nobody asked anything.
        path += `${i && points[i - 1][key] !== null ? "L" : "M"}${x(i)} ${y(point[key])}`;
        const alone = (i === 0 || points[i - 1][key] === null) && (i === points.length - 1 || points[i + 1][key] === null);
        if (alone) root.appendChild(svg("circle", { cx: x(i), cy: y(point[key]), r: 4, class: `dot-mark ${key}` }));
      });
      root.appendChild(svg("path", { d: path || "M0 0", class: `line ${key}` }));
    }
  }, (point) => [["p95_ms", "95th percentile", time(point.p95_ms)], ["median_ms", "Median", time(point.median_ms)]]);
}

// ---------- requests ----------

function requestCard(item) {
  const card = el("details", "order answer");
  const head = card.appendChild(el("summary"));
  const cause = item.error_type || REASONS[item.reason] || `Status ${item.status}`;
  head.append(el("span", "order-title", `${when(item.at)} · ${item.method} ${item.route} · ${cause}`),
    item.outcome === "error" ? chip("Failed", "bad", "alert")
      : item.outcome === "ok" ? chip("Answered", "ok", "check")
        : chip(item.outcome === "refused" ? "Refused" : "Not accepted", "warn", "alert"));
  const facts = [`Status ${item.status} after ${time(item.duration_ms)}, asked as ${item.role || "a visitor who is not signed in"}`];
  if (item.reason) facts.push(`Reason: ${REASONS[item.reason] || label(item.reason)}`);
  if (item.error_type) facts.push(`Error: ${item.error_type}`, `Step: ${stepName(item.error_step)}`);
  if (item.error_at) facts.push(`Code: ${item.error_at}`);
  if (item.model_calls) {
    facts.push(`Model: ${item.model_calls} calls, ${count(item.input_tokens)} tokens in, ${count(item.output_tokens)} out, about $${item.cost_usd.toFixed(6)}`);
  }
  facts.push(`Reference: ${item.request_id}`);
  const body = card.appendChild(el("div", "order-body"));
  body.appendChild(listOf(facts));
  const steps = Object.entries(item.steps);
  if (steps.length) body.appendChild(buildTable(["Step", "Time"], steps.map(([name, ms]) => [stepName(name), time(ms)])));
  return card;
}

// ---------- the page ----------

function render(data, failed) {
  const q = data.questions;
  const answered = q.ok + q.refused + q.errors;
  const tiles = el("div", "tiles");
  tiles.append(
    tile("Questions", count(q.requests), q.rejected ? `${count(q.rejected)} not accepted, for example over the limit` : "All were accepted"),
    tile("Median time", time(q.median_ms), "Half of the questions were faster"),
    tile("95th percentile", time(q.p95_ms), "19 of 20 questions were faster"),
    tile("Failed", share(q.errors, answered), `${count(q.errors)} of ${count(answered)}`),
    tile("Refused", share(q.refused, answered), `${count(q.refused)} of ${count(answered)}`),
    tile("Model cost", `$${q.cost_usd.toFixed(4)}`, q.model_calls || data.model ? `Estimate for ${count(q.model_calls)} calls, ${count(q.input_tokens + q.output_tokens)} tokens` : "No language model is in use"),
  );
  const points = periods(data);
  const nodes = [tiles];
  if (q.requests) {
    const rows = points.filter((p) => p.requests).map((p) => [periodName(p.start, data.bucket_minutes), p.ok, p.refused, p.errors, time(p.median_ms), time(p.p95_ms)]);
    nodes.push(
      panel("Questions by result", "", legend(OUTCOMES), countChart(points, data.bucket_minutes)),
      panel("Response time", "", legend([["line p95_ms", "95th percentile"], ["line median_ms", "Median"]]), timeChart(points, data.bucket_minutes),
        detailsBlock("Show both charts as a table", undefined, [buildTable(["From", "Answered", "Refused", "Failed", "Median", "95th percentile"], rows)])));
  }
  nodes.push(
    panel("What failed", "Counts every page and route. A model error alone leads to a refusal, not to a failed answer.",
      tableOrNote(["Error", "Step", "Route", "Code", "Times", "Last"],
        data.errors.map((e) => [e.error_type, stepName(e.error_step), e.route, e.error_at || "—", e.requests, when(e.last_at)]),
        "Nothing failed in this time.")),
  );
  if (failed.length) nodes.push(panel("Latest failed requests", "Open one to see its steps.", ...failed.map(requestCard)));
  const pair = el("div", "panel-pair");
  pair.append(
    panel("Time per step", "The language model is part of understanding the question.",
      tableOrNote(["Step", "Used", "Median", "95th percentile"], data.steps.map((s) => [stepName(s.step), s.requests, time(s.median_ms), time(s.p95_ms)]), "No questions in this time.")),
    panel("Why questions were refused", "",
      tableOrNote(["Reason", "Times"], data.refusals.map((r) => [REASONS[r.reason] || label(r.reason || "other"), r.requests]), "No refusals in this time.")));
  nodes.push(pair, panel("All routes", "",
    tableOrNote(["Route", "Requests", "Not accepted", "Failed", "Median", "95th percentile"],
      data.routes.map((r) => [`${r.method} ${r.route}`, r.requests, r.rejected, r.errors, time(r.median_ms), time(r.p95_ms)]), "No requests in this time.")));
  $("dashboard").replaceChildren(...nodes);
}

async function load() {
  $("dashboard").classList.add("loading");
  const [data, failed] = await Promise.all([get(`/admin/metrics?hours=${hours}`), get(`/admin/requests?hours=${hours}&outcome=error&limit=8`)]);
  $("dashboard").classList.remove("loading");
  if (data && failed) render(data, failed.items);
}

$("range").addEventListener("click", (event) => {
  if (!event.target.dataset.hours) return;
  hours = Number(event.target.dataset.hours);
  $("range").querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === event.target)));
  say("");
  load();
});

$("find-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const id = $("request-id").value.trim();
  $("found").replaceChildren();
  say("");
  if (!id) return;
  if (!/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id)) return say("That is not a reference. It looks like 3f2b8c1e-….", true);
  const reply = await get(`/admin/requests?request_id=${id}`);
  if (!reply) return;
  if (!reply.items.length) return say("No request has this reference. Requests are kept for 30 days.", true);
  $("found").replaceChildren(...reply.items.map((item) => {
    const card = requestCard(item);
    card.open = true;
    return card;
  }));
});

loadAccount().then((user) => {
  if (!user) return;
  if (user.role !== "admin") return say("Only an admin can see this page.", true);
  load();
});
