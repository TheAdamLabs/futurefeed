"""
pipeline.py -- CLI entry point. Wires all pipeline stages together.

Usage:
    python pipeline.py feeds/                        # combined mode (all feeds)
    python pipeline.py feeds/aws_news.csv            # single feed
    python pipeline.py feeds/ --bucket week          # force weekly buckets
    python pipeline.py feeds/ --predict              # include prediction + evaluation
    python pipeline.py feeds/ --graphml              # also export GraphML
    python pipeline.py feeds/ --top 5               # show top N drivers per bucket

All outputs written to output/<feed_slug>/.
"""

import argparse
import sys
import time
from pathlib import Path

# Ensure src/ is importable when run from project root
sys.path.insert(0, str(Path(__file__).parent))

from config import Config
from preprocess import load_feed, load_feeds, bucket_summary
from embeddings import compute_embeddings
from clustering import cluster_all_buckets
from events import summarize_all_clusters
from causality import build_causal_graph, enrich_graph_with_events
from graph_output import save_graph, save_summary, save_centroids, export_graphml, print_summary
from predict import predict_from_current, evaluate, prediction_summary, evaluation_summary


def run(
    path: str,
    cfg: Config | None = None,
    bucket_size: str | None = None,
    predict: bool = False,
    graphml: bool = False,
    top_n: int = 5,
    output_dir: str = "output",
    emb_cache_dir: str | None = None,
    quiet: bool = False,
) -> tuple[dict, dict]:
    """
    Run the full pipeline on a single feed CSV or a directory of CSVs.

    Args:
        cfg:           Hyperparameter config (defaults to Config.default()).
        emb_cache_dir: Where to cache/load embeddings (defaults to output_dir).
                       Pass the base output dir here when running parallel trials
                       so all workers share the same embedding cache.

    Returns:
        (graph, clustered_buckets)
    """
    cfg = cfg or Config.default()
    emb_cache_dir = emb_cache_dir or output_dir
    p = Path(path)
    t0 = time.time()

    # ----- Step 1: Preprocess -----
    if not quiet:
        print(f"[1/6] Loading feed(s) from {path}...")
    if p.is_dir():
        feed_data = load_feeds(p, bucket_size=bucket_size)
    else:
        feed_data = load_feed(p, bucket_size=bucket_size)

    feed_slug = feed_data["feed_slug"]
    if not quiet:
        print(
            f"      {feed_data['total_posts']} unique posts  "
            f"| {len(feed_data['buckets'])} {feed_data['bucket_size']} buckets"
        )

    # ----- Step 2: Embeddings (cached; independent of cfg) -----
    if not quiet:
        print(f"[2/6] Computing embeddings (cached in {emb_cache_dir}/{feed_slug}/)...")
    emb_data = compute_embeddings(feed_data, output_dir=emb_cache_dir)

    # ----- Step 3: Cluster -----
    if not quiet:
        print("[3/6] Clustering posts into topic threads per bucket...")
    clustered = cluster_all_buckets(feed_data, emb_data, cfg)
    n_clusters = sum(len(cs) for cs in clustered.values())
    if not quiet:
        print(f"      {n_clusters} clusters across {len(clustered)} buckets")

    # ----- Step 4: Event summaries -----
    if not quiet:
        print("[4/6] Extracting event summaries (TF-IDF keywords + categories)...")
    summarized = summarize_all_clusters(clustered, feed_data, emb_data, cfg)

    # ----- Step 5: Causality graph -----
    if not quiet:
        print("[5/6] Building causality graph...")
    graph = build_causal_graph(clustered, cfg)
    enrich_graph_with_events(graph, summarized)
    if not quiet:
        print(f"      {len(graph['nodes'])} nodes  |  {len(graph['edges'])} edges")

    # ----- Step 6: Output -----
    if not quiet:
        print("[6/6] Saving outputs...")
    json_path = save_graph(graph, feed_slug, output_dir=output_dir)
    txt_path = save_summary(graph, feed_slug, output_dir=output_dir)
    save_centroids(clustered, feed_slug, output_dir=output_dir)
    if not quiet:
        print(f"      Saved: {json_path}")
        print(f"      Saved: {txt_path}")

    if graphml:
        gml_path = export_graphml(graph, feed_slug, output_dir=output_dir)
        if not quiet:
            print(f"      Saved: {gml_path}")

    elapsed = time.time() - t0
    if not quiet:
        print(f"\nDone in {elapsed:.1f}s")
        print()
        print_summary(graph, top_n=top_n)

    # ----- Optional: Predictions -----
    if predict:
        if not quiet:
            print()
        preds = predict_from_current(graph, clustered, cfg)
        last_bucket = graph["bucket_order"][-1]
        print(prediction_summary(preds, f"after {last_bucket}"))

        eval_results = evaluate(graph, clustered, cfg)
        print(evaluation_summary(eval_results))

    return graph, clustered


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Arbitrary RSS Feed Predictor -- build a causality graph from feed CSVs."
    )
    parser.add_argument(
        "path",
        help="Path to a single feed CSV or a directory of feed CSVs.",
    )
    parser.add_argument(
        "--bucket",
        choices=["day", "week"],
        default=None,
        help="Time bucket size (default: auto-detect based on feed span).",
    )
    parser.add_argument(
        "--predict",
        action="store_true",
        help="Run next-bucket prediction and evaluation.",
    )
    parser.add_argument(
        "--graphml",
        action="store_true",
        help="Also export causality graph as GraphML (for Gephi/yEd).",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=5,
        metavar="N",
        help="Show top N driver clusters per bucket in the summary (default: 5).",
    )
    parser.add_argument(
        "--output",
        default="output",
        metavar="DIR",
        help="Output directory (default: output/).",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress progress messages.",
    )

    args = parser.parse_args()

    run(
        path=args.path,
        cfg=Config.default(),
        bucket_size=args.bucket,
        predict=args.predict,
        graphml=args.graphml,
        top_n=args.top,
        output_dir=args.output,
        quiet=args.quiet,
    )


if __name__ == "__main__":
    main()
