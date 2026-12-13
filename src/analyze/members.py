#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/analyze/members.py — Member-Tab 'DawN - Base' pflegen.

Datenquelle ist die Kills-Erfassung (workflow ``staerke_kills``). Der Tab wird
NICHT neu aufgebaut (er enthält weitere, manuell gepflegte Spalten), sondern
nur fortgeschrieben:

  - Member, die beim aktuellen Auslesen vorkommen, werden auf ``Active = 1``
    gesetzt; Member, die nicht mehr vorkommen, auf ``Active = 0`` (kein Löschen
    hier — ``lastwar_maintain.py`` verschiebt Active=0 nach Tab *Archiv*).
  - Neue Namen aus dem **neuesten** Kills-Tag werden unten angehängt
    (Role aus Badge-OCR, Name, Active = 1). Ohne erkennbaren Rang (R1–R5)
    wird niemand neu angelegt. Ältere Tage zählen nicht (sonst würden
    archivierte Namen über das Fenster wieder als „neu“ auftauchen).
  - Rang (Spalte A) wird bei bestehenden Membern aktualisiert, wenn sich R1–R5
    in der Kills-Erfassung ändert.
  - Spalte B wird umbenannt, wenn der Sheet-Name ein OCR-Alias aus
    *Name Corrections* ist (z. B. ``FaulerGrummelkopf`` → ``GrummelGriesgram``).

Nur die Spalten A (Role), B (Name) und C (Active) werden geschrieben;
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

# Abgegangene Spieler, die im Ranking (noch) auftauchen, aber nicht mehr zur
# Allianz gehören. Damit das OCR sie weder reaktiviert noch als neues Phantom
# anlegt, werden Namen, deren normalisierter Key einen dieser Teilstrings
# enthält, beim Einlesen komplett ignoriert (greift auch bei OCR-Varianten,
# z. B. japanische Zeichen, die Tesseract verstümmelt).
IGNORE_NAME_SUBSTRINGS: set[str] = {"receiv"}   # z. B. "...Gifts received!" (UI-Text, kein Name)
ALLIANCE_RANKS = {"R1", "R2", "R3", "R4", "R5"}


def _is_ignored(key: str) -> bool:
    return any(sub in key for sub in IGNORE_NAME_SUBSTRINGS)


def _has_rank(role: str) -> bool:
    return role.strip().upper() in ALLIANCE_RANKS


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
            if ar in ALLIANCE_RANKS:
                roles.setdefault(key, {})
                roles[key][ar] = roles[key].get(ar, 0) + 1

    players: dict[str, dict] = {}
    for key, variants in freq.items():
        total   = sum(variants.values())
        display = max(variants, key=variants.get)
        role    = max(roles[key], key=roles[key].get) if roles.get(key) else ""
        players[key] = {"display": display, "role": role, "freq": total}
    return players


def _member_alias_keys(display: str, corrections: dict[str, str]) -> set[str]:
    """Alle name_keys, unter denen dieser Member (Sheet- oder OCR-Name) erkannt wird."""
    keys: set[str] = set()
    display = display.strip()
    if not display:
        return keys
    keys.add(name_key(display))
    canonical = resolve_ocr_name(display, corrections)
    if canonical:
        keys.add(name_key(canonical))
    for ocr, correct in corrections.items():
        c = correct.strip()
        if c == display or (canonical and c == canonical):
            keys.add(name_key(ocr))
    return {k for k in keys if k}


def _build_alias_lookup(
    names_by_key: dict[str, str],
    row_of: dict[str, int],
    corrections: dict[str, str],
) -> dict[str, str]:
    """alias name_key → primaerer Member-Key (Sheet-Zeile).

    Mehrere Zeilen mit demselben kanonischen Namen (Duplikate/Altnamen) werden
    auf die Zeile gemappt, deren Anzeigename bereits dem Ziel aus *Name
    Corrections* entspricht, sonst auf die niedrigste Zeilennummer.
    """
    by_canonical: dict[str, list[str]] = {}
    for key, display in names_by_key.items():
        canonical = resolve_ocr_name(display, corrections)
        ckey = name_key(canonical) if canonical else name_key(display)
        if ckey:
            by_canonical.setdefault(ckey, []).append(key)

    lookup: dict[str, str] = {}
    for _ckey, member_keys in by_canonical.items():
        def _rank(k: str) -> tuple[int, int]:
            display = names_by_key[k]
            canonical = resolve_ocr_name(display, corrections)
            is_target = display.strip() == canonical.strip()
            return (0 if is_target else 1, row_of.get(k, 99999))

        primary = min(member_keys, key=_rank)
        for k in member_keys:
            for alias in _member_alias_keys(names_by_key[k], corrections):
                lookup[alias] = primary
    return lookup


def _match_existing_member(
    key: str,
    alias_lookup: dict[str, str],
    existing_keys: list[str],
) -> str | None:
    if key in alias_lookup:
        return alias_lookup[key]
    return match_ocr_to_member(key, existing_keys, threshold=SIM_THRESHOLD)


