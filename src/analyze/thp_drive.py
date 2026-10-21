#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
src/analyze/thp_drive.py — THP aus Google-Drive Screenshots (DS-THP-KW*).

Liest Ordner unter dem freigegebenen Screens-Root, OCR't Name + Gesamtkampfkraft
per Claude Vision und schreibt eine Spalte „KW N“ in den Tab THP.
"""

from __future__ import annotations

import base64
import glob
import io
import json
import os
import re
import time
from typing import Any

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account
from PIL import Image

from src.analyze.base import (
    BATCH_SIZE,
    GOOGLE_SERVICE_ACCOUNT,
    RESULT_DIR,
    SCOPES,
    apply_number_format,
    col_letter,
    format_header,
    get_anthropic_client,
    get_or_create_worksheet,
    get_spreadsheet,
    load_name_corrections,
    log,
    match_ocr_to_member,
    name_key,
    parse_json,
    read_active_member_keys,
    read_members_base,
    resolve_ocr_name,
    set_column_widths,
    sheet_name_match_key_expr,
)

THP_TAB = "THP"
SCREENS_FOLDER_ID = "1PCkhZAQAyVEeCz5w-CY8Y_gjG50Tn2RF"
DS_FOLDER_RE = re.compile(
    r"^DS[\s\-]*THP[\s\-]*KW\s*(\d+)$",
    re.IGNORECASE,
)
THP_RESULT_DIR = os.path.join(RESULT_DIR, "thp_drive")
CACHE_DIR = os.path.join(THP_RESULT_DIR, "cache")


def _drive_session() -> AuthorizedSession:
    creds = service_account.Credentials.from_service_account_file(
        GOOGLE_SERVICE_ACCOUNT, scopes=SCOPES
    )
    return AuthorizedSession(creds)


def list_ds_thp_folders(session: AuthorizedSession | None = None) -> list[dict[str, Any]]:
    """Alle DS-THP-KW*-Unterordner im Screens-Root."""
    s = session or _drive_session()
    files: list[dict] = []
    page_token = None
    while True:
        params = {
            "q": f"'{SCREENS_FOLDER_ID}' in parents and trashed=false",
            "fields": "nextPageToken,files(id,name,mimeType)",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
            "pageSize": "200",
            "orderBy": "name",
        }
        if page_token:
            params["pageToken"] = page_token
        r = s.get("https://www.googleapis.com/drive/v3/files", params=params)
        r.raise_for_status()
        data = r.json()
        files.extend(data.get("files") or [])
        page_token = data.get("nextPageToken")
        if not page_token:
            break

    out: list[dict[str, Any]] = []
    for f in files:
        if f.get("mimeType") != "application/vnd.google-apps.folder":
            continue
        m = DS_FOLDER_RE.match((f.get("name") or "").strip())
        if not m:
            continue
        out.append({
            "week": int(m.group(1)),
            "name": f["name"],
            "id": f["id"],
        })
    out.sort(key=lambda x: x["week"])
    return out


def list_folder_images(
    folder_id: str, session: AuthorizedSession | None = None
) -> list[dict[str, str]]:
    s = session or _drive_session()
    files: list[dict] = []
    page_token = None
    while True:
        params = {
            "q": f"'{folder_id}' in parents and trashed=false",
            "fields": "nextPageToken,files(id,name,mimeType,md5Checksum,size)",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
            "pageSize": "200",
            "orderBy": "name",
        }
        if page_token:
            params["pageToken"] = page_token
        r = s.get("https://www.googleapis.com/drive/v3/files", params=params)
        r.raise_for_status()
        data = r.json()
        files.extend(data.get("files") or [])
        page_token = data.get("nextPageToken")
        if not page_token:
            break

    imgs = []
    for f in files:
        name = f.get("name") or ""
        if not name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            continue
        imgs.append({
            "id": f["id"],
            "name": name,
            "md5": f.get("md5Checksum") or "",
        })
    return imgs


def download_image(
    file_id: str, dest_path: str, session: AuthorizedSession | None = None
) -> str:
    s = session or _drive_session()
    r = s.get(
        f"https://www.googleapis.com/drive/v3/files/{file_id}",
        params={"alt": "media", "supportsAllDrives": "true"},
    )
    r.raise_for_status()
    os.makedirs(os.path.dirname(dest_path) or ".", exist_ok=True)
    with open(dest_path, "wb") as fh:
        fh.write(r.content)
    return dest_path


def parse_thp_value(raw: str | int | float) -> int:
    """'130,5M' / '130.5M' / '130500000' → int."""
    if isinstance(raw, (int, float)):
        return int(raw)
    s = str(raw).strip().upper().replace(" ", "")
    if not s:
        return 0
    mult = 1
    if s.endswith("M"):
        mult = 1_000_000
        s = s[:-1]
    elif s.endswith("K"):
        mult = 1_000
        s = s[:-1]
    if mult > 1:
        s = s.replace(",", ".")
        try:
            return int(round(float(s) * mult))
        except ValueError:
            return 0
    digits = "".join(c for c in s if c.isdigit())
    return int(digits) if digits else 0


def _encode_phone_image(path: str) -> str:
    """JPEG-Base64 für Phone-Screens (1284×2778), relative Crop auf Listenbereich."""
    with Image.open(path) as img:
        img = img.convert("RGB")
        w, h = img.size
        crop = img.crop((int(w * 0.04), int(h * 0.16), int(w * 0.96), int(h * 0.84)))
        if crop.width > 1100:
            ratio = 1100 / crop.width
            crop = crop.resize((1100, int(crop.height * ratio)))
        buf = io.BytesIO()
        crop.save(buf, format="JPEG", quality=60, optimize=True)
        return base64.standard_b64encode(buf.getvalue()).decode()


def _ask_claude_phone(image_paths: list[str], prompt: str) -> str:
    content = []
    for path in image_paths:
        content.append({
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": _encode_phone_image(path),
            },
        })
    content.append({"type": "text", "text": prompt})
    msg = get_anthropic_client().messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=1400,
        messages=[{"role": "user", "content": content}],
    )
    return msg.content[0].text.strip()


def _vision_thp(screens: list[str]) -> list[dict]:
    grouped = [screens[i:i + BATCH_SIZE] for i in range(0, len(screens), BATCH_SIZE)]
    collected: list[dict] = []

    for group in grouped:
        prompt = f"""You will receive {len(group)} Last War screenshots of the alliance
