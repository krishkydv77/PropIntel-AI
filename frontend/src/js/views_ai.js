import { api, can, session } from "./api.js";
import { chip, download, empty, fmt, h, field, meter, modal, mount, panel, select, table, tabs, toast } from "./ui.js";

export async function documents(el) {
  const box = h("div");
  const props = can("properties:read") ? (await api("/properties", { params: { size: 100 } })).items : [];
  const load = async () => {
    const r = await api("/documents", { params: { size: 25 } });
    mount(box, table([{ label: "Name", key: "name" }, { label: "Type", render: d => chip(d.doc_type, "") }, { label: "Pages", key: "pages", num: true }, { label: "OCR", render: d => d.ocr_used ? chip("ocr", "unverified") : "—" }, { label: "Status", render: d => chip(d.status) },
      { label: "Linked", render: d => d.property_id ? "✓" : d.suggested_property ? chip("suggested", "medium") : "—" }, { label: "Uploaded", render: d => fmt.date(d.created_at) }], r.items, { onRow: d => open(d.id), empty: "No documents yet. Upload a lease PDF (try data/sample/lease_main_street.pdf)." }));
  };
  const open = async id => {
    const d = await api("/documents/" + id);
    const m = modal(d.name + `  (v${d.version})`, h("div", null, h("div", { class: "row c" }, chip(d.doc_type, ""), chip(d.status), h("span", { class: "mono small muted" }, "id: " + d.id), d.ocr_used ? chip("OCR — values need human verification", "unverified") : null, h("span", { class: "spacer" }),
      h("button", { class: "btn sm", onClick: async () => download(await api(`/documents/${id}/file`, { blob: true }), d.name) }, "Download")),
      d.error ? h("p", { class: "chip failed" }, d.error) : null,
      h("h3", { style: "margin:14px 0 6px" }, "Extracted fields (each with its evidence text and page)"),
      table([{ label: "Field", key: "field" }, { label: "Value", render: e => h("b", null, e.value) }, { label: "Page", key: "page", num: true }, { label: "Conf.", num: true, render: e => Math.round(e.confidence * 100) + "%" }, { label: "Status", render: e => chip(e.status) },
        { label: "Evidence", render: e => h("span", { class: "small muted" }, e.message ? "⚠ " + e.message + " — " : "", "“…" + e.evidence + "…”") },
        { label: "", render: e => can("documents:write") ? h("div", { class: "row" }, e.status !== "verified" && e.status !== "invalid" ? h("button", { class: "btn sm", onClick: async () => { await api(`/documents/extractions/${e.id}/verify`, { method: "POST" }); m.close(); open(id); } }, "Verify") : null,
          h("button", { class: "btn sm", onClick: async () => { const v = prompt("Correct value for " + e.field, e.value); if (v) { try { await api(`/documents/extractions/${e.id}/correct`, { method: "POST", body: { value: v } }); m.close(); open(id); } catch (x) { toast(x.message, "err"); } } } }, "Correct")) : "" }], d.extractions || []),
      can("documents:write") ? h("div", { class: "row c", style: "margin-top:14px" }, field("Linked property", select([["", d.suggested_property ? `Suggested: ${d.suggested_property.address}` : "— none —"], ...props.map(p => [p.id, p.address])], d.property_id || "", { id: "lp" })),
        h("button", { class: "btn", onClick: async () => { const v = document.getElementById("lp").value || d.suggested_property?.property_id; if (!v) return toast("Pick a property", "err"); await api("/documents/" + id, { method: "PATCH", body: { property_id: v } }); toast("Linked", "ok"); m.close(); open(id); } }, "Link"),
        h("button", { class: "btn primary", onClick: async () => { try { await api(`/documents/${id}/publish`, { method: "POST" }); toast("Published as a high-trust source record — conflicts re-evaluated", "ok"); } catch (e) { toast(e.message, "err"); } } }, "Publish to property"),
        h("button", { class: "btn", onClick: async () => { await api(`/documents/${id}/reprocess`, { method: "POST" }); m.close(); open(id); } }, "Re-extract")) : null,
      h("div", { class: "small muted", style: "margin-top:8px" }, `${d.versions?.length || 1} version(s) · ${d.pages} page(s)`)));
  };
  const file = h("input", { type: "file", accept: ".pdf,.png,.jpg,.jpeg", "aria-label": "Choose document" }), prop = select([["", "No property yet"], ...props.map(p => [p.id, p.address])], "");
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Documents"), h("p", null, "PDF text is extracted with page evidence; scanned pages go through OCR and are never trusted until a person verifies them."))),
    can("documents:write") ? panel("Upload", h("div", { class: "row c" }, file, field("Link to", prop), h("button", { class: "btn primary", onClick: async () => {
      if (!file.files[0]) return toast("Choose a file", "err");
      const fd = new FormData(); fd.append("file", file.files[0]); if (prop.value) fd.append("property_id", prop.value);
      try { const d = await api("/documents", { method: "POST", form: fd }); toast("Processed: " + d.doc_type, "ok"); file.value = ""; load(); open(d.id); } catch (e) { toast(e.message, "err"); }
    } }, "Upload & extract"))) : null, panel("Library", box));
  load();
}

