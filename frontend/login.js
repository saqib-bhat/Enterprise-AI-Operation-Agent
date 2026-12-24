"use strict";

const DEMO_TEXT = {
  viewer: "Asks questions",
  requester: "Can propose orders",
  approver: "Can approve orders",
};

const $ = (id) => document.getElementById(id);

async function signIn(path, body) {
  const buttons = document.querySelectorAll("button");
  buttons.forEach((button) => { button.disabled = true; });
  $("login-error").textContent = "";
  try {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (response.ok) {
      // A browser drops a secure cookie that arrives over plain http, so check that it was kept.
      if ((await fetch("/me")).ok) return location.replace("/");
      $("login-error").textContent = "The browser did not keep the sign-in. Open the site over https, or set COOKIE_SECURE=false for local use.";
    } else {
      const reply = await response.json().catch(() => ({}));
      $("login-error").textContent = typeof reply.detail === "string" ? reply.detail : "The username or password is wrong";
    }
  } catch {
    $("login-error").textContent = "Could not reach the server. Check that it is running.";
  }
  buttons.forEach((button) => { button.disabled = false; });
}

$("login-form").addEventListener("submit", (event) => {
  event.preventDefault();
  signIn("/login", { username: $("username").value.trim(), password: $("password").value });
});

fetch("/login").then((response) => response.json()).then(({ demo_roles: roles, without_password: mode }) => {
  $("password").required = mode === "off";
  $("password").hidden = $("password-label").hidden = mode === "everyone";
  if (mode === "users") $("password-label").textContent = "Password (admins only)";
  for (const role of roles) {
    const button = document.createElement("button");
    button.type = "button";
    const name = document.createElement("strong");
    name.textContent = role[0].toUpperCase() + role.slice(1);
    button.append(name, DEMO_TEXT[role]);
    button.addEventListener("click", () => signIn("/login/demo", { role }));
    $("demo-roles").appendChild(button);
  }
  $("demo").hidden = roles.length === 0;
}).catch(() => {});