participant selection screen ("Teilnehmer auswählen" / "Select participants").

Extract EVERY fully visible player row that shows Total Hero Power
("Gesamtkampfkraft der Helden" / "Total Hero Power"), e.g. 130,5M or 130.5M.

Return ONLY valid JSON:
{{
  "screens": [
    {{
      "players": [
        {{"name":"ExactName","thp":"130.5M"}}
      ]
    }}
  ]
}}

Rules:
- Keep player names exactly as shown
- Skip section headers (R5/R4/R3/R2/R1) and time headers
- Skip rows without a visible power value
- One entry per player row; do not invent players
"""
        raw = _ask_claude_phone(group, prompt)
        data = parse_json(raw)
        for screen in data.get("screens", []):
            for p in screen.get("players", []):
                name = str(p.get("name", "")).strip()
                thp = parse_thp_value(p.get("thp", ""))
                if not name or thp <= 0:
                    continue
                collected.append({"name": name, "thp": thp})
        time.sleep(0.3)
    return collected


def _result_path(week: int) -> str:
    return os.path.join(THP_RESULT_DIR, f"ds_kw{week:02d}.result.json")


def _cache_fingerprint(images: list[dict[str, str]]) -> str:
    parts = [f"{i['id']}:{i.get('md5') or i['name']}" for i in images]
    return "|".join(parts)


def analyze_ds_week(
    week: int,
    *,
    force: bool = False,
    session: AuthorizedSession | None = None,
) -> dict:
    """Download + OCR einer DS-THP-KW. Cached in results/thp_drive/."""
    s = session or _drive_session()
    folders = {f["week"]: f for f in list_ds_thp_folders(s)}
    folder = folders.get(week)
    if not folder:
        raise ValueError(f"No DS-THP-KW {week} folder in Drive Screens root")

    images = list_folder_images(folder["id"], s)
    if not images:
        log(f"DS-THP-KW {week}: Ordner leer – übersprungen")
        return {
            "workflow": "ds_thp_drive",
            "week": week,
            "folder": folder["name"],
            "players": [],
            "image_count": 0,
        }

    result_path = _result_path(week)
    fingerprint = _cache_fingerprint(images)
    if not force and os.path.exists(result_path):
        with open(result_path, "r", encoding="utf-8") as fh:
            cached = json.load(fh)
        if cached.get("fingerprint") == fingerprint and cached.get("players"):
            log(f"DS-THP-KW {week}: Cache ({len(cached['players'])} Spieler)")
            return cached

    dest_dir = os.path.join(CACHE_DIR, f"kw{week:02d}")
    os.makedirs(dest_dir, exist_ok=True)
    local_paths: list[str] = []
    for img in images:
        local = os.path.join(dest_dir, img["name"])
        if not os.path.exists(local) or os.path.getsize(local) == 0:
            download_image(img["id"], local, s)
        local_paths.append(local)

    log(f"DS-THP-KW {week}: OCR {len(local_paths)} Screens…")
    raw_entries = _vision_thp(local_paths)

    players = _rematch_players([
        {"name": e["name"], "ocr_name": e["name"], "thp": e["thp"]}
        for e in raw_entries
    ])
    result = {
        "workflow": "ds_thp_drive",
        "week": week,
        "folder": folder["name"],
        "fingerprint": fingerprint,
        "image_count": len(images),
        "raw_count": len(raw_entries),
        "players": players,
    }
    os.makedirs(THP_RESULT_DIR, exist_ok=True)
    with open(result_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    log(f"DS-THP-KW {week}: {len(players)} Spieler (aus {len(raw_entries)} Rohzeilen)")
    return result


def _kw_header(week: int) -> str:
    return f"KW {week}"


def _find_kw_col(headers: list[str], week: int) -> int | None:
    target = _kw_header(week)
    target_compact = f"KW{week}"
    for i, h in enumerate(headers):
        hs = (h or "").strip()
        if hs == target or hs.replace(" ", "") == target_compact:
            return i
    return None


def apply_week_to_thp_sheet(result: dict) -> None:
    """Schreibt/ergänzt eine KW-Spalte im THP-Tab; bestehende Werte anderer KW bleiben."""
    week = int(result["week"])
    players = _rematch_players(result.get("players") or [])
    if not players:
        log(f"THP KW {week}: keine Spieler – Sheet unverändert")
        return

    corrections = load_name_corrections()
    names, _row_of, _role_of = read_members_base()
    member_by_key = {name_key(n): n for n in names}

    ws = get_or_create_worksheet(THP_TAB, rows=max(len(players) + 20, 200), cols=20)
    values = ws.get_all_values()
    if not values:
        values = [["Rank", "Name", _kw_header(week)]]

    headers = list(values[0])
    while len(headers) < 2:
        headers.append(["Rank", "Name"][len(headers)])

    kw_col = _find_kw_col(headers, week)
    if kw_col is None:
        headers.append(_kw_header(week))
        kw_col = len(headers) - 1
        values[0] = headers

    for i in range(len(values)):
        if len(values[i]) < len(headers):
            values[i] = values[i] + [""] * (len(headers) - len(values[i]))

    row_by_key: dict[str, int] = {}
    for idx, row in enumerate(values[1:], start=1):
        name = row[1].strip() if len(row) > 1 else ""
        if not name:
            continue
        mk, canon = _canonicalize_name(name, corrections, member_by_key)
        if not mk:
            continue
        values[idx][1] = canon
        if mk in row_by_key:
            # Duplikat → Werte in erste Zeile mergen, zweite leeren
            first = row_by_key[mk]
            for c in range(2, len(headers)):
                a = _parse_sheet_int(values[first][c])
                b = _parse_sheet_int(values[idx][c])
                best = max(a, b)
                values[first][c] = best if best else ""
            if not values[first][0] and values[idx][0]:
                values[first][0] = values[idx][0]
            values[idx] = [""] * len(headers)
        else:
            row_by_key[mk] = idx

    updates = 0
    for p in players:
        mk = p["name_key"]
        if mk not in member_by_key:
            continue
        thp = int(p["thp"])
        if mk in row_by_key:
            ridx = row_by_key[mk]
            values[ridx][1] = member_by_key[mk]
            values[ridx][kw_col] = thp
            updates += 1
        else:
            new_row = [""] * len(headers)
            new_row[1] = member_by_key[mk]
            new_row[kw_col] = thp
            values.append(new_row)
            row_by_key[mk] = len(values) - 1
            updates += 1

    # Nur DawN - Base behalten
    cleaned = [values[0]]
    for row in values[1:]:
        name = row[1].strip() if len(row) > 1 else ""
        if not name:
            continue
        mk, canon = _canonicalize_name(name, corrections, member_by_key)
        if mk not in member_by_key:
            continue
        row = list(row) + [""] * (len(headers) - len(row))
        row[1] = canon
        cleaned.append(row)
    values = cleaned
    values = _sort_kw_columns(values)

    end_col = col_letter(len(values[0]))
    ws.clear()
    ws.update(
        values=values,
        range_name=f"A1:{end_col}{len(values)}",
        value_input_option="USER_ENTERED",
    )
    time.sleep(1)
    _trim_thp_sheet(ws, n_rows=len(values), n_cols=len(values[0]))
    format_header(ws, len(values[0]))
    set_column_widths(ws, [60, 180] + [110] * (len(values[0]) - 2))
    apply_number_format(ws, start_col=2, end_col=len(values[0]), n_rows=len(values))
    log(f"THP Sheet: KW {week} → {updates} Zellen, {len(values) - 1} Zeilen gesamt")


def _sort_kw_columns(values: list[list]) -> list[list]:
    """Rank | Name | KW n (aufsteigend)."""
    if not values:
        return values
    headers = list(values[0])
    fixed = headers[:2]
    kw_cols: list[tuple[int, int, str]] = []
    other: list[tuple[int, str]] = []
    for i, h in enumerate(headers[2:], start=2):
        m = re.match(r"KW\s*(\d+)$", (h or "").strip(), re.IGNORECASE)
        if m:
            kw_cols.append((int(m.group(1)), i, h))
        else:
            other.append((i, h))
    kw_cols.sort(key=lambda t: t[0])
    new_headers = fixed + [h for _w, _i, h in kw_cols] + [h for _i, h in other]
    order = [0, 1] + [i for _w, i, _h in kw_cols] + [i for i, _h in other]
    out = [new_headers]
    for row in values[1:]:
        padded = list(row) + [""] * (len(headers) - len(row))
        out.append([padded[i] if i < len(padded) else "" for i in order])
    return out

def _canonicalize_name(
    raw: str,
    corrections: dict[str, str],
    member_by_key: dict[str, str],
) -> tuple[str, str]:
    """OCR-Rohname → (name_key, Anzeigename). Prefer DawN - Base."""
    resolved = resolve_ocr_name(raw, corrections)
    mk = match_ocr_to_member(name_key(resolved), member_by_key.keys())
    if mk:
        return mk, member_by_key[mk]
    key = name_key(resolved)
    return key, resolved


def _rematch_players(players: list[dict]) -> list[dict]:
    """Name Corrections + Member-Match auf gespeicherte OCR-Ergebnisse anwenden."""
    corrections = load_name_corrections()
    names, _row_of, _role_of = read_members_base()
    member_by_key = {name_key(n): n for n in names}
    by_key: dict[str, dict] = {}
    for p in players:
        raw = p.get("ocr_name") or p.get("name") or ""
        if not raw:
            continue
        mk, canon = _canonicalize_name(raw, corrections, member_by_key)
        if not mk:
            continue
        thp = int(p.get("thp") or 0)
        prev = by_key.get(mk)
        if not prev or thp > prev["thp"]:
            by_key[mk] = {
                "name": canon,
                "name_key": mk,
                "thp": thp,
                "ocr_name": raw,
            }
    return sorted(by_key.values(), key=lambda x: x["thp"], reverse=True)


def _parse_sheet_int(val) -> int:
    if val is None or val == "":
        return 0
    if isinstance(val, (int, float)):
        return int(val)
    digits = "".join(c for c in str(val) if c.isdigit())
    return int(digits) if digits else 0


def normalize_thp_sheet() -> None:
    """Namen im THP-Tab per Corrections/Base korrigieren und Duplikat-Zeilen mergen."""
    corrections = load_name_corrections()
    names, _row_of, _role_of = read_members_base()
    member_by_key = {name_key(n): n for n in names}

    ws = get_or_create_worksheet(THP_TAB)
    values = ws.get_all_values()
    if not values:
        values = [["Rank", "Name"]]

    headers = list(values[0])
    while len(headers) < 2:
        headers.append(["Rank", "Name"][len(headers)])

    # name_key → merged row (rank + kw values)
    merged: dict[str, list] = {}
    order: list[str] = []
    dropped = 0
    remapped = 0

    for row in values[1:]:
        padded = list(row) + [""] * (len(headers) - len(row))
        raw_name = padded[1].strip() if len(padded) > 1 else ""
        if not raw_name:
            # leere Namenszeile nur behalten wenn Rank/Werte? → drop
            dropped += 1
            continue
        if raw_name.lower() == "test":
            dropped += 1
            continue

        mk, canon = _canonicalize_name(raw_name, corrections, member_by_key)
        if not mk or mk not in member_by_key:
            dropped += 1
            continue
        if canon != raw_name:
            remapped += 1

        if mk not in merged:
            new_row = [""] * len(headers)
            new_row[0] = padded[0]  # Rank
            new_row[1] = canon
            for i in range(2, len(headers)):
                new_row[i] = _parse_sheet_int(padded[i]) or ""
            merged[mk] = new_row
            order.append(mk)
        else:
            dest = merged[mk]
            if not dest[0] and padded[0]:
                dest[0] = padded[0]
            dest[1] = canon
            for i in range(2, len(headers)):
                a = _parse_sheet_int(dest[i])
                b = _parse_sheet_int(padded[i])
                best = max(a, b)
                dest[i] = best if best else ""

    # Ergebnis-Caches rematchen und KW-Spalten nachziehen
    for path in sorted(glob.glob(os.path.join(THP_RESULT_DIR, "ds_kw*.result.json"))):
        with open(path, "r", encoding="utf-8") as fh:
            result = json.load(fh)
        week = int(result.get("week") or 0)
        if week <= 0:
            continue
        players = _rematch_players(result.get("players") or [])
        result["players"] = players
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)

        kw_col = _find_kw_col(headers, week)
        if kw_col is None:
            headers.append(_kw_header(week))
            kw_col = len(headers) - 1
            for mk in merged:
                merged[mk] = merged[mk] + [""] * (len(headers) - len(merged[mk]))

        for p in players:
            mk = p["name_key"]
            if mk not in member_by_key:
                continue
            if mk not in merged:
                new_row = [""] * len(headers)
                new_row[1] = member_by_key[mk]
                merged[mk] = new_row
                order.append(mk)
            merged[mk][1] = member_by_key[mk]
            merged[mk][kw_col] = int(p["thp"])

    # Alle aktiven Base-Mitglieder als Namenszeilen sicherstellen
    active_keys = read_active_member_keys()
    added_base = 0
    for mk in sorted(active_keys):
        canon = member_by_key.get(mk)
        if not canon:
            continue
        if mk not in merged:
            new_row = [""] * len(headers)
            new_row[1] = canon
            merged[mk] = new_row
            order.append(mk)
            added_base += 1
        else:
            merged[mk][1] = canon

    # Nur DawN - Base; Reihenfolge wie Base (aktive zuerst)
    base_keys = {name_key(n) for n in names}
    removed_non_base = sum(1 for mk in list(merged) if mk not in base_keys)
    for mk in list(merged):
        if mk not in base_keys:
            del merged[mk]

    base_order = [name_key(n) for n in names]
    final_order = [mk for mk in base_order if mk in merged]

    out = [headers] + [merged[mk] for mk in final_order]
    out = _sort_kw_columns(out)
    # komplett leere Datenzeilen entfernen
    out = [out[0]] + [
        r for r in out[1:]
        if any(str(c).strip() for c in r)
    ]

    end_col = col_letter(len(out[0]))
    ws.clear()
    ws.update(
        values=out,
        range_name=f"A1:{end_col}{len(out)}",
        value_input_option="USER_ENTERED",
    )
    time.sleep(1)
    _trim_thp_sheet(ws, n_rows=len(out), n_cols=len(out[0]))
    format_header(ws, len(out[0]))
    set_column_widths(ws, [60, 180] + [110] * (len(out[0]) - 2))
    apply_number_format(ws, start_col=2, end_col=len(out[0]), n_rows=len(out))
    log(
        f"THP normalisiert: {len(out) - 1} Zeilen, "
        f"{remapped} umbenannt, {dropped} verworfen, "
        f"{removed_non_base} nicht in Base entfernt, "
        f"{added_base} aus Base ergänzt"
    )
    ensure_ds_master_latest_thp()


def _trim_thp_sheet(ws, n_rows: int, n_cols: int) -> None:
    """Sheet auf genutzte Zeilen/Spalten zuschneiden (leere Grid-Zeilen weg)."""
    rows = max(n_rows + 2, 10)
    cols = max(n_cols + 1, 5)
    try:
        if ws.row_count != rows or ws.col_count != cols:
            ws.resize(rows=rows, cols=cols)
            time.sleep(0.5)
    except Exception as exc:
        log(f"THP resize failed: {exc}")


def latest_thp_kw_column() -> tuple[int, str, int] | None:
    """(0-basierter Spaltenindex, Spaltenbuchstabe, KW-Nummer) der letzten KW-Spalte."""
    ws = get_or_create_worksheet(THP_TAB)
    headers = ws.row_values(1)
    best: tuple[int, int, str] | None = None  # week, col_idx, header
    for i, h in enumerate(headers):
        m = re.match(r"KW\s*(\d+)$", (h or "").strip(), re.IGNORECASE)
        if not m:
            continue
        week = int(m.group(1))
        if best is None or week > best[0]:
            best = (week, i, h)
    if not best:
        return None
    week, col_idx, _h = best
    return col_idx, col_letter(col_idx + 1), week


def ensure_ds_master_latest_thp() -> None:
    """DS - Master Spalte THP immer auf die neueste KW-Spalte aus dem THP-Tab legen."""
    info = latest_thp_kw_column()
    if not info:
        log("DS - Master THP: keine KW-Spalte im THP-Tab")
        return
    _col_idx, col, week = info
    name_keys = sheet_name_match_key_expr("THP!$B$2:$B$500")
    row_key = sheet_name_match_key_expr("n")
    # BYROW: scalar MATCH per name (ARRAYFORMULA+MATCH on A2:A only returns row 1).
    formula = (
        f'=BYROW(A2:A;LAMBDA(n;IF(n="";"";'
        f"IFNA(INDEX(THP!${col}$2:${col}$500;"
        f"MATCH({row_key};ARRAYFORMULA({name_keys});0));\"\"))))"
    )
    ws = get_spreadsheet().worksheet("DS - Master")
    # Spill blockers in C3+ cause #REF! on C2; wipe column before re-applying.
    ws.batch_clear(["C2:C500"])
    time.sleep(0.5)
    ws.update(
        values=[["THP"], [formula]],
        range_name="C1:C2",
        value_input_option="USER_ENTERED",
    )
    time.sleep(1)
    sample = ws.get("A2:C4")
    log(f"DS - Master THP → KW {week} (Spalte {col}); sample {sample[:2]}")


def weeks_needing_import(
    session: AuthorizedSession | None = None,
) -> list[int]:
    """DS-KWs mit Bildern, die neu sind oder sich auf Drive geändert haben."""
    s = session or _drive_session()
    needed: list[int] = []
    for folder in list_ds_thp_folders(s):
        week = folder["week"]
        images = list_folder_images(folder["id"], s)
        if not images:
            continue
        result_path = _result_path(week)
        fp = _cache_fingerprint(images)
        if not os.path.exists(result_path):
            needed.append(week)
            continue
        with open(result_path, "r", encoding="utf-8") as fh:
            cached = json.load(fh)
        if cached.get("fingerprint") != fp or not cached.get("players"):
            needed.append(week)
            continue
        # Spalte fehlt im Sheet → nachziehen
        ws = get_or_create_worksheet(THP_TAB)
        headers = ws.row_values(1)
        if _find_kw_col(headers, week) is None:
            needed.append(week)
    return needed


def import_new_thp_weeks(*, force: bool = False) -> list[int]:
    """Prüft Drive auf neue/geänderte DS-THP-KW und importiert sie."""
    session = _drive_session()
    if force:
        weeks = [
            f["week"] for f in list_ds_thp_folders(session)
            if list_folder_images(f["id"], session)
        ]
    else:
        weeks = weeks_needing_import(session)

    if not weeks:
        log("THP Drive: keine neue KW")
        normalize_thp_sheet()
        return []

    log(f"THP Drive: importiere KW {weeks}")
    for week in weeks:
        result = analyze_ds_week(week, force=force, session=session)
        result["players"] = _rematch_players(result.get("players") or [])
        apply_week_to_thp_sheet(result)
    normalize_thp_sheet()
    return weeks


def rebuild_thp_from_drive(
    weeks: list[int] | None = None,
    *,
    force: bool = False,
) -> None:
    """OCR + Sheet-Update. Ohne weeks: nur neue/geänderte KWs (Cron-Pfad)."""
    session = _drive_session()
    folders = list_ds_thp_folders(session)
    if not folders:
        log("Keine DS-THP-KW* Ordner gefunden")
        return

    if weeks:
        wanted = set(weeks)
        folders = [f for f in folders if f["week"] in wanted]
        missing = wanted - {f["week"] for f in folders}
        for w in sorted(missing):
            log(f"DS-THP-KW {w}: Ordner nicht gefunden")
        for folder in folders:
            week = folder["week"]
            images = list_folder_images(folder["id"], session)
            if not images:
                log(f"DS-THP-KW {week}: leer – skip")
                continue
            result = analyze_ds_week(week, force=force, session=session)
            result["players"] = _rematch_players(result.get("players") or [])
            apply_week_to_thp_sheet(result)
        normalize_thp_sheet()
        return

    import_new_thp_weeks(force=force)
