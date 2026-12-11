import { api, can, clearSession, restore, session } from "./api.js";
import { renderAuth } from "./auth.js";
import { h, mount, toast, $ } from "./ui.js";
import * as data from "./views_data.js";
import * as intel from "./views_intel.js";
import * as ai from "./views_ai.js";
import * as admin from "./views_admin.js";

const NAV = [
  ["Overview", [["#/dashboard", "Dashboard", null, data.dashboard]]],
  ["Data", [["#/properties", "Properties", "properties:read", data.properties], ["#/imports", "Imports", "imports:read", data.imports], ["#/sources", "Data sources", "sources:read", data.sources], ["#/documents", "Documents", "documents:read", ai.documents]]],
  ["Intelligence", [["#/conflicts", "Conflicts", "conflicts:read", intel.conflicts], ["#/entities", "Entity resolution", "entities:read", intel.entities], ["#/quality", "Data quality", "analytics:read", intel.quality]]],
  ["AI", [["#/assistant", "AI assistant", "rag:query", ai.assistant], ["#/agents", "Agents", "agents:read", ai.agents], ["#/mcp", "MCP & API tokens", "mcp:use", ai.mcp]]],
  ["Governance", [["#/review", "Review queue", "review:read", admin.review], ["#/approvals", "Approvals", "approvals:read", admin.approvals], ["#/reports", "Reports", "analytics:read", admin.reports], ["#/audit", "Audit trail", "audit:read", admin.audit], ["#/compliance", "Compliance", "governance:manage", admin.compliance]]],
  ["Organization", [["#/system", "System", "system:admin", admin.system], ["#/users", "Users & roles", "users:read", admin.users], ["#/billing", "Billing", "billing:read", admin.billing], ["#/settings", "Settings & security", null, admin.settings]]],
];
const ROUTES = Object.fromEntries(NAV.flatMap(([, items]) => items.map(([hash, label, perm, fn]) => [hash, { label, perm, fn }])));
ROUTES["#/property"] = { label: "Property", perm: "properties:read", fn: data.propertyDetail };
const root = document.getElementById("app");
let badges = { approvals: 0, conflicts: 0 };

async function shell() {
  const parts = (location.hash || "#/dashboard").split("/");
  const path = "#/" + (parts[1] || "dashboard"), rest = parts.slice(2);
  const route = ROUTES[path] || ROUTES["#/dashboard"];
  const content = h("div", { class: "page", id: "page" });
  const side = h("aside", { class: "side", id: "side" },
    h("div", { class: "brand" }, h("svg", { viewBox: "0 0 32 32" }, h("path", { d: "M5 27V13L16 5l11 8v14h-7v-8h-8v8z", fill: "#0fb5ac" })), "PropIntel AI"),
    h("nav", { class: "nav" }, NAV.map(([group, items]) => {
      const vis = items.filter(([, , perm]) => !perm || can(perm));
      return vis.length ? [h("div", { class: "nav-group" }, group), vis.map(([hash, label]) => h("a", { href: hash, class: path === hash ? "active" : "" }, label,
        hash === "#/approvals" && badges.approvals ? h("span", { class: "badge" }, badges.approvals) : hash === "#/conflicts" && badges.conflicts ? h("span", { class: "badge" }, badges.conflicts) : null))] : null;
    })));
  const me = session.me;
  const orgSel = h("select", { "aria-label": "Switch organization", onChange: async e => {
    try { const t = await api("/auth/switch-org", { method: "POST", body: { org_id: e.target.value } }); const { setTokens, loadMe } = await import("./api.js"); setTokens(t); await loadMe(); toast("Switched organization", "ok"); shell(); } catch (x) { toast(x.message, "err"); }
  } }, me.organizations.map(o => h("option", { value: o.id, selected: o.id === me.organization.id }, o.name)));
  const top = h("div", { class: "top" }, h("button", { class: "btn menu-btn", onClick: () => side.classList.toggle("open"), "aria-label": "Menu" }, "☰"), orgSel, h("div", { class: "spacer" }),
    h("div", { class: "who" }, h("span", { class: "chip" }, me.role.replace("_", " ")), h("span", null, me.user.full_name || me.user.email),
      h("button", { class: "btn sm", onClick: async () => { try { await api("/auth/logout", { method: "POST" }); } catch { /* ignore */ } clearSession(); location.hash = "#/login"; boot(); } }, "Sign out")));
  mount(root, side, h("div", { class: "main" }, top, content));
  if (route.perm && !can(route.perm)) return mount(content, h("div", { class: "empty" }, "Your role does not have access to this page."));
  try { await route.fn(content, ...rest); } catch (e) { mount(content, h("div", { class: "empty" }, "Could not load this page: " + e.message)); }
  refreshBadges();
}
async function refreshBadges() {
  try {
    const [ap, cf] = await Promise.all([can("approvals:read") ? api("/approvals", { params: { status: "pending" } }) : [], can("conflicts:read") ? api("/conflicts", { params: { status: "open", size: 1 } }) : { total: 0 }]);
    const n = { approvals: ap.length, conflicts: cf.total };
    if (n.approvals !== badges.approvals || n.conflicts !== badges.conflicts) { badges = n; document.querySelectorAll(".nav a").forEach(a => { $(".badge", a)?.remove(); const k = a.getAttribute("href") === "#/approvals" ? "approvals" : a.getAttribute("href") === "#/conflicts" ? "conflicts" : null; if (k && badges[k]) a.append(h("span", { class: "badge" }, badges[k])); }); }
  } catch { /* badges are best-effort */ }
}
async function boot() {
  if (!session.access && !(await restore())) return renderAuth(root, "login", () => { location.hash = "#/dashboard"; boot(); });
  shell();
}
window.addEventListener("hashchange", () => { if (session.access) shell(); });
boot();
