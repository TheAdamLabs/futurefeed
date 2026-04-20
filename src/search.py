"""
search.py -- Parallel hyperparameter search over the prediction pipeline.

Usage:
    python search.py feeds/              # run built-in example grid
    python search.py feeds/ --workers 8  # more parallelism

The search:
  1. Pre-computes embeddings once (the slow step, shared across all trials).
  2. Fans out one trial per Config via ProcessPoolExecutor (each worker is an
     isolated process — no shared state, no module-global conflicts).
  3. Prints a ranked results table sorted by overall hit rate.

Defining a grid:
    Pass a dict[str, list] to search() where keys are Config field names and
    values are lists of candidate values.  All combinations are tried.

    Example:
        search(path, {
            "lag_decay":        [0.75, 0.88, 0.95],
            "distance_threshold": [0.25, 0.30, 0.35],
            "max_lag":          [4, 6],
        })
    → 3 × 3 × 2 = 18 trials

All trial outputs are written under output/search/<run_id>/.
Embeddings are cached once under output/<feed_slug>/ and reused by every trial.
"""

from __future__ import annotations

import itertools
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

# Ensure src/ is importable when invoked from the project root
sys.path.insert(0, str(Path(__file__).parent))

from config import Config


# ---------------------------------------------------------------------------
# Grid generation
# ---------------------------------------------------------------------------

def make_grid(param_grid: dict[str, list]) -> list[Config]:
    """
    Expand a dict of {param: [values]} into the full Cartesian product of Configs.

    Unknown keys are silently ignored.  All other fields keep their defaults.
    """
    if not param_grid:
        return [Config.default()]
    keys = list(param_grid.keys())
    combos = list(itertools.product(*[param_grid[k] for k in keys]))
    return [Config.from_dict(dict(zip(keys, combo))) for combo in combos]


# ---------------------------------------------------------------------------
# Worker (must be a top-level function for ProcessPoolExecutor pickling)
# ---------------------------------------------------------------------------

def _trial_worker(args: tuple) -> dict:
    """
    Run one pipeline trial and return a result dict.
    Executed in a child process; imports happen fresh per worker.
    """
    data_path, cfg_dict, output_dir, emb_cache_dir = args
    # Re-import here (child process has a clean module namespace)
    from config import Config
    from pipeline import run
    from predict import evaluate

    cfg = Config.from_dict(cfg_dict)
    run_id = cfg.run_id()
    trial_dir = str(Path(output_dir) / run_id)

    try:
        graph, clustered = run(
            path=data_path,
            cfg=cfg,
            output_dir=trial_dir,
            emb_cache_dir=emb_cache_dir,
            quiet=True,
        )
        eval_results = evaluate(graph, clustered, cfg)
        return {
            "run_id": run_id,
            "params": cfg_dict,
            "diff": cfg.diff(),
            "hit_rate": eval_results["overall_hit_rate"],
            "avg_sim": eval_results["overall_avg_sim"],
            "n_transitions": eval_results["n_transitions_evaluated"],
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "run_id": run_id,
            "params": cfg_dict,
            "diff": cfg.diff() if "cfg" in dir() else cfg_dict,
            "hit_rate": 0.0,
            "avg_sim": 0.0,
            "n_transitions": 0,
            "error": str(exc),
        }


# ---------------------------------------------------------------------------
# Search orchestrator
# ---------------------------------------------------------------------------

