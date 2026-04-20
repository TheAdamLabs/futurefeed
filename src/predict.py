"""
predict.py -- Predict next-bucket topics and chain predictions across horizons.

Single-step prediction (predict_next_bucket):
  Given the current bucket B_t, look at all lag-1 outgoing edges.
  Each target cluster accumulates a score from all sources that drive it.
  All contributing sources are tracked (not just the strongest one).

Multi-horizon chaining (predict_chain):
  Horizon 1  — lag-1 edges from B_last (real clusters)
  Horizon 2  — lag-1 edges from H1 predicted clusters
               + lag-2 edges from B_last
               + lag-1 edges from B_{last-1}
  Horizon h  — lag-1 from H(h-1) predicted
               + lag-h from B_last, lag-(h-1) from B_{last-1}, …

This means an older topic can cause a future event both directly (via its
stored lag-k edge) and indirectly (by driving an intermediate predicted topic
which then drives the next step).

Evaluation (hold-one-out on each consecutive bucket pair).
"""

import re
import numpy as np
from collections import defaultdict

from config import Config


def _topic_label(node: dict) -> str:
    """
    Synthesize a compact forward-looking topic label from a cluster's
    keywords and categories.  Never reuses a past article title.

    Format: "{top categories} · {top keywords}"
    """
    keywords = node.get("keywords", [])
    cats_raw = node.get("top_categories", node.get("categories", []))

    # Strip common AWS taxonomy prefixes (e.g. "general:products/…", "marketing:…")
    clean_cats: list[str] = []
    for cat in cats_raw:
        cat = re.sub(r"^(general:|marketing:|technical:)[^/]*/", "", cat)
        cat = re.sub(r"^(general:|marketing:|technical:)", "", cat)
        cat = cat.replace("-", " ").strip()
        if cat and cat not in clean_cats:
            clean_cats.append(cat)

    cat_part = " / ".join(clean_cats[:2])
    kw_part  = ", ".join(keywords[:4])

    if cat_part and kw_part:
        return f"{cat_part} · {kw_part}"
    return cat_part or kw_part or "Predicted topic"


def _topic_signal(node: dict) -> dict:
    """
    Structured topic signal for an LLM to use when drafting a predicted post.
    Contains everything semantic about the cluster except the past article title.
    """
    return {
        "keywords":    node.get("keywords", []),
        "categories":  node.get("top_categories", node.get("categories", [])),
        "feeds":       node.get("blogs", []),
        "post_count":  node.get("size", 0),
        "momentum":    node.get("momentum", 0.0),
    }



def predict_next_bucket(
    graph: dict,
    clustered_buckets: dict,
    current_bucket_key: str,
    cfg: Config | None = None,
) -> list[dict]:
    """
    Predict the most likely topics for the bucket after `current_bucket_key`.

    All clusters that contribute to a given target are recorded in `sources`
    (not just the single strongest one).

    Returns a ranked list of predicted topic dicts:
        {
            "rank": int,
            "horizon": 1,
            "confidence": float,
            "topic_label": str,              # synthesized label (keywords + categories)
            "topic_signal": {                # structured signal for LLM post drafting
                "keywords": list[str],
                "categories": list[str],
                "feeds": list[str],
                "post_count": int,
                "momentum": float,
            },
            "target_cluster_id": str,
            "source_cluster_id": str,        # primary (highest-score) source
            "source_title": str,
            "sources": [{"cluster_id", "score"}, …],  # all contributors
        }
    """
    cfg = cfg or Config.default()
    nodes = graph["nodes"]
    driver_scores = graph["driver_scores"]

    current_clusters = clustered_buckets.get(current_bucket_key, [])
    if not current_clusters:
        return []

    outgoing_edges: dict[str, list[dict]] = defaultdict(list)
    for edge in graph["edges"]:
        outgoing_edges[edge["source"]].append(edge)

    successor_scores: dict[str, float] = defaultdict(float)
    successor_sources: dict[str, list[dict]] = defaultdict(list)

    for c in current_clusters:
        cid = c["cluster_id"]
        src_score = driver_scores.get(cid, 0.0)
        for edge in outgoing_edges.get(cid, []):
            if edge.get("lag", 1) != 1:
                continue
            tgt = edge["target"]
            combined = src_score * edge["weight"]
            successor_scores[tgt] += combined
            successor_sources[tgt].append({"cluster_id": cid, "score": round(combined, 4)})

    ranked = sorted(
        [(tgt, score) for tgt, score in successor_scores.items() if score >= cfg.min_pred_score],
        key=lambda x: -x[1],
    )[:cfg.top_k]

    max_score = ranked[0][1] if ranked else 1.0

    predictions = []
    for rank, (tgt_cid, score) in enumerate(ranked, start=1):
        tgt_node = nodes.get(tgt_cid, {})
        sources = sorted(successor_sources[tgt_cid], key=lambda s: -s["score"])
        primary_cid = sources[0]["cluster_id"] if sources else ""
        primary_node = nodes.get(primary_cid, {})

        predictions.append(
            {
                "rank": rank,
                "horizon": 1,
                "confidence": round(score / max_score, 4),
                "topic_label": _topic_label(tgt_node),
                "topic_signal": _topic_signal(tgt_node),
                "target_cluster_id": tgt_cid,
                "source_cluster_id": primary_cid,
                "source_title": primary_node.get("representative_title", primary_cid),
                "sources": sources,
            }
        )

    return predictions


