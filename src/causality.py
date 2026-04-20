"""
causality.py -- Cross-bucket causal linking and driver scoring.

For each bucket pair (B_t, B_{t+lag}) where lag in 1..MAX_LAG we:
  1. Compute cosine similarity between all cluster centroid pairs.
  2. Compute Jaccard similarity of category tag sets.
  3. Combine: base_weight = alpha * cosine + beta * jaccard
  4. Apply temporal decay: weight = base_weight * LAG_DECAY^(lag-1)
     so lag-1 (consecutive) edges are unpenalised, older links fade.
  5. Keep edges above a minimum weight threshold.
  6. Driver score per cluster = sum of outgoing edge weights (all lags).
  7. Momentum: clusters that have predecessors across multiple steps.

The `lag` field on each edge records the temporal distance so the
visualisation can render long-range links differently.
"""

import numpy as np
from collections import defaultdict

from config import Config


def _jaccard(set_a: set, set_b: set) -> float:
    if not set_a and not set_b:
        return 0.0
    intersection = len(set_a & set_b)
    union = len(set_a | set_b)
    return intersection / union if union > 0 else 0.0


def _cosine_sim(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity between two already-normalized vectors."""
    return float(np.dot(a, b))


def link_buckets(
    clusters_t: list[dict],
    clusters_t1: list[dict],
    lag: int = 1,
    alpha: float = 0.7,
    beta: float = 0.3,
    min_weight: float = 0.18,
    lag_decay: float = 0.88,
) -> list[dict]:
    """
    Compute directed edges from clusters in B_t to clusters in B_{t+lag}.

    The base weight is attenuated by lag_decay^(lag-1) so that consecutive-
    bucket edges (lag=1) are at full strength and older links fade gracefully.

    Returns list of edge dicts:
        { source, target, cosine, jaccard, base_weight, weight, lag }
    """
    decay = lag_decay ** (lag - 1)
    edges = []
    for src in clusters_t:
        cats_src = set(src["categories"])
        for tgt in clusters_t1:
            cats_tgt = set(tgt["categories"])

            cosine = _cosine_sim(src["centroid"], tgt["centroid"])
            jaccard = _jaccard(cats_src, cats_tgt)
            base_weight = alpha * cosine + beta * jaccard
            weight = base_weight * decay

            if weight >= min_weight:
                edges.append(
                    {
                        "source": src["cluster_id"],
                        "target": tgt["cluster_id"],
                        "cosine": round(cosine, 4),
                        "jaccard": round(jaccard, 4),
                        "base_weight": round(base_weight, 4),
                        "weight": round(weight, 4),
                        "lag": lag,
                    }
                )

    return edges


def build_causal_graph(
    clustered_buckets: dict,
    cfg: Config | None = None,
) -> dict:
    """
    Build the full causality graph across all bucket pairs up to max_lag apart.

    Edges spanning lag > 1 have their weight attenuated by lag_decay^(lag-1),
    capturing long-range causal links (e.g. a topic from 3 weeks ago driving
    a topic today) without overriding stronger consecutive-step signals.

    Returns:
        {
            "nodes": { cluster_id: cluster_dict_without_centroid },
            "edges": [ edge_dict, ... ],
            "driver_scores": { cluster_id: float },
            "bucket_order": [ bucket_key, ... ],
        }
    """
    cfg = cfg or Config.default()
    bucket_keys = list(clustered_buckets.keys())
    all_clusters: dict[str, dict] = {}
    all_edges: list[dict] = []

    # Register all nodes (exclude raw centroid array; keep lightweight fields)
    for bucket_key, clusters in clustered_buckets.items():
        for c in clusters:
            posts = c.get("posts", [])
            post_titles = [p["title"] for p in posts]
            node = {
                "cluster_id": c["cluster_id"],
                "bucket_key": c["bucket_key"],
                "size": c["size"],
                "categories": c["categories"],
                # representative_title: first post title (overridden by events.py if used)
                "representative_title": post_titles[0] if post_titles else c["cluster_id"],
                "post_titles": post_titles,
                "post_guids": [p["guid"] for p in posts],
                "blogs": sorted({p.get("blog", "") for p in posts if p.get("blog")}),
                "centroid_norm": float(np.linalg.norm(c["centroid"])),
            }
            all_clusters[c["cluster_id"]] = node

    # Link every bucket pair within max_lag distance
    for i in range(len(bucket_keys)):
        for lag in range(1, cfg.max_lag + 1):
            j = i + lag
            if j >= len(bucket_keys):
                break
            clusters_t = clustered_buckets[bucket_keys[i]]
            clusters_t1 = clustered_buckets[bucket_keys[j]]
            edges = link_buckets(
                clusters_t, clusters_t1,
                lag=lag, alpha=cfg.alpha, beta=cfg.beta,
                min_weight=cfg.min_edge_weight, lag_decay=cfg.lag_decay,
            )
            all_edges.extend(edges)

    # Driver scores: sum of outgoing edge weights, normalized within each bucket
    outgoing: dict[str, float] = defaultdict(float)
    for edge in all_edges:
        outgoing[edge["source"]] += edge["weight"]

    # Normalize per-bucket so scores are comparable across buckets
    driver_scores: dict[str, float] = {}
    for bucket_key, clusters in clustered_buckets.items():
        bucket_weights = [outgoing[c["cluster_id"]] for c in clusters]
        max_w = max(bucket_weights) if bucket_weights else 1.0
        for c in clusters:
            raw = outgoing[c["cluster_id"]]
            driver_scores[c["cluster_id"]] = round(raw / max_w, 4) if max_w > 0 else 0.0

    # Momentum: for each cluster in bucket B_{t+1} that has inbound edges,
    # check if its predecessor clusters also had predecessors -- meaning
    # this topic thread has been "flowing" for multiple steps.
    # We encode momentum as an extra field on nodes.
    inbound_map: dict[str, list[str]] = defaultdict(list)
    for edge in all_edges:
        inbound_map[edge["target"]].append(edge["source"])

    def _chain_depth(cluster_id: str, visited: set, depth: int = 0) -> int:
        if cluster_id in visited or depth > 10:
            return depth
        visited.add(cluster_id)
        predecessors = inbound_map.get(cluster_id, [])
        if not predecessors:
            return depth
        return max(_chain_depth(p, visited, depth + 1) for p in predecessors)

    for cluster_id, node in all_clusters.items():
        depth = _chain_depth(cluster_id, set())
        momentum = round(1.0 - cfg.momentum_decay ** max(depth, 1), 4)
        node["chain_depth"] = depth
        node["momentum"] = momentum

    return {
        "nodes": all_clusters,
        "edges": all_edges,
        "driver_scores": driver_scores,
        "bucket_order": bucket_keys,
    }


def enrich_graph_with_events(graph: dict, summarized_buckets: dict) -> None:
    """
    Optionally enrich graph nodes with richer summaries from events.py.
    Mutates graph in place.
    """
    for summaries in summarized_buckets.values():
        for s in summaries:
            cid = s["cluster_id"]
            if cid in graph["nodes"]:
                graph["nodes"][cid].update(
                    {
                        "representative_title": s["representative_title"],
                        "keywords": s.get("keywords", []),
                        "top_categories": s.get("top_categories", []),
                    }
                )


def causal_summary(graph: dict, top_n: int = 5) -> str:
    """Human-readable summary: top driver clusters per bucket."""
    lines = []
    bucket_order = graph["bucket_order"]
    driver_scores = graph["driver_scores"]
    nodes = graph["nodes"]
    edges = graph["edges"]

    # Group edges by source for quick lookup
    outgoing_edges: dict[str, list[dict]] = defaultdict(list)
    for e in edges:
        outgoing_edges[e["source"]].append(e)

    # Clusters per bucket
    clusters_by_bucket: dict[str, list[str]] = defaultdict(list)
    for cid, node in nodes.items():
        clusters_by_bucket[node["bucket_key"]].append(cid)

    for i, bk in enumerate(bucket_order[:-1]):  # skip last bucket (no next)
        cluster_ids = clusters_by_bucket[bk]
        if not cluster_ids:
            continue

        # Sort by driver score desc
        ranked = sorted(cluster_ids, key=lambda c: driver_scores.get(c, 0), reverse=True)
        lines.append(f"\n=== {bk} -- top drivers ===")

        for cid in ranked[:top_n]:
            node = nodes[cid]
            score = driver_scores.get(cid, 0)
            momentum = node.get("momentum", 0)
            rep_title = node.get("representative_title") or (node.get("post_titles") or [cid])[0]
            rep = rep_title[:65]
            out_edges = outgoing_edges[cid]
            targets = sorted(out_edges, key=lambda e: e["weight"], reverse=True)[:2]
            target_labels = []
            for e in targets:
                tgt_node = nodes.get(e["target"], {})
                tgt_rep = tgt_node.get("representative_title") or (tgt_node.get("post_titles") or [e["target"]])[0]
                target_labels.append(f"{tgt_rep[:40]!r} (w={e['weight']:.2f})")

            lines.append(
                f"  score={score:.2f} mom={momentum:.2f}  [{node['size']}p]  {rep}"
            )
            if target_labels:
                lines.append(f"    -> {' | '.join(target_labels)}")

    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    from pathlib import Path
    from preprocess import load_feed, load_feeds
    from embeddings import compute_embeddings
    from clustering import cluster_all_buckets

    path = sys.argv[1] if len(sys.argv) > 1 else "feeds/"

    if Path(path).is_dir():
        feed_data = load_feeds(path)
    else:
        feed_data = load_feed(path)

    emb_data = compute_embeddings(feed_data)
    clustered = cluster_all_buckets(feed_data, emb_data)
    graph = build_causal_graph(clustered, Config.default())

    lag_counts = defaultdict(int)
    for e in graph["edges"]:
        lag_counts[e.get("lag", 1)] += 1

    print(f"Nodes: {len(graph['nodes'])}")
    print(f"Edges: {len(graph['edges'])}")
    for lag in sorted(lag_counts):
        print(f"  lag={lag}: {lag_counts[lag]} edges")
    print(f"Driver scores computed: {len(graph['driver_scores'])}")
    print(causal_summary(graph, top_n=3))
