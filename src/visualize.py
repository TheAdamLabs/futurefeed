"""
visualize.py -- Build a self-contained D3.js causality flow visualization.

Layout: fixed grid, X = time buckets (columns), Y = ranked clusters (rows).
- Edges colored blue→gold by weight, thickness by strength.
- Dashed gold vertical line separates historical from PREDICTED column.
- Predicted topics shown as ghost nodes in the rightmost column.
- Hover tooltips work properly (not raw HTML).

Usage:
    python visualize.py feeds/                      # combined, last 16 buckets
    python visualize.py feeds/ --last-buckets 10
    python visualize.py feeds/ --top-per-bucket 6
    python visualize.py feeds/ --min-weight 0.32
    python visualize.py feeds/ --no-open
"""

import argparse
import json
import re
import sys
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))


# ── HTML / D3 template ─────────────────────────────────────────────────────

_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>RSS Causality Graph</title>
<style>
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
  background: #0d0f1a;
  font-family: Inter, system-ui, -apple-system, sans-serif;
  color: #ccc;
  overflow: hidden;
  height: 100dvh;
  display: flex;
  flex-direction: column;
}
#topbar {
  flex-shrink: 0;
  height: 40px;
  background: #080a12;
  border-bottom: 1px solid #1e2235;
  display: flex;
  align-items: center;
  padding: 0 16px;
  gap: 16px;
  z-index: 10;
}
#topbar h1 { font-size: 13px; font-weight: 600; color: #e8e8e8; white-space: nowrap; }
#legend {
  display: flex;
  align-items: center;
  gap: 18px;
  margin-left: 24px;
  font-size: 10px;
  color: #888;
}
.leg-item { display: flex; align-items: center; gap: 5px; }
.leg-swatch {
  width: 40px; height: 4px; border-radius: 2px;
}
.leg-dot { width: 10px; height: 10px; border-radius: 50%; }
#meta { margin-left: auto; font-size: 10px; color: #555; white-space: nowrap; }
#scroll-wrap {
  flex: 1;
  overflow-x: auto;
  overflow-y: auto;
  position: relative;
}
svg#chart { display: block; }

