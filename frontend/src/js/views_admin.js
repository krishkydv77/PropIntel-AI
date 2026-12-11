import { api, can, session } from "./api.js";
import { chip, download, empty, fmt, h, field, meter, modal, mount, panel, select, table, toast } from "./ui.js";

export async function review(el) {
  const members = can("users:read") ? await api("/users").catch(() => []) : [];
  const box = h("div"), st = { status: "open", mine: false };
  const load = async () => {
    const t = await api("/review/tasks", { params: { status: st.status, mine: st.mine || "" } });
    mount(box, table([{ label: "Task", key: "title" }, { label: "Type", key: "task_type" }, { label: "Priority", render: x => chip(x.priority) }, { label: "Status", render: x => chip(x.status) }, { label: "Due", render: x => x.overdue ? chip("overdue", "critical") : fmt.day(x.due_at) },
      { label: "", render: x => can("review:manage") && !["done", "cancelled", "pending_approval"].includes(x.status) ? h("div", { class: "row" }, h("button", { class: "btn sm", onClick: async () => { await api("/review/tasks/" + x.id, { method: "PATCH", body: { status: x.status === "open" ? "in_progress" : "done" } }); load(); } }, x.status === "open" ? "Start" : "Done"),
        h("button", { class: "btn sm", onClick: () => discuss(x) }, "Discuss")) : "" }], t, { empty: "Nothing to review." }));
  };
  const discuss = async x => { const cs = await api(`/comments/task/${x.id}`); const i = h("input", { placeholder: "Comment…", style: "width:80%" });
    const m = modal(x.title, h("div", null, cs.map(c => h("div", { class: "cite" }, h("b", null, c.author), " · ", fmt.date(c.created_at), h("div", null, c.body))), h("div", { class: "row c" }, i, h("button", { class: "btn sm primary", onClick: async () => { await api(`/comments/task/${x.id}`, { method: "POST", body: { body: i.value } }); m.close(); discuss(x); } }, "Post")))); };
  const title = h("input", { placeholder: "Check lease terms for 12 Main St", style: "min-width:280px" }), pr = select(["low", "medium", "high", "critical"], "medium"), as = select([["", "Unassigned"], ...members.map(u => [u.user_id, u.email])], "");
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Review queue"), h("p", null, "Work items with SLAs. Overdue items are escalated automatically."))),
    h("section", { class: "panel" }, h("header", null, h("div", { class: "row c" }, select([["open", "Open"], ["in_progress", "In progress"], ["done", "Done"], ["pending_approval", "Awaiting approval"], ["", "All"]], "open", { onChange: e => { st.status = e.target.value; load(); } }),
      h("label", { class: "row c" }, h("input", { type: "checkbox", onChange: e => { st.mine = e.target.checked; load(); } }), "Assigned to me"))), box),
    can("review:manage") ? panel("New task", h("div", { class: "row" }, field("Title", title), field("Priority", pr), field("Assignee", as), h("button", { class: "btn primary", onClick: async () => { try { await api("/review/tasks", { method: "POST", body: { title: title.value, priority: pr.value, assignee_id: as.value || null } }); title.value = ""; load(); } catch (e) { toast(e.message, "err"); } } }, "Create"))) : null);
  load();
}

export async function approvals(el) {
  const box = h("div"), st = { status: "pending" };
  const load = async () => {
    const a = await api("/approvals", { params: { status: st.status } });
    mount(box, table([{ label: "Kind", render: x => chip(x.kind.replace(/_/g, " "), "") }, { label: "Details", render: x => h("span", { class: "small mono" }, JSON.stringify(x.payload).slice(0, 140)) }, { label: "Requested", render: x => fmt.date(x.created_at) }, { label: "Status", render: x => chip(x.status) },
      { label: "", render: x => x.can_decide ? h("div", { class: "row" }, h("button", { class: "btn sm primary", onClick: () => decide(x, true) }, "Approve"), h("button", { class: "btn sm danger", onClick: () => decide(x, false) }, "Reject")) : x.status === "pending" ? h("span", { class: "muted small" }, "needs another approver") : "" }], a, { empty: "Nothing waiting." }));
  };
  const decide = async (x, approve) => { const note = prompt(approve ? "Approval note (optional)" : "Reason for rejection") ?? null; if (note === null) return; try { await api(`/approvals/${x.id}/decide`, { method: "POST", body: { approve, note } }); toast(approve ? "Approved — action executed" : "Rejected", "ok"); load(); } catch (e) { toast(e.message, "err"); } };
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Approvals"), h("p", null, "Four-eyes control: you can never approve your own request."))),
    h("section", { class: "panel" }, h("header", null, select([["pending", "Pending"], ["approved", "Approved"], ["rejected", "Rejected"], ["", "All"]], "pending", { onChange: e => { st.status = e.target.value; load(); } })), box));
  load();
}

