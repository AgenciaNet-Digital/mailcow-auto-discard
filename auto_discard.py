#!/usr/init/env python3
import subprocess
import re
import json
import os
import sys
import time
import tempfile
from datetime import datetime, timedelta

# --- CONFIGURATION (Driven by Environment Variables) ---
STATE_FILE = "/app/state/extra_transport_state.json"
MAP_FILE = "/etc/postfix/extra_transport.map"

EXPIRATION_DAYS = int(os.getenv("EXPIRATION_DAYS", "30"))
CHECK_INTERVAL_SECONDS = int(os.getenv("CHECK_INTERVAL_SECONDS", "120"))

EXCEPTIONS = [
    "trusted-partner.com",
    "internal-relay.local"
]

NON_EXISTENT_PATTERNS = [
    r"5\.1\.1",
    r"user unknown",
    r"no such user",
    r"does not exist",
    r"invalid mailbox",
    r"mailbox unavailable",
    r"recipient address rejected: unknown in virtual mailbox table",
    r"recipient address rejected: access denied"
]

compiled_patterns = [re.compile(p, re.IGNORECASE) for p in NON_EXISTENT_PATTERNS]

def log_msg(message):
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{timestamp}] {message}", flush=True)

def get_watched_senders():
    raw = os.getenv("WATCHED_SENDER_DOMAINS", "").strip()
    return [s.lower().strip() for s in re.split(r'[,\s]+', raw) if s.strip()]

def get_mailcow_db_domains():
    """Fetches all active domains directly from the Mailcow MariaDB container using environment variables. Terminates on failure."""
    domains = set()
    db_host = os.getenv("DBHOST", "mysql-mailcow")
    db_user = os.getenv("DBUSER", "mailcow")
    db_pass = os.getenv("DBPASS", "")
    db_name = os.getenv("DBNAME", "mailcow")

    if not db_pass:
        log_msg("[CRITICAL] DBPASS environment variable is missing or empty.")
        sys.exit(1)

    try:
        cmd = [
            "docker", "exec", db_host,
            "mysql", f"-u{db_user}", f"-p{db_pass}", f"-D{db_name}",
            "-se", "SELECT domain FROM domain WHERE active='1';"
        ]

        result = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=10)
        for d in result.stdout.splitlines():
            domain_str = d.lower().strip()
            if domain_str:
                domains.add(domain_str)

        if not domains:
            log_msg("[CRITICAL] MariaDB query returned zero active domains. Terminating for safety.")
            sys.exit(1)

        log_msg(f"[DB] Successfully fetched {len(domains)} active domains from Mailcow database.")
    except Exception as e:
        log_msg(f"[CRITICAL] Failed fetching domains from Mailcow database: {e}")
        sys.exit(1)

    return list(domains)

def get_postfix_container_name():
    try:
        res = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True, check=True, timeout=5)
        for name in res.stdout.splitlines():
            if "postfix" in name.lower():
                return name
    except Exception as e:
        log_msg(f"[WARNING] Container auto-detection failed ({e}), falling back to 'postfix-mailcow'")
    return "postfix-mailcow"

def get_postfix_logs(since_seconds):
    container_name = get_postfix_container_name()
    try:
        since_arg = f"{max(since_seconds + 30, 60)}s"
        cmd = ["docker", "logs", "--since", since_arg, container_name]
        result = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=10)
        return result.stdout + "\n" + result.stderr
    except subprocess.TimeoutExpired:
        log_msg("[ERROR] Timeout expired while fetching container logs.")
        return ""
    except Exception as e:
        log_msg(f"[ERROR] Failed fetching container logs: {e}")
        return ""

def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f)
        except Exception as e:
            log_msg(f"[WARNING] Could not load state file: {e}")
            return {}
    return {}

def save_state(state):
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        fd, temp_path = tempfile.mkstemp(dir=os.path.dirname(STATE_FILE), text=True)
        with os.fdopen(fd, 'w') as f:
            json.dump(state, f, indent=4)
        os.replace(temp_path, STATE_FILE)
    except Exception as e:
        log_msg(f"[ERROR] Saving state file failed: {e}")

