import { api, can } from "./api.js";
import { barChart, chip, download, empty, fmt, h, field, meter, modal, mount, panel, select, table, tabs, toast } from "./ui.js";

const kpi = (label, value, cls = "") => h("div", { class: "kpi " + cls }, h("div", { class: "l" }, label), h("div", { class: "v" }, value));

export async function dashboard(el) {
  const [ov, trends, dist, pf, srcs] = await Promise.all([api("/analytics/overview"), api("/analytics/conflict-trends"), api("/analytics/rent-distribution"), api("/analytics/portfolio"), api("/analytics/source-comparison")]);
  const q = ov.quality, sev = ov.open_by_severity;
  const onboarding = q.properties === 0 ? panel("Welcome — get started in 3 steps", h("ol", null,
    h("li", null, can("sources:manage") ? h("a", { href: "#/sources" }, "Add a data source") : "Ask an admin to add a data source", " (optional: a webhook or REST API)"),
    h("li", null, h("a", { href: "#/imports" }, "Import a CSV/Excel file"), " — start with data/sample/property_sources.csv"),
    h("li", null, h("a", { href: "#/conflicts" }, "Review conflicts"), " and ", h("a", { href: "#/documents" }, "upload lease PDFs"), " as evidence"))) : null;
  mount(el, onboarding, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Dashboard"), h("p", null, "Trust, conflicts and coverage across your property data."))),
    h("div", { class: "grid g4", style: "margin-bottom:16px" },
      kpi("Quality score", q.quality_score, q.quality_score < 60 ? "bad" : q.quality_score < 80 ? "warn" : ""), kpi("Properties", q.properties), kpi("Verified properties", `${q.verified_properties}/${q.properties}`),
      kpi("Open conflicts", ov.open_conflicts, ov.open_conflicts ? "warn" : ""), kpi("Critical / high", `${sev.critical} / ${sev.high}`, sev.critical ? "bad" : ""), kpi("Pending approvals", ov.pending_approvals),
      kpi("Duplicates to review", q.pending_duplicates), kpi("Anomalies", ov.anomalies), kpi("Open review tasks", ov.pending_tasks), kpi("Import success rate", ov.import_success_rate == null ? "—" : fmt.pct(ov.import_success_rate)),
      kpi("Stale properties", q.stale_properties, q.stale_properties ? "warn" : ""), kpi("Documents", ov.documents)),
    h("div", { class: "grid g2" },
      panel("Conflicts opened vs resolved (30 days)", barChart(trends, { value: d => d.opened, value2: d => d.resolved, label: d => d.date }), h("span", { class: "muted small" }, "teal = opened")),
      panel("Quality dimensions", h("div", { class: "grid" }, [["Completeness", q.completeness], ["Freshness", q.freshness], ["Consistency", q.consistency], ["Validity", q.validity]].map(([l, v]) => h("div", null, h("div", { class: "row c" }, l, h("span", { class: "spacer" }), h("b", null, fmt.pct(v))), meter(v, v < .6 ? "bad" : v < .8 ? "warn" : "")))))),
    h("div", { class: "grid g2" },
      panel("Trusted rent distribution", dist.length ? barChart(dist, { value: d => d.count, label: d => `${fmt.money(d.from)}–${fmt.money(d.to)}` }) : empty("No trusted rent values yet — resolve conflicts to create them."),
        dist.length ? h("span", { class: "muted small" }, `${fmt.money(dist[0].from)} → ${fmt.money(dist.at(-1).to)}`) : null),
      panel("By city", table([{ label: "City", key: "city" }, { label: "Props", key: "properties", num: true }, { label: "Avg rent", num: true, render: r => fmt.money(r.avg_rent) }, { label: "Occupancy", num: true, render: r => fmt.pct(r.occupancy_rate) }], pf.cities))),
    panel("Source comparison (raw observations)", table([{ label: "Source", key: "source" }, { label: "Records", key: "records", num: true }, { label: "Avg rent", num: true, render: r => fmt.money(r.avg_rent) }, { label: "Rent / sq ft", num: true, render: r => fmt.num(r.avg_rent_per_sqft) }, { label: "Authority", key: "authority", num: true }, { label: "In conflicts", key: "conflicts", num: true }], srcs)));
}

