import { api, can, session } from "./api.js";
import { chip, empty, fmt, h, field, meter, modal, mount, panel, select, table, toast } from "./ui.js";

export async function conflicts(el) {
  const st = { status: "open", severity: "", field: "", page: 1 };
  const members = can("conflicts:assign") ? await api("/users").catch(() => []) : [];
  const box = h("div");
  const load = async () => {
    const r = await api("/conflicts", { params: { ...st, size: 20 } });
    mount(box, table([{ label: "Property", key: "address" }, { label: "Field", render: c => c.field.replace("_", " ") }, { label: "Severity", render: c => chip(c.severity) }, { label: "Status", render: c => chip(c.status) },
      { label: "Sources disagree", render: c => c.candidates.map(x => `${(x.supporting_sources || [x.source_name]).join("+")}: ${x.display}`).join("  |  ") }, { label: "Due", render: c => c.overdue ? chip("overdue", "critical") : fmt.day(c.due_at) }],
      r.items, { onRow: c => open(c.id), empty: "No conflicts in this view 🎉" }),
      h("div", { class: "row c", style: "padding:10px 14px" }, h("span", { class: "muted" }, `${r.total} conflicts`), h("span", { class: "spacer" }),
        h("button", { class: "btn sm", disabled: st.page <= 1, onClick: () => { st.page--; load(); } }, "‹ Prev"), h("button", { class: "btn sm", disabled: st.page * 20 >= r.total, onClick: () => { st.page++; load(); } }, "Next ›")));
  };
  const open = async id => {
    const c = await api("/conflicts/" + id), comments = await api(`/comments/conflict/${id}`).catch(() => []);
    let chosen = c.recommendation?.suggested_record_id || c.candidates[0]?.record_id;
    const note = h("textarea", { placeholder: "Why is this the right value? (min 5 chars — recorded in the audit trail)" });
    const cands = h("div");
    const draw = () => mount(cands, c.candidates.map(x => h("div", { class: "cand" + (chosen === x.record_id ? " sel" : "") + (c.recommendation?.suggested_record_id === x.record_id ? " sug" : ""), onClick: () => { if (c.status === "open") { chosen = x.record_id; draw(); } } },
      h("input", { type: "radio", name: "cand", checked: chosen === x.record_id, disabled: c.status !== "open" }),
      h("div", null, h("b", null, x.display), h("div", { class: "small muted" }, `${(x.supporting_sources || [x.source_name]).join(" + ")} · best evidence from ${x.source_name}, observed ${fmt.day(x.observed_at)} (${x.age_days}d ago) · authority ${x.authority} · evidence ${x.evidence_quality}${x.document_id ? " · 📄 document p." + x.document_page : ""}`)),
      h("div", { class: "num" }, h("div", { class: "small muted" }, "trust score"), h("b", null, x.score.toFixed(2))))));
    draw();
    const m = modal(`${c.field.replace("_", " ")} conflict — ${c.address}`, h("div", null,
      h("div", { class: "row c", style: "margin-bottom:10px" }, chip(c.severity), chip(c.status), c.resolved_value ? h("span", null, "Resolved to ", h("b", null, c.resolved_value)) : null),
      h("div", { class: "rec" }, h("b", null, "Advisory recommendation (not a decision): "), c.recommendation?.explanation, h("div", { class: "small muted" }, "The system never resolves disagreements by itself. A person decides" + (["high", "critical"].includes(c.severity) ? " and a second person approves." : "."))),
      cands,
      c.status === "open" && can("conflicts:resolve") ? h("div", { class: "grid" }, note, h("div", { class: "row" }, h("button", { class: "btn primary", onClick: async () => {
        try { const r = await api(`/conflicts/${id}/resolve`, { method: "POST", body: { record_id: chosen, note: note.value } }); m.close(); toast(r.status === "needs_approval" ? "Sent for second-person approval" : "Conflict resolved", "ok"); load(); } catch (e) { toast(e.message, "err"); }
      } }, "Decide with selected value"),
        members.length ? select([["", "Assign to…"], ...members.map(u => [u.user_id, u.email])], c.assignee_id || "", { onChange: async e => { if (e.target.value) { await api(`/conflicts/${id}/assign`, { method: "POST", body: { assignee_id: e.target.value } }); toast("Assigned", "ok"); } } }) : null)) : null,
      h("h3", { style: "margin:14px 0 6px" }, "History"), table([{ label: "When", render: e => fmt.date(e.at) }, { label: "Action", key: "action" }, { label: "Note", key: "note" }], c.events),
      h("h3", { style: "margin:14px 0 6px" }, "Discussion"), h("div", null, comments.map(x => h("div", { class: "cite" }, h("b", null, x.author), " · ", fmt.date(x.created_at), h("div", null, x.body)))),
      can("review:manage") ? (() => { const t = h("input", { placeholder: "Add a comment…", style: "width:75%" }); return h("div", { class: "row c" }, t, h("button", { class: "btn sm", onClick: async () => { if (!t.value) return; await api(`/comments/conflict/${id}`, { method: "POST", body: { body: t.value } }); m.close(); open(id); } }, "Post")); })() : null));
  };
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Conflicts"), h("p", null, "Where sources disagree. Each shows who said what, when, and how much each source is trusted.")),
    can("conflicts:assign") ? h("button", { class: "btn", onClick: async () => { const r = await api("/intelligence/recompute", { method: "POST" }); toast(`Re-evaluated ${r.properties} properties: ${r.conflicts_opened} opened, ${r.closed} closed`, "ok"); load(); } }, "Re-evaluate all") : null),
    h("section", { class: "panel" }, h("header", null, h("div", { class: "row c" },
      select([["open", "Open"], ["needs_approval", "Awaiting approval"], ["resolved", "Resolved"], ["", "All"]], "open", { onChange: e => { st.status = e.target.value; st.page = 1; load(); }, "aria-label": "Status" }),
      select([["", "Any severity"], "critical", "high", "medium", "low"], "", { onChange: e => { st.severity = e.target.value; st.page = 1; load(); }, "aria-label": "Severity" }),
      select([["", "Any field"], "rent", "area_sqft", "occupancy", "owner", "property_type"], "", { onChange: e => { st.field = e.target.value; st.page = 1; load(); }, "aria-label": "Field" }))), box));
  load();
}

