"""
visualization.py - Plotting routines for cluster analysis.

Generates publication-quality figures:
  1. PCA projection of frames coloured by cluster
  2. Dendrogram (agglomerative only)
  3. Cluster population bar chart
  4. Timeline of cluster membership along the trajectory
  5. Silhouette plot per cluster
  6. Intra-cluster RMSD comparison
"""

import logging
from pathlib import Path
from typing import Optional

import numpy as np
import matplotlib

matplotlib.use("Agg")  # non-interactive backend for headless servers
import matplotlib.pyplot as plt
import matplotlib.cm as cm
from scipy.cluster.hierarchy import dendrogram
from sklearn.decomposition import PCA
from sklearn.metrics import silhouette_samples

from .clustering import ClusterResult

logger = logging.getLogger(__name__)

# Consistent colour palette
_CMAP = "tab20"


def _get_colours(n: int) -> np.ndarray:
    cmap = cm.get_cmap(_CMAP, max(n, 2))
    return np.array([cmap(i) for i in range(n)])


def _savefig(fig, path: Path) -> None:
    fig.savefig(str(path), dpi=200, bbox_inches="tight")
    plt.close(fig)
    logger.info("Saved %s", path)


# -------------------------------------------------------------------
# 1. PCA projection
# -------------------------------------------------------------------

