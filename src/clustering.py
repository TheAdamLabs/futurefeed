"""
clustering.py -- Cluster posts within each time bucket into topic threads.

Uses agglomerative clustering with cosine distance (average linkage).
Handles sparse buckets (< MIN_CLUSTER_SIZE posts) gracefully by treating
each post as its own singleton cluster.

Each cluster dict:
    {
        "cluster_id":  str,          # "{bucket_key}_{index}"
        "bucket_key":  str,          # ISO date of bucket
        "posts":       list[dict],
        "centroid":    np.ndarray,   # L2-normalized mean embedding
        "size":        int,
        "categories":  list[str],    # union of all member post categories
    }
"""

import numpy as np
from sklearn.cluster import AgglomerativeClustering

from embeddings import get_post_embeddings
from config import Config


def cluster_bucket(
    posts: list[dict],
    emb_data: dict,
    bucket_key: str,
    cfg: Config | None = None,
) -> list[dict]:
    """
    Cluster posts in one time bucket into topic threads.

    Returns clusters sorted by size descending.
    """
    cfg = cfg or Config.default()
    if not posts:
        return []

    embs = get_post_embeddings(posts, emb_data)

    if len(posts) < cfg.min_posts_to_cluster:
        # Too sparse to cluster: each post is its own cluster.
        return [
            _make_cluster(f"{bucket_key}_{i}", bucket_key, [p], embs[i : i + 1])
            for i, p in enumerate(posts)
        ]

    clustering = AgglomerativeClustering(
        n_clusters=None,
        metric="cosine",
        linkage="average",
        distance_threshold=cfg.distance_threshold,
    )
    labels = clustering.fit_predict(embs)

    groups: dict[int, list[int]] = {}
    for i, label in enumerate(labels):
        groups.setdefault(int(label), []).append(i)

    clusters = []
    for local_id, (label, indices) in enumerate(sorted(groups.items())):
        cluster_posts = [posts[i] for i in indices]
        cluster_embs = embs[indices]
        clusters.append(
            _make_cluster(f"{bucket_key}_{local_id}", bucket_key, cluster_posts, cluster_embs)
        )

    clusters.sort(key=lambda c: c["size"], reverse=True)
    return clusters


def _make_cluster(
    cluster_id: str, bucket_key: str, posts: list[dict], embs: np.ndarray
) -> dict:
    centroid = embs.mean(axis=0)
    norm = np.linalg.norm(centroid)
    if norm > 0:
        centroid = centroid / norm

    categories: set[str] = set()
    for p in posts:
        categories.update(p.get("categories", []))

    return {
        "cluster_id": cluster_id,
        "bucket_key": bucket_key,
        "posts": posts,
        "centroid": centroid,
        "size": len(posts),
        "categories": sorted(categories),
    }


def cluster_all_buckets(
    feed_data: dict,
    emb_data: dict,
    cfg: Config | None = None,
) -> dict[str, list[dict]]:
    """
    Cluster all buckets.  Returns { bucket_key: [cluster, ...] }.
    """
    cfg = cfg or Config.default()
    result = {}
    for bucket_key, posts in feed_data["buckets"].items():
        result[bucket_key] = cluster_bucket(posts, emb_data, bucket_key, cfg)
    return result


def clustering_summary(clustered_buckets: dict) -> str:
    lines = []
    for bucket_key, clusters in clustered_buckets.items():
        n_posts = sum(c["size"] for c in clusters)
        lines.append(f"\n{bucket_key}: {len(clusters)} clusters  ({n_posts} posts)")
        for c in clusters[:5]:
            rep = c["posts"][0]["title"][:65]
            cats = ", ".join(c["categories"][:3])
            lines.append(f"  [{c['size']:>3}]  {rep}")
            if cats:
                lines.append(f"         cats: {cats}")
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    from pathlib import Path
    from preprocess import load_feed, load_feeds
    from embeddings import compute_embeddings

    path = sys.argv[1] if len(sys.argv) > 1 else "feeds/"

    if Path(path).is_dir():
        feed_data = load_feeds(path)
    else:
        feed_data = load_feed(path)

    emb_data = compute_embeddings(feed_data)
    clustered = cluster_all_buckets(feed_data, emb_data, Config.default())

    total_clusters = sum(len(cs) for cs in clustered.values())
    total_posts = sum(c["size"] for cs in clustered.values() for c in cs)
    print(f"Total clusters: {total_clusters} across {len(clustered)} buckets ({total_posts} posts)")
    print(clustering_summary(clustered))
