"""
trajectory.py - Trajectory loading, alignment, and coordinate extraction.

Handles NAMD3 PSF/DCD files via MDAnalysis. Supports multiple DCD files
(automatically concatenated) and configurable atom selections for RMSD.

Non-Standard PSF Handling
-------------------------
NAMD3 often writes PSF files in "EXT" (extended / XPLOR-extended) format
with 10-character-wide integer fields instead of the standard 8.
MOE (Chemical Computing Group) writes PSF files with non-standard
entries-per-line (e.g. 2 angles per line instead of 3) and non-standard
header format (PSF !FOR NAMD ... with descriptive section labels).

MDAnalysis's PSFParser can choke on these, producing errors like:

    ValueError: Expected section NPHI but found 10215

This module handles it automatically (pure-Python, no parmed needed) by:
  1. Trying the standard MDAnalysis PSF parser first.
  2. If that fails, performing a full conversion of the PSF
     (cleaning header flags, fixing column widths, regrouping section
     data to standard entries-per-line for ALL sections: atoms, bonds,
     angles, dihedrals, impropers, cross-terms, donors, acceptors)
     into a temp file and retrying.
"""

import logging
import re
import tempfile
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np
from tqdm import tqdm

import MDAnalysis as mda
from MDAnalysis.analysis import align

logger = logging.getLogger(__name__)