export async function entities(el) {
  const cbox = h("div"), mbox = h("div");
  const load = async () => {
    const [c, m] = await Promise.all([api("/entities/candidates"), api("/entities/merges")]);
    mount(cbox, c.length ? c.map(x => h("div", { class: "cand", style: "cursor:default" }, chip(Math.round(x.score * 100) + "% match", "medium"),
      h("div", null, h("div", null, h("b", null, "A: "), x.a.address, h("span", { class: "muted" }, " · " + x.a.city)), h("div", null, h("b", null, "B: "), x.b.address, h("span", { class: "muted" }, " · " + x.b.city))),
      can("entities:manage") ? h("div", { class: "row" }, h("button", { class: "btn sm primary", onClick: () => act(x, x.a.id) }, "Merge → keep A"), h("button", { class: "btn sm", onClick: () => act(x, x.b.id) }, "Merge → keep B"),
        h("button", { class: "btn sm", onClick: async () => { await api(`/entities/candidates/${x.id}/reject`, { method: "POST" }); load(); } }, "Not a duplicate")) : null)) : empty("No pending duplicates. Click “Scan for duplicates” after importing."));
    mount(mbox, table([{ label: "When", render: r => fmt.date(r.created_at) }, { label: "Records moved", key: "records_moved", num: true }, { label: "Status", render: r => r.reversed ? chip("reversed", "") : chip("merged", "active") },
      { label: "", render: r => !r.reversed && can("entities:manage") ? h("button", { class: "btn sm", onClick: async () => { if (confirm("Undo this merge and restore the separate property?")) { await api(`/entities/merges/${r.id}/unmerge`, { method: "POST" }); toast("Unmerged", "ok"); load(); } } }, "Undo merge") : "" }], m, { empty: "No merges yet." }));
  };
  const act = async (x, survivor) => { try { const r = await api(`/entities/candidates/${x.id}/confirm`, { method: "POST", body: { survivor_id: survivor } }); toast(r.status === "needs_approval" ? "Merge needs approval" : `Merged (${r.records_moved} records moved) — reversible`, "ok"); load(); } catch (e) { toast(e.message, "err"); } };
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Entity resolution"), h("p", null, "Near-identical addresses are matched with a guard: different street/unit numbers never match. Merges are reversible.")),
    can("entities:manage") ? h("button", { class: "btn", onClick: async () => { const r = await api("/entities/scan", { method: "POST" }); toast(`${r.new_candidates} new candidate(s)`, "ok"); load(); } }, "Scan for duplicates") : null),
    panel("Possible duplicates", cbox), panel("Merge history", mbox));
  load();
}