export async function properties(el) {
  const state = { q: "", city: "", verified: "", has_conflict: "", page: 1, sort: "address" };
  const cities = await api("/properties/cities");
  const list = h("div");
  const load = async () => {
    const r = await api("/properties", { params: { ...state, size: 20 } });
    mount(list, table([{ label: "Address", key: "address" }, { label: "City", key: "city" }, { label: "Trusted rent", render: x => x.golden.rent || "—" }, { label: "Area", render: x => x.golden.area_sqft || "—" },
      { label: "Records", key: "records", num: true }, { label: "Conflicts", render: x => x.open_conflicts ? chip(x.open_conflicts + " open", "medium") : "—" }, { label: "Status", render: x => x.verified ? chip("verified") : chip("unverified", "unverified") }],
      r.items, { onRow: x => { location.hash = "#/property/" + x.id; }, empty: "No properties match. Import a file to get started." }),
      h("div", { class: "row c", style: "padding:10px 14px" }, h("span", { class: "muted" }, `${r.total} properties`), h("span", { class: "spacer" }),
        h("button", { class: "btn sm", disabled: state.page <= 1, onClick: () => { state.page--; load(); } }, "‹ Prev"), h("span", null, `Page ${state.page}`), h("button", { class: "btn sm", disabled: state.page * 20 >= r.total, onClick: () => { state.page++; load(); } }, "Next ›")));
  };
  const q = h("input", { placeholder: "Search address…", "aria-label": "Search address", onInput: e => { state.q = e.target.value; state.page = 1; clearTimeout(q._t); q._t = setTimeout(load, 250); } });
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Properties"), h("p", null, "One master record per real-world property."))),
    h("section", { class: "panel" }, h("header", null, h("div", { class: "row c" }, q,
      select([["", "All cities"], ...cities.map(c => [c, c])], "", { onChange: e => { state.city = e.target.value; state.page = 1; load(); }, "aria-label": "City" }),
      select([["", "Any status"], ["true", "Verified"], ["false", "Unverified"]], "", { onChange: e => { state.verified = e.target.value; state.page = 1; load(); }, "aria-label": "Verified" }),
      select([["", "Any conflicts"], ["true", "Has open conflicts"], ["false", "No conflicts"]], "", { onChange: e => { state.has_conflict = e.target.value; state.page = 1; load(); }, "aria-label": "Conflicts" }),
      select([["address", "Sort: address"], ["city", "Sort: city"], ["newest", "Sort: newest"]], "address", { onChange: e => { state.sort = e.target.value; load(); }, "aria-label": "Sort" }))), list));
  load();
}

