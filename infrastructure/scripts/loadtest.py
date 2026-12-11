"""Small async load test:  python loadtest.py http://localhost:8000 [concurrency=20] [seconds=15]
Logs in as the demo admin, then hammers read endpoints + RAG questions and prints throughput, latency percentiles and error rate.
Start the API with RATE_LIMIT_ENABLED=false for meaningful numbers."""
import asyncio
import statistics
import sys
import time

import httpx

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
CONC, SECS = int(sys.argv[2]) if len(sys.argv) > 2 else 20, int(sys.argv[3]) if len(sys.argv) > 3 else 15
PATHS = [("GET", "/api/v1/properties?size=20", None), ("GET", "/api/v1/conflicts?size=20", None), ("GET", "/api/v1/analytics/overview", None),
         ("GET", "/api/v1/quality", None), ("POST", "/api/v1/rag/search", {"question": "rent of 44 Lake View Road"}), ("GET", "/health", None)]


async def worker(client, headers, deadline, lat, errs):
    i = 0
    while time.perf_counter() < deadline:
        m, p, body = PATHS[i % len(PATHS)]
        i += 1
        t = time.perf_counter()
        try:
            r = await client.request(m, BASE + p, headers=headers, json=body)
            ok = r.status_code < 400
        except httpx.HTTPError:
            ok = False
        lat.setdefault(p, []).append((time.perf_counter() - t) * 1000)
        if not ok:
            errs.append(p)


async def main():
    async with httpx.AsyncClient(timeout=30, limits=httpx.Limits(max_connections=CONC * 2)) as c:
        tok = (await c.post(BASE + "/api/v1/auth/login", json={"email": "admin@demo.example.com", "password": "Demo-Passw0rd!"})).json()["access_token"]
        h = {"Authorization": "Bearer " + tok}
        lat, errs = {}, []
        t0 = time.perf_counter()
        await asyncio.gather(*[worker(c, h, t0 + SECS, lat, errs) for _ in range(CONC)])
        el = time.perf_counter() - t0
    allv = sorted(x for v in lat.values() for x in v)
    q = lambda p: allv[min(len(allv) - 1, int(len(allv) * p))]
    print(f"{len(allv)} requests in {el:.1f}s with {CONC} concurrent clients -> {len(allv) / el:.0f} req/s, errors {len(errs)} ({100 * len(errs) / max(1, len(allv)):.2f}%)")
    print(f"latency ms: p50={q(.5):.0f} p95={q(.95):.0f} p99={q(.99):.0f} max={allv[-1]:.0f}")
    for p, v in lat.items():
        print(f"  {p:45s} n={len(v):5d} mean={statistics.mean(v):6.0f}ms")
asyncio.run(main())
