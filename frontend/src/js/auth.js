import { api, setTokens, loadMe } from "./api.js";
import { h, field, toast, mount } from "./ui.js";

export function renderAuth(root, mode = "login", onDone) {
  const err = h("div", { class: "chip failed", style: "display:none" });
  const showErr = e => { err.textContent = e.message; err.style.display = "inline-block"; };
  const inp = (n, t = "text", extra = {}) => h("input", { name: n, type: t, required: true, autocomplete: extra.ac || "off", ...extra });
  let box;
  const switchTo = m => renderAuth(root, m, onDone);
  const link = (t, m) => h("a", { href: "#", onClick: e => { e.preventDefault(); switchTo(m); } }, t);

  if (mode === "login") {
    const email = inp("email", "email", { ac: "username" }), pw = inp("password", "password", { ac: "current-password" }), mfa = h("input", { name: "mfa", placeholder: "6-digit code (if MFA is on)", inputmode: "numeric" });
    box = h("form", { class: "box", onSubmit: async e => {
      e.preventDefault();
      try { const t = await api("/auth/login", { method: "POST", auth: false, body: { email: email.value, password: pw.value, mfa_code: mfa.value || null } }); setTokens(t); await loadMe(); onDone(); }
      catch (x) { showErr(x); }
    } }, h("h2", null, "Sign in"), field("Email", email), field("Password", pw), field("MFA code", mfa), err,
      h("button", { class: "btn primary", type: "submit" }, "Sign in"), h("div", { class: "small" }, link("Create an organization", "register"), " · ", link("Forgot password?", "forgot"), " · ", link("I have an invitation", "invite")));
  } else if (mode === "register") {
    const o = inp("org", "text", { placeholder: "Acme Realty Pvt Ltd" }), n = inp("name"), email = inp("email", "email"), pw = inp("password", "password", { ac: "new-password", minlength: 10 });
    box = h("form", { class: "box", onSubmit: async e => {
      e.preventDefault();
      try { const t = await api("/auth/register", { method: "POST", auth: false, body: { org_name: o.value, full_name: n.value, email: email.value, password: pw.value } }); setTokens(t); await loadMe(); toast("Organization created — 14-day trial started", "ok"); onDone(); }
      catch (x) { showErr(x); }
    } }, h("h2", null, "Create your organization"), field("Organization name", o), field("Your name", n), field("Work email", email),
      field("Password (min 10 chars, upper+lower+digit)", pw), err, h("button", { class: "btn primary", type: "submit" }, "Start free trial"), h("div", { class: "small" }, link("Back to sign in", "login")));
  } else if (mode === "forgot") {
    const email = inp("email", "email"), tok = h("input", { name: "token", placeholder: "reset token from email" }), pw = h("input", { name: "pw", type: "password", placeholder: "new password", autocomplete: "new-password" });
    box = h("form", { class: "box", onSubmit: async e => {
      e.preventDefault();
      try {
        if (!tok.value) { const r = await api("/auth/forgot-password", { method: "POST", auth: false, body: { email: email.value } }); toast(r.message, "ok"); if (r.dev_reset_token) tok.value = r.dev_reset_token; }
        else { await api("/auth/reset-password", { method: "POST", auth: false, body: { token: tok.value, new_password: pw.value } }); toast("Password changed. Sign in.", "ok"); switchTo("login"); }
      } catch (x) { showErr(x); }
    } }, h("h2", null, "Reset password"), field("Email", email), field("Reset token", tok), field("New password", pw), err, h("button", { class: "btn primary", type: "submit" }, "Continue"), h("div", { class: "small" }, link("Back to sign in", "login")));
  } else {
    const tok = inp("token"), n = h("input", { name: "name" }), pw = inp("password", "password", { ac: "new-password" });
    box = h("form", { class: "box", onSubmit: async e => {
      e.preventDefault();
      try { const t = await api("/auth/invitations/accept", { method: "POST", auth: false, body: { token: tok.value, password: pw.value, full_name: n.value } }); setTokens(t); await loadMe(); onDone(); }
      catch (x) { showErr(x); }
    } }, h("h2", null, "Accept invitation"), field("Invitation token", tok), field("Your name", n), field("Choose a password", pw), err, h("button", { class: "btn primary", type: "submit" }, "Join organization"), h("div", { class: "small" }, link("Back to sign in", "login")));
  }
  mount(root, h("div", { class: "auth" },
    h("div", { class: "hero" }, h("h1", null, "One trusted record for every property."),
      h("ul", null, h("li", null, "Reconcile CRM, property-manager, lease and API data without silent overwrites"), h("li", null, "Every value traced to a source, a page and a person"), h("li", null, "Ask questions — answers cite evidence or say they can’t")), ),
    h("div", { class: "form" }, box)));
}