/* tooltip */
#tip {
  position: fixed;
  display: none;
  background: #1a1d2e;
  border: 1px solid #2e3250;
  border-radius: 8px;
  padding: 10px 14px;
  max-width: 320px;
  font-size: 11px;
  line-height: 1.6;
  color: #ddd;
  pointer-events: none;
  z-index: 100;
  box-shadow: 0 4px 24px rgba(0,0,0,0.6);
}
#tip .tip-title { font-size: 12px; font-weight: 600; color: #fff; margin-bottom: 6px; }
#tip .tip-row { color: #999; }
#tip .tip-row b { color: #ddd; }
#tip .tip-kw { margin-top: 4px; }
#tip .tip-kw span {
  display: inline-block;
  background: #252840;
  border-radius: 3px;
  padding: 1px 5px;
  margin: 1px 2px 1px 0;
  font-size: 10px;
  color: #aac;
}
/* prediction zone */
.pred-zone { fill: rgba(60, 45, 5, 0.35); }
.pred-line { stroke: #e8a020; stroke-width: 2; stroke-dasharray: 7,4; }
.pred-label { fill: #e8a020; font-size: 11px; font-weight: 700; letter-spacing: .05em; }
.pred-sublabel { fill: #a07010; font-size: 9px; }
/* column axis label */
.col-label { fill: #445; font-size: 9px; text-anchor: middle; }
/* node ring (driver indicator) */
.driver-ring { stroke: #f5c842; fill: none; stroke-width: 2.5; }

/* ── Modal ── */
#modal-backdrop {
  display: none;
  position: fixed; inset: 0;
  background: rgba(0,0,0,0.65);
  z-index: 200;
}
#modal {
  display: none;
  position: fixed;
  top: 50%; left: 50%;
  transform: translate(-50%, -50%);
  width: min(780px, 92vw);
  max-height: 82vh;
  background: #12152a;
  border: 1px solid #2a2e50;
  border-radius: 12px;
  z-index: 201;
  overflow: hidden;
  display: none;
  flex-direction: column;
  box-shadow: 0 12px 60px rgba(0,0,0,0.8);
}
#modal-header {
  flex-shrink: 0;
  padding: 18px 22px 12px;
  border-bottom: 1px solid #1e2240;
  display: flex; align-items: flex-start; gap: 12px;
}
#modal-header h2 { flex: 1; font-size: 15px; font-weight: 600; color: #eee; line-height: 1.4; margin: 0; }
#modal-close {
  flex-shrink: 0;
  background: none; border: none; cursor: pointer;
  color: #666; font-size: 18px; line-height: 1; padding: 2px 4px;
  border-radius: 4px;
}
#modal-close:hover { background: #1e2240; color: #aaa; }
#modal-body {
  flex: 1; overflow-y: auto;
  padding: 16px 22px 20px;
  scrollbar-width: thin; scrollbar-color: #2a2e50 transparent;
}
.modal-meta { display: flex; flex-wrap: wrap; gap: 8px 24px; margin-bottom: 14px; font-size: 11px; color: #888; }
.modal-meta b { color: #ccc; }
.modal-kw { margin: 8px 0 14px; }
.modal-kw span {
  display: inline-block; background: #1c2040; border-radius: 3px;
  padding: 2px 7px; margin: 2px 3px 2px 0; font-size: 10px; color: #aac;
}
.modal-section { margin-top: 14px; }
.modal-section h3 { font-size: 11px; font-weight: 600; color: #778; text-transform: uppercase;
  letter-spacing: .06em; margin: 0 0 8px; border-bottom: 1px solid #1e2240; padding-bottom: 4px; }
.modal-conn-list { list-style: none; margin: 0; padding: 0; }
.modal-conn-list li {
  display: flex; align-items: center; gap: 8px;
  padding: 5px 8px; border-radius: 5px; cursor: pointer; font-size: 11px; color: #bbb;
}
.modal-conn-list li:hover { background: #1c2245; }
.modal-conn-list .conn-w {
  flex-shrink: 0; width: 36px; text-align: right;
  font-size: 10px; color: #778;
}
.modal-conn-list .conn-bar-wrap {
  flex-shrink: 0; width: 60px; height: 4px; background: #1a1d30; border-radius: 2px; overflow: hidden;
}
.modal-conn-bar { height: 100%; border-radius: 2px; }
.modal-conn-title { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.modal-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0 20px; }
@media (max-width: 560px) { .modal-grid { grid-template-columns: 1fr; } }

/* ── Controls bar ── */
#controls {
  flex-shrink: 0;
  height: 36px;
  background: #060810;
  border-bottom: 1px solid #161928;
  display: flex;
  align-items: center;
  padding: 0 14px;
  gap: 20px;
  z-index: 9;
  font-size: 10px;
  color: #666;
  overflow: hidden;
}
.ctrl-sep { width: 1px; height: 20px; background: #1e2235; flex-shrink: 0; }
.ctrl-label { color: #445; font-size: 9px; font-weight: 600; letter-spacing: .07em; text-transform: uppercase; white-space: nowrap; }
.ctrl-group { display: flex; align-items: center; gap: 7px; }
#ctrl-minw {
  -webkit-appearance: none; appearance: none;
  width: 100px; height: 3px; border-radius: 2px;
  background: linear-gradient(90deg, #1e44bb, #22bbaa, #ffcc22);
  outline: none; cursor: pointer;
}
#ctrl-minw::-webkit-slider-thumb {
  -webkit-appearance: none; width: 11px; height: 11px; border-radius: 50%;
  background: #e8e8e8; border: 1.5px solid #444; cursor: pointer;
}
#ctrl-minw-val { font-variant-numeric: tabular-nums; color: #aaa; min-width: 28px; }
#ctrl-lag {
  background: #0d0f1a; border: 1px solid #2a2e50; color: #aaa;
  font-size: 10px; padding: 1px 4px; border-radius: 4px; cursor: pointer; outline: none;
}
#ctrl-lag option { background: #0d0f1a; }
.ctrl-check { display: flex; align-items: center; gap: 3px; color: #aaa; cursor: pointer; white-space: nowrap; }
.ctrl-check input { accent-color: #e8a020; cursor: pointer; }
#ctrl-edge-count { color: #445; font-variant-numeric: tabular-nums; margin-left: auto; white-space: nowrap; }
</style>
</head>
<body>

<div id="topbar">
  <h1>RSS Causality Graph</h1>
  <div id="legend">
    <div class="leg-item">
      <div class="leg-swatch" style="background:linear-gradient(90deg,#2255cc,#22bbaa,#ccee44,#ffcc22)"></div>
      <span>Edge weight (weak → strong)</span>
    </div>
    <div class="leg-item">
      <svg width="60" height="14" style="overflow:visible">
        <path d="M0,12 C30,12 30,12 60,12" stroke="#22bbaa" stroke-width="2.5" fill="none" stroke-linecap="round"/>
      </svg>
      <span>lag-1 (flat arc)</span>
    </div>
    <div class="leg-item">
      <svg width="60" height="14" style="overflow:visible">
        <path d="M0,14 C30,-2 30,-2 60,14" stroke="#22bbaa" stroke-width="1.5" fill="none" stroke-linecap="round"/>
      </svg>
      <span>lag-2..6 (higher arc = older)</span>
    </div>
    <div class="leg-item">
      <div class="leg-dot" style="background:#5588ee;width:8px;height:8px"></div>
      <div class="leg-dot" style="background:#5588ee;width:14px;height:14px;margin-left:3px"></div>
      <span>Node size = posts</span>
    </div>
    <div class="leg-item">
      <div class="leg-dot" style="background:#333;border:2.5px solid #f5c842;width:12px;height:12px"></div>
      <span>High driver score</span>
    </div>
    <div class="leg-item">
      <svg width="40" height="10" style="overflow:visible">
        <line x1="0" y1="5" x2="40" y2="5" stroke="url(#pred-grad)" stroke-width="2.5" stroke-linecap="round"/>
        <defs><linearGradient id="pred-grad" x1="0" x2="1" y1="0" y2="0">
          <stop offset="0%" stop-color="#7a3800"/>
          <stop offset="50%" stop-color="#e8a020"/>
          <stop offset="100%" stop-color="#ffe060"/>
        </linearGradient></defs>
      </svg>
      <span>Prediction edge (amber)</span>
    </div>
    <div class="leg-item">
      <div class="leg-swatch" style="background:#e8a020;width:18px;height:2px;border-top:2px dashed #e8a020"></div>
      <span>Prediction boundary</span>
    </div>
    <div class="leg-item">
      <div class="leg-dot" style="background:#c47a10;border:1.5px dashed #e8c050;width:12px;height:12px"></div>
      <span>B+1 (next)</span>
    </div>
    <div class="leg-item">
      <div class="leg-dot" style="background:#724408;border:1.5px dashed #e8c050;width:12px;height:12px;opacity:0.75"></div>
      <span>B+2, B+3 (chained)</span>
    </div>
  </div>
  <div id="meta"></div>
</div>

<div id="controls">
  <span class="ctrl-label">Edges</span>
  <div class="ctrl-group">
    <label for="ctrl-minw" style="color:#666;white-space:nowrap">min weight</label>
    <input type="range" id="ctrl-minw" min="0.05" max="0.68" step="0.02">
    <span id="ctrl-minw-val"></span>
  </div>
  <div class="ctrl-sep"></div>
  <div class="ctrl-group">
    <label for="ctrl-lag" style="color:#666">max lag</label>
    <select id="ctrl-lag">
      <option value="1">1 week</option>
      <option value="2">≤ 2 wks</option>
      <option value="3">≤ 3 wks</option>
      <option value="4">≤ 4 wks</option>
      <option value="6" selected>all lags</option>
    </select>
  </div>
  <div class="ctrl-sep"></div>
  <div class="ctrl-group">
    <label for="ctrl-rows" style="color:#666;white-space:nowrap">nodes/col</label>
    <input type="range" id="ctrl-rows" min="2" max="20" step="1" style="width:72px;background:linear-gradient(90deg,#5588ee,#cc3377)">
    <span id="ctrl-rows-val" style="color:#aaa;min-width:18px;font-variant-numeric:tabular-nums"></span>
  </div>
  <div class="ctrl-sep"></div>
  <span class="ctrl-label">Predictions</span>
  <div class="ctrl-group">
    <label class="ctrl-check"><input type="checkbox" id="ctrl-h1" checked> B+1</label>
    <label class="ctrl-check"><input type="checkbox" id="ctrl-h2" checked> B+2</label>
    <label class="ctrl-check"><input type="checkbox" id="ctrl-h3" checked> B+3</label>
  </div>
  <span id="ctrl-edge-count"></span>
</div>

<div id="scroll-wrap">
  <svg id="chart"></svg>
</div>
<div id="tip"></div>

<div id="modal-backdrop" onclick="closeModal()"></div>
<div id="modal">
  <div id="modal-header">
    <h2 id="modal-title"></h2>
    <button id="modal-close" onclick="closeModal()">✕</button>
  </div>
  <div id="modal-body"></div>
</div>

<script src="https://d3js.org/d3.v7.min.js"></script>
<script>
// ── Embedded data ──────────────────────────────────────────────────────────
const GRAPH       = __GRAPH__;
const PREDICTIONS = __PREDICTIONS__;
const CONFIG      = __CONFIG__;

// ── Layout constants ───────────────────────────────────────────────────────
const COL_W   = CONFIG.col_width;    // px per time bucket column
const ROW_H   = CONFIG.row_height;   // px per cluster row
const TOP     = 52;
const BOTTOM  = 38;
const LEFT    = 16;
const MIN_W   = CONFIG.min_weight;

// MAX_ROWS is the tallest column in the dataset (baked into JSON by Python).
// N_ROWS is the currently displayed rows — starts at top_per_bucket, user-adjustable.
const MAX_ROWS = GRAPH.max_rows || CONFIG.top_per_bucket;
let N_ROWS = CONFIG.top_per_bucket;

const HEIGHT  = TOP + MAX_ROWS * ROW_H + BOTTOM;
const buckets = GRAPH.bucket_order;

// Momentum display — the stored value uses 1 - 0.5^depth which saturates at
// depth ≥ 9 (giving 1.00 for ~70% of nodes and no useful gradient).
// We recompute from chain_depth using a linear scale capped at depth 8,
// which gives a well-distributed 0.0–1.0 range across the actual data.
const MAX_MOMENTUM_DEPTH = 8;
function nodeMomentum(node) {
  const d = node.chain_depth != null ? node.chain_depth : 0;
  return Math.min(d / MAX_MOMENTUM_DEPTH, 1.0);
}

// ── Colour helpers ─────────────────────────────────────────────────────────
// Historical edges: blue → teal → yellow-green → gold  (weight low → high)
function edgeColor(w) {
  const t = Math.max(0, Math.min(1, (w - MIN_W) / (0.72 - MIN_W)));
  return d3.interpolateRgbBasis(["#1e44bb","#1aaabb","#88dd66","#ffcc22"])(t);
}
// Prediction edges: same lightness curve, amber ramp (dark-orange → gold → bright-yellow)
function predEdgeColor(w) {
  const t = Math.max(0, Math.min(1, (w - MIN_W) / (0.72 - MIN_W)));
  return d3.interpolateRgbBasis(["#7a3800","#c46010","#e8a020","#ffe060"])(t);
}
// Shared opacity + width helpers (same for both edge types)
function edgeOpacity(w) {
  return 0.35 + Math.min((w - MIN_W) / 0.4, 1) * 0.50;
}
function edgeWidth(w) {
  return 0.6 + Math.min((w - MIN_W) / 0.4, 1) * 5.0;
}

// Node colour by bucket index (blue → violet → red)
function nodeColor(colIdx, total) {
  const t = colIdx / Math.max(total - 1, 1);
  return d3.interpolateRgbBasis(["#3a7bd5","#7b4dcc","#cc3377","#e84040"])(t);
}

// ── Compute positions ──────────────────────────────────────────────────────
// positions maps an ID → {x, y, col, predicted?, horizon?, pred?}
// Historical nodes use their cluster_id as key.
// Prediction nodes use a compound key "~p~{hIdx}~{target_cluster_id}" so they
// never conflict with historical cluster_ids — even when the same cluster
// appears in both the historical graph and the prediction zone.
const positions = {};
const colNodeLists = {};   // bucket_key → [cluster_id …]
// rowSpan is constant and based on MAX_ROWS so y-positions don't shift when slider changes
const rowSpan = (HEIGHT - TOP - BOTTOM) / MAX_ROWS;

buckets.forEach((bk, colIdx) => {
  const x = LEFT + colIdx * COL_W + COL_W / 2;
  // All nodes for this bucket, ordered by driver score (rank already in node.bucket_rank)
  const allInBucket = Object.entries(GRAPH.nodes)
    .filter(([, n]) => n.bucket_key === bk)
    .sort(([a], [b]) => (GRAPH.nodes[a].bucket_rank ?? 999) - (GRAPH.nodes[b].bucket_rank ?? 999));
  colNodeLists[bk] = allInBucket.map(([id]) => id);
  allInBucket.forEach(([id, n]) => {
    const rank = n.bucket_rank ?? 0;
    const y = TOP + (rank + 0.5) * rowSpan;
    positions[id] = { x, y, col: colIdx, rank };
  });
});

// ── Prediction positions — one column per horizon ─────────────────────────
const PRED_HORIZONS = PREDICTIONS.buckets || [PREDICTIONS];
const N_HORIZONS    = PRED_HORIZONS.length;

// Prediction edges collected here and merged into allEdges later
const predEdgeList = [];

// Index: historical cluster_id → compound pred key, built as we go so
// horizon N+1 can look up horizon N prediction nodes as edge sources.
const clusterToPredKey = {};

PRED_HORIZONS.forEach((hPreds, hIdx) => {
  const colOffset = buckets.length + hIdx;
  const x = LEFT + colOffset * COL_W + COL_W / 2;
  hPreds.slice(0, N_ROWS).forEach((pred, i) => {
    const predKey = `~p~${hIdx}~${pred.target_cluster_id}`;
    const y = TOP + (i + 0.5) * rowSpan;
    positions[predKey] = { x, y, col: colOffset, predicted: true, horizon: hIdx + 1, pred };
    clusterToPredKey[pred.target_cluster_id] = predKey;

    // Draw one prediction edge per visible source.
    // A source can be a historical node OR a prediction node from the previous horizon.
    const sources = (pred.sources && pred.sources.length > 0)
      ? pred.sources
      : [{ cluster_id: pred.source_cluster_id, score: pred.confidence }];

    const maxSrcScore = sources[0]?.score || pred.confidence || 1;
    let drewAtLeastOne = false;

    sources.forEach(s => {
      // Resolve source: prefer historical position, else look up prior-horizon pred key
      let resolvedSrc = s.cluster_id;
      if (!positions[resolvedSrc] || positions[resolvedSrc].predicted) {
        const mapped = clusterToPredKey[s.cluster_id];
        if (mapped && positions[mapped]) {
          resolvedSrc = mapped;
        } else if (!positions[resolvedSrc]) {
          return;  // not visible anywhere
        }
      }

      const relScore = (s.score || 0) / maxSrcScore;
      const w = MIN_W + pred.confidence * relScore * (0.72 - MIN_W);
      if (w < MIN_W + 0.01) return;
      predEdgeList.push({
        source: resolvedSrc, target: predKey,
        weight: w, lag: 1,
        predicted: true, horizon: hIdx + 1, pred,
      });
      drewAtLeastOne = true;
    });

    if (!drewAtLeastOne) {
      // Fallback: connect to closest prior-horizon prediction or last historical bucket
      const prevHorizonKeys = Object.keys(positions).filter(
        k => k.startsWith("~p~") && positions[k].horizon === hIdx
      );
      const fallbackId = prevHorizonKeys[0]
        || (colNodeLists[buckets[buckets.length - 1]] || [])[0]
        || null;
      if (fallbackId && positions[fallbackId]) {
        predEdgeList.push({
          source: fallbackId, target: predKey,
          weight: MIN_W + pred.confidence * (0.72 - MIN_W), lag: 1,
          predicted: true, horizon: hIdx + 1, pred,
        });
      }
    }
  });
});

// Only historical cluster_ids (no compound pred keys)
const visibleNodeSet = new Set(
  Object.keys(positions).filter(k => !k.startsWith("~p~"))
);

// ── SVG setup ──────────────────────────────────────────────────────────────
const TOTAL_W = (buckets.length + N_HORIZONS + 0.6) * COL_W + LEFT * 2;

const svg = d3.select("#chart")
  .attr("width", TOTAL_W)
  .attr("height", HEIGHT);

// ── Column backgrounds (alternating) ──────────────────────────────────────
buckets.forEach((bk, i) => {
  svg.append("rect")
    .attr("x", LEFT + i * COL_W)
    .attr("y", 0)
    .attr("width", COL_W)
    .attr("height", HEIGHT)
    .attr("fill", i % 2 === 0 ? "#0d0f1a" : "#0a0c17")
    .attr("stroke", "none");
});

// ── Prediction zone — one shaded column per horizon ───────────────────────
const predZoneX = LEFT + buckets.length * COL_W;

// Shade the entire prediction region
svg.append("rect").attr("class","pred-zone")
  .attr("x", predZoneX).attr("y", 0)
  .attr("width", COL_W * N_HORIZONS + COL_W * 0.6).attr("height", HEIGHT);

// Dashed boundary line
svg.append("line").attr("class","pred-line")
  .attr("x1", predZoneX).attr("y1", 0)
  .attr("x2", predZoneX).attr("y2", HEIGHT);

// "PREDICTED" zone label centred over all horizon columns
const predZoneMidX = predZoneX + (N_HORIZONS * COL_W) / 2;
svg.append("text").attr("class","pred-label")
  .attr("x", predZoneMidX).attr("y", TOP - 22)
  .attr("text-anchor","middle").text("PREDICTED");

// Per-horizon sub-labels (B+1, B+2, …) and faint column separators
PRED_HORIZONS.forEach((_, hIdx) => {
  const cx = predZoneX + hIdx * COL_W + COL_W / 2;
  svg.append("text").attr("class","pred-sublabel")
    .attr("x", cx).attr("y", TOP - 11)
    .attr("text-anchor","middle").text(`B+${hIdx + 1}`);
  svg.append("text").attr("class","col-label")
    .attr("x", cx).attr("y", HEIGHT - 10)
    .attr("fill","#554").text(`+${hIdx + 1}wk`);
  if (hIdx > 0) {
    svg.append("line")
      .attr("x1", predZoneX + hIdx * COL_W).attr("y1", TOP)
      .attr("x2", predZoneX + hIdx * COL_W).attr("y2", HEIGHT - BOTTOM)
      .attr("stroke","rgba(255,160,30,0.12)").attr("stroke-dasharray","4,4");
  }
});

// ── Column date labels ─────────────────────────────────────────────────────
buckets.forEach((bk, i) => {
  const parts = bk.split("-");
  const label = parts.length === 3
    ? `${parts[1]}/${parts[0].slice(2)}`
    : bk;
  const x = LEFT + i * COL_W + COL_W / 2;
  svg.append("text").attr("class","col-label")
    .attr("x", x).attr("y", HEIGHT - 10)
    .text(label);
  // top label for last 4 buckets (most important)
  if (i >= buckets.length - 4) {
    svg.append("text").attr("class","col-label")
      .attr("x", x).attr("y", TOP - 8)
      .attr("fill","#556").text(bk);
  }
});

// ── Edges — unified historical + prediction ────────────────────────────────
// All edges solid — arch height already encodes temporal distance
function edgeDash(lag, predicted) {
  return null;
}

// One SVG group; prediction edges listed first so they render behind historical
const edgeG = svg.append("g").attr("class","edges");

// Merge: prediction edges first (behind), then historical sorted long-lag first
const HORIZON_EDGE_FADE = [1.0, 0.55, 0.30];
const allEdges = [
  ...predEdgeList,
  ...[...GRAPH.edges].sort((a,b) => (b.lag||1) - (a.lag||1)),
];

allEdges.forEach(e => {
  const s = positions[e.source];
  const t = positions[e.target];
  if (!s || !t) return;
  if (!e.predicted && e.weight < MIN_W) return;

  const lag  = e.lag || 1;
  const pred = e.predicted;

  // Arch: longer lags bow higher; cap so lag-6 arcs stay on-screen
  const archOffset = Math.min(lag - 1, 4) * ROW_H * 0.3;
  const mx = (s.x + t.x) / 2;
  const cy = Math.min(s.y, t.y) - archOffset;
  const pathD = `M${s.x},${s.y} C${mx},${cy} ${mx},${cy} ${t.x},${t.y}`;

  const color  = pred ? predEdgeColor(e.weight) : edgeColor(e.base_weight || e.weight);
  const lagF   = pred
    ? HORIZON_EDGE_FADE[Math.min((e.horizon || 1) - 1, HORIZON_EDGE_FADE.length - 1)]
    : Math.pow(0.92, lag - 1);  // gentle decay: lag-6 ≈ 0.66× opacity
  const baseOp = edgeOpacity(e.weight) * lagF;
  const dash   = edgeDash(lag, pred);

  const path = edgeG.append("path")
    .attr("d", pathD)
    .attr("fill", "none")
    .attr("stroke", color)
    .attr("stroke-width", edgeWidth(e.weight))
    .attr("stroke-opacity", baseOp)
    .attr("stroke-linecap", "round")
    .classed("edge-path", true)
    .datum({ ...e, base_op: baseOp });

  if (dash) path.attr("stroke-dasharray", dash);

  path.on("mouseenter", function(event, d) {
      highlightNode(d.source);
      d3.select(this).attr("stroke-opacity", 1).attr("stroke-width", edgeWidth(d.weight) + 2);
      if (d.predicted) {
        const sig  = (d.pred.topic_signal || {});
        const cats = (sig.categories || []).slice(0, 2).join(", ");
        showTip(event,
          `<div class="tip-title">→ B+${d.horizon}: ${esc(truncate(d.pred.topic_label, 48))}</div>
           <div class="tip-row">Rel. score: <b>${(d.pred.confidence * 100).toFixed(0)}%</b> <span style="color:#444;font-size:9px">(within B+${d.horizon})</span></div>
           ${cats ? `<div class="tip-row">Categories: <b>${esc(cats)}</b></div>` : ""}
           <div class="tip-row" style="color:#555;font-size:10px;margin-top:4px">Click node for full signal</div>`);
      } else {
        const lagStr = lag === 1 ? "consecutive" : `${lag} buckets apart`;
        showTip(event,
          `<div class="tip-title">Causal edge ${lag > 1 ? "(long-range)" : ""}</div>
           <div class="tip-row">Weight: <b>${d.weight.toFixed(3)}</b></div>
           <div class="tip-row">Base strength: <b>${(d.base_weight||d.weight).toFixed(3)}</b></div>
           <div class="tip-row">Temporal lag: <b>${lagStr}</b></div>
           <div class="tip-row">Cosine sim: <b>${(d.cosine||0).toFixed(3)}</b></div>
           <div class="tip-row">Category overlap: <b>${(d.jaccard||0).toFixed(3)}</b></div>`);
      }
    })
    .on("mousemove", moveTip)
    .on("mouseleave", function(event, d) { unhighlightNode(); hideTip(); });
});

// ── Nodes — unified historical + prediction ────────────────────────────────
const nodeG = svg.append("g").attr("class","nodes");

function nodeRadius(size) { return 7 + Math.min(size * 5, 20); }

// Prediction fill ramp — amber tones, dimming with horizon
const PRED_FILLS = ["#c47a10", "#9a5e0a", "#724408"];

// Render all positions: historical and predicted.
// Iterate predicted entries first so historical nodes draw on top when they
// occupy nearby screen space.
const sortedPositionKeys = Object.keys(positions)
  .sort((a, b) => {
    const ap = positions[a].predicted ? 0 : 1;
    const bp = positions[b].predicted ? 0 : 1;
    return ap - bp;
  });

sortedPositionKeys.forEach(nodeKey => {
  const pos  = positions[nodeKey];
  const { x, y, predicted, horizon: pHorizon, pred } = pos;

  if (predicted) {
    // ── Prediction node ──────────────────────────────────────────────────
    const hIdx   = (pHorizon || 1) - 1;
    const fill   = PRED_FILLS[Math.min(hIdx, PRED_FILLS.length - 1)];
    const fillOp = 1.0 - hIdx * 0.18;
    const r      = nodeRadius(Math.max(pred.confidence * 3, 1));

    const g2 = nodeG.append("g")
      .attr("transform", `translate(${x},${y})`)
      .attr("data-pred-horizon", pHorizon)
      .style("cursor", "pointer");

    // Dashed outer ring — only visual marker distinguishing predicted from historical
    g2.append("circle")
      .attr("r", r + 4).attr("fill","none")
      .attr("stroke","#e8c050").attr("stroke-width", 1.2)
      .attr("stroke-dasharray","5,3")
      .attr("stroke-opacity", 0.7 - hIdx * 0.15);

    g2.append("circle")
      .attr("r", r).attr("fill", fill).attr("fill-opacity", fillOp)
      .attr("stroke","rgba(255,210,80,0.55)").attr("stroke-width", 1.5);

    // Confidence bar (mirrors driver-score bar on historical nodes)
    g2.append("rect").attr("x",-r).attr("y",r+3).attr("width",r*2).attr("height",2.5).attr("rx",1).attr("fill","#2a1800");
    g2.append("rect").attr("x",-r).attr("y",r+3).attr("width",r*2*Math.min(pred.confidence,1)).attr("height",2.5).attr("rx",1).attr("fill","#e8c050");

    const label = truncate(pred.topic_label, 26);
    g2.append("text").attr("y",r+14).attr("text-anchor","middle").attr("fill","#c8a050").attr("font-size","9.5px").text(label);

    const sig    = pred.topic_signal || {};
    const kws    = (sig.keywords  || []).slice(0,5);
    const cats   = (sig.categories || []).slice(0,4).join(", ");
    const feeds  = (sig.feeds || []).join(", ");
    const srcLines = (pred.sources || []).slice(0,5).map(s => {
      const n = GRAPH.nodes[s.cluster_id];
      const lbl = n ? truncate(n.representative_title || (n.post_titles||[])[0] || s.cluster_id, 45) : s.cluster_id;
      return `<div class="tip-row" style="padding-left:8px">• ${esc(lbl)} <span style="color:#e8c050">(${(s.score||0).toFixed(3)})</span></div>`;
    }).join("");

    const tipHtml = `
      <div class="tip-title">🔮 ${esc(pred.topic_label)}</div>
      <div class="tip-row">Horizon: <b>B+${pHorizon}</b> &nbsp; Rel. score: <b>${(pred.confidence*100).toFixed(0)}%</b> <span style="color:#555;font-size:9px">(within B+${pHorizon})</span></div>
      ${srcLines ? `<div class="tip-row" style="margin-top:4px">Driven by:</div>${srcLines}` : ""}
      ${cats  ? `<div class="tip-row">Categories: <b>${esc(cats)}</b></div>` : ""}
      ${feeds ? `<div class="tip-row">Feed: <b>${esc(feeds)}</b></div>` : ""}
      ${kws.length ? `<div class="tip-kw">${kws.map(k=>`<span>${esc(k)}</span>`).join("")}</div>` : ""}
    `;

    g2.on("mouseenter", (ev) => { highlightNode(nodeKey); showTip(ev, tipHtml); })
      .on("mousemove", moveTip)
      .on("mouseleave", () => { unhighlightNode(); hideTip(); })
      .on("click", (ev) => { ev.stopPropagation(); hideTip(); openPredModal(pred, hIdx); });

  } else {
    // ── Historical node ──────────────────────────────────────────────────
    const cid   = nodeKey;
    const node  = GRAPH.nodes[cid];
    if (!node) return;
    const score = GRAPH.driver_scores[cid] || 0;
    const r     = nodeRadius(node.size);
    const fill  = nodeColor(pos.col, buckets.length);
    const isDriver = score > 0.65;

    const g = nodeG.append("g")
      .attr("transform", `translate(${x},${y})`)
      .attr("data-bucket-rank", pos.rank ?? 0)
      .style("cursor","pointer");

    if (isDriver) g.append("circle").attr("r", r+4).attr("class","driver-ring");

    g.append("circle")
      .attr("r", r).attr("fill", fill).attr("fill-opacity", 0.85)
      .attr("stroke", isDriver ? "#f5c842" : "rgba(255,255,255,0.12)")
      .attr("stroke-width", isDriver ? 2 : 1);

    if (score > 0.05) {
      g.append("rect").attr("x",-r).attr("y",r+3).attr("width",r*2).attr("height",2.5).attr("rx",1).attr("fill","#333");
      g.append("rect").attr("x",-r).attr("y",r+3).attr("width",r*2*score).attr("height",2.5).attr("rx",1)
        .attr("fill", isDriver ? "#f5c842" : "#5588ee");
    }

    const title = node.representative_title || (node.post_titles || [cid])[0];
    g.append("text").attr("y",r+14).attr("text-anchor","middle").attr("fill","#8899bb").attr("font-size","9.5px").text(truncate(title,24));

    const blogs = (node.blogs || []).join(", ");
    const kws   = (node.keywords || []).slice(0,6);
    const cats  = (node.top_categories || node.categories || []).slice(0,4).join(", ");
    const tipHtml = `
      <div class="tip-title">${esc(title)}</div>
      <div class="tip-row">Bucket: <b>${node.bucket_key}</b></div>
      <div class="tip-row">Posts: <b>${node.size}</b> &nbsp; Driver score: <b>${score.toFixed(2)}</b></div>
      <div class="tip-row">Momentum: <b>${nodeMomentum(node).toFixed(2)}</b> <span style="color:#445;font-size:9px">(chain depth ${node.chain_depth||0})</span></div>
      ${cats  ? `<div class="tip-row">Categories: <b>${esc(cats)}</b></div>` : ""}
      ${blogs ? `<div class="tip-row">Feed: <b>${esc(blogs)}</b></div>` : ""}
      ${kws.length ? `<div class="tip-kw">${kws.map(k=>`<span>${esc(k)}</span>`).join("")}</div>` : ""}
    `;

    g.on("mouseenter", (ev) => { highlightNode(cid); showTip(ev, tipHtml); })
     .on("mousemove", moveTip)
     .on("mouseleave", () => { unhighlightNode(); hideTip(); })
     .on("click", (ev) => { ev.stopPropagation(); hideTip(); openNodeModal(cid); });
  }
});

// ── Modal helpers ──────────────────────────────────────────────────────────
function openModal() {
  document.getElementById("modal-backdrop").style.display = "block";
  const m = document.getElementById("modal");
  m.style.display = "flex";
}
function closeModal() {
  document.getElementById("modal-backdrop").style.display = "none";
  document.getElementById("modal").style.display = "none";
}
document.addEventListener("keydown", e => { if (e.key === "Escape") closeModal(); });

function connBar(weight, color) {
  return `<div class="conn-bar-wrap"><div class="modal-conn-bar" style="width:${Math.round(weight*100)}%;background:${color}"></div></div>`;
}

// Build a compact "topic card" for use inside the causal arc
function topicCard(cid, weight, colorFn, clickable) {
  const n   = GRAPH.nodes[cid];
  if (!n) return "";
  const lbl  = n.representative_title || (n.post_titles||[])[0] || cid;
  const kws  = (n.keywords||[]).slice(0,3).join(", ");
  const col  = colorFn(weight);
  const click = clickable
    ? `onclick="closeModal();setTimeout(()=>openNodeModal('${cid}'),80)" style="cursor:pointer"`
    : `style="cursor:default"`;
  return `
    <div ${click} style="background:#0d1020;border:1px solid #1e2240;border-radius:7px;
         padding:9px 11px;flex:1;min-width:0;transition:background .15s"
         onmouseenter="this.style.background='#131830'" onmouseleave="this.style.background='#0d1020'">
      <div style="display:flex;align-items:center;gap:6px;margin-bottom:4px">
        <div style="width:8px;height:8px;border-radius:50%;background:${col};flex-shrink:0"></div>
        <span style="font-size:11px;font-weight:600;color:#ddd;overflow:hidden;
              text-overflow:ellipsis;white-space:nowrap">${esc(truncate(lbl, 45))}</span>
      </div>
      <div style="font-size:10px;color:#556">${n.bucket_key}</div>
      ${kws ? `<div style="font-size:10px;color:#7788aa;margin-top:3px">${esc(kws)}</div>` : ""}
      <div style="display:flex;align-items:center;gap:5px;margin-top:5px">
        <div style="flex:1;height:3px;background:#1a1d30;border-radius:2px">
          <div style="width:${Math.round(weight*100)}%;height:100%;background:${col};border-radius:2px"></div>
        </div>
        <span style="font-size:9px;color:#445">${weight.toFixed(2)}</span>
      </div>
    </div>`;
}

function openNodeModal(cid) {
  const node  = GRAPH.nodes[cid];
  if (!node) return;

  const score    = GRAPH.driver_scores[cid] || 0;
  const title    = node.representative_title || (node.post_titles||[])[0] || cid;
  const keywords = node.keywords || [];
  const cats     = (node.top_categories || node.categories || []);
  const blogs    = (node.blogs || []);

  // Top causal predecessors (sources driving this node)
  const inEdges = GRAPH.edges
    .filter(e => e.target === cid)
    .sort((a,b) => b.weight - a.weight)
    .slice(0, 10);

  // Historical successors (from the causality graph)
  const outEdges = GRAPH.edges
    .filter(e => e.source === cid)
    .sort((a,b) => b.weight - a.weight)
    .slice(0, 10);

  // Predicted successors — prediction edges from predEdgeList where this node is source.
  // De-duplicate by target prediction (one entry per unique target_cluster_id).
  const seenPredTargets = new Set();
  const predOutEdges = predEdgeList
    .filter(e => e.source === cid && e.predicted)
    .filter(e => {
      const k = e.pred.target_cluster_id;
      if (seenPredTargets.has(k)) return false;
      seenPredTargets.add(k);
      return true;
    })
    .sort((a,b) => b.weight - a.weight)
    .slice(0, 10);

  // Compact card for a predicted successor
  function predSuccCard(e) {
    const p = e.pred;
    const col = predEdgeColor(e.weight);
    const hIdx = (p.horizon || 1) - 1;
    return `
      <div onclick="closeModal();setTimeout(()=>openPredModal(${JSON.stringify(p).replace(/</g,'\\u003c')},${hIdx}),80)"
           style="cursor:pointer;background:#0d1020;border:1px solid #2a1800;border-radius:7px;
                  padding:9px 11px;transition:background .15s"
           onmouseenter="this.style.background='#131820'" onmouseleave="this.style.background='#0d1020'">
        <div style="display:flex;align-items:center;gap:6px;margin-bottom:3px">
          <div style="width:7px;height:7px;border-radius:50%;background:${col};flex-shrink:0;
                      border:1px dashed #e8c050"></div>
          <span style="font-size:11px;font-weight:600;color:#c8a050;overflow:hidden;
                text-overflow:ellipsis;white-space:nowrap">${esc(truncate(p.topic_label, 42))}</span>
        </div>
        <div style="font-size:10px;color:#665;margin-bottom:4px">🔮 B+${p.horizon||1}</div>
        <div style="display:flex;align-items:center;gap:5px">
          <div style="flex:1;height:3px;background:#1a1d30;border-radius:2px">
            <div style="width:${Math.round(p.confidence*100)}%;height:100%;background:${col};border-radius:2px"></div>
          </div>
          <span style="font-size:9px;color:#554">${(p.confidence*100).toFixed(0)}%</span>
        </div>
      </div>`;
  }

  const totalDrives = outEdges.length + predOutEdges.length;
  const arcHtml = `
    <div style="display:flex;align-items:stretch;gap:0;margin:14px 0 4px">
      <!-- Predecessors -->
      <div style="flex:1;display:flex;flex-direction:column;gap:6px;padding-right:12px;
                  border-right:1px solid #1e2240;max-height:340px;overflow-y:auto;
                  scrollbar-width:thin;scrollbar-color:#2a2e50 transparent">
        <div style="font-size:10px;color:#445;font-weight:600;text-transform:uppercase;
                    letter-spacing:.05em;margin-bottom:2px;position:sticky;top:0;
                    background:#12152a;padding-bottom:4px">
          Driven by (${inEdges.length})</div>
        ${inEdges.length
          ? inEdges.map(e => topicCard(e.source, e.weight, edgeColor, true)).join("")
          : `<div style="color:#334;font-size:11px;padding:6px 0">No predecessors</div>`}
      </div>
      <!-- This node -->
      <div style="flex:0 0 auto;display:flex;flex-direction:column;align-items:center;
                  justify-content:center;padding:0 16px">
        <div style="width:14px;height:14px;border-radius:50%;background:${edgeColor(Math.max(score,0.3))};
                    box-shadow:0 0 8px ${edgeColor(Math.max(score,0.3))}55;margin-bottom:6px"></div>
        <div style="font-size:9px;color:#667;text-align:center;white-space:nowrap">this topic</div>
      </div>
      <!-- Successors: historical + predicted -->
      <div style="flex:1;display:flex;flex-direction:column;gap:6px;padding-left:12px;
                  border-left:1px solid #1e2240;max-height:340px;overflow-y:auto;
                  scrollbar-width:thin;scrollbar-color:#2a2e50 transparent">
        <div style="font-size:10px;color:#445;font-weight:600;text-transform:uppercase;
                    letter-spacing:.05em;margin-bottom:2px;position:sticky;top:0;
                    background:#12152a;padding-bottom:4px">
          Drives (${totalDrives})</div>
        ${outEdges.map(e => topicCard(e.target, e.weight, edgeColor, true)).join("")}
        ${predOutEdges.length ? `
          ${outEdges.length ? `<div style="font-size:9px;color:#443;text-transform:uppercase;
            letter-spacing:.05em;padding:4px 0 2px;border-top:1px solid #1e2240;margin-top:2px">
            Predicted</div>` : ""}
          ${predOutEdges.map(e => predSuccCard(e)).join("")}
        ` : ""}
        ${totalDrives === 0
          ? `<div style="color:#334;font-size:11px;padding:6px 0">No successors yet</div>` : ""}
      </div>
    </div>`;

  const postsHtml = (node.post_titles||[]).slice(0, 20).map((t,i) =>
    `<div style="padding:5px 0;border-bottom:1px solid #111520;font-size:11px;color:${i===0?'#ccc':'#778'}">${esc(t)}</div>`
  ).join("");

  document.getElementById("modal-title").textContent = title;
  document.getElementById("modal-body").innerHTML = `
    <div style="display:flex;flex-wrap:wrap;gap:6px 20px;font-size:11px;color:#667;margin-bottom:10px">
      <span>${node.bucket_key}</span>
      <span><b style="color:#aaa">${node.size}</b> posts</span>
      <span>Driver <b style="color:#aaa">${score.toFixed(2)}</b></span>
      <span>Momentum <b style="color:#aaa">${nodeMomentum(node).toFixed(2)}</b> <span style="color:#556;font-size:10px">depth ${node.chain_depth||0}</span></span>
      ${blogs.length ? `<span>Feed: <b style="color:#aaa">${esc(blogs.join(", "))}</b></span>` : ""}
    </div>
    ${cats.length ? `<div style="margin-bottom:12px;display:flex;flex-wrap:wrap;gap:4px">
      ${cats.map(c=>`<span style="background:#151c2e;border:1px solid #2a3050;border-radius:4px;
        padding:2px 8px;font-size:10px;color:#7788bb">${esc(c)}</span>`).join("")}
    </div>` : ""}
    ${keywords.length ? `<div style="margin-bottom:14px;display:flex;flex-wrap:wrap;gap:4px">
      ${keywords.map(k=>`<span style="background:#1c2040;border-radius:3px;padding:2px 7px;
        font-size:10px;color:#aac">${esc(k)}</span>`).join("")}
    </div>` : ""}

    <div style="font-size:10px;color:#445;font-weight:600;text-transform:uppercase;
                letter-spacing:.05em;margin-bottom:6px">Causal arc</div>
    ${arcHtml}

    ${postsHtml ? `
    <div style="font-size:10px;color:#445;font-weight:600;text-transform:uppercase;
                letter-spacing:.05em;margin:16px 0 6px">
      Articles in cluster (${(node.post_titles||[]).length})
    </div>
    ${postsHtml}` : ""}
  `;
  openModal();
}

function openPredModal(pred, hIdx) {
  const horizon  = pred.horizon || (hIdx + 1);
  const sig      = pred.topic_signal || {};
  const kws      = sig.keywords   || [];
  const cats     = sig.categories || [];
  const feeds    = sig.feeds      || [];

  // ── "Driven by" — historical sources ──────────────────────────────────
  const inSrcs   = (pred.sources || []).slice(0, 10);
  const maxInScore = (inSrcs[0] && inSrcs[0].score) || 1;
  const inCards  = inSrcs.map(s => topicCard(s.cluster_id, s.score / maxInScore, edgeColor, true)).join("");

  // ── "Drives" — next-horizon predictions that list this target as a source
  // pred.target_cluster_id is the "virtual cluster" this prediction represents.
  // B+(hIdx+2) predictions use it as one of their source cluster_ids.
  const nextHPreds = (PRED_HORIZONS[hIdx + 1] || []);
  const outPreds   = nextHPreds
    .filter(np => (np.sources || []).some(s => s.cluster_id === pred.target_cluster_id))
    .slice(0, 10);

  // Render next-horizon pred cards (amber color, openPredModal on click)
  function predCard(np, npHIdx, relWeight) {
    const col = predEdgeColor(MIN_W + relWeight * (0.72 - MIN_W));
    return `
      <div onclick="closeModal();setTimeout(()=>openPredModal(${JSON.stringify(np).replace(/</g,'\\u003c')},${npHIdx}),80)"
           style="cursor:pointer;background:#0d1020;border:1px solid #1e2240;border-radius:7px;
                  padding:9px 11px;flex:1;min-width:0;transition:background .15s"
           onmouseenter="this.style.background='#131830'" onmouseleave="this.style.background='#0d1020'">
        <div style="display:flex;align-items:center;gap:6px;margin-bottom:4px">
          <div style="width:8px;height:8px;border-radius:50%;background:${col};flex-shrink:0"></div>
          <span style="font-size:11px;font-weight:600;color:#c8a050;overflow:hidden;
                text-overflow:ellipsis;white-space:nowrap">${esc(truncate(np.topic_label, 45))}</span>
        </div>
        <div style="font-size:10px;color:#665">B+${np.horizon || (npHIdx + 1)}</div>
        <div style="display:flex;align-items:center;gap:5px;margin-top:5px">
          <div style="flex:1;height:3px;background:#1a1d30;border-radius:2px">
            <div style="width:${Math.round(relWeight*100)}%;height:100%;background:${col};border-radius:2px"></div>
          </div>
          <span style="font-size:9px;color:#445">${relWeight.toFixed(2)}</span>
        </div>
      </div>`;
  }

  const maxOutConf = outPreds.length ? (outPreds[0].confidence || 1) : 1;
  const outCards   = outPreds.map(np => predCard(np, hIdx + 1, np.confidence / maxOutConf)).join("");

  const arcHtml = `
    <div style="display:flex;align-items:stretch;gap:0;margin:14px 0 4px">
      <!-- Driven by -->
      <div style="flex:1;display:flex;flex-direction:column;gap:6px;padding-right:12px;
                  border-right:1px solid #1e2240;max-height:340px;overflow-y:auto;
                  scrollbar-width:thin;scrollbar-color:#2a2e50 transparent">
        <div style="font-size:10px;color:#445;font-weight:600;text-transform:uppercase;
                    letter-spacing:.05em;margin-bottom:2px;position:sticky;top:0;
                    background:#12152a;padding-bottom:4px">
          Driven by (${inSrcs.length})</div>
        ${inCards || `<div style="color:#334;font-size:11px;padding:6px 0">No predecessors</div>`}
      </div>
      <!-- This topic -->
      <div style="flex:0 0 auto;display:flex;flex-direction:column;align-items:center;
                  justify-content:center;padding:0 16px">
        <div style="width:14px;height:14px;border-radius:50%;background:${predEdgeColor(MIN_W + pred.confidence*(0.72-MIN_W))};
                    box-shadow:0 0 8px ${predEdgeColor(MIN_W + pred.confidence*(0.72-MIN_W))}55;
                    margin-bottom:6px;border:1.5px dashed #e8c050"></div>
        <div style="font-size:9px;color:#667;text-align:center;white-space:nowrap">this topic</div>
      </div>
      <!-- Drives -->
      <div style="flex:1;display:flex;flex-direction:column;gap:6px;padding-left:12px;
                  border-left:1px solid #1e2240;max-height:340px;overflow-y:auto;
                  scrollbar-width:thin;scrollbar-color:#2a2e50 transparent">
        <div style="font-size:10px;color:#445;font-weight:600;text-transform:uppercase;
                    letter-spacing:.05em;margin-bottom:2px;position:sticky;top:0;
                    background:#12152a;padding-bottom:4px">
          Drives (${outPreds.length})</div>
        ${outCards || `<div style="color:#334;font-size:11px;padding:6px 0">No B+${horizon+1} successors</div>`}
      </div>
    </div>`;

  document.getElementById("modal-title").innerHTML =
    `<span style="color:#e8a020;font-size:11px;font-weight:400;display:block;margin-bottom:3px">🔮 Predicted topic — B+${horizon}</span>${esc(pred.topic_label)}`;

  document.getElementById("modal-body").innerHTML = `
    <div style="display:flex;flex-wrap:wrap;gap:6px 20px;font-size:11px;color:#667;margin-bottom:10px">
      <span>Horizon <b style="color:#e8a020">B+${horizon}</b></span>
      <span>Rel. score <b style="color:#e8a020">${(pred.confidence*100).toFixed(0)}%</b> <span style="color:#554;font-size:10px">within B+${horizon}</span></span>
      ${(sig.post_count != null) ? `<span><b style="color:#aaa">${sig.post_count}</b> posts</span>` : ""}
      ${feeds.length ? `<span>Feed: <b style="color:#aaa">${esc(feeds.join(", "))}</b></span>` : ""}
    </div>
    ${cats.length ? `<div style="margin-bottom:12px;display:flex;flex-wrap:wrap;gap:4px">
      ${cats.map(c=>`<span style="background:#1c1500;border:1px solid #3a2800;border-radius:4px;
        padding:2px 8px;font-size:10px;color:#c8a050">${esc(c)}</span>`).join("")}
    </div>` : ""}
    ${kws.length ? `<div style="margin-bottom:14px;display:flex;flex-wrap:wrap;gap:4px">
      ${kws.map(k=>`<span style="background:#1c1800;border-radius:3px;padding:2px 7px;
        font-size:10px;color:#c8a050">${esc(k)}</span>`).join("")}
    </div>` : ""}

    <div style="font-size:10px;color:#445;font-weight:600;text-transform:uppercase;
                letter-spacing:.05em;margin-bottom:6px">Causal arc</div>
    ${arcHtml}

    <div style="font-size:10px;color:#445;font-weight:600;text-transform:uppercase;
                letter-spacing:.05em;margin:16px 0 8px">LLM prompt signal</div>
    <pre style="background:#0d0f1a;border:1px solid #1e2240;border-radius:6px;padding:10px 12px;
                font-size:10px;color:#8899bb;white-space:pre-wrap;word-break:break-word;margin:0"
    >${esc(JSON.stringify(sig, null, 2))}</pre>
  `;
  openModal();
}

// ── Highlight on hover — unified for all edge types ────────────────────────
// All edges (historical + prediction) share the same .edge-path class and
// the same datum shape {source, target, weight, base_op}.
// highlightNode brightens edges directly incident to hoveredId; dims the rest.

function highlightNode(hoveredId) {
  edgeG.selectAll(".edge-path").each(function(d) {
    const related = d.source === hoveredId || d.target === hoveredId;
    d3.select(this)
      .attr("stroke-opacity", related ? Math.min(edgeOpacity(d.weight) + 0.4, 1) : 0.03)
      .attr("stroke-width",   related ? edgeWidth(d.weight) + 2 : edgeWidth(d.weight) * 0.25);
  });
}

function unhighlightNode() {
  edgeG.selectAll(".edge-path").each(function(d) {
    d3.select(this)
      .attr("stroke-opacity", d.base_op)
      .attr("stroke-width",   edgeWidth(d.weight));
  });
}

// ── Tooltip helpers ────────────────────────────────────────────────────────
const tip = document.getElementById("tip");
function showTip(ev, html) {
  tip.innerHTML = html;
  tip.style.display = "block";
  moveTip(ev);
}
function moveTip(ev) {
  const vw = window.innerWidth, vh = window.innerHeight;
  const tw = tip.offsetWidth, th = tip.offsetHeight;
  let lx = ev.clientX + 14, ly = ev.clientY + 14;
  if (lx + tw > vw - 8) lx = ev.clientX - tw - 14;
  if (ly + th > vh - 8) ly = ev.clientY - th - 14;
  tip.style.left = lx + "px";
  tip.style.top  = ly + "px";
}
function hideTip() { tip.style.display = "none"; }

// ── Utilities ──────────────────────────────────────────────────────────────
function truncate(s, n) { return s && s.length > n ? s.slice(0, n) + "…" : (s || ""); }
function esc(s) {
  return String(s || "")
    .replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")
    .replace(/"/g,"&quot;");
}

// ── Meta label ────────────────────────────────────────────────────────────
const lastBk = buckets[buckets.length - 1];
document.getElementById("meta").textContent =
  `${buckets.length} weeks · top ${CONFIG.top_per_bucket} clusters/week · `
  + `${GRAPH.edge_count} edges · last: ${lastBk}`;

// ── Controls ───────────────────────────────────────────────────────────────
(function initControls() {
  const sliderEl  = document.getElementById("ctrl-minw");
  const valEl     = document.getElementById("ctrl-minw-val");
  const lagEl     = document.getElementById("ctrl-lag");
  const rowsEl    = document.getElementById("ctrl-rows");
  const rowsValEl = document.getElementById("ctrl-rows-val");
  const h1El      = document.getElementById("ctrl-h1");
  const h2El      = document.getElementById("ctrl-h2");
  const h3El      = document.getElementById("ctrl-h3");
  const countEl   = document.getElementById("ctrl-edge-count");

  // Initialise sliders from baked-in config values
  sliderEl.min   = CONFIG.min_weight.toFixed(2);
  sliderEl.value = CONFIG.min_weight.toFixed(2);
  rowsEl.max     = MAX_ROWS;
  rowsEl.value   = N_ROWS;

  const totalRendered = document.querySelectorAll(".edge-path").length;

  function applyFilters() {
    const minW    = parseFloat(sliderEl.value);
    const maxLag  = parseInt(lagEl.value, 10);
    const maxRows = parseInt(rowsEl.value, 10);
    const showH   = new Set(
      [1, 2, 3].filter(h => document.getElementById(`ctrl-h${h}`).checked)
    );

    valEl.textContent    = minW.toFixed(2);
    rowsValEl.textContent = maxRows;

    // Show/hide historical nodes by rank; build visible-node set for edge filtering
    const nodeVisibleSet = new Set();
    document.querySelectorAll("[data-bucket-rank]").forEach(el => {
      const rank = parseInt(el.getAttribute("data-bucket-rank"), 10);
      const show = rank < maxRows;
      el.style.display = show ? null : "none";
    });
    for (const [id, p] of Object.entries(positions)) {
      if (!p.predicted && p.rank < maxRows) nodeVisibleSet.add(id);
    }

    // Show/hide prediction node groups by horizon
    document.querySelectorAll("[data-pred-horizon]").forEach(el => {
      const h = parseInt(el.getAttribute("data-pred-horizon"), 10);
      el.style.display = showH.has(h) ? null : "none";
    });

    // Show/hide edges (historical: weight + lag + endpoint visibility; predicted: horizon)
    let visible = 0;
    d3.selectAll(".edge-path").each(function(d) {
      const show = d.predicted
        ? (showH.has(d.horizon) && d.weight >= minW)
        : (d.weight >= minW
           && (d.lag || 1) <= maxLag
           && nodeVisibleSet.has(d.source)
           && nodeVisibleSet.has(d.target));
      d3.select(this).style("display", show ? null : "none");
      if (show) visible++;
    });

    countEl.textContent = `${visible.toLocaleString()} / ${totalRendered.toLocaleString()} edges visible`;
  }

  sliderEl.addEventListener("input",  applyFilters);
  lagEl.addEventListener("change",    applyFilters);
  rowsEl.addEventListener("input",    applyFilters);
  h1El.addEventListener("change",     applyFilters);
  h2El.addEventListener("change",     applyFilters);
  h3El.addEventListener("change",     applyFilters);

  applyFilters(); // run once on load to set initial state
})();

// ── Auto-scroll to most recent ────────────────────────────────────────────
document.getElementById("scroll-wrap").scrollLeft = Math.max(0, TOTAL_W - window.innerWidth * 0.85);
</script>
</body>
</html>
"""


def _build_graph_payload(graph: dict, min_weight: float, max_rows_baked: int = 20) -> dict:
    """
    Build the graph payload sent to the browser.

    All nodes are included (up to max_rows_baked per bucket), each annotated with
    bucket_rank so the JS slider can show/hide rows without a page reload.
    Edges are filtered by min_weight only; JS handles endpoint-visibility filtering.
    """
    from collections import defaultdict

    by_bucket: dict[str, list[str]] = defaultdict(list)
    for cid, node in graph["nodes"].items():
        bk = node.get("bucket_key", "")
        if bk:
            by_bucket[bk].append(cid)

    ranked_nodes: dict[str, dict] = {}
    max_rows_actual = 0
    for bk, cids in by_bucket.items():
        sorted_cids = sorted(
            cids,
            key=lambda c: graph["driver_scores"].get(c, 0),
            reverse=True,
        )[:max_rows_baked]
        max_rows_actual = max(max_rows_actual, len(sorted_cids))
        for rank, cid in enumerate(sorted_cids):
            node = {k: v for k, v in graph["nodes"][cid].items() if k != "centroid"}
            node["bucket_rank"] = rank
            ranked_nodes[cid] = node

    all_node_ids = set(ranked_nodes.keys())
    filtered_edges = [
        e for e in graph["edges"]
        if e["weight"] >= min_weight
        and e["source"] in all_node_ids
        and e["target"] in all_node_ids
    ]
    return {
        "bucket_order": graph["bucket_order"],
        "nodes": ranked_nodes,
        "edges": filtered_edges,
        "driver_scores": graph["driver_scores"],
        "edge_count": len(filtered_edges),
        "max_rows": max_rows_actual,
    }


def build_visualization(
    graph_path: str | Path,
    output_path: str | Path,
    min_weight: float = 0.28,
    top_per_bucket: int = 7,
    last_buckets: int | None = None,
    col_width: int = 210,
    row_height: int = 100,
) -> None:
    graph_path = Path(graph_path)
    with open(graph_path, encoding="utf-8") as f:
        graph = json.load(f)

    # Trim to last N buckets
    bucket_order = graph["bucket_order"]
    if last_buckets and last_buckets < len(bucket_order):
        bucket_order = bucket_order[-last_buckets:]
        graph = dict(graph, bucket_order=bucket_order)

    # Filter nodes to buckets in view (edges and driver_scores are global)
    graph = dict(graph, nodes={
        cid: node for cid, node in graph["nodes"].items()
        if node.get("bucket_key", "") in set(bucket_order)
    })

    # Compute predictions (pass graph_path so centroids.npz can be located)
    predictions = _get_predictions(graph, top_per_bucket=top_per_bucket, graph_path=graph_path)

    # Build JSON payloads — include all nodes ranked within bucket
    graph_payload = _build_graph_payload(graph, min_weight=min_weight)
    config_payload = {
        "min_weight": min_weight,
        "top_per_bucket": top_per_bucket,
        "max_rows": graph_payload["max_rows"],
        "col_width": col_width,
        "row_height": row_height,
    }

    def _ser(obj):
        if hasattr(obj, "tolist"):
            return obj.tolist()
        raise TypeError(f"Not serializable: {type(obj)}")

    graph_json = json.dumps(graph_payload, ensure_ascii=False, default=_ser)
    pred_json = json.dumps(predictions, ensure_ascii=False, default=_ser)
    config_json = json.dumps(config_payload)

    html = _HTML
    html = html.replace("__GRAPH__", graph_json)
    html = html.replace("__PREDICTIONS__", pred_json)
    html = html.replace("__CONFIG__", config_json)

    Path(output_path).write_text(html, encoding="utf-8")


def _get_predictions(
    graph: dict,
    horizon: int = 3,
    top_per_bucket: int = 7,
    graph_path: "Path | None" = None,
) -> dict:
    """
    Run predict_chain and return structured multi-horizon predictions.

    Loads real cluster centroids from centroids.npz (written alongside the graph
    JSON by the pipeline) so that similarity scoring is accurate.  Falls back to
    zero-vectors only if the file is missing, which will produce degraded results.

    Returns: { "horizon": N, "buckets": [[...h1 preds], [...h2 preds], ...] }
    """
    try:
        import numpy as np
        from pathlib import Path as _Path
        from predict import predict_chain
        from config import Config

        driver_scores = graph["driver_scores"]

        # Load centroids from the saved .npz archive
        centroid_lookup: dict = {}
        if graph_path is not None:
            npz_path = _Path(graph_path).parent / "centroids.npz"
            if npz_path.exists():
                data = np.load(str(npz_path))
                centroid_lookup = {k: data[k] for k in data.files}

        # Build clustered_buckets for ALL buckets (predict_chain needs the full history
        # for multi-bucket source weighting, not just the top-N visible clusters).
        clustered_buckets: dict[str, list[dict]] = {}
        for cid, node in graph["nodes"].items():
            bk = node["bucket_key"]
            clustered_buckets.setdefault(bk, []).append({
                "cluster_id": cid,
                "bucket_key": bk,
                "posts": [
                    {"guid": g, "title": t}
                    for g, t in zip(
                        node.get("post_guids", []),
                        node.get("post_titles", []),
                    )
                ],
                # Use real centroid if available, otherwise zero-vector (degraded mode)
                "centroid": centroid_lookup.get(cid, np.zeros(384)),
                "size": node["size"],
                "categories": node.get("categories", []),
                "keywords": node.get("keywords", []),
                "top_categories": node.get("top_categories", []),
                "blogs": node.get("blogs", []),
                "momentum": node.get("momentum", 0.0),
            })

        cfg = Config(default_horizon=horizon, top_k=8)
        all_horizons = predict_chain(graph, clustered_buckets, cfg)
        return {"horizon": horizon, "buckets": all_horizons}
    except Exception as e:
        import traceback
        print(f"  (prediction unavailable: {e})")
        traceback.print_exc()
        return {"horizon": 0, "buckets": []}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build a D3.js causality flow visualization from a causality graph JSON."
    )
    parser.add_argument("path", help="Feed CSV or directory (pipeline will run if graph missing).")
    parser.add_argument("--graph", default=None, metavar="JSON",
                        help="Path to a pre-built causality_graph.json.")
    parser.add_argument("--min-weight", type=float, default=0.28, metavar="W",
                        help="Minimum edge weight to draw (default 0.28).")
    parser.add_argument("--top-per-bucket", type=int, default=7, metavar="N",
                        help="Max clusters per time column (default 7).")
    parser.add_argument("--last-buckets", type=int, default=16, metavar="N",
                        help="Show only the most recent N buckets (default 16).")
    parser.add_argument("--output", default="output", metavar="DIR",
                        help="Output directory (default: output/).")
    parser.add_argument("--no-open", action="store_true",
                        help="Do not open browser automatically.")
    args = parser.parse_args()

    if args.graph:
        graph_json = Path(args.graph)
        feed_slug = graph_json.parent.name
    else:
        p = Path(args.path)
        feed_slug = "combined" if p.is_dir() else re.sub(r"[^a-z0-9]+", "_", p.stem.lower()).strip("_")
        graph_json = Path(args.output) / feed_slug / "causality_graph.json"

        if not graph_json.exists():
            print(f"Graph not found at {graph_json}. Running pipeline first...")
            from pipeline import run
            run(path=args.path, output_dir=args.output, quiet=True)

    out_html = graph_json.parent / "causality_graph.html"
    print(f"Building visualization from {graph_json}...")
    build_visualization(
        graph_path=graph_json,
        output_path=out_html,
        min_weight=args.min_weight,
        top_per_bucket=args.top_per_bucket,
        last_buckets=args.last_buckets,
    )

    print(f"Saved: {out_html}")
    if not args.no_open:
        webbrowser.open(out_html.resolve().as_uri())


if __name__ == "__main__":
    main()
