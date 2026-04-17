"""
export.py - Write centroid PDB files and cluster-assignment reports.

Produces one PDB per cluster centroid (the medoid frame) plus a CSV
of per-frame cluster assignments for downstream analysis.
"""

import csv
import logging
from pathlib import Path
from typing import Optional

import numpy as np

import MDAnalysis as mda
from MDAnalysis.analysis import align

from .clustering import ClusterResult

logger = logging.getLogger(__name__)


def export_centroids(
    universe: mda.Universe,
    result: ClusterResult,
    frame_indices: np.ndarray,
    atom_selection: str = None,
    output_dir: str = "cluster_results",
    ref_frame: int = 0,
    align_selection: str = "name CA",
) -> None:
    """
    Write one PDB file per cluster centroid (medoid).

    Each PDB contains the full system (or a selection) at the medoid
    frame, aligned to the reference so the structures are directly
    comparable.

    Parameters
    ----------
    universe : MDAnalysis.Universe
        Original trajectory Universe.
    result : ClusterResult
        Clustering output.
    frame_indices : np.ndarray
        Mapping from clustering index back to original trajectory frame.
    atom_selection : str
        Which atoms to write ("all" for full system, or a custom
        selection like "protein" to exclude solvent).
    output_dir : str
        Directory for output files.
    ref_frame : int
        Reference frame for alignment.
    align_selection : str
        Atom selection used for alignment.
    """

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    # If atom_selection is None, auto-detect: protein + any non-solvent, non-ion ligands.
    if atom_selection is None:
        # Residue names treated as solvent or ions — excluded from output
        exclude_resnames = {
            # Water models
            'HOH', 'WAT', 'TIP3', 'TIP4', 'TIP5', 'SOL', 'H2O', 'SPC',
            # Common ions
            'NA', 'K', 'CL', 'CA', 'MG', 'ZN', 'FE', 'MN', 'CU', 'CO',
            'CD', 'NI', 'BR', 'IOD', 'CS', 'RB', 'SR', 'BA', 'LI',
            'ZN2', 'ZN3', 'ZN4', 'ZN5', 'ZN6', 'ZN7', 'ZN8', 'ZN9',
            # Standard amino acids (MDAnalysis "protein" covers these, but
            # listing them avoids misidentifying a ligand with a clashing name)
            'ALA', 'ARG', 'ASN', 'ASP', 'CYS', 'GLN', 'GLU', 'GLY', 'HIS',
            'ILE', 'LEU', 'LYS', 'MET', 'PHE', 'PRO', 'SER', 'THR', 'TRP',
            'TYR', 'VAL', 'HSD', 'HSE', 'HSP', 'HIE', 'HID', 'HIP',
            'ACE', 'NME', 'CT3',  # common capping groups
        }
        all_resnames = {res.resname.strip() for res in universe.residues}
        ligand_resnames = sorted(r for r in all_resnames if r not in exclude_resnames)

        selection_parts = ["protein"]
        if ligand_resnames:
            selection_parts.append(
                "(" + " or ".join(f"resname {r}" for r in ligand_resnames) + ")"
            )
        atom_selection = " or ".join(selection_parts)
        logger.info("Auto-detected ligands: %s", ligand_resnames or "(none)")
        logger.info("PDB write selection: %s", atom_selection)

    write_atoms = universe.select_atoms(atom_selection)
    traj = universe.trajectory

    # Build reference for alignment.
    # Rewind first — the reader may be exhausted after trajectory iteration.
    ref_universe = mda.Merge(universe.select_atoms(align_selection))
    traj.rewind()
    traj[ref_frame]
    ref_universe.atoms.positions = universe.select_atoms(align_selection).positions.copy()

    logger.info("Exporting %d centroid PDB files to %s", result.n_clusters, out)

    for cid in range(result.n_clusters):
        medoid_cluster_idx = result.medoid_indices[cid]
        traj_frame = int(frame_indices[medoid_cluster_idx])

        traj[traj_frame]

        # Align the full system using the same selection
        align.alignto(
            universe, ref_universe,
            select=(align_selection, "all"),
            weights="mass",
        )

        pdb_path = out / f"centroid_cluster{cid:03d}_frame{traj_frame}.pdb"
        write_atoms.write(str(pdb_path))
        logger.info(
            "  Cluster %d: medoid=frame %d, size=%d → %s",
            cid, traj_frame, result.cluster_sizes.get(cid, 0), pdb_path.name,
        )


def export_assignments(
    result: ClusterResult,
    frame_indices: np.ndarray,
    output_dir: str = "cluster_results",
    time_per_frame_ns: Optional[float] = None,
) -> None:
    """
    Write a CSV with per-frame cluster assignments.

    Columns: frame_index, time_ns (if available), cluster_id, is_medoid
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    csv_path = out / "cluster_assignments.csv"

    medoid_set = set(int(m) for m in result.medoid_indices)

    with open(csv_path, "w", newline="") as f:
        writer = csv.writer(f)
        header = ["cluster_index", "traj_frame", "cluster_id", "is_medoid"]
        if time_per_frame_ns is not None:
            header.insert(2, "time_ns")
        writer.writerow(header)

        for idx, fi in enumerate(frame_indices):
            row = [idx, int(fi)]
            if time_per_frame_ns is not None:
                row.append(f"{fi * time_per_frame_ns:.4f}")
            row.append(int(result.labels[idx]))
            row.append(int(idx in medoid_set))
            writer.writerow(row)

    logger.info("Cluster assignments written to %s", csv_path)


def export_summary(
    result: ClusterResult,
    output_dir: str = "cluster_results",
) -> None:
    """Write a human-readable summary text file."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    txt_path = out / "clustering_summary.txt"

    with open(txt_path, "w", encoding="utf-8") as f:
        f.write("=" * 60 + "\n")
        f.write("RMSD_Cluster -- MD Trajectory Clustering Summary\n")
        f.write("=" * 60 + "\n\n")
        f.write(result.summary())
        f.write("\n")

    logger.info("Summary written to %s", txt_path)
