"""
distance.py - Parallel RMSD distance-matrix computation.

Key insight: for structures that are already superimposed (aligned),
    RMSD(A, B) = Euclidean(flat_A, flat_B) / sqrt(N_atoms)

This lets us leverage sklearn's highly-optimised, multi-threaded
pairwise_distances (backed by BLAS and joblib) instead of an expensive
O(N^2) Python loop.
"""

import logging
from pathlib import Path
from typing import Optional

import numpy as np
from sklearn.metrics import pairwise_distances

logger = logging.getLogger(__name__)


def compute_rmsd_matrix(
    coords: np.ndarray,
    n_jobs: int = -1,
    chunk_size: Optional[int] = None,
    cache_path: Optional[str] = None,
) -> np.ndarray:
    """
    Compute the full pairwise RMSD distance matrix from pre-aligned
    coordinates, using parallel Euclidean distance computation.

    Parameters
    ----------
    coords : np.ndarray, shape (n_frames, n_atoms, 3)
        Aligned atomic coordinates.
    n_jobs : int
        Number of parallel workers for sklearn (-1 = all CPUs).
    chunk_size : int, optional
        If set, compute the distance matrix in row-chunks of this size
        to reduce peak memory usage. Each chunk is computed in parallel.
    cache_path : str, optional
        If provided, save the distance matrix as a .npy file for reuse.

    Returns
    -------
    rmsd_matrix : np.ndarray, shape (n_frames, n_frames)
        Symmetric RMSD distance matrix in Angstroms.
    """
    n_frames, n_atoms, _ = coords.shape
    logger.info(
        "Computing pairwise RMSD matrix: %d frames, %d atoms, n_jobs=%s",
        n_frames, n_atoms, n_jobs,
    )

    # Flatten to (n_frames, n_atoms*3) for Euclidean computation
    flat = coords.reshape(n_frames, -1).astype(np.float64)

    if chunk_size and chunk_size < n_frames:
        rmsd_matrix = _compute_chunked(flat, n_atoms, n_jobs, chunk_size)
    else:
        logger.info("Computing full distance matrix in one pass …")
        dist = pairwise_distances(flat, metric="euclidean", n_jobs=n_jobs)
        rmsd_matrix = dist / np.sqrt(n_atoms)

    # Ensure exact symmetry and zero diagonal
    rmsd_matrix = (rmsd_matrix + rmsd_matrix.T) / 2.0
    np.fill_diagonal(rmsd_matrix, 0.0)

    logger.info(
        "RMSD matrix complete: shape %s, range [%.3f, %.3f] Å",
        rmsd_matrix.shape,
        rmsd_matrix[rmsd_matrix > 0].min() if (rmsd_matrix > 0).any() else 0,
        rmsd_matrix.max(),
    )

    if cache_path:
        p = Path(cache_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        np.save(str(p), rmsd_matrix)
        logger.info("Distance matrix cached to %s (%.1f MB)", p, rmsd_matrix.nbytes / 1e6)

    return rmsd_matrix


def _compute_chunked(
    flat: np.ndarray,
    n_atoms: int,
    n_jobs: int,
    chunk_size: int,
) -> np.ndarray:
    """
    Compute the distance matrix in row-chunks to limit memory.
    Each chunk's rows are computed against all columns in parallel.
    """
    from tqdm import tqdm

    n_frames = flat.shape[0]
    rmsd_matrix = np.zeros((n_frames, n_frames), dtype=np.float64)
    chunks = list(range(0, n_frames, chunk_size))

    logger.info(
        "Chunked computation: %d chunks of ≤%d rows",
        len(chunks), chunk_size,
    )

    for start in tqdm(chunks, desc="Distance chunks", unit="chunk"):
        end = min(start + chunk_size, n_frames)
        dist_chunk = pairwise_distances(
            flat[start:end], flat, metric="euclidean", n_jobs=n_jobs,
        )
        rmsd_matrix[start:end, :] = dist_chunk / np.sqrt(n_atoms)

    return rmsd_matrix


def load_cached_matrix(cache_path: str) -> np.ndarray:
    """Load a previously saved distance matrix."""
    p = Path(cache_path)
    if not p.exists():
        raise FileNotFoundError(f"Cached matrix not found: {p}")
    logger.info("Loading cached distance matrix from %s", p)
    return np.load(str(p))
