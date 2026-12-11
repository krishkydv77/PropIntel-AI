"""Regenerates docs/API.md from the live OpenAPI schema:  python scripts/gen_api_docs.py"""
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.main import app  # noqa: E402

spec = app.openapi()
groups = defaultdict(list)
for path, ops in spec["paths"].items():
    for method, op in ops.items():
        groups[(op.get("tags") or ["Other"])[0]].append((path, method.upper(), op.get("summary", "")))
lines = ["# API reference (auto-generated)", "", "Interactive docs: `http://localhost:8000/docs` (disabled when ENVIRONMENT=production).", "All `/api/v1/*` routes except auth, public webhooks and health need `Authorization: Bearer <access token>`.", ""]
for tag in sorted(groups):
    lines += [f"## {tag}", "", "| Method | Path |", "|---|---|"] + [f"| {m} | `{p}` |" for p, m, _ in sorted(groups[tag])] + [""]
Path(__file__).resolve().parents[2].joinpath("docs", "API.md").write_text("\n".join(lines))
print(sum(len(v) for v in groups.values()), "endpoints documented")
