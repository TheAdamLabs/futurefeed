"""
events.py -- Build a rich summary for each topic thread (cluster).

For each cluster we compute:
  - representative_title: the post title closest to the cluster centroid
  - keywords: top discriminative terms via TF-IDF (cluster vs full bucket)
  - top_categories: most frequent category tags across member posts
  - blogs: set of feed names that contributed posts

The result is a plain dict that can be JSON-serialized (centroid is dropped here;
it lives in the cluster dict from clustering.py).
"""

import re
from collections import Counter

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from config import Config


def _clean_text(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    text = text.lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _representative_title(cluster: dict) -> str:
    """Return the title of the post whose embedding is closest to the centroid."""
    posts = cluster["posts"]
    if len(posts) == 1:
        return posts[0]["title"]

    centroid = cluster["centroid"]  # already normalized
    # Reuse centroid from cluster dict; posts carry guids, we need embeddings.
    # We'll compute dot products via the emb_data passed to summarize_cluster.
    return posts[0]["title"]  # fallback; overridden in summarize_cluster


def summarize_cluster(
    cluster: dict,
    all_bucket_posts: list[dict],
    emb_data: dict,
    cfg: Config | None = None,
) -> dict:
    """
    Build a summary dict for a single cluster.

    Args:
        cluster:           cluster dict from clustering.py
        all_bucket_posts:  ALL posts in the same bucket (for TF-IDF contrast)
        emb_data:          embedding data dict from embeddings.py
    """
    cfg = cfg or Config.default()
    posts = cluster["posts"]

    # --- Representative title: closest to centroid ---
    centroid = cluster["centroid"]
    from embeddings import get_post_embeddings

    try:
        embs = get_post_embeddings(posts, emb_data)
        sims = embs @ centroid
        rep_idx = int(np.argmax(sims))
    except KeyError:
        rep_idx = 0
    representative_title = posts[rep_idx]["title"]

    # --- TF-IDF keywords ---
    cluster_texts = [_clean_text(p["text"]) for p in posts]
    all_texts = [_clean_text(p["text"]) for p in all_bucket_posts]

    keywords: list[str] = []
    if len(all_texts) >= 2:
        try:
            vectorizer = TfidfVectorizer(
                min_df=cfg.min_df,
                max_df=0.95,
                stop_words="english",
                ngram_range=(1, 2),
            )
            tfidf_matrix = vectorizer.fit_transform(all_texts)
            feature_names = vectorizer.get_feature_names_out()

            # Indices of posts belonging to this cluster
            cluster_indices = [
                i for i, p in enumerate(all_bucket_posts) if p["guid"] in {c["guid"] for c in posts}
            ]
            if cluster_indices:
                cluster_vecs = tfidf_matrix[cluster_indices]
                scores = np.asarray(cluster_vecs.mean(axis=0)).flatten()
                top_idx = scores.argsort()[::-1][:cfg.top_keywords]
                keywords = [feature_names[i] for i in top_idx if scores[i] > 0]
        except ValueError:
            pass  # too few documents; skip TF-IDF

    # --- Top categories ---
    cat_counter: Counter = Counter()
    for p in posts:
        for cat in p.get("categories", []):
            cat_counter[cat] += 1
    top_categories = [cat for cat, _ in cat_counter.most_common(cfg.top_categories)]

    # --- Contributing blogs ---
    blogs = sorted({p.get("blog", "") for p in posts if p.get("blog")})

    return {
        "cluster_id": cluster["cluster_id"],
        "bucket_key": cluster["bucket_key"],
        "size": cluster["size"],
        "representative_title": representative_title,
        "keywords": keywords,
        "top_categories": top_categories,
        "blogs": blogs,
        "all_categories": cluster["categories"],
        "post_titles": [p["title"] for p in posts],
        "post_guids": [p["guid"] for p in posts],
    }


def summarize_all_clusters(
    clustered_buckets: dict,
    feed_data: dict,
    emb_data: dict,
    cfg: Config | None = None,
) -> dict[str, list[dict]]:
    """
    Summarize all clusters for all buckets.

    Returns { bucket_key: [summary_dict, ...] }
    """
    cfg = cfg or Config.default()
    result: dict[str, list[dict]] = {}
    for bucket_key, clusters in clustered_buckets.items():
        all_bucket_posts = feed_data["buckets"][bucket_key]
        summaries = [
            summarize_cluster(c, all_bucket_posts, emb_data, cfg) for c in clusters
        ]
        result[bucket_key] = summaries
    return result


def events_summary(summarized_buckets: dict) -> str:
    lines = []
    for bucket_key, summaries in summarized_buckets.items():
        if not summaries:
            continue
        lines.append(f"\n=== {bucket_key} ({len(summaries)} topics) ===")
        for s in summaries[:4]:
            lines.append(f"  [{s['size']:>3} posts]  {s['representative_title'][:70]}")
            if s["keywords"]:
                lines.append(f"           kw: {', '.join(s['keywords'][:5])}")
            if s["top_categories"]:
                lines.append(f"           ct: {', '.join(s['top_categories'][:4])}")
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
    summarized = summarize_all_clusters(clustered, feed_data, emb_data, Config.default())

    total = sum(len(s) for s in summarized.values())
    print(f"Total topic summaries: {total}")
    print(events_summary(summarized))
