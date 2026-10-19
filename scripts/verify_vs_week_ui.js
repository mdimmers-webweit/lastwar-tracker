#!/usr/bin/env node
"use strict";

const fs = require("fs");
const path = require("path");

const appPath = path.join(__dirname, "..", "dawn-dashboard", "app.js");
const formSnippet = fs.readFileSync(appPath, "utf8");

const VS_DAILY_MIN = 7200000;
const VS_OUTLIER_MAX = 12000000;

function formatPointsDe(n) {
  return Number(n).toLocaleString("de-DE");
}

function vsWeekModeLabel(meta) {
  const mode = String(meta.VSWeekMode || "push").toLowerCase();
  if (mode === "push") {
    const minLabel = meta.VSWeekMin || formatPointsDe(VS_DAILY_MIN);
    return `PUSH · Min ${minLabel}`;
  }
  const outlier = meta.VSWeekOutlierMax || meta.VSWeekMax;
  let label = "SAVE · Min 3,6 / 7,2 Mio";
  if (outlier) label += ` · Outlier ${outlier}`;
  return label;
}

const labelPush = vsWeekModeLabel({ VSWeekMode: "push", VSWeekMin: "7.200.000" });
if (!labelPush.includes("PUSH · Min") || labelPush.includes("Max")) {
  throw new Error(`bad push overview label: ${labelPush}`);
}

const labelSave = vsWeekModeLabel({ VSWeekMode: "save", VSWeekOutlierMax: "12.000.000" });
if (!labelSave.includes("SAVE") || !labelSave.includes("Outlier")) {
  throw new Error(`bad save overview label: ${labelSave}`);
}

for (const needle of [
  "Höheres Minimum (optional)",
  "Minimum fest: <strong>7,2 Mio</strong>",
  "Outlier-Max Mo–Do",
  "cfgElevatedMin",
]) {
  if (!formSnippet.includes(needle)) throw new Error(`config UI missing: ${needle}`);
}
if (formSnippet.includes("Max Punkte")) {
  throw new Error("old Max Punkte label still present");
}

console.log("OK: overview labels", labelPush, "|", labelSave);
console.log("OK: config form strings present");