export async function reports(el) {
  const kinds = await api("/reports"), view = h("div"); let current = null;
  const show = async k => { current = k; const r = await api("/reports/" + k);
    mount(view, panel(r.title, h("div", null, h("div", { class: "small muted" }, JSON.stringify(r.summary)), table(r.columns.map((c, i) => ({ label: c, render: row => row[i] ?? "—" })), r.rows.slice(0, 200).map(x => x), { empty: "No rows." })),
      can("reports:export") ? h("div", { class: "row" }, ["csv", "xlsx", "pdf"].map(f => h("button", { class: "btn sm", onClick: async () => download(await api(`/reports/${k}/export`, { params: { format: f }, blob: true }), `${k}.${f}`) }, "Export " + f.toUpperCase()))) : null)); };
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Reports"), h("p", null, "Governed exports — every export is audited; spreadsheet formulas are neutralized."))),
    h("div", { class: "row", style: "margin-bottom:14px" }, kinds.map(k => h("button", { class: "btn", onClick: () => show(k.kind) }, k.title))), view);
  show(kinds[0].kind);
}

export async function audit(el) {
  const st = { action: "", outcome: "", page: 1 }, box = h("div"), chain = h("span");
  const load = async () => { const r = await api("/audit", { params: { ...st, size: 30 } });
    mount(box, table([{ label: "When", render: x => fmt.date(x.created_at) }, { label: "Action", render: x => h("span", { class: "mono" }, x.action) }, { label: "Resource", render: x => `${x.resource_type} ${String(x.resource_id).slice(0, 8)}` }, { label: "Outcome", render: x => chip(x.outcome) },
      { label: "Details", render: x => h("span", { class: "small muted" }, JSON.stringify(x.details).slice(0, 110)) }], r.items),
      h("div", { class: "row c", style: "padding:10px 14px" }, h("span", { class: "muted" }, `${r.total} events`), h("span", { class: "spacer" }), h("button", { class: "btn sm", disabled: st.page <= 1, onClick: () => { st.page--; load(); } }, "‹"), h("button", { class: "btn sm", disabled: st.page * 30 >= r.total, onClick: () => { st.page++; load(); } }, "›"))); };
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Audit trail"), h("p", null, "Append-only and hash-chained. Edits or deletions are blocked by the database and detectable by verification.")), h("div", { class: "row c" }, chain,
    h("button", { class: "btn", onClick: async () => { const v = await api("/audit/verify"); mount(chain, chip(v.valid ? `chain intact (${v.records})` : `TAMPERING at #${v.broken_at}`, v.valid ? "valid" : "failed")); } }, "Verify integrity"),
    can("audit:export") ? h("button", { class: "btn", onClick: async () => download(await api("/audit/export.csv", { blob: true }), "audit_export.csv") }, "Export CSV") : null)),
    h("section", { class: "panel" }, h("header", null, h("div", { class: "row c" }, h("input", { placeholder: "Action prefix e.g. conflict.", onChange: e => { st.action = e.target.value; st.page = 1; load(); }, "aria-label": "Action" }), select([["", "Any outcome"], "success", "failure", "denied"], "", { onChange: e => { st.outcome = e.target.value; st.page = 1; load(); } }))), box));
  load();
}