def _duplicate_alias_keys(
    names_by_key: dict[str, str],
    corrections: dict[str, str],
) -> set[str]:
    """Sheet-Zeilen, deren Name nur OCR-Alias eines *anderen* Base-Members ist.

    Beispiel: ``MarcH`` steht noch in Base, kanonisch ist ``MarchH`` (Name
    Corrections). Similarity matcht ``march``/``marchh`` absichtlich nicht
    (Prefix-Schutz wie ``lolop13``/``lolop132``) — ohne diese Markierung könnte
    die Alias-Zeile wieder Active=1 werden oder parallel existieren.
    """
    dupes: set[str] = set()
    for key, display in names_by_key.items():
        canonical = resolve_ocr_name(display, corrections)
        if not canonical:
            continue
        ckey = name_key(canonical)
        if ckey and ckey != key and ckey in names_by_key:
            dupes.add(key)
    return dupes


def _plan_name_renames(
    names_by_key: dict[str, str],
    row_of: dict[str, int],
    corrections: dict[str, str],
) -> dict[str, str]:
    """member_key → neuer Anzeigename (Spalte B), wenn Sheet-Name ein OCR-Alias ist."""
    canonical_owner: dict[str, str] = {}
    renames: dict[str, str] = {}

    for key, display in sorted(names_by_key.items(), key=lambda kv: row_of.get(kv[0], 99999)):
        canonical = resolve_ocr_name(display, corrections)
        if not canonical or canonical.strip() == display.strip():
            ckey = name_key(display)
            if ckey and ckey not in canonical_owner:
                canonical_owner[ckey] = key
            continue

        ckey = name_key(canonical)
        # Kanonischer Name schon als eigene Zeile vorhanden (z. B. MarcH + MarchH):
        # nicht umbenennen → sonst doppelter Anzeigename; Alias-Zeile bleibt inaktiv.
        if ckey in names_by_key and ckey != key:
            continue
        if ckey in canonical_owner and canonical_owner[ckey] != key:
            continue

        renames[key] = canonical.strip()
        if ckey:
            canonical_owner[ckey] = key

    return renames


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

    if plan.get("name_renames"):
        parts = []
        for key, new_name in sorted(
            plan["name_renames"].items(),
            key=lambda item: _member_display_name(item[0], names_by_key).lower(),
        ):
            old_name = names_by_key.get(key, key)
            parts.append(f"{old_name} -> {new_name}")
        log("Name aktualisiert: " + ", ".join(parts))


