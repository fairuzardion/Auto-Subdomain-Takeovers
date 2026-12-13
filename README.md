# Auto-Subdomain-Takeovers

JUST CLONE THIS REPOSITORY TO YOUR VPS, AND READ THE GUIDE TO USE (README.md)

A continuous monitoring bot that scans your domains for dangling subdomains
(CNAMEs pointing at cloud services or SaaS platforms that were never
claimed), confirms each candidate with real evidence instead of guessing,
and alerts you the moment a verified finding shows up.

Built on top of `subfinder`, `httpx`, and `nuclei`, with its own fingerprint
verification layer running in parallel as a second, independent check.

Use this only on domains you are authorized to test: an official bug bounty
program, or infrastructure you own or have explicit written permission to
scan. Scanning domains outside your scope can be illegal.

## How it works

```
run.sh (runs forever, cycles through every domain in config/domains.txt)
  └─ monitor.sh <domain>        one scan cycle for one domain
       subfinder -d domain -silent
         │
         ├─ httpx -json -cname  →  check_takeover.py     [branch A]
         │     matches CNAME against fingerprints.json, then verifies
         │     with a real DNS lookup and a real HTTP request before
         │     calling anything a finding
         │
         └─ httpx (live hosts)  →  nuclei -t takeovers/  →  nuclei_relay.py  [branch B]
               independent second opinion using nuclei's own
               takeover templates and matchers
```

Both branches start consuming subfinder's output as soon as it appears,
they do not wait for subfinder to finish enumerating. Confirmed findings
from either branch are deduplicated through a shared SQLite table, so the
same host never triggers a duplicate alert.

## Why findings are not just "CNAME looks suspicious"

Having a CNAME that points to `*.github.io` or `*.herokuapp.com` is not
proof of anything by itself, it only means the subdomain *could* be
vulnerable. Before anything is reported, the bot:

1. Matches the CNAME against the known vulnerable-service patterns in
   `scripts/fingerprints.json` (50+ providers).
2. Re-resolves the CNAME target to check whether it's NXDOMAIN.
3. Sends an actual HTTP request to the host and searches the response
   body for the provider's specific "this resource is unclaimed" text.
4. Only flags it once there's real evidence: either a fingerprint match,
   or an NXDOMAIN on a provider where that alone is reliable.

Every confirmed finding is tagged with a confidence level (`high` or
`medium`) and a rough severity hint, so you can triage quickly instead of
chasing every CNAME that merely looks interesting.

## Requirements

- Linux server (tested on Ubuntu/Debian), always-on if you want 24/7
  monitoring
- `sudo` access (only needed once, to install Go and set up the systemd
  service)
- A webhook or bot token for at least one of: Discord, Slack, Telegram

## Installation

```bash
unzip subdomain-monitor.zip
cd subdomain-monitor
chmod +x setup.sh
./setup.sh
```

`setup.sh` installs Go (if missing), the ProjectDiscovery tools
(`subfinder`, `httpx`, `nuclei`, plus the latest templates), and the Python
dependencies (`requests`, `dnspython`).

## Configuration

**1. Notification channels and timing** — `config/config.env` is created
automatically from the example file on first setup:

```bash
cp config/config.env.example config/config.env
```

```
DISCORD_WEBHOOK_URL=...
SLACK_WEBHOOK_URL=...
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...

SLEEP_INTERVAL=1800        # seconds between full cycles
MAX_PARALLEL_DOMAINS=1     # scan multiple domains at once if >1
CHECK_CONCURRENCY=15       # parallel fingerprint verifications
HTTPX_THREADS=100
HTTPX_TIMEOUT=8
```

You only need to fill in one notification channel, but all configured
channels will receive every alert.

**2. Target domains** — `config/domains.txt`, one root domain per line,
limited to domains inside your authorized scope.

## Running it

**Foreground, for a first test run:**

```bash
./run.sh
```

**Background, keeps running after the terminal closes (but dies on a
server reboot):**

```bash
nohup ./run.sh >> data/nohup.log 2>&1 &
```

**Recommended: systemd service, survives crashes and reboots**

```bash
sudo ./install_service.sh
```

This detects the folder path and the current user automatically, writes a
unit file, and starts the service right away. From then on:

- A crash gets restarted automatically (`Restart=always`, no retry limit)
- A server reboot brings the bot back up on its own
- Logs stream live with `journalctl -u subdomain-monitor -f`

Useful commands once the service is installed:

```bash
sudo systemctl status  subdomain-monitor
sudo systemctl stop    subdomain-monitor
sudo systemctl start   subdomain-monitor
sudo systemctl restart subdomain-monitor
sudo systemctl disable subdomain-monitor   # turn off auto-start on boot
```

To remove the service entirely:

```bash
sudo ./uninstall_service.sh
```

## Alerts

- Bot started
- Bot stopped (Ctrl+C, `systemctl stop`, etc.)
- A domain's scan failed or crashed (the bot keeps going regardless)
- A takeover candidate was confirmed, including host, CNAME, matched
  service, confidence, severity, and the exact evidence found

Every confirmed finding is also appended to `data/findings.jsonl`, a
plain newline-delimited JSON log, so you can pipe it into your own
tooling, a spreadsheet, or a dashboard without touching the SQLite file.

## Tuning detection speed vs. load

- `CHECK_CONCURRENCY` controls how many hosts get HTTP-verified at the
  same time per domain scan. Raise it on a larger server, lower it if
  you're worried about hammering targets or tripping rate limits.
- `MAX_PARALLEL_DOMAINS` lets multiple domains in `domains.txt` get
  scanned concurrently instead of one after another. Useful once you're
  watching a long list of programs.
- `HTTPX_THREADS` and `HTTPX_TIMEOUT` tune the enumeration/liveness
  check stage, independent of the fingerprint verification stage above.

## Adding a new vulnerable service

Edit `scripts/fingerprints.json` and add an entry:

```json
{
  "name": "ServiceName",
  "cname_suffix": [".example-provider.com"],
  "fingerprint": ["text shown when the resource is unclaimed"],
  "nxdomain_ok": true,
  "severity": "medium"
}
```

- `cname_suffix` — one or more CNAME target patterns to match against
- `fingerprint` — body text that only appears when nobody owns the
  resource yet (used as proof, not the CNAME pattern alone)
- `nxdomain_ok` — set to `true` if a plain NXDOMAIN on this provider's
  target is reliable enough on its own, without needing the HTTP check
- `severity` — rough triage hint (`high`, `medium`, `low`)

## Folder structure

```
subdomain-monitor/
├── setup.sh                          installs every dependency
├── run.sh                            main 24/7 loop
├── monitor.sh                        one scan cycle for one domain
├── install_service.sh                sets up the systemd service
├── uninstall_service.sh              removes the systemd service
├── config/
│   ├── config.env.example
│   └── domains.txt.example
├── scripts/
│   ├── notify.py                     Discord / Slack / Telegram dispatch
│   ├── check_takeover.py             CNAME matching + concurrent verification
│   ├── nuclei_relay.py               relays confirmed nuclei takeover hits
│   └── fingerprints.json             vulnerable-service database
├── data/                             logs, sqlite dedup db, findings.jsonl
└── subdomain-monitor.service.example optional manual systemd unit
```

## Responsible use

This tool only detects and reports. It never attempts to claim, register,
or otherwise take control of anything it finds, that step is yours to do
manually, through the appropriate program's disclosure process, and only
within your authorized scope. Treat every finding as something to report
responsibly, not to exploit.
