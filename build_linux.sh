#!/usr/bin/env bash
set -e

echo "============================================================"
echo "  RMSD_Cluster - Linux Standalone Build"
echo "============================================================"

# ---------------------------------------------------------------------------
# Python from the clusterpy conda environment
# ---------------------------------------------------------------------------
PYTHON="$HOME/miniforge3/envs/clusterpy/bin/python"

if [ ! -f "$PYTHON" ]; then
    echo "ERROR: Python not found at:"
    echo "  $PYTHON"
    echo "Please edit PYTHON= in this script to point at your environment."
    exit 1
fi

echo "Python : $PYTHON"
echo ""

# ---------------------------------------------------------------------------
# Clean previous build artefacts
# ---------------------------------------------------------------------------
echo "Cleaning previous build..."
rm -rf build dist

# ---------------------------------------------------------------------------
# Run PyInstaller
# ---------------------------------------------------------------------------
echo "Building (this may take a few minutes)..."
echo ""

"$PYTHON" -m PyInstaller RMSD_Cluster_linux.spec --noconfirm

echo ""
echo "============================================================"
echo "  Build complete!"
echo "  Executable : dist/RMSD_Cluster/RMSD_Cluster"
echo "  Folder     : dist/RMSD_Cluster/"
echo ""
echo "  To distribute: tar the entire dist/RMSD_Cluster/ folder."
echo "============================================================"