export async function propertyDetail(el, id) {
  const [d, timeline, lin] = await Promise.all([api("/properties/" + id), api(`/properties/${id}/timeline`), api("/governance/lineage/" + id).catch(() => null)]);
  const fields = ["rent", "area_sqft", "occupancy", "owner", "property_type"];
  const gmap = Object.fromEntries(d.golden_fields.map(g => [g.field, g]));
  const ledger = h("div", { class: "ledger" }, fields.map(f => {
    const g = gmap[f], c = d.conflicts.find(x => x.field === f && ["open", "needs_approval"].includes(x.status));
    return [h("div", { class: "k" }, f.replace("_", " ")),
      h("div", { class: "val " + (g ? (g.method === "manual_resolution" ? "manual" : g.method === "source_agreement" ? "agree" : "single") : "") }, g ? g.value : c ? h("span", { class: "muted" }, "Disputed — awaiting decision") : h("span", { class: "muted" }, "No data")),
      h("div", { class: "src small" }, g ? [chip(g.method, g.method), " ", g.source || "", g.resolved_at ? " · decided " + fmt.day(g.resolved_at) : "", g ? ` · conf ${Math.round(g.confidence * 100)}%` : ""] : c ? h("a", { href: "#/conflicts" }, chip(c.severity) , " resolve →") : "")];
  }));
  mount(el, h("div", { class: "page-head" }, h("div", null, h("a", { href: "#/properties" }, "← Properties"), h("h1", null, d.address), h("p", null, d.city, " ", d.verified ? chip("verified") : chip("unverified", "unverified"))),
    can("rag:query") ? h("button", { class: "btn", onClick: () => { sessionStorage.setItem("pi_ask_property", id); location.hash = "#/assistant"; } }, "Ask AI about this property") : null),
    panel("Trusted values & provenance", ledger),
    panel(`Source records (${d.records.length})`, table([{ label: "Source", key: "source" }, { label: "Rent", render: r => r.rent != null ? `${r.currency} ${fmt.num(r.rent)}` : "—", num: true }, { label: "Area", render: r => fmt.num(r.area_sqft), num: true },
      { label: "Occupancy", key: "occupancy" }, { label: "Owner", key: "owner" }, { label: "Type", key: "property_type" }, { label: "Observed", render: r => fmt.day(r.observed_at) }, { label: "Evidence", render: r => r.document_id ? chip("document", "valid") : "" }], d.records)),
    h("div", { class: "grid g2" },
      panel("Conflicts", table([{ label: "Field", key: "field" }, { label: "Severity", render: r => chip(r.severity) }, { label: "Status", render: r => chip(r.status) }, { label: "Resolved to", key: "resolved_value" }], d.conflicts, { empty: "No conflicts." })),
      panel("Documents", table([{ label: "Name", key: "name" }, { label: "Type", key: "doc_type" }], d.documents, { empty: "No linked documents." }))),
    panel("Observation timeline", table([{ label: "When", render: r => fmt.day(r.at) }, { label: "Source", key: "source" }, { label: "Rent", num: true, render: r => r.rent != null ? fmt.num(r.rent) : "—" }, { label: "Area", num: true, render: r => fmt.num(r.area_sqft) }, { label: "Occupancy", key: "occupancy" }], timeline)),
    lin ? panel("Lineage (where each record came from)", table([{ label: "Source", key: "source" }, { label: "Import file", key: "import_job" }, { label: "Row", key: "row", num: true }, { label: "Ingested", render: r => fmt.date(r.ingested_at) }], lin.records)) : null,
    d.merge_history.length ? panel("Merge history", table([{ label: "When", render: r => fmt.date(r.created_at) }, { label: "Role", render: r => r.survivor_id === id ? "survivor" : "merged away" }, { label: "Reversed", render: r => r.reversed ? "yes" : "no" }], d.merge_history)) : null);
}

