"""
rmsd_cluster_rthook.py  —  PyInstaller runtime hook

In windowed (no-console) builds sys.stdout and sys.stderr are None.
tqdm, logging StreamHandlers, and other stdlib code write to them at
import time, which causes AttributeError crashes.  This hook runs
before any application code and installs harmless dummy streams.
"""
import sys
import io

if sys.stdout is None:
    sys.stdout = io.StringIO()
if sys.stderr is None:
    sys.stderr = io.StringIO()