def _format_dcd_list(paths: List[str]) -> str:
    """Format a list of DCD paths in up to 3 columns for log output."""
    if not paths:
        return "  DCDs: (none)"
    if len(paths) == 1:
        return f"  DCDs: {paths[0]}"
    max_len = max(len(p) for p in paths)
    col_w = max_len + 2
    n_cols = max(1, min(3, 96 // col_w))
    lines = ["  DCDs:"]
    for k in range(0, len(paths), n_cols):
        chunk = paths[k:k + n_cols]
        lines.append("    " + "  ".join(f"{p:<{max_len}}" for p in chunk).rstrip())
    return "\n".join(lines)


# ===================================================================
# NAMD3 Extended PSF → Standard PSF converter  (pure-Python)
# ===================================================================

# Section keywords and how many integer indices per line in the DATA
# portion (bonds=2 per pair, angles=3 per triplet, etc.).
# The section header is always:  <count> [<count2>] !KEYWORD
_SECTION_INFO = {
    "NBOND":  {"cols_per_entry": 2, "entries_per_line_std": 4},  # 8 ints/line
    "NTHETA": {"cols_per_entry": 3, "entries_per_line_std": 3},  # 9 ints/line
    "NPHI":   {"cols_per_entry": 4, "entries_per_line_std": 2},  # 8 ints/line
    "NIMPHI": {"cols_per_entry": 4, "entries_per_line_std": 2},  # 8 ints/line
    "NDON":   {"cols_per_entry": 2, "entries_per_line_std": 4},
    "NACC":   {"cols_per_entry": 2, "entries_per_line_std": 4},
    "NNB":    {"cols_per_entry": 1, "entries_per_line_std": 8},
    "NCRTERM":{"cols_per_entry": 8, "entries_per_line_std": 1},
}

# Regex that matches a section-header line:
#   e.g.  "     10215 !NPHI: dihedrals"  or  "  1234   567 !NCRTERM"
_SECTION_HDR_RE = re.compile(
    r"^\s*([\d\s]+?)(!N\w+.*)\s*$"
)


def _is_extended_psf(psf_path: Path) -> bool:
    """
    Check whether a PSF file uses the EXT (extended) format.

    Looks for 'EXT' in the first 10 non-blank lines of the file.
    Also returns True if the error signature suggests EXT format
    (e.g. MDAnalysis fails with "Expected section ... but found <number>").
    """
    with open(psf_path, "r", encoding="utf-8", errors="replace") as f:
        for i, line in enumerate(f):
            if i > 10:
                break
            upper = line.upper().strip()
            if "EXT" in upper:
                return True
    return False


def _convert_ext_psf_to_standard(psf_path: Path) -> Path:
    """
    Full column-width conversion of a non-standard PSF (NAMD3 EXT or
    MOE-generated) to the standard 8-char-column format that MDAnalysis
    expects.

    Handles:
      - PSF header line (strips EXT, XPLOR, NAMD and freeform text;
        keeps only valid flags like CMAP, CHEQ)
      - Section-header lines (reformats counts to 8-char width,
        strips MOE-style descriptions like "(atoms)" or "(STR I-J)")
      - NATOM section (10→8 char atom index, reformats the atom line)
      - Bond/angle/dihedral/improper/donor/acceptor/crossterm sections
        (regroups integer indices to standard entries-per-line)
      - NNB (exclusion count) section
      - Title and remarks sections (passed through as-is)
    """
    logger.info("Converting non-standard PSF → standard format …")

    out_file = tempfile.NamedTemporaryFile(
        mode="w", suffix=".psf", delete=False, encoding="utf-8",
    )
    out_path = Path(out_file.name)

    # State machine
    current_section = None   # which !N... section we're inside
    remaining = 0            # remaining data lines (entries) in section
    ints_per_entry = 1       # how many ints per logical entry
    entries_per_line = 8     # how many entries per output line
    int_buffer: List[int] = []  # buffer for regrouping section ints

    # Valid PSF header flags to preserve (strip everything else)
    _VALID_PSF_FLAGS = {"CMAP", "CHEQ"}

    with open(psf_path, "r", encoding="utf-8", errors="replace") as fin:
        for line in fin:
            stripped = line.strip()
            upper = stripped.upper()

            # --- PSF header line ---
            if upper.startswith("PSF"):
                tokens = stripped.split()
                # Keep only recognised PSF format flags; strip EXT, XPLOR,
                # NAMD, and any freeform text like "!FOR NAMD GENERATED …"
                kept = ["PSF"] + [
                    t for t in tokens[1:]
                    if t.upper() in _VALID_PSF_FLAGS
                ]
                out_file.write(" ".join(kept) + "\n")
                current_section = None
                continue

            # --- Section header ---
            m = _SECTION_HDR_RE.match(line)
            if m:
                nums_str = m.group(1).strip()
                keyword_part = m.group(2).strip()  # e.g. "!NPHI (TOR I-J-K-L)"

                # Extract the bare keyword: handle both "!NPHI: dihedrals"
                # and MOE-style "!NPHI (TOR I-J-K-L)"
                kw_match = re.match(r"!?(N\w+)", keyword_part)
                kw = kw_match.group(1) if kw_match else keyword_part.strip().lstrip("!")

                nums = nums_str.split()
                formatted = " ".join(f"{int(n):>8d}" for n in nums)
                # Write a clean section header (keyword only, no description)
                out_file.write(f"{formatted} !{kw}\n")

                count = int(nums[0])

                if kw == "NATOM":
                    current_section = "NATOM"
                    remaining = count
                elif kw == "NTITLE":
                    current_section = "NTITLE"
                    remaining = count
                elif kw in _SECTION_INFO:
                    info = _SECTION_INFO[kw]
                    current_section = kw
                    remaining = count
                    ints_per_entry = info["cols_per_entry"]
                    entries_per_line = info["entries_per_line_std"]
                    int_buffer = []
                else:
                    # Unknown section — pass through
                    current_section = "PASSTHROUGH"
                    remaining = count
                continue

            # --- Data lines inside a section ---

            if current_section == "NATOM" and remaining > 0:
                out_file.write(_convert_atom_line(line))
                remaining -= 1
                if remaining == 0:
                    current_section = None
                continue

            if current_section == "NTITLE" and remaining > 0:
                out_file.write(line)
                remaining -= 1
                if remaining == 0:
                    current_section = None
                continue

            if current_section in _SECTION_INFO and remaining > 0:
                # These are index-list sections (bonds, angles, etc.)
                # The source may use non-standard entries-per-line (e.g.
                # MOE writes NTHETA with 2 entries/line instead of 3).
                # Buffer all ints and rewrite with standard grouping.
                ints = _extract_ints(line)
                if ints:
                    int_buffer.extend(ints)
                    remaining -= len(ints) // ints_per_entry
                    # Flush complete lines from the buffer
                    ints_per_line = ints_per_entry * entries_per_line
                    while len(int_buffer) >= ints_per_line:
                        chunk = int_buffer[:ints_per_line]
                        int_buffer = int_buffer[ints_per_line:]
                        out_file.write(
                            _format_int_line(chunk, width=8) + "\n"
                        )
                    # If section ended, flush any remaining ints
                    if remaining <= 0:
                        remaining = 0
                        if int_buffer:
                            out_file.write(
                                _format_int_line(int_buffer, width=8) + "\n"
                            )
                            int_buffer = []
                        current_section = None
                else:
                    # Blank line or separator — flush buffer and end section
                    if int_buffer:
                        out_file.write(
                            _format_int_line(int_buffer, width=8) + "\n"
                        )
                        int_buffer = []
                    out_file.write(line)
                    current_section = None
                continue

            if current_section == "PASSTHROUGH" and remaining > 0:
                out_file.write(line)
                remaining -= 1
                if remaining == 0:
                    current_section = None
                continue

            # --- Lines outside any tracked section ---
            out_file.write(line)

    out_file.close()
    logger.info("Standard-format PSF written to %s", out_path)
    return out_path


def _convert_atom_line(line: str) -> str:
    """
    Convert an EXT-format or MOE-format atom line to standard CHARMM
    PSF format.

    Standard CHARMM/XPLOR format (from source/psfres.src):
      (I8,1X,A4,1X,A4,1X,A4,1X,A4,1X,A4,1X,2G14.6,I8)
      Positions: 0-7(id) 9-12(seg) 14-17(resid) 19-22(resname)
                 24-27(name) 29-32(type) 34-47(charge) 48-61(mass) 62-69(imove)

    We use a whitespace-split approach which is reliable for both EXT
    and MOE formats because all fields are separated by at least one space.
    """
    parts = line.split()
    if len(parts) < 8:
        return line  # not an atom line, pass through

    try:
        atom_idx = int(parts[0])
        seg = parts[1][:4]
        resid = parts[2][:4]
        resname = parts[3][:4]
        name = parts[4][:4]
        atype = parts[5][:4]
        charge = float(parts[6])
        mass = float(parts[7])
        # There may be an extra integer at the end (imove)
        imove = int(parts[8]) if len(parts) > 8 else 0

        # Standard CHARMM column layout:
        # I8 1X A4 1X A4 1X A4 1X A4 1X A4 1X 2G14.6 I8
        return (
            f"{atom_idx:>8d} {seg:<4s} {resid:<4s} {resname:<4s} "
            f"{name:<4s} {atype:<4s} {charge:>14.6f}{mass:>14.4f}"
            f"{imove:>8d}\n"
        )
    except (ValueError, IndexError):
        return line


def _extract_ints(line: str) -> List[int]:
    """Extract all integers from a line of whitespace-separated or
    fixed-width integers.  Returns empty list for blank lines."""
    parts = line.split()
    result = []
    for p in parts:
        try:
            result.append(int(p))
        except ValueError:
            break
    return result


def _format_int_line(ints: List[int], width: int = 8) -> str:
    """Format a list of ints as fixed-width columns."""
    return "".join(f"{i:>{width}d}" for i in ints)


# ===================================================================
# Main loader with automatic fallback
# ===================================================================

def load_universe(
    psf_path: str,
    dcd_paths: List[str],
) -> mda.Universe:
    """
    Load an MDAnalysis Universe from a PSF topology and one or more DCD
    trajectory files. MDAnalysis automatically concatenates multiple DCDs
    in the order provided.

    Handles NAMD3 extended-format PSF files automatically:
      1. Try standard MDAnalysis parser.
      2. If it fails, convert the PSF from EXT to standard format
         (pure-Python, no external tools needed) and retry.

    Parameters
    ----------
    psf_path : str
        Path to the NAMD PSF topology file.
    dcd_paths : list of str
        One or more DCD trajectory file paths.

    Returns
    -------
    MDAnalysis.Universe
    """
    psf = Path(psf_path)
    if not psf.exists():
        raise FileNotFoundError(f"PSF file not found: {psf}")

    resolved_dcds = []
    for p in dcd_paths:
        dp = Path(p)
        if not dp.exists():
            raise FileNotFoundError(f"DCD file not found: {dp}")
        resolved_dcds.append(str(dp))

    logger.info("Loading universe:\n  PSF: %s\n%s", psf, _format_dcd_list(resolved_dcds))

    # --- Attempt 1: standard MDAnalysis parser -----------------------
    first_error = None
    try:
        u = mda.Universe(str(psf), resolved_dcds)
        logger.info(
            "Universe loaded: %d atoms, %d frames",
            u.atoms.n_atoms, len(u.trajectory),
        )
        return u
    except (ValueError, OSError) as exc:
        first_error = exc
        logger.warning("Standard PSF parser failed: %s", exc)

    # --- Attempt 2: convert EXT → standard and retry -----------------
    # Always attempt conversion when the standard parser fails —
    # even if _is_extended_psf() returns False, NAMD3 files can have
    # wider columns without a clear 'EXT' keyword in the header.
    is_ext = _is_extended_psf(psf)
    if is_ext:
        logger.info("PSF has EXT (NAMD3 extended) format — converting …")
    else:
        logger.info(
            "PSF header does not contain 'EXT', but standard parser "
            "failed — attempting column-width conversion anyway …"
        )

    try:
        std_psf = _convert_ext_psf_to_standard(psf)
        u = mda.Universe(str(std_psf), resolved_dcds)
        logger.info(
            "Universe loaded (converted PSF): %d atoms, %d frames",
            u.atoms.n_atoms, len(u.trajectory),
        )
        return u
    except (ValueError, OSError) as exc2:
        logger.error("Converted PSF also failed: %s", exc2)
        raise RuntimeError(
            f"Could not parse PSF file '{psf}'.\n"
            f"Original error: {first_error}\n"
            f"After EXT→standard conversion: {exc2}\n\n"
            "Workaround: open the PSF in VMD and re-save in "
            "standard format:\n"
            "  mol load psf input.psf\n"
            '  [atomselect top all] writepsf standard_format.psf'
        ) from exc2


def extract_aligned_coordinates(
    universe: mda.Universe,
    atom_selection: str = "name CA",
    stride: int = 1,
    ref_frame: int = 0,
    on_frame_progress=None,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Align every frame to a reference and extract selected-atom coordinates.

    For each frame the mobile structure is superimposed onto the reference
    using the given atom selection (default: C-alpha atoms). Only the
    selected-atom positions are stored, keeping memory usage low even for
    large all-atom trajectories.

    Parameters
    ----------
    universe : MDAnalysis.Universe
        Loaded trajectory.
    atom_selection : str
        MDAnalysis selection string (e.g. "name CA", "backbone").
    stride : int
        Take every Nth frame (default 1 = all frames).
    ref_frame : int
        Frame index to use as the alignment reference (default 0).

    Returns
    -------
    coords : np.ndarray, shape (n_frames, n_atoms, 3)
        Aligned coordinates of the selected atoms.
    frame_indices : np.ndarray, shape (n_frames,)
        Original trajectory frame indices (useful with stride > 1).
    """
    traj = universe.trajectory
    n_total = len(traj)
    frame_indices = np.arange(0, n_total, stride)
    n_frames = len(frame_indices)

    mobile_atoms = universe.select_atoms(atom_selection)
    n_atoms = len(mobile_atoms)
    if n_atoms == 0:
        raise ValueError(
            f"Atom selection '{atom_selection}' matched 0 atoms. "
            "Check your selection string."
        )

    logger.info(
        "Aligning %d frames (stride=%d) on %d atoms ('%s') to frame %d",
        n_frames, stride, n_atoms, atom_selection, ref_frame,
    )

    # Build a lightweight reference Universe (copy of a single frame)
    ref_universe = mda.Merge(mobile_atoms)
    traj[ref_frame]
    ref_universe.atoms.positions = mobile_atoms.positions.copy()
    ref_atoms = ref_universe.select_atoms("all")

    # Pre-allocate coordinate array
    coords = np.empty((n_frames, n_atoms, 3), dtype=np.float64)

    for idx, fi in enumerate(tqdm(frame_indices, desc="Aligning frames", unit="frame")):
        traj[fi]
        # Optimal RMSD alignment (Kabsch / QCP)
        align.alignto(universe, ref_universe,
                       select=(atom_selection, "all"),
                       weights="mass")
        coords[idx] = mobile_atoms.positions.copy()
        if on_frame_progress is not None:
            on_frame_progress(idx + 1, n_frames)

    logger.info(
        "Coordinate extraction complete: shape %s (%.1f MB)",
        coords.shape,
        coords.nbytes / 1e6,
    )
    return coords, frame_indices


def get_topology_info(universe: mda.Universe) -> dict:
    """Return a summary dict about the loaded system."""
    return {
        "n_atoms": universe.atoms.n_atoms,
        "n_residues": universe.residues.n_residues,
        "n_segments": universe.segments.n_segments,
        "n_frames": len(universe.trajectory),
        "dt_ps": universe.trajectory.dt if hasattr(universe.trajectory, "dt") else None,
    }
