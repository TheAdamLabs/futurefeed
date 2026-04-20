"""
embeddings.py -- Compute and cache sentence embeddings for feed posts.

Embeddings are stored as a numpy .npy file (matrix) alongside a JSON index
mapping guid -> row index so we can look up any post's embedding by guid.

Cache path: output/<feed_slug>/embeddings.npy
Index path:  output/<feed_slug>/embeddings_index.json
"""

import json
from pathlib import Path

import numpy as np


MODEL_NAME = "all-MiniLM-L6-v2"
_model = None  # lazy-loaded singleton


def _get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        print(f"Loading embedding model '{MODEL_NAME}'...")
        _model = SentenceTransformer(MODEL_NAME)
        print("Model ready.")
    return _model


def _cache_paths(output_dir: Path, feed_slug: str) -> tuple[Path, Path]:
    feed_out = output_dir / feed_slug
    feed_out.mkdir(parents=True, exist_ok=True)
    return feed_out / "embeddings.npy", feed_out / "embeddings_index.json"


def compute_embeddings(feed_data: dict, output_dir: str | Path = "output") -> dict:
    """
    Compute or load cached embeddings for all posts in feed_data.

    Returns:
        {
            "matrix": np.ndarray shape (N, dim),
            "guid_to_idx": {guid: int},
            "idx_to_guid": {int: guid},
        }
    """
    output_dir = Path(output_dir)
    feed_slug = feed_data["feed_slug"]
    npy_path, idx_path = _cache_paths(output_dir, feed_slug)

    # Collect all posts in chronological order (bucket order preserved)
    all_posts = []
    for posts in feed_data["buckets"].values():
        all_posts.extend(posts)

    guids = [p["guid"] for p in all_posts]

    # Check cache: valid if all guids are present
    if npy_path.exists() and idx_path.exists():
        with open(idx_path) as f:
            cached_index = json.load(f)
        if set(guids) == set(cached_index["guid_to_idx"].keys()):
            print(f"Loading cached embeddings from {npy_path}")
            matrix = np.load(str(npy_path))
            guid_to_idx = {g: int(i) for g, i in cached_index["guid_to_idx"].items()}
            idx_to_guid = {int(i): g for g, i in guid_to_idx.items()}
            return {"matrix": matrix, "guid_to_idx": guid_to_idx, "idx_to_guid": idx_to_guid}

    # Compute embeddings
    model = _get_model()
    texts = [p["text"] for p in all_posts]
    print(f"Embedding {len(texts)} posts for feed '{feed_slug}'...")
    matrix = model.encode(texts, show_progress_bar=True, batch_size=64, normalize_embeddings=True)

    guid_to_idx = {guid: i for i, guid in enumerate(guids)}
    idx_to_guid = {i: guid for i, guid in enumerate(guids)}

    # Save cache
    np.save(str(npy_path), matrix)
    with open(idx_path, "w") as f:
        json.dump({"guid_to_idx": guid_to_idx}, f)

    print(f"Embeddings saved to {npy_path}  shape={matrix.shape}")
    return {"matrix": matrix, "guid_to_idx": guid_to_idx, "idx_to_guid": idx_to_guid}


def get_post_embeddings(posts: list[dict], emb_data: dict) -> np.ndarray:
    """Return embedding matrix rows for a list of posts (in order)."""
    idx = [emb_data["guid_to_idx"][p["guid"]] for p in posts]
    return emb_data["matrix"][idx]


if __name__ == "__main__":
    import sys
    from preprocess import load_feed

    path = sys.argv[1] if len(sys.argv) > 1 else "feeds/aws_news.csv"
    feed_data = load_feed(path)
    emb_data = compute_embeddings(feed_data)
    print(f"Matrix shape: {emb_data['matrix'].shape}")
    print(f"Sample guids: {list(emb_data['guid_to_idx'].keys())[:3]}")
