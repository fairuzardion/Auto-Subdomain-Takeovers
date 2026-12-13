#!/usr/bin/env python3
"""
check_takeover.py

Reads httpx JSON lines from stdin (streaming, no waiting for EOF) and for every
host with a CNAME:
  1. match the CNAME against fingerprints.json
  2. re-resolve the CNAME target to see if it's NXDOMAIN
  3. fire an actual HTTP request at the host and look for the provider's
     "unclaimed resource" string in the body - this is what turns a guess
     into evidence
  4. only once there's real evidence (fingerprint hit, or NXDOMAIN on a
     provider where that alone is reliable) does it get deduped via sqlite
     and pushed out as an alert

Verification runs on a small thread pool so one slow/hanging host doesn't
stall the rest of the queue - useful once subfinder dumps a few thousand
candidates at once.

Usage:
    subfinder -d target.com -silent | httpx -silent -json -cname | \\
        python3 check_takeover.py --domain target.com --concurrency 20
"""
import sys
import os
import json
import sqlite3
import argparse
import subprocess
import threading
import time
import random
from concurrent.futures import ThreadPoolExecutor

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
FINGERPRINTS_PATH = os.path.join(SCRIPT_DIR, "fingerprints.json")
DATA_DIR = os.path.join(SCRIPT_DIR, "..", "data")
DB_PATH = os.path.join(DATA_DIR, "seen.db")
FINDINGS_LOG = os.path.join(DATA_DIR, "findings.jsonl")

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
]

try:
    import requests
except ImportError:
    print("[check_takeover] 'requests' not installed, run setup.sh first.", file=sys.stderr)
    sys.exit(1)

try:
    import dns.resolver
    HAVE_DNSPYTHON = True
except ImportError:
    HAVE_DNSPYTHON = False

db_lock = threading.Lock()


def load_fingerprints():
    with open(FINGERPRINTS_PATH) as f:
        return json.load(f)["services"]


def init_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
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
    with db_lock:
        cur = conn.execute("SELECT 1 FROM findings WHERE host = ?", (host,))
        return cur.fetchone() is not None


def record_finding(conn, host, service, evidence, confidence, severity):
    now = int(time.time())
    with db_lock:
        conn.execute(
            """INSERT INTO findings (host, service, evidence, confidence, severity, first_seen, last_seen)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(host) DO UPDATE SET last_seen=excluded.last_seen""",
            (host, service, evidence, confidence, severity, now, now),
        )
        conn.commit()


def append_jsonl(record):
    with db_lock:
        with open(FINDINGS_LOG, "a") as f:
            f.write(json.dumps(record) + "\n")


def match_service(cname, services):
    if not cname:
        return None
    cname_l = cname.lower().rstrip(".")
    for svc in services:
        if any(cname_l.endswith(suf) for suf in svc["cname_suffix"]):
            return svc
    return None


def resolve_cname_status(cname):
    if not HAVE_DNSPYTHON or not cname:
        return "unknown"
    try:
        dns.resolver.resolve(cname.rstrip("."), "A")
        return "resolves"
    except dns.resolver.NXDOMAIN:
        return "nxdomain"
    except Exception:
        return "unknown"


def verify_http_fingerprint(host, svc, timeout, retries):
    """Actually hit the host and look for the unclaimed-resource string."""
    for scheme in ("https", "http"):
        for attempt in range(retries):
            try:
                resp = requests.get(
                    f"{scheme}://{host}",
                    timeout=timeout,
                    allow_redirects=True,
                    verify=False,
                    headers={"User-Agent": random.choice(USER_AGENTS)},
                )
                body_l = resp.text.lower()
                for fp in svc["fingerprint"]:
                    if fp.lower() in body_l:
                        return fp
                break  # got a response, no match, no point retrying this scheme
            except requests.exceptions.RequestException:
                if attempt < retries - 1:
                    time.sleep(0.5 * (attempt + 1))
                continue
    return None


def send_discord_alert(host, cname, svc, evidence, confidence, domain):
    payload = {
        "title": "Subdomain takeover candidate confirmed",
        "color": 15158332 if confidence == "high" else 15105570,
        "fields": [
            {"name": "Host", "value": f"`{host}`", "inline": False},
            {"name": "Root domain", "value": domain, "inline": True},
            {"name": "Service", "value": svc["name"], "inline": True},
            {"name": "Confidence", "value": confidence, "inline": True},
            {"name": "Severity", "value": svc.get("severity", "unknown"), "inline": True},
            {"name": "CNAME", "value": f"`{cname}`", "inline": False},
            {"name": "Evidence", "value": evidence, "inline": False},
        ],
        "footer": {"text": "Verified via HTTP fingerprint / DNS NXDOMAIN, not raw CNAME matching"},
    }
    try:
        subprocess.run(
            ["python3", os.path.join(SCRIPT_DIR, "notify.py"), "--embed", "-"],
            input=json.dumps(payload).encode(),
            timeout=20,
        )
    except Exception as e:
        print(f"[check_takeover] alert failed: {e}", file=sys.stderr)


def verify_and_alert(host, cname, svc, conn, domain, timeout, retries):
    """Runs on the worker pool - DNS + HTTP verification, then dedup + alert."""
    dns_status = resolve_cname_status(cname)

    confidence, evidence = None, None
    if dns_status == "nxdomain" and svc.get("nxdomain_ok"):
        confidence = "high"
        evidence = f"CNAME `{cname}` resolves to NXDOMAIN (target not yet claimed)"
    else:
        matched_fp = verify_http_fingerprint(host, svc, timeout, retries)
        if matched_fp:
            confidence = "high" if dns_status != "resolves" else "medium"
            evidence = f'Response body contains fingerprint: "{matched_fp}"'

    if not evidence:
        print(f"[check_takeover] {host} -> matched {svc['name']} pattern but no evidence, skipping (likely FP).", file=sys.stderr)
        return

    if already_alerted(conn, host):
        return

    print(f"[check_takeover] CONFIRMED [{confidence}]: {host} ({svc['name']}) - {evidence}", file=sys.stderr)
    record_finding(conn, host, svc["name"], evidence, confidence, svc.get("severity", "unknown"))
    append_jsonl({
        "host": host, "cname": cname, "service": svc["name"], "evidence": evidence,
        "confidence": confidence, "severity": svc.get("severity", "unknown"),
        "domain": domain, "ts": int(time.time()),
    })
    send_discord_alert(host, cname, svc, evidence, confidence, domain)


def process_line(line, services, conn, domain, pool, timeout, retries):
    line = line.strip()
    if not line:
        return
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return

    host = obj.get("host") or obj.get("input") or obj.get("url")
    cname = obj.get("cname")
    if isinstance(cname, list):
        cname = cname[0] if cname else None
    if not host or not cname:
        return

    svc = match_service(cname, services)
    if not svc or already_alerted(conn, host):
        return

    pool.submit(verify_and_alert, host, cname, svc, conn, domain, timeout, retries)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--domain", required=True, help="root domain being scanned (just for alert context)")
    ap.add_argument("--concurrency", type=int, default=15, help="parallel HTTP verifications")
    ap.add_argument("--timeout", type=int, default=10, help="per-request HTTP timeout in seconds")
    ap.add_argument("--retries", type=int, default=2, help="HTTP retries per scheme before giving up on a host")
    args = ap.parse_args()

    services = load_fingerprints()
    conn = init_db()

    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        for line in sys.stdin:
            process_line(line, services, conn, args.domain, pool, args.timeout, args.retries)
        # let in-flight verifications drain before exiting this stage of the pipe


if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    main()