def predict_chain(
    graph: dict,
    clustered_buckets: dict,
    cfg: Config | None = None,
) -> list[list[dict]]:
    """
    Predict topics for the next `cfg.default_horizon` future buckets using
    centroid-similarity scoring across ALL recent historical buckets.

    Algorithm for each horizon h:
      1. Source pool — all clusters from the last max_lag buckets, each weighted
         by driver_score * lag_decay^k (k=0 = most recent) * lag_decay^(h-1)
         (additional per-horizon decay).  For h>1, the previous horizon's
         top predictions are also added as virtual sources (using their target
         cluster's centroid), letting the chain propagate forward.

      2. Target candidates — all historical clusters EXCEPT those already
         predicted in a prior horizon and the last bucket itself (we're
         predicting what comes AFTER it).

      3. Scoring — matrix multiply of source centroids × target centroids gives
         cosine similarities.  Multiply by source weights and sum per target.
         This naturally aggregates signal from many source buckets.

      4. Sources list — for each top-k target, the contributing source clusters
         are sorted by their individual contribution, giving a true multi-bucket
         attribution list.

    Returns: list of horizon prediction lists, index 0 = B+1, 1 = B+2, …
    """
    cfg = cfg or Config.default()
    bucket_order = graph["bucket_order"]
    nodes = graph["nodes"]
    driver_scores = graph["driver_scores"]

    # Build centroid index from the clustered_buckets passed in.
    # Callers must supply real centroids (not zeros) for meaningful similarity scoring.
    centroid_index: dict[str, np.ndarray] = {
        c["cluster_id"]: c["centroid"]
        for clusters in clustered_buckets.values()
        for c in clusters
        if c.get("centroid") is not None
    }

    # Base source pool: last max_lag buckets, recency-weighted.
    # k=0 → most recent bucket (lag_decay^0 = 1.0), k=1 → one older, etc.
    recent_bks = bucket_order[-cfg.max_lag:]
    last_bk = bucket_order[-1]
    base_sources: list[dict] = []
    for i, bk in enumerate(recent_bks):
        k = len(recent_bks) - 1 - i
        recency = cfg.lag_decay ** k
        for c in clustered_buckets.get(bk, []):
            cid = c["cluster_id"]
            ds = driver_scores.get(cid, 0.0)
            # The most recent bucket has no outgoing edges yet, so driver_score is always 0.
            # Use cluster size as a proxy: a 10-post cluster gets weight 1.0.
            if ds == 0 and bk == last_bk:
                size = nodes.get(cid, {}).get("size", 1)
                ds = min(size / 10.0, 1.0)
            w = ds * recency
            centroid = centroid_index.get(cid)
            if w > 0 and centroid is not None:
                base_sources.append({
                    "cluster_id": cid,
                    "centroid": centroid,
                    "base_weight": w,
                    "bucket_key": bk,
                })

    # All candidate cluster IDs with known centroids, minus the last bucket
    # (we're forecasting what comes AFTER it, not re-predicting it).
    all_candidate_cids: list[str] = [
        cid for cid, node in nodes.items()
        if node.get("bucket_key") != last_bk and centroid_index.get(cid) is not None
    ]

    if not all_candidate_cids or not base_sources:
        return []

    all_horizons: list[list[dict]] = []
    excluded_cids: set[str] = set()          # accumulates already-predicted targets
    virtual_sources: list[dict] = []          # top predictions from prior horizon

    for h in range(1, cfg.default_horizon + 1):
        # Additional per-horizon decay applied to all base sources
        horizon_factor = cfg.lag_decay ** (h - 1)

        # This horizon's source list: decayed base + virtual sources from h-1
        sources: list[dict] = [
            {**s, "eff_weight": s["base_weight"] * horizon_factor}
            for s in base_sources
        ] + virtual_sources

        # Candidates: exclude last bucket and anything already predicted
        candidate_cids = [
            cid for cid in all_candidate_cids if cid not in excluded_cids
        ]
        if not candidate_cids or not sources:
            all_horizons.append([])
            continue

        # Matrix multiply: (S, D) x (D, T) → (S, T) cosine similarities
        src_matrix = np.stack([s["centroid"] for s in sources])       # (S, D)
        tgt_matrix = np.stack([centroid_index[c] for c in candidate_cids])  # (T, D)
        sim_matrix  = np.maximum(src_matrix @ tgt_matrix.T, 0.0)     # (S, T), clip negatives

        src_weights = np.array([s["eff_weight"] for s in sources])    # (S,)
        weighted    = src_weights[:, None] * sim_matrix               # (S, T)
        total_scores = weighted.sum(axis=0)                           # (T,)

        # Rank candidates
        cid_to_tidx = {cid: i for i, cid in enumerate(candidate_cids)}
        top_indices = np.argsort(total_scores)[::-1]
        ranked = [
            (candidate_cids[i], float(total_scores[i]))
            for i in top_indices
            if total_scores[i] >= cfg.min_pred_score
        ][:cfg.top_k]

        if not ranked:
            all_horizons.append([])
            continue

        max_score    = ranked[0][1]
        horizon_decay = cfg.lag_decay ** (h - 1)

        h_preds: list[dict] = []
        for rank, (tgt_cid, score) in enumerate(ranked, start=1):
            tgt_node = nodes.get(tgt_cid, {})

            # Per-source contributions for this target (aggregate by cluster_id)
            t_idx = cid_to_tidx[tgt_cid]
            src_contribs: dict[str, float] = defaultdict(float)
            for s, contrib in zip(sources, weighted[:, t_idx]):
                if contrib > 0:
                    src_contribs[s["cluster_id"]] += float(contrib)

            source_list = sorted(
                [{"cluster_id": cid, "score": round(sc, 4)} for cid, sc in src_contribs.items()],
                key=lambda x: -x["score"],
            )[:10]

            primary_cid = source_list[0]["cluster_id"] if source_list else ""
            primary_node = nodes.get(primary_cid, {})

            h_preds.append({
                "rank": rank,
                "horizon": h,
                "confidence": round((score / max_score) * horizon_decay, 4),
                "topic_label": _topic_label(tgt_node),
                "topic_signal": _topic_signal(tgt_node),
                "target_cluster_id": tgt_cid,
                "source_cluster_id": primary_cid,
                "source_title": primary_node.get("representative_title", primary_cid),
                "sources": source_list,
            })

        all_horizons.append(h_preds)

        # Exclude this horizon's targets from future horizons for diversity
        for pred in h_preds:
            excluded_cids.add(pred["target_cluster_id"])

        # Build virtual sources for the next horizon from this horizon's top predictions.
        # Un-decay confidence (remove the horizon_decay factor) to get the raw
        # normalized score, then apply one extra lag_decay step so virtual sources
        # carry slightly less weight than fresh historical sources.
        virtual_sources = []
        for pred in h_preds:
            tgt_cid = pred["target_cluster_id"]
            tgt_centroid = centroid_index.get(tgt_cid)
            if tgt_centroid is not None:
                norm_score = (
                    pred["confidence"] / horizon_decay if horizon_decay > 0 else pred["confidence"]
                )
                vw = norm_score * cfg.lag_decay
                virtual_sources.append({
                    "cluster_id": tgt_cid,
                    "centroid": tgt_centroid,
                    "base_weight": vw,
                    "eff_weight": vw,
                    "bucket_key": f"~virtual~h{h}",
                })

    return all_horizons


