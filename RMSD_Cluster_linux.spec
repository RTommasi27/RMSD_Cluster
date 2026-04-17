# -*- mode: python ; coding: utf-8 -*-
"""
RMSD_Cluster_linux.spec  —  PyInstaller build specification (Linux)

Produces a one-folder Linux application:
    dist/RMSD_Cluster/RMSD_Cluster

Run with:
    bash build_linux.sh
"""

from PyInstaller.utils.hooks import collect_all

# ---------------------------------------------------------------------------
# Collect complete package trees: data files + native binaries + hidden imports
# ---------------------------------------------------------------------------
mda_datas,  mda_bins,  mda_hidden  = collect_all('MDAnalysis')
mpl_datas,  mpl_bins,  mpl_hidden  = collect_all('matplotlib')
pmd_datas,  pmd_bins,  pmd_hidden  = collect_all('parmed')

a = Analysis(
    ['launch_gui.py'],
    pathex=[],
    binaries=mda_bins + mpl_bins + pmd_bins,
    datas=mda_datas + mpl_datas + pmd_datas,
    hiddenimports=[
        *mda_hidden,
        *mpl_hidden,
        *pmd_hidden,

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
        'sklearn.manifold',

        # joblib (sklearn parallelism)
        'joblib',
        'joblib.externals.loky',

        # PIL Tkinter bridge
        'PIL._tkinter_finder',

        # tkinter (Linux)
        'tkinter',
        'tkinter.ttk',
        'tkinter.filedialog',
        'tkinter.messagebox',

        # Our own package (ensure all submodules are bundled)
        'rmsd_cluster',
        'rmsd_cluster.cli',
        'rmsd_cluster.clustering',
        'rmsd_cluster.distance',
        'rmsd_cluster.export',
        'rmsd_cluster.gui_tk',
        'rmsd_cluster.settings',
        'rmsd_cluster.trajectory',
        'rmsd_cluster.visualization',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=['rmsd_cluster_rthook.py'],
    excludes=[
        'customtkinter',       # Linux GUI uses pure tkinter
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
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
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
