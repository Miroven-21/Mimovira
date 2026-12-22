"""Desktop layout, palette and widgets. Icons are loaded once when the window opens."""

import sys
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from identity import NAME


def nav_icon(page: str, selected: bool = False) -> str:
    key = page.lower().replace(" ", "-")
    return key + "-active" if selected else key


BG = "#111119"
SIDE = "#16161f"
PANEL = "#191a23"
HERO = "#211f34"
INK = "#f4f3fa"
DIM = "#aaaabd"
ACC = "#c5afff"
GREEN = "#7fdec6"
FONT = "Segoe UI" if sys.platform == "win32" else "Inter"


def font(size=14, bold=False):
    return (FONT, -size, "bold" if bold else "normal")


def setup(a):
    root = a.root
    root.configure(bg=BG)
    assets = Path(__file__).resolve().parent / "assets"
    a.icons = im = {
        path.stem: tk.PhotoImage(master=root, file=str(path)) for path in assets.glob("*.png")
    }
    root.iconphoto(True, im["logo"])
    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure(".", background=BG, foreground=INK, font=font(), borderwidth=0, focuscolor=ACC)
    for key, bg in (("", BG), ("Panel.", PANEL), ("Hero.", HERO), ("Side.", SIDE)):
        for item in ("TFrame", "TLabel", "TCheckbutton"):
            s.configure(key + item, background=bg)
    for name, color, size, bold in [
        ("Page", INK, 28, 1),
        ("Title", INK, 23, 1),
        ("Sub", INK, 16, 1),
        ("Muted", DIM, 13, 0),
        ("Metric", INK, 28, 1),
        ("MetricCaption", DIM, 13, 0),
        ("Quiet", DIM, 13, 0),
        ("Caps", ACC, 11, 1),
    ]:
        s.configure(
            name + ".TLabel",
            foreground=color,
            font=font(size, bold),
            background=PANEL if name in ("Quiet", "Metric", "MetricCaption") else BG,
        )
    # Use native fills for variable-sized areas. Tk tiles the middle of a
    # stretched PhotoImage, which makes work grow with the whole surface.
    for name, bg, edge in [("Card", PANEL, "#2b2c39"), ("Banner", HERO, "#38344f")]:
        s.configure(
            name + ".TFrame",
            background=bg,
            relief="solid",
            borderwidth=1,
            bordercolor=edge,
            lightcolor=bg,
            darkcolor=bg,
        )
    for name, bg, hover, fg, padding in [
        ("", "#2a2c3a", "#38394d", INK, (20, 16)),
        ("Compact.", "#2a2c3a", "#38394d", INK, (12, 11)),
        ("Pose.", "#2a2c3a", "#38394d", INK, (7, 10)),
        ("Nav.", SIDE, "#22212f", DIM, (20, 16)),
        ("Selected.Nav.", "#302841", "#41345b", ACC, (20, 16)),
        ("Accent.", "#bda6ff", "#d3c3ff", "#251b39", (25, 18)),
        ("Stop.", "#ffabb9", "#ffc3ca", "#321726", (25, 18)),
    ]:
        st = name + "TButton"
        edge = "#393b4a" if bg == "#2a2c3a" else bg
        s.layout(
            st,
            [
                (
                    "Button.border",
                    {
                        "sticky": "nswe",
                        "children": [
                            (
                                "Button.padding",
                                {
                                    "sticky": "nswe",
                                    "children": [("Button.label", {"sticky": "nswe"})],
                                },
                            )
                        ],
                    },
                )
            ],
        )
        s.configure(
            st,
            padding=padding,
            background=bg,
            foreground=fg,
            relief="flat",
            borderwidth=1,
            lightcolor=bg,
            darkcolor=bg,
            bordercolor=edge,
            font=font(
                12 if name == "Pose." else 13 if name == "Compact." else 14,
                name not in ("Nav.", "Compact.", "Pose.", ""),
            ),
            anchor="w" if "Nav" in name else "center",
            width=0,
        )
        colors = [("disabled", "#252634"), ("pressed", bg), ("active", hover), ("focus", hover)]
        s.map(
            st,
            background=colors,
            lightcolor=colors,
            darkcolor=colors,
            bordercolor=[("disabled", "#333441"), ("focus", ACC), ("active", hover)],
            foreground=[("disabled", "#9393a5"), ("active", INK if name == "Nav." else fg)],
        )

    def image(name, base, *states):
        s.element_create(
            name, "image", im[base], *((state, im[pic]) for state, pic in states), sticky=""
        )

    image("toggle", "off", ("selected", "on"))
    for st in ("TCheckbutton", "Panel.TCheckbutton"):
        s.layout(
            st,
            [
                ("toggle", {"side": "left", "sticky": ""}),
                ("Checkbutton.label", {"side": "left", "sticky": "w"}),
            ],
        )
        s.configure(st, font=font(13), padding=(0, 3))
        base = PANEL if st.startswith("Panel") else BG
        s.map(
            st,
            background=[("disabled", base), ("active", base)],
            foreground=[("disabled", "#9696a6"), ("active", ACC), ("focus", ACC)],
        )
    for name in ("TEntry", "TCombobox"):
        field = "#101119"
        s.configure(
            name,
            padding=(16, 14),
            fieldbackground=field,
            foreground=INK,
            arrowcolor=DIM,
            arrowsize=14,
            bordercolor="#393949",
            lightcolor=field,
            darkcolor=field,
            background=field,
            insertcolor=INK,
            selectbackground="#54477a",
        )
        s.map(
            name,
            foreground=[("disabled", DIM), ("readonly", INK)],
            bordercolor=[("focus", ACC), ("active", "#56576c")],
            lightcolor=[("focus", field)],
            darkcolor=[("focus", field)],
            background=[("active", "#252634"), ("readonly", field)],
            fieldbackground=[("disabled", field), ("readonly", field)],
        )
    root.option_add("*TCombobox*Listbox.background", PANEL)
    root.option_add("*TCombobox*Listbox.foreground", INK)
    root.option_add("*TCombobox*Listbox.selectBackground", "#554581")
    root.option_add("*TCombobox*Listbox.selectForeground", INK)
    root.option_add("*TCombobox*Listbox.font", font())
    s.configure(
        "Treeview",
        rowheight=32,
        background=PANEL,
        fieldbackground=PANEL,
        bordercolor=BG,
        foreground=INK,
    )
    s.map("Treeview", background=[("selected", "#44385e")], foreground=[("selected", INK)])
    s.configure(
        "Treeview.Heading",
        background="#292938",
        font=font(13, True),
        padding=8,
        relief="flat",
        borderwidth=0,
    )
    s.map("Treeview.Heading", background=[("active", "#353448")])
    for ori in ("Vertical", "Horizontal"):
        st = ori + ".TScrollbar"
        s.configure(
            st,
            background="#38384d",
            troughcolor=BG,
            arrowcolor=DIM,
            lightcolor="#38384d",
            darkcolor="#38384d",
            bordercolor=BG,
            arrowsize=12,
        )
        s.map(st, background=[("active", "#55516e")])
    s.configure(
        "TNotebook",
        background=BG,
        borderwidth=0,
        tabmargins=(0, 0, 0, 12),
        lightcolor=BG,
        darkcolor=BG,
        bordercolor=BG,
    )
    s.configure(
        "TNotebook.Tab",
        padding=(20, 13),
        background=BG,
        foreground=DIM,
        font=font(13, True),
        bordercolor=BG,
        lightcolor=BG,
        darkcolor=BG,
    )
    tabs = [("selected", "#37304c"), ("active", "#22212f")]
    s.map(
        "TNotebook.Tab",
        foreground=[("selected", ACC)],
        background=tabs,
        lightcolor=tabs,
        darkcolor=tabs,
        bordercolor=tabs,
    )
    image("Modern.Horizontal.Scale.slider", "slider")
    s.layout(
        "Horizontal.TScale",
        [
            (
                "Horizontal.Scale.trough",
                {
                    "sticky": "ew",
                    "children": [
                        ("Modern.Horizontal.Scale.slider", {"side": "left", "sticky": ""})
                    ],
                },
            )
        ],
    )
    s.configure(
        "Horizontal.TScale",
        background=BG,
        troughcolor="#292937",
        bordercolor=BG,
        lightcolor=BG,
        darkcolor=BG,
        borderwidth=0,
    )
    s.configure(
        "Horizontal.TProgressbar",
        background=ACC,
        lightcolor=ACC,
        darkcolor=ACC,
        troughcolor="#343442",
        bordercolor="#343442",
        thickness=6,
        borderwidth=0,
    )
    root.option_add("*TEntry.font", font())
    root.option_add("*TCombobox.font", font())
    root.option_add("*TButton.cursor", "hand2")


