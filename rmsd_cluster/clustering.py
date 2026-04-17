"""
clustering.py - Clustering algorithms for MD conformations.

Supports three methods that all work with a precomputed RMSD distance
matrix:

  1. Agglomerative (hierarchical) - good for exploratory dendrograms
  2. DBSCAN - density-based, auto-determines n_clusters, finds outliers
  3. K-Medoids (PAM) - guarantees centroids are real frames

All methods return cluster labels and medoid (representative) frame
indices for each cluster.
"""

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import squareform
from sklearn.cluster import AgglomerativeClustering, DBSCAN
from sklearn.metrics import silhouette_score

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------

@dataclass
class ClusterResult:
    """Container for clustering output."""

    method: str
    labels: np.ndarray                 # (n_frames,) cluster ID per frame
    medoid_indices: np.ndarray         # (n_clusters,) frame index of each medoid
    n_clusters: int
    silhouette: Optional[float] = None
    linkage_matrix: Optional[np.ndarray] = None  # for agglomerative only
    cluster_sizes: Dict[int, int] = field(default_factory=dict)
    intra_cluster_rmsd: Dict[int, float] = field(default_factory=dict)

    def summary(self) -> str:
        lines = [
            f"Method            : {self.method}",
            f"Number of clusters: {self.n_clusters}",
            f"Silhouette score  : {self.silhouette:.4f}" if self.silhouette else "",
        ]
        lines.append("Cluster | Size | Medoid frame | Intra-RMSD (Å)")
        lines.append("--------|------|--------------|----------------")
        for cid in sorted(self.cluster_sizes):
            size = self.cluster_sizes[cid]
            med = self.medoid_indices[cid] if cid < len(self.medoid_indices) else "?"
            irmsd = self.intra_cluster_rmsd.get(cid, float("nan"))
            lines.append(f"  {cid:>5} | {size:>4} | {med:>12} | {irmsd:>14.3f}")
        return "\n".join(l for l in lines if l)


# ---------------------------------------------------------------------------
# Medoid selection (shared utility)
# ---------------------------------------------------------------------------

def _find_medoids(
    dist_matrix: np.ndarray,
    labels: np.ndarray,
) -> Tuple[np.ndarray, Dict[int, int], Dict[int, float]]:
    """
    For each cluster find the medoid (the point with the smallest sum
    of distances to all other members) and compute statistics.

    Returns
    -------
    medoid_indices : np.ndarray  (n_clusters,)
    cluster_sizes  : dict  {cluster_id: n_members}
    intra_rmsd     : dict  {cluster_id: mean intra-cluster RMSD}
    """
    unique_labels = np.unique(labels)
    # Ignore noise label (-1) for medoid selection
    cluster_ids = unique_labels[unique_labels >= 0]

    medoids = np.zeros(len(cluster_ids), dtype=int)
    sizes: Dict[int, int] = {}
    intra: Dict[int, float] = {}

    for idx, cid in enumerate(cluster_ids):
        mask = labels == cid
        members = np.where(mask)[0]
        sizes[cid] = len(members)

        sub = dist_matrix[np.ix_(members, members)]
        medoid_local = int(np.argmin(sub.sum(axis=1)))
        medoids[idx] = members[medoid_local]

        # Mean intra-cluster RMSD (upper triangle only to avoid double-count)
        if len(members) > 1:
            triu = sub[np.triu_indices_from(sub, k=1)]
            intra[cid] = float(triu.mean())
        else:
            intra[cid] = 0.0

    # Include noise points in sizes if present
    if -1 in unique_labels:
        sizes[-1] = int((labels == -1).sum())

    return medoids, sizes, intra


# ---------------------------------------------------------------------------
# Agglomerative clustering
# ---------------------------------------------------------------------------

