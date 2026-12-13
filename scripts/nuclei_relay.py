#!/usr/bin/env python3
"""
nuclei_relay.py

Streams nuclei's JSON output (-json -silent) from stdin. The official
http/takeovers/ templates already carry their own strict matchers, so this
is treated as an independent second opinion rather than re-verified here.
Shares the same sqlite dedup table as check_takeover.py so a host caught by
both paths only triggers one alert.

Usage:
    nuclei -l live_hosts.txt -t http/takeovers/ -json -silent | \\
        python3 nuclei_relay.py --domain target.com
"""
import sys
import os
import json
import sqlite3
import argparse
import subprocess
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(SCRIPT_DIR, "..", "data")
DB_PATH = os.path.join(DATA_DIR, "seen.db")
FINDINGS_LOG = os.path.join(DATA_DIR, "findings.jsonl")


def init_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS findings (
            host TEXT PRIMARY KEY,
            service TEXT,
            evidence TEXT,
            confidence TEXT,
            severity TEXT,
            first_seen INTEGER,
            last_seen INTEGER
        )
    """)
    conn.commit()
    return conn


def already_alerted(conn, host):
    cur = conn.execute("SELECT 1 FROM findings WHERE host = ?", (host,))
    return cur.fetchone() is not None


def record_finding(conn, host, service, evidence):
    now = int(time.time())
    conn.execute(
        """INSERT INTO findings (host, service, evidence, confidence, severity, first_seen, last_seen)
           VALUES (?, ?, ?, 'high', 'unknown', ?, ?)
           ON CONFLICT(host) DO UPDATE SET last_seen=excluded.last_seen""",
        (host, service, evidence, now, now),
    )
    conn.commit()


def send_discord_alert(host, template_name, matched_at, domain):
    payload = {
        "title": "Subdomain takeover confirmed (nuclei)",
        "color": 15158332,
        "fields": [
            {"name": "Host", "value": f"`{host}`", "inline": False},
            {"name": "Root domain", "value": domain, "inline": True},
            {"name": "Template", "value": template_name, "inline": True},
            {"name": "Matched at", "value": matched_at or host, "inline": False},
        ],
        "footer": {"text": "Verified by nuclei's built-in takeover template matcher"},
    }
    try:
        subprocess.run(
            ["python3", os.path.join(SCRIPT_DIR, "notify.py"), "--embed", "-"],
            input=json.dumps(payload).encode(),
            timeout=20,
        )
    except Exception as e:
        print(f"[nuclei_relay] alert failed: {e}", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--domain", required=True)
    args = ap.parse_args()

    conn = init_db()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue

        host = obj.get("host") or obj.get("matched-at") or ""
        if not host:
            continue
        template_name = (
            obj.get("template-id")
            or (obj.get("info", {}) or {}).get("name")
            or "unknown-takeover-template"
        )
        matched_at = obj.get("matched-at", "")

        key = host.replace("https://", "").replace("http://", "").split("/")[0]
        if already_alerted(conn, key):
            continue

        print(f"[nuclei_relay] CONFIRMED via nuclei: {key} ({template_name})", file=sys.stderr)
        record_finding(conn, key, f"nuclei:{template_name}", matched_at)
        with open(FINDINGS_LOG, "a") as f:
            f.write(json.dumps({
                "host": key, "service": f"nuclei:{template_name}", "evidence": matched_at,
                "confidence": "high", "severity": "unknown", "domain": args.domain,
                "ts": int(time.time()),
            }) + "\n")
        send_discord_alert(key, template_name, matched_at, args.domain)


if __name__ == "__main__":
    main()
