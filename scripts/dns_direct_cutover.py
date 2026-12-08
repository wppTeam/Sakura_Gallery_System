#!/usr/bin/env python3
"""备案后 DNS 直连切换：apex/www CNAME(tunnel) ↔ A DNS-only(源站)。

    backend/.venv/bin/python scripts/dns_direct_cutover.py --apply
    backend/.venv/bin/python scripts/dns_direct_cutover.py --rollback

凭据读 .tmp/deploy/cf_dns.env（CF_DNS_TOKEN/CF_ZONE_ID）。切换前先把 TTL 降到 60。
回滚 = 恢复 CNAME 到 cfargotunnel（tunnel 容器需仍在运行）。
"""

from __future__ import annotations

import argparse
import os
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORIGIN_IP = os.environ.get("CUTOVER_IP", "152.136.121.153")
TUNNEL_CNAME = "a835caea-15e1-4551-9a7b-69f2cb85726c.cfargotunnel.com"


def load_env() -> tuple[str, str]:
    env = ROOT / ".tmp" / "deploy" / "cf_dns.env"
    vals = {}
    for line in env.read_text().splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip()
    return vals["CF_DNS_TOKEN"], vals["CF_ZONE_ID"]


def api(token: str, method: str, path: str, body=None):
    req = urllib.request.Request(
        "https://api.cloudflare.com/client/v4" + path,
        method=method,
        data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    return json.loads(urllib.request.urlopen(req, timeout=20).read())


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--apply", action="store_true")
    g.add_argument("--rollback", action="store_true")
    g.add_argument("--show", action="store_true")
    args = ap.parse_args()
    token, zone = load_env()
    records = api(token, "GET", f"/zones/{zone}/dns_records?per_page=100")["result"]
    targets = [r for r in records if r["name"] in ("buct-sakura.cn", "www.buct-sakura.cn")]
    for r in targets:
        print(f"{r['name']} {r['type']} {r['content']} proxied={r['proxied']} ttl={r['ttl']}")
    if args.show:
        return 0
    for r in targets:
        if args.apply:
            body = {"type": "A", "name": r["name"], "content": ORIGIN_IP, "ttl": 60, "proxied": False}
        else:
            body = {"type": "CNAME", "name": r["name"], "content": TUNNEL_CNAME, "ttl": 1, "proxied": True}
        res = api(token, "PUT", f"/zones/{zone}/dns_records/{r['id']}", body)
        print(("OK " if res.get("success") else "FAIL ") + r["name"], res.get("errors") or "")
    return 0


if __name__ == "__main__":
    sys.exit(main())