def predict_from_current(
    graph: dict,
    clustered_buckets: dict,
    cfg: Config | None = None,
) -> list[dict]:
    """
    Single-step convenience wrapper: predict B+1 from the most recent bucket.

    Falls back to second-to-last bucket if the last has no outgoing edges.
    """
    cfg = cfg or Config.default()
    bucket_order = graph["bucket_order"]
    if not bucket_order:
        return []

    last_bucket = bucket_order[-1]
    preds = predict_next_bucket(graph, clustered_buckets, last_bucket, cfg)

    if not preds and len(bucket_order) >= 2:
        second_last = bucket_order[-2]
        preds = predict_next_bucket(graph, clustered_buckets, second_last, cfg)
        for p in preds:
            p["note"] = "estimated from prior bucket (last bucket has no successors yet)"

    return preds


def _cluster_label(cluster: dict, nodes: dict) -> str:
    """Get a human-readable label for a cluster."""
    node = nodes.get(cluster["cluster_id"], {})
    return node.get("representative_title") or cluster["posts"][0]["title"] if cluster.get("posts") else cluster["cluster_id"]


def evaluate(
    graph: dict,
    clustered_buckets: dict,
    cfg: Config | None = None,
) -> dict:
    """
    Evaluate predictions across all bucket transitions (hold-one-out on each bucket).

    For each consecutive pair (B_t, B_{t+1}):
      - Predict B_{t+1} using graph trained up to B_t
      - Compare predicted cluster centroids to actual B_{t+1} centroids
      - Score: hit if max cosine_sim(predicted_centroid, actual_centroid) >= threshold

    Returns evaluation metrics dict.
    """
    cfg = cfg or Config.default()
    bucket_order = graph["bucket_order"]
    nodes = graph["nodes"]

    # Build centroid index: cluster_id -> centroid (need from clustered_buckets)
    centroid_index: dict[str, np.ndarray] = {}
    for clusters in clustered_buckets.values():
        for c in clusters:
            centroid_index[c["cluster_id"]] = c["centroid"]

    # Build predicted target ids by bucket_key
    # (which clusters a bucket drives to, based on graph edges)
    outgoing_edges: dict[str, list[dict]] = defaultdict(list)
    for edge in graph["edges"]:
        outgoing_edges[edge["source"]].append(edge)

    n_transitions = 0
    total_hit_rate = 0.0
    total_avg_sim = 0.0
    per_bucket_results = []

    for i, bk_t in enumerate(bucket_order[:-1]):
        bk_t1 = bucket_order[i + 1]
        predictions = predict_next_bucket(graph, clustered_buckets, bk_t, cfg)
        actual_clusters = clustered_buckets.get(bk_t1, [])

        if not predictions or not actual_clusters:
            continue

        # For each actual cluster, check if any prediction is close enough
        hits = 0
        sims = []

        for actual in actual_clusters:
            act_centroid = centroid_index.get(actual["cluster_id"])
            if act_centroid is None:
                continue

            best_sim = 0.0
            for pred in predictions:
                pred_cid = pred.get("target_cluster_id", "")
                pred_centroid = centroid_index.get(pred_cid)
                if pred_centroid is not None:
                    sim = float(np.dot(act_centroid, pred_centroid))
                    best_sim = max(best_sim, sim)

            sims.append(best_sim)
            if best_sim >= cfg.hit_threshold:
                hits += 1

        hit_rate = hits / len(actual_clusters) if actual_clusters else 0.0
        avg_sim = float(np.mean(sims)) if sims else 0.0

        per_bucket_results.append(
            {
                "bucket": bk_t,
                "next_bucket": bk_t1,
                "n_predictions": len(predictions),
                "n_actual": len(actual_clusters),
                "hits": hits,
                "hit_rate": round(hit_rate, 4),
                "avg_sim": round(avg_sim, 4),
            }
        )

        total_hit_rate += hit_rate
        total_avg_sim += avg_sim
        n_transitions += 1

    return {
        "n_transitions_evaluated": n_transitions,
        "overall_hit_rate": round(total_hit_rate / n_transitions, 4) if n_transitions else 0.0,
        "overall_avg_sim": round(total_avg_sim / n_transitions, 4) if n_transitions else 0.0,
        "hit_threshold": cfg.hit_threshold,
        "per_bucket": per_bucket_results,
    }