def plot_pca(
    coords: np.ndarray,
    result: ClusterResult,
    output_dir: str,
    n_components: int = 2,
) -> None:
    """Project aligned coordinates onto the first 2 PCs and colour by cluster."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    flat = coords.reshape(coords.shape[0], -1)
    pca = PCA(n_components=n_components)
    proj = pca.fit_transform(flat)

    fig, ax = plt.subplots(figsize=(10, 8))
    colours = _get_colours(result.n_clusters)

    for cid in range(result.n_clusters):
        mask = result.labels == cid
        ax.scatter(
            proj[mask, 0], proj[mask, 1],
            s=6, alpha=0.5, color=colours[cid],
            label=f"Cluster {cid} (n={mask.sum()})",
        )

    # Noise points (DBSCAN)
    noise = result.labels == -1
    if noise.any():
        ax.scatter(proj[noise, 0], proj[noise, 1],
                   s=4, alpha=0.3, color="grey", label=f"Noise (n={noise.sum()})")

    # Mark medoids
    for cid, mi in enumerate(result.medoid_indices):
        ax.scatter(
            proj[mi, 0], proj[mi, 1],
            s=120, marker="*", edgecolors="black", linewidths=0.8,
            color=colours[cid], zorder=5,
        )

    var = pca.explained_variance_ratio_
    ax.set_xlabel(f"PC1 ({var[0]:.1%} variance)")
    ax.set_ylabel(f"PC2 ({var[1]:.1%} variance)")
    ax.set_title("PCA projection of MD frames coloured by cluster")
    ax.legend(fontsize=7, loc="best", ncol=2, markerscale=2)
    _savefig(fig, out / "plot_pca.png")


# -------------------------------------------------------------------
# 1b. MDS projection (distance-matrix substitute for PCA)
# -------------------------------------------------------------------

def plot_mds(
    dist_matrix: np.ndarray,
    result: ClusterResult,
    output_dir: str,
) -> None:
    """Project frames via metric MDS on the precomputed RMSD matrix.

    Used as a substitute for the PCA plot when coordinates are not available
    (``--load-matrix`` mode).  The output is saved as ``plot_pca.png`` so the
    GUI and all downstream references stay consistent.
    """
    from sklearn.manifold import MDS

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    try:
        mds = MDS(n_components=2, dissimilarity="precomputed",
                  random_state=42, n_init=1, max_iter=300, n_jobs=1)
        proj = mds.fit_transform(dist_matrix)
    except Exception as e:
        logger.warning("MDS projection failed — skipping plot_pca.png: %s", e)
        return

    fig, ax = plt.subplots(figsize=(10, 8))
    colours = _get_colours(result.n_clusters)

    for cid in range(result.n_clusters):
        mask = result.labels == cid
        ax.scatter(
            proj[mask, 0], proj[mask, 1],
            s=6, alpha=0.5, color=colours[cid],
            label=f"Cluster {cid} (n={mask.sum()})",
        )

    noise = result.labels == -1
    if noise.any():
        ax.scatter(proj[noise, 0], proj[noise, 1],
                   s=4, alpha=0.3, color="grey", label=f"Noise (n={noise.sum()})")

    for cid, mi in enumerate(result.medoid_indices):
        ax.scatter(
            proj[mi, 0], proj[mi, 1],
            s=120, marker="*", edgecolors="black", linewidths=0.8,
            color=colours[cid], zorder=5,
        )

    ax.set_xlabel("MDS dimension 1 (Å)")
    ax.set_ylabel("MDS dimension 2 (Å)")
    ax.set_title("MDS projection of MD frames coloured by cluster\n"
                 "(metric MDS on precomputed RMSD matrix)")
    ax.legend(fontsize=7, loc="best", ncol=2, markerscale=2)
    _savefig(fig, out / "plot_pca.png")


# -------------------------------------------------------------------
# 2. Dendrogram
# -------------------------------------------------------------------

def render_dendrogram(
    Z: np.ndarray,
    output_path: str,
    n_frames: int,
    max_leaf_labels: int = 100,
    cut_n_clusters: Optional[int] = None,
    dpi: int = 200,
) -> None:
    """Render a dendrogram from a raw linkage matrix to *output_path*.

    Parameters
    ----------
    Z : np.ndarray
        Scipy linkage matrix.
    output_path : str
        Destination PNG file (parent directory must exist).
    n_frames : int
        Number of data points (used for leaf truncation logic).
    max_leaf_labels : int
        Truncate leaf display above this count.
    cut_n_clusters : int or None
        If provided, draw a dashed red cut line and colourise the
        dendrogram at the corresponding merge distance.
    dpi : int
        Resolution for the saved PNG (default 200; use 100 for fast previews).
    """
    truncate = n_frames > max_leaf_labels

    # Determine the cut height for colourising and the horizontal line
    cut_y: Optional[float] = None
    if cut_n_clusters is not None and 2 <= cut_n_clusters <= len(Z):
        # The merge that takes us from cut_n_clusters+1 → cut_n_clusters
        # clusters is at row (len(Z) - cut_n_clusters) of the linkage matrix.
        cut_y = float(Z[len(Z) - cut_n_clusters, 2])

    fig, ax = plt.subplots(figsize=(14, 5))
    dend_kwargs: dict = dict(
        ax=ax,
        truncate_mode="lastp" if truncate else None,
        p=max_leaf_labels if truncate else n_frames,
        leaf_rotation=90,
        leaf_font_size=6,
        above_threshold_color="grey",
    )
    if cut_y is not None:
        # Colour branches below the cut; trunk stays grey.
        dend_kwargs["color_threshold"] = cut_y
    # When cut_y is None, omit color_threshold so scipy uses its built-in
    # default (0.7 × max merge distance), ensuring the plot is always coloured.
    dendrogram(Z, **dend_kwargs)
    ax.set_title("Hierarchical clustering dendrogram")
    ax.set_xlabel("Frame (or cluster size)")
    ax.set_ylabel("RMSD (Å)")

    if cut_y is not None:
        ax.axhline(
            y=cut_y, color="red", linestyle="--", linewidth=1.5,
            label=f"Cut: {cut_n_clusters} clusters  (RMSD ≈ {cut_y:.3f} Å)",
        )
        ax.legend(loc="upper right", fontsize=9)

    fig.savefig(str(output_path), dpi=dpi, bbox_inches="tight")
    plt.close(fig)
    logger.info("Saved %s", output_path)


def plot_dendrogram(
    result: ClusterResult,
    output_dir: str,
    max_leaf_labels: int = 100,
    cut_n_clusters: Optional[int] = None,
) -> None:
    """Plot a dendrogram from the agglomerative linkage matrix."""
    if result.linkage_matrix is None:
        logger.warning("No linkage matrix — skipping dendrogram.")
        return

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    render_dendrogram(
        result.linkage_matrix,
        str(out / "plot_dendrogram.png"),
        len(result.labels),
        max_leaf_labels=max_leaf_labels,
        cut_n_clusters=cut_n_clusters,
    )


# -------------------------------------------------------------------
# 3. Cluster population bar chart
# -------------------------------------------------------------------

def plot_populations(result: ClusterResult, output_dir: str) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    cids = sorted(cid for cid in result.cluster_sizes if cid >= 0)
    sizes = [result.cluster_sizes[c] for c in cids]
    colours = _get_colours(len(cids))

    fig, ax = plt.subplots(figsize=(max(6, len(cids) * 0.5), 5))
    bars = ax.bar(range(len(cids)), sizes, color=colours)
    ax.set_xticks(range(len(cids)))
    ax.set_xticklabels([str(c) for c in cids], fontsize=8)
    ax.set_xlabel("Cluster ID")
    ax.set_ylabel("Number of frames")
    ax.set_title("Cluster populations")

    # Annotate bars
    for bar, s in zip(bars, sizes):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.5,
                str(s), ha="center", va="bottom", fontsize=7)

    _savefig(fig, out / "plot_populations.png")


# -------------------------------------------------------------------
# 4. Timeline
# -------------------------------------------------------------------

def plot_timeline(
    result: ClusterResult,
    frame_indices: np.ndarray,
    output_dir: str,
    time_per_frame_ns: Optional[float] = None,
) -> None:
    """Scatter-plot: time (or frame) vs. cluster assignment."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    x = frame_indices * time_per_frame_ns if time_per_frame_ns else frame_indices
    xlabel = "Time (ns)" if time_per_frame_ns else "Frame index"

    colours = _get_colours(result.n_clusters)
    colour_arr = np.array([
        colours[l] if l >= 0 else [0.7, 0.7, 0.7, 0.5]
        for l in result.labels
    ])

    fig, ax = plt.subplots(figsize=(14, 4))
    ax.scatter(x, result.labels, c=colour_arr, s=3, alpha=0.6)
    ax.set_xlabel(xlabel)
    ax.set_ylabel("Cluster ID")
    ax.set_title("Cluster membership over simulation time")
    ax.set_yticks(range(result.n_clusters))
    _savefig(fig, out / "plot_timeline.png")


