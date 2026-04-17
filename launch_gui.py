#!/usr/bin/env python
"""Launch the RMSD_Cluster GUI.

Platform-specific GUI selection:
- Linux: Uses pure tkinter with dark theme (gui_tk.py)
- Windows/Mac: Uses CustomTkinter for modern appearance (gui.py)

Usage:
    python launch_gui.py
"""
import sys
import platform

def launch_gui():
    """Launch GUI - tkinter on Linux, customtkinter on Windows/Mac."""
    
    system = platform.system()
    
    if system == 'Linux':
        # Use pure tkinter on Linux
        print(f"Detected {system} - launching with pure tkinter interface...")
        try:
            from rmsd_cluster.gui_tk import launch_gui as launch_tk
            launch_tk()
        except Exception as e:
            print(f"Failed to launch tkinter GUI: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        # Use CustomTkinter on Windows/Mac
        print(f"Detected {system} - launching with CustomTkinter interface...")
        try:
            from rmsd_cluster.gui import launch_gui as launch_ctk
            launch_ctk()
        except Exception as e:
            print(f"Failed to launch CustomTkinter GUI: {e}", file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    launch_gui()