export async function quality(el) {
  const [q, src, snaps, rules] = await Promise.all([api("/quality"), api("/quality/sources"), api("/quality/snapshots"), api("/quality/rules")]);
  const dim = (l, v) => h("div", null, h("div", { class: "row c" }, l, h("span", { class: "spacer" }), h("b", null, fmt.pct(v))), meter(v, v < .6 ? "bad" : v < .8 ? "warn" : ""));
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Data quality"), h("p", null, `Score ${q.quality_score}/100 across ${q.records} records and ${q.properties} properties.`))),
    h("div", { class: "grid g2" }, panel("Dimensions", h("div", { class: "grid" }, dim("Completeness", q.completeness), dim("Freshness", q.freshness), dim("Consistency", q.consistency), dim("Validity", q.validity))),
      panel("Source reliability", table([{ label: "Source", key: "name" }, { label: "Configured", num: true, render: s => fmt.pct(s.configured_reliability) }, { label: "Observed agreement", num: true, render: s => fmt.pct(s.observed_agreement) }, { label: "Effective", num: true, render: s => fmt.pct(s.effective_reliability) }, { label: "Conflicts", key: "conflicts_involved", num: true }], src))),
    panel("Anomalies (robust outliers of rent per sq ft within city/type)", table([{ label: "City", key: "city" }, { label: "Type", key: "type" }, { label: "Rent/sqft", num: true, key: "rent_per_sqft" }, { label: "Group median", num: true, key: "group_median" }, { label: "Modified z", num: true, key: "modified_z" }], q.anomalies, { empty: "No anomalies (needs ≥5 comparable records per city/type)." })),
    panel("Rule violations", table([{ label: "Rule", key: "rule" }, { label: "Field", key: "field" }, { label: "Severity", render: v => chip(v.severity) }, { label: "Value", key: "value" }], q.violation_samples, { empty: "No violations." })),
    panel("Validation rules", h("div", null, table([{ label: "Name", key: "name" }, { label: "Field", key: "field" }, { label: "Type", key: "rule_type" }, { label: "Params", render: r => JSON.stringify(r.params) },
      { label: "", render: r => can("sources:manage") ? h("button", { class: "btn sm danger", onClick: async () => { await api("/quality/rules/" + r.id, { method: "DELETE" }); quality(el); } }, "Delete") : "" }], rules, { empty: "Using built-in defaults (rent > 0, plausible area)." }),
      can("sources:manage") ? (() => { const n = h("input", { placeholder: "Rent upper bound" }), f = select(["rent", "area_sqft", "owner", "occupancy"], "rent"), t = select(["range", "required", "enum", "regex"], "range"), p = h("input", { placeholder: '{"min":1000,"max":500000}', style: "width:240px" });
        return h("div", { class: "row", style: "margin-top:12px" }, field("Name", n), field("Field", f), field("Type", t), field("Params JSON", p), h("button", { class: "btn", onClick: async () => { try { await api("/quality/rules", { method: "POST", body: { name: n.value, field: f.value, rule_type: t.value, params: p.value ? JSON.parse(p.value) : {} } }); quality(el); } catch (e) { toast(e.message, "err"); } } }, "Add rule")); })() : null)),
    panel("Score history", snaps.length ? h("div", { class: "chart" }, snaps.map(s => h("div", { class: "b", title: `${fmt.date(s.at)}: ${s.quality_score}`, style: `height:${s.quality_score}%` }))) : empty("Snapshots are saved after every import.")));
}
