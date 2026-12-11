# Security policy
Report vulnerabilities privately to your security contact (do not open public issues). See `docs/SECURITY.md` for the design and **Known dependency advisories** below.

## Known dependency advisories (pip-audit, build date)
`chromadb 1.5.9` — 5 advisories (pre-auth code injection / missing tenant authorization) that concern the **Chroma HTTP server**. Embedded mode (default) does not expose that server. If you run Chroma in server mode: keep it on a private network, never publish its port, do not enable `trust_remote_code`, and track upstream fixes. `VECTOR_BACKEND=faiss` has no server component.