def label(parent, text="", size=14, color=INK, bold=False, bg=BG, **kw):
    return tk.Label(
        parent,
        text=text,
        font=font(size, bold),
        fg=color,
        bg=bg,
        bd=0,
        highlightthickness=0,
        padx=0,
        pady=0,
        anchor="w",
        **kw,
    )


def shell(a, version, specs):
    bar = tk.Frame(a.root, bg=SIDE, width=211)
    bar.pack(side="left", fill="y")
    bar.pack_propagate(False)
    tk.Frame(a.root, bg="#252530", width=1).pack(side="left", fill="y")
    logo = tk.Frame(bar, bg=SIDE)
    logo.pack(fill="x", padx=21, pady=(23, 14))
    label(logo, bg=SIDE, image=a.icons["logo"]).pack(side="left", padx=(0, 10))
    label(logo, NAME, 19, INK, True, SIDE).pack(anchor="w")
    label(logo, "VTS Face Tracker", 12, DIM, False, SIDE).pack(anchor="w")
    label(bar, "Version  " + version, 12, DIM, False, SIDE).pack(
        side="bottom", anchor="w", padx=26, pady=17
    )
    main = ttk.Frame(a.root, padding=(26, 20, 26, 14))
    main.pack(side="left", fill="both", expand=True)
    a.page_title = tk.StringVar()
    a.page_subtitle = tk.StringVar()
    header = ttk.Frame(main)
    header.pack(fill="x", pady=(0, 19))
    actions = ttk.Frame(header)
    actions.pack(side="right", padx=(10, 0))
    a.start_button = ttk.Button(
        actions,
        text="  Start tracking",
        image=a.icons["start"],
        compound="left",
        style="Accent.TButton",
        command=a.start,
    )
    a.start_button.pack(side="right")
    a.stop_button = ttk.Button(
        actions,
        text="  Stop tracking",
        image=a.icons["stop"],
        compound="left",
        style="Stop.TButton",
        command=a.stop,
    )
    a.sidebar_state = tk.StringVar(value="Offline")
    a.badge = label(actions, textvariable=a.sidebar_state, size=13, color=DIM, bold=True)
    a.badge.pack(side="left", padx=(0, 18))
    label(header, textvariable=a.page_title, size=27, bold=True).pack(anchor="w")
    label(header, textvariable=a.page_subtitle, size=13, color=DIM).pack(anchor="w", pady=(4, 0))
    footer = ttk.Frame(main)
    footer.pack(side="bottom", fill="x", pady=(10, 0))
    a.footer_status = tk.StringVar(value="Phone offline     •     VTS offline")
    a.settings_status = tk.StringVar(value="Changes save automatically")
    label(footer, textvariable=a.footer_status, size=12, color=DIM).pack(side="left")
    label(footer, textvariable=a.settings_status, size=12, color=DIM).pack(side="right")
    a.host = ttk.Frame(main)
    a.host.pack(fill="both", expand=True)
    a.active_page = a.resize_job = a.page_size = None
    a.host.bind("<Configure>", a._queue_layout)
    a.nav = {}
    a.pages = {}
    a.page_descriptions = dict(specs)
    for i, (name, _) in enumerate(specs):
        if i in (0, 4, 7):
            label(
                bar,
                {0: "WORKSPACE", 4: "MODEL & SYSTEM", 7: "SUPPORT"}[i],
                11,
                "#8b8ba4",
                True,
                SIDE,
            ).pack(anchor="w", padx=25, pady=(16, 8))
        a.pages[name] = ttk.Frame(a.host)
        btn = ttk.Button(
            bar,
            text="   " + name,
            style="Nav.TButton",
            image=a.icons[nav_icon(name)],
            compound="left",
            command=lambda n=name: a.show_page(n),
        )
        btn.pack(fill="x", padx=12, pady=1)
        a.nav[name] = btn

    # Reduce only vertical padding on short displays. Keep all navigation targets.
    def fit_nav(event):
        if event.widget is not bar:
            return
        gap = max(2, min(16, (event.height - 485) // 18))
        if getattr(a, "_nav_gap", None) == gap:
            return
        a._nav_gap = gap
        for style in ("Nav.TButton", "Selected.Nav.TButton"):
            ttk.Style(a.root).configure(style, padding=(15, gap), anchor="w")

    bar.bind("<Configure>", fit_nav)


def dashboard(a):
    box = a.pages["Dashboard"]
    box.columnconfigure(0, weight=1)
    for i, (minimum, weight) in enumerate([(122, 3), (90, 2), (176, 3), (47, 0)]):
        box.rowconfigure(i, minsize=minimum, weight=weight)
    banner = ttk.Frame(box, style="Banner.TFrame")
    banner.grid(row=0, column=0, sticky="nsew", pady=(0, 12))
    # Clip the decorative right edge without resizing the bitmap while dragging.
    art = tk.Frame(banner, bg=HERO)
    art.place(relx=0.54, y=3, relwidth=0.45, relheight=1, height=-6)
    label(art, image=a.icons["art"], bg=HERO).place(relx=1, rely=0.5, anchor="e")
    a.dashboard_model = tk.StringVar(value="No model connected")
    a.dashboard_compat = tk.StringVar(value="Start tracking to detect your model.")
    left = tk.Frame(banner, bg=HERO)
    left.place(x=23, rely=0.5, anchor="w", relwidth=0.52, width=-20)
    label(left, "ACTIVE MODEL", 11, ACC, True, HERO).pack(anchor="w")
    label(left, textvariable=a.dashboard_model, size=23, bold=True, bg=HERO).pack(
        fill="x", pady=(6, 6)
    )
    button = tk.Button(
        left,
        textvariable=a.dashboard_compat,
        command=lambda: a.show_page("Compatibility"),
        font=font(13),
        bg=HERO,
        activebackground=HERO,
        fg="#d4c9f6",
        activeforeground=INK,
        bd=0,
        relief="flat",
        highlightthickness=0,
        cursor="hand2",
        padx=0,
        pady=1,
        anchor="w",
    )
    button.pack(fill="x")
    stats = ttk.Frame(box)
    stats.grid(row=1, column=0, sticky="nsew", pady=(0, 12))
    stats.rowconfigure(0, weight=1)
    a.metric_vars = {}
    metrics = [
        ("rx", "Phone FPS", GREEN, "phone"),
        ("tx", "Tracking FPS", ACC, "tracking-rate"),
        ("vts", "VTS FPS", "#8acbff", "display"),
        ("mode", "Input mode", "#ffbd8c", "mode"),
    ]
    for i, (key, caption, col, icon) in enumerate(metrics):
        stats.columnconfigure(i, weight=1, uniform="stat")
        card = ttk.Frame(stats, style="Card.TFrame")
        card.grid(
            row=0,
            column=i,
            sticky="nsew",
            padx=((6 if i else 0), (6 if i < len(metrics) - 1 else 0)),
        )
        inner = tk.Frame(card, bg=PANEL)
        inner.place(x=15, rely=0.5, anchor="w", relwidth=1, width=-28)
        label(
            inner, "  " + caption, 13, DIM, False, PANEL, image=a.icons[icon], compound="left"
        ).pack(fill="x")
        var = a.metric_vars[key] = tk.StringVar(value="—")
        label(
            inner,
            textvariable=var,
            size=22 if key == "mode" else 29,
            color=col,
            bold=True,
            bg=PANEL,
        ).pack(fill="x", pady=(6, 0))
    net = ttk.Frame(box, style="Card.TFrame")
    net.grid(row=2, column=0, sticky="nsew", pady=(0, 8))
    inside = tk.Frame(net, bg=PANEL)
    inside.place(x=21, rely=0.5, anchor="w", relwidth=1, width=-42)
    title = tk.Frame(inside, bg=PANEL)
    title.pack(fill="x")
    label(
        title, "  Connection", 17, INK, True, PANEL, image=a.icons["connection"], compound="left"
    ).pack(side="left")
    a.ip_text = tk.StringVar(value="Checking…")
    a.selected_address = tk.StringVar()

    def reveal():
        hide = show["text"] == "Hide"
        if hide or len(a.addresses) < 2:
            a.address_choice.pack_forget()
            a.ip_text.set("•••.•••.•••.•••" if hide else a.selected_address.get())
            masked.pack(side="right", padx=6, before=ip_label)
        else:
            masked.pack_forget()
            a.address_choice.pack(side="right", padx=6, before=ip_label)
        show.configure(text="Show" if hide else "Hide")

    copy = ttk.Button(
        title,
        text="  Copy IP",
        style="Compact.TButton",
        image=a.icons["copy"],
        compound="left",
        command=a.copy_ip,
    )
    copy.pack(side="right")
    show = ttk.Button(title, text="Show", style="Compact.TButton", command=reveal)
    show.pack(side="right", padx=8)
    a.address_buttons = (show, copy)
    show.state(["disabled"])
    copy.state(["disabled"])
    a.address_choice = ttk.Combobox(
        title, textvariable=a.selected_address, width=16, state="readonly", font=font(13)
    )
    masked = label(title, textvariable=a.ip_text, size=13, bg=PANEL)
    masked.pack(side="right", padx=6)
    ip_label = label(title, "Target IP", 12, DIM, False, PANEL)
    ip_label.pack(side="right")
    fields = ttk.Frame(inside, style="Panel.TFrame")
    fields.pack(fill="x", pady=(13, 14))
    a.udp_var = tk.StringVar(value=str(a.settings.udp_port))
    a.vts_var = tk.StringVar(value=str(a.settings.vts_port))
    a.fps_var = tk.StringVar(value=str(a.settings.fps))
    a.demo_var = tk.BooleanVar(value=False)
    refresh = ttk.Button(
        title, text="Refresh IP", style="Compact.TButton", command=a.refresh_addresses
    )
    refresh.pack(side="left", padx=12)
    a.connection_widgets = [refresh, a.address_choice]
    for i, (name, var) in enumerate(
        [("Phone UDP port", a.udp_var), ("VTS API port", a.vts_var), ("Send FPS", a.fps_var)]
    ):
        fields.columnconfigure(i, weight=1, uniform="field")
        group = ttk.Frame(fields, style="Panel.TFrame")
        group.grid(row=0, column=i, padx=(0, 18), sticky="ew")
        label(group, name, 13, DIM, False, PANEL).pack(anchor="w", pady=(0, 6))
        if i == 2:
            widget = ttk.Combobox(
                group,
                textvariable=var,
                state="readonly",
                values=(30, 60, 90, 120),
                width=5,
                font=font(),
            )
            widget.bind("<<ComboboxSelected>>", lambda _: a.changed())
        else:
            widget = ttk.Entry(group, textvariable=var, width=6, font=font())
            widget.bind("<FocusOut>", lambda _: a.changed())
        widget.pack(fill="x")
        a.connection_widgets.append(widget)
    a.demo_check = ttk.Checkbutton(
        fields, style="Panel.TCheckbutton", text="Demo motion", variable=a.demo_var
    )
    a.demo_check.grid(row=0, column=3, sticky="sw", pady=3)
    a.connection_widgets.append(a.demo_check)
    tk.Frame(inside, height=1, bg="#32323e").pack(fill="x")
    a.source_status = tk.StringVar(value="Received  0       Confirmed  0       Invalid  0")
    label(inside, textvariable=a.source_status, size=12, color=DIM, bg=PANEL).pack(
        fill="x", pady=(11, 0)
    )
    actions = ttk.Frame(box)
    actions.grid(row=3, column=0, sticky="ew")
    a.save_settings_button = ttk.Button(
        actions, text="Save settings", command=lambda: a.save(show_error=True)
    )
    a.save_settings_button.pack(side="left")
    a.restore_defaults_button = ttk.Button(
        actions, text="Restore defaults", command=a.restore_defaults
    )
    a.restore_defaults_button.pack(side="left", padx=9)
    ttk.Button(actions, text="Calibrate face", command=lambda: a.show_page("Calibration")).pack(
        side="right"
    )
