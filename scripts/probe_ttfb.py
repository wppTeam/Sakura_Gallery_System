#!/usr/bin/env python3
"""性能巡检：按端点测量 TTFB / 总耗时的 p50/p95，双路对比定位延迟来源。

背景：站点延迟大头在「用户 → Cloudflare 边缘 → LAX Tunnel → 北京源站」的回环，
源站本地往往只有几十毫秒。本脚本同时测两条路径，便于量化网络回环占比、验证优化收益：

  * 公网路径（--base，默认 https://buct-sakura.cn）：任何机器可跑，代表真实用户。
  * 源站路径（--origin，如 http://127.0.0.1:18080）：仅在服务器上可跑，绕开 CF/Tunnel。

用法：
    python3 scripts/probe_ttfb.py                       # 只测公网，每端点 5 次
    python3 scripts/probe_ttfb.py -n 9 --threshold-ms 3000
    python3 scripts/probe_ttfb.py --origin http://127.0.0.1:18080   # 服务器上双路对比

公网 p95 超过 --threshold-ms（默认 3000）时退出码非 0，可接 cron 告警。
"""
from __future__ import annotations

import argparse
import socket
import statistics
import sys
import time
import urllib.request

DEFAULT_BASE = "https://buct-sakura.cn"
ENDPOINTS = [
    "/api/v1/photos/public?limit=20",
    "/api/v1/collections/light?per_period=4",
    "/api/v1/collections/spectrum",
    "/api/v1/collections/public?limit=8",
    "/api/v1/tags/public/popular?limit=12",
    "/api/v1/search?q=%E6%A8%B1%E8%8A%B1&mode=fast&limit=20",
]


def _prefer_ipv4() -> None:
    original = socket.getaddrinfo

    def _v4_first(host, port, family=0, type=0, proto=0, flags=0):  # noqa: ANN001
        infos = original(host, port, family, type, proto, flags)
        v4 = [i for i in infos if i[0] == socket.AF_INET]
        return v4 + [i for i in infos if i[0] != socket.AF_INET]

    socket.getaddrinfo = _v4_first


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round(pct / 100.0 * (len(ordered) - 1))))
    return ordered[idx]


def measure(url: str, timeout: int) -> tuple[float, float] | None:
    """返回 (ttfb_ms, total_ms)；urlopen 返回≈收到响应头（TTFB），read 完成≈总耗时。"""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; sakura-ttfb-probe/1.0)",
            "Accept": "*/*",
            "Accept-Encoding": "gzip",
        },
    )
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ttfb = (time.perf_counter() - start) * 1000.0
            resp.read()
            total = (time.perf_counter() - start) * 1000.0
        return ttfb, total
    except Exception as exc:  # noqa: BLE001
        print(f"    请求失败 {url}: {exc}")
        return None


def probe(base: str, label: str, samples: int, timeout: int) -> dict[str, list[float]]:
    print(f"== {label} {base}（每端点 {samples} 次）==")
    ttfbs: dict[str, list[float]] = {}
    for path in ENDPOINTS:
        runs = []
        for _ in range(samples):
            result = measure(base.rstrip("/") + path, timeout)
            if result is not None:
                runs.append(result)
        if not runs:
            print(f"  {path}: 全部失败")
            continue
        ttfb = [r[0] for r in runs]
        total = [r[1] for r in runs]
        ttfbs[path] = ttfb
        print(
            f"  {path}\n"
            f"    TTFB p50={_percentile(ttfb, 50):.0f}ms p95={_percentile(ttfb, 95):.0f}ms "
            f"| total p50={_percentile(total, 50):.0f}ms p95={_percentile(total, 95):.0f}ms"
        )
    return ttfbs


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--origin", default=None, help="源站本地地址（服务器上跑，如 http://127.0.0.1:18080）")
    parser.add_argument("-n", "--samples", type=int, default=5)
    parser.add_argument("--timeout", type=int, default=40)
    parser.add_argument("--threshold-ms", type=float, default=3000.0, help="公网 p95 告警阈值")
    args = parser.parse_args()
    _prefer_ipv4()

    public = probe(args.base, "公网（经 CF/Tunnel）", args.samples, args.timeout)
    if args.origin:
        probe(args.origin, "源站本地（绕开 CF）", args.samples, args.timeout)

    worst = max((max(v) for v in public.values()), default=0.0)
    p95s = [_percentile(v, 95) for v in public.values()]
    worst_p95 = max(p95s, default=0.0)
    print()
    print(f"公网最差端点 p95 = {worst_p95:.0f}ms（阈值 {args.threshold_ms:.0f}ms）")
    if worst_p95 > args.threshold_ms:
        print(f"ALERT: 公网 p95 超阈值（{worst_p95:.0f} > {args.threshold_ms:.0f}）")
        return 1
    print("OK: 公网延迟在阈值内")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())