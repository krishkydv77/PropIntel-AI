// Renders the real SPA in jsdom against a RUNNING server and visits every page, then drives the main interactions.
// usage: node ui_smoke.mjs [baseUrl] [demoUser]     (demo users: admin, dataadmin, analyst, reviewer, viewer; password Demo-Passw0rd!)
import { JSDOM } from "jsdom";
import { pathToFileURL } from "node:url";
import path from "node:path";

const BASE = process.argv[2] || "http://localhost:8000";
const WHO = process.argv[3] || "admin";
const nodeFetch = globalThis.fetch;
const dom = new JSDOM(`<!doctype html><body><div id="app"></div><div id="toasts"></div></body>`, { url: BASE + "/", pretendToBeVisual: true });
const w = dom.window;
Object.assign(globalThis, { window: w, document: w.document, localStorage: w.localStorage, sessionStorage: w.sessionStorage, FormData: w.FormData, Node: w.Node, location: w.location,
  confirm: () => true, prompt: (_m, d) => d });
globalThis.fetch = (u, o) => nodeFetch(typeof u === "string" && u.startsWith("/") ? BASE + u : u, o);
URL.createObjectURL = () => "blob:x";
w.HTMLAnchorElement.prototype.click = function () {};

const errors = [];
w.addEventListener("error", e => errors.push(String(e.error || e.message)));
process.on("unhandledRejection", e => errors.push("unhandledRejection: " + e));
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function until(fn, label, ms = 8000) { const t = Date.now(); while (Date.now() - t < ms) { try { const v = fn(); if (v) return v; } catch { /* retry */ } await sleep(40); } throw new Error("timeout waiting for " + label); }
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
let fails = 0;
const ok = (name, cond, extra = "") => { console.log((cond ? "PASS " : "FAIL ") + name + (!cond && extra ? "  [" + extra + "]" : "")); if (!cond) fails++; };
const go = async hash => { location.hash = hash; await sleep(60); await until(() => $("#page") && $("#page").children.length > 0, hash); await sleep(250); await until(() => !$("#page").textContent.includes("Loading"), "loaded " + hash); };

await import(pathToFileURL(path.resolve("../src/js/app.js")).href);
await until(() => $("input[name=email]"), "login form");
ok("login page renders", !!$("input[name=password]"));
$("input[name=email]").value = `${WHO}@demo.example.com`; $("input[name=password]").value = "Demo-Passw0rd!";
$("form.box").dispatchEvent(new w.Event("submit", { cancelable: true, bubbles: true }));
await until(() => $(".nav a"), "app shell after login");
const links = $$(".nav a").map(a => a.getAttribute("href"));
ok(`shell renders with ${links.length} nav entries for ${WHO}`, links.length >= 3);

for (const hash of links) {
  await go(hash);
  const txt = $("#page").textContent;
  ok(`page ${hash} renders`, txt.length > 40 && !txt.includes("Could not load this page") && !txt.includes("does not have access"), txt.slice(0, 120));
}
if (links.includes("#/properties")) {
  await go("#/properties");
  const row = await until(() => $("#page tbody tr.click"), "property row");
  row.click(); await sleep(100);
  await until(() => $(".ledger"), "property ledger");
  ok("property detail shows ledger + source records", $$("#page .panel").length >= 4 && $("#page").textContent.includes("Trusted values"));
}
if (links.includes("#/conflicts")) {
  await go("#/conflicts");
  const row = await until(() => $("#page tbody tr.click"), "conflict row"); row.click();
  await until(() => $(".modal .cand"), "conflict modal");
  ok("conflict modal shows candidates + advisory recommendation", $$(".modal .cand").length >= 2 && $(".modal .rec").textContent.includes("not a decision"));
  $(".modal-bg").remove();
}
if (links.includes("#/documents")) {
  await go("#/documents");
  const row = await until(() => $("#page tbody tr.click"), "document row"); row.click();
  await until(() => $(".modal table"), "document modal");
  ok("document modal shows extractions with evidence", $(".modal").textContent.includes("monthly_rent") && $(".modal").textContent.includes("Rent"));
  $(".modal-bg").remove();
}
if (links.includes("#/assistant")) {
  await go("#/assistant");
  const q = $("input[aria-label=Question]"); q.value = "What is the rent for 12 Main Street Apt 4?";
  $$("button").filter(b => b.textContent === "Ask").pop().click();
  await until(() => $(".msg.a .cite"), "assistant citations", 15000);
  ok("assistant answers with cited evidence", $$(".msg.a .cite").length > 0);
  q.value = "market value of the Eiffel Tower penthouse in Paris";
  $$("button").filter(b => b.textContent === "Ask").pop().click();
  await until(() => $$(".msg.a").some(m => m.textContent.includes("don't have enough")), "insufficient answer", 15000);
  ok("assistant refuses when evidence is insufficient", true);
}
if (links.includes("#/agents")) {
  await go("#/agents");
  const btn = [...$$(".panel")].find(p => p.textContent.includes("Data Quality"))?.querySelector("button");
  if (btn.disabled) ok("agent Run button is disabled for a role without agents:run / required permission", true);
  else {
    btn.click(); await until(() => $(".modal .steps"), "agent run modal", 15000);
    ok("agent run shows step timeline", $$(".modal .step").length >= 3 && $(".modal").textContent.includes("completed"));
    $(".modal-bg").remove();
  }
}
if (links.includes("#/reports")) { await go("#/reports"); const canExport = ["admin", "superadmin", "dataadmin", "analyst"].includes(WHO); ok("report export buttons visible only to roles with reports:export", $("#page").textContent.includes("Export CSV") === canExport); }
if (links.includes("#/audit")) { await go("#/audit"); [...$$("button")].find(b => b.textContent.includes("Verify integrity")).click(); await until(() => $("#page").textContent.includes("chain intact"), "audit verify"); ok("audit integrity verification", true); }
ok("no uncaught browser errors", errors.length === 0, errors.slice(0, 3).join(" | "));
console.log(fails ? `\n${fails} FAILED` : "\nUI SMOKE: ALL PASSED");
process.exit(fails ? 1 : 0);
