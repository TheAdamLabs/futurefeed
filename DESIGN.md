# FutureFeed — Design Document

## Problem

RSS feeds publish backward-looking content: you find out what happened after it has already happened. For newsletter writers, content strategists, and anyone trying to stay ahead of a domain, there is no structural way to answer:

> *"Given what has been written about over the past N weeks, what topics are most likely to emerge next week?"*

Manually tracking topic trends across a dozen feeds, building a mental model of what drives what, and turning that into an editorial calendar is expensive and imprecise. This project attempts to automate that reasoning: given a corpus of RSS feed posts, build a causal graph of topic threads over time and use it to predict the next likely topics — complete with the structured context an LLM would need to draft the actual post.

---

## What We Built

**FutureFeed** is an offline pipeline that takes one or more RSS feed CSV exports as input and produces:

1. A **causality graph** connecting topic threads across time — which topics historically drove which other topics, and how strongly.
2. A set of **forward predictions** for the next 1–3 time periods, with confidence scores and structured topic signals.
3. An **interactive D3.js visualization** of the full graph, including prediction nodes, causal arcs, and an LLM-ready prompt payload per prediction.

The primary prototype uses AWS blog feeds (~20 topic-specific RSS feeds spanning ~12 months) as the dataset.

---

## Architecture

The system is a linear pipeline of six stages:

```
CSV feeds
    │
    ▼
[1] preprocess.py      — deduplicate by GUID, parse dates, bucket by week
    │
    ▼
[2] embeddings.py      — sentence embeddings (all-MiniLM-L6-v2), cached to disk
    │
    ▼
[3] clustering.py      — agglomerative clustering within each time bucket
    │
    ▼
[4] events.py          — TF-IDF keywords + representative title per cluster
    │
    ▼
[5] causality.py       — directed multi-lag causal graph + driver scores
    │
    ▼
[6] predict.py         — multi-horizon chained predictions
    │
    ▼
    visualize.py       — interactive D3.js HTML output
```

Each stage is a standalone module with its own `__main__` block and can be run or tested independently.

---

## Stage-by-Stage Design

### 1. Preprocess (`preprocess.py`)

Loads one or more CSV files (columns: `guid`, `title`, `description`, `pub_date`, `categories`, `blog`, `link`). 

Key decisions:
- **Global deduplication by GUID** across all feeds before any processing. Cross-posting the same article to multiple feeds is common in the AWS dataset and would inflate cluster sizes and edge weights if not removed.
- **Automatic bucket size**: if feed span < 60 days → daily buckets; otherwise → weekly buckets (Monday-anchored ISO week keys). Weekly is the default for a year-long dataset.

Output: `{ feed_slug, bucket_size, buckets: { "2026-04-07": [post, ...] }, total_posts }`.

---

### 2. Embeddings (`embeddings.py`)

Encodes every post's `title + description` text using `all-MiniLM-L6-v2` (384-dimensional, L2-normalized). The model is lazy-loaded and embeddings are cached to `output/<feed_slug>/embeddings.npy` alongside a `guid → row_index` JSON index. On re-runs, the cache is valid if and only if the set of GUIDs is unchanged.

Normalization to unit length at encode time means all subsequent dot products are equivalent to cosine similarity — no division required downstream.

---

### 3. Clustering (`clustering.py`)

Within each time bucket, posts are clustered into **topic threads** using agglomerative clustering with cosine distance and average linkage. The distance threshold of 0.30 (≈ cosine similarity ≥ 0.70) means posts must be quite semantically close to be merged.

Each cluster carries:
- `centroid`: L2-normalized mean of member embeddings (used for causal linking)
- `categories`: union of all member post category tags
- `size`: post count
- `cluster_id`: `"{bucket_key}_{index}"` — stable, readable, and sortable

Buckets with fewer than 3 posts skip clustering and each post becomes a singleton.

---

### 4. Event Summaries (`events.py`)

Enriches each cluster with human-readable metadata for display:

- **Representative title**: the post whose embedding has the highest dot product with the cluster centroid.
- **Keywords**: top discriminative terms via TF-IDF, contrasting cluster posts against all posts in the same bucket (1–2 grams, stop-words removed, top 8 terms).
- **Top categories**: most frequent category tags across member posts.
- **Blogs**: set of feed names that contributed posts to this cluster.

---

### 5. Causality Graph (`causality.py`)

