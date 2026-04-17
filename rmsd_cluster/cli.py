"""
cli.py - Command-line interface for RMSD_Cluster.

Orchestrates the full pipeline:
  1.  Load PSF / DCD trajectory (MDAnalysis)
  2.  Align frames & extract coordinates
  3.  Compute pairwise RMSD matrix (parallel)
  4.  Cluster conformations
  5.  Export centroid PDBs, CSV, summary
  6.  Generate visualisation plots
"""

import argparse
import logging
import sys
import time
from pathlib import Path

import numpy as np

from . import __version__
from .trajectory import load_universe, extract_aligned_coordinates, get_topology_info
from .distance import compute_rmsd_matrix, load_cached_matrix
from .clustering import (
    run_clustering, METHODS,
    compute_agglomerative_linkage, cut_agglomerative_tree,
    detect_k_from_dendrogram,
)
from .export import export_centroids, export_assignments, export_summary
from .visualization import generate_all_plots

logger = logging.getLogger("rmsd_cluster")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="rmsd_cluster",
        description=(
            "RMSD_Cluster — Parallel clustering of MD trajectory frames by "
            "structural similarity (RMSD) for cryptic-pocket discovery."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples
--------
  # Basic run with 10 clusters on 72 CPUs
  python -m rmsd_cluster --psf system.psf --dcd traj.dcd \\
      --n-clusters 10 --n-cpus 72

  # Multiple DCD files, DBSCAN clustering
  python -m rmsd_cluster --psf system.psf \\
      --dcd prod1.dcd prod2.dcd prod3.dcd \\
      --method dbscan --eps 1.5 --min-samples 20 --n-cpus 72

  # K-Medoids, backbone atoms, save distance matrix for re-use
  python -m rmsd_cluster --psf system.psf --dcd traj.dcd \\
      --method kmedoids --n-clusters 15 \\
      --atom-selection "backbone" --save-matrix --n-cpus 72

  # Re-cluster from a cached distance matrix (skip trajectory loading)
  python -m rmsd_cluster --load-matrix cluster_results/rmsd_matrix.npy \\
      --method agglomerative --n-clusters 20
        """,
    )

    # -- Input -----------------------------------------------------------
    inp = p.add_argument_group("Input files")
    inp.add_argument(
        "--psf", type=str, default=None,
        help="Path to the NAMD PSF topology file.",
    )
    inp.add_argument(
        "--dcd", nargs="+", type=str, default=None,
        help="One or more DCD trajectory files (concatenated in order).",
    )
    inp.add_argument(
        "--load-matrix", type=str, default=None,
        help="Load a previously cached RMSD distance matrix (.npy) and "
             "skip trajectory loading & RMSD computation.",
    )

    # -- Alignment / selection -------------------------------------------
    sel = p.add_argument_group("Atom selection & alignment")
    sel.add_argument(
        "--atom-selection", type=str, default="name CA",
        help="MDAnalysis selection string for alignment & RMSD "
             '(default: "name CA").  Use "backbone" for N-CA-C-O, '
             'or "protein and not name H*" for all heavy atoms.',
    )
    sel.add_argument(
        "--stride", type=int, default=1,
        help="Take every Nth frame (default 1 = all frames).",
    )
    sel.add_argument(
        "--ref-frame", type=int, default=0,
        help="Frame index used as the alignment reference (default 0).",
    )

    # -- Clustering ------------------------------------------------------
    clust = p.add_argument_group("Clustering parameters")
    clust.add_argument(
        "--method", type=str, default="agglomerative",
        choices=list(METHODS.keys()),
        help="Clustering algorithm (default: agglomerative).",
    )
    clust.add_argument(
        "--n-clusters", type=int, default=20,
        help="Number of clusters (agglomerative / kmedoids; default 20).",
    )
    clust.add_argument(
        "--auto-k", action="store_true",
        help="(Agglomerative only) Auto-detect the number of clusters from "
             "the largest gap in the dendrogram merge-distance sequence.",
    )
    clust.add_argument(
        "--linkage", type=str, default="average",
        choices=["average", "complete", "single", "weighted"],
        help="Linkage method for agglomerative (default: average).",
    )
    clust.add_argument(
        "--eps", type=float, default=None,
        help="DBSCAN neighbourhood radius in Å. If not set, auto-estimated "
             "from the k-nearest-neighbour distance curve.",
    )
    clust.add_argument(
        "--min-samples", type=int, default=10,
        help="DBSCAN minimum core-point neighbours (default 10).",
    )
    clust.add_argument(
        "--kmedoids-restarts", type=int, default=5,
        help="K-Medoids independent restarts (default 5).",
    )

    # -- Parallel --------------------------------------------------------
    par = p.add_argument_group("Parallelisation")
    par.add_argument(
        "--n-cpus", type=int, default=-1,
        help="Number of CPUs for distance computation (-1 = all; default -1).",
    )
    par.add_argument(
        "--chunk-size", type=int, default=None,
        help="Row-chunk size for distance matrix computation to limit "
             "peak memory.  Leave unset for automatic.",
    )

    # -- Output ----------------------------------------------------------
    out = p.add_argument_group("Output")
    out.add_argument(
        "--output-dir", type=str, default="cluster_results",
        help="Directory for all outputs (default: cluster_results/).",
    )
    out.add_argument(
        "--write-selection", type=str, default=None,
        help='Atoms to write in centroid PDBs. Default: auto-detect '
             '(protein + ligands, no water or ions). Pass "all" to include everything.',
    )
    out.add_argument(
        "--save-matrix", action="store_true",
        help="Cache the RMSD distance matrix as a .npy file for re-use.",
    )
    out.add_argument(
        "--no-plots", action="store_true",
        help="Skip plot generation.",
    )
    out.add_argument(
        "--time-per-frame", type=float, default=None,
        help="Simulation time per frame in nanoseconds (for axis labelling).",
    )

    # -- Misc ------------------------------------------------------------
    p.add_argument(
        "-v", "--verbose", action="store_true",
        help="Enable DEBUG-level logging.",
    )
    p.add_argument(
        "--version", action="version", version=f"RMSD_Cluster {__version__}",
    )

    return p


def main(argv=None, *, on_progress=None, on_dendrogram_ready=None, on_plots_ready=None) -> None:
    """Run the RMSD_Cluster pipeline.

    Parameters
    ----------
    argv : list[str] or None
        Command-line arguments (defaults to sys.argv[1:]).
    on_progress : callable(step: str, fraction: float) or None
        Called at each pipeline stage with a human-readable step name and
        a progress fraction in [0, 1].  No-op when None.
    on_dendrogram_ready : callable(Z: np.ndarray, auto_k: int) -> int or None
        Called (blocking) after the linkage matrix is computed for
        agglomerative clustering.  Should return the user-chosen number
        of clusters.  When None the CLI ``--n-clusters`` / ``--auto-k``
        values are used as usual.
    on_plots_ready : callable(output_dir: Path) or None
        Called (blocking) after plots are generated but *before* PDB/CSV
        export begins.  Intended for GUI review: show the plots and wait
        for user confirmation before writing large output files.
    """
    def _progress(step: str, fraction: float):
        logger.info(step)
        if on_progress is not None:
            on_progress(step, fraction)

    parser = build_parser()
    args = parser.parse_args(argv)

    # -- Logging ---------------------------------------------------------
    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    t0 = time.perf_counter()

    # -- Validate inputs -------------------------------------------------
    if args.load_matrix is None and (args.psf is None or args.dcd is None):
        parser.error("Provide --psf and --dcd, or --load-matrix.")

    outdir = Path(args.output_dir)
    outdir.mkdir(parents=True, exist_ok=True)

    coords = None
    frame_indices = None
    universe = None

    # ================================================================
    # STEP 1 & 2:  Load & align trajectory
    # ================================================================
    if args.load_matrix:
        _progress("Loading cached distance matrix …", 0.10)
        dist_matrix = load_cached_matrix(args.load_matrix)
        logger.info("Matrix shape: %s", dist_matrix.shape)
        _progress("Distance matrix loaded", 0.50)
    else:
        _progress("Loading trajectory …", 0.05)
        universe = load_universe(args.psf, args.dcd)
        info = get_topology_info(universe)
        logger.info("System: %s", info)

        _progress("Extracting & aligning coordinates …", 0.15)

        # Throttled per-frame callback: updates GUI progress bar every ~2%
        # without flooding the log (calls on_progress directly, not _progress).
        _align_last = [0]

        def _align_progress(current, total):
            step = max(1, total // 50)
            if current - _align_last[0] >= step or current == total:
                _align_last[0] = current
                frac = 0.15 + 0.15 * (current / total)
                if on_progress is not None:
                    on_progress(f"Aligning frame {current}/{total} …", frac)

        coords, frame_indices = extract_aligned_coordinates(
            universe,
            atom_selection=args.atom_selection,
            stride=args.stride,
            ref_frame=args.ref_frame,
            on_frame_progress=_align_progress,
        )

        # ============================================================
        # STEP 3:  Parallel RMSD distance matrix
        # ============================================================
        _progress("Computing RMSD distance matrix …", 0.30)
        cache = str(outdir / "rmsd_matrix.npy") if args.save_matrix else None
        dist_matrix = compute_rmsd_matrix(
            coords,
            n_jobs=args.n_cpus,
            chunk_size=args.chunk_size,
            cache_path=cache,
        )
        _progress("RMSD matrix ready", 0.50)

    # ================================================================
    # STEP 4:  Clustering
    # ================================================================
    Z = None   # linkage matrix — only set for agglomerative GUI path
    if args.method == "agglomerative" and on_dendrogram_ready is not None:
        # --- GUI interactive path: compute linkage, pause for review ---
        _progress("Computing linkage matrix …", 0.55)
        Z = compute_agglomerative_linkage(dist_matrix, args.linkage)
        auto_k = detect_k_from_dendrogram(Z, dist_matrix.shape[0])

        _progress("Awaiting dendrogram review …", 0.60)
        n_clusters = on_dendrogram_ready(Z, auto_k)   # blocks until user confirms

        _progress("Clustering …", 0.70)
        result = cut_agglomerative_tree(dist_matrix, Z, n_clusters, args.linkage)

    else:
        # --- Standard CLI path (also used for dbscan / kmedoids) ------
        _progress("Clustering …", 0.70)
        cluster_kwargs = {}
        if args.method == "agglomerative":
            cluster_kwargs = dict(
                n_clusters=args.n_clusters,
                linkage_method=args.linkage,
                auto_k=args.auto_k,
            )
        elif args.method == "dbscan":
            cluster_kwargs = dict(
                eps=args.eps,
                min_samples=args.min_samples,
                n_jobs=args.n_cpus,
            )
        elif args.method == "kmedoids":
            cluster_kwargs = dict(
                n_clusters=args.n_clusters,
                n_init=args.kmedoids_restarts,
            )
        result = run_clustering(dist_matrix, method=args.method, **cluster_kwargs)

    logger.info("\n%s", result.summary())

    if frame_indices is None:
        frame_indices = np.arange(dist_matrix.shape[0])

    # ================================================================
    # STEP 5:  Plots + optional GUI review loop
    #   The GUI can request a re-cluster (new k) and regenerated plots
    #   any number of times before the user clicks "Continue to export".
    #   Old plot_*.png files are deleted before each generation so PIL
    #   can never open a stale file (pairs with io.BytesIO in _display_plot).
    # ================================================================

    def _generate_plots(res) -> None:
        if args.no_plots:
            return
        _progress("Generating plots …", 0.82)
        # Delete existing plots so they cannot be read as stale data.
        for old in outdir.glob("plot_*.png"):
            try:
                old.unlink()
            except OSError:
                pass  # locked briefly; matplotlib will overwrite anyway

        if coords is not None:
            generate_all_plots(
                coords, dist_matrix, res, frame_indices,
                output_dir=args.output_dir,
                time_per_frame_ns=args.time_per_frame,
            )
        else:
            from .visualization import (
                plot_mds, plot_dendrogram, plot_populations, plot_timeline,
                plot_silhouette, plot_intra_rmsd,
            )
            plot_mds(dist_matrix, res, args.output_dir)
            plot_dendrogram(res, args.output_dir, cut_n_clusters=res.n_clusters)
            plot_populations(res, args.output_dir)
            plot_timeline(res, frame_indices, args.output_dir, args.time_per_frame)
            plot_silhouette(dist_matrix, res, args.output_dir)
            plot_intra_rmsd(res, args.output_dir)

    _generate_plots(result)

    while on_plots_ready is not None:
        # Blocks until user clicks "Regenerate" or "Continue to export"
        decision = on_plots_ready(outdir, result)
        if decision is None or decision.get("action") == "export":
            break

        # User requested re-clustering with a new k
        new_k = decision["n_clusters"]
        _progress(f"Re-clustering ({new_k} clusters) …", 0.75)
        if Z is not None:
            # Fast path — reuse the existing linkage matrix
            result = cut_agglomerative_tree(dist_matrix, Z, new_k, args.linkage)
        elif args.method == "kmedoids":
            result = run_clustering(
                dist_matrix, method="kmedoids",
                n_clusters=new_k, n_init=args.kmedoids_restarts,
            )
        else:
            # Agglomerative without cached Z (CLI mode) or unsupported method
            result = run_clustering(
                dist_matrix, method=args.method,
                n_clusters=new_k, linkage_method=args.linkage,
            )
        logger.info("Re-clustered:\n%s", result.summary())
        _generate_plots(result)

    # ================================================================
    # STEP 6:  Export
    # ================================================================
    _progress("Exporting results …", 0.92)

    export_summary(result, output_dir=args.output_dir)
    export_assignments(
        result, frame_indices,
        output_dir=args.output_dir,
        time_per_frame_ns=args.time_per_frame,
    )

    if universe is not None:
        export_centroids(
            universe, result, frame_indices,
            atom_selection=args.write_selection,
            output_dir=args.output_dir,
            ref_frame=args.ref_frame,
            align_selection=args.atom_selection,
        )
    else:
        logger.warning(
            "Trajectory not loaded (--load-matrix mode) — "
            "centroid PDB export skipped. Re-run with --psf/--dcd to export PDBs."
        )

    elapsed = time.perf_counter() - t0
    logger.info("Done in %.1f s.  Results in %s/", elapsed, outdir)
    _progress("Done", 1.00)


if __name__ == "__main__":
    main()