export async function imports(el) {
  const jobsBox = h("div"), wizard = h("div");
  const loadJobs = async () => {
    const r = await api("/imports", { params: { size: 15 } });
    mount(jobsBox, table([{ label: "File", key: "filename" }, { label: "Status", render: x => chip(x.status) }, { label: "Rows", render: x => `${x.rows_ok} ok / ${x.rows_failed} failed / ${x.rows_total}`, num: true },
      { label: "Started", render: x => fmt.date(x.created_at) }, { label: "", render: x => h("div", { class: "row" }, h("button", { class: "btn sm", onClick: () => showJob(x.id) }, "Details"),
        ["running", "queued"].includes(x.status) && can("imports:manage") ? h("button", { class: "btn sm", onClick: async () => { await api(`/imports/${x.id}/cancel`, { method: "POST" }); loadJobs(); } }, "Cancel") : null,
        ["failed", "cancelled"].includes(x.status) && can("imports:manage") ? h("button", { class: "btn sm", onClick: async () => { await api(`/imports/${x.id}/retry`, { method: "POST" }); toast("Retrying (resumes from last committed batch)", "ok"); setTimeout(loadJobs, 600); } }, "Retry") : null,
        ["completed", "completed_with_errors"].includes(x.status) && can("imports:manage") ? h("button", { class: "btn sm danger", onClick: async () => { if (confirm("Remove every record created by this import?")) { await api(`/imports/${x.id}/rollback`, { method: "POST" }); loadJobs(); } } }, "Roll back") : null) }], r.items));
  };
  const showJob = async id => {
    const j = await api("/imports/" + id);
    modal("Import " + j.filename, h("div", null, h("div", { class: "row c" }, chip(j.status), h("span", { class: "mono small muted" }, "id: " + j.id), h("span", null, `${j.rows_ok} imported · ${j.rows_failed} rejected · ${j.rows_total} rows · retries ${j.retries}`)),
      j.fatal_error ? h("p", { class: "chip failed" }, j.fatal_error) : null,
      j.rows_failed ? [h("h3", { style: "margin:14px 0 6px" }, "Rejected rows"), table([{ label: "Row", key: "row", num: true }, { label: "Problem", render: e => e.errors.map(x => `${x.field}: ${x.message}`).join("; ") }], j.error_report),
        h("button", { class: "btn sm", onClick: async () => download(await api(`/imports/${id}/errors.csv`.replace("/api/v1", ""), { blob: true }), `import_${id}_errors.csv`) }, "Download error report")] : null));
  };
  const sources = can("sources:read") ? await api("/sources") : [];
  const startWizard = async file => {
    const fd = new FormData(); fd.append("file", file);
    let pv;
    try { pv = await api("/imports/preview", { method: "POST", form: fd }); } catch (e) {
      if (e.status === 409 && confirm(e.message + "\n\nImport it again anyway?")) { fd.append("force", "true"); pv = await api("/imports/preview", { method: "POST", form: fd }); } else throw e;
    }
    const map = { ...pv.suggested_mapping }; const strict = h("input", { type: "checkbox" }); const src = select([["", "Auto (by file / 'source' column)"], ...sources.map(s => [s.id, s.name])], "");
    mount(wizard, panel(`Step 2 — check column mapping for ${pv.job.filename} (${pv.job.rows_total} rows)`, h("div", null,
      h("div", { class: "grid g3" }, pv.targets.map(t => field(t + (pv.required.includes(t) ? " *" : ""), select([["", "— not mapped —"], ...pv.columns.map(c => [c, c])], map[t] || "", { onChange: e => { if (e.target.value) map[t] = e.target.value; else delete map[t]; } })))),
      h("h3", { style: "margin:14px 0 6px" }, "Preview"), table(pv.columns.map(c => ({ label: c, render: r => r[c] })), pv.sample_rows),
      h("div", { class: "row c", style: "margin-top:12px" }, field("Source", src), h("label", { class: "row c" }, strict, "Strict: import nothing if any row is invalid"), h("span", { class: "spacer" }),
        h("button", { class: "btn", onClick: () => mount(wizard) }, "Cancel"),
        h("button", { class: "btn primary", onClick: async () => {
          const j = await api(`/imports/${pv.job.id}/start`, { method: "POST", body: { mapping: map, source_id: src.value || null, strict: strict.checked } });
          mount(wizard); toast("Import started", "ok"); await loadJobs(); poll(j.id);
        } }, "Start import")))));
  };
  const poll = async id => { for (let i = 0; i < 60; i++) { await new Promise(r => setTimeout(r, 1000)); const j = await api("/imports/" + id); if (!["queued", "running"].includes(j.status)) { loadJobs(); toast(`Import ${j.status.replace(/_/g, " ")}: ${j.rows_ok} ok, ${j.rows_failed} rejected`, j.status === "failed" ? "err" : "ok"); return; } } };
  const fileIn = h("input", { type: "file", accept: ".csv,.xlsx,.json", "aria-label": "Choose file", onChange: async e => { if (e.target.files[0]) { try { await startWizard(e.target.files[0]); } catch (x) { toast(x.message, "err"); } e.target.value = ""; } } });
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Imports"), h("p", null, "CSV, Excel or JSON. Every row is validated; nothing is silently overwritten."))),
    can("imports:create") ? panel("Step 1 — upload a file", h("div", { class: "row c" }, fileIn, h("span", { class: "muted small" }, "Max 15 MB · .csv .xlsx .json · try data/sample/property_sources.csv"))) : null, wizard, panel("Recent imports", jobsBox));
  loadJobs();
}