The core of the system. For every pair of time buckets `(B_i, B_j)` where `j - i ≤ MAX_LAG` (default 4), it computes directed edges from every cluster in `B_i` to every cluster in `B_j`:

```
base_weight = 0.7 × cosine(centroid_i, centroid_j)
            + 0.3 × jaccard(categories_i, categories_j)

weight = base_weight × LAG_DECAY^(lag - 1)
```

Where `LAG_DECAY = 0.65` means lag-2 edges have 65% of the weight of lag-1, lag-3 have 42%, etc. Edges below a minimum weight of 0.25 are dropped.

**Driver score**: sum of outgoing edge weights per cluster, normalized within each bucket so scores are comparable across different time periods. A driver score of 1.0 means this cluster was the strongest predictor of future topics in its bucket.

**Momentum**: recursive chain depth — how many generations of predecessors flow into this cluster. Encodes whether a topic is a brief spike or part of a sustained multi-week thread. `momentum = 1 - 0.5^depth`.

The graph is serialized to JSON (nodes, edges, driver scores, bucket order) and optionally to GraphML for external tools.

---

### 6. Prediction (`predict.py`)

#### Single-step (`predict_next_bucket`)

For a given bucket `B_t`, look at all outgoing edges and score every target cluster:

```
score(target) = Σ over sources: driver_score(source) × edge_weight
```

Confidence is normalized within the horizon: `confidence = score / max_score`.

#### Multi-horizon chaining (`predict_chain`)

Predicts 3 horizons (B+1, B+2, B+3) by iteratively using predicted clusters as a frontier:

- **B+1**: lag-1 edges from B_last's clusters.
- **B+2**: lag-1 edges from B+1 predicted clusters (chaining) + lag-2 edges from B_last + lag-1 edges from B_{last-1}.
- **B+3**: same pattern extended one step further.

Confidence decays across horizons: B+2 confidence is multiplied by `LAG_DECAY^1 = 0.65`, B+3 by `LAG_DECAY^2 = 0.42`, reflecting compounding uncertainty.

#### Frontier at the data boundary

The last bucket in the dataset has no outgoing edges (no future observations to learn from). Rather than falling back to an older bucket as the source, the system performs a **category-similarity proxy lookup**:

For each cluster in the last bucket, find the most category-similar cluster from buckets `B_1..B_{N-2}` (at least 2 steps back, so its lag-1 successors are in `B_{N-1}`, not `B_N`). Borrow that proxy cluster's outgoing edges, rewriting the `source` field to the last-bucket cluster's ID so prediction edges visually originate from the correct bucket.

This means B+1 predictions are historical analogues drawn from `B_{N-1}`, B+2 from `B_N`, etc. — not literally new clusters, but semantically: *"topics that historically followed content like what we see now."*

#### Topic signal

Each prediction carries a `topic_signal` payload — a structured JSON object with keywords, categories, feeds, post count, and momentum — designed to be injected directly into an LLM prompt for drafting a predicted future post without reference to specific past article titles.

---

## Visualization (`visualize.py`)

A self-contained D3.js HTML file rendered by the Python script. Takes the graph JSON and prediction output and produces an interactive causality timeline.

### Layout

- Columns = time buckets (left = oldest, right = newest historical, then prediction columns B+1/B+2/B+3)
- Rows = topic clusters within each bucket, sorted by driver score (highest at top)
- Node size = post count; node color = temporal position (blue → violet → red for historical, amber for predicted)

### Edges

All edges (historical + prediction) share a unified rendering pipeline:
- Color: blue/teal/gold gradient by weight for historical; amber gradient for prediction
- Thickness: scaled by edge weight
- Opacity: scaled by edge weight × temporal lag decay
- Historical lag > 1: dashed pattern (longer dash = older lag)
- Prediction edges: solid, rendered behind historical edges

### Nodes

A single rendering loop handles both historical and prediction nodes. Prediction nodes are distinguished only by an amber dashed outer ring. Both types support:
- Hover: highlights all directly incident edges, dims everything else
- Click: opens a modal with full topic detail

### Modal — Causal Arc

Both historical and predicted node modals display a **three-panel causal arc**:

```
[ Driven by ]  ·  [ this topic ]  ·  [ Drives ]
```

