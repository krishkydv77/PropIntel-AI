// API client: keeps the access token in memory, refresh token in localStorage, auto-refreshes once on 401.
const BASE = "/api/v1";
export const session = { access: null, me: null, perms: new Set() };
let refreshing = null;

function detailText(d) {
  if (!d) return "Request failed";
  if (typeof d === "string") return d;
  if (d.errors) return d.errors.map(e => `${e.loc.slice(1).join(".") || e.loc[0]}: ${e.msg}`).join("; ");
  return d.detail ? detailText(d.detail) : JSON.stringify(d);
}
export class ApiError extends Error { constructor(status, msg, body) { super(msg); this.status = status; this.body = body; } }

async function refresh() {
  const rt = localStorage.getItem("pi_refresh");
  if (!rt) return false;
  refreshing ||= fetch(BASE + "/auth/refresh", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ refresh_token: rt }) })
    .then(async r => { if (!r.ok) return false; setTokens(await r.json()); return true; }).catch(() => false).finally(() => { refreshing = null; });
  return refreshing;
}
export function setTokens(t) { session.access = t.access_token; if (t.refresh_token) localStorage.setItem("pi_refresh", t.refresh_token); }
export function clearSession() { session.access = null; session.me = null; session.perms = new Set(); localStorage.removeItem("pi_refresh"); }

export async function api(path, { method = "GET", body, form, blob, auth = true, params } = {}) {
  const url = BASE + path + (params ? "?" + new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null)) : "");
  const go = () => {
    const headers = {};
    if (auth && session.access) headers.Authorization = "Bearer " + session.access;
    let payload;
    if (form) payload = form; else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
    return fetch(url, { method, headers, body: payload });
  };
  let r = await go();
  if (r.status === 401 && auth && await refresh()) r = await go();
  if (!r.ok) {
    let data = null; try { data = await r.json(); } catch { /* not json */ }
    if (r.status === 401 && auth) { clearSession(); location.hash = "#/login"; }
    throw new ApiError(r.status, detailText(data), data);
  }
  if (blob) return r.blob();
  return r.status === 204 ? null : r.json();
}
export async function loadMe() {
  session.me = await api("/auth/me");
  session.perms = new Set(session.me.permissions);
  return session.me;
}
export async function restore() {
  if (session.access) return true;
  if (!localStorage.getItem("pi_refresh")) return false;
  if (!await refresh()) return false;
  await loadMe();
  return true;
}
export const can = p => session.perms.has(p);
