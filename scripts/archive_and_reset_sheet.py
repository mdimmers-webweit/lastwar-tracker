#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Archive dawn_tracker without creating a new Drive file (SA quota=0).

1) Export full spreadsheet as XLSX + JSON dump to ~/lastwar/archive/
2) Wipe tracker tabs on live sheet; keep DawN - Base + Name Corrections + legend
3) Park local results/captures so Analyze cannot refill old numbers
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

from src.analyze.base import (
    GOOGLE_SERVICE_ACCOUNT,
    MEMBERS_TAB,
    SCOPES,
    SHEET_ID,
    get_or_create_worksheet,
    get_spreadsheet,
    log,
)

BERLIN = ZoneInfo("Europe/Berlin")
STAMP = datetime.now(BERLIN).strftime("%Y-%m-%d")
STAMP_COMPACT = datetime.now(BERLIN).strftime("%Y%m%d_%H%M")
BASE_DIR = os.path.expanduser("~/lastwar")
ARCHIVE_DIR = os.path.join(BASE_DIR, "archive", f"dawn_tracker_{STAMP_COMPACT}")

WIPE_TABS = [
    "VS",
    "Kills",
    "Donations",
    "THP",
    "VS Opponent",
    "VS Compare",
    "OCR Issues",
    "Missing Entries",
    "Season - Crystal Gold",
    "Season - Mutual Assistance",
    "Season - Clean Up",
    "Season - Conquest",
    "Season - Defeat",
]

DASHBOARD_HEADERS = [
    "Role",
    "Name",
    "Active",
    "T1",
    "THP",
    "Donations",
    "Kills",
    "Events",
    "DS",
    "CS",
    "Season Activity",
    "Activity",
    "VS Flag",
]


def drive_session() -> AuthorizedSession:
    creds = service_account.Credentials.from_service_account_file(
        GOOGLE_SERVICE_ACCOUNT, scopes=SCOPES
    )
    return AuthorizedSession(creds)


