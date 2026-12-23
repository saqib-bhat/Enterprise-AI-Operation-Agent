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

// Without letters and digits that look alike, because people copy this by hand.
function newPassword() {
  const letters = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  let text = "";
  while (text.length < 16) {
    const [value] = crypto.getRandomValues(new Uint8Array(1));
    if (value < 256 - (256 % letters.length)) text += letters[value % letters.length];
  }
  return text;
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

  if (!own) {
    const roles = fillRoles(el("select"), item.role);
    roles.setAttribute("aria-label", `Role of ${item.username}`);
    const row = body.appendChild(el("div", "button-row"));
    row.append(roles, button("Save role", "secondary", () =>
      change(item.username, { role: roles.value }, `${item.username} is now ${roles.value}.`)));
  }

  const form = body.appendChild(el("form", "button-row"));
  const password = form.appendChild(el("input"));
  password.required = true;
  password.minLength = 12;
  password.maxLength = 200;
  password.autocomplete = "off";
  password.placeholder = "New password";
  password.setAttribute("aria-label", `New password of ${item.username}`);
  const save = el("button", "secondary", "Set password");
  form.append(button("Suggest one", "secondary", () => { password.value = newPassword(); }), save);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    change(item.username, { password: password.value }, `${item.username} has a new password: ${password.value}. It is not shown again.`);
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

$("suggest").addEventListener("click", () => { $("password").value = newPassword(); });

$("new-user").addEventListener("submit", async (event) => {
  event.preventDefault();
  const user = { username: $("username").value.trim().toLowerCase(), role: $("role").value, password: $("password").value };
  if (user.username.startsWith("demo-")) return say("Names that start with demo- are for the demo accounts.", true);
  if (!(await call("/admin/users", "POST", user))) return;
  $("new-user").reset();
  await load();
  say(`Added ${user.username} with the password ${user.password}. Give them both. The password is not shown again.`);
});

loadAccount().then((found) => {
  if (!found) return;
  me = found;
  if (me.role !== "admin") return say("Only an admin can see this page.", true);
  fillRoles($("role"), "viewer");
  $("new-user").hidden = false;
  load();
});