def plan_member_update() -> dict:
    """
    Berechnet (ohne zu schreiben), welche Member aktiv/inaktiv werden und welche
    neu hinzukommen. Rückgabe enthält alles für Anzeige und Schreiben.
    """
    datum       = _latest_kills_date()
    seen        = collect_seen_players(datum)
    names, row_of, _role_of = read_members_base()
    names_by_key = {name_key(n): n for n in names}
    existing_keys = list(row_of.keys())
    corrections = load_name_corrections()
    alias_lookup = _build_alias_lookup(names_by_key, row_of, corrections)
    name_renames = _plan_name_renames(names_by_key, row_of, corrections)
    alias_dupes = _duplicate_alias_keys(names_by_key, corrections)
    if alias_dupes:
        log(
            "OCR-Alias-Duplikate in Base (bleiben inaktiv): "
            + ", ".join(
                sorted(names_by_key[k] for k in alias_dupes if k in names_by_key)
            )
        )

    # gesehene Member-Keys (aktuellster Tag) auf bestehende Member abbilden.
    # Fuer Aktiv/Inaktiv und Neuzugaenge zaehlt nur der juengste Kills-Tag.
    # Ohne Rang (weder im Sheet noch im heutigen Badge-OCR) gilt der Name als
    # nicht im Ranking gefunden → inaktiv, kein Phantom-Neuzugang.
    seen_member_keys: set[str] = set()
    for skey, info in seen.items():
        match = _match_existing_member(skey, alias_lookup, existing_keys)
        if not match or match in alias_dupes:
            continue
        if _has_rank(_role_of.get(match, "")) or _has_rank(info.get("role", "")):
            seen_member_keys.add(match)

    # Neue Member nur aus dem heutigen Kills-Tag (mit Rang). Ein Mehrtagesfenster
    # hat archivierte Namen aus aelteren Captures wieder angehaengt.
    new_candidates: dict[str, dict] = {}
    for skey, info in seen.items():
        if _match_existing_member(skey, alias_lookup, existing_keys):
            continue
        # Belt-and-suspenders: Correction-Ziel liegt schon in Base (auch wenn
        # Similarity Prefix-Paare wie MarcH/MarchH ablehnt).
        canon = resolve_ocr_name(info.get("display", ""), corrections)
        ckey = name_key(canon) if canon else ""
        if ckey and (
            ckey in names_by_key
            or _match_existing_member(ckey, alias_lookup, existing_keys)
        ):
            match = _match_existing_member(ckey, alias_lookup, existing_keys) or (
                ckey if ckey in names_by_key else None
            )
            if match and match not in alias_dupes:
                if _has_rank(_role_of.get(match, "")) or _has_rank(info.get("role", "")):
                    seen_member_keys.add(match)
            continue
        if _has_rank(info.get("role", "")):
            new_candidates[skey] = info

    # neue Kandidaten untereinander zusammenführen (OCR-Varianten)
    merged_new: dict[str, dict] = {}
    for skey, info in sorted(new_candidates.items(), key=lambda kv: -kv[1]["freq"]):
        match = _match_existing_member(skey, alias_lookup, list(merged_new.keys()))
        if not match:
            # Prefix-OCR-Varianten (MarcH vs MarchH) ohne Base-Treffer mergen:
            # gleicher Correction-Kanon → ein Neuzugang (längerer/korrigierter Name).
            canon = resolve_ocr_name(info.get("display", ""), corrections)
            ckey = name_key(canon) if canon else ""
            if ckey:
                for mk, minfo in merged_new.items():
                    m_canon = resolve_ocr_name(minfo.get("display", ""), corrections)
                    if name_key(m_canon) == ckey:
                        match = mk
                        break
        if match:
            merged_new[match]["freq"] += info["freq"]
            if info.get("role"):
                votes = merged_new[match].setdefault("_role_votes", {})
                votes[info["role"]] = votes.get(info["role"], 0) + info["freq"]
            # Bevorzuge den korrigierten/kanonischen Anzeigenamen
            canon = resolve_ocr_name(info.get("display", ""), corrections)
            if canon and canon.strip() != merged_new[match].get("display", "").strip():
                if name_key(canon) == name_key(
                    resolve_ocr_name(merged_new[match].get("display", ""), corrections)
                ):
                    # längerer Key meist vollständiger (MarchH > MarcH)
                    if len(name_key(canon)) >= len(
                        name_key(merged_new[match].get("display", ""))
                    ):
                        merged_new[match]["display"] = canon.strip()
        else:
            merged_new[skey] = dict(info)
            if info.get("role"):
                merged_new[skey]["_role_votes"] = {info["role"]: info["freq"]}

    for _skey, info in list(merged_new.items()):
        votes = info.pop("_role_votes", None)
        if votes and not info.get("role"):
            info["role"] = max(votes, key=votes.get)

    skipped = [v["display"] for v in merged_new.values() if not _has_rank(v.get("role", ""))]
    if skipped:
        log("Neue Namen ohne Rang ignoriert: " + ", ".join(skipped))
    merged_new = {
        k: v for k, v in merged_new.items() if _has_rank(v.get("role", ""))
    }

    activate = [
        k for k in existing_keys if k in seen_member_keys and k not in alias_dupes
    ]
    deactivate = [
        k for k in existing_keys if k not in seen_member_keys or k in alias_dupes
    ]

    # Rang (Spalte A) aus Kills-Badge-OCR: häufigster R1–R5 pro Roster-Member.
    role_votes: dict[str, dict[str, int]] = {}
    for skey, info in seen.items():
        match = _match_existing_member(skey, alias_lookup, existing_keys)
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
        "name_renames": name_renames,
        "seen_count":  len(seen),
    }


def rebuild_members_sheet(dry_run: bool = False) -> dict:
    # Members basiert auf den Kills-Results — OCR sicherstellen
    run_kills_ocr()

    plan = plan_member_update()
    log(f"Members-Plan (Datum {plan['datum']}): "
        f"{len(plan['activate'])} aktiv, {len(plan['deactivate'])} inaktiv, "
        f"{len(plan['new_members'])} neu, {len(plan['role_updates'])} Rang-Updates, "
        f"{len(plan.get('name_renames', {}))} Namens-Updates")
    _log_member_changes(plan)

    if not plan["datum"] or plan["seen_count"] == 0:
        log("Keine aktuellen Kills-Daten gesehen — Active wird NICHT verändert "
            "(Schutz vor Massen-Inaktivierung).")
        return plan

    if dry_run:
        return plan

    ws       = get_or_create_worksheet(MEMBERS_TAB)
    row_of   = plan["row_of"]

    # 1) Active (C), Rang (A) und Namens-Alias (B) in-place setzen
    updates = []
    for key in plan["activate"]:
        updates.append({"range": f"C{row_of[key]}", "values": [["1"]]})
    for key in plan["deactivate"]:
        updates.append({"range": f"C{row_of[key]}", "values": [["0"]]})
    for key, role in plan["role_updates"].items():
        updates.append({"range": f"A{row_of[key]}", "values": [[role]]})
    for key, new_name in plan.get("name_renames", {}).items():
        updates.append({"range": f"B{row_of[key]}", "values": [[new_name]]})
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
        f"{len(plan['role_updates'])} Rang-Updates, "
        f"{len(plan.get('name_renames', {}))} Namens-Updates")
    return plan
