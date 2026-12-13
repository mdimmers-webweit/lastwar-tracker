#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/notify.py — Alerts bei Capture-/Analyze-Fehlern + Pipeline-Abschlussmeldungen.

Kanäle (optional, parallel):
  - ntfy.sh (Push)
  - Telegram Bot API (sendMessage)
  - SMTP / sendmail (Gmail o.ä.)

Konfiguration: ``config/notify.json``

Telegram-Setup:
  1. Bot bei @BotFather anlegen → bot_token
  2. Bot anschreiben, chat_id ermitteln (getUpdates / @userinfobot)
  3. In notify.json unter ``telegram`` setzen und ``enabled: true``

Test:
  python3 lastwar_capture.py --test-notify
"""

from __future__ import annotations

import json
import os
import re
import smtplib
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

BASE_DIR = Path(os.path.expanduser("~/lastwar"))
CONFIG_PATH = BASE_DIR / "config" / "notify.json"
STATE_PATH = BASE_DIR / "config" / ".notify_state.json"
LOG_FILE = BASE_DIR / "notify.log"


def _log(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        return {"enabled": False}
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def _load_state() -> dict:
    if not STATE_PATH.exists():
        return {}
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def _cooldown_ok(key: str, minutes: int) -> bool:
    if minutes <= 0:
        return True
    state = _load_state()
    last = float(state.get(key, 0) or 0)
    if time.time() - last < minutes * 60:
        return False
    state[key] = time.time()
    _save_state(state)
    return True


def _send_via_ntfy(cfg: dict, subject: str, body: str, *, success: bool = False) -> None:
    ntfy = cfg.get("ntfy") or {}
    topic = str(ntfy.get("topic", "")).strip()
    if not topic:
        raise RuntimeError("ntfy.topic fehlt")

    base = str(ntfy.get("server") or "https://ntfy.sh").rstrip("/")
    url = f"{base}/{topic}"
    priority = str(ntfy.get("priority") or "high")
    tags = str(ntfy.get("tags") or "warning,lastwar")

    # JSON-API: saubere UTF-8 Titles (Header mit Umlauten brechen sonst)
    payload = {
        "topic": topic,
        "title": subject,
        "message": body,
        "priority": 4 if priority == "high" else 3,
        "tags": [t.strip() for t in tags.split(",") if t.strip()],
    }
    if success:
        payload["priority"] = 2
        payload["tags"] = ["white_check_mark", "lastwar"]
    # Email-Weiterleitung nur wenn explizit an und Account/Token gesetzt
    # (öffentliches ntfy.sh erlaubt anonyme Emails nicht mehr).
    if ntfy.get("email_via_ntfy") and str(cfg.get("to") or "").strip():
        payload["email"] = str(cfg.get("to")).strip()

    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"}
    token = str(ntfy.get("token") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status >= 300:
                raise RuntimeError(f"ntfy HTTP {resp.status}: {raw}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"ntfy HTTP {e.code}: {detail}") from e


def _send_via_smtp(cfg: dict, msg: EmailMessage) -> None:
    smtp = cfg.get("smtp") or {}
    host = str(smtp.get("host", "")).strip()
    if not host:
        raise RuntimeError("SMTP host fehlt")
    port = int(smtp.get("port") or 587)
    user = str(smtp.get("user", "")).strip()
    password = str(smtp.get("password", ""))
    starttls = bool(smtp.get("starttls", True))

    with smtplib.SMTP(host, port, timeout=30) as server:
        if starttls:
            server.starttls()
        if user:
            server.login(user, password)
        server.send_message(msg)


def _send_via_sendmail(msg: EmailMessage) -> None:
    data = msg.as_bytes()
    for cmd in (["/usr/sbin/sendmail", "-t", "-oi"], ["sendmail", "-t", "-oi"]):
        try:
            proc = subprocess.run(cmd, input=data, capture_output=True, timeout=30)
        except FileNotFoundError:
            continue
        if proc.returncode != 0:
            err = (proc.stderr or b"").decode("utf-8", errors="replace")
            raise RuntimeError(f"sendmail exit {proc.returncode}: {err}")
        return
    raise RuntimeError("sendmail nicht gefunden")


def _send_via_telegram(cfg: dict, subject: str, body: str) -> None:
    tg = cfg.get("telegram") or {}
    token = str(tg.get("bot_token") or "").strip()
    chat_id = str(tg.get("chat_id") or "").strip()
    if not token or not chat_id:
        raise RuntimeError("telegram.bot_token oder telegram.chat_id fehlt")

    text = f"{subject}\n\n{body}".strip()
    # Telegram-Limit ~4096 Zeichen
    if len(text) > 4000:
        text = text[:3990] + "\n…"

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"}
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status >= 300:
                raise RuntimeError(f"telegram HTTP {resp.status}: {raw[:200]}")
            try:
                result = json.loads(raw)
            except json.JSONDecodeError as e:
                raise RuntimeError(f"telegram ungültige Antwort: {raw[:200]}") from e
            if not result.get("ok"):
                desc = result.get("description") or raw[:200]
                raise RuntimeError(f"telegram API: {desc}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"telegram HTTP {e.code}: {detail[:200]}") from e


def send_alert(subject: str, body: str, *, force: bool = False) -> bool:
    """Sendet einen Alert. True bei Erfolg."""
    cfg = load_config()
    if not cfg.get("enabled", True):
        _log("Alert übersprungen: notify disabled")
        return False

    prefix = str(cfg.get("subject_prefix") or "[LastWar]").strip()
    full_subject = f"{prefix} {subject}".strip()
    cooldown = int(cfg.get("cooldown_minutes") or 0)
    cool_key = f"subj:{full_subject}"
    if not force and not _cooldown_ok(cool_key, cooldown):
        _log(f"Alert unterdrückt (Cooldown): {full_subject}")
        return False
    return _dispatch(cfg, full_subject, body)


def send_success(subject: str, body: str) -> bool:
    """Erfolgsmeldung über dieselben Kanäle; kein Cooldown, ntfy leise.

    Abschaltbar via ``"success_notify": false`` in notify.json.
    """
    cfg = load_config()
    if not cfg.get("enabled", True):
        _log("Success übersprungen: notify disabled")
        return False
    if not cfg.get("success_notify", True):
        _log(f"Success übersprungen (success_notify=false): {subject}")
        return False
    prefix = str(cfg.get("subject_prefix") or "[LastWar]").strip()
    return _dispatch(cfg, f"{prefix} {subject}".strip(), body, success=True)


def _dispatch(cfg: dict, full_subject: str, body: str, *, success: bool = False) -> bool:
    kind = "Success" if success else "Alert"
    errors: list[str] = []
    sent = False

    # 1) ntfy Push (sofort, ohne Passwort)
    ntfy = cfg.get("ntfy") or {}
    if ntfy.get("enabled", True) and str(ntfy.get("topic", "")).strip():
        try:
            _send_via_ntfy(cfg, full_subject, body, success=success)
            _log(f"{kind} per ntfy gesendet: {full_subject} (Topic {ntfy.get('topic')})")
            sent = True
        except Exception as e:
            errors.append(f"ntfy: {e}")
            _log(f"ntfy fehlgeschlagen: {e}")

    # 2) Telegram Bot (optional)
    tg = cfg.get("telegram") or {}
    if tg.get("enabled"):
        token = str(tg.get("bot_token") or "").strip()
        chat_id = str(tg.get("chat_id") or "").strip()
        if not token or not chat_id:
            errors.append("telegram: enabled, aber bot_token/chat_id fehlt")
            _log("Telegram übersprungen: enabled, aber bot_token oder chat_id fehlt")
        else:
            try:
                _send_via_telegram(cfg, full_subject, body)
                _log(f"{kind} per Telegram gesendet: {full_subject} (chat_id {chat_id})")
                sent = True
            except Exception as e:
                errors.append(f"telegram: {e}")
                _log(f"Telegram fehlgeschlagen: {e}")

    # 3) SMTP an Gmail (wenn App-Passwort gesetzt)
    to_addr = str(cfg.get("to", "")).strip()
    smtp = cfg.get("smtp") or {}
    if to_addr and str(smtp.get("host", "")).strip() and str(smtp.get("password", "")).strip():
        from_addr = str(cfg.get("from") or to_addr).strip()
        msg = EmailMessage()
        msg["From"] = from_addr
        msg["To"] = to_addr
        msg["Subject"] = full_subject
        msg.set_content(body)
        try:
            _send_via_smtp(cfg, msg)
            _log(f"{kind} per SMTP gesendet: {full_subject} -> {to_addr}")
            sent = True
        except Exception as e:
            errors.append(f"smtp: {e}")
            _log(f"SMTP fehlgeschlagen: {e}")
    elif to_addr and cfg.get("use_sendmail", False):
        from_addr = str(cfg.get("from") or "lastwar-pi@localhost").strip()
        msg = EmailMessage()
        msg["From"] = from_addr
        msg["To"] = to_addr
        msg["Subject"] = full_subject
        msg.set_content(body)
        try:
            _send_via_sendmail(msg)
            _log(f"{kind} per sendmail gesendet: {full_subject} -> {to_addr}")
            sent = True
        except Exception as e:
            errors.append(f"sendmail: {e}")
            _log(f"sendmail fehlgeschlagen: {e}")

    if sent:
        return True

    _log(f"{kind} FEHLGESCHLAGEN: " + ("; ".join(errors) if errors else "kein Kanal konfiguriert"))
    return False


def alert_adb_failed(tablet_ip: str, mode: str) -> bool:
    return send_alert(
        f"ADB offline – Capture ({mode}) übersprungen",
        (
            f"Zeit: {datetime.now().isoformat(timespec='seconds')}\n"
            f"Mode: {mode}\n"
            f"Tablet: {tablet_ip}\n\n"
            "Keine ADB-Verbindung (meist nach Tablet-Reboot).\n\n"
            "Kurz USB Pi↔Tablet stecken (30–60s), dann wieder ziehen und "
            "normal laden. Der Pi setzt automatisch WLAN-:5555; das hält "
            "bis zum nächsten Reboot.\n"
        ),
    )


def alert_capture_failed(mode: str, error: str) -> bool:
    return send_alert(
        f"Capture fehlgeschlagen ({mode})",
        (
            f"Zeit: {datetime.now().isoformat(timespec='seconds')}\n"
            f"Mode: {mode}\n"
            f"Fehler:\n{error}\n"
        ),
    )


def alert_gifts_skipped(error: str) -> bool:
    return send_alert(
        "Presence: Allianzgeschenk übersprungen",
        (
            f"Zeit: {datetime.now().isoformat(timespec='seconds')}\n"
            "Last-Online wurde erfasst und gespeichert; nur der Geschenk-Feed fehlt "
            "für diesen Lauf (nächste Nacht-Pipeline holt ihn nach).\n\n"
            f"Grund:\n{error}\n"
        ),
    )


# Exit 3: Analyze/Maintain = Roster-Audit fand fehlende Namen (Warnung);
# Deploy = Export degraded/veraltet (Fehler, kein ✓).
EXIT_SOFT = 3
_ROSTER_WARN_STEPS = ("analyze", "maintain")
_RESULT_PREFIX_RE = re.compile(r"^(.*?)_(?:[A-Z][a-z]{2}_)?\d{6}\.result\.json$")


def _step_status(name: str, rc: int) -> tuple[str, str]:
    if rc == 0:
        return "ok", "OK"
    if rc == EXIT_SOFT and name.split(":")[0] in _ROSTER_WARN_STEPS:
        return "warn", "Roster-Audit: OCR-Namen ohne Base-Match (exit 3)"
    if rc == EXIT_SOFT and name == "deploy":
        return "fail", "Dashboard veröffentlicht, aber Daten veraltet (Export/Sheet, exit 3)"
    return "fail", f"exit {rc}"


def _results_since(since_epoch: float) -> list[str]:
    counts: dict[str, int] = {}
    files: dict[str, int] = {}
    for path in sorted((BASE_DIR / "results").glob("*.result.json")):
        try:
            if path.stat().st_mtime < since_epoch:
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        m = _RESULT_PREFIX_RE.match(path.name)
        key = m.group(1) if m else path.name
        entries = data.get("eintraege") if isinstance(data, dict) else None
        counts[key] = counts.get(key, 0) + (len(entries) if isinstance(entries, list) else 0)
        files[key] = files.get(key, 0) + 1
    return [
        f"  {k}: {counts[k]} Einträge" + (f" ({files[k]} Dateien)" if files[k] > 1 else "")
        for k in sorted(counts)
    ]


def notify_pipeline_result(
    pipeline: str,
    steps: list[tuple[str, int]],
    *,
    since_epoch: float | None = None,
    dry_run: bool = False,
) -> bool:
    """Eine Abschlussmeldung pro Pipeline-Lauf: ✅ / ⚠️ (Warnung) / ❌ (Fehler)."""
    rows = [(name, rc, *_step_status(name, rc)) for name, rc in steps]
    failed = [r for r in rows if r[2] == "fail"]
    warned = [r for r in rows if r[2] == "warn"]
    icon = {"ok": "✓", "warn": "⚠", "fail": "✗"}

    if failed:
        subject = f"❌ {pipeline}: Fehler in {', '.join(r[0] for r in failed)}"
    elif warned:
        subject = f"⚠️ {pipeline} OK mit Warnungen"
    else:
        subject = f"✅ {pipeline} OK"

    lines = [f"Zeit: {datetime.now().isoformat(timespec='seconds')}", f"Pipeline: {pipeline}", ""]
    lines += [f"  {icon[st]} {name}: {msg}" for name, _rc, st, msg in rows]
    if since_epoch is not None:
        res = _results_since(since_epoch)
        lines += ["", "Neue Results:"] + (res or ["  (keine)"])
    lines += ["", "Details: ~/lastwar/cron.log"]
    body = "\n".join(lines) + "\n"

    if dry_run:
        print(f"[dry-run] {subject}\n{body}")
        return True
    if failed:
        return send_alert(subject, body, force=True)
    return send_success(subject, body)


def test_notify() -> bool:
    return send_alert(
        "Test – Notify funktioniert",
        (
            f"Zeit: {datetime.now().isoformat(timespec='seconds')}\n"
            "Wenn du das siehst (ntfy, Telegram oder Gmail), ist LastWar-Notify OK.\n"
        ),
        force=True,
    )