def prediction_summary(predictions: list[dict], next_bucket_key: str = "") -> str:
    lines = [f"\nPredicted topics for next bucket{' (' + next_bucket_key + ')' if next_bucket_key else ''}:"]
    for p in predictions:
        sig = p.get("topic_signal", {})
        kw   = ", ".join(sig.get("keywords", [])[:4])
        cats = ", ".join(sig.get("categories", [])[:3])
        feeds = ", ".join(sig.get("feeds", [])[:2])
        lines.append(
            f"  [{p['rank']:>2}] conf={p['confidence']:.3f}  {p['topic_label'][:65]}"
        )
        if kw:
            lines.append(f"       kw: {kw}")
        if cats:
            lines.append(f"       ct: {cats}")
        if feeds:
            lines.append(f"       feed: {feeds}")
        lines.append(f"       driven by: {p['source_title'][:55]}")
    return "\n".join(lines)


def evaluation_summary(eval_results: dict) -> str:
    lines = [
        "\n=== Evaluation Results ===",
        f"Transitions evaluated: {eval_results['n_transitions_evaluated']}",
        f"Hit threshold (cosine sim): {eval_results['hit_threshold']}",
        f"Overall hit rate: {eval_results['overall_hit_rate']:.1%}",
        f"Overall avg cosine sim: {eval_results['overall_avg_sim']:.4f}",
        "",
        "Per-bucket breakdown (last 10):",
    ]
    for r in eval_results["per_bucket"][-10:]:
        lines.append(
            f"  {r['bucket']} -> {r['next_bucket']}: "
            f"hit_rate={r['hit_rate']:.1%} avg_sim={r['avg_sim']:.3f} "
            f"({r['hits']}/{r['n_actual']} actual clusters hit)"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    from pathlib import Path
    from preprocess import load_feed, load_feeds
    from embeddings import compute_embeddings
    from clustering import cluster_all_buckets
    from events import summarize_all_clusters
    from causality import build_causal_graph, enrich_graph_with_events

    path = sys.argv[1] if len(sys.argv) > 1 else "feeds/"

    if Path(path).is_dir():
        feed_data = load_feeds(path)
    else:
        feed_data = load_feed(path)

    cfg = Config.default()
    emb_data = compute_embeddings(feed_data)
    clustered = cluster_all_buckets(feed_data, emb_data, cfg)
    summarized = summarize_all_clusters(clustered, feed_data, emb_data, cfg)
    graph = build_causal_graph(clustered, cfg)
    enrich_graph_with_events(graph, summarized)

    # Live prediction from most recent bucket
    predictions = predict_from_current(graph, clustered, cfg)
    last_bucket = graph["bucket_order"][-1]
    print(prediction_summary(predictions, f"after {last_bucket}"))

    # Evaluation
    eval_results = evaluate(graph, clustered, cfg)
    print(evaluation_summary(eval_results))
