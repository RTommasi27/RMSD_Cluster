"""
gui.py - CustomTkinter GUI for RMSD_Cluster.

A modern, dark-themed graphical interface that exposes the full
RMSD_Cluster pipeline:

  - File selection (PSF, DCD, cached matrix)
  - Atom selection & alignment options
  - Clustering method & parameters
  - Parallelisation settings
  - Output configuration
  - Live log console
  - Integrated results/plot viewer
"""

import io
import logging
import os
import queue
import threading
import traceback
from pathlib import Path
from typing import Optional

import tkinter as tk
import customtkinter as ctk
from tkinter import filedialog, messagebox

from . import settings

# ---------------------------------------------------------------------------
# Appearance
# ---------------------------------------------------------------------------
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# ---------------------------------------------------------------------------
# Logging handler that pushes records into a thread-safe queue
# ---------------------------------------------------------------------------

class QueueHandler(logging.Handler):
    """Send log records to a queue (consumed by the GUI thread)."""

    def __init__(self, log_queue: queue.Queue):
        super().__init__()
        self.log_queue = log_queue

    def emit(self, record: logging.LogRecord):
        try:
            self.log_queue.put_nowait(self.format(record))
        except queue.Full:
            pass


# ===================================================================
# Main application window
# ===================================================================

class RMSDClusterApp(ctk.CTk):
    """Top-level GUI window."""

    def __init__(self):
        super().__init__()
        self.title("RMSD_Cluster — MD Trajectory Clustering")

        # Compute scale factor from screen resolution before building any widgets
        self.update_idletasks()
        _sw = self.winfo_screenwidth()
        _sh = self.winfo_screenheight()
        _wh = int(_sh * 0.9)
        _ww = min(_sw - 80, int(_wh * 1.45))
        self._scale = min(0.95, max(0.65, (_wh - 56) / 1000))
        self._default_geo = f"{_ww}x{_wh}+{(_sw - _ww) // 2}+{max(0, (_sh - _wh) // 2)}"

        self._apply_geometry()
        self.minsize(780, 560)

        self._geo_save_id = None  # debounce token for geometry saves
        self.bind("<Configure>", self._on_configure)

        # State
        self._running = False
        self._log_queue: queue.Queue = queue.Queue(maxsize=5000)
        self._result = None          # ClusterResult after run
        self._output_dir: str = ""   # last output dir

        # Dendrogram review state (used to pause the pipeline thread)
        self._dendrogram_resume_event = threading.Event()
        self._pending_Z: Optional[object] = None   # linkage matrix from bg thread
        self._pending_auto_k: int = 20
        self._user_n_clusters: Optional[int] = None
        self._updating_dendro_fields: bool = False   # prevents re-entrant sync
        self._preview_running: bool = False          # prevents re-entrant preview

        # Plots-ready review state (pauses pipeline before export)
        self._plots_resume_event = threading.Event()
        self._plots_decision: Optional[dict] = None
        self._review_phase: str = "idle"          # "idle" | "dendrogram" | "export"
        self._current_plot_name: str = ""         # tracks the last plot shown
        self._recluster_target_plot: str = ""     # plot to restore after a recluster
        self._resize_after_id: Optional[str] = None   # debounce token for image resize
        self._last_rendered_size: tuple = (0, 0)      # (w, h) of last rendered thumbnail

        # Layout: row 0 = sidebar+content, row 1 = status bar
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._build_sidebar()
        self._build_content()
        self._build_status_bar()

        # Start log polling
        self._poll_log_queue()

    # ---------------------------------------------------------------
    # Scale helpers
    # ---------------------------------------------------------------
    def _fs(self, base: int) -> int:
        """Scale a font size."""
        return max(8, round(base * self._scale))

    def _pd(self, base: int) -> int:
        """Scale a padding value."""
        return max(0, round(base * self._scale))

    def _ht(self, base: int) -> int:
        """Scale a widget height."""
        return max(10, round(base * self._scale))

    def _apply_geometry(self):
        """Apply saved geometry, or centre the computed default size on screen."""
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        saved = settings.get_window_geometry()
        if saved:
            try:
                size, pos = saved.split("+", 1)
                ww, wh = (int(v) for v in size.split("x"))
                wx, wy = (int(v) for v in pos.split("+"))
                wx = max(0, min(wx, sw - 100))
                wy = max(0, min(wy, sh - 100))
                ww = max(780, min(ww, sw))
                wh = max(560, min(wh, sh))
                self.geometry(f"{ww}x{wh}+{wx}+{wy}")
                return
            except Exception:
                pass
        self.geometry(self._default_geo)

    def _on_configure(self, event):
        """Debounce geometry saves so we only write after the user stops resizing."""
        if event.widget is not self:
            return
        if self._geo_save_id is not None:
            self.after_cancel(self._geo_save_id)
        self._geo_save_id = self.after(500, self._save_geometry)

    def _save_geometry(self):
        self._geo_save_id = None
        settings.save_window_geometry(self.geometry())

    # ---------------------------------------------------------------
    # Sidebar (navigation)
    # ---------------------------------------------------------------
    def _build_sidebar(self):
        self.sidebar = ctk.CTkFrame(self, width=self._ht(180), corner_radius=0)
        self.sidebar.grid(row=0, column=0, sticky="nswe")
        self.sidebar.grid_rowconfigure(6, weight=1)

        logo = ctk.CTkLabel(
            self.sidebar, text="RMSD_Cluster",
            font=ctk.CTkFont(size=self._fs(22), weight="bold"),
        )
        logo.grid(row=0, column=0, padx=self._pd(20), pady=(self._pd(16), self._pd(4)))

        subtitle = ctk.CTkLabel(
            self.sidebar, text="MD Clustering GUI",
            font=ctk.CTkFont(size=self._fs(12)),
            text_color="gray60",
        )
        subtitle.grid(row=1, column=0, padx=self._pd(20), pady=(0, self._pd(16)))

        # Nav buttons — consolidated to 3 tabs
        self._nav_buttons = {}
        tabs = [
            ("Setup", "setup"),
            ("Log Console", "log"),
            ("Results", "results"),
        ]
        for i, (label, key) in enumerate(tabs):
            btn = ctk.CTkButton(
                self.sidebar, text=label, height=self._ht(36),
                font=ctk.CTkFont(size=self._fs(13)),
                command=lambda k=key: self._show_tab(k),
                fg_color="transparent",
                text_color=("gray10", "gray90"),
                hover_color=("gray70", "gray30"),
                anchor="w",
            )
            btn.grid(row=i + 2, column=0, padx=self._pd(10), pady=self._pd(2), sticky="ew")
            self._nav_buttons[key] = btn

        # Run / Stop button at the bottom
        self.run_btn = ctk.CTkButton(
            self.sidebar, text="▶  Run Pipeline", height=self._ht(42),
            font=ctk.CTkFont(size=self._fs(14), weight="bold"),
            fg_color=("#2fa572", "#2fa572"),
            hover_color=("#248a5e", "#248a5e"),
            command=self._on_run,
        )
        self.run_btn.grid(row=7, column=0, padx=self._pd(14), pady=(self._pd(4), self._pd(8)), sticky="ew")

        # Appearance toggle
        self.appearance = ctk.CTkOptionMenu(
            self.sidebar,
            values=["Dark", "Light", "System"],
            font=ctk.CTkFont(size=self._fs(12)),
            command=lambda v: ctk.set_appearance_mode(v.lower()),
        )
        self.appearance.grid(row=8, column=0, padx=self._pd(14), pady=(0, self._pd(14)), sticky="ew")

    # ---------------------------------------------------------------
    # Status bar (bottom of window, outside tabs)
    # ---------------------------------------------------------------
    def _build_status_bar(self):
        self._status_bar = ctk.CTkFrame(self, height=self._ht(36), corner_radius=0)
        self._status_bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        self._status_bar.grid_columnconfigure(1, weight=1)

        self._status_label = ctk.CTkLabel(
            self._status_bar, text="Ready",
            font=ctk.CTkFont(size=self._fs(12)),
            text_color="gray60",
            width=280, anchor="w",
        )
        self._status_label.grid(row=0, column=0, padx=(self._pd(12), self._pd(8)), pady=self._pd(6))

        self._status_progress = ctk.CTkProgressBar(
            self._status_bar, mode="determinate",
        )
        self._status_progress.set(0)
        self._status_progress.grid(row=0, column=1, padx=(0, self._pd(12)), pady=self._pd(8), sticky="ew")

    def _update_status_bar(self, step: str, fraction: float):
        """Update the global status bar. Must be called from the main thread."""
        self._status_label.configure(text=step)
        self._status_progress.set(max(0.0, min(1.0, fraction)))

    # ---------------------------------------------------------------
    # Content area (tabbed frames)
    # ---------------------------------------------------------------
    def _build_content(self):
        self.content = ctk.CTkFrame(self, corner_radius=8)
        self.content.grid(row=0, column=1, padx=self._pd(10), pady=self._pd(10), sticky="nswe")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)

        self._tabs = {}
        self._build_setup_tab()
        self._build_log_tab()
        self._build_results_tab()

        self._show_tab("setup")

    def _show_tab(self, key: str):
        for k, frame in self._tabs.items():
            frame.grid_forget()
        self._tabs[key].grid(row=0, column=0, sticky="nswe", padx=self._pd(6), pady=self._pd(6))
        # Highlight active nav button
        for k, btn in self._nav_buttons.items():
            if k == key:
                btn.configure(fg_color=("gray75", "gray25"))
            else:
                btn.configure(fg_color="transparent")

    # ===============================================================
    # TAB: Setup (Input + Parameters + Output — all in one)
    # ===============================================================
    def _build_setup_tab(self):
        # Plain CTkFrame (not scrollable) — scaled content fits without scrolling
        frame = ctk.CTkFrame(self.content)
        self._tabs["setup"] = frame
        frame.grid_columnconfigure(1, weight=1)

        py0 = (self._pd(10), self._pd(2))   # section-header vertical padding
        py1 = (self._pd(5), self._pd(2))    # first row after header
        py  = self._pd(2)                   # regular row padding
        px  = self._pd(8)
        bw  = self._ht(90)                  # browse button width
        rw  = self._ht(80)                  # recent button width

        lf  = ctk.CTkFont(size=self._fs(12))
        sf  = ctk.CTkFont(size=self._fs(14), weight="bold")

        # -----------------------------------------------------------
        # Section: Topology & Trajectory
        # -----------------------------------------------------------
        self._section_label(frame, "Topology & Trajectory", row=0, font=sf)

        ctk.CTkLabel(frame, text="PSF file:", font=lf).grid(
            row=1, column=0, sticky="w", padx=px, pady=py1)
        self.psf_var = ctk.StringVar()
        ctk.CTkEntry(frame, textvariable=self.psf_var, font=lf,
                     placeholder_text="path/to/system.psf").grid(
            row=1, column=1, padx=self._pd(4), pady=py1, sticky="ew")
        ctk.CTkButton(frame, text="Browse…", width=bw, font=lf,
                      command=self._browse_psf).grid(row=1, column=2, padx=self._pd(4), pady=py1)
        self._psf_recent_btn = ctk.CTkButton(
            frame, text="Recent ▾", width=rw, font=lf,
            fg_color="transparent", border_color=("gray60", "gray50"), border_width=1,
            command=lambda: self._show_recent_input_menu(self._psf_recent_btn, self.psf_var),
        )
        self._psf_recent_btn.grid(row=1, column=3, padx=(0, self._pd(4)), pady=py1)

        ctk.CTkLabel(frame, text="DCD file(s):", font=lf).grid(
            row=2, column=0, sticky="w", padx=px, pady=py)
        self.dcd_var = ctk.StringVar()
        ctk.CTkEntry(frame, textvariable=self.dcd_var, font=lf,
                     placeholder_text="traj1.dcd; traj2.dcd; …").grid(
            row=2, column=1, padx=self._pd(4), pady=py, sticky="ew")
        ctk.CTkButton(frame, text="Browse…", width=bw, font=lf,
                      command=self._browse_dcd).grid(row=2, column=2, padx=self._pd(4), pady=py)
        self._dcd_recent_btn = ctk.CTkButton(
            frame, text="Recent ▾", width=rw, font=lf,
            fg_color="transparent", border_color=("gray60", "gray50"), border_width=1,
            command=lambda: self._show_recent_input_menu(self._dcd_recent_btn, self.dcd_var),
        )
        self._dcd_recent_btn.grid(row=2, column=3, padx=(0, self._pd(4)), pady=py)

        # -----------------------------------------------------------
        # Section: Pre-computed Matrix (optional)
        # -----------------------------------------------------------
        self._section_label(frame, "Pre-computed Matrix (optional)", row=3, font=sf)

        ctk.CTkLabel(frame, text="Load matrix:", font=lf).grid(
            row=4, column=0, sticky="w", padx=px, pady=py)
        self.matrix_var = ctk.StringVar()
        ctk.CTkEntry(frame, textvariable=self.matrix_var, font=lf,
                     placeholder_text="rmsd_matrix.npy (skips trajectory loading)").grid(
            row=4, column=1, padx=self._pd(4), pady=py, sticky="ew")
        ctk.CTkButton(frame, text="Browse…", width=bw, font=lf,
                      command=self._browse_matrix).grid(row=4, column=2, padx=self._pd(4), pady=py)

        # -----------------------------------------------------------
        # Section: Atom Selection & Alignment
        # -----------------------------------------------------------
        self._section_label(frame, "Atom Selection & Alignment", row=5, font=sf)

        ctk.CTkLabel(frame, text="Atom selection:", font=lf).grid(
            row=6, column=0, sticky="w", padx=px, pady=py)
        self.atom_sel_var = ctk.StringVar(value="name CA")
        ctk.CTkOptionMenu(
            frame, variable=self.atom_sel_var, width=260, font=lf,
            values=["name CA", "all and not solvent", "backbone", "protein and not name H*", "all"],
        ).grid(row=6, column=1, padx=self._pd(4), pady=py, sticky="w")

        ctk.CTkLabel(frame, text="Stride:", font=lf).grid(
            row=7, column=0, sticky="w", padx=px, pady=py)
        self.stride_var = ctk.StringVar(value="1")
        ctk.CTkEntry(frame, textvariable=self.stride_var, width=100, font=lf).grid(
            row=7, column=1, padx=self._pd(4), pady=py, sticky="w")

        ctk.CTkLabel(frame, text="Reference frame:", font=lf).grid(
            row=8, column=0, sticky="w", padx=px, pady=py)
        self.ref_frame_var = ctk.StringVar(value="0")
        ctk.CTkEntry(frame, textvariable=self.ref_frame_var, width=100, font=lf).grid(
            row=8, column=1, padx=self._pd(4), pady=py, sticky="w")

        atom_hint = self._hint_label(
            frame,
            'Tip: "name CA" is fastest and captures backbone fold.  '
            '"backbone" adds N/C/O for more detail.',
        )
        atom_hint.grid(row=9, column=0, columnspan=4, padx=self._pd(12), pady=(py, self._pd(4)), sticky="w")

        # -----------------------------------------------------------
        # Section: Clustering
        # -----------------------------------------------------------
        self._section_label(frame, "Clustering", row=10, font=sf)

        ctk.CTkLabel(frame, text="Method:", font=lf).grid(
            row=11, column=0, sticky="w", padx=px, pady=py1)
        self.method_var = ctk.StringVar(value="agglomerative")
        ctk.CTkOptionMenu(
            frame, variable=self.method_var, width=220, font=lf,
            values=["agglomerative", "dbscan", "kmedoids"],
            command=self._on_method_change,
        ).grid(row=11, column=1, padx=self._pd(4), pady=py1, sticky="w")

        # n_clusters (agglomerative + kmedoids)
        self.nclust_label = ctk.CTkLabel(frame, text="Number of clusters:", font=lf)
        self.nclust_label.grid(row=12, column=0, sticky="w", padx=px, pady=py)
        self.n_clusters_var = ctk.StringVar(value="20")
        self.nclust_entry = ctk.CTkEntry(frame, textvariable=self.n_clusters_var, width=100, font=lf)
        self.nclust_entry.grid(row=12, column=1, padx=self._pd(4), pady=py, sticky="w")

        # Auto-detect from dendrogram (agglomerative only)
        self.auto_k_var = ctk.BooleanVar(value=True)
        self.auto_k_check = ctk.CTkCheckBox(
            frame,
            text="Auto-detect from dendrogram gap",
            font=lf,
            variable=self.auto_k_var,
            command=self._on_auto_k_toggle,
        )
        self.auto_k_check.grid(row=13, column=1, columnspan=2, padx=self._pd(4), pady=py, sticky="w")

        # linkage (agglomerative only)
        self.linkage_label = ctk.CTkLabel(frame, text="Linkage:", font=lf)
        self.linkage_label.grid(row=14, column=0, sticky="w", padx=px, pady=py)
        self.linkage_var = ctk.StringVar(value="average")
        self.linkage_menu = ctk.CTkOptionMenu(
            frame, variable=self.linkage_var, width=160, font=lf,
            values=["average", "complete", "single", "weighted"],
        )
        self.linkage_menu.grid(row=14, column=1, padx=self._pd(4), pady=py, sticky="w")

        # eps (dbscan)
        self.eps_label = ctk.CTkLabel(frame, text="Eps (Å):", font=lf)
        self.eps_label.grid(row=15, column=0, sticky="w", padx=px, pady=py)
        self.eps_var = ctk.StringVar(value="")
        self.eps_entry = ctk.CTkEntry(frame, textvariable=self.eps_var, width=100, font=lf,
                                      placeholder_text="auto")
        self.eps_entry.grid(row=15, column=1, padx=self._pd(4), pady=py, sticky="w")

        # min_samples (dbscan)
        self.minsamp_label = ctk.CTkLabel(frame, text="Min samples:", font=lf)
        self.minsamp_label.grid(row=16, column=0, sticky="w", padx=px, pady=py)
        self.min_samples_var = ctk.StringVar(value="10")
        self.minsamp_entry = ctk.CTkEntry(frame, textvariable=self.min_samples_var, width=100, font=lf)
        self.minsamp_entry.grid(row=16, column=1, padx=self._pd(4), pady=py, sticky="w")

        # kmedoids restarts
        self.kmed_label = ctk.CTkLabel(frame, text="K-Medoids restarts:", font=lf)
        self.kmed_label.grid(row=17, column=0, sticky="w", padx=px, pady=py)
        self.kmed_restarts_var = ctk.StringVar(value="5")
        self.kmed_entry = ctk.CTkEntry(frame, textvariable=self.kmed_restarts_var, width=100, font=lf)
        self.kmed_entry.grid(row=17, column=1, padx=self._pd(4), pady=py, sticky="w")

        # Method hint
        self.method_hint = self._hint_label(frame, "")
        self.method_hint.grid(row=18, column=0, columnspan=4, padx=self._pd(12), pady=(self._pd(4), py), sticky="w")

        # -----------------------------------------------------------
        # Section: Parallelisation
        # -----------------------------------------------------------
        self._section_label(frame, "Parallelisation", row=19, font=sf)

        ctk.CTkLabel(frame, text="CPUs:", font=lf).grid(
            row=20, column=0, sticky="w", padx=px, pady=py)
        max_cpus = os.cpu_count() or 1
        self.n_cpus_var = ctk.StringVar(value=str(max_cpus))
        cpu_frame = ctk.CTkFrame(frame, fg_color="transparent")
        cpu_frame.grid(row=20, column=1, padx=self._pd(4), pady=py, sticky="ew")
        cpu_frame.grid_columnconfigure(0, weight=1)
        self.cpu_slider = ctk.CTkSlider(
            cpu_frame, from_=1, to=max_cpus, number_of_steps=max(max_cpus - 1, 1),
            command=self._on_cpu_slider,
        )
        self.cpu_slider.set(max_cpus)
        self.cpu_slider.grid(row=0, column=0, padx=(0, self._pd(8)), sticky="ew")
        self.cpu_label_val = ctk.CTkLabel(cpu_frame, text=str(max_cpus), width=40, font=lf)
        self.cpu_label_val.grid(row=0, column=1)

        ctk.CTkLabel(frame, text="Chunk size:", font=lf).grid(
            row=21, column=0, sticky="w", padx=px, pady=py)
        self.chunk_var = ctk.StringVar(value="")
        ctk.CTkEntry(frame, textvariable=self.chunk_var, width=100, font=lf,
                     placeholder_text="auto").grid(row=21, column=1, padx=self._pd(4), pady=py, sticky="w")

        # -----------------------------------------------------------
        # Section: Output
        # -----------------------------------------------------------
        self._section_label(frame, "Output", row=22, font=sf)

        ctk.CTkLabel(frame, text="Output directory:", font=lf).grid(
            row=23, column=0, sticky="w", padx=px, pady=py1)
        self.outdir_var = ctk.StringVar(value="cluster_results")
        ctk.CTkEntry(frame, textvariable=self.outdir_var, font=lf).grid(
            row=23, column=1, padx=self._pd(4), pady=py1, sticky="ew")
        ctk.CTkButton(frame, text="Browse…", width=bw, font=lf,
                      command=self._browse_outdir).grid(row=23, column=2, padx=self._pd(4), pady=py1)
        self._outdir_recent_btn = ctk.CTkButton(
            frame, text="Recent ▾", width=rw, font=lf,
            fg_color="transparent", border_color=("gray60", "gray50"), border_width=1,
            command=lambda: self._show_recent_output_menu(self._outdir_recent_btn),
        )
        self._outdir_recent_btn.grid(row=23, column=3, padx=(0, self._pd(4)), pady=py1)

        ctk.CTkLabel(frame, text="PDB write selection:", font=lf).grid(
            row=24, column=0, sticky="w", padx=px, pady=py)
        self.write_sel_var = ctk.StringVar(value="auto (protein + ligands)")
        ctk.CTkOptionMenu(
            frame, variable=self.write_sel_var, width=220, font=lf,
            values=[
                "auto (protein + ligands)",
                "not resname WAT HOH TIP3 SOL H2O",
                "protein",
                "all",
                "protein and not name H*",
            ],
        ).grid(row=24, column=1, padx=self._pd(4), pady=py, sticky="w")

        ctk.CTkLabel(frame, text="Time per frame (ns):", font=lf).grid(
            row=25, column=0, sticky="w", padx=px, pady=py)
        self.time_per_frame_var = ctk.StringVar(value="")
        ctk.CTkEntry(frame, textvariable=self.time_per_frame_var, width=100, font=lf,
                     placeholder_text="optional").grid(row=25, column=1, padx=self._pd(4), pady=py, sticky="w")

        # -----------------------------------------------------------
        # Section: Options
        # -----------------------------------------------------------
        self._section_label(frame, "Options", row=26, font=sf)

        self.save_matrix_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(frame, text="Save RMSD distance matrix (.npy) for re-use",
                        font=lf, variable=self.save_matrix_var).grid(
            row=27, column=0, columnspan=3, padx=self._pd(12), pady=self._pd(4), sticky="w")

        self.gen_plots_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(frame, text="Generate visualisation plots (PCA, dendrogram, timeline, …)",
                        font=lf, variable=self.gen_plots_var).grid(
            row=28, column=0, columnspan=3, padx=self._pd(12), pady=self._pd(4), sticky="w")

        self.verbose_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(frame, text="Verbose logging (DEBUG level)",
                        font=lf, variable=self.verbose_var).grid(
            row=29, column=0, columnspan=3, padx=self._pd(12), pady=(self._pd(4), self._pd(12)), sticky="w")

        # Spacer row so the content doesn't stretch awkwardly when the window is tall
        frame.grid_rowconfigure(30, weight=1)

        # Apply initial method visibility
        self._on_method_change("agglomerative")

    # ===============================================================
    # TAB: Log Console
    # ===============================================================
    def _build_log_tab(self):
        frame = ctk.CTkFrame(self.content)
        self._tabs["log"] = frame
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(frame, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=self._pd(4), pady=(self._pd(4), 0))
        ctk.CTkLabel(header, text="Pipeline Log",
                     font=ctk.CTkFont(size=self._fs(14), weight="bold")).pack(side="left", padx=self._pd(8))
        ctk.CTkButton(header, text="Clear", width=self._ht(60), font=ctk.CTkFont(size=self._fs(12)),
                      command=self._clear_log).pack(side="right", padx=self._pd(8))

        self.log_text = ctk.CTkTextbox(
            frame, font=ctk.CTkFont(family="Consolas", size=self._fs(12)),
            state="disabled")
        self.log_text.grid(row=1, column=0, sticky="nsew", padx=self._pd(6), pady=self._pd(6))

    # ===============================================================
    # TAB: Results Viewer
    # ===============================================================
    def _build_results_tab(self):
        frame = ctk.CTkFrame(self.content)
        self._tabs["results"] = frame
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(2, weight=1)   # row 2 = image (row 1 = review banner)

        topbar = ctk.CTkFrame(frame, fg_color="transparent")
        topbar.grid(row=0, column=0, sticky="ew", padx=self._pd(4), pady=self._pd(4))

        ctk.CTkLabel(topbar, text="View plot:",
                     font=ctk.CTkFont(size=self._fs(13))).pack(side="left", padx=self._pd(8))
        self.plot_selector = ctk.CTkOptionMenu(
            topbar, width=260,
            font=ctk.CTkFont(size=self._fs(12)),
            values=["(run pipeline first)"],
            command=self._on_plot_selected,
        )
        self.plot_selector.pack(side="left", padx=self._pd(4))

        ctk.CTkButton(topbar, text="Open output folder", width=self._ht(140),
                      font=ctk.CTkFont(size=self._fs(12)),
                      command=self._open_output_folder).pack(side="right", padx=self._pd(8))
        ctk.CTkButton(topbar, text="Refresh", width=self._ht(80),
                      font=ctk.CTkFont(size=self._fs(12)),
                      command=self._refresh_results).pack(side="right", padx=self._pd(4))

        # --- Dendrogram review banner (row 1, hidden until needed) ----------
        self._review_banner = ctk.CTkFrame(
            frame, corner_radius=8,
            fg_color=("#1e3a2f", "#1e3a2f"),
            border_color=("#2fa572", "#2fa572"), border_width=1,
        )
        # col 4 is a spacer so the buttons stay right-aligned
        self._review_banner.grid_columnconfigure(4, weight=1)
        # (not gridded yet — shown by _show_dendrogram_review)

        self._review_banner_label = ctk.CTkLabel(
            self._review_banner,
            text="Dendrogram ready — set clusters or RMSD threshold, then click Continue",
            font=ctk.CTkFont(size=self._fs(13), weight="bold"),
            text_color=("#a8d5b5", "#a8d5b5"),
        )
        self._review_banner_label.grid(
            row=0, column=0, columnspan=7,
            padx=self._pd(14), pady=(self._pd(8), self._pd(4)), sticky="w")

        ctk.CTkLabel(
            self._review_banner, text="Clusters:",
            font=ctk.CTkFont(size=self._fs(12)),
        ).grid(row=1, column=0, padx=(self._pd(14), self._pd(2)), pady=(self._pd(4), self._pd(8)), sticky="w")

        self.dendro_n_entry = ctk.CTkEntry(
            self._review_banner, width=72,
            font=ctk.CTkFont(size=self._fs(12)),
        )
        self.dendro_n_entry.grid(row=1, column=1, padx=(0, self._pd(10)), pady=(self._pd(4), self._pd(8)), sticky="w")
        self.dendro_n_entry.bind("<Return>", lambda *_: self._on_n_entry_return())
        self.dendro_n_entry.bind("<FocusOut>", lambda *_: self._on_n_clusters_changed())

        ctk.CTkLabel(
            self._review_banner, text="RMSD threshold (Å):",
            font=ctk.CTkFont(size=self._fs(12)),
        ).grid(row=1, column=2, padx=(0, self._pd(2)), pady=(self._pd(4), self._pd(8)), sticky="w")

        self.dendro_rmsd_entry = ctk.CTkEntry(
            self._review_banner, width=90,
            font=ctk.CTkFont(size=self._fs(12)),
        )
        self.dendro_rmsd_entry.grid(row=1, column=3, padx=(0, self._pd(10)), pady=(self._pd(4), self._pd(8)), sticky="w")
        self.dendro_rmsd_entry.bind("<Return>", lambda *_: self._on_rmsd_entry_return())
        self.dendro_rmsd_entry.bind("<FocusOut>", lambda *_: self._on_rmsd_changed())

        # col 4: spacer
        ctk.CTkFrame(self._review_banner, fg_color="transparent").grid(
            row=1, column=4, sticky="ew")

        self._regen_btn = ctk.CTkButton(
            self._review_banner, text="Regenerate plots", width=self._ht(140),
            command=self._on_unified_regenerate,
            fg_color="transparent",
            border_color=("gray60", "gray50"), border_width=1,
            font=ctk.CTkFont(size=self._fs(12)),
            state="disabled",
        )
        self._regen_btn.grid(row=1, column=5, padx=self._pd(8), pady=(self._pd(4), self._pd(8)))

        self._continue_btn = ctk.CTkButton(
            self._review_banner, text="Continue  →", width=self._ht(160),
            command=self._on_unified_continue,
            fg_color=("#2fa572", "#2fa572"),
            hover_color=("#248a5e", "#248a5e"),
            font=ctk.CTkFont(size=self._fs(13), weight="bold"),
        )
        self._continue_btn.grid(row=1, column=6, padx=(self._pd(4), self._pd(14)), pady=(self._pd(4), self._pd(8)))

        # --- Image viewer (row 2) -------------------------------------------
        self.image_label = ctk.CTkLabel(frame,
                                        text="Run the pipeline to see results here.",
                                        font=ctk.CTkFont(size=self._fs(14)))
        self.image_label.grid(row=2, column=0, sticky="nsew", padx=self._pd(10), pady=self._pd(10))
        self.image_label.bind("<Configure>", self._on_results_resize)

        self.summary_text = ctk.CTkTextbox(
            frame, height=self._ht(110),
            font=ctk.CTkFont(family="Consolas", size=self._fs(11)),
            state="disabled")
        self.summary_text.grid(row=3, column=0, sticky="ew", padx=self._pd(10), pady=(0, self._pd(10)))


    # ---------------------------------------------------------------
    # Helpers for section/hint labels (use instance for scaling)
    # ---------------------------------------------------------------
    def _section_label(self, parent, text: str, row: int,
                       font: Optional[ctk.CTkFont] = None):
        if font is None:
            font = ctk.CTkFont(size=self._fs(14), weight="bold")
        lbl = ctk.CTkLabel(parent, text=text, font=font)
        lbl.grid(row=row, column=0, columnspan=3, padx=self._pd(8),
                 pady=(self._pd(10), self._pd(2)), sticky="w")

    def _hint_label(self, parent, text: str) -> ctk.CTkLabel:
        # NOTE: Do NOT bind <Configure> on CTkLabel to update wraplength dynamically.
        # CTkLabel.configure(wraplength=...) can cause infinite resize oscillation.
        return ctk.CTkLabel(
            parent, text=text,
            text_color="gray50",
            font=ctk.CTkFont(size=self._fs(11)),
            wraplength=400, justify="left",
        )

    # ---------------------------------------------------------------
    # File browsing callbacks
    # ---------------------------------------------------------------
    def _browse_psf(self):
        recent_dirs = settings.get_recent_input_dirs()
        path = filedialog.askopenfilename(
            title="Select PSF topology file",
            filetypes=[("PSF files", "*.psf"), ("All files", "*.*")],
            initialdir=recent_dirs[0] if recent_dirs else "",
        )
        if path:
            self.psf_var.set(path)
            settings.add_recent_input_dir(str(Path(path).parent))

    def _browse_dcd(self):
        recent_dirs = settings.get_recent_input_dirs()
        paths = filedialog.askopenfilenames(
            title="Select DCD trajectory file(s)",
            filetypes=[("DCD files", "*.dcd"), ("All files", "*.*")],
            initialdir=recent_dirs[0] if recent_dirs else "",
        )
        if paths:
            self.dcd_var.set("; ".join(paths))
            settings.add_recent_input_dir(str(Path(paths[0]).parent))

    def _browse_matrix(self):
        recent_dirs = settings.get_recent_input_dirs()
        path = filedialog.askopenfilename(
            title="Select cached RMSD matrix",
            filetypes=[("NumPy arrays", "*.npy"), ("All files", "*.*")],
            initialdir=recent_dirs[0] if recent_dirs else "",
        )
        if path:
            self.matrix_var.set(path)
            settings.add_recent_input_dir(str(Path(path).parent))

    def _browse_outdir(self):
        recent_dirs = settings.get_recent_output_dirs()
        path = filedialog.askdirectory(
            title="Select output directory",
            initialdir=recent_dirs[0] if recent_dirs else "",
        )
        if path:
            self.outdir_var.set(path)
            settings.add_recent_output_dir(path)

    # ---------------------------------------------------------------
    # Parameter visibility toggles
    # ---------------------------------------------------------------
    def _on_method_change(self, method: str):
        if method == "agglomerative":
            self.nclust_label.grid()
            self.nclust_entry.grid()
            self.auto_k_check.grid()
            self._on_auto_k_toggle()       # respect current checkbox state
            self.linkage_label.grid()
            self.linkage_menu.grid()
            self.eps_label.grid_remove()
            self.eps_entry.grid_remove()
            self.minsamp_label.grid_remove()
            self.minsamp_entry.grid_remove()
            self.kmed_label.grid_remove()
            self.kmed_entry.grid_remove()
        elif method == "dbscan":
            self.nclust_label.grid_remove()
            self.nclust_entry.grid_remove()
            self.auto_k_check.grid_remove()
            self.linkage_label.grid_remove()
            self.linkage_menu.grid_remove()
            self.eps_label.grid()
            self.eps_entry.grid()
            self.minsamp_label.grid()
            self.minsamp_entry.grid()
            self.kmed_label.grid_remove()
            self.kmed_entry.grid_remove()
        elif method == "kmedoids":
            self.nclust_label.grid()
            self.nclust_entry.grid()
            self.nclust_entry.configure(state="normal")
            self.auto_k_check.grid_remove()
            self.linkage_label.grid_remove()
            self.linkage_menu.grid_remove()
            self.eps_label.grid_remove()
            self.eps_entry.grid_remove()
            self.minsamp_label.grid_remove()
            self.minsamp_entry.grid_remove()
            self.kmed_label.grid()
            self.kmed_entry.grid()

        hints = {
            "agglomerative": (
                "Hierarchical clustering with dendrogram. Recommended for MD trajectories. "
                "Auto-detect uses the largest gap between consecutive merge distances in the "
                "linkage tree (may be ambiguous on continuous RMSD landscapes)."
            ),
            "dbscan": (
                "Density-based. Auto-detects cluster count. Note: may find only 1 cluster "
                "on continuously connected RMSD data — consider agglomerative if so. "
                "Leave Eps empty for automatic estimation."
            ),
            "kmedoids": "Centroids are guaranteed real frames — ideal for pocket analysis.",
        }
        self.method_hint.configure(text=hints.get(method, ""))

    def _on_auto_k_toggle(self):
        """Enable/disable the n_clusters entry based on the auto-detect checkbox."""
        if self.auto_k_var.get():
            self.nclust_entry.configure(state="disabled",
                                        placeholder_text="determined automatically")
        else:
            self.nclust_entry.configure(state="normal", placeholder_text="")

    def _on_cpu_slider(self, value):
        n = int(value)
        self.n_cpus_var.set(str(n))
        self.cpu_label_val.configure(text=str(n))

    # ---------------------------------------------------------------
    # Log helpers
    # ---------------------------------------------------------------
    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _append_log(self, text: str):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _poll_log_queue(self):
        """Drain the log queue and append to the textbox (called from main thread)."""
        batch = []
        try:
            while True:
                batch.append(self._log_queue.get_nowait())
        except queue.Empty:
            pass
        if batch:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", "\n".join(batch) + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        self.after(100, self._poll_log_queue)

    # ---------------------------------------------------------------
    # Run pipeline
    # ---------------------------------------------------------------
    def _on_run(self):
        if self._running:
            messagebox.showwarning("Busy", "Pipeline is already running.")
            return

        argv = self._build_argv()
        if argv is None:
            return  # validation failed

        self._running = True
        self._update_status_bar("Starting …", 0.0)
        self.run_btn.configure(text="⏳  Running…", fg_color=("gray50", "gray50"), state="disabled")
        self._show_tab("log")
        self._clear_log()

        thread = threading.Thread(target=self._run_pipeline, args=(argv,), daemon=True)
        thread.start()

    def _build_argv(self):
        """Translate GUI fields to a list[str] matching rmsd_cluster.cli.main(argv)."""
        argv = []

        matrix_path = self.matrix_var.get().strip()
        psf_path = self.psf_var.get().strip()
        dcd_str = self.dcd_var.get().strip()

        if matrix_path:
            argv += ["--load-matrix", matrix_path]
        elif psf_path and dcd_str:
            argv += ["--psf", psf_path]
            argv.append("--dcd")
            for p in dcd_str.split(";"):
                p = p.strip()
                if p:
                    argv.append(p)
        else:
            messagebox.showerror(
                "Missing input",
                "Provide PSF + DCD files, or a cached RMSD matrix.",
            )
            return None

        argv += ["--atom-selection", self.atom_sel_var.get()]

        stride = self.stride_var.get().strip()
        if stride and stride != "1":
            argv += ["--stride", stride]

        ref = self.ref_frame_var.get().strip()
        if ref and ref != "0":
            argv += ["--ref-frame", ref]

        method = self.method_var.get()
        argv += ["--method", method]

        if method in ("agglomerative", "kmedoids"):
            if method == "agglomerative" and self.auto_k_var.get():
                argv.append("--auto-k")
            else:
                argv += ["--n-clusters", self.n_clusters_var.get().strip()]

        if method == "agglomerative":
            argv += ["--linkage", self.linkage_var.get()]
        if method == "dbscan":
            eps_val = self.eps_var.get().strip()
            if eps_val:
                argv += ["--eps", eps_val]
            argv += ["--min-samples", self.min_samples_var.get().strip()]
        if method == "kmedoids":
            argv += ["--kmedoids-restarts", self.kmed_restarts_var.get().strip()]

        argv += ["--n-cpus", self.n_cpus_var.get()]

        chunk = self.chunk_var.get().strip()
        if chunk:
            argv += ["--chunk-size", chunk]

        outdir = self.outdir_var.get().strip() or "cluster_results"
        argv += ["--output-dir", outdir]
        write_sel = self.write_sel_var.get()
        if write_sel != "auto (protein + ligands)":
            argv += ["--write-selection", write_sel]

        tpf = self.time_per_frame_var.get().strip()
        if tpf:
            argv += ["--time-per-frame", tpf]

        if self.save_matrix_var.get():
            argv.append("--save-matrix")
        if not self.gen_plots_var.get():
            argv.append("--no-plots")
        if self.verbose_var.get():
            argv.append("-v")

        return argv

    def _format_argv_for_log(self, argv: list) -> str:
        """Format pipeline arguments into a readable log block.

        DCD files are laid out in up to 3 columns based on path length.
        """
        lines = ["[GUI] Starting pipeline:"]
        i = 0
        while i < len(argv):
            arg = argv[i]
            if not arg.startswith("-"):
                i += 1
                continue

            # Collect all values for this flag (until the next flag)
            vals, j = [], i + 1
            while j < len(argv) and not argv[j].startswith("-"):
                vals.append(argv[j])
                j += 1

            if not vals:
                lines.append(f"  {arg}")
            elif arg == "--dcd" and len(vals) > 1:
                lines.append(f"  {arg}:")
                max_len = max(len(v) for v in vals)
                col_w = max_len + 2
                n_cols = max(1, min(3, 96 // col_w))
                for k in range(0, len(vals), n_cols):
                    chunk = vals[k:k + n_cols]
                    lines.append("    " + "  ".join(f"{v:<{max_len}}" for v in chunk).rstrip())
            else:
                lines.append(f"  {arg}  {' '.join(vals)}")

            i = j
        return "\n".join(lines)

    def _run_pipeline(self, argv):
        """Execute the CLI pipeline in a background thread."""
        root_logger = logging.getLogger()
        handler = QueueHandler(self._log_queue)
        handler.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%H:%M:%S"))
        root_logger.addHandler(handler)
        root_logger.setLevel(logging.DEBUG if self.verbose_var.get() else logging.INFO)

        try:
            from .cli import main as cli_main
            self._log_queue.put(self._format_argv_for_log(argv))
            self._output_dir = self.outdir_var.get().strip() or "cluster_results"
            cli_main(
                argv,
                on_progress=self._progress_callback,
                on_dendrogram_ready=self._dendrogram_ready_callback,
                on_plots_ready=self._plots_ready_callback,
            )
            self._log_queue.put("[GUI] ✓ Pipeline completed successfully!")
            self.after(200, self._on_pipeline_done, True)
        except SystemExit:
            self._log_queue.put("[GUI] ✗ Pipeline aborted (argument error).")
            self.after(200, self._on_pipeline_done, False)
        except Exception:
            tb = traceback.format_exc()
            self._log_queue.put(f"[GUI] ✗ Pipeline failed:\n{tb}")
            self.after(200, self._on_pipeline_done, False)
        finally:
            root_logger.removeHandler(handler)

    def _on_pipeline_done(self, success: bool):
        self._running = False
        # Hide the review banner and reset to idle state
        self._review_phase = "idle"
        self._review_banner.grid_remove()
        self._continue_btn.configure(text="Continue  →", state="normal")
        self._regen_btn.configure(state="disabled")
        if success:
            self._update_status_bar("Done", 1.0)
            self._refresh_results()
            self._show_tab("results")
        else:
            self._update_status_bar("Pipeline failed", 0.0)
        self.run_btn.configure(
            text="▶  Run Pipeline",
            fg_color=("#2fa572", "#2fa572"),
            state="normal",
        )

    # ---------------------------------------------------------------
    # Progress & dendrogram review callbacks
    # ---------------------------------------------------------------

    def _progress_callback(self, step: str, fraction: float):
        """Called from background thread — schedules a main-thread GUI update."""
        self.after(0, self._update_status_bar, step, fraction)

    def _dendrogram_ready_callback(self, Z, auto_k: int) -> int:
        """Called from background thread after the linkage matrix is computed.

        Schedules the review panel on the main thread, then blocks until the
        user confirms a cluster count.  Returns the chosen n_clusters.
        """
        self._pending_Z = Z
        self._pending_auto_k = auto_k
        self._dendrogram_resume_event.clear()
        self.after(0, self._show_dendrogram_review)
        self._dendrogram_resume_event.wait()   # blocks background thread
        return self._user_n_clusters

    def _show_dendrogram_review(self):
        """Render the dendrogram and show the review banner (main thread)."""
        import tempfile
        from .visualization import render_dendrogram

        Z = self._pending_Z
        auto_k = self._pending_auto_k
        n = len(Z) + 1   # Z has n-1 rows

        # Render dendrogram with cut line into a temp file
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        tmp.close()
        try:
            render_dendrogram(Z, tmp.name, n, cut_n_clusters=auto_k)
            self._display_plot(Path(tmp.name))
        except Exception as e:
            self.image_label.configure(image=None, text=f"Could not render dendrogram:\n{e}")

        # Pre-fill both fields (clusters and corresponding RMSD threshold)
        self.dendro_n_entry.delete(0, "end")
        self.dendro_n_entry.insert(0, str(auto_k))
        self.dendro_rmsd_entry.configure(state="normal")
        self.dendro_rmsd_entry.delete(0, "end")
        if 2 <= auto_k <= len(Z):
            rmsd_val = float(Z[len(Z) - auto_k, 2])
            self.dendro_rmsd_entry.insert(0, f"{rmsd_val:.4f}")

        # Configure banner for dendrogram-review phase
        self._review_phase = "dendrogram"
        self._review_banner_label.configure(
            text="Dendrogram ready — set clusters or RMSD threshold, then click Continue"
        )
        self._continue_btn.configure(text="Continue  →", state="normal")
        self._regen_btn.configure(state="disabled")

        # Show the review banner at row 1 of the results tab
        self._review_banner.grid(row=1, column=0, padx=self._pd(10), pady=(0, self._pd(4)), sticky="ew")

        self._show_tab("results")
        self._update_status_bar(
            "Review dendrogram — set clusters or RMSD threshold, then click Continue", 0.60
        )

    def _on_dendro_preview(self):
        """Redraw the dendrogram with the current entry value as the cut line."""
        if self._preview_running:
            return
        import tempfile
        from .visualization import render_dendrogram

        try:
            k = int(self.dendro_n_entry.get())
            if k < 1:
                raise ValueError
        except ValueError:
            return

        self._preview_running = True
        try:
            # Show a busy cue and flush it to screen before matplotlib blocks
            self._update_status_bar("Rendering preview …", 0.60)
            self.update()   # pump full message queue so status label and entry both repaint

            Z = self._pending_Z
            n = len(Z) + 1
            tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
            tmp.close()
            try:
                render_dendrogram(Z, tmp.name, n, cut_n_clusters=k, dpi=100)
                self._display_plot(Path(tmp.name))
                self.update()   # pump again so the new image is pushed to the screen
            except Exception as e:
                self.image_label.configure(image=None, text=f"Could not render dendrogram:\n{e}")
            finally:
                self._update_status_bar(
                    "Review dendrogram — set clusters or RMSD threshold, then click Continue",
                    0.60,
                )
        finally:
            self._preview_running = False

    def _on_dendrogram_confirmed(self):
        """Validate the entry, update banner label to 'computing', and resume the pipeline thread."""
        try:
            n = int(self.dendro_n_entry.get())
            if n < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror(
                "Invalid input", "Enter a positive integer for the number of clusters."
            )
            return

        self._user_n_clusters = n
        self._continue_btn.configure(state="disabled")   # prevent double-click
        self._regen_btn.configure(state="disabled")
        self._review_banner_label.configure(
            text="Computing clusters and generating plots — please wait…"
        )
        self._update_status_bar("Clustering …", 0.70)
        self._dendrogram_resume_event.set()   # unblocks background thread

    def _on_n_clusters_changed(self):
        """Sync RMSD field when the clusters entry changes; auto-preview in dendrogram phase."""
        if self._updating_dendro_fields or self._pending_Z is None:
            return
        synced = False
        try:
            k = int(self.dendro_n_entry.get())
            if k < 2 or k > len(self._pending_Z):
                return
            rmsd_val = float(self._pending_Z[len(self._pending_Z) - k, 2])
            self._updating_dendro_fields = True
            self.dendro_rmsd_entry.delete(0, "end")
            self.dendro_rmsd_entry.insert(0, f"{rmsd_val:.4f}")
            synced = True
        except (ValueError, IndexError):
            pass
        finally:
            self._updating_dendro_fields = False
        if synced and self._review_phase == "dendrogram":
            self.after(0, self._on_dendro_preview)   # defer until event handler returns

    def _on_rmsd_changed(self):
        """Sync clusters field when the RMSD entry changes; auto-preview in dendrogram phase."""
        if self._updating_dendro_fields or self._pending_Z is None:
            return
        try:
            rmsd_val = float(self.dendro_rmsd_entry.get())
            if rmsd_val <= 0:
                return
            from scipy.cluster.hierarchy import fcluster
            import numpy as np
            labels = fcluster(self._pending_Z, t=rmsd_val, criterion="distance")
            new_k = int(len(np.unique(labels)))

            try:
                current_k = int(self.dendro_n_entry.get())
            except ValueError:
                current_k = -1

            if new_k != current_k:
                self._updating_dendro_fields = True
                try:
                    self.dendro_n_entry.delete(0, "end")
                    self.dendro_n_entry.insert(0, str(new_k))
                finally:
                    self._updating_dendro_fields = False
            if self._review_phase == "dendrogram":
                self.after(0, self._on_dendro_preview)   # defer until event handler returns
        except (ValueError, ImportError):
            pass

    # ---------------------------------------------------------------
    # Recent-paths dropdown helpers
    # ---------------------------------------------------------------

    def _show_recent_input_menu(self, btn, target_var: ctk.StringVar):
        """Post a dropdown of recent input directories; selecting one opens
        the file browser starting from that directory."""
        dirs = settings.get_recent_input_dirs()
        if not dirs:
            messagebox.showinfo("No recent directories",
                                "No recently used input directories found.")
            return
        menu = tk.Menu(self, tearoff=0)
        for d in dirs:
            menu.add_command(
                label=d,
                command=lambda d=d: self._open_file_from_dir(d, target_var),
            )
        x = btn.winfo_rootx()
        y = btn.winfo_rooty() + btn.winfo_height()
        menu.tk_popup(x, y)

    def _open_file_from_dir(self, directory: str, target_var: ctk.StringVar):
        """Open a file dialog starting in *directory* and populate *target_var*."""
        is_dcd = target_var is self.dcd_var
        if is_dcd:
            paths = filedialog.askopenfilenames(
                title="Select DCD trajectory file(s)",
                filetypes=[("DCD files", "*.dcd"), ("All files", "*.*")],
                initialdir=directory,
            )
            if paths:
                target_var.set("; ".join(paths))
                settings.add_recent_input_dir(str(Path(paths[0]).parent))
        else:
            filetypes = (
                [("PSF files", "*.psf"), ("All files", "*.*")]
                if target_var is self.psf_var
                else [("NumPy arrays", "*.npy"), ("All files", "*.*")]
            )
            path = filedialog.askopenfilename(
                title="Select file",
                filetypes=filetypes,
                initialdir=directory,
            )
            if path:
                target_var.set(path)
                settings.add_recent_input_dir(str(Path(path).parent))

    def _show_recent_output_menu(self, btn):
        """Post a dropdown of recent output directories; selecting sets outdir_var."""
        dirs = settings.get_recent_output_dirs()
        if not dirs:
            messagebox.showinfo("No recent directories",
                                "No recently used output directories found.")
            return
        menu = tk.Menu(self, tearoff=0)
        for d in dirs:
            menu.add_command(label=d, command=lambda d=d: self.outdir_var.set(d))
        x = btn.winfo_rootx()
        y = btn.winfo_rooty() + btn.winfo_height()
        menu.tk_popup(x, y)

    # ---------------------------------------------------------------
    # Phase-aware entry-return handlers
    # ---------------------------------------------------------------

    def _on_n_entry_return(self):
        """Enter in clusters field: sync RMSD, then regenerate if in export phase."""
        self._on_n_clusters_changed()
        if self._review_phase == "export":
            self.after(0, self._on_unified_regenerate)

    def _on_rmsd_entry_return(self):
        """Enter in RMSD field: sync clusters, then regenerate if in export phase."""
        self._on_rmsd_changed()
        if self._review_phase == "export":
            self.after(0, self._on_unified_regenerate)

    # ---------------------------------------------------------------
    # Unified banner action callbacks
    # ---------------------------------------------------------------

    def _on_unified_continue(self):
        """Continue button — delegates to the correct handler for the current phase."""
        if self._review_phase == "dendrogram":
            self._on_dendrogram_confirmed()
        elif self._review_phase == "export":
            self._on_export_confirmed()

    def _on_unified_regenerate(self):
        """Regenerate plots with the current cluster count (export phase only)."""
        if self._review_phase != "export":
            return
        try:
            new_k = int(self.dendro_n_entry.get())
            if new_k < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror(
                "Invalid input", "Enter a positive integer for the number of clusters."
            )
            return
        # Save the plot the user is viewing so we can restore it after recluster.
        # Must happen BEFORE any widget changes that might clobber _current_plot_name.
        self._recluster_target_plot = self._current_plot_name or "plot_pca.png"
        self._regen_btn.configure(state="disabled")
        self._continue_btn.configure(state="disabled")
        self.image_label.configure(image=None, text="⏳  Regenerating plots…")
        self._current_plot_name = ""
        self.update_idletasks()
        self._update_status_bar(f"Re-clustering ({new_k} clusters) …", 0.75)
        self._plots_decision = {"action": "recluster", "n_clusters": new_k}
        self._plots_resume_event.set()

    # ---------------------------------------------------------------
    # Plots-ready review callbacks
    # ---------------------------------------------------------------

    def _plots_ready_callback(self, output_dir, result):
        """Called from background thread after plots are generated.

        Schedules the review banner on the main thread, then blocks until
        the user clicks Regenerate or Continue.  Returns the decision dict.
        """
        self._plots_decision = None
        self._plots_resume_event.clear()
        self.after(0, self._on_plots_ready, output_dir, result)
        self._plots_resume_event.wait()  # blocks background thread
        return self._plots_decision

    def _on_plots_ready(self, output_dir, result):
        """Refresh Results tab with new plots and switch the green banner to
        export-review mode (main thread)."""
        self._output_dir = str(output_dir)
        outdir_path = Path(output_dir)

        # Update the selector dropdown directly — avoids CTkOptionMenu side-effects
        # that can fire _on_plot_selected and clobber the image we're about to set.
        plots = sorted(outdir_path.glob("plot_*.png"))
        plot_names = [p.name for p in plots]
        self.plot_selector.configure(values=plot_names or ["(no plots found)"])

        self._show_tab("results")

        # Choose which plot to show:
        #   1. The plot the user was viewing when they clicked Regenerate (saved in
        #      _recluster_target_plot — guaranteed to be right regardless of side-effects).
        #   2. Fallback to PCA, then populations, then the first available plot.
        target = self._recluster_target_plot or "plot_pca.png"
        self._recluster_target_plot = ""   # consume it

        shown = False
        for candidate in [target, "plot_pca.png", "plot_populations.png", "plot_dendrogram.png"]:
            if candidate and (outdir_path / candidate).exists():
                self.plot_selector.set(candidate)
                self._display_plot(outdir_path / candidate)
                shown = True
                break
        if not shown and plots:
            self.plot_selector.set(plots[0].name)
            self._display_plot(plots[0])

        # Update summary text if available
        summary_file = outdir_path / "clustering_summary.txt"
        if summary_file.exists():
            try:
                text = summary_file.read_text(encoding="utf-8", errors="replace")
            except Exception:
                text = ""
            if text:
                self.summary_text.configure(state="normal")
                self.summary_text.delete("1.0", "end")
                self.summary_text.insert("1.0", text)
                self.summary_text.configure(state="disabled")

        # Force full screen refresh so the new image appears immediately
        self.update()

        # Pre-fill cluster count in the shared entry
        self.dendro_n_entry.delete(0, "end")
        self.dendro_n_entry.insert(0, str(result.n_clusters))

        # Pre-fill RMSD threshold if Z is available (agglomerative GUI path)
        self.dendro_rmsd_entry.configure(state="normal")
        self.dendro_rmsd_entry.delete(0, "end")
        Z = self._pending_Z
        if Z is not None and 2 <= result.n_clusters <= len(Z):
            rmsd_val = float(Z[len(Z) - result.n_clusters, 2])
            self.dendro_rmsd_entry.insert(0, f"{rmsd_val:.4f}")
        else:
            self.dendro_rmsd_entry.configure(state="disabled")

        # Switch the green banner to export-review mode
        self._review_phase = "export"
        self._review_banner_label.configure(
            text="Clustering complete — review plots, adjust clusters if needed, then click Continue."
        )
        self._continue_btn.configure(text="Continue to export  →", state="normal")
        self._regen_btn.configure(state="normal")

        # Ensure the green banner is visible (it may not be if no dendrogram phase)
        self._review_banner.grid(row=1, column=0, padx=self._pd(10), pady=(0, self._pd(4)), sticky="ew")

        self._update_status_bar(
            "Review plots — adjust clusters or click 'Continue to export'", 0.88
        )

    def _on_export_confirmed(self):
        """Resume the pipeline to proceed with file export."""
        self._continue_btn.configure(state="disabled")   # prevent double-click
        self._regen_btn.configure(state="disabled")
        self._update_status_bar("Exporting results …", 0.92)
        self._plots_decision = {"action": "export"}
        self._plots_resume_event.set()  # unblocks background thread

    # ---------------------------------------------------------------
    # Results viewer
    # ---------------------------------------------------------------
    def _refresh_results(self, _skip_display: bool = False):
        outdir = Path(self._output_dir or self.outdir_var.get().strip() or "cluster_results")
        if not outdir.exists():
            self.plot_selector.configure(values=["(no results yet)"])
            return

        plots = sorted(outdir.glob("plot_*.png"))
        plot_names = [p.name for p in plots]
        if not plot_names:
            plot_names = ["(no plots found)"]
        self.plot_selector.configure(values=plot_names)
        if plots and not _skip_display:
            # Preserve the currently-displayed plot; fall back to PCA then first
            for candidate in [self._current_plot_name, "plot_pca.png", plot_names[0]]:
                if candidate and (outdir / candidate).exists():
                    self.plot_selector.set(candidate)
                    self._display_plot(outdir / candidate)
                    break

        summary_file = outdir / "clustering_summary.txt"
        if summary_file.exists():
            try:
                text = summary_file.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                text = summary_file.read_text(encoding="utf-8", errors="replace")
            self.summary_text.configure(state="normal")
            self.summary_text.delete("1.0", "end")
            self.summary_text.insert("1.0", text)
            self.summary_text.configure(state="disabled")

    def _on_plot_selected(self, name: str):
        outdir = Path(self._output_dir or self.outdir_var.get().strip() or "cluster_results")
        path = outdir / name
        if path.exists():
            self._display_plot(path)

    def _display_plot(self, path: Path):
        try:
            from PIL import Image

            # Read raw bytes first so PIL never reads from a stale OS file cache.
            # This is necessary on Windows where overwritten files can return old
            # content when opened through PIL's lazy-load file handle.
            img = Image.open(io.BytesIO(path.read_bytes()))
            # Size the thumbnail to the label's current pixel dimensions.
            # Only flush the geometry queue when winfo_width still returns the
            # Tk sentinel value of 1 (widget not yet mapped on first display).
            lw = self.image_label.winfo_width()
            lh = self.image_label.winfo_height()
            if lw <= 1 or lh <= 1:
                self.update_idletasks()
                lw = self.image_label.winfo_width()
                lh = self.image_label.winfo_height()
            max_w = max(300, lw - 8) if lw > 1 else 850
            max_h = max(200, lh - 8) if lh > 1 else 450
            img.thumbnail((max_w, max_h), Image.LANCZOS)
            ctk_img = ctk.CTkImage(light_image=img, dark_image=img, size=img.size)
            self.image_label.configure(image=ctk_img, text="")
            self.image_label._ctk_image = ctk_img  # prevent GC
            self._current_plot_name = path.name   # remember for restore after recluster
            self._last_rendered_size = (max_w, max_h)
        except Exception as e:
            self.image_label.configure(image=None, text=f"Could not load image:\n{e}")

    def _on_results_resize(self, event=None):
        """Debounced handler: re-display the current plot when the image area resizes.

        Skipped when the event dimensions are within 4 px of the last rendered
        thumbnail, which prevents the one spurious re-render that fires after
        configure(image=...) updates the label geometry.
        """
        if not self._current_plot_name:
            return
        if event is not None:
            new_w = max(300, event.width - 8)
            new_h = max(200, event.height - 8)
            last_w, last_h = self._last_rendered_size
            if abs(new_w - last_w) < 4 and abs(new_h - last_h) < 4:
                return  # geometry hasn't actually changed
        if self._resize_after_id:
            self.after_cancel(self._resize_after_id)
        self._resize_after_id = self.after(200, self._redisplay_current_plot)

    def _redisplay_current_plot(self):
        """Re-render the current plot at the label's new dimensions."""
        self._resize_after_id = None
        if not self._current_plot_name:
            return
        outdir = Path(self._output_dir or self.outdir_var.get().strip() or "cluster_results")
        path = outdir / self._current_plot_name
        if path.exists():
            self._display_plot(path)

    def _open_output_folder(self):
        outdir = Path(self._output_dir or self.outdir_var.get().strip() or "cluster_results")
        if outdir.exists():
            os.startfile(str(outdir))
        else:
            messagebox.showinfo("Not found", f"Output directory does not exist yet:\n{outdir}")


# ===================================================================
# Entry point
# ===================================================================

def launch_gui():
    """Launch the RMSD_Cluster GUI."""
    app = RMSDClusterApp()
    app.mainloop()


if __name__ == "__main__":
    launch_gui()