export async function compliance(el) {
  const [c, dels] = await Promise.all([api("/governance/compliance"), api("/governance/deletions")]);
  const tt = select(["document", "import", "property"], "document"), id = h("input", { placeholder: "target id" }), why = h("input", { placeholder: "reason (min 5 chars)", style: "min-width:260px" });
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Compliance"), h("p", null, "Evidence for auditors: integrity, approvals, access review, retention."))),
    h("div", { class: "grid g4", style: "margin-bottom:16px" }, [["Audit chain", c.audit_chain.valid ? "intact" : "BROKEN"], ["Audit records", c.audit_records], ["Denied actions", c.denied_actions], ["Overdue tasks", c.overdue_tasks]].map(([l, v]) => h("div", { class: "kpi" + (v === "BROKEN" ? " bad" : "") }, h("div", { class: "l" }, l), h("div", { class: "v" }, v)))),
    panel("Access review", table([{ label: "User", key: "email" }, { label: "Role", render: u => chip(u.role, "") }, { label: "MFA", render: u => u.mfa ? chip("on", "valid") : chip("off", "medium") }, { label: "Last login", render: u => fmt.date(u.last_login) }], c.access_review),
      h("span", { class: "muted small" }, `${c.members_without_mfa} member(s) without MFA`)),
    panel("Data deletion (approval required)", h("div", null, h("div", { class: "row" }, field("Type", tt), field("Target id", id), field("Reason", why), h("button", { class: "btn danger", onClick: async () => { try { const r = await api("/governance/deletions", { method: "POST", body: { target_type: tt.value, target_id: id.value, reason: why.value } }); toast(r.status === "executed" ? "Deleted" : "Sent for approval", "ok"); compliance(el); } catch (e) { toast(e.message, "err"); } } }, "Request deletion")),
      table([{ label: "Target", render: d => `${d.target_type} ${d.target_id.slice(0, 8)}` }, { label: "Status", render: d => chip(d.status) }, { label: "Reason", key: "reason" }, { label: "When", render: d => fmt.date(d.created_at) }], dels, { empty: "No deletion requests." }))));
}

export async function users(el) {
  const [mem, inv, roles] = await Promise.all([api("/users"), api("/users/invitations"), can("roles:read") ? api("/roles") : null]);
  const email = h("input", { type: "email", placeholder: "colleague@company.com" }), role = select(["viewer", "analyst", "reviewer", "data_admin", "org_admin"], "analyst");
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Users & roles"), h("p", null, "Roles grant permissions; “cities” restricts which properties a member can see."))),
    panel("Members", table([{ label: "User", render: m => h("div", null, h("b", null, m.full_name || m.email), h("div", { class: "small muted" }, m.email)) },
      { label: "Role", render: m => can("users:manage") && m.user_id !== session.me.user.id ? select(["viewer", "analyst", "reviewer", "data_admin", "org_admin"], m.role, { onChange: async e => { try { await api("/users/" + m.membership_id, { method: "PATCH", body: { role: e.target.value } }); toast("Role updated", "ok"); } catch (x) { toast(x.message, "err"); users(el); } } }) : chip(m.role, "") },
      { label: "Cities (ABAC)", render: m => can("users:manage") ? h("input", { value: (m.attributes.cities || []).join(", "), placeholder: "all cities", onChange: async e => { const cities = e.target.value.split(",").map(s => s.trim()).filter(Boolean); await api("/users/" + m.membership_id, { method: "PATCH", body: { attributes: { cities } } }); toast("Saved", "ok"); } }) : (m.attributes.cities || ["all"]).join(", ") },
      { label: "MFA", render: m => m.mfa_enabled ? "on" : "off" }, { label: "Status", render: m => chip(m.status) },
      { label: "", render: m => can("users:manage") && m.user_id !== session.me.user.id ? h("div", { class: "row" }, h("button", { class: "btn sm", onClick: async () => { await api("/users/" + m.membership_id, { method: "PATCH", body: { status: m.status === "active" ? "suspended" : "active" } }); users(el); } }, m.status === "active" ? "Suspend" : "Activate"),
        h("button", { class: "btn sm danger", onClick: async () => { if (confirm("Remove this member?")) { await api("/users/" + m.membership_id, { method: "DELETE" }); users(el); } } }, "Remove")) : "" }], mem)),
    can("users:manage") ? panel("Invite", h("div", { class: "row" }, field("Email", email), field("Role", role), h("button", { class: "btn primary", onClick: async () => { try { const r = await api("/users/invitations", { method: "POST", body: { email: email.value, role: role.value } });
      r.dev_invitation_token ? modal("Invitation created (dev mode shows the token)", h("div", null, h("p", null, "Give this token to the invitee (Sign in → “I have an invitation”):"), h("div", { class: "pre" }, r.dev_invitation_token))) : toast("Invitation emailed", "ok"); users(el); } catch (e) { toast(e.message, "err"); } } }, "Send invitation")),
      table([{ label: "Email", key: "email" }, { label: "Role", key: "role" }, { label: "Status", render: i => chip(i.status) }, { label: "Expires", render: i => fmt.day(i.expires_at) }], inv, { empty: "No invitations." })) : null,
    roles ? panel("Permission matrix", h("div", { class: "table-wrap" }, h("table", null, h("thead", null, h("tr", null, h("th", null, "Permission"), Object.keys(roles.roles).map(r => h("th", null, r.replace("_", " "))))),
      h("tbody", null, roles.permissions.map(p => h("tr", null, h("td", { class: "mono" }, p), Object.keys(roles.roles).map(r => h("td", null, roles.roles[r].includes(p) ? "●" : ""))))))) ) : null);
}