def detect_k_from_dendrogram(
    Z: np.ndarray,
    n_points: int,
    target_k: int = 20,
    tolerance: int = 5,
) -> int:
    """
    Suggest the number of clusters from a linkage matrix.

    Primary strategy: return *target_k* (default 20) when the dataset is
    large enough to support that many clusters, giving a sensible starting
    point for the dendrogram review panel.

    Fallback (small datasets): largest-gap heuristic — the merge step where
    the dendrogram distance jumps most sharply.

    The result is always clamped to [2, min(100, n//5)].

    Parameters
    ----------
    target_k  : Preferred number of clusters (default 20).
    tolerance : Accepted overshoot; dataset must have > 2*(target_k+tolerance)
                frames for the target strategy to apply.
    """
    # Upper bound that makes sense for this dataset
    max_k = max(2, min(100, n_points // 5 if n_points // 5 > 2 else 100))

    # Target strategy: feasible when the dataset is large enough
    if n_points > (target_k + tolerance) * 2:
        return min(target_k, max_k)

    # Fallback: largest-gap heuristic
    merge_dists = Z[:, 2]
    if len(merge_dists) < 2:
        return 2

    gaps = np.diff(merge_dists)
    best_gap_idx = int(np.argmax(gaps))
    k = len(Z) - best_gap_idx
    return int(max(2, min(k, max_k)))


def cluster_agglomerative(
    dist_matrix: np.ndarray,
    n_clusters: int = 20,
    linkage_method: str = "average",
    auto_k: bool = False,
) -> ClusterResult:
    """
    Hierarchical agglomerative clustering on the precomputed RMSD matrix.

    Parameters
    ----------
    dist_matrix : np.ndarray (n, n)
    n_clusters : int
        Number of clusters when auto_k is False.
    linkage_method : str
        'average', 'complete', 'single', or 'weighted'.
    auto_k : bool
        If True, ignore n_clusters and determine k automatically from the
        largest gap in the dendrogram merge-distance sequence.
    """
    condensed = squareform(dist_matrix, checks=False)
    Z = linkage(condensed, method=linkage_method)

    if auto_k:
        n_clusters = detect_k_from_dendrogram(Z, dist_matrix.shape[0])
        logger.info("Dendrogram gap auto-detected k=%d clusters", n_clusters)
    else:
        logger.info("Agglomerative clustering: n_clusters=%d, linkage=%s",
                    n_clusters, linkage_method)

    labels = fcluster(Z, t=n_clusters, criterion="maxclust") - 1  # 0-indexed

    medoids, sizes, intra = _find_medoids(dist_matrix, labels)

    sil = None
    if len(set(labels)) > 1:
        sil = float(silhouette_score(dist_matrix, labels, metric="precomputed"))

    return ClusterResult(
        method=f"agglomerative ({linkage_method})",
        labels=labels,
        medoid_indices=medoids,
        n_clusters=int(labels.max() + 1),
        silhouette=sil,
        linkage_matrix=Z,
        cluster_sizes=sizes,
        intra_cluster_rmsd=intra,
    )


# ---------------------------------------------------------------------------
# DBSCAN
# ---------------------------------------------------------------------------

def _estimate_dbscan_eps(
    dist_matrix: np.ndarray,
    min_samples: int = 10,
) -> float:
    """
    Estimate a good DBSCAN eps using the k-nearest-neighbour distance
    heuristic ("knee" method).  Sorts the k-th nearest-neighbour
    distances and picks the value at the steepest gradient change.

    Falls back to the 10th percentile of pairwise distances if the
    knee detection fails.
    """
    k = min_samples
    n = dist_matrix.shape[0]
    # k-th nearest neighbour distance for every point (excluding self)
    knn_dists = np.sort(dist_matrix, axis=1)[:, min(k, n - 1)]
    knn_sorted = np.sort(knn_dists)

    # Simple knee detection: point of maximum second derivative
    if len(knn_sorted) > 4:
        d1 = np.diff(knn_sorted)
        d2 = np.diff(d1)
        knee_idx = int(np.argmax(d2)) + 2  # offset for two diffs
        knee_idx = min(knee_idx, len(knn_sorted) - 1)
        eps_est = float(knn_sorted[knee_idx])
    else:
        eps_est = float(np.percentile(dist_matrix[dist_matrix > 0], 10))

    # Sanity bounds: at least 5th percentile, at most median
    lo = float(np.percentile(knn_sorted, 5))
    hi = float(np.median(knn_sorted))
    eps_est = float(np.clip(eps_est, lo, hi))

    return round(eps_est, 3)


def cluster_dbscan(
    dist_matrix: np.ndarray,
    eps: Optional[float] = None,
    min_samples: int = 10,
    n_jobs: int = -1,
) -> ClusterResult:
    """
    DBSCAN density-based clustering. Automatically determines the number
    of clusters and flags outlier frames as cluster -1.

    Parameters
    ----------
    dist_matrix : np.ndarray (n, n)
    eps : float or None
        Neighbourhood radius in Angstroms (RMSD).  If None, an optimal
        value is estimated automatically from the k-NN distance curve.
    min_samples : int
        Minimum cluster core size.
    n_jobs : int
        Parallel workers for neighbour queries.
    """
    if eps is None or eps <= 0:
        eps = _estimate_dbscan_eps(dist_matrix, min_samples)
        logger.info("DBSCAN auto-estimated eps=%.3f Å (from k-NN knee)", eps)
    logger.info("DBSCAN clustering: eps=%.2f Å, min_samples=%d", eps, min_samples)

    db = DBSCAN(eps=eps, min_samples=min_samples, metric="precomputed", n_jobs=n_jobs)
    labels = db.fit_predict(dist_matrix)

    n_clusters = int(labels.max() + 1) if labels.max() >= 0 else 0
    n_noise = int((labels == -1).sum())
    logger.info("DBSCAN found %d clusters, %d noise points", n_clusters, n_noise)

    # If only 1 cluster found, warn the user
    if n_clusters <= 1:
        logger.warning(
            "DBSCAN found only %d cluster with eps=%.2f Å. "
            "The data may be too continuously connected for density-based "
            "clustering. Consider using 'agglomerative' or 'kmedoids' "
            "instead, or try a smaller eps value.",
            n_clusters, eps,
        )

    medoids, sizes, intra = _find_medoids(dist_matrix, labels)

    sil = None
    non_noise = labels >= 0
    if len(set(labels[non_noise])) > 1 and non_noise.sum() > 1:
        sil = float(silhouette_score(
            dist_matrix[np.ix_(non_noise, non_noise)],
            labels[non_noise],
            metric="precomputed",
        ))

    return ClusterResult(
        method="DBSCAN",
        labels=labels,
        medoid_indices=medoids,
        n_clusters=n_clusters,
        silhouette=sil,
        cluster_sizes=sizes,
        intra_cluster_rmsd=intra,
    )


# ---------------------------------------------------------------------------
# K-Medoids (PAM-style)
# ---------------------------------------------------------------------------

def cluster_kmedoids(
    dist_matrix: np.ndarray,
    n_clusters: int = 10,
    max_iter: int = 300,
    n_init: int = 5,
    random_state: int = 42,
) -> ClusterResult:
    """
    K-Medoids clustering (Partitioning Around Medoids).  Unlike k-means
    the centroids are guaranteed to be actual frames from the trajectory,
    making them directly usable for pocket analysis.

    Parameters
    ----------
    dist_matrix : np.ndarray (n, n)
    n_clusters : int
    max_iter : int
    n_init : int
        Number of independent restarts (best result kept).
    random_state : int
    """
    logger.info("K-Medoids clustering: k=%d, max_iter=%d, restarts=%d",
                n_clusters, max_iter, n_init)

    rng = np.random.RandomState(random_state)
    n = dist_matrix.shape[0]
    best_cost = np.inf
    best_labels = None
    best_medoids = None

    for init in range(n_init):
        # Initialise medoids: k-medoids++ style (greedy, distance-weighted)
        medoids = _kmedoids_init(dist_matrix, n_clusters, rng)

        for it in range(max_iter):
            # Assign step
            labels = np.argmin(dist_matrix[:, medoids], axis=1)

            # Update step
            new_medoids = np.empty(n_clusters, dtype=int)
            for k in range(n_clusters):
                members = np.where(labels == k)[0]
                if len(members) == 0:
                    # Empty cluster → reinitialise randomly
                    new_medoids[k] = rng.choice(n)
                    continue
                sub = dist_matrix[np.ix_(members, members)]
                new_medoids[k] = members[int(np.argmin(sub.sum(axis=1)))]

            if np.array_equal(np.sort(new_medoids), np.sort(medoids)):
                break
            medoids = new_medoids

        # Final assignment
        labels = np.argmin(dist_matrix[:, medoids], axis=1)
        cost = sum(dist_matrix[i, medoids[labels[i]]] for i in range(n))

        if cost < best_cost:
            best_cost = cost
            best_labels = labels.copy()
            best_medoids = medoids.copy()

    labels = best_labels
    medoids_arr = best_medoids

    _, sizes, intra = _find_medoids(dist_matrix, labels)

    sil = None
    if len(set(labels)) > 1:
        sil = float(silhouette_score(dist_matrix, labels, metric="precomputed"))

    return ClusterResult(
        method="K-Medoids (PAM)",
        labels=labels,
        medoid_indices=medoids_arr,
        n_clusters=n_clusters,
        silhouette=sil,
        cluster_sizes=sizes,
        intra_cluster_rmsd=intra,
    )


def _kmedoids_init(
    dist_matrix: np.ndarray,
    n_clusters: int,
    rng: np.random.RandomState,
) -> np.ndarray:
    """K-medoids++ style initialisation: first medoid random, subsequent
    chosen with probability proportional to distance from nearest medoid."""
    n = dist_matrix.shape[0]
    medoids = [rng.randint(n)]

    for _ in range(1, n_clusters):
        dists = dist_matrix[:, medoids].min(axis=1)
        probs = dists / dists.sum()
        medoids.append(rng.choice(n, p=probs))

    return np.array(medoids, dtype=int)


# ---------------------------------------------------------------------------
# Convenience dispatcher
# ---------------------------------------------------------------------------

METHODS = {
    "agglomerative": cluster_agglomerative,
    "dbscan": cluster_dbscan,
    "kmedoids": cluster_kmedoids,
}


def run_clustering(
    dist_matrix: np.ndarray,
    method: str = "agglomerative",
    **kwargs,
) -> ClusterResult:
    """
    Dispatch to the requested clustering method.

    Parameters
    ----------
    dist_matrix : np.ndarray
    method : str
        One of 'agglomerative', 'dbscan', 'kmedoids'.
    **kwargs
        Forwarded to the chosen algorithm.
    """
    if method not in METHODS:
        raise ValueError(
            f"Unknown method '{method}'. Choose from {list(METHODS.keys())}"
        )
    return METHODS[method](dist_matrix, **kwargs)


# ---------------------------------------------------------------------------
# Two-phase agglomerative helpers (used by the GUI for interactive review)
# ---------------------------------------------------------------------------

def compute_agglomerative_linkage(
    dist_matrix: np.ndarray,
    linkage_method: str = "average",
) -> np.ndarray:
    """Compute and return the scipy linkage matrix without cutting the tree.

    This is the expensive step.  Pass the result to
    ``cut_agglomerative_tree`` once the user has chosen a cluster count.
    """
    condensed = squareform(dist_matrix, checks=False)
    return linkage(condensed, method=linkage_method)


def cut_agglomerative_tree(
    dist_matrix: np.ndarray,
    Z: np.ndarray,
    n_clusters: int,
    linkage_method: str = "average",
) -> ClusterResult:
    """Cut a pre-computed linkage matrix at the requested number of clusters.

    Parameters
    ----------
    dist_matrix : np.ndarray
    Z : np.ndarray
        Scipy linkage matrix from ``compute_agglomerative_linkage``.
    n_clusters : int
        Desired number of output clusters.
    linkage_method : str
        Used only for the method label in ClusterResult.
    """
    labels = fcluster(Z, t=n_clusters, criterion="maxclust") - 1
    n_actual = int(labels.max() + 1)
    medoids, sizes, intra = _find_medoids(dist_matrix, labels)

    sil = None
    if len(set(labels)) > 1:
        sil = float(silhouette_score(dist_matrix, labels, metric="precomputed"))

    logger.info("Tree cut: %d clusters requested, %d actual", n_clusters, n_actual)
    return ClusterResult(
        method=f"agglomerative ({linkage_method})",
        labels=labels,
        medoid_indices=medoids,
        n_clusters=n_actual,
        silhouette=sil,
        linkage_matrix=Z,
        cluster_sizes=sizes,
        intra_cluster_rmsd=intra,
    )