def export_xlsx(session: AuthorizedSession, dest: str) -> None:
    url = f"https://www.googleapis.com/drive/v3/files/{SHEET_ID}/export"
    r = session.get(
        url,
        params={
            "mimeType": (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
        },
        stream=True,
    )
    r.raise_for_status()
    with open(dest, "wb") as f:
        for chunk in r.iter_content(chunk_size=1024 * 256):
            if chunk:
                f.write(chunk)
    size = os.path.getsize(dest)
    log(f"XLSX-Export: {dest} ({size / 1e6:.1f} MB)")


def dump_all_tabs_json(dest: str) -> None:
    ss = get_spreadsheet()
    payload = {
        "archived_at": STAMP,
        "sheet_id": SHEET_ID,
        "sheet_title": ss.title,
        "tabs": {},
    }
    for ws in ss.worksheets():
        rows = ws.get_all_values()
        payload["tabs"][ws.title] = rows
        log(f"JSON-Dump Tab: {ws.title} ({len(rows)} Zeilen)")
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    log(f"JSON-Dump: {dest} ({os.path.getsize(dest) / 1e6:.1f} MB)")


def wipe_tab(title: str) -> None:
    try:
        ws = get_spreadsheet().worksheet(title)
    except Exception as e:
        log(f"Skip {title}: {e}")
        return
    ws.clear()
    if title in ("VS", "Donations"):
        ws.update([["Name", "Latest", "Weekly Avg"]], "A1", value_input_option="RAW")
    elif title == "Kills":
        ws.update([["Name"]], "A1", value_input_option="RAW")
    elif title == "THP":
        ws.update([["Rank", "Name"]], "A1", value_input_option="RAW")
    elif title.startswith("Season -"):
        ws.update([["Name", "Latest", "Daily Gain"]], "A1", value_input_option="RAW")
    elif title == "VS Opponent":
        ws.update([["Name", "Latest"]], "A1", value_input_option="RAW")
    elif title == "VS Compare":
        ws.update([["Name"]], "A1", value_input_option="RAW")
    elif title == "OCR Issues":
        ws.update(
            [["Date", "Workflow", "Issue", "Detail"]], "A1", value_input_option="RAW"
        )
    elif title == "Missing Entries":
        ws.update([["Name", "Missing"]], "A1", value_input_option="RAW")
    log(f"Geleert: {title}")


def reset_dashboard_keep_team_and_legend() -> int:
    base = get_or_create_worksheet(MEMBERS_TAB).get_all_values()
    dash = get_or_create_worksheet("Dashboard")
    old = dash.get_all_values()
    legend_rows = []
    for row in old:
        while len(row) < 15:
            row.append("")
        label, value = row[13], row[14]
        if label or value:
            legend_rows.append((label, value))
    if not legend_rows:
        legend_rows = [("Legend", "Value")]

    members = []
    for row in base[1:]:
        if len(row) < 2 or not str(row[1]).strip():
            continue
        role = row[0] if row else ""
        name = row[1]
        active = row[2] if len(row) > 2 else ""
        members.append([role, name, active] + [""] * (len(DASHBOARD_HEADERS) - 3))

    max_rows = max(len(members) + 1, len(legend_rows))
    grid = []
    for i in range(max_rows):
        if i == 0:
            row = DASHBOARD_HEADERS[:]
        elif i - 1 < len(members):
            row = members[i - 1][:]
        else:
            row = [""] * len(DASHBOARD_HEADERS)
        while len(row) < 13:
            row.append("")
        lab, val = legend_rows[i] if i < len(legend_rows) else ("", "")
        grid.append(row[:13] + [lab, val])

    dash.clear()
    dash.update(grid, "A1", value_input_option="RAW")
    log(f"Dashboard neu: {len(members)} Mitglieder")
    return len(members)


def note_on_archiv_tab(archive_path: str, xlsx_path: str) -> None:
    ws = get_or_create_worksheet("Archiv", rows=50, cols=5)
    existing = ws.get_all_values()
    stamp_row = [
        STAMP,
        "Fresh start",
        f"XLSX: {xlsx_path}",
        f"JSON: {archive_path}",
        "Tracker-Tabs geleert; DawN - Base behalten",
    ]
    if existing:
        ws.insert_rows([stamp_row], row=1)
    else:
        ws.update(
            [["Datum", "Aktion", "XLSX", "JSON", "Notiz"], stamp_row],
            "A1",
            value_input_option="RAW",
        )
    log("Archiv-Tab vermerkt")


def park_local() -> None:
    dest_root = os.path.join(ARCHIVE_DIR, "runtime")
    os.makedirs(dest_root, exist_ok=True)
    for name in ("results", "captures"):
        src = os.path.join(BASE_DIR, name)
        dest = os.path.join(dest_root, name)
        if os.path.isdir(src) and not os.path.exists(dest):
            shutil.move(src, dest)
            os.makedirs(src, exist_ok=True)
            log(f"{name} → {dest}")
        else:
            log(f"Skip move {name}")
    dj = os.path.join(BASE_DIR, "dawn-dashboard", "data", "dashboard.json")
    if os.path.isfile(dj):
        shutil.copy2(dj, os.path.join(ARCHIVE_DIR, "dashboard.json.bak"))
        with open(dj, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "meta": {"reset": STAMP, "note": "fresh start after archive"},
                    "members": [],
                    "sheets": {},
                },
                f,
                ensure_ascii=False,
                indent=2,
            )
        log("dashboard.json Stub")


def main() -> int:
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    log(f"=== ARCHIVE+RESET → {ARCHIVE_DIR} ===")
    session = drive_session()
    xlsx = os.path.join(ARCHIVE_DIR, f"dawn_tracker_ARCHIV_{STAMP}.xlsx")
    export_xlsx(session, xlsx)
    jpath = os.path.join(ARCHIVE_DIR, f"dawn_tracker_ARCHIV_{STAMP}.json")
    dump_all_tabs_json(jpath)

    base_n = len(get_or_create_worksheet(MEMBERS_TAB).get_all_values()) - 1
    log(f"DawN - Base vor Reset: {base_n} Zeilen")

    for tab in WIPE_TABS:
        wipe_tab(tab)
    n = reset_dashboard_keep_team_and_legend()
    note_on_archiv_tab(jpath, xlsx)

    base_n2 = len(get_or_create_worksheet(MEMBERS_TAB).get_all_values()) - 1
    if base_n2 != base_n:
        log(f"FEHLER: Base geändert {base_n} → {base_n2}")
        return 1

    park_local()
    meta = {
        "archive_dir": ARCHIVE_DIR,
        "xlsx": xlsx,
        "json": jpath,
        "members_kept": n,
        "sheet_id": SHEET_ID,
        "live_url": f"https://docs.google.com/spreadsheets/d/{SHEET_ID}",
    }
    with open(os.path.join(ARCHIVE_DIR, "MANIFEST.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    log("=== DONE ===")
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
