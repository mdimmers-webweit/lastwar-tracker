#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/analyze/members.py — Member-Tab 'DawN - Base' pflegen.

Datenquelle ist die Kills-Erfassung (workflow ``staerke_kills``). Der Tab wird
NICHT neu aufgebaut (er enthält weitere, manuell gepflegte Spalten), sondern
nur fortgeschrieben:

  - Member, die beim aktuellen Auslesen vorkommen, werden auf ``Active = 1``
    gesetzt; Member, die nicht mehr vorkommen, auf ``Active = 0`` (kein Löschen).
  - Neue Namen werden unten angehängt (Role aus Badge-OCR, Name, Active = 1).
  - Rang (Spalte A) wird bei bestehenden Membern aktualisiert, wenn sich R1–R5
    in der Kills-Erfassung ändert.

Nur die Spalten A (Role), B (Name, nur neu) und C (Active) werden geschrieben;
alle weiteren Spalten bleiben unberührt.
"""

import time

from src.analyze.base import (
    MEMBERS_TAB,
    get_or_create_worksheet,
    list_result_files, load_result,
    name_key, load_name_corrections, resolve_ocr_name,
    read_members_base, match_ocr_to_member, log,
)
from src.analyze.kills import run_pending_ocr as run_kills_ocr

SIM_THRESHOLD = 0.75      # identisch zum Kills-Tab, fängt OCR-Varianten
MIN_FREQ_NEW  = 2         # nur für NEUE Member: Mindesthäufigkeit gegen OCR-Phantome

# Abgegangene Spieler, die im Ranking (noch) auftauchen, aber nicht mehr zur
# Allianz gehören. Damit das OCR sie weder reaktiviert noch als neues Phantom
# anlegt, werden Namen, deren normalisierter Key einen dieser Teilstrings
# enthält, beim Einlesen komplett ignoriert (greift auch bei OCR-Varianten,
# z. B. japanische Zeichen, die Tesseract verstümmelt).
IGNORE_NAME_SUBSTRINGS: set[str] = set()


def _is_ignored(key: str) -> bool:
    return any(sub in key for sub in IGNORE_NAME_SUBSTRINGS)


def _latest_kills_date() -> str:
    dates = set()
    for path in list_result_files("staerke_kills"):
        d = load_result(path).get("datum", "")
        if d:
            dates.add(d)
    return max(dates) if dates else ""


def collect_seen_players(datum: str) -> dict[str, dict]:
    """
    Sammelt die beim letzten Auslesen (Datum ``datum``) gesehenen Spieler.
    Rückgabe: name_key -> {"display": str, "role": str, "freq": int}
    """
    corrections = load_name_corrections()
    freq:    dict[str, dict[str, int]] = {}
    roles:   dict[str, dict[str, int]] = {}

    for path in list_result_files("staerke_kills"):
        data = load_result(path)
        if data.get("datum", "") != datum:
            continue
        for e in data.get("eintraege", []):
            raw = str(e.get("name", "")).strip()
            if not raw:
                continue
            name = resolve_ocr_name(raw, corrections)
            key  = name_key(name)
            if not key or _is_ignored(key):
                continue
            freq.setdefault(key, {})
            freq[key][name] = freq[key].get(name, 0) + 1
            ar = str(e.get("alliance_rank", "")).strip().upper()
            if ar in {"R1", "R2", "R3", "R4", "R5"}:
                roles.setdefault(key, {})
                roles[key][ar] = roles[key].get(ar, 0) + 1

    players: dict[str, dict] = {}
    for key, variants in freq.items():
        total   = sum(variants.values())
        display = max(variants, key=variants.get)
        role    = max(roles[key], key=roles[key].get) if roles.get(key) else ""
        players[key] = {"display": display, "role": role, "freq": total}
    return players


def _best_existing_match(key: str, existing_keys: list[str]) -> str | None:
    # exakt → Similarity SIM_THRESHOLD → CJK-Containment (z. B. 優奈Yuna -> "yuna",
    # OCR "278yuna"/"7ryuna"), damit bestehende CJK-Mitglieder aktiv bleiben und
    # ihre OCR-Varianten nicht als Phantom-Neuzugang angelegt werden.
    return match_ocr_to_member(key, existing_keys, threshold=SIM_THRESHOLD)


def _member_display_name(key: str, names_by_key: dict[str, str]) -> str:
    return names_by_key.get(key, key)


def _log_member_changes(plan: dict) -> None:
    names_by_key = plan["names"]
    role_of = plan["role_of"]

    if plan["new_members"]:
        parts = []
        for role, name in plan["new_members"]:
            parts.append(f"{name} ({role})" if role else name)
        log("Neue Member erkannt: " + ", ".join(parts))

    if plan["role_updates"]:
        parts = []
        for key, new_role in sorted(
            plan["role_updates"].items(),
            key=lambda item: _member_display_name(item[0], names_by_key).lower(),
        ):
            old_role = role_of.get(key, "")
            display = _member_display_name(key, names_by_key)
            parts.append(f"{display}: {old_role or '-'} -> {new_role}")
        log("Rang geaendert: " + ", ".join(parts))


def plan_member_update() -> dict:
    """
    Berechnet (ohne zu schreiben), welche Member aktiv/inaktiv werden und welche
    neu hinzukommen. Rückgabe enthält alles für Anzeige und Schreiben.
    """
    datum   = _latest_kills_date()
    seen    = collect_seen_players(datum)
    names, row_of, _role_of = read_members_base()
    existing_keys = list(row_of.keys())

    # gesehene Member-Keys auf bestehende Member abbilden
    seen_member_keys: set[str] = set()
    new_candidates:   dict[str, dict] = {}
    for skey, info in seen.items():
        match = _best_existing_match(skey, existing_keys)
        if match:
            # Bestehender Member: jede Sichtung (auch 1x) zählt als aktiv.
            seen_member_keys.add(match)
        elif info["freq"] >= MIN_FREQ_NEW:
            # Unbekannter Name: nur als neuer Member vormerken, wenn er
            # mehrfach auftaucht (1x = wahrscheinlich OCR-Rauschen, ignorieren).
            new_candidates[skey] = info

    # neue Kandidaten untereinander zusammenführen (OCR-Varianten)
    merged_new: dict[str, dict] = {}
    for skey, info in sorted(new_candidates.items(), key=lambda kv: -kv[1]["freq"]):
        match = _best_existing_match(skey, list(merged_new.keys()))
        if match:
            merged_new[match]["freq"] += info["freq"]
            if info.get("role"):
                votes = merged_new[match].setdefault("_role_votes", {})
                votes[info["role"]] = votes.get(info["role"], 0) + info["freq"]
        else:
            merged_new[skey] = dict(info)
            if info.get("role"):
                merged_new[skey]["_role_votes"] = {info["role"]: info["freq"]}

    for info in merged_new.values():
        votes = info.pop("_role_votes", None)
        if votes and not info.get("role"):
            info["role"] = max(votes, key=votes.get)

    activate   = [k for k in existing_keys if k in seen_member_keys]
    deactivate = [k for k in existing_keys if k not in seen_member_keys]

    # Rang (Spalte A) aus Kills-Badge-OCR: häufigster R1–R5 pro Roster-Member.
    role_votes: dict[str, dict[str, int]] = {}
    for skey, info in seen.items():
        match = _best_existing_match(skey, existing_keys)
        if not match or not info.get("role"):
            continue
        role_votes.setdefault(match, {})
        ar = info["role"]
        role_votes[match][ar] = role_votes[match].get(ar, 0) + info["freq"]

    role_updates: dict[str, str] = {}
    for mk, votes in role_votes.items():
        new_role = max(votes, key=votes.get)
        if new_role and _role_of.get(mk, "") != new_role:
            role_updates[mk] = new_role

    return {
        "datum":       datum,
        "row_of":      row_of,
        "role_of":     _role_of,
        "names":       {name_key(n): n for n in names},
        "activate":    activate,
        "deactivate":  deactivate,
        "new_members": [(v["role"], v["display"]) for v in merged_new.values()],
        "role_updates": role_updates,
        "seen_count":  len(seen),
    }


def rebuild_members_sheet(dry_run: bool = False) -> dict:
    # Members basiert auf den Kills-Results — OCR sicherstellen
    run_kills_ocr()

    plan = plan_member_update()
    log(f"Members-Plan (Datum {plan['datum']}): "
        f"{len(plan['activate'])} aktiv, {len(plan['deactivate'])} inaktiv, "
        f"{len(plan['new_members'])} neu, {len(plan['role_updates'])} Rang-Updates")
    _log_member_changes(plan)

    if not plan["datum"] or plan["seen_count"] == 0:
        log("Keine aktuellen Kills-Daten gesehen — Active wird NICHT verändert "
            "(Schutz vor Massen-Inaktivierung).")
        return plan

    if dry_run:
        return plan

    ws       = get_or_create_worksheet(MEMBERS_TAB)
    row_of   = plan["row_of"]

    # 1) Active-Spalte (C) und Rang (A) in-place setzen
    updates = []
    for key in plan["activate"]:
        updates.append({"range": f"C{row_of[key]}", "values": [["1"]]})
    for key in plan["deactivate"]:
        updates.append({"range": f"C{row_of[key]}", "values": [["0"]]})
    for key, role in plan["role_updates"].items():
        updates.append({"range": f"A{row_of[key]}", "values": [[role]]})
    if updates:
        ws.batch_update(updates, value_input_option="RAW")
        time.sleep(1)

    # 2) Neue Member anhängen (nur A:C)
    new_rows = [[role, name, "1"] for (role, name) in plan["new_members"]]
    if new_rows:
        start = max(row_of.values(), default=1) + 1
        end   = start + len(new_rows) - 1
        if ws.row_count < end:
            ws.add_rows(end - ws.row_count)
        ws.update(values=new_rows, range_name=f"A{start}:C{end}", value_input_option="RAW")
        time.sleep(1)

    log(f"DawN - Base aktualisiert: {len(plan['activate'])} aktiv, "
        f"{len(plan['deactivate'])} inaktiv, {len(new_rows)} neu angehängt, "
        f"{len(plan['role_updates'])} Rang-Updates")
    return plan