# -------------------------------------------------------------------
# 5. Silhouette analysis
# -------------------------------------------------------------------

def plot_silhouette(
    dist_matrix: np.ndarray,
    result: ClusterResult,
    output_dir: str,
) -> None:
    """Per-cluster silhouette widths."""
    if result.n_clusters < 2:
        logger.warning("Need ≥2 clusters for silhouette plot — skipping.")
        return

    # Exclude noise
    mask = result.labels >= 0
    if mask.sum() < 2:
        return

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    sub_dist = dist_matrix[np.ix_(mask, mask)]
    sub_labels = result.labels[mask]
    sample_sil = silhouette_samples(sub_dist, sub_labels, metric="precomputed")

    fig, ax = plt.subplots(figsize=(8, 6))
    colours = _get_colours(result.n_clusters)
    y_lower = 0

    for cid in range(result.n_clusters):
        csil = np.sort(sample_sil[sub_labels == cid])
        size = csil.shape[0]
        y_upper = y_lower + size
        ax.fill_betweenx(
            np.arange(y_lower, y_upper), 0, csil,
            facecolor=colours[cid], alpha=0.7,
        )
        ax.text(-0.05, y_lower + 0.5 * size, str(cid), fontsize=8)
        y_lower = y_upper + 2

    ax.axvline(x=result.silhouette or 0, color="red", linestyle="--", lw=1)
    ax.set_xlabel("Silhouette coefficient")
    ax.set_ylabel("Frames (sorted within cluster)")
    ax.set_title("Silhouette analysis")
    _savefig(fig, out / "plot_silhouette.png")


# -------------------------------------------------------------------
# 6. Intra-cluster RMSD comparison
# -------------------------------------------------------------------

def plot_intra_rmsd(result: ClusterResult, output_dir: str) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    cids = sorted(cid for cid in result.intra_cluster_rmsd if cid >= 0)
    vals = [result.intra_cluster_rmsd[c] for c in cids]
    colours = _get_colours(len(cids))

    fig, ax = plt.subplots(figsize=(max(6, len(cids) * 0.5), 5))
    ax.bar(range(len(cids)), vals, color=colours)
    ax.set_xticks(range(len(cids)))
    ax.set_xticklabels([str(c) for c in cids], fontsize=8)
    ax.set_xlabel("Cluster ID")
    ax.set_ylabel("Mean intra-cluster RMSD (Å)")
    ax.set_title("Structural variation within each cluster")
    _savefig(fig, out / "plot_intra_rmsd.png")


# -------------------------------------------------------------------
# Master function
# -------------------------------------------------------------------

def generate_all_plots(
    coords: np.ndarray,
    dist_matrix: np.ndarray,
    result: ClusterResult,
    frame_indices: np.ndarray,
    output_dir: str,
    time_per_frame_ns: Optional[float] = None,
) -> None:
    """Generate every available plot."""
    logger.info("Generating visualisations in %s …", output_dir)
    plot_pca(coords, result, output_dir)
    plot_dendrogram(result, output_dir, cut_n_clusters=result.n_clusters)
    plot_populations(result, output_dir)
    plot_timeline(result, frame_indices, output_dir, time_per_frame_ns)
    plot_silhouette(dist_matrix, result, output_dir)
    plot_intra_rmsd(result, output_dir)