export async function sources(el) {
  const box = h("div");
  const load = async () => {
    const rows = await api("/sources");
    mount(box, table([{ label: "Name", key: "name" }, { label: "Kind", render: s => chip(s.kind, "") }, { label: "Authority", key: "authority_rank", num: true }, { label: "Reliability", render: s => fmt.pct(s.reliability), num: true },
      { label: "Evidence", render: s => s.evidence_quality, num: true }, { label: "Schedule", render: s => s.schedule_minutes ? `every ${s.schedule_minutes} min` : "manual" }, { label: "", render: s => can("sources:manage") ? h("div", { class: "row" },
        ["rest_api", "database", "sftp"].includes(s.kind) ? [h("button", { class: "btn sm", onClick: async () => { try { const r = await api(`/sources/${s.id}/test`, { method: "POST" }); toast(`Connection OK: ${r.row_count} rows`, "ok"); } catch (e) { toast(e.message, "err"); } } }, "Test"),
          h("button", { class: "btn sm", onClick: async () => { try { await api(`/sources/${s.id}/run`, { method: "POST" }); toast("Import queued", "ok"); } catch (e) { toast(e.message, "err"); } } }, "Run now")] : null,
        h("button", { class: "btn sm", onClick: () => edit(s) }, "Tune trust")) : "" }], rows));
  };
  const edit = s => { const a = h("input", { type: "number", min: 0, max: 100, value: s.authority_rank }), r = h("input", { type: "number", step: .05, min: 0, max: 1, value: s.reliability }), e = h("input", { type: "number", step: .05, min: 0, max: 1, value: s.evidence_quality });
    const m = modal("Trust settings — " + s.name, h("div", { class: "grid" }, field("Authority rank (0-100): how much this source is trusted in a dispute", a), field("Reliability prior (0-1)", r), field("Evidence quality (0-1): contract/document-backed = high", e),
      h("button", { class: "btn primary", onClick: async () => { await api("/sources/" + s.id, { method: "PATCH", body: { authority_rank: +a.value, reliability: +r.value, evidence_quality: +e.value } }); m.close(); load(); toast("Saved", "ok"); } }, "Save"))); };
  const nm = h("input", { placeholder: "Partner API" }), kind = select(["rest_api", "webhook", "database", "sftp", "csv", "excel", "pdf"], "rest_api"), cfg = h("textarea", { placeholder: '{"url":"https://api.partner.com/properties","rows_key":"data","auth_token":"..."}' });
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Data sources"), h("p", null, "Each source has an authority and reliability that feed conflict recommendations. Credentials are encrypted at rest and never shown again."))),
    panel("Sources", box),
    can("sources:manage") ? panel("Add a source", h("div", { class: "grid" }, h("div", { class: "row" }, field("Name", nm), field("Kind", kind)), field("Connector config (JSON; webhook sources get a signing secret automatically)", cfg),
      h("div", null, h("button", { class: "btn primary", onClick: async () => {
        try { const body = { name: nm.value, kind: kind.value, config: cfg.value.trim() ? JSON.parse(cfg.value) : null }; const r = await api("/sources", { method: "POST", body });
          if (r.webhook_secret) modal("Webhook created — copy the secret now", h("div", null, h("p", null, "POST signed JSON arrays to:"), h("div", { class: "pre" }, location.origin + r.webhook_url), h("p", null, "Header X-PropIntel-Signature = hex HMAC-SHA256(body, secret). Secret (shown once):"), h("div", { class: "pre" }, r.webhook_secret)));
          nm.value = ""; cfg.value = ""; load(); toast("Source added", "ok"); } catch (e) { toast(e.message, "err"); }
      } }, "Add source")))) : null);
  load();
}