def search(
    data_path: str,
    param_grid: dict[str, list],
    *,
    max_workers: int = 4,
    output_dir: str = "output/search",
    emb_cache_dir: str = "output",
    save_results: bool = True,
) -> list[dict]:
    """
    Run the full hyperparameter grid in parallel and return ranked results.

    Args:
        data_path:    Path to feed CSV or directory of CSVs.
        param_grid:   {param_name: [candidate_values, ...]}.
        max_workers:  Number of parallel worker processes.
        output_dir:   Root dir for trial outputs (each trial gets a subdir).
        emb_cache_dir: Shared embedding cache dir (all trials read from here).
        save_results: If True, write results.json to output_dir.

    Returns:
        List of result dicts sorted by hit_rate descending.
    """
    configs = make_grid(param_grid)
    n = len(configs)
    print(f"Search: {n} trials  |  max_workers={max_workers}")
    print(f"Grid axes: {', '.join(f'{k}={v}' for k, v in param_grid.items())}")
    print()

    Path(output_dir).mkdir(parents=True, exist_ok=True)

    # Pre-warm embeddings in the parent process so workers always hit cache
    print("Pre-computing embeddings (shared cache)...")
    _prewarm_embeddings(data_path, emb_cache_dir)
    print()

    args_list = [
        (data_path, cfg.to_dict(), output_dir, emb_cache_dir)
        for cfg in configs
    ]

    results: list[dict] = []
    t0 = time.time()

    with ProcessPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(_trial_worker, args): args for args in args_list}
        done = 0
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            done += 1
            status = f"ERROR: {result['error']}" if result["error"] else f"hit={result['hit_rate']:.1%}  sim={result['avg_sim']:.4f}"
            diff_str = ", ".join(f"{k}={v}" for k, v in result["diff"].items()) or "default"
            print(f"  [{done:>3}/{n}] {result['run_id']}  {diff_str}  →  {status}")

    elapsed = time.time() - t0
    print(f"\nAll {n} trials completed in {elapsed:.1f}s")

    results.sort(key=lambda r: (-r["hit_rate"], -r["avg_sim"]))

    _print_results_table(results, param_grid)

    if save_results:
        out_path = Path(output_dir) / "results.json"
        with open(out_path, "w") as f:
            json.dump(results, f, indent=2)
        print(f"\nResults saved to {out_path}")

    return results


def _prewarm_embeddings(data_path: str, emb_cache_dir: str) -> None:
    """Load or compute embeddings in the parent process so the cache is warm."""
    from preprocess import load_feed, load_feeds
    from embeddings import compute_embeddings

    p = Path(data_path)
    feed_data = load_feeds(p) if p.is_dir() else load_feed(p)
    compute_embeddings(feed_data, output_dir=emb_cache_dir)


def _print_results_table(results: list[dict], param_grid: dict) -> None:
    keys = list(param_grid.keys())
    col_w = max(len(k) for k in keys) if keys else 8

    header_params = "  ".join(f"{k:<{col_w}}" for k in keys)
    print(f"\n{'rank':>4}  {'run_id':>8}  {'hit_rate':>9}  {'avg_sim':>8}  {'n':>4}  {header_params}")
    print("-" * (4 + 2 + 8 + 2 + 9 + 2 + 8 + 2 + 4 + 2 + (col_w + 2) * len(keys)))

    for rank, r in enumerate(results, start=1):
        if r["error"]:
            print(f"  {rank:>3}  {r['run_id']:>8}  {'ERROR':>9}  {'':>8}  {'':>4}  {r['error'][:40]}")
            continue
        param_vals = "  ".join(
            f"{str(r['params'].get(k, Config.default().to_dict().get(k, '?'))):<{col_w}}"
            for k in keys
        )
        print(
            f"  {rank:>3}  {r['run_id']:>8}"
            f"  {r['hit_rate']:>8.1%}"
            f"  {r['avg_sim']:>8.4f}"
            f"  {r['n_transitions']:>4}"
            f"  {param_vals}"
        )


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        description="Hyperparameter search for the FutureFeed prediction pipeline."
    )
    parser.add_argument("path", help="Feed CSV or directory of feed CSVs.")
    parser.add_argument(
        "--workers", type=int, default=4, metavar="N",
        help="Number of parallel worker processes (default: 4).",
    )
    parser.add_argument(
        "--output", default="output/search", metavar="DIR",
        help="Root output directory for trial results (default: output/search).",
    )
    parser.add_argument(
        "--emb-cache", default="output", metavar="DIR",
        help="Directory for shared embedding cache (default: output).",
    )
    args = parser.parse_args()

    # Example grid — edit or replace with your own
    param_grid = {
        "lag_decay":          [0.75, 0.88, 0.95],
        "max_lag":            [4, 6],
        "distance_threshold": [0.25, 0.30, 0.35],
    }

    search(
        data_path=args.path,
        param_grid=param_grid,
        max_workers=args.workers,
        output_dir=args.output,
        emb_cache_dir=args.emb_cache,
    )


if __name__ == "__main__":
    main()