export async function billing(el) {
  const [sub, usage, plans, inv] = await Promise.all([api("/billing/subscription"), api("/billing/usage"), api("/billing/plans"), api("/billing/invoices")]);
  const label = { api_calls: "API calls (month)", ai_tokens: "AI tokens (month)", documents: "Documents (month)", imports: "Imports (month)", storage_bytes: "Storage", users: "Users", properties: "Properties" };
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Billing"), h("p", null, `Plan: ${sub.plan.name} · `, chip(sub.status), sub.trial_days_left != null ? ` · ${sub.trial_days_left} trial day(s) left` : ""))),
    h("div", { class: "grid g2" }, panel("Usage vs limits", h("div", { class: "grid" }, Object.entries(usage).map(([k, v]) => h("div", null, h("div", { class: "row c" }, label[k], h("span", { class: "spacer" }), h("b", null, `${fmt.num(v.used)} / ${v.limit == null ? "∞" : fmt.num(v.limit)} ${v.unit === "MB" ? "MB" : ""}`)), v.limit ? meter(v.used / v.limit, v.used / v.limit > .9 ? "bad" : v.used / v.limit > .7 ? "warn" : "") : null)))),
      panel("Plans", h("div", { class: "grid" }, plans.map(p => h("div", { class: "row c" }, h("div", { style: "flex:1" }, h("b", null, p.name), h("div", { class: "small muted" }, p.custom ? "Custom pricing — contact sales" : `${p.price_monthly ? "₹" + fmt.num(p.price_monthly) + "/month" : "Free"} · ${fmt.num(p.limits.users)} users · ${fmt.num(p.limits.ai_tokens_month)} AI tokens`)),
        can("billing:manage") && !p.custom && p.code !== "trial" && p.code !== sub.plan.code ? h("button", { class: "btn sm primary", onClick: async () => { try { const c = await api("/billing/checkout", { method: "POST", body: { plan_code: p.code } });
          if (c.order.gateway === "mock") { if (confirm(`DEV payment gateway.\nSimulate a successful payment of ₹${fmt.num(c.order.amount)}?`)) { await api(`/billing/mock/simulate/${c.invoice_id}`, { method: "POST", body: { outcome: "success" } }); toast("Payment captured — plan upgraded", "ok"); billing(el); } } else toast("Open Razorpay checkout with order " + c.order.order_id, "ok"); } catch (e) { toast(e.message, "err"); } } }, "Choose") : p.code === sub.plan.code ? chip("current", "active") : null))))),
    panel("Invoices", table([{ label: "Number", key: "number" }, { label: "Amount", num: true, render: i => fmt.money(i.amount) }, { label: "Status", render: i => chip(i.status) }, { label: "Lines", render: i => i.lines.map(l => l.description).join("; ") }, { label: "Date", render: i => fmt.date(i.created_at) }], inv, { empty: "No invoices yet." }),
      can("billing:manage") ? h("button", { class: "btn sm", onClick: async () => { await api("/billing/invoices/generate", { method: "POST" }); billing(el); } }, "Generate current invoice") : null));
}

