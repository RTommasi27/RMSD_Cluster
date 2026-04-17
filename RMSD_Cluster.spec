# -*- mode: python ; coding: utf-8 -*-
"""
RMSD_Cluster.spec  —  PyInstaller build specification

Produces a one-folder Windows application:
    dist\RMSD_Cluster\RMSD_Cluster.exe

Run with:
    build.bat
"""

import os
from PyInstaller.utils.hooks import collect_all

# ---------------------------------------------------------------------------
# Collect complete package trees: data files + native binaries + hidden imports
# ---------------------------------------------------------------------------
mda_datas,  mda_bins,  mda_hidden  = collect_all('MDAnalysis')
ctk_datas,  ctk_bins,  ctk_hidden  = collect_all('customtkinter')
mpl_datas,  mpl_bins,  mpl_hidden  = collect_all('matplotlib')

# ---------------------------------------------------------------------------
# Conda puts core runtime DLLs in Library\bin rather than the standard DLLs\
# folder, so PyInstaller can't find them automatically.  Add them explicitly.
# ---------------------------------------------------------------------------
_conda_bin = os.path.join(os.path.expanduser('~'),
                          'miniforge3', 'envs', 'rmsd_cluster', 'Library', 'bin')
_missing_dlls = [
    'libexpat.dll',   # required by pyexpat.pyd   (xml / pkg_resources)
    'ffi-8.dll',      # required by _ctypes.pyd
    'liblzma.dll',    # required by _lzma.pyd
    'libbz2.dll',     # required by _bz2.pyd
    'sqlite3.dll',    # required by _sqlite3.pyd
    'tcl86t.dll',     # required by _tkinter.pyd  (Tcl runtime)
    'tk86t.dll',      # required by _tkinter.pyd  (Tk runtime)
]
_extra_bins = [(os.path.join(_conda_bin, dll), '.') for dll in _missing_dlls
               if os.path.exists(os.path.join(_conda_bin, dll))]

a = Analysis(
    ['launch_gui.py'],
    pathex=[],
    binaries=mda_bins + ctk_bins + mpl_bins + _extra_bins,
    datas=mda_datas + ctk_datas + mpl_datas,
    hiddenimports=[
        *mda_hidden,
        *ctk_hidden,
        *mpl_hidden,

        # scipy — dynamically loaded sub-modules
        'scipy.cluster.hierarchy',
        'scipy.spatial.distance',
        'scipy.special._ufuncs',
        'scipy.linalg.blas',
        'scipy.linalg.lapack',
        'scipy._lib.messagestream',

        # scikit-learn — Cython extension loaders
        'sklearn.utils._cython_blas',
        'sklearn.tree._utils',
        'sklearn.metrics.pairwise',
        'sklearn.metrics._pairwise_distances_reduction',
        'sklearn.manifold',          # MDS projection (matrix-only mode)

        # joblib (sklearn parallelism)
        'joblib',
        'joblib.externals.loky',

        # PIL Tkinter bridge
        'PIL._tkinter_finder',

        # Our own package (ensure all submodules are bundled)
        'rmsd_cluster',
        'rmsd_cluster.cli',
        'rmsd_cluster.clustering',
        'rmsd_cluster.distance',
        'rmsd_cluster.export',
        'rmsd_cluster.gui',
        'rmsd_cluster.settings',
        'rmsd_cluster.trajectory',
        'rmsd_cluster.visualization',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=['rmsd_cluster_rthook.py'],
    excludes=[
        # Only exclude Tk's own test suite — unittest must stay because
        # numpy.testing (used by MDAnalysis) imports it at module load time.
        'tkinter.test',
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='RMSD_Cluster',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,       # UPX disabled — can trigger antivirus false positives
    console=False,   # No console window (GUI app)
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,       # Replace with 'icon.ico' if you add one later
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='RMSD_Cluster',
)