def update_transport_map(state, new_additions_count):
    lines = []
    now = datetime.now()
    active_state = {}
    expired_count = 0

    for email, data in state.items():
        expires_at = datetime.fromisoformat(data["expires_at"]) if data["expires_at"] else None
        if expires_at and now > expires_at:
            log_msg(f"Expired and removed rule for: {email}")
            expired_count += 1
            continue
        active_state[email] = data
        lines.append(f"{email.strip()}    discard:Auto-discarded due to permanent non-existent bounce\n")

    changes_detected = (new_additions_count > 0) or (expired_count > 0) or not os.path.exists(MAP_FILE)

    if not changes_detected:
        log_msg("No changes needed for transport map (no new additions or expired rules).")
        return active_state

    log_msg(f"Changes detected (Additions: {new_additions_count}, Expired: {expired_count}). Updating transport map...")
    try:
        os.makedirs(os.path.dirname(MAP_FILE), exist_ok=True)
        fd, temp_map_path = tempfile.mkstemp(dir=os.path.dirname(MAP_FILE), text=True)
        with os.fdopen(fd, 'w') as f:
            f.writelines(lines)
        os.replace(temp_map_path, MAP_FILE)

        container_name = get_postfix_container_name()

        # Run postmap and capture output/errors to timestamp them
        res_map = subprocess.run(["docker", "exec", container_name, "postmap", "/opt/postfix/conf/extra_transport.map"], capture_output=True, text=True, timeout=10)
        if res_map.stdout.strip():
            for line in res_map.stdout.splitlines():
                log_msg(f"[POSTMAP] {line}")
        if res_map.stderr.strip():
            for line in res_map.stderr.splitlines():
                log_msg(f"[POSTMAP ERROR] {line}")

        # Run postfix reload and capture output/errors to timestamp them
        res_reload = subprocess.run(["docker", "exec", container_name, "postfix", "reload"], capture_output=True, text=True, timeout=10)
        if res_reload.stdout.strip():
            for line in res_reload.stdout.splitlines():
                log_msg(f"[POSTFIX] {line}")
        if res_reload.stderr.strip():
            for line in res_reload.stderr.splitlines():
                log_msg(f"[POSTFIX] {line}")

        log_msg("Successfully recompiled and reloaded Postfix transport map.")
    except Exception as e:
        log_msg(f"[ERROR] Updating transport map/reload failed: {e}")

    return active_state

def run_cycle(interval_seconds):
    log_msg("--- Starting cycle iteration ---")
    watched_senders = get_watched_senders()
    mailcow_domains = get_mailcow_db_domains()
    logs = get_postfix_logs(interval_seconds)
    state = load_state()
    now = datetime.now()

    if not logs:
        log_msg("No container logs retrieved for this interval.")
        log_msg("--- Cycle iteration completed successfully ---")
        return

    # Pass 1: Build Queue ID map for this time window
    queue_senders = {}
    for line in logs.splitlines():
        m_qmgr = re.search(r"\b([0-9A-F]{10,})\b:\s*from=<([^>]+)>", line)
        if m_qmgr:
            queue_senders[m_qmgr.group(1)] = m_qmgr.group(2).lower().strip()
        else:
            m_cli = re.search(r"\b([0-9A-F]{10,})\b.*sasl_username=([^\s]+)", line)
            if m_cli and "@" in m_cli.group(2):
                queue_senders[m_cli.group(1)] = m_cli.group(2).lower().strip()

    added_count = 0

    # Pass 2: Inspect lines for bounces/rejections
    for line in logs.splitlines():
        if "blocked using" in line.lower():
            continue

        if "status=bounced" in line or "NOQUEUE: reject" in line:
            match_rcpt = re.search(r"to=<([^>]+)>", line)
            if not match_rcpt:
                continue
            email = match_rcpt.group(1).lower().strip()

            if "@" not in email or " " in email:
                continue

            if any(exc in email for exc in EXCEPTIONS):
                continue

            # STRICT SAFETY CHECK: Never discard recipients belonging to ANY local Mailcow domain fetched from DB
            recipient_domain = email.split("@")[1] if "@" in email else ""
            is_mailcow_domain = any(
                (email == d) if "@" in d else (recipient_domain == d or recipient_domain.endswith("." + d))
                for d in mailcow_domains
            )
            if is_mailcow_domain:
                continue

            sender = ""
            match_qid = re.search(r"\b([0-9A-F]{10,})\b", line)
            if match_qid:
                sender = queue_senders.get(match_qid.group(1), "")

            if not sender:
                continue

            sender_domain = sender.split("@")[1] if "@" in sender else ""
            sender_matched = any(
                (sender == w) if "@" in w else (sender_domain == w or sender_domain.endswith("." + w))
                for w in watched_senders
            )

            if not sender_matched:
                continue

            if any(p.search(line) for p in compiled_patterns):
                if email not in state:
                    expires_at = (now + timedelta(days=EXPIRATION_DAYS)).isoformat() if EXPIRATION_DAYS else None
                    state[email] = {
                        "added_at": now.isoformat(),
                        "expires_at": expires_at
                    }
                    log_msg(f"[AUTO-DISCARD] Queued new external recipient rule for: {email} (Triggered by watched sender: {sender})")
                    added_count += 1

    updated_state = update_transport_map(state, added_count)
    save_state(updated_state)
    log_msg("--- Cycle iteration completed successfully ---")

def main():
    watched_senders = get_watched_senders()
    log_msg(f"Starting auto-discard service (Interval: {CHECK_INTERVAL_SECONDS}s, Watched Senders: {watched_senders})")

    while True:
        try:
            run_cycle(CHECK_INTERVAL_SECONDS)
        except Exception as e:
            log_msg(f"[ERROR] Main loop exception: {e}")
        time.sleep(CHECK_INTERVAL_SECONDS)

if __name__ == "__main__":
    main()
