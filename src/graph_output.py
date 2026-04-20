"""
graph_output.py -- Export causality graph to JSON and print human-readable summary.

Outputs:
  - output/<feed_slug>/causality_graph.json   -- full graph (nodes + edges + scores)
  - output/<feed_slug>/summary.txt            -- human-readable driver summary
"""

import json
from pathlib import Path

import numpy as np

from causality import causal_summary


def save_centroids(clustered_buckets: dict, feed_slug: str, output_dir: str | Path = "output") -> Path:
    """
    Save cluster centroids to a compressed numpy archive alongside the graph JSON.

    Required by predict_chain (which needs real centroids for similarity scoring)
    when running from the visualization step without the full pipeline in memory.

    Format: output/<feed_slug>/centroids.npz  — keys are cluster_ids, values are centroid arrays.
    """
    out_dir = Path(output_dir) / feed_slug
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "centroids.npz"

    centroid_dict = {
        c["cluster_id"]: c["centroid"]
        for clusters in clustered_buckets.values()
        for c in clusters
        if c.get("centroid") is not None
    }
    np.savez_compressed(str(path), **centroid_dict)
    return path


def save_graph(graph: dict, feed_slug: str, output_dir: str | Path = "output") -> Path:
    """
    Serialize the causality graph to JSON.

    The graph is already JSON-safe (centroids excluded in build_causal_graph).
    """
    out_dir = Path(output_dir) / feed_slug
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "causality_graph.json"

    # Build a clean serializable version
    serializable = {
        "feed_slug": feed_slug,
        "bucket_order": graph["bucket_order"],
        "node_count": len(graph["nodes"]),
        "edge_count": len(graph["edges"]),
        "nodes": graph["nodes"],
        "edges": graph["edges"],
        "driver_scores": graph["driver_scores"],
    }

    with open(path, "w", encoding="utf-8") as f:
        json.dump(serializable, f, indent=2, ensure_ascii=False)

    return path


def save_summary(graph: dict, feed_slug: str, output_dir: str | Path = "output") -> Path:
    """Write human-readable causal summary to a text file."""
    out_dir = Path(output_dir) / feed_slug
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "summary.txt"

    text = causal_summary(graph, top_n=5)

    with open(path, "w", encoding="utf-8") as f:
        f.write(f"Causality graph summary: {feed_slug}\n")
        f.write(f"Nodes: {len(graph['nodes'])}  Edges: {len(graph['edges'])}\n")
        f.write("=" * 60 + "\n")
        f.write(text)
        f.write("\n")

    return path


def export_graphml(graph: dict, feed_slug: str, output_dir: str | Path = "output") -> Path:
    """Export graph as GraphML for visualization in Gephi/yEd."""
    try:
        import networkx as nx
    except ImportError:
        raise ImportError("networkx is required for GraphML export: pip install networkx")

    G = nx.DiGraph()

    # Add nodes
    for cid, node in graph["nodes"].items():
        G.add_node(
            cid,
            label=node.get("representative_title", cid)[:80],
            bucket=node["bucket_key"],
            size=node["size"],
            driver_score=graph["driver_scores"].get(cid, 0),
            momentum=node.get("momentum", 0),
            categories=", ".join(node.get("categories", [])[:5]),
        )

    # Add edges
    for edge in graph["edges"]:
        G.add_edge(
            edge["source"],
            edge["target"],
            weight=edge["weight"],
            cosine=edge["cosine"],
            jaccard=edge["jaccard"],
        )

    out_dir = Path(output_dir) / feed_slug
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "causality_graph.graphml"
    nx.write_graphml(G, str(path))
    return path


def print_summary(graph: dict, top_n: int = 5) -> None:
    """Print causal summary to stdout."""
    print(f"Nodes: {len(graph['nodes'])}  Edges: {len(graph['edges'])}")
    print(causal_summary(graph, top_n=top_n))


if __name__ == "__main__":
    import sys
    from pathlib import Path
    from preprocess import load_feed, load_feeds
    from embeddings import compute_embeddings
    from clustering import cluster_all_buckets
    from events import summarize_all_clusters
    from causality import build_causal_graph, enrich_graph_with_events

    path = sys.argv[1] if len(sys.argv) > 1 else "feeds/"
    export_gml = "--graphml" in sys.argv

    if Path(path).is_dir():
        feed_data = load_feeds(path)
    else:
        feed_data = load_feed(path)

    emb_data = compute_embeddings(feed_data)
    clustered = cluster_all_buckets(feed_data, emb_data)
    summarized = summarize_all_clusters(clustered, feed_data, emb_data)
    graph = build_causal_graph(clustered)
    enrich_graph_with_events(graph, summarized)

    slug = feed_data["feed_slug"]
    json_path = save_graph(graph, slug)
    txt_path = save_summary(graph, slug)
    print_summary(graph, top_n=3)
    print(f"\nSaved: {json_path}")
    print(f"Saved: {txt_path}")

    if export_gml:
        gml_path = export_graphml(graph, slug)
        print(f"Saved: {gml_path}")
