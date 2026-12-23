"use strict";

const STATUS = {
  pending: ["Waiting for approval", "warn", "clock"],
  approved: ["Approved, sending", "", "clock"],
  created: ["Ordered", "ok", "check"],
  rejected: ["Rejected", "bad", "alert"],
  cancelled: ["Cancelled", "bad", "alert"],
  failed: ["Sending failed", "bad", "alert"],
};

const EVENTS = {
  drafted: "drafted the order",
  edited: "changed the quantities",
  approved: "approved the order",
  rejected: "rejected the order",
  sent: "sent the order to the vendor",
  attempt_failed: "got no confirmation",
  created: "received the order number",
  cancelled: "cancelled the order",
  failed: "stopped trying",
  retried: "asked to send it again",
};

let user = null;
let filter = "pending";
let refresh = 0;

const money = (value) => value.toLocaleString("en-US", { style: "currency", currency: "USD" });
const when = (value) => new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
const person = (name) => ({ "system:schedule": "The stock check", "system:worker": "The system" })[name] || name;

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

// ---------- one order ----------

function linesTable(order, inputs) {
  const editable = order.status === "pending" && order.requested_by === user.username && user.role !== "approver";
  const columns = ["Product", "On hand", "On order", "Reorder point", "Maximum", "Sold in 90 days",
    "Quantity", "Unit price", "Cost", "Stock after"];
  const wrap = buildTable(columns, order.lines.map((line) => [line.product_name, line.on_hand, line.on_order,
    line.reorder_point, line.max_stock, line.units_sold_90_days, line.quantity, line.unit_price, line.cost,
    line.expected_stock]));
  if (editable) {
    order.lines.forEach((line, i) => {
      const input = el("input", "quantity");
      input.type = "number";
      input.min = 0;
      input.max = line.max_stock - line.on_hand - line.on_order;
      input.value = line.quantity;
      input.setAttribute("aria-label", `Quantity of ${line.product_name}`);
      wrap.querySelectorAll("tbody tr")[i].children[6].replaceChildren(input);
      inputs.set(line.product_id, input);
    });
  }
  return wrap;
}

function quotesBlock(order) {
  const tables = order.lines.map((line) => {
    const box = el("div", "quotes");
    box.appendChild(el("p", "quotes-title", line.product_name));
    box.appendChild(buildTable(["Vendor", "Unit price", "Rating", "Payment terms", "Result"], line.quotes.map((quote) => [
      quote.vendor_name, quote.unit_price, quote.rating, quote.payment_terms,
      quote.vendor_id === order.vendor.id ? "Chosen" : quote.eligible ? "Can be used" : "Rated below 3.5",
    ])));
    return box;
  });
  tables.unshift(el("p", "kv", "Of the vendors within 5% of the lowest usable price, the best rated one is chosen."));
  return detailsBlock("Vendor quotes", undefined, tables);
}

function rulesBlock(order) {
  const applying = order.rules.filter((rule) => rule.applies);
  const block = detailsBlock("Policy rules", applying.length, applying.map((rule) => {
    const box = el("div", "source");
    const head = box.appendChild(el("div", "source-head"));
    head.append(el("span", "source-doc", rule.rule), chip(rule.met ? "Met" : "Not met", rule.met ? "ok" : "bad"));
    if (rule.quote) {
      box.appendChild(el("blockquote", "", rule.quote));
      box.appendChild(el("p", "also", `${rule.document} · ${rule.section} · page ${rule.page}`));
    }
    return box;
  }));
  block.open = applying.some((rule) => !rule.met);
  return block;
}

function historyBlock(order) {
  const block = detailsBlock("History", undefined, [el("p", "kv", "Loading…")]);
  block.addEventListener("toggle", async () => {
    if (!block.open) return;
    const full = await call(`/orders/${order.id}`);
    if (!full) return;
    block.querySelector(".detail-body").replaceChildren(listOf(full.events.map((entry) => {
      const extra = entry.detail.reason || entry.detail.error || entry.detail.order_number ||
        Object.entries(entry.detail.changes || {}).map(([id, [from, to]]) => `${id} from ${from} to ${to}`).join(", ");
      return `${when(entry.at)}: ${person(entry.actor)} ${EVENTS[entry.event] || entry.event}${extra ? ` (${extra})` : ""}`;
    })));
  });
  return block;
}

