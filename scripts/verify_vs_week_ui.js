#!/usr/bin/env node
"use strict";

const fs = require("fs");
const path = require("path");

const appPath = path.join(__dirname, "..", "dawn-dashboard", "app.js");
const formSnippet = fs.readFileSync(appPath, "utf8");
const weeksPath = path.join(__dirname, "..", "dawn-dashboard", "data", "vs_weeks.json");
const weeks = JSON.parse(fs.readFileSync(weeksPath, "utf8"));

const VS_DAILY_MIN = 7200000;
const VS_SAVE_MIN = 7200000;

function formatPointsDe(n) {
  return Number(n).toLocaleString("de-DE");
}

function vsWeekModeLabel(meta) {
  const mode = String(meta.VSWeekMode || "push").toLowerCase();
  if (mode === "push") {
    const minLabel = meta.VSWeekMin || formatPointsDe(VS_DAILY_MIN);
    return `PUSH · Min ${minLabel}`;
  }
  return `SAVE · MO–DO ${formatPointsDe(VS_SAVE_MIN)} · FR–SA OFFEN`;
}

const labelPush = vsWeekModeLabel({ VSWeekMode: "push", VSWeekMin: "7.200.000" });
if (!labelPush.includes("PUSH · Min") || labelPush.includes("Max")) {
  throw new Error(`bad push overview label: ${labelPush}`);
}

const labelSave = vsWeekModeLabel({ VSWeekMode: "save" });
if (
  !labelSave.includes("SAVE") ||
  !labelSave.includes("MO–DO") ||
  !labelSave.includes("7.200.000") ||
  !labelSave.includes("OFFEN") ||
  labelSave.includes("12.000.000") ||
  labelSave.includes("Outlier")
) {
  throw new Error(`bad save overview label: ${labelSave}`);
}

for (const needle of [
  "Höheres Minimum (optional)",
  "Minimum fest: <strong>7,2 Mio</strong>",
  "Mo–Do: <strong>7,2 Mio</strong>",
  "Fr–Sa: <strong>offen</strong>",
  "cfgElevatedMin",
  "cfgChampType",
  "cfgChampTitle",
  "cfgChampWinners",
  "activeChampionRule",
  "save_exact_and_closest",
  "computeChampionState",
  "exactHits",
  "champ-list",
  'type === "manual"',
  "Punkte-Regeln oder manuell",
  '["woche", "Woche"]',
  '["gesamt", "Gesamt"]',
  "<h3>Champion</h3>",
]) {
  if (!formSnippet.includes(needle)) throw new Error(`config UI missing: ${needle}`);
}
for (const banned of [
  "VS_SAVE_MON_MIN",
  "VS_OUTLIER_MAX",
  "saveOutlierMaxFromEntry",
  "VS_SAVE_OUTLIER_EXTREME",
  "VS_SAVE_CHAMPION_MAX",
  "isChampionEligible",
  "Outlier-Max Mo–Do",
  "Mo: <strong>12 Mio</strong>",
  "Champion VS",
  "<h3>Top VS</h3>",
  '["tag", "Tag"]',
  'champ-days">${dayRows}',
  "dh.hits.slice(0, 6)",
]) {
  if (formSnippet.includes(banned)) throw new Error(`stale outlier UI still present: ${banned}`);
}
if (formSnippet.includes("Max Punkte")) {
  throw new Error("old Max Punkte label still present");
}
if (!formSnippet.includes('Math.round(v).toLocaleString("de-DE")')) {
  throw new Error("fmtPts must use exact German integer grouping");
}
if (
  /function fmtPts\([\s\S]*?\/ 1_000_000[\s\S]*?\+ "M"/.test(formSnippet) ||
  /function fmtPts\([\s\S]*?maximumFractionDigits/.test(formSnippet)
) {
  throw new Error("fmtPts must not abbreviate points to M");
}

const renderVsMatch = formSnippet.match(/function renderVs\(el\) \{[\s\S]*?\n\}/);
if (!renderVsMatch) throw new Error("renderVs not found");
const renderVsBody = renderVsMatch[0];
for (const banned of [
  "renderChampionWidget",
  "includeBurnup: true",
  "renderVsBurnupChart",
  "maxRows: 35",
  "VS-Sheet",
  "matrixTable",
  'label: "Activity"',
  "activity:",
]) {
  if (renderVsBody.includes(banned)) {
    throw new Error(`VS tab must not include ${banned}`);
  }
}
if (!renderVsBody.includes("includeBurnup: false")) {
  throw new Error("VS tab compare must disable burn-up");
}
if (!renderVsBody.includes("vsTabLead()") || !formSnippet.includes("function vsTabLead")) {
  throw new Error("VS tab must show Save/Push quote via vsTabLead");
}
if (!renderVsBody.includes('label: "Wochensumme"')) {
  throw new Error("VS tab must have explicit Wochensumme column");
}
if (renderVsBody.includes('label: "VS Punkte"')) {
  throw new Error("VS tab must not use ambiguous VS Punkte column");
}
if (!renderVsBody.includes("vsWeekDayLabels") || !renderVsBody.includes("memberVsDayPoints")) {
  throw new Error("VS tab must render per-day columns from vsWeekDayLabels");
}
if (!renderVsBody.includes("memberVsWeekSum")) {
  throw new Error("VS tab Wochensumme must use memberVsWeekSum");
}
if (!formSnippet.includes("exakte Tageswerte + Wochensumme")) {
  throw new Error("VS lead must explain Tageswerte + Wochensumme");
}
if (!formSnippet.includes("includeBurnup: true")) {
  throw new Error("Overview compare must keep burn-up");
}
if (/<dt>Unnötig<\/dt>/.test(formSnippet)) {
  throw new Error("VS day compare must not show Unnötig");
}
if (formSnippet.includes('["Wochenmodus"') || formSnippet.includes('["Save-Minimum"')) {
  throw new Error("VS meta must not duplicate Wochenquote with mode/min chips");
}

const kw43 = (weeks.vsWeeks || []).find((w) => Number(w.year) === 2026 && Number(w.week) === 43);
if (!kw43 || !kw43.champion || kw43.champion.type !== "save_exact_and_closest") {
  throw new Error("KW43 missing save_exact_and_closest champion config");
}
if (Number(kw43.champion.day_target) !== 7200000) {
  throw new Error("KW43 day_target must be 7200000");
}

console.log("OK: overview labels", labelPush, "|", labelSave);
console.log("OK: dynamic champion UI; Tag tab removed; KW43 champion configured");
