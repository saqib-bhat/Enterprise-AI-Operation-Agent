"use strict";

// Shared by every page except the login page.

const MONEY_WORDS = ["cost", "revenue", "price", "amount", "sales", "profit", "expense"];

const $ = (id) => document.getElementById(id);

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

const isMoney = (column) => MONEY_WORDS.some((word) => String(column).toLowerCase().includes(word));

function formatValue(value, column = "") {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") {
    const money = isMoney(column);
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

// A column that stands on `from`, with its upper corners rounded.
function topRounded(className, left, from, width, height, rounded = true) {
  const round = rounded ? Math.min(4, height, width / 2) : 0;
  return svg("path", { class: className, d: `M${left} ${from}v${round - height}q0 ${-round} ${round} ${-round}`
    + `h${width - 2 * round}q${round} 0 ${round} ${round}v${height - round}z` });
}

const WIDTH = 900, HEIGHT = 190, LEFT = 52, BOTTOM = 26, TOP = 10;

// Each point needs a name. `describe` returns the lines of the box that appears over a point.
function chart(name, points, highest, format, draw, describe) {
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
    root.appendChild(svg("text", { x: x(i), y: HEIGHT - 6, class: "axis middle" })).textContent = point.name;
  });
  draw(root, x, y, slot);

  const tip = el("div", "chart-tip");
  tip.hidden = true;
  const guide = root.appendChild(svg("line", { y1: TOP, y2: HEIGHT - BOTTOM, class: "guide", visibility: "hidden" }));
  points.forEach((point, i) => {
    const area = root.appendChild(svg("rect", { x: x(i) - slot / 2, y: 0, width: slot, height: HEIGHT - BOTTOM, fill: "transparent" }));
    area.addEventListener("pointerenter", () => {
      tip.replaceChildren(el("div", "kv", point.name), ...describe(point).map(([kind, text, value]) => {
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

const when = (value) => new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

function button(text, className, action) {
  const node = el("button", className, text);
  node.type = "button";
  node.addEventListener("click", async () => {
    node.disabled = true;
    await action();
    node.disabled = false;
  });
  return node;
}

function toLogin() {
  location.replace("/login.html");
}

function say(text, bad = false) {
  $("message").textContent = text;
  $("message").classList.toggle("error-text", bad);
}

// Send a request and return the reply. A failure is shown and gives null.
async function call(path, method = "GET", body) {
  let response;
  try {
    response = await fetch(path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    say("Could not reach the server. Check that it is running.", true);
    return null;
  }
  if (response.status === 401) return toLogin();
  const reply = await response.json().catch(() => ({}));
  if (response.ok) return reply;
  say(typeof reply.detail === "string" ? `${reply.detail}.` : "The server did not accept this. Check the values.", true);
  return null;
}

// Show who is signed in and return the user. Without a session, go to the login page.
async function loadAccount() {
  const response = await fetch("/me").catch(() => null);
  if (response?.status === 401) toLogin();
  if (!response?.ok) return null;
  const user = await response.json();
  $("account-name").textContent = user.username;
  $("account-role").textContent = label(user.role);
  $("account").hidden = false;
  $("orders-link").hidden = user.role === "viewer";
  $("admin-link").hidden = $("users-link").hidden = user.role !== "admin";
  return user;
}

function detailsBlock(title, count, children) {
  const block = el("details");
  const summary = block.appendChild(el("summary", "", title));
  if (count !== undefined) summary.appendChild(el("span", "count", `${count}`));
  const body = block.appendChild(el("div", "detail-body"));
  children.forEach((child) => body.appendChild(child));
  return block;
}

function listOf(items) {
  const list = el("ul", "plain-list");
  items.forEach((item) => list.appendChild(el("li", "", String(item))));
  return list;
}

$("sign-out").addEventListener("click", async () => {
  const response = await fetch("/logout", { method: "POST" }).catch(() => null);
  if (response?.ok) toLogin();
});

$("menu").addEventListener("click", () => {
  const open = $("sidebar").classList.toggle("open");
  $("menu").setAttribute("aria-expanded", String(open));
});