- **Historical nodes**: predecessors from `GRAPH.edges` (left), successors from `GRAPH.edges` (right). Topic cards are clickable and navigate to that node's modal.
- **Predicted nodes**: historical sources (left, from `pred.sources`), next-horizon predictions that list this cluster as a source (right, from `PRED_HORIZONS[hIdx+1]`). Also includes the raw `topic_signal` JSON for LLM integration.

### Unified Highlight

A single `highlightNode(id)` function handles all node types. It filters all `.edge-path` elements (historical + prediction share the same class) by `d.source === id || d.target === id`. Edges not directly incident dim to near-zero opacity, creating strong visual focus.

---

## Data Flow Summary

```
Input CSVs (one per feed topic)
  → deduplicated post stream
  → weekly time buckets
  → sentence embeddings (cached)
  → per-bucket topic clusters (centroids + categories)
  → TF-IDF summaries per cluster
  → directed causal graph (multi-lag, weighted)
  → driver scores + momentum per cluster
  → multi-horizon predictions with confidence decay
  → topic signal payloads (LLM-ready structured context)
  → interactive D3.js visualization (self-contained HTML)
```

---

## Key Hyperparameters

All hyperparameters live in **`src/config.py`** — the single source of truth.
Do not hardcode these values in other modules; import from `config` instead.

| Parameter | Default | Effect |
|---|---|---|
| `DISTANCE_THRESHOLD` | 0.30 | Cosine distance threshold for merging posts into a cluster (sim ≥ 0.70) |
| `MIN_POSTS_TO_CLUSTER` | 3 | Buckets with fewer posts skip clustering and use singletons |
| `ALPHA` / `BETA` | 0.7 / 0.3 | Weight of semantic vs. category similarity in edge scoring |
| `MAX_LAG` | 6 | Maximum number of time steps to look back for causal edges |
| `LAG_DECAY` | 0.88 | Weight multiplier per extra lag step (gentle decay; lag-6 ≈ 0.60×) |
| `MIN_EDGE_WEIGHT` | 0.18 | Minimum edge weight to retain after decay |
| `MOMENTUM_DECAY` | 0.5 | Driver-score decay across older buckets |
| `MIN_DF` | 1 | Minimum document frequency for TF-IDF keyword extraction |
| `TOP_KEYWORDS` | 8 | Keywords kept per cluster |
| `TOP_CATEGORIES` | 5 | Categories kept per cluster |
| `MIN_PRED_SCORE` | 0.10 | Minimum accumulated score to include a topic in predictions |
| `TOP_K` | 10 | Maximum predictions per horizon |
| `DEFAULT_HORIZON` | 3 | Number of future buckets to predict |
| `HIT_THRESHOLD` | 0.55 | Cosine similarity threshold for hit-rate evaluation |

---

## Limitations and Open Problems

**Predictions are historical analogues, not genuinely new content.** At the data frontier, B+1 predictions are clusters drawn from `B_{N-1}` that historically followed content similar to the current last bucket. The system can identify *what type* of content to expect next, but not generate new cluster identities for truly unseen topics.

**No LLM integration yet.** The `topic_signal` payload is designed and displayed in the UI, but the step of calling an LLM to draft an actual predicted post is not yet implemented.

**Category-similarity proxy is coarse.** At the frontier, the proxy matching uses Jaccard similarity on raw category strings. Centroid-based semantic similarity would be more accurate but requires the full embedding model at prediction time, which the visualization's JSON-only context cannot provide.

**Single source of truth is the feed archive.** The system has no live ingestion; RSS feeds must be manually exported to CSV and re-run through the pipeline. A scraper (`aws_rss_scraper.py`) exists but is not integrated into the pipeline.

**Evaluation is hold-one-out on historical data.** There is no ground truth for genuinely future predictions — accuracy is measured by predicting held-out buckets from the training window.

---

## Running the Pipeline

```bash
# Install dependencies
pip install -r requirements.txt

# Run pipeline on all feeds
python src/pipeline.py feeds/

# Build visualization (last 14 buckets, open in browser)
python src/visualize.py feeds/ --last-buckets 14

# Run pipeline with predictions and evaluation output
python src/pipeline.py feeds/ --predict
```

Outputs are written to `output/combined/`:
- `causality_graph.json` — full graph + prediction data (consumed by visualize.py)
- `causality_graph.html` — self-contained interactive visualization
- `causality_graph.graphml` — optional, for Gephi/yEd
- `summary.txt` — text summary of top drivers per bucket
