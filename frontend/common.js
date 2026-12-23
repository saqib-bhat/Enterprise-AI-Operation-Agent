"use strict";

// Shared by the question page and the orders page.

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

function toLogin() {
  location.replace("/login.html");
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
  $("admin-link").hidden = user.role !== "admin";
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