export async function assistant(el) {
  const st = { conv: null, kind: "" }; const pid = sessionStorage.getItem("pi_ask_property"); sessionStorage.removeItem("pi_ask_property");
  const [status, convs] = await Promise.all([api("/rag/status"), api("/rag/conversations")]);
  const log = h("div", { class: "chat" }), q = h("input", { placeholder: "e.g. What is the rent for 12 Main Street Apt 4?", style: "flex:1", "aria-label": "Question" });
  const addMsg = (cls, ...kids) => { const m = h("div", { class: "msg " + cls }, ...kids); log.append(m); log.scrollTop = log.scrollHeight; return m; };
  const send = async () => {
    const text = q.value.trim(); if (text.length < 3) return; q.value = ""; addMsg("u", text);
    const wait = addMsg("a", "Searching evidence…");
    try {
      const r = await api("/rag/ask", { method: "POST", body: { question: text, conversation_id: st.conv, filters: { ...(st.kind ? { kind: st.kind } : {}), ...(pid ? { property_id: pid } : {}) } } });
      st.conv = r.conversation_id; wait.remove();
      addMsg("a", h("div", { class: "row c" }, chip(r.mode, r.mode === "insufficient" ? "medium" : r.mode === "llm" ? "valid" : ""), r.provider ? h("span", { class: "small muted" }, `${r.provider} · ${r.tokens} tokens`) : null), r.answer,
        r.warnings.map(w => h("div", { class: "chip medium", style: "display:block;margin-top:6px;white-space:normal" }, "⚠ " + w)),
        r.citations.length ? h("div", { style: "margin-top:8px" }, h("b", { class: "small" }, "Evidence"), r.citations.map(c => h("div", { class: "cite" }, h("b", null, `[${c.id}] ${c.source}`), c.page ? ` · p.${c.page}` : "", ` · ${c.kind} · ${c.verification}`, c.stale ? " · STALE" : "", ` · score ${c.evidence_score}`, h("div", { class: "muted" }, c.excerpt)))) : null);
    } catch (e) { wait.remove(); addMsg("a", "Error: " + e.message); }
  };
  q.addEventListener("keydown", e => { if (e.key === "Enter") send(); });
  const exp = h("div"), eq = h("input", { placeholder: "Search evidence…", style: "flex:1" });
  const body = h("div"); const show = id => mount(body, id === "chat" ? chatView : id === "explore" ? exploreView : h("div"));
  const chatView = h("div", null, log, h("div", { class: "row c", style: "margin-top:10px" }, q, select([["", "All evidence"], ["document", "Documents only"], ["record", "Source records only"], ["conflict", "Conflicts only"]], "", { onChange: e => { st.kind = e.target.value; }, "aria-label": "Evidence filter" }), h("button", { class: "btn primary", onClick: send }, "Ask")));
  const exploreView = h("div", null, h("div", { class: "row c" }, eq, h("button", { class: "btn", onClick: async () => { const r = await api("/rag/search", { method: "POST", body: { question: eq.value, top_k: 10 } });
    mount(exp, table([{ label: "#", key: "id" }, { label: "Kind", key: "kind" }, { label: "Source", key: "source" }, { label: "Sem", render: r => r.semantic_rank ?? "—", num: true }, { label: "Key", render: r => r.keyword_rank ?? "—", num: true }, { label: "Rerank", key: "rerank", num: true }, { label: "Evidence", key: "evidence_score", num: true }, { label: "Excerpt", render: r => h("span", { class: "small" }, r.excerpt) }], r.results, { empty: "No evidence found." })); } }, "Search")), exp);
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "AI assistant"), h("p", null, pid ? "Scoped to the property you opened. " : "", "Answers cite evidence or say they can’t answer.")),
    h("div", { class: "row c" }, h("span", { class: "small muted" }, `${status.llm_mode} · vectors: ${status.vector_backend} (${status.vectors}) · embeddings: ${status.embedding}`),
      can("sources:manage") ? h("button", { class: "btn sm", title: "Rebuild all vectors (needed after changing VECTOR_BACKEND or EMBEDDING_BACKEND)", onClick: async () => { try { const r = await api("/rag/reindex", { method: "POST" }); toast(`Search index rebuilt: ${r.reindexed} chunks`, "ok"); assistant(el); } catch (e) { toast(e.message, "err"); } } }, "Rebuild search index") : null)),
    tabs([["chat", "Ask"], ["explore", "Evidence explorer"]], "chat", show), body);
  show("chat");
  addMsg("a", "Ask about rent, area, owners, occupancy, lease dates or conflicts. I answer only from your organization’s data.");
  if (convs.length) body.append(h("div", { class: "small muted", style: "margin-top:10px" }, `${convs.length} earlier conversation(s) stored.`));
}

