"use strict";

const ROLES = {
  viewer: "asks questions",
  requester: "also drafts orders",
  approver: "asks questions, decides orders",
  admin: "everything",
};

let me = null;

function fillRoles(select, chosen) {
  for (const [role, what] of Object.entries(ROLES)) {
    select.appendChild(new Option(`${label(role)}: ${what}`, role, role === chosen, role === chosen));
  }
  return select;
}

const kindFor = (role) => (role === "admin" ? "password" : "PIN");

// An admin has a password. Everyone else has a PIN of 4 digits. The server checks the same rules.
function setRules(input, role) {
  const admin = role === "admin";
  input.minLength = 0;
  input.maxLength = admin ? 200 : 4;
  input.minLength = admin ? 12 : 4;
  input.inputMode = admin ? "text" : "numeric";
  if (admin) input.removeAttribute("pattern");
  else input.pattern = "[0-9]{4}";
  input.title = admin ? "At least 12 characters" : "4 digits";
  input.autocomplete = "off";
  input.autocapitalize = "none";
  input.spellcheck = false;
}

// Without letters and digits that look alike, because people copy this by hand.
function suggest(role) {
  const [signs, length] = role === "admin" ? ["abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789", 16] : ["0123456789", 4];
  let text = "";
  while (text.length < length) {
    const [value] = crypto.getRandomValues(new Uint8Array(1));
    if (value < 256 - (256 % signs.length)) text += signs[value % signs.length];
  }
  const easy = /^(.)\1+$/.test(text) || "0123456789 9876543210".includes(text);
  return easy ? suggest(role) : text;
}

async function change(name, values, done) {
  const reply = await call(`/admin/users/${encodeURIComponent(name)}`, "PATCH", values);
  if (!reply) return;
  // A new password also ends the admin's own session.
  if (name === me.username) return toLogin();
  await load();
  say(done);
}

function userCard(item) {
  const own = item.username === me.username;
  const card = el("details", "order answer");
  const head = card.appendChild(el("summary"));
  head.append(el("span", "order-title", item.username + (own ? " (you)" : "")), chip(label(item.role)),
    item.is_active ? chip("Active", "ok", "check") : chip("Blocked", "bad", "alert"));
  const body = card.appendChild(el("div", "order-body"));
  body.appendChild(el("p", "kv", `Added ${when(item.created_at)}. A change signs this user out.`));

  const form = body.appendChild(el("form", "button-row"));
  const roles = fillRoles(el("select"), item.role);
  roles.setAttribute("aria-label", `Role of ${item.username}`);
  if (!own) form.appendChild(roles);
  const password = form.appendChild(el("input"));
  password.setAttribute("aria-label", `New password or PIN of ${item.username}`);
  const update = () => {
    setRules(password, roles.value);
    password.value = "";
    password.placeholder = `New ${kindFor(roles.value)}`;
    // Someone with a PIN needs a password to become an admin.
    password.required = own || (roles.value === "admin" && item.role !== "admin");
  };
  roles.addEventListener("change", update);
  update();
  form.append(button("Suggest one", "secondary", () => { password.value = suggest(roles.value); }), el("button", "secondary", "Save"));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const values = {}, done = [];
    if (roles.value !== item.role) {
      values.role = roles.value;
      done.push(`${item.username} is now ${roles.value}.`);
    }
    if (password.value) {
      values.password = password.value;
      done.push(`The new ${kindFor(roles.value)} of ${item.username} is ${password.value}. It is not shown again.`);
    }
    if (!done.length) return say(`Choose another role or enter a new ${kindFor(roles.value)} first.`, true);
    change(item.username, values, done.join(" "));
  });

  if (!own) {
    const row = body.appendChild(el("div", "button-row"));
    row.appendChild(item.is_active
      ? button("Block this user", "secondary", () => change(item.username, { is_active: false }, `${item.username} is blocked.`))
      : button("Unblock this user", "secondary", () => change(item.username, { is_active: true }, `${item.username} can sign in again.`)));
  }
  return card;
}

async function load() {
  const reply = await call("/admin/users");
  if (reply) $("users").replaceChildren(...reply.items.map(userCard));
}

function showRules() {
  setRules($("password"), $("role").value);
  $("password").value = "";
  $("password-label").textContent = $("role").value === "admin" ? "Password, at least 12 characters" : "PIN, 4 digits";
}

$("role").addEventListener("change", showRules);
$("suggest").addEventListener("click", () => { $("password").value = suggest($("role").value); });

$("new-user").addEventListener("submit", async (event) => {
  event.preventDefault();
  const user = { username: $("username").value.trim().toLowerCase(), role: $("role").value, password: $("password").value };
  if (user.username.startsWith("demo-")) return say("Names that start with demo- are for the demo accounts.", true);
  if (!(await call("/admin/users", "POST", user))) return;
  $("new-user").reset();
  showRules();
  await load();
  say(`Added ${user.username} with the ${kindFor(user.role)} ${user.password}. Give them both. The ${kindFor(user.role)} is not shown again.`);
});

loadAccount().then((found) => {
  if (!found) return;
  me = found;
  if (me.role !== "admin") return say("Only an admin can see this page.", true);
  fillRoles($("role"), "viewer");
  showRules();
  $("new-user").hidden = false;
  load();
});
