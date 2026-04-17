"""
gui_tk.py - Pure Tkinter GUI for RMSD_Cluster (Linux fallback).

A dark-themed graphical interface using pure tkinter/ttk that mimics
the CustomTkinter appearance. This is used as a fallback on Linux systems
where CustomTkinter may have issues.

Provides the same API as gui.py but uses standard tkinter widgets with
custom styling for a modern dark appearance.

Layout sizes are computed at startup from the screen resolution so that
the form fills ~90 % of screen height with all widgets visible (no
scrolling required at the default window size).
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
from tkinter import ttk, filedialog, messagebox

from . import settings

# ---------------------------------------------------------------------------
# Dark theme colors (matching CustomTkinter)
# ---------------------------------------------------------------------------
COLORS = {
    'bg': '#1a1a1a',
    'fg': '#dce4ee',
    'bg_frame': '#2b2b2b',
    'bg_input': '#343638',
    'fg_input': '#dce4ee',
    'button': '#1f6aa5',
    'button_hover': '#144870',
    'button_disabled': '#505050',
    'accent': '#3b8ed0',
    'border': '#565b5e',
    'progress': '#1f6aa5',
    'gray': '#666666',
    'scroll_bg': '#2b2b2b',
    'scroll_fg': '#4a4a4a',
}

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


# ---------------------------------------------------------------------------
# Custom widgets styled to match CustomTkinter
# ---------------------------------------------------------------------------

class RoundedButton(tk.Canvas):
    """Button with rounded corners using Canvas."""

    def __init__(self, parent, text="", width=None, command=None, **kw):
        fg_color   = kw.pop('fg_color',    COLORS['button'])
        text_color = kw.pop('text_color',  COLORS['fg'])
        hover_color= kw.pop('hover_color', COLORS['button_hover'])
        state      = kw.pop('state',       'normal')
        height     = kw.pop('height',      32)
        font       = kw.pop('font',        ('Arial', 11))
        kw.pop('anchor', None)

        if fg_color == "transparent":
            fg_color = COLORS['bg_frame']
        if isinstance(fg_color,    tuple): fg_color    = fg_color[1]
        if isinstance(text_color,  tuple): text_color  = text_color[1]
        if isinstance(hover_color, tuple): hover_color = hover_color[1]

        if width is None:
            width = 100
        canvas_height = height if height else 32

        super().__init__(parent, width=width, height=canvas_height,
                         bg=COLORS['bg_frame'], highlightthickness=0, bd=0)

        self._text        = text
        self._command     = command
        self._fg_color    = fg_color
        self._hover_color = hover_color
        self._text_color  = text_color
        self._state       = state
        self._font        = font
        self._width       = width
        self._height      = canvas_height
        self._radius      = 6

        self._draw()

        if command is not None and state != 'disabled':
            self.bind('<Button-1>', lambda e: self._on_click())
        self.bind('<Enter>', self._on_enter)
        self.bind('<Leave>', self._on_leave)

    def _draw(self, hover=False):
        self.delete('all')
        if self._state == 'disabled':
            bg, fg = COLORS['button_disabled'], COLORS['gray']
        elif hover and self._state != 'disabled':
            bg, fg = self._hover_color, self._text_color
        else:
            bg, fg = self._fg_color, self._text_color

        r = self._radius
        w, h = self._width, self._height
        self.create_rectangle(r,   0, w-r, h,   fill=bg, outline=bg)
        self.create_rectangle(0,   r, w,   h-r, fill=bg, outline=bg)
        self.create_arc(0,     0,     2*r, 2*r, start= 90, extent=90, fill=bg, outline=bg)
        self.create_arc(w-2*r, 0,     w,   2*r, start=  0, extent=90, fill=bg, outline=bg)
        self.create_arc(0,     h-2*r, 2*r, h,   start=180, extent=90, fill=bg, outline=bg)
        self.create_arc(w-2*r, h-2*r, w,   h,   start=270, extent=90, fill=bg, outline=bg)
        self.create_text(w//2, h//2, text=self._text, fill=fg, font=self._font)

    def _on_click(self):
        if self._command and self._state != 'disabled':
            self._command()

    def _on_enter(self, event):
        if self._state != 'disabled':
            self._draw(hover=True)

    def _on_leave(self, event):
        self._draw(hover=False)

    def config(self, **kwargs):
        if 'text'  in kwargs: self._text      = kwargs['text']
        if 'state' in kwargs: self._state     = kwargs['state']
        if 'bg'    in kwargs: self._fg_color  = kwargs['bg']
        self._draw()

    def configure(self, **kwargs):
        self.config(**kwargs)


StyledButton = RoundedButton


class CTkScrollableFrame(tk.Frame):
    """Scrollable frame (kept for backwards compatibility; not used by setup tab)."""

    def __init__(self, parent, **kw):
        super().__init__(parent, bg=COLORS['bg_frame'])
        self.canvas    = tk.Canvas(self, bg=COLORS['bg_frame'], highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side='right', fill='y')
        self.canvas.pack(side='left', fill='both', expand=True)
        self.inner_frame   = tk.Frame(self.canvas, bg=COLORS['bg_frame'])
        self.canvas_window = self.canvas.create_window((0, 0), window=self.inner_frame, anchor='nw')
        self.inner_frame.bind('<Configure>', self._on_frame_configure)
        self.canvas.bind('<Configure>', self._on_canvas_configure)
        self.canvas.bind('<Enter>', lambda e: self._bind_mousewheel())
        self.canvas.bind('<Leave>', lambda e: self._unbind_mousewheel())

    def _on_frame_configure(self, event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox('all'))

    def _on_canvas_configure(self, event):
        self.canvas.itemconfig(self.canvas_window, width=event.width)

    def _bind_mousewheel(self):
        self.canvas.bind_all('<MouseWheel>', self._on_mousewheel)
        self.canvas.bind_all('<Button-4>',   self._on_mousewheel)
        self.canvas.bind_all('<Button-5>',   self._on_mousewheel)

    def _unbind_mousewheel(self):
        self.canvas.unbind_all('<MouseWheel>')
        self.canvas.unbind_all('<Button-4>')
        self.canvas.unbind_all('<Button-5>')

    def _on_mousewheel(self, event):
        if event.num == 4 or event.delta > 0:
            self.canvas.yview_scroll(-1, 'units')
        elif event.num == 5 or event.delta < 0:
            self.canvas.yview_scroll(1, 'units')

    def grid_columnconfigure(self, *a, **kw):
        return self.inner_frame.grid_columnconfigure(*a, **kw)

    def grid_rowconfigure(self, *a, **kw):
        return self.inner_frame.grid_rowconfigure(*a, **kw)


class StringVar(tk.StringVar):
    pass

class BooleanVar(tk.BooleanVar):
    pass


# ===================================================================
# Main application window
# ===================================================================

class RMSDClusterApp(tk.Tk):
    """Top-level GUI window using pure tkinter."""

    def __init__(self):
        super().__init__()
        self.title("RMSD_Cluster — MD Trajectory Clustering")
        self.configure(bg=COLORS['bg'])

        # ------------------------------------------------------------------
        # Compute window size and scale factor BEFORE building any widgets.
        #
        # Target: window height = 90 % of screen height.
        # Scale:  ratio of the available content height (window minus chrome)
        #         to 1000 px — the "natural" height of the setup tab layout
        #         at scale = 1.0.  Clamped to [0.65, 0.95].
        # ------------------------------------------------------------------
        self.update_idletasks()
        _sw = self.winfo_screenwidth()
        _sh = self.winfo_screenheight()
        _wh = int(_sh * 0.9)                       # 90 % of screen height
        _ww = min(_sw - 80, int(_wh * 1.45))       # proportional width
        # 56 px = status-bar (30 px) + outer content padding (26 px)
        self._scale = min(0.95, max(0.65, (_wh - 56) / 1000))
        self._default_geo = (
            f"{_ww}x{_wh}+{(_sw - _ww) // 2}+{max(0, (_sh - _wh) // 2)}"
        )

        # Configure ttk styles with scaled fonts before widgets are created
        self._setup_styles()

        # Apply saved or default geometry
        self._apply_geometry()
        self.minsize(780, 560)

        self._geo_save_id = None
        self.bind("<Configure>", self._on_configure)

        # ── State ──────────────────────────────────────────────────────────
        self._running    = False
        self._log_queue: queue.Queue = queue.Queue(maxsize=5000)
        self._result     = None
        self._output_dir = ""

        self._dendrogram_resume_event  = threading.Event()
        self._pending_Z:   Optional[object] = None
        self._pending_auto_k: int           = 20
        self._user_n_clusters: Optional[int] = None
        self._updating_dendro_fields: bool   = False
        self._preview_running: bool          = False

        self._plots_resume_event = threading.Event()
        self._plots_decision: Optional[dict] = None
        self._review_phase:   str = "idle"
        self._current_plot_name:     str = ""
        self._recluster_target_plot: str = ""
        self._resize_after_id: Optional[str] = None
        self._last_rendered_size: tuple = (0, 0)

        # ── Layout ─────────────────────────────────────────────────────────
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._build_sidebar()
        self._build_content()
        self._build_status_bar()
        self._show_tab("setup")
        self._poll_log_queue()

    # ──────────────────────────────────────────────────────────────────────
    # Scale helpers
    # ──────────────────────────────────────────────────────────────────────

    def _fs(self, base: int) -> int:
        """Return a scaled font point size (minimum 8 pt)."""
        return max(8, round(base * self._scale))

    def _pd(self, base: int) -> int:
        """Return a scaled padding value in pixels (minimum 0)."""
        return max(0, round(base * self._scale))

    def _ht(self, base: int) -> int:
        """Return a scaled widget height in pixels (minimum 10)."""
        return max(10, round(base * self._scale))

    # ──────────────────────────────────────────────────────────────────────
    # TTK styles (must be called after _scale is set)
    # ──────────────────────────────────────────────────────────────────────

    def _setup_styles(self):
        style = ttk.Style()
        try:
            style.theme_use('clam')
        except Exception:
            pass

        df   = ('Arial', self._fs(12))
        epad = self._pd(5)

        style.configure('.',
            background=COLORS['bg_frame'], foreground=COLORS['fg'],
            fieldbackground=COLORS['bg_input'], borderwidth=0,
            relief='flat', font=df)
        style.configure('TEntry',
            fieldbackground=COLORS['bg_input'], foreground=COLORS['fg_input'],
            borderwidth=1, relief='flat', insertcolor=COLORS['fg'],
            font=df, padding=epad)
        style.configure('TCombobox',
            fieldbackground=COLORS['bg_input'], background=COLORS['bg_input'],
            foreground=COLORS['fg_input'], borderwidth=1,
            arrowcolor=COLORS['fg'], selectbackground=COLORS['button'],
            selectforeground=COLORS['fg'], font=df, padding=epad)
        style.map('TCombobox',
            fieldbackground=[('readonly', COLORS['bg_input'])],
            foreground=[('readonly', COLORS['fg_input'])])
        style.configure('TCheckbutton',
            background=COLORS['bg_frame'], foreground=COLORS['fg'], borderwidth=0)
        style.configure('TScale',
            background=COLORS['bg_frame'], troughcolor=COLORS['bg_input'],
            borderwidth=0, sliderlength=max(12, self._ht(18)))
        style.configure('TProgressbar',
            background=COLORS['progress'], troughcolor=COLORS['bg_input'],
            borderwidth=0, thickness=max(4, self._ht(7)))
        style.configure('TScrollbar',
            background=COLORS['scroll_fg'], troughcolor=COLORS['scroll_bg'],
            borderwidth=0, arrowcolor=COLORS['fg'])

    # ──────────────────────────────────────────────────────────────────────
    # Geometry helpers
    # ──────────────────────────────────────────────────────────────────────

    def _apply_geometry(self):
        """Apply saved geometry (position + size) or the computed default."""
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
        if event.widget is not self:
            return
        if self._geo_save_id is not None:
            self.after_cancel(self._geo_save_id)
        self._geo_save_id = self.after(500, self._save_geometry)

    def _save_geometry(self):
        self._geo_save_id = None
        settings.save_window_geometry(self.geometry())

    # ──────────────────────────────────────────────────────────────────────
    # Sidebar
    # ──────────────────────────────────────────────────────────────────────

    def _build_sidebar(self):
        _sbw = max(130, self._ht(170))
        self.sidebar = tk.Frame(self, width=_sbw, bg=COLORS['bg_frame'])
        self.sidebar.grid(row=0, column=0, sticky="nswe")
        self.sidebar.grid_rowconfigure(6, weight=1)

        tk.Label(
            self.sidebar, text="RMSD_Cluster",
            font=('Arial', self._fs(16), 'bold'),
            bg=COLORS['bg_frame'], fg=COLORS['fg'],
        ).grid(row=0, column=0, padx=self._pd(14), pady=(self._pd(12), self._pd(2)))

        tk.Label(
            self.sidebar, text="MD Clustering GUI",
            font=('Arial', self._fs(9)),
            bg=COLORS['bg_frame'], fg=COLORS['gray'],
        ).grid(row=1, column=0, padx=self._pd(14), pady=(0, self._pd(10)))

        self._nav_buttons = {}
        for i, (label, key) in enumerate([
                ("Setup",       "setup"),
                ("Log Console", "log"),
                ("Results",     "results")]):
            btn = StyledButton(
                self.sidebar, text=label,
                height=self._ht(30),
                font=('Arial', self._fs(10)),
                command=lambda k=key: self._show_tab(k),
                fg_color="transparent",
                text_color=("gray10", "gray90"),
                hover_color=("gray70", "gray30"),
                anchor="w",
            )
            btn.grid(row=i + 2, column=0,
                     padx=self._pd(7), pady=self._pd(2), sticky="ew")
            self._nav_buttons[key] = btn

        self.run_btn = StyledButton(
            self.sidebar, text="▶ Run Clustering",
            height=self._ht(36), width=_sbw - self._pd(18),
            font=('Arial', self._fs(11), 'bold'),
            fg_color=COLORS['button'],
            command=self._on_run,
        )
        self.run_btn.grid(row=5, column=0,
                          padx=self._pd(9), pady=self._pd(11), sticky="ew")

        tk.Label(
            self.sidebar, text="Appearance:",
            bg=COLORS['bg_frame'], fg=COLORS['fg'],
            font=('Arial', self._fs(9)),
        ).grid(row=7, column=0,
               padx=self._pd(9), pady=(self._pd(6), self._pd(1)), sticky="w")
        self.appearance = ttk.Combobox(
            self.sidebar, values=["Dark"], state="readonly", width=10)
        self.appearance.set("Dark")
        self.appearance.grid(row=8, column=0,
                             padx=self._pd(9), pady=(0, self._pd(7)), sticky="ew")

    # ──────────────────────────────────────────────────────────────────────
    # Status bar
    # ──────────────────────────────────────────────────────────────────────

    def _build_status_bar(self):
        _h = self._ht(28)
        self._status_bar = tk.Frame(self, height=_h, bg=COLORS['bg_frame'])
        self._status_bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        self._status_bar.grid_columnconfigure(1, weight=1)

        self._status_label = tk.Label(
            self._status_bar, text="Ready",
            font=('Arial', self._fs(10)),
            bg=COLORS['bg_frame'], fg=COLORS['fg'],
            anchor="w",
        )
        self._status_label.grid(
            row=0, column=0,
            padx=(self._pd(10), self._pd(6)), pady=self._pd(4))

        self._status_progress = ttk.Progressbar(
            self._status_bar, mode="determinate", maximum=1.0)
        self._status_progress['value'] = 0
        self._status_progress.grid(
            row=0, column=1,
            padx=(0, self._pd(10)), pady=self._pd(5), sticky="ew")

    def _update_status_bar(self, step: str, fraction: float):
        self._status_label.configure(text=step)
        self._status_progress['value'] = max(0.0, min(1.0, fraction))

    # ──────────────────────────────────────────────────────────────────────
    # Content area (tabbed frames)
    # ──────────────────────────────────────────────────────────────────────

    def _build_content(self):
        self.content = tk.Frame(self, bg=COLORS['bg_frame'])
        self.content.grid(
            row=0, column=1,
            padx=self._pd(7), pady=self._pd(7), sticky="nswe")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)
        self._tabs = {}
        self._build_setup_tab()
        self._build_log_tab()
        self._build_results_tab()

    def _show_tab(self, key: str):
        for k, fr in self._tabs.items():
            if k == key:
                fr.grid(row=0, column=0, sticky="nswe",
                        padx=self._pd(4), pady=self._pd(4))
            else:
                fr.grid_forget()
        for k, btn in self._nav_buttons.items():
            btn.config(bg=COLORS['button_hover'] if k == key else COLORS['bg_frame'])

    # ──────────────────────────────────────────────────────────────────────
    # Setup tab  (plain Frame — no scroll; scaled to fit)
    # ──────────────────────────────────────────────────────────────────────

    def _build_setup_tab(self):
        # Plain frame — content is scaled to fit without scrolling
        frame = tk.Frame(self.content, bg=COLORS['bg_frame'])
        self._tabs["setup"] = frame
        frame.grid_columnconfigure(1, weight=1)

        # Shorthand layout constants
        py0  = (self._pd(8), self._pd(3))   # section-header vertical padding
        py1  = (self._pd(4), self._pd(2))   # first row after a header
        py   =  self._pd(2)                 # regular row vertical padding
        px   =  self._pd(7)                 # standard left/right padding
        lf   = ('Arial', self._fs(11))      # label / entry font
        hf   = ('Arial', self._fs(12), 'bold')  # section-header font
        bh   =  self._ht(26)                # Browse/Recent button height
        bw_b =  self._pd(76)                # Browse button width
        bw_r =  self._pd(54)                # Recent button width

        def _hdr(text, row):
            tk.Label(frame, text=text, font=hf,
                     bg=COLORS['bg_frame'], fg=COLORS['fg']
                     ).grid(row=row, column=0, columnspan=4,
                            sticky="w", padx=px, pady=py0)

        # ── 1. Input Files ─────────────────────────────────────────────
        _hdr("1. Input Files", 0)

        tk.Label(frame, text="PSF file:", bg=COLORS['bg_frame'],
                 fg=COLORS['fg'], font=lf
                 ).grid(row=1, column=0, sticky="w", padx=px, pady=py1)
        self.psf_var = StringVar()
        ttk.Entry(frame, textvariable=self.psf_var
                  ).grid(row=1, column=1, sticky="ew", padx=(0, self._pd(3)), pady=py1)
        StyledButton(frame, text="Browse…", width=bw_b, height=bh, font=lf,
                     command=lambda: self._browse_file(self.psf_var, "PSF", "*.psf")
                     ).grid(row=1, column=2, padx=(0, self._pd(3)), pady=py1)
        self._psf_recent_btn = StyledButton(
            frame, text="Recent", width=bw_r, height=bh, font=lf,
            command=lambda: self._show_recent('psf', self.psf_var))
        self._psf_recent_btn.grid(row=1, column=3, padx=(0, px), pady=py1)

        tk.Label(frame, text="DCD file(s):", bg=COLORS['bg_frame'],
                 fg=COLORS['fg'], font=lf
                 ).grid(row=2, column=0, sticky="w", padx=px, pady=py)
        self.dcd_var = StringVar()
        ttk.Entry(frame, textvariable=self.dcd_var
                  ).grid(row=2, column=1, sticky="ew", padx=(0, self._pd(3)), pady=py)
        StyledButton(frame, text="Browse…", width=bw_b, height=bh, font=lf,
                     command=lambda: self._browse_files(self.dcd_var, "DCD", "*.dcd")
                     ).grid(row=2, column=2, padx=(0, self._pd(3)), pady=py)
        self._dcd_recent_btn = StyledButton(
            frame, text="Recent", width=bw_r, height=bh, font=lf,
            command=lambda: self._show_recent('dcd', self.dcd_var))
        self._dcd_recent_btn.grid(row=2, column=3, padx=(0, px), pady=py)

        tk.Label(frame, text="(or load matrix):", bg=COLORS['bg_frame'],
                 fg=COLORS['gray'], font=('Arial', self._fs(9))
                 ).grid(row=3, column=0, sticky="w", padx=px, pady=(0, self._pd(1)))
        self.matrix_var = StringVar()
        ttk.Entry(frame, textvariable=self.matrix_var
                  ).grid(row=3, column=1, sticky="ew", padx=(0, self._pd(3)), pady=(0, self._pd(1)))
        StyledButton(frame, text="Browse…", width=bw_b, height=bh, font=lf,
                     command=lambda: self._browse_file(self.matrix_var, "Matrix", "*.npy")
                     ).grid(row=3, column=2, padx=(0, self._pd(3)), pady=(0, self._pd(1)))

        # ── 2. Trajectory Processing ───────────────────────────────────
        _hdr("2. Trajectory Processing", 4)

        tk.Label(frame, text="Atom selection:", bg=COLORS['bg_frame'],
                 fg=COLORS['fg'], font=lf
                 ).grid(row=5, column=0, sticky="w", padx=px, pady=py)
        self.atom_sel_var = StringVar(value="name CA")
        ttk.Combobox(
            frame, textvariable=self.atom_sel_var,
            values=["name CA", "protein", "backbone", "all"], state="normal",
        ).grid(row=5, column=1, columnspan=2, sticky="ew", padx=(0, px), pady=py)

        tk.Label(frame, text="Stride:", bg=COLORS['bg_frame'],
                 fg=COLORS['fg'], font=lf
                 ).grid(row=6, column=0, sticky="w", padx=px, pady=py)
        self.stride_var = StringVar(value="1")
        ttk.Entry(frame, textvariable=self.stride_var, width=10,
                  ).grid(row=6, column=1, sticky="w", pady=py)

        tk.Label(frame, text="Reference frame:", bg=COLORS['bg_frame'],
                 fg=COLORS['fg'], font=lf
                 ).grid(row=7, column=0, sticky="w", padx=px, pady=py)
        self.ref_frame_var = StringVar(value="0")
        ttk.Entry(frame, textvariable=self.ref_frame_var, width=10,
                  ).grid(row=7, column=1, sticky="w", pady=py)

        # ── 3. Clustering Method ───────────────────────────────────────
        _hdr("3. Clustering Method", 8)

        tk.Label(frame, text="Method:", bg=COLORS['bg_frame'],
                 fg=COLORS['fg'], font=lf
                 ).grid(row=9, column=0, sticky="w", padx=px, pady=py1)
        self.method_var = StringVar(value="agglomerative")
        mc = ttk.Combobox(
            frame, textvariable=self.method_var,
            values=["agglomerative", "dbscan", "kmedoids"], state="readonly")
        mc.grid(row=9, column=1, columnspan=2, sticky="ew", padx=(0, px), pady=py1)
        mc.bind("<<ComboboxSelected>>", lambda e: self._on_method_change())

        self.nclust_label = tk.Label(frame, text="Number of clusters:",
                                     bg=COLORS['bg_frame'], fg=COLORS['fg'], font=lf)
        self.nclust_label.grid(row=10, column=0, sticky="w", padx=px, pady=py)
        self.n_clusters_var = StringVar(value="20")
        self.nclust_entry = ttk.Entry(frame, textvariable=self.n_clusters_var, width=10)
        self.nclust_entry.grid(row=10, column=1, sticky="w", pady=py)

        self.auto_k_var = BooleanVar(value=True)
        self.auto_k_check = ttk.Checkbutton(
            frame, text="Auto-detect from dendrogram", variable=self.auto_k_var,
            command=self._toggle_nclust_entry)
        self.auto_k_check.grid(row=11, column=1, columnspan=2,
                                sticky="w", padx=(0, px), pady=py)

        self.linkage_label = tk.Label(frame, text="Linkage:",
                                      bg=COLORS['bg_frame'], fg=COLORS['fg'], font=lf)
        self.linkage_label.grid(row=12, column=0, sticky="w", padx=px, pady=py)
        self.linkage_var = StringVar(value="average")
        self.linkage_menu = ttk.Combobox(
            frame, textvariable=self.linkage_var,
            values=["average", "complete", "single", "ward"], state="readonly")
        self.linkage_menu.grid(row=12, column=1, columnspan=2,
                               sticky="ew", padx=(0, px), pady=py)

        self.eps_label = tk.Label(frame, text="Eps (Å):",
                                  bg=COLORS['bg_frame'], fg=COLORS['fg'], font=lf)
        self.eps_label.grid(row=13, column=0, sticky="w", padx=px, pady=py)
        self.eps_var = StringVar(value="")
        self.eps_entry = ttk.Entry(frame, textvariable=self.eps_var, width=10)
        self.eps_entry.grid(row=13, column=1, sticky="w", pady=py)

        self.minsamp_label = tk.Label(frame, text="Min samples:",
                                      bg=COLORS['bg_frame'], fg=COLORS['fg'], font=lf)
        self.minsamp_label.grid(row=14, column=0, sticky="w", padx=px, pady=py)
        self.min_samples_var = StringVar(value="10")
        self.minsamp_entry = ttk.Entry(frame, textvariable=self.min_samples_var, width=10)
        self.minsamp_entry.grid(row=14, column=1, sticky="w", pady=py)

        self.kmed_label = tk.Label(frame, text="K-Medoids restarts:",
                                   bg=COLORS['bg_frame'], fg=COLORS['fg'], font=lf)
        self.kmed_label.grid(row=15, column=0, sticky="w", padx=px, pady=py)
        self.kmed_restarts_var = StringVar(value="5")
        self.kmed_entry = ttk.Entry(frame, textvariable=self.kmed_restarts_var, width=10)
        self.kmed_entry.grid(row=15, column=1, sticky="w", pady=py)

        self._on_method_change()

        # ── 4. Performance ─────────────────────────────────────────────
        _hdr("4. Performance", 16)

        tk.Label(frame, text="CPUs:", bg=COLORS['bg_frame'],
                 fg=COLORS['fg'], font=lf
                 ).grid(row=17, column=0, sticky="w", padx=px, pady=py)
        import multiprocessing
        max_cpus = multiprocessing.cpu_count()
        self.n_cpus_var = StringVar(value=str(max_cpus))
        cpu_frame = tk.Frame(frame, bg=COLORS['bg_frame'])
        cpu_frame.grid(row=17, column=1, columnspan=2, sticky="ew", padx=(0, px), pady=py)
        self.cpu_slider = ttk.Scale(cpu_frame, from_=1, to=max_cpus, orient='horizontal')
        self.cpu_label_val = tk.Label(cpu_frame, text=str(max_cpus), width=4,
                                      bg=COLORS['bg_frame'], fg=COLORS['fg'], font=lf)
        self.cpu_slider.pack(side='left', fill='x', expand=True)
        self.cpu_label_val.pack(side='left', padx=(self._pd(6), 0))
        self.cpu_slider.configure(command=lambda v: self._on_cpu_change(int(float(v))))
        self.cpu_slider.set(max_cpus)

        tk.Label(frame, text="Chunk size:", bg=COLORS['bg_frame'],
                 fg=COLORS['fg'], font=lf
                 ).grid(row=18, column=0, sticky="w", padx=px, pady=py)
        self.chunk_var = StringVar(value="")
        ttk.Entry(frame, textvariable=self.chunk_var, width=10,
                  ).grid(row=18, column=1, sticky="w", pady=py)

        # ── 5. Output ──────────────────────────────────────────────────
        _hdr("5. Output", 19)

        tk.Label(frame, text="Output directory:", bg=COLORS['bg_frame'],
                 fg=COLORS['fg'], font=lf
                 ).grid(row=20, column=0, sticky="w", padx=px, pady=py1)
        self.outdir_var = StringVar(value="cluster_results")
        ttk.Entry(frame, textvariable=self.outdir_var
                  ).grid(row=20, column=1, sticky="ew", padx=(0, self._pd(3)), pady=py1)
        StyledButton(frame, text="Browse…", width=bw_b, height=bh, font=lf,
                     command=lambda: self._browse_directory(self.outdir_var)
                     ).grid(row=20, column=2, padx=(0, self._pd(3)), pady=py1)
        self._outdir_recent_btn = StyledButton(
            frame, text="Recent", width=bw_r, height=bh, font=lf,
            command=lambda: self._show_recent('outdir', self.outdir_var))
        self._outdir_recent_btn.grid(row=20, column=3, padx=(0, px), pady=py1)

        tk.Label(frame, text="PDB write selection:", bg=COLORS['bg_frame'],
                 fg=COLORS['fg'], font=lf
                 ).grid(row=21, column=0, sticky="w", padx=px, pady=py)
        self.write_sel_var = StringVar(value="auto (protein + ligands)")
        ttk.Combobox(
            frame, textvariable=self.write_sel_var,
            values=["auto (protein + ligands)", "all", "protein",
                    "name CA", "backbone"], state="normal",
        ).grid(row=21, column=1, columnspan=2, sticky="ew", padx=(0, px), pady=py)

        tk.Label(frame, text="Time per frame (ns):", bg=COLORS['bg_frame'],
                 fg=COLORS['fg'], font=lf
                 ).grid(row=22, column=0, sticky="w", padx=px, pady=py)
        self.time_per_frame_var = StringVar(value="")
        ttk.Entry(frame, textvariable=self.time_per_frame_var, width=10,
                  ).grid(row=22, column=1, sticky="w", pady=py)

        # ── Options checkboxes ──────────────────────────────────────────
        self.save_matrix_var = BooleanVar(value=True)
        ttk.Checkbutton(frame, text="Save RMSD distance matrix (.npy) for re-use",
                        variable=self.save_matrix_var
                        ).grid(row=23, column=0, columnspan=4,
                               sticky="w", padx=px, pady=(self._pd(6), py))

        self.gen_plots_var = BooleanVar(value=True)
        ttk.Checkbutton(frame,
                        text="Generate visualisation plots (PCA, dendrogram, timeline, …)",
                        variable=self.gen_plots_var
                        ).grid(row=24, column=0, columnspan=4,
                               sticky="w", padx=px, pady=py)

        self.verbose_var = BooleanVar(value=False)
        ttk.Checkbutton(frame, text="Verbose logging (DEBUG level)",
                        variable=self.verbose_var
                        ).grid(row=25, column=0, columnspan=4,
                               sticky="w", padx=px, pady=py)

        # Stretch spacer at the bottom
        frame.grid_rowconfigure(26, weight=1)

    # ──────────────────────────────────────────────────────────────────────
    # Log tab
    # ──────────────────────────────────────────────────────────────────────

    def _build_log_tab(self):
        frame = tk.Frame(self.content, bg=COLORS['bg_frame'])
        self._tabs["log"] = frame
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)

        header = tk.Frame(frame, bg=COLORS['bg_frame'])
        header.grid(row=0, column=0, sticky="ew",
                    padx=self._pd(8), pady=self._pd(7))
        tk.Label(header, text="Pipeline Log",
                 font=('Arial', self._fs(12), 'bold'),
                 bg=COLORS['bg_frame'], fg=COLORS['fg']
                 ).pack(side="left", padx=self._pd(6))
        StyledButton(header, text="Clear", width=self._pd(54), height=self._ht(26),
                     font=('Arial', self._fs(10)),
                     command=self._clear_log
                     ).pack(side="right", padx=self._pd(6))

        text_frame = tk.Frame(frame, bg=COLORS['bg'])
        text_frame.grid(row=1, column=0, sticky="nsew",
                        padx=self._pd(8), pady=(0, self._pd(8)))
        text_frame.grid_columnconfigure(0, weight=1)
        text_frame.grid_rowconfigure(0, weight=1)

        self.log_text = tk.Text(
            text_frame,
            font=('Consolas', self._fs(10)),
            bg=COLORS['bg_input'], fg=COLORS['fg_input'],
            wrap='word', state='disabled', relief='flat', borderwidth=0)
        log_scroll = ttk.Scrollbar(text_frame, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        log_scroll.grid(row=0, column=1, sticky="ns")

    # ──────────────────────────────────────────────────────────────────────
    # Results tab
    # ──────────────────────────────────────────────────────────────────────

    def _build_results_tab(self):
        frame = tk.Frame(self.content, bg=COLORS['bg_frame'])
        self._tabs["results"] = frame
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)

        topbar = tk.Frame(frame, bg=COLORS['bg_frame'])
        topbar.grid(row=0, column=0, sticky="ew",
                    padx=self._pd(8), pady=self._pd(7))

        tk.Label(topbar, text="View plot:",
                 font=('Arial', self._fs(11)),
                 bg=COLORS['bg_frame'], fg=COLORS['fg']
                 ).pack(side="left", padx=self._pd(6))
        self.plot_selector = ttk.Combobox(
            topbar, values=["(no results yet)"], state="readonly", width=28)
        self.plot_selector.set("(no results yet)")
        self.plot_selector.bind("<<ComboboxSelected>>",
                                lambda e: self._on_plot_select())
        self.plot_selector.pack(side="left", padx=(0, self._pd(10)))

        StyledButton(topbar, text="Open output folder",
                     width=self._pd(130), height=self._ht(26),
                     font=('Arial', self._fs(10)),
                     command=self._open_output_folder
                     ).pack(side="right", padx=(0, self._pd(6)))
        StyledButton(topbar, text="Refresh",
                     width=self._pd(68), height=self._ht(26),
                     font=('Arial', self._fs(10)),
                     command=self._refresh_results
                     ).pack(side="right", padx=self._pd(6))

        self.image_label = tk.Label(
            frame, text="Run clustering to see results here.",
            bg=COLORS['bg'], fg=COLORS['gray'],
            font=('Arial', self._fs(11)))
        self.image_label.grid(row=1, column=0, sticky="nsew",
                              padx=self._pd(8), pady=(0, self._pd(8)))

    # ──────────────────────────────────────────────────────────────────────
    # Widget logic (unchanged from original)
    # ──────────────────────────────────────────────────────────────────────

    def _poll_log_queue(self):
        try:
            while True:
                msg = self._log_queue.get_nowait()
                self.log_text.configure(state="normal")
                self.log_text.insert("end", msg + "\n")
                self.log_text.see("end")
                self.log_text.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(100, self._poll_log_queue)

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _toggle_nclust_entry(self):
        state = "disabled" if self.auto_k_var.get() else "normal"
        self.nclust_entry.configure(state=state)

    def _on_method_change(self):
        method = self.method_var.get()
        for w in [self.nclust_label, self.nclust_entry, self.auto_k_check,
                  self.linkage_label, self.linkage_menu,
                  self.eps_label, self.eps_entry,
                  self.minsamp_label, self.minsamp_entry,
                  self.kmed_label, self.kmed_entry]:
            w.grid_remove()

        if method == "agglomerative":
            self.nclust_label.grid(); self.nclust_entry.grid()
            self.auto_k_check.grid()
            self.linkage_label.grid(); self.linkage_menu.grid()
            self._toggle_nclust_entry()
        elif method == "dbscan":
            self.eps_label.grid();     self.eps_entry.grid()
            self.minsamp_label.grid(); self.minsamp_entry.grid()
        elif method == "kmedoids":
            self.nclust_label.grid(); self.nclust_entry.grid()
            self.kmed_label.grid();   self.kmed_entry.grid()

    def _on_cpu_change(self, n):
        self.n_cpus_var.set(str(n))
        self.cpu_label_val.configure(text=str(n))

    def _browse_file(self, var, title, filetypes):
        recent_dirs = settings.get_recent_input_dirs()
        path = filedialog.askopenfilename(
            title=f"Select {title}",
            filetypes=[(title, filetypes), ("All files", "*.*")],
            initialdir=recent_dirs[0] if recent_dirs else None,
        )
        if path:
            var.set(path)
            settings.add_recent(title.lower(), path)
            settings.add_recent_input_dir(str(Path(path).parent))

    def _browse_files(self, var, title, filetypes):
        recent_dirs = settings.get_recent_input_dirs()
        paths = filedialog.askopenfilenames(
            title=f"Select {title} file(s)",
            filetypes=[(title, filetypes), ("All files", "*.*")],
            initialdir=recent_dirs[0] if recent_dirs else None,
        )
        if paths:
            joined = "; ".join(paths)
            var.set(joined)
            settings.add_recent(title.lower(), joined)
            settings.add_recent_input_dir(str(Path(paths[0]).parent))

    def _browse_directory(self, var):
        recent_dirs = settings.get_recent_output_dirs()
        path = filedialog.askdirectory(
            title="Select output directory",
            initialdir=recent_dirs[0] if recent_dirs else None,
        )
        if path:
            var.set(path)
            settings.add_recent('outdir', path)
            settings.add_recent_output_dir(path)

    def _show_recent(self, key, var):
        recent = settings.get_recent(key)
        if not recent:
            messagebox.showinfo("No recent files",
                                f"No recently used {key.upper()} files found.")
            return
        menu = tk.Menu(self, tearoff=0, bg=COLORS['bg_input'], fg=COLORS['fg'])
        for path in recent:
            menu.add_command(label=path, command=lambda p=path: var.set(p))
        menu.post(self.winfo_pointerx(), self.winfo_pointery())

    def _open_output_folder(self):
        if not self._output_dir or not os.path.exists(self._output_dir):
            messagebox.showwarning("No Results", "No output directory available.")
            return
        import subprocess
        subprocess.Popen(['xdg-open', self._output_dir])

    def _refresh_results(self):
        if not self._output_dir:
            return
        plot_files = []
        if os.path.exists(self._output_dir):
            for fname in os.listdir(self._output_dir):
                if fname.endswith(('.png', '.jpg', '.pdf')):
                    plot_files.append(fname)
        if plot_files:
            self.plot_selector.configure(values=sorted(plot_files))
            if self._current_plot_name in plot_files:
                self.plot_selector.set(self._current_plot_name)
            else:
                self.plot_selector.set(plot_files[0])
            self._on_plot_select()

    def _on_plot_select(self):
        plot_name = self.plot_selector.get()
        if not plot_name or plot_name == "(no results yet)":
            return
        self._current_plot_name = plot_name
        plot_path = os.path.join(self._output_dir, plot_name)
        try:
            from PIL import Image, ImageTk
            img = Image.open(plot_path)
            w, h = img.size
            max_w = max(300, self.image_label.winfo_width()  - 20)
            max_h = max(200, self.image_label.winfo_height() - 20)
            if max_w < 100: max_w = 800
            if max_h < 100: max_h = 600
            scale = min(max_w / w, max_h / h, 1.0)
            new_size = (int(w * scale), int(h * scale))
            try:
                img = img.resize(new_size, Image.Resampling.LANCZOS)
            except AttributeError:
                img = img.resize(new_size, Image.ANTIALIAS)
            photo = ImageTk.PhotoImage(img)
            self.image_label.configure(image=photo, text="")
            self.image_label._photo = photo
        except Exception as e:
            self.image_label.configure(text=f"Could not load image:\n{e}")

    def _on_run(self):
        if self._running:
            messagebox.showwarning("Already Running", "Pipeline is already running.")
            return
        if not self.matrix_var.get():
            if not self.psf_var.get() or not self.dcd_var.get():
                messagebox.showerror(
                    "Missing Input",
                    "Please provide PSF + DCD files or a distance matrix.")
                return

        argv = self._build_argv()
        if argv is None:
            return

        self._running = True
        self.run_btn.config(text="Running…", state="disabled",
                            bg=COLORS['button_disabled'])
        self._log("Starting clustering pipeline…")
        self._show_tab("log")

        thread = threading.Thread(target=self._run_pipeline, args=(argv,), daemon=True)
        thread.start()

    def _build_argv(self):
        argv = []
        matrix_path = self.matrix_var.get().strip()
        psf_path    = self.psf_var.get().strip()
        dcd_str     = self.dcd_var.get().strip()

        if matrix_path:
            argv += ["--load-matrix", matrix_path]
        elif psf_path and dcd_str:
            argv += ["--psf", psf_path, "--dcd"]
            for p in dcd_str.split():
                argv.append(p)
        else:
            messagebox.showerror(
                "Missing input",
                "Provide PSF + DCD files, or a cached RMSD matrix.")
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
            eps = self.eps_var.get().strip()
            if eps:
                argv += ["--eps", eps]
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

    def _run_pipeline(self, argv):
        root_logger = logging.getLogger()
        handler = QueueHandler(self._log_queue)
        handler.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%H:%M:%S"))
        root_logger.addHandler(handler)
        root_logger.setLevel(
            logging.DEBUG if self.verbose_var.get() else logging.INFO)

        try:
            from .cli import main as cli_main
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
        if success:
            self._update_status_bar("Done", 1.0)
            self._refresh_results()
            self._show_tab("results")
        else:
            self._update_status_bar("Pipeline failed", 0.0)
        self.run_btn.config(text="▶ Run Clustering", state="normal",
                            bg=COLORS['button'])

    def _progress_callback(self, step: str, fraction: float):
        self.after(0, self._update_status_bar, step, fraction)

    def _dendrogram_ready_callback(self, Z, auto_k: int) -> int:
        self._pending_Z    = Z
        self._pending_auto_k = auto_k
        self._dendrogram_resume_event.clear()
        self.after(0, self._show_dendrogram_review)
        self._dendrogram_resume_event.wait()
        return self._user_n_clusters

    def _show_dendrogram_review(self):
        import tempfile
        from .visualization import render_dendrogram

        Z      = self._pending_Z
        auto_k = self._pending_auto_k
        n      = len(Z) + 1

        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        tmp.close()
        try:
            render_dendrogram(Z, tmp.name, n, cut_n_clusters=auto_k)
            self._display_plot_path(tmp.name)
        except Exception as e:
            self.image_label.configure(
                image=None, text=f"Could not render dendrogram:\n{e}")

        self._user_n_clusters = auto_k
        self._dendrogram_resume_event.set()

    def _display_plot_path(self, path: str):
        try:
            from PIL import Image, ImageTk
            img = Image.open(path)
            w, h = img.size
            max_w = max(300, self.image_label.winfo_width()  - 20)
            max_h = max(200, self.image_label.winfo_height() - 20)
            if max_w < 100: max_w = 800
            if max_h < 100: max_h = 600
            scale = min(max_w / w, max_h / h, 1.0)
            new_size = (int(w * scale), int(h * scale))
            try:
                img = img.resize(new_size, Image.Resampling.LANCZOS)
            except AttributeError:
                img = img.resize(new_size, Image.ANTIALIAS)
            photo = ImageTk.PhotoImage(img)
            self.image_label.configure(image=photo, text="")
            self.image_label._photo = photo
        except Exception as e:
            self.image_label.configure(
                image=None, text=f"Could not load image:\n{e}")

    def _plots_ready_callback(self, output_dir, result):
        self._plots_decision = None
        self._plots_resume_event.clear()
        self.after(0, self._on_plots_ready, output_dir, result)
        self._plots_resume_event.wait()
        return self._plots_decision

    def _on_plots_ready(self, output_dir, result):
        self._output_dir = str(output_dir)
        self._refresh_results()
        self._show_tab("results")
        self._plots_decision = {"action": "export"}
        self._plots_resume_event.set()

    def _log(self, message):
        self._log_queue.put(message)


# ===================================================================
# Entry point
# ===================================================================

def launch_gui():
    """Launch the RMSD_Cluster GUI."""
    app = RMSDClusterApp()
    app.mainloop()


def main():
    """Launch the RMSD_Cluster GUI."""
    launch_gui()


if __name__ == "__main__":
    main()