export async function settings(el) {
  const [org, sessions] = await Promise.all([api("/org"), api("/auth/sessions")]);
  const s = org.settings, can_edit = can("org:settings"), f = {};
  const num = (k, step = 1) => { f[k] = h("input", { type: "number", step, value: s[k], disabled: !can_edit }); return f[k]; };
  const chk = k => { f[k] = h("input", { type: "checkbox", checked: s[k], disabled: !can_edit }); return h("label", { class: "row c" }, f[k], k.replace(/_/g, " ")); };
  const cur = h("input", { type: "password", autocomplete: "current-password" }), nw = h("input", { type: "password", autocomplete: "new-password" });
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Settings & security"), h("p", null, org.name))),
    panel("Governance policy", h("div", { class: "grid" }, chk("require_approval_high_conflicts"), chk("require_approval_merges"), chk("require_approval_deletions"),
      h("div", { class: "row" }, field("Freshness window (days)", num("freshness_days")), field("Auto-match threshold", num("match_auto_threshold", .01)), field("Review threshold", num("match_review_threshold", .01))),
      can_edit ? h("div", null, h("button", { class: "btn primary", onClick: async () => { try { await api("/org", { method: "PATCH", body: { require_approval_high_conflicts: f.require_approval_high_conflicts.checked, require_approval_merges: f.require_approval_merges.checked, require_approval_deletions: f.require_approval_deletions.checked,
        freshness_days: +f.freshness_days.value, match_auto_threshold: +f.match_auto_threshold.value, match_review_threshold: +f.match_review_threshold.value } }); toast("Saved", "ok"); } catch (e) { toast(e.message, "err"); } } }, "Save policy")) : h("span", { class: "muted" }, "Only organization admins can change policy."))),
    h("div", { class: "grid g2" },
      panel("Password", h("div", { class: "grid" }, field("Current password", cur), field("New password", nw), h("div", null, h("button", { class: "btn", onClick: async () => { try { await api("/auth/change-password", { method: "POST", body: { current_password: cur.value, new_password: nw.value } }); toast("Password changed; other sessions signed out", "ok"); cur.value = nw.value = ""; } catch (e) { toast(e.message, "err"); } } }, "Change password")))),
      panel("Two-factor authentication (TOTP)", session.me.user.mfa_enabled ? h("div", null, chip("enabled", "valid"), h("p", { class: "muted small" }, "To disable, call POST /auth/mfa/disable with a current code.")) : h("div", null, h("p", { class: "small muted" }, "Use any authenticator app (Google Authenticator, Authy, 1Password)."),
        h("button", { class: "btn", onClick: async () => { const r = await api("/auth/mfa/setup", { method: "POST" }); const code = h("input", { placeholder: "6-digit code", inputmode: "numeric" });
          const m = modal("Set up two-factor", h("div", null, h("p", null, "Add this secret to your authenticator app:"), h("div", { class: "pre" }, r.secret), h("p", { class: "small" }, "or open: ", h("span", { class: "mono" }, r.otpauth_uri)), h("div", { class: "row c" }, code, h("button", { class: "btn primary", onClick: async () => { try { await api("/auth/mfa/enable", { method: "POST", body: { code: code.value } }); toast("MFA enabled", "ok"); m.close(); session.me.user.mfa_enabled = true; settings(el); } catch (e) { toast(e.message, "err"); } } }, "Enable")))); } }, "Set up MFA")))),
    panel("Active sessions", table([{ label: "Started", render: x => fmt.date(x.created_at) }, { label: "Device", render: x => h("span", { class: "small" }, (x.user_agent || "").slice(0, 70)) }, { label: "IP", key: "ip" },
      { label: "", render: x => x.current ? chip("this session", "active") : h("button", { class: "btn sm danger", onClick: async () => { await api("/auth/sessions/" + x.id, { method: "DELETE" }); settings(el); } }, "Revoke") }], sessions),
      h("button", { class: "btn sm", onClick: async () => { await api("/auth/logout-all", { method: "POST" }); location.reload(); } }, "Sign out everywhere")));
}

export async function system(el) {
  const st = await api("/system/status"), cats = ["app", "api", "database", "ingestion", "ai_workflow", "security", "audit", "errors"];
  const out = h("div", { class: "pre", style: "max-height:46vh;overflow:auto" }, "Choose a category…");
  const load = async c => { const r = await api("/system/logs", { params: { category: c, lines: 120 } }); mount(out, r.lines.length ? r.lines.join("\n") : "No entries yet for this category."); };
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "System administration"), h("p", null, `v${st.version} · ${st.environment} · python ${st.python} · up ${Math.round(st.uptime_seconds / 60)} min`))),
    h("div", { class: "grid g4", style: "margin-bottom:16px" }, [["Database", `${st.database}: ${st.checks.database}`], ["Vector store", `${st.vector_backend}: ${st.checks.vector_store}`], ["Jobs", st.job_backend + (st.scheduler ? " + scheduler" : "")], ["LLM", st.llm]].map(([l, v]) => h("div", { class: "kpi" + (String(v).includes("error") ? " bad" : "") }, h("div", { class: "l" }, l), h("div", { class: "v", style: "font-size:16px" }, v)))),
    panel("Live logs (Markdown files, secrets already redacted)", h("div", null, h("div", { class: "row c", style: "margin-bottom:8px" }, select(cats, "app", { onChange: e => load(e.target.value), "aria-label": "Log category" }), h("button", { class: "btn sm", onClick: () => load($sel().value) }, "Refresh"), h("span", { class: "muted small" }, st.log_dir)), out)));
  const $sel = () => el.querySelector("select[aria-label='Log category']");
  load("app");
}
