#!/usr/bin/env python3
"""
notify.py - push an alert to whichever channels are configured.

Usage:
    python3 notify.py --text "plain message"
    python3 notify.py --embed '{"title": "...", "fields": [...], "color": 15158332}'
    echo '{...}' | python3 notify.py --embed -

Reads from env (usually sourced from config/config.env):
    DISCORD_WEBHOOK_URL
    SLACK_WEBHOOK_URL
    TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID

Any combination can be set at once - the alert goes out to all of them.
If none are set, this just logs to stderr and exits non-zero.
"""
import os
import sys
import json
import argparse
import time
import urllib.request
import urllib.error

DEFAULT_USERNAME = "Subdomain Takeover Bot"


def env(name):
    return os.environ.get(name, "").strip()


def post_json(url, payload, headers=None, retries=3):
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json", **(headers or {})}
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=15) as resp:
                if resp.status in (200, 204):
                    return True
                print(f"[notify] unexpected status {resp.status} from {url}", file=sys.stderr)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                # rate limited, honor retry_after if the API sends one
                try:
                    retry_after = float(json.loads(e.read().decode()).get("retry_after", 2))
                except Exception:
                    retry_after = 2.0
                time.sleep(retry_after + 0.5)
                continue
            print(f"[notify] HTTPError {e.code} from {url}: {e}", file=sys.stderr)
        except Exception as e:
            print(f"[notify] send failed ({url}): {e}", file=sys.stderr)
        time.sleep(1.5 * attempt)
    return False


def embed_to_plain_text(embed):
    """Flatten a Discord-style embed into readable text for Slack/Telegram."""
    lines = [f"*{embed.get('title', 'Alert')}*"] if embed.get("title") else []
    if embed.get("description"):
        lines.append(embed["description"])
    for f in embed.get("fields", []):
        lines.append(f"{f.get('name', '')}: {f.get('value', '')}")
    if embed.get("footer", {}).get("text"):
        lines.append(f"_{embed['footer']['text']}_")
    return "\n".join(lines)


def send_discord(text, embed, username):
    url = env("DISCORD_WEBHOOK_URL")
    if not url:
        return None
    payload = {"username": username}
    payload["embeds"] = [embed] if embed else []
    if text:
        payload["content"] = text
    return post_json(url, payload)


def send_slack(text, embed, username):
    url = env("SLACK_WEBHOOK_URL")
    if not url:
        return None
    message = text or embed_to_plain_text(embed or {})
    return post_json(url, {"username": username, "text": message})


def send_telegram(text, embed, username):
    token = env("TELEGRAM_BOT_TOKEN")
    chat_id = env("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return None
    message = text or embed_to_plain_text(embed or {})
    api = f"https://api.telegram.org/bot{token}/sendMessage"
    return post_json(api, {"chat_id": chat_id, "text": message, "disable_web_page_preview": True})


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--text", help="plain text message")
    g.add_argument("--embed", help="JSON embed object, or '-' to read from stdin")
    ap.add_argument("--username", default=DEFAULT_USERNAME)
    args = ap.parse_args()

    embed = None
    if args.embed:
        raw = sys.stdin.read() if args.embed == "-" else args.embed
        try:
            embed = json.loads(raw)
        except json.JSONDecodeError as e:
            print(f"[notify] invalid embed JSON: {e}", file=sys.stderr)
            sys.exit(1)

    results = {
        "discord": send_discord(args.text, embed, args.username),
        "slack": send_slack(args.text, embed, args.username),
        "telegram": send_telegram(args.text, embed, args.username),
    }

    attempted = {k: v for k, v in results.items() if v is not None}
    if not attempted:
        print("[notify] no channel configured (set a webhook/token in config.env), skipping.", file=sys.stderr)
        sys.exit(2)

    ok = any(attempted.values())
    sys.exit(0 if ok else 2)


if __name__ == "__main__":
    main()