export async function agents(el) {
  const cat = await api("/agents"), out = h("div"), runs = h("div");
  const show = r => modal(`${r.agent} — ${r.status}`, h("div", null, h("div", { class: "steps" }, (r.steps || []).map(s => h("span", { class: "step" }, chip(s.status), " ", s.node, ` · ${s.duration_ms}ms`, s.tokens ? ` · ${s.tokens} tok` : "", s.attempt > 1 ? ` · attempt ${s.attempt}` : ""))),
    r.error ? h("p", { class: "chip failed", style: "white-space:normal" }, `Failed at “${r.failed_node}”: ${r.error}`) : null,
    r.status === "awaiting_approval" ? h("p", null, "Waiting for a second person to approve in ", h("a", { href: "#/approvals" }, "Approvals"), ". Nothing has been changed yet.") : null,
    h("div", { class: "pre" }, JSON.stringify(r.result, null, 2)), r.status === "failed" ? h("button", { class: "btn primary", style: "margin-top:10px", onClick: async () => { const x = await api(`/agents/runs/${r.id}/resume`, { method: "POST" }); toast("Resumed from checkpoint", "ok"); loadRuns(); show(x); } }, "Resume from failed step") : null));
  const loadRuns = async () => { const r = await api("/agents/runs"); mount(runs, table([{ label: "Agent", key: "agent" }, { label: "Status", render: x => chip(x.status) }, { label: "Tokens", key: "total_tokens", num: true }, { label: "Started", render: x => fmt.date(x.created_at) }], r, { onRow: async x => show(await api("/agents/runs/" + x.id)), empty: "No runs yet." })); };
  const params = { property_analyst: ["question", "What is the occupancy of 44 Lake View Road?"], report_generation: ["kind", "conflict_analysis"], document_intelligence: ["document_id", ""] };
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "Agents"), h("p", null, "LangGraph workflows with persisted checkpoints, retries, and human approval before any bulk change."))),
    h("div", { class: "grid g3", style: "margin-bottom:16px" }, cat.map(a => { const p = params[a.name], inp = p ? h("input", { value: p[1], placeholder: p[0], "aria-label": p[0] }) : null;
      return h("section", { class: "panel", style: "margin:0" }, h("div", { class: "body" }, h("h3", null, a.title), h("p", { class: "muted small" }, a.description), h("div", { class: "steps" }, a.nodes.map(n => h("span", { class: "step" }, n))),
        a.requires_approval ? chip("needs approval", "medium") : null, inp, h("div", { style: "margin-top:8px" }, h("button", { class: "btn primary sm", disabled: !(can("agents:run") && can(a.permission)), onClick: async () => {
          try { const r = await api(`/agents/${a.name}/run`, { method: "POST", body: { params: p ? { [p[0]]: inp.value } : {} } }); show(r); loadRuns(); } catch (e) { toast(e.message, "err"); }
        } }, "Run"))));
    })), panel("Run history", runs));
  loadRuns();
}

export async function mcp(el) {
  const [tools, tokens] = await Promise.all([api("/mcp/tools"), api("/mcp/tokens")]);
  const box = h("div"), name = h("input", { placeholder: "claude-desktop" }), write = h("input", { type: "checkbox" });
  const drawTokens = t => mount(box, table([{ label: "Name", key: "name" }, { label: "Scopes", render: x => x.scopes.join(", ") }, { label: "Expires", render: x => fmt.day(x.expires_at) }, { label: "Status", render: x => x.revoked ? chip("revoked", "failed") : chip("active") },
    { label: "", render: x => !x.revoked ? h("button", { class: "btn sm danger", onClick: async () => { await api("/mcp/tokens/" + x.id, { method: "DELETE" }); mcp(el); } }, "Revoke") : "" }], t, { empty: "No tokens." }));
  mount(el, h("div", { class: "page-head" }, h("div", null, h("h1", null, "MCP & API tokens"), h("p", null, "Let Claude Desktop or any MCP client query your data — read-only by default, every call audited, writes need approval."))),
    panel("Create a token", h("div", { class: "row c" }, field("Name", name), h("label", { class: "row c" }, write, "Allow write tools (proposals still need human approval)"), h("button", { class: "btn primary", onClick: async () => {
      try { const t = await api("/mcp/tokens", { method: "POST", body: { name: name.value, write: write.checked } });
        modal("Copy your token now", h("div", null, h("div", { class: "pre" }, t.token), h("p", null, "Claude Desktop config (claude_desktop_config.json):"), h("div", { class: "pre" }, JSON.stringify({ mcpServers: { propintel: { command: "python", args: ["-m", "app.modules.mcp.server"], cwd: "<path-to>/PropIntel-AI/backend", env: { PROPINTEL_MCP_TOKEN: t.token } } } }, null, 2)))); mcp(el); } catch (e) { toast(e.message, "err"); }
    } }, "Create"))), panel("Your tokens", box), panel("Available tools", table([{ label: "Tool", render: t => h("span", { class: "mono" }, t.name) }, { label: "Description", key: "description" }, { label: "Write", render: t => t.write ? chip("write", "medium") : "read" }], tools)));
  drawTokens(tokens);
}
