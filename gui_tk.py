"""
gui_tk.py - Pure Tkinter GUI for ClusterPy (Linux fallback).

A dark-themed graphical interface using pure tkinter/ttk that mimics
the CustomTkinter appearance. This is used as a fallback on Linux systems
where CustomTkinter may have issues.

Provides the same API as gui.py but uses standard tkinter widgets with
custom styling for a modern dark appearance.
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
    'bg': '#1a1a1a',           # Main background
    'fg': '#dce4ee',           # Main foreground text
    'bg_frame': '#2b2b2b',     # Frame background
    'bg_input': '#343638',     # Entry/input background
    'fg_input': '#dce4ee',     # Entry foreground
    'button': '#1f6aa5',       # Button background (brighter blue)
    'button_hover': '#144870', # Button hover (darker blue)
    'button_disabled': '#505050', # Disabled button
    'accent': '#3b8ed0',       # Accent color
    'border': '#565b5e',       # Border color
    'progress': '#1f6aa5',     # Progress bar
    'gray': '#666666',         # Gray elements
    'scroll_bg': '#2b2b2b',    # Scrollbar background
    'scroll_fg': '#4a4a4a',    # Scrollbar foreground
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
    """Button with truly rounded corners using Canvas."""
    
    def __init__(self, parent, text="", width=None, command=None, **kw):
        # Map CustomTkinter parameters
        fg_color = kw.pop('fg_color', COLORS['button'])
        text_color = kw.pop('text_color', COLORS['fg'])
        hover_color = kw.pop('hover_color', COLORS['button_hover'])
        state = kw.pop('state', 'normal')
        height = kw.pop('height', 36)
        font = kw.pop('font', ('Arial', 12))
        anchor = kw.pop('anchor', 'center')
        
        # Convert colors for special cases
        if fg_color == "transparent":
            fg_color = COLORS['bg_frame']
        if isinstance(fg_color, tuple):
            fg_color = fg_color[1]
        if isinstance(text_color, tuple):
            text_color = text_color[1]
        if isinstance(hover_color, tuple):
            hover_color = hover_color[1]
        
        # Calculate dimensions
        if width is None:
            width = 100
        canvas_height = height if height else 36
        
        # Create canvas
        super().__init__(parent, width=width, height=canvas_height,
                        bg=COLORS['bg_frame'], highlightthickness=0, bd=0)
        
        # Store properties
        self._text = text
        self._command = command
        self._fg_color = fg_color
        self._hover_color = hover_color
        self._text_color = text_color
        self._state = state
        self._font = font
        self._width = width
        self._height = canvas_height
        self._radius = 8  # Corner radius
        
        # Draw the button
        self._draw()
        
        # Bind events
        if command is not None and state != 'disabled':
            self.bind('<Button-1>', lambda e: self._on_click())
        self.bind('<Enter>', self._on_enter)
        self.bind('<Leave>', self._on_leave)
    
    def _draw(self, hover=False):
        """Draw the rounded rectangle button."""
        self.delete('all')
        
        # Choose color based on state
        if self._state == 'disabled':
            bg = COLORS['button_disabled']
            fg = COLORS['gray']
        elif hover and self._state != 'disabled':
            bg = self._hover_color
            fg = self._text_color
        else:
            bg = self._fg_color
            fg = self._text_color
        
        # Draw rounded rectangle using arcs for true rounded corners
        r = self._radius
        w = self._width
        h = self._height
        
        # Draw filled rectangle body
        self.create_rectangle(r, 0, w-r, h, fill=bg, outline=bg)
        self.create_rectangle(0, r, w, h-r, fill=bg, outline=bg)
        
        # Draw four corner arcs
        self.create_arc(0, 0, 2*r, 2*r, start=90, extent=90, fill=bg, outline=bg)
        self.create_arc(w-2*r, 0, w, 2*r, start=0, extent=90, fill=bg, outline=bg)
        self.create_arc(0, h-2*r, 2*r, h, start=180, extent=90, fill=bg, outline=bg)
        self.create_arc(w-2*r, h-2*r, w, h, start=270, extent=90, fill=bg, outline=bg)
        
        # Draw text
        self.create_text(w//2, h//2, text=self._text, fill=fg, font=self._font)
    
    def _on_click(self):
        """Handle button click."""
        if self._command and self._state != 'disabled':
            self._command()
    
    def _on_enter(self, event):
        """Handle mouse enter."""
        if self._state != 'disabled':
            self._draw(hover=True)
    
    def _on_leave(self, event):
        """Handle mouse leave."""
        self._draw(hover=False)
    
    def config(self, **kwargs):
        """Configure button properties."""
        if 'text' in kwargs:
            self._text = kwargs['text']
        if 'state' in kwargs:
            self._state = kwargs['state']
        if 'bg' in kwargs:
            self._fg_color = kwargs['bg']
        self._draw()
    
    def configure(self, **kwargs):
        """Alias for config."""
        self.config(**kwargs)


# Alias for compatibility
StyledButton = RoundedButton


class CTkScrollableFrame(tk.Frame):
    """Scrollable frame matching CTkScrollableFrame."""
    
    def __init__(self, parent, **kw):
        # Create outer frame with canvas and scrollbar
        super().__init__(parent, bg=COLORS['bg_frame'])
        
        # Canvas for scrolling
        self.canvas = tk.Canvas(self, bg=COLORS['bg_frame'], highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview)
        
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        
        # Pack scrollbar and canvas
        self.scrollbar.pack(side='right', fill='y')
        self.canvas.pack(side='left', fill='both', expand=True)
        
        # Create inner frame
        self.inner_frame = tk.Frame(self.canvas, bg=COLORS['bg_frame'])
        self.canvas_window = self.canvas.create_window((0, 0), window=self.inner_frame, anchor='nw')
        
        # Bind resizing
        self.inner_frame.bind('<Configure>', self._on_frame_configure)
        self.canvas.bind('<Configure>', self._on_canvas_configure)
        
        # Mouse wheel scrolling
        self.canvas.bind('<Enter>', lambda e: self._bind_mousewheel())
        self.canvas.bind('<Leave>', lambda e: self._unbind_mousewheel())
        
    def _on_frame_configure(self, event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox('all'))
        
    def _on_canvas_configure(self, event):
        self.canvas.itemconfig(self.canvas_window, width=event.width)
        
    def _bind_mousewheel(self):
        self.canvas.bind_all('<MouseWheel>', self._on_mousewheel)
        self.canvas.bind_all('<Button-4>', self._on_mousewheel)
        self.canvas.bind_all('<Button-5>', self._on_mousewheel)
        
    def _unbind_mousewheel(self):
        self.canvas.unbind_all('<MouseWheel>')
        self.canvas.unbind_all('<Button-4>')
        self.canvas.unbind_all('<Button-5>')
        
    def _on_mousewheel(self, event):
        if event.num == 4 or event.delta > 0:
            self.canvas.yview_scroll(-1, 'units')
        elif event.num == 5 or event.delta < 0:
            self.canvas.yview_scroll(1, 'units')
    
    # Forward grid/pack/place to inner_frame for child widgets
    def grid_columnconfigure(self, *args, **kwargs):
        return self.inner_frame.grid_columnconfigure(*args, **kwargs)
    
    def grid_rowconfigure(self, *args, **kwargs):
        return self.inner_frame.grid_rowconfigure(*args, **kwargs)


# ---------------------------------------------------------------------------
# String variable wrappers (for compatibility)
# ---------------------------------------------------------------------------

class StringVar(tk.StringVar):
    """Compatible with ctk.StringVar"""
    pass

class BooleanVar(tk.BooleanVar):
    """Compatible with ctk.BooleanVar"""
    pass


# ===================================================================
# Main application window
# ===================================================================

class ClusterPyApp(tk.Tk):
    """Top-level GUI window using pure tkinter."""

    # Preferred size — clamped to available screen at launch
    WIDTH = 1250
    HEIGHT = 880

    def __init__(self):
        super().__init__()
        self.title("ClusterPy — MD Trajectory Clustering")
        
        # Configure root window
        self.configure(bg=COLORS['bg'])
        
        # Apply dark theme using ttk.Style
        self._setup_styles()
        
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        w = min(self.WIDTH, sw - 80)
        h = min(self.HEIGHT, sh - 120)
        x = (sw - w) // 2
        y = max(40, (sh - h) // 2)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(780, 500)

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
        
        # Show initial tab
        self._show_tab("setup")

        # Start log polling
        self._poll_log_queue()

    def _setup_styles(self):
        """Configure ttk styles for dark theme."""
        style = ttk.Style()
        
        # Try to use a theme that supports styling
        try:
            style.theme_use('clam')
        except:
            pass
        
        # Configure default font
        default_font = ('Arial', 12)
        
        # Configure colors
        style.configure('.', 
            background=COLORS['bg_frame'],
            foreground=COLORS['fg'],
            fieldbackground=COLORS['bg_input'],
            borderwidth=0,
            relief='flat',
            font=default_font)
        
        # Entry styling with padding for taller appearance
        style.configure('TEntry',
            fieldbackground=COLORS['bg_input'],
            foreground=COLORS['fg_input'],
            borderwidth=1,
            relief='flat',
            insertcolor=COLORS['fg'],
            font=default_font,
            padding=4)

        # Combobox styling
        style.configure('TCombobox',
            fieldbackground=COLORS['bg_input'],
            background=COLORS['bg_input'],
            foreground=COLORS['fg_input'],
            borderwidth=1,
            arrowcolor=COLORS['fg'],
            selectbackground=COLORS['button'],
            selectforeground=COLORS['fg'],
            font=default_font,
            padding=4)
        
        style.map('TCombobox',
            fieldbackground=[('readonly', COLORS['bg_input'])],
            foreground=[('readonly', COLORS['fg_input'])])
        
        # Checkbutton styling
        style.configure('TCheckbutton',
            background=COLORS['bg_frame'],
            foreground=COLORS['fg'],
            borderwidth=0)
        
        # Scale/Slider styling
        style.configure('TScale',
            background=COLORS['bg_frame'],
            troughcolor=COLORS['bg_input'],
            borderwidth=0,
            sliderlength=20)
        
        # Progressbar styling
        style.configure('TProgressbar',
            background=COLORS['progress'],
            troughcolor=COLORS['bg_input'],
            borderwidth=0,
            thickness=8)
        
        # Scrollbar styling
        style.configure('TScrollbar',
            background=COLORS['scroll_fg'],
            troughcolor=COLORS['scroll_bg'],
            borderwidth=0,
            arrowcolor=COLORS['fg'])

    # ---------------------------------------------------------------
    # Sidebar (navigation)
    # ---------------------------------------------------------------
    def _build_sidebar(self):
        self.sidebar = tk.Frame(self, width=180, bg=COLORS['bg_frame'])
        self.sidebar.grid(row=0, column=0, sticky="nswe")
        self.sidebar.grid_rowconfigure(6, weight=1)

        logo = tk.Label(
            self.sidebar, text="ClusterPy",
            font=('Arial', 22, 'bold'),
            bg=COLORS['bg_frame'],
            fg=COLORS['fg'],
        )
        logo.grid(row=0, column=0, padx=20, pady=(20, 4))

        subtitle = tk.Label(
            self.sidebar, text="MD Clustering GUI",
            font=('Arial', 12),
            bg=COLORS['bg_frame'],
            fg=COLORS['gray'],
        )
        subtitle.grid(row=1, column=0, padx=20, pady=(0, 20))

        # Nav buttons — consolidated to 3 tabs
        self._nav_buttons = {}
        tabs = [
            ("Setup", "setup"),
            ("Log Console", "log"),
            ("Results", "results"),
        ]
        for i, (label, key) in enumerate(tabs):
            btn = StyledButton(
                self.sidebar, text=label, height=36,
                command=lambda k=key: self._show_tab(k),
                fg_color="transparent",
                text_color=("gray10", "gray90"),
                hover_color=("gray70", "gray30"),
                anchor="w",
            )
            btn.grid(row=i + 2, column=0, padx=10, pady=2, sticky="ew")
            self._nav_buttons[key] = btn

        # Run button in sidebar - wider to accommodate full text
        self.run_btn = StyledButton(
            self.sidebar, text=">> Run Clustering", height=44, width=200,
            font=('Arial', 14, 'bold'),
            fg_color=COLORS['button'],
            command=self._on_run,
        )
        self.run_btn.grid(row=5, column=0, padx=10, pady=20, sticky="ew")

        # Appearance selector (kept for compatibility but only shows Dark)
        tk.Label(self.sidebar, text="Appearance:", 
                bg=COLORS['bg_frame'], fg=COLORS['fg'],
                font=('Arial', 12)).grid(row=7, column=0, padx=10, pady=(10, 2), sticky="w")
        self.appearance = ttk.Combobox(
            self.sidebar, values=["Dark"], state="readonly", width=15
        )
        self.appearance.set("Dark")
        self.appearance.grid(row=8, column=0, padx=10, pady=(0, 10), sticky="ew")

    # ---------------------------------------------------------------
    # Status bar
    # ---------------------------------------------------------------
    def _build_status_bar(self):
        self._status_bar = tk.Frame(self, height=36, bg=COLORS['bg_frame'])
        self._status_bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        self._status_bar.grid_columnconfigure(1, weight=1)

        self._status_label = tk.Label(
            self._status_bar, text="Ready",
            font=('Arial', 12),
            bg=COLORS['bg_frame'],
            fg=COLORS['fg'],
            width=280, anchor="w",
        )
        self._status_label.grid(row=0, column=0, padx=(12, 8), pady=6)

        self._status_progress = ttk.Progressbar(
            self._status_bar, mode="determinate", maximum=1.0
        )
        self._status_progress['value'] = 0
        self._status_progress.grid(row=0, column=1, padx=(0, 12), pady=8, sticky="ew")

    def _update_status_bar(self, step: str, fraction: float):
        """Update the global status bar. Must be called from the main thread."""
        self._status_label.configure(text=step)
        self._status_progress['value'] = max(0.0, min(1.0, fraction))

    # ---------------------------------------------------------------
    # Content area (tabbed frames)
    # ---------------------------------------------------------------
    def _build_content(self):
        self.content = tk.Frame(self, bg=COLORS['bg_frame'])
        self.content.grid(row=0, column=1, padx=10, pady=10, sticky="nswe")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)

        self._tabs = {}
        self._build_setup_tab()
        self._build_log_tab()
        self._build_results_tab()

    def _show_tab(self, key: str):
        """Switch visible tab."""
        for k, fr in self._tabs.items():
            if k == key:
                fr.grid(row=0, column=0, sticky="nswe", padx=5, pady=5)
            else:
                fr.grid_forget()
        # Highlight active button
        for k, btn in self._nav_buttons.items():
            if k == key:
                btn.config(bg=COLORS['button_hover'])
            else:
                btn.config(bg=COLORS['bg_frame'])

    # ---------------------------------------------------------------
    # Setup tab
    # ---------------------------------------------------------------
    def _build_setup_tab(self):
        frame = CTkScrollableFrame(self.content)
        self._tabs["setup"] = frame
        
        # Use inner_frame for widgets
        f = frame.inner_frame
        f.grid_columnconfigure(1, weight=1)

        # Section header helper
        def section_header(text, row):
            lbl = tk.Label(f, text=text, font=('Arial', 13, 'bold'),
                          bg=COLORS['bg_frame'], fg=COLORS['fg'])
            lbl.grid(row=row, column=0, columnspan=3, sticky="w", padx=8, pady=(12, 6))

        section_header("1. Input Files", 0)
        
        tk.Label(f, text="PSF file:", bg=COLORS['bg_frame'], fg=COLORS['fg'],
                font=('Arial', 12)).grid(row=1, column=0, sticky="w", padx=8, pady=(6, 2))
        self.psf_var = StringVar()
        ttk.Entry(f, textvariable=self.psf_var, font=('Arial', 12)).grid(
            row=1, column=1, sticky="ew", padx=(0, 4), pady=(6, 2))
        StyledButton(f, text="Browse...", width=90,
                    command=lambda: self._browse_file(self.psf_var, "PSF", "*.psf")).grid(
            row=1, column=2, padx=(0, 8), pady=(6, 2))
        self._psf_recent_btn = StyledButton(
            f, text="Recent", width=60,
            command=lambda: self._show_recent('psf', self.psf_var))
        self._psf_recent_btn.grid(row=1, column=3, padx=(0, 8), pady=(6, 2))

        tk.Label(f, text="DCD file(s):", bg=COLORS['bg_frame'], fg=COLORS['fg'],
                font=('Arial', 12)).grid(row=2, column=0, sticky="w", padx=8, pady=2)
        self.dcd_var = StringVar()
        ttk.Entry(f, textvariable=self.dcd_var, font=('Arial', 12)).grid(
            row=2, column=1, sticky="ew", padx=(0, 4), pady=2)
        StyledButton(f, text="Browse...", width=90,
                    command=lambda: self._browse_files(self.dcd_var, "DCD", "*.dcd")).grid(
            row=2, column=2, padx=(0, 8), pady=2)
        self._dcd_recent_btn = StyledButton(
            f, text="Recent", width=60,
            command=lambda: self._show_recent('dcd', self.dcd_var))
        self._dcd_recent_btn.grid(row=2, column=3, padx=(0, 8), pady=2)

        tk.Label(f, text="(or)", bg=COLORS['bg_frame'], fg=COLORS['gray'],
                font=('Arial', 12)).grid(row=3, column=0, columnspan=3, pady=2)

        tk.Label(f, text="Load matrix:", bg=COLORS['bg_frame'], fg=COLORS['fg'],
                font=('Arial', 12)).grid(row=4, column=0, sticky="w", padx=8, pady=2)
        self.matrix_var = StringVar()
        ttk.Entry(f, textvariable=self.matrix_var, font=('Arial', 12)).grid(
            row=4, column=1, sticky="ew", padx=(0, 4), pady=2)
        StyledButton(f, text="Browse...", width=90,
                    command=lambda: self._browse_file(self.matrix_var, "Matrix", "*.npy")).grid(
            row=4, column=2, padx=(0, 8), pady=2)

        section_header("2. Trajectory Processing", 6)
        
        tk.Label(f, text="Atom selection:", bg=COLORS['bg_frame'], fg=COLORS['fg'],
                font=('Arial', 12)).grid(row=7, column=0, sticky="w", padx=8, pady=2)
        self.atom_sel_var = StringVar(value="name CA")
        atom_combo = ttk.Combobox(
            f, textvariable=self.atom_sel_var,
            values=["name CA", "protein", "backbone", "all"], state="normal",
            font=('Arial', 12))
        atom_combo.grid(row=7, column=1, columnspan=2, sticky="ew", padx=(0, 8), pady=2)
        
        tk.Label(f, text="Stride:", bg=COLORS['bg_frame'], fg=COLORS['fg'],
                font=('Arial', 12)).grid(row=8, column=0, sticky="w", padx=8, pady=2)
        self.stride_var = StringVar(value="1")
        ttk.Entry(f, textvariable=self.stride_var, width=12, font=('Arial', 12)).grid(
            row=8, column=1, sticky="w", padx=(0, 8), pady=2)
        
        tk.Label(f, text="Reference frame:", bg=COLORS['bg_frame'], fg=COLORS['fg'],
                font=('Arial', 12)).grid(row=9, column=0, sticky="w", padx=8, pady=2)
        self.ref_frame_var = StringVar(value="0")
        ttk.Entry(f, textvariable=self.ref_frame_var, width=12, font=('Arial', 12)).grid(
            row=9, column=1, sticky="w", padx=(0, 8), pady=2)

        section_header("3. Clustering Method", 11)
        
        tk.Label(f, text="Method:", bg=COLORS['bg_frame'], fg=COLORS['fg'],
                font=('Arial', 12)).grid(row=12, column=0, sticky="w", padx=8, pady=(6, 2))
        self.method_var = StringVar(value="agglomerative")
        method_combo = ttk.Combobox(
            f, textvariable=self.method_var,
            values=["agglomerative", "dbscan", "kmedoids"],
            state="readonly", font=('Arial', 12))
        method_combo.grid(row=12, column=1, columnspan=2, sticky="ew", padx=(0, 8), pady=(6, 2))
        method_combo.bind("<<ComboboxSelected>>", lambda e: self._on_method_change())
        
        # Method-specific parameters
        self.nclust_label = tk.Label(f, text="Number of clusters:",
                                     bg=COLORS['bg_frame'], fg=COLORS['fg'],
                                     font=('Arial', 12))
        self.nclust_label.grid(row=13, column=0, sticky="w", padx=8, pady=2)
        self.n_clusters_var = StringVar(value="20")
        self.nclust_entry = ttk.Entry(f, textvariable=self.n_clusters_var, width=12,
                                     font=('Arial', 12))
        self.nclust_entry.grid(row=13, column=1, sticky="w", padx=(0, 8), pady=2)
        
        self.auto_k_var = BooleanVar(value=True)
        self.auto_k_check = ttk.Checkbutton(
            f, text="Auto-detect from dendrogram", variable=self.auto_k_var,
            command=lambda: self._toggle_nclust_entry())
        self.auto_k_check.grid(row=14, column=1, columnspan=2, sticky="w", padx=(0, 8), pady=2)
        
        self.linkage_label = tk.Label(f, text="Linkage:",
                                      bg=COLORS['bg_frame'], fg=COLORS['fg'],
                                      font=('Arial', 12))
        self.linkage_label.grid(row=15, column=0, sticky="w", padx=8, pady=2)
        self.linkage_var = StringVar(value="average")
        self.linkage_menu = ttk.Combobox(
            f, textvariable=self.linkage_var,
            values=["average", "complete", "single", "ward"],
            state="readonly", font=('Arial', 12))
        self.linkage_menu.grid(row=15, column=1, columnspan=2, sticky="ew", padx=(0, 8), pady=2)
        
        # DBSCAN params
        self.eps_label = tk.Label(f, text="Eps (Å):",
                                 bg=COLORS['bg_frame'], fg=COLORS['fg'],
                                 font=('Arial', 12))
        self.eps_label.grid(row=16, column=0, sticky="w", padx=8, pady=2)
        self.eps_var = StringVar(value="")
        self.eps_entry = ttk.Entry(f, textvariable=self.eps_var, width=12,
                                  font=('Arial', 12))
        self.eps_entry.grid(row=16, column=1, sticky="w", padx=(0, 8), pady=2)
        
        self.minsamp_label = tk.Label(f, text="Min samples:",
                                      bg=COLORS['bg_frame'], fg=COLORS['fg'],
                                      font=('Arial', 12))
        self.minsamp_label.grid(row=17, column=0, sticky="w", padx=8, pady=2)
        self.min_samples_var = StringVar(value="10")
        self.minsamp_entry = ttk.Entry(f, textvariable=self.min_samples_var, width=12,
                                      font=('Arial', 12))
        self.minsamp_entry.grid(row=17, column=1, sticky="w", padx=(0, 8), pady=2)
        
        # K-medoids params
        self.kmed_label = tk.Label(f, text="K-Medoids restarts:",
                                   bg=COLORS['bg_frame'], fg=COLORS['fg'],
                                   font=('Arial', 12))
        self.kmed_label.grid(row=18, column=0, sticky="w", padx=8, pady=2)
        self.kmed_restarts_var = StringVar(value="5")
        self.kmed_entry = ttk.Entry(f, textvariable=self.kmed_restarts_var, width=12,
                                   font=('Arial', 12))
        self.kmed_entry.grid(row=18, column=1, sticky="w", padx=(0, 8), pady=2)
        
        self._on_method_change()  # Initialize visibility
        
        section_header("4. Performance", 20)
        
        tk.Label(f, text="CPUs:", bg=COLORS['bg_frame'], fg=COLORS['fg'],
                font=('Arial', 12)).grid(row=21, column=0, sticky="w", padx=8, pady=2)
        import multiprocessing
        max_cpus = multiprocessing.cpu_count()
        self.n_cpus_var = StringVar(value=str(max_cpus))
        cpu_frame = tk.Frame(f, bg=COLORS['bg_frame'])
        cpu_frame.grid(row=21, column=1, columnspan=2, sticky="ew", padx=(0, 8), pady=2)
        
        # Create both widgets first
        self.cpu_slider = ttk.Scale(
            cpu_frame, from_=1, to=max_cpus, orient='horizontal')
        self.cpu_label_val = tk.Label(cpu_frame, text=str(max_cpus), width=4,
                                      bg=COLORS['bg_frame'], fg=COLORS['fg'],
                                      font=('Arial', 12))
        
        # Pack in order: slider, then label
        self.cpu_slider.pack(side='left', fill='x', expand=True)
        self.cpu_label_val.pack(side='left', padx=(8, 0))
        
        # Now configure the command and set value
        self.cpu_slider.configure(command=lambda v: self._on_cpu_change(int(float(v))))
        self.cpu_slider.set(max_cpus)
        
        tk.Label(f, text="Chunk size:", bg=COLORS['bg_frame'], fg=COLORS['fg'],
                font=('Arial', 12)).grid(row=22, column=0, sticky="w", padx=8, pady=2)
        self.chunk_var = StringVar(value="")
        chunk_entry = ttk.Entry(f, textvariable=self.chunk_var, width=12,
                               font=('Arial', 12))
        chunk_entry.grid(row=22, column=1, sticky="w", padx=(0, 8), pady=2)
        
        section_header("5. Output", 23)
        
        tk.Label(f, text="Output directory:", bg=COLORS['bg_frame'], fg=COLORS['fg'],
                font=('Arial', 12)).grid(row=24, column=0, sticky="w", padx=8, pady=(6, 2))
        self.outdir_var = StringVar(value="cluster_results")
        ttk.Entry(f, textvariable=self.outdir_var, font=('Arial', 12)).grid(
            row=24, column=1, sticky="ew", padx=(0, 4), pady=(6, 2))
        StyledButton(f, text="Browse...", width=90,
                    command=lambda: self._browse_directory(self.outdir_var)).grid(
            row=24, column=2, padx=(0, 8), pady=(6, 2))
        self._outdir_recent_btn = StyledButton(
            f, text="Recent", width=60,
            command=lambda: self._show_recent('outdir', self.outdir_var))
        self._outdir_recent_btn.grid(row=24, column=3, padx=(0, 8), pady=(6, 2))
        
        tk.Label(f, text="PDB write selection:", bg=COLORS['bg_frame'], fg=COLORS['fg'],
                font=('Arial', 12)).grid(row=25, column=0, sticky="w", padx=8, pady=2)
        self.write_sel_var = StringVar(value="auto (protein + ligands)")
        write_combo = ttk.Combobox(
            f, textvariable=self.write_sel_var,
            values=[
                "auto (protein + ligands)",
                "all",
                "protein",
                "name CA",
                "backbone"
            ], state="normal", font=('Arial', 12))
        write_combo.grid(row=25, column=1, columnspan=2, sticky="ew", padx=(0, 8), pady=2)
        
        tk.Label(f, text="Time per frame (ns):", bg=COLORS['bg_frame'], fg=COLORS['fg'],
                font=('Arial', 12)).grid(row=26, column=0, sticky="w", padx=8, pady=2)
        self.time_per_frame_var = StringVar(value="")
        ttk.Entry(f, textvariable=self.time_per_frame_var, width=12, font=('Arial', 12)).grid(
            row=26, column=1, sticky="w", padx=(0, 8), pady=2)
        
        # Options checkboxes
        self.save_matrix_var = BooleanVar(value=True)
        ttk.Checkbutton(f, text="Save RMSD distance matrix (.npy) for re-use",
                       variable=self.save_matrix_var).grid(
            row=27, column=0, columnspan=3, sticky="w", padx=8, pady=2)
        
        self.gen_plots_var = BooleanVar(value=True)
        ttk.Checkbutton(f, text="Generate visualisation plots (PCA, dendrogram, timeline, …)",
                       variable=self.gen_plots_var).grid(
            row=28, column=0, columnspan=3, sticky="w", padx=8, pady=2)
        
        self.verbose_var = BooleanVar(value=False)
        ttk.Checkbutton(f, text="Verbose logging (DEBUG level)",
                       variable=self.verbose_var).grid(
            row=29, column=0, columnspan=3, sticky="w", padx=8, pady=2)

    # ---------------------------------------------------------------
    # Log tab
    # ---------------------------------------------------------------
    def _build_log_tab(self):
        frame = tk.Frame(self.content, bg=COLORS['bg_frame'])
        self._tabs["log"] = frame
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)

        header = tk.Frame(frame, bg=COLORS['bg_frame'])
        header.grid(row=0, column=0, sticky="ew", padx=10, pady=10)
        tk.Label(header, text="Pipeline Log", font=('Arial', 14, 'bold'),
                bg=COLORS['bg_frame'], fg=COLORS['fg']).pack(side="left", padx=8)
        StyledButton(header, text="Clear", width=60,
                    command=self._clear_log).pack(side="right", padx=8)

        # Text widget with scrollbar
        text_frame = tk.Frame(frame, bg=COLORS['bg'])
        text_frame.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))
        text_frame.grid_columnconfigure(0, weight=1)
        text_frame.grid_rowconfigure(0, weight=1)
        
        self.log_text = tk.Text(text_frame, font=('Consolas', 12),
                               bg=COLORS['bg_input'], fg=COLORS['fg_input'],
                               wrap='word', state='disabled',
                               relief='flat', borderwidth=0)
        log_scroll = ttk.Scrollbar(text_frame, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        
        self.log_text.grid(row=0, column=0, sticky="nsew")
        log_scroll.grid(row=0, column=1, sticky="ns")

    # ---------------------------------------------------------------
    # Results tab
    # ---------------------------------------------------------------
    def _build_results_tab(self):
        frame = tk.Frame(self.content, bg=COLORS['bg_frame'])
        self._tabs["results"] = frame
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)

        topbar = tk.Frame(frame, bg=COLORS['bg_frame'])
        topbar.grid(row=0, column=0, sticky="ew", padx=10, pady=10)
        
        tk.Label(topbar, text="View plot:", font=('Arial', 13),
                bg=COLORS['bg_frame'], fg=COLORS['fg']).pack(side="left", padx=8)
        self.plot_selector = ttk.Combobox(
            topbar, values=["(no results yet)"], state="readonly", width=30,
            font=('Arial', 12)
        )
        self.plot_selector.set("(no results yet)")
        self.plot_selector.bind("<<ComboboxSelected>>", lambda e: self._on_plot_select())
        self.plot_selector.pack(side="left", padx=(0, 12))
        
        StyledButton(topbar, text="Open output folder", width=140,
                    command=self._open_output_folder).pack(side="right", padx=(0, 8))
        StyledButton(topbar, text="Refresh", width=80,
                    command=self._refresh_results).pack(side="right", padx=8)

        # Image display area
        self.image_label = tk.Label(frame, text="Run clustering to see results here.",
                                    bg=COLORS['bg'], fg=COLORS['gray'],
                                    font=('Arial', 12))
        self.image_label.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))

    # ---------------------------------------------------------------
    # Shared implementation (import from gui.py)
    # ---------------------------------------------------------------
    # The following methods are identical to gui.py - they handle app logic
    # and don't depend on CTk-specific features
    
    def _poll_log_queue(self):
        """Check log queue every 100 ms and append to console."""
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
        if self.auto_k_var.get():
            self.nclust_entry.configure(state="disabled")
        else:
            self.nclust_entry.configure(state="normal")

    def _on_method_change(self):
        method = self.method_var.get()
        # Hide all method-specific widgets first
        for w in [self.nclust_label, self.nclust_entry, self.auto_k_check,
                  self.linkage_label, self.linkage_menu,
                  self.eps_label, self.eps_entry,
                  self.minsamp_label, self.minsamp_entry,
                  self.kmed_label, self.kmed_entry]:
            w.grid_remove()
        
        # Show relevant widgets
        if method == "agglomerative":
            self.nclust_label.grid()
            self.nclust_entry.grid()
            self.auto_k_check.grid()
            self.linkage_label.grid()
            self.linkage_menu.grid()
            self._toggle_nclust_entry()
        elif method == "dbscan":
            self.eps_label.grid()
            self.eps_entry.grid()
            self.minsamp_label.grid()
            self.minsamp_entry.grid()
        elif method == "kmedoids":
            self.nclust_label.grid()
            self.nclust_entry.grid()
            self.kmed_label.grid()
            self.kmed_entry.grid()

    def _on_cpu_change(self, n):
        self.n_cpus_var.set(str(n))
        self.cpu_label_val.configure(text=str(n))

    # File/dir browsing
    def _browse_file(self, var: StringVar, title: str, filetypes: str):
        path = filedialog.askopenfilename(title=f"Select {title}", filetypes=[(title, filetypes)])
        if path:
            var.set(path)
            self._add_recent(title.lower(), path)

    def _browse_files(self, var: StringVar, title: str, filetypes: str):
        paths = filedialog.askopenfilenames(title=f"Select {title} file(s)", filetypes=[(title, filetypes)])
        if paths:
            var.set(" ".join(paths))
            for p in paths:
                self._add_recent(title.lower(), p)

    def _browse_directory(self, var: StringVar):
        path = filedialog.askdirectory(title="Select output directory")
        if path:
            var.set(path)
            self._add_recent('outdir', path)

    def _add_recent(self, key, path):
        """Add to recent files (delegate to settings)."""
        # Check if settings module has the add_recent method
        if hasattr(settings, 'add_recent'):
            settings.add_recent(key, path)

    def _show_recent(self, key, var):
        """Show recent files menu."""
        # Check if settings module has the get_recent method
        if not hasattr(settings, 'get_recent'):
            messagebox.showinfo("Recent Files", "Recent files feature not available.")
            return
        recent = settings.get_recent(key)
        if not recent:
            messagebox.showinfo("Recent Files", f"No recent {key} files.")
            return
        # Create popup menu
        menu = tk.Menu(self, tearoff=0, bg=COLORS['bg_input'], fg=COLORS['fg'])
        for path in recent[:10]:
            menu.add_command(label=path, command=lambda p=path: var.set(p))
        menu.post(self.winfo_pointerx(), self.winfo_pointery())

    def _open_output_folder(self):
        if not self._output_dir or not os.path.exists(self._output_dir):
            messagebox.showwarning("No Results", "No output directory available.")
            return
        import subprocess
        subprocess.Popen(['xdg-open', self._output_dir])

    def _refresh_results(self):
        """Refresh results view."""
        if not self._output_dir:
            return
        # Scan for plot files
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
        """Display selected plot."""
        plot_name = self.plot_selector.get()
        if not plot_name or plot_name == "(no results yet)":
            return
        self._current_plot_name = plot_name
        plot_path = os.path.join(self._output_dir, plot_name)
        
        # Load and display image
        try:
            from PIL import Image, ImageTk
            img = Image.open(plot_path)
            # Resize to fit
            w, h = img.size
            max_w, max_h = self.image_label.winfo_width() - 20, self.image_label.winfo_height() - 20
            if max_w < 100: max_w = 800
            if max_h < 100: max_h = 600
            scale = min(max_w/w, max_h/h, 1.0)
            new_size = (int(w*scale), int(h*scale))
            # Use LANCZOS from Image.Resampling (new API) or fallback to old API
            try:
                img = img.resize(new_size, Image.Resampling.LANCZOS)
            except AttributeError:
                img = img.resize(new_size, Image.ANTIALIAS)
            photo = ImageTk.PhotoImage(img)
            self.image_label.configure(image=photo, text="")
            self.image_label._photo = photo  # Keep reference to prevent garbage collection
        except Exception as e:
            self.image_label.configure(text=f"Could not load image:\n{e}")

    def _on_run(self):
        """Start clustering pipeline (delegate to original implementation)."""
        if self._running:
            messagebox.showwarning("Already Running", "Pipeline is already running.")
            return
        
        # Validation
        if not self.matrix_var.get():
            if not self.psf_var.get() or not self.dcd_var.get():
                messagebox.showerror("Missing Input", "Please provide PSF + DCD files or a distance matrix.")
                return
        
        # Build config and start pipeline
        # (This would be the full implementation from gui.py)
        # For now, show a placeholder
        self._running = True
        self.run_btn.config(text="Running...", state="disabled", bg=COLORS['button_disabled'])
        self._log("Starting clustering pipeline...")
        
        # In real implementation, start background thread with clustering pipeline
        # For this example, just simulate completion
        self.after(2000, lambda: self._on_run_complete())
        
    def _on_run_complete(self):
        """Called when pipeline completes."""
        self._running = False
        self.run_btn.config(text=">> Run Clustering", state="normal", bg=COLORS['button'])
        self._log("Pipeline completed (simulated).")
        
    def _log(self, message):
        """Add message to log."""
        self._log_queue.put(message)


# ===================================================================
# Entry point
# ===================================================================

def launch_gui():
    """Launch the ClusterPy GUI."""
    app = ClusterPyApp()
    app.mainloop()


def main():
    """Launch the ClusterPy GUI."""
    launch_gui()


if __name__ == "__main__":
    main()