function actions(order, inputs) {
  const box = el("div", "order-actions");
  const canDecide = user.role !== "requester" && order.requested_by !== user.username;
  if (inputs.size) {
    box.appendChild(button("Save quantities", "secondary", async () => {
      const fields = [...inputs.values()];
      if (!fields.every((field) => field.reportValidity() && field.value !== "")) return;
      const quantities = Object.fromEntries([...inputs].map(([id, field]) => [id, Number(field.value)]));
      if (await call(`/orders/${order.id}`, "PATCH", { version: order.version, quantities })) {
        await load(order.id);
        say(`Order ${order.id} is saved.`);
      }
    }));
    box.appendChild(el("p", "kv", "Set a quantity to 0 to remove that line."));
  }
  if (order.status === "pending" && canDecide) {
    const reason = el("textarea", "reason");
    reason.id = `reason-${order.id}`;
    reason.rows = 2;
    reason.maxLength = 2000;
    const name = el("label", "", "Reason for your decision");
    name.htmlFor = reason.id;
    const decide = async (decision) => {
      if (!reason.value.trim()) {
        say(`Give a reason for order ${order.id} first.`, true);
        return reason.focus();
      }
      const body = { version: order.version, decision, reason: reason.value };
      if (await call(`/orders/${order.id}/decision`, "POST", body)) {
        await load(order.id);
        say(decision === "approved" ? `Order ${order.id} is approved and will be sent now.` : `Order ${order.id} is rejected.`);
      }
    };
    const approve = button("Approve", "primary", () => decide("approved"));
    approve.disabled = order.rules.some((rule) => !rule.met);
    const row = el("div", "button-row");
    row.append(approve, button("Reject", "secondary", () => decide("rejected")));
    if (approve.disabled) row.appendChild(el("span", "kv", "A policy rule is not met, so this order cannot be approved."));
    box.append(name, reason, row);
  } else if (order.status === "pending" && order.requested_by === user.username) {
    box.appendChild(el("p", "kv", "Someone else has to approve this order."));
  }
  if (order.status === "failed" && user.role !== "requester") {
    box.appendChild(button("Send again", "primary", async () => {
      if (await call(`/orders/${order.id}/retry`, "POST")) await load(order.id);
    }));
  }
  return box;
}

function renderOrder(order, open) {
  const card = el("details", "order answer");
  card.id = `order-${order.id}`;
  card.dataset.state = `${order.status} ${order.version} ${order.note}`;
  card.open = open;
  const head = card.appendChild(el("summary"));
  const title = head.appendChild(el("span", "order-title"));
  title.append(el("strong", "", `Order ${order.id}`), ` ${order.warehouse} · ${order.vendor.name}`);
  head.append(chip(...STATUS[order.status]), el("span", "order-total", money(order.total)));

  const facts = [`Requested by ${person(order.requested_by)}, ${when(order.created_at)}`,
    `Payment terms: ${order.vendor.payment_terms}`];
  if (order.decided_by) {
    facts.push(`${order.status === "rejected" ? "Rejected" : "Approved"} by ${order.decided_by}, ${when(order.decided_at)}: ${order.decision_reason}`);
  }
  if (order.order_number) facts.push(`Order number ${order.order_number}`);
  if (order.note) facts.push(`${order.note}.`);
  const inputs = new Map();
  const body = card.appendChild(el("div", "order-body"));
  body.append(listOf(facts), linesTable(order, inputs), quotesBlock(order), rulesBlock(order), historyBlock(order),
    actions(order, inputs));
  return card;
}

// ---------- the page ----------

async function load(keepOpen) {
  clearTimeout(refresh);
  const reply = await call(`/orders${filter ? `?status=${filter}` : ""}`);
  if (!reply) return;
  const orders = reply.items;
  // An order that was just decided leaves the waiting list. Keep it in view with its new status.
  if (keepOpen && !orders.some((order) => order.id === keepOpen)) {
    const decided = await call(`/orders/${keepOpen}`);
    if (decided) orders.unshift(decided);
  }
  const openCards = new Set([...document.querySelectorAll(".order[open]")].map((card) => card.id));
  if (keepOpen) openCards.add(`order-${keepOpen}`);
  $("orders").replaceChildren(...orders.map((order) => renderOrder(order, openCards.has(`order-${order.id}`))));
  if (!orders.length) {
    $("orders").appendChild(el("p", "orders-empty", filter ? "No orders are waiting for approval." : "There are no orders yet."));
  }
  if (orders.some((order) => order.status === "approved")) watchSending();
}

// Update only the orders that are being sent, so that a reason someone is typing is not lost.
function watchSending() {
  clearTimeout(refresh);
  refresh = setTimeout(async () => {
    let sending = false;
    for (const card of document.querySelectorAll('.order[data-state^="approved"]')) {
      const order = await call(`/orders/${card.id.slice("order-".length)}`);
      if (!order) return;
      const next = renderOrder(order, card.open);
      if (next.dataset.state !== card.dataset.state) card.replaceWith(next);
      if (order.status === "created") say(`Order ${order.id} was created as ${order.order_number}.`);
      sending = sending || order.status === "approved";
    }
    if (sending) watchSending();
  }, 2000);
}

$("filter").addEventListener("click", (event) => {
  if (!event.target.dataset || event.target.dataset.status === undefined) return;
  filter = event.target.dataset.status;
  $("filter").querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === event.target)));
  say("");
  load();
});

$("draft-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const reply = await call("/orders/drafts", "POST", { warehouse: $("warehouse").value || null });
  if (!reply) return;
  await load(reply.orders[0]?.id);
  const skipped = reply.skipped.map((item) => ` ${item.product_name} in ${item.warehouse}: ${item.reason}.`).join("");
  const count = reply.orders.length;
  say((count ? `Drafted ${count} order${count === 1 ? "" : "s"}.` : "Nothing needs an order. Low stock is already on order.") + skipped);
});

loadAccount().then(async (found) => {
  if (!found) return;
  user = found;
  if (user.role === "viewer") return say("Your role cannot see purchase orders.", true);
  $("draft-form").hidden = user.role === "approver";
  const linked = Number(location.hash.slice(1)) || undefined;
  await load(linked);
  if (linked) $(`order-${linked}`)?.scrollIntoView();
});
