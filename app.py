"""
EV Field Test - Elevation Profiler (Portable)
Input : link Google Maps / Google Earth untuk START dan UNIT FINISH POINT
Output: grafik jarak (km, mulai 0) vs elevasi (mdpl)

Layanan online yang dipakai (gratis, tanpa API key):
  - OSRM public server        -> rute jalan & jarak
  - Open-Meteo Elevation API  -> elevasi (cadangan: OpenTopoData SRTM30m)
  - Nominatim (OSM)           -> hanya jika link tidak memuat koordinat
"""
import csv
import math
import os
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from urllib.parse import unquote, urljoin

import numpy as np
import requests
import matplotlib

matplotlib.use("TkAgg")
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk


def resource_path(name):
    """Lokasi file bawaan, baik saat dijalankan sebagai .py maupun .exe PyInstaller."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


UA = {"User-Agent": "Mozilla/5.0 (EV-Elevation-Profiler/1.0)"}
TIMEOUT = 25

# --------------------------------------------------------------------------
# Parsing link
# --------------------------------------------------------------------------
_NUM = r"(-?\d{1,3}\.\d+)"
COORD_PATTERNS = [
    rf"!3d{_NUM}!4d{_NUM}",                                  # pin lokasi sebenarnya
    rf"%213d{_NUM}%214d{_NUM}",                              # pin ter-encode di HTML
    rf"\[null,null,{_NUM},{_NUM}\]",                         # format array JSON Google Maps
    rf"[?&](?:q|ll|query|destination|daddr|center)=\s*{_NUM}\s*(?:,|%2C)\s*{_NUM}",
    rf"/maps/search/{_NUM},\+?{_NUM}",
    rf"/place/{_NUM},{_NUM}",
    rf"@{_NUM},{_NUM}",                                      # pusat tampilan peta / Earth
    rf"^\s*{_NUM}\s*,\s*{_NUM}\s*$",                         # input "lat, lon" langsung
]


def _find_coords(text):
    text = unquote(unquote(text))
    text = text.replace("\\u003d", "=").replace("\\u0026", "&").replace("\\/", "/")
    for p in COORD_PATTERNS:
        m = re.search(p, text)
        if m:
            lat, lon = float(m.group(1)), float(m.group(2))
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                return lat, lon
    return None


def _place_name(url):
    m = re.search(r"/maps/place/([^/@?]+)", url)
    if m:
        return unquote(m.group(1)).replace("+", " ")
    m = re.search(r"[?&]q=([^&]+)", url)
    if m:
        return unquote(m.group(1)).replace("+", " ")
    return None


BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
    "Accept-Language": "en-US,en;q=0.9,id;q=0.8",
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
}


def _resolve_short(url, max_hops=8):
    sess = requests.Session()
    sess.headers.update(BROWSER_HEADERS)
    sess.cookies.update({"CONSENT": "YES+cb", "SOCS": "CAI"})
    seen, cur = [url], url
    for _ in range(max_hops):
        r = None
        for attempt in range(2):
            try:
                r = sess.get(cur, allow_redirects=False, stream=True, timeout=(6, 12))
                break
            except (requests.Timeout, requests.ConnectionError):
                if attempt == 1:
                    raise
                time.sleep(1.0)
        loc = r.headers.get("Location")
        if r.status_code in (301, 302, 303, 307, 308) and loc:
            r.close()
            cur = urljoin(cur, loc)
            seen.append(cur)
            c = _find_coords(cur)
            if c:
                return c, seen
            continue
        body = b""
        for chunk in r.iter_content(65536):
            body += chunk
            if len(body) > 500000:
                break
        r.close()
        return _find_coords(body.decode("utf-8", "ignore")), seen
    return None, seen


def link_to_coords(link):
    link = link.strip()
    if not link:
        raise ValueError("Link kosong")
    direct = _find_coords(link)
    if direct:
        return direct

    if not link.lower().startswith("http"):
        link = "https://" + link

    seen = [link]
    try:
        coords, seen = _resolve_short(link)
        if coords:
            return coords
    except (requests.Timeout, requests.ConnectionError):
        pass

    url_nominatim = "https://" + "nominatim.openstreetmap.org" + "/search"
    for u in seen:
        name = _place_name(unquote(u))
        if name:
            try:
                g = requests.get(
                    url_nominatim,
                    params={"q": name, "format": "json", "limit": 1},
                    headers=UA, timeout=15,
                ).json()
                if g:
                    return float(g[0]["lat"]), float(g[0]["lon"])
            except Exception:
                pass

    raise RuntimeError(
        "Gagal membaca link pendek Google Maps (diblokir/timeout).\n\n"
        "SOLUSI CEPAT:\n"
        "Tempel langsung angka koordinatnya (contoh: -6.8048, 110.8407) "
        "atau salin URL panjang dari address bar browser."
    )


# --------------------------------------------------------------------------
# Geometri, rute, elevasi
# --------------------------------------------------------------------------
def haversine(a, b):
    R = 6371008.8
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    d = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * R * math.asin(math.sqrt(d))


def get_route(points, mode):
    """Return (coords[(lat,lon)], leg_distances_m)"""
    if mode == "straight":
        legs = [haversine(points[i], points[i + 1]) for i in range(len(points) - 1)]
        return list(points), legs

    path = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in points)
    servers = [
        "https://" + "router.project-osrm.org" + f"/route/v1/driving/{path}",
        "https://" + "routing.openstreetmap.de" + f"/routed-car/route/v1/driving/{path}",
    ]

    last_err = None
    for url in servers:
        for attempt in range(2):
            try:
                r = requests.get(
                    url,
                    params={"overview": "full", "geometries": "geojson"},
                    headers=UA,
                    timeout=(10, 30),
                )
                r.raise_for_status()
                j = r.json()
                if j.get("code") == "Ok":
                    rt = j["routes"][0]
                    coords = [(c[1], c[0]) for c in rt["geometry"]["coordinates"]]
                    legs = [l["distance"] for l in rt["legs"]]
                    return coords, legs
                last_err = j.get("message", j.get("code"))
            except Exception as e:
                last_err = e
                time.sleep(1.5)

    raise RuntimeError(
        f"Semua server rute OSRM sedang sibuk/timeout.\nDetail: {last_err}\n\n"
        "Tips: Coba jalankan ulang beberapa saat lagi, atau pilih mode 'Garis lurus' sementara."
    )


def resample(coords, step_m):
    cum = [0.0]
    for i in range(1, len(coords)):
        cum.append(cum[-1] + haversine(coords[i - 1], coords[i]))
    total = cum[-1]
    if total <= 0:
        raise RuntimeError("Jarak total 0 m - periksa titik START/FINISH")
    n = max(int(total // step_m), 1)
    n = min(n, 1500)  # batasi supaya request elevasi tidak berlebihan
    targets = [i * total / n for i in range(n + 1)]
    pts, j = [], 0
    for t in targets:
        while j < len(cum) - 2 and cum[j + 1] < t:
            j += 1
        seg = cum[j + 1] - cum[j]
        f = 0 if seg == 0 else (t - cum[j]) / seg
        lat = coords[j][0] + (coords[j + 1][0] - coords[j][0]) * f
        lon = coords[j][1] + (coords[j + 1][1] - coords[j][1]) * f
        pts.append((lat, lon))
    return targets, pts, total


def fetch_elevation(pts, progress=None):
    out = []
    B = 100
    url_open_meteo = "https://" + "https://open-meteo.com" + "/v1/elevation"
    url_open_topo = "https://" + "api.opentopodata.org" + "/v1/srtm30m"

    for i in range(0, len(pts), B):
        chunk = pts[i:i + B]
        lats = ",".join(f"{p[0]:.5f}" for p in chunk)
        lons = ",".join(f"{p[1]:.5f}" for p in chunk)
        vals = None
        for attempt in range(3):
            try:
                r = requests.get(url_open_meteo,
                                 params={"latitude": lats, "longitude": lons},
                                 headers=UA, timeout=TIMEOUT)
                if r.status_code == 200:
                    vals = r.json()["elevation"]
                    break
                time.sleep(1.5)
            except Exception:
                time.sleep(1.5)
        if vals is None:  # cadangan: OpenTopoData
            loc = "|".join(f"{p[0]:.5f},{p[1]:.5f}" for p in chunk)
            r = requests.get(url_open_topo,
                             params={"locations": loc}, headers=UA, timeout=TIMEOUT)
            res = r.json().get("results")
            if not res:
                raise RuntimeError("Layanan elevasi tidak merespons. Cek koneksi internet.")
            vals = [x["elevation"] if x["elevation"] is not None else 0 for x in res]
            time.sleep(1.1)
        out.extend(vals)
        if progress:
            progress(min(len(out), len(pts)), len(pts))
    return out


def moving_average(v, w):
    if w <= 1:
        return list(v)
    h = w // 2
    res = []
    for i in range(len(v)):
        a, b = max(0, i - h), min(len(v), i + h + 1)
        res.append(sum(v[a:b]) / (b - a))
    return res


# --------------------------------------------------------------------------
# GUI  (tema putih + biru futuristik)
# --------------------------------------------------------------------------
BLUE, CYAN, NAVY = "#0a5cff", "#00a6e0", "#0b2a5b"
ICE, EDGE, MUTED, GREEN = "#f4f8ff", "#cfe0ff", "#5b7199", "#00a86b"
UNIT_COLORS = ["#0a5cff", "#00a6e0", "#3a3fd8", "#0f8bd0", "#1b3a8a"]
MONO = ("Consolas", 10)


def sg(n):
    return ("+" if n >= 0 else "-") + f"{abs(n):.0f}"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("EV Elevation Profile- Developed by Triono")
        self._set_icon()
        self.geometry("1220x940")
        self.minsize(980, 760)
        self.configure(bg="white")
        self.data = None
        self.bg_path = None
        self._style()
        self._header()
        self._inputs()
        self._actions()
        self._chart()
        self._cards()
        self._table()

    # ---------- tampilan ----------
    def _set_icon(self):
        try:
            if sys.platform.startswith("win"):
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ev.fieldtest.elevation.profiler")
                self.iconbitmap(resource_path("icon.ico"))
        except Exception:
            pass

    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background="white", foreground=NAVY, font=("Segoe UI", 10))
        s.configure("TFrame", background="white")
        s.configure("TLabel", background="white", foreground=NAVY)
        s.configure("TEntry", fieldbackground=ICE, bordercolor=EDGE, lightcolor=EDGE, darkcolor=EDGE, padding=4)
        s.map("TEntry", bordercolor=[("focus", BLUE)])
        s.configure("TButton", background=ICE, foreground=BLUE, bordercolor=BLUE, lightcolor=ICE, darkcolor=ICE, padding=(10, 5))
        s.map("TButton", background=[("active", EDGE)])
        s.configure("Accent.TButton", background=BLUE, foreground="white", bordercolor=BLUE, lightcolor=BLUE, darkcolor=BLUE)
        s.map("Accent.TButton", background=[("active", "#0847c4"), ("disabled", "#9db9f5")])
        s.configure("TRadiobutton", background="white", foreground=NAVY)
        s.configure("TSpinbox", fieldbackground=ICE, bordercolor=EDGE, arrowcolor=BLUE)
        s.configure("TProgressbar", troughcolor=EDGE, background=BLUE, bordercolor=EDGE, thickness=6)
        s.configure("Treeview", background="white", fieldbackground="white", foreground=NAVY,
                    rowheight=26, bordercolor=EDGE, font=("Consolas", 10))
        s.configure("Treeview.Heading", background=ICE, foreground=NAVY, font=("Segoe UI", 9, "bold"), bordercolor=EDGE)
        s.map("Treeview", background=[("selected", EDGE)], foreground=[("selected", NAVY)])

    def _header(self):
        h = tk.Frame(self, bg=BLUE)
        h.pack(fill="x")
        tk.Label(h, text="  EV ELEVATION PROFILE V1.0 ", bg=BLUE, fg="white",
                 font=("Consolas", 12, "bold")).pack(side="left", pady=8)
        tk.Label(h, text="\u25cf ONLINE  ", bg=BLUE, fg="#7dffd0", font=("Consolas", 10)).pack(side="right")

    def _inputs(self):
        box = tk.Frame(self, bg="white", highlightbackground=EDGE, highlightthickness=1)
        box.pack(fill="x", padx=12, pady=(10, 4))
        box.columnconfigure(2, weight=1)
        tk.Label(box, text="INPUT GOOGLE MAPS / GOOGLE EARTH LINK // RENAME POINT",
                 bg="white", fg=MUTED, font=("Consolas", 9)).grid(row=0, column=0, columnspan=4, sticky="w", padx=8, pady=(6, 3))

        self.entries, self.name_vars = [], {}
        # START
        tk.Label(box, text="START", bg=GREEN, fg="white", font=("Consolas", 10, "bold"), width=7).grid(row=1, column=0, padx=(8, 4), pady=2, sticky="ew")
        ttk.Entry(box, width=22, state="readonly", textvariable=tk.StringVar(value="Start Point")).grid(row=1, column=1, padx=4, pady=2)
        e = ttk.Entry(box)
        e.grid(row=1, column=2, sticky="ew", padx=4, pady=2)
        ttk.Button(box, text="DELETE", width=7, command=lambda ent=e: ent.delete(0, "end")).grid(row=1, column=3, padx=(4, 8))
        self.entries.append(e)
        # UNIT 1..5
        for i in range(1, 6):
            tk.Label(box, text=f"U{i}", bg=UNIT_COLORS[i - 1], fg="white", font=("Consolas", 10, "bold"),
                     width=7).grid(row=i + 1, column=0, padx=(8, 4), pady=2, sticky="ew")
            v = tk.StringVar(value=f"Unit {i}")
            v.trace_add("write", lambda *a: self._draw() if self.data else None)
            self.name_vars[i] = v
            ttk.Entry(box, width=22, textvariable=v).grid(row=i + 1, column=1, padx=4, pady=2)
            e = ttk.Entry(box)
            e.grid(row=i + 1, column=2, sticky="ew", padx=4, pady=2)
            ttk.Button(box, text="DELETE", width=7, command=lambda ent=e: ent.delete(0, "end")).grid(row=i + 1, column=3, padx=(4, 8))
            self.entries.append(e)

        opt = tk.Frame(box, bg="white")
        opt.grid(row=7, column=0, columnspan=4, sticky="ew", padx=8, pady=(4, 8))
        ttk.Label(opt, text="Mode:").pack(side="left")
        self.mode = tk.StringVar(value="route")
        ttk.Radiobutton(opt, text="Rute jalan (OSRM)", variable=self.mode, value="route").pack(side="left", padx=4)
        ttk.Radiobutton(opt, text="Garis lurus", variable=self.mode, value="straight").pack(side="left", padx=4)
        ttk.Label(opt, text="   Interval (m):").pack(side="left")
        self.step = tk.StringVar(value="100")
        ttk.Spinbox(opt, from_=20, to=2000, increment=20, width=6, textvariable=self.step).pack(side="left", padx=4)
        ttk.Label(opt, text="  Smoothing:").pack(side="left")
        self.smooth = tk.StringVar(value="5")
        ttk.Spinbox(opt, from_=1, to=31, increment=2, width=4, textvariable=self.smooth).pack(side="left", padx=4)
        ttk.Button(opt, text="Reset latar", command=self.clear_bg).pack(side="right")
        ttk.Button(opt, text="Latar gambar...", command=self.pick_bg).pack(side="right", padx=6)

    def _actions(self):
        b = tk.Frame(self, bg="white")
        b.pack(fill="x", padx=12, pady=2)
        self.btn_run = ttk.Button(b, text="\u25b6  Tampilkan grafik", style="Accent.TButton", command=self.run)
        self.btn_run.pack(side="left", pady=4)
        ttk.Button(b, text="SAVE PNG", command=self.save_png).pack(side="left", padx=6)
        ttk.Button(b, text="Export CSV", command=self.save_csv).pack(side="left")
        self.status = tk.Label(b, text="STATUS: SIAP", bg="white", fg=MUTED, font=("Consolas", 9))
        self.status.pack(side="left", padx=14)
        self.pb = ttk.Progressbar(b, length=190, mode="determinate")
        self.pb.pack(side="right")

    def _chart(self):
        self.fig = Figure(figsize=(10, 4.4), dpi=100, facecolor="white")
        self.ax = self.fig.add_subplot(111)
        self._empty_plot()
        self.canvas = FigureCanvasTkAgg(self.fig, master=self)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=12, pady=2)
        NavigationToolbar2Tk(self.canvas, self, pack_toolbar=True).update()

    def _cards(self):
        f = tk.Frame(self, bg="white")
        f.pack(fill="x", padx=12, pady=(4, 2))
        self.cards = {}
        for k in ("TOTAL DISTANCE", "MAX ELEVATION", "MIN ELEVATION", "ELEVATION GAIN ACC", "ELEVATION LOSS ACC"):
            c = tk.Frame(f, bg=ICE, highlightbackground=EDGE, highlightthickness=1)
            c.pack(side="left", expand=True, fill="x", padx=3)
            tk.Frame(c, bg=BLUE, width=3).pack(side="left", fill="y")
            inner = tk.Frame(c, bg=ICE)
            inner.pack(side="left", padx=8, pady=4)
            tk.Label(inner, text=k, bg=ICE, fg=MUTED, font=("Consolas", 8)).pack(anchor="w")
            v = tk.Label(inner, text="-", bg=ICE, fg=NAVY, font=("Consolas", 14, "bold"))
            v.pack(anchor="w")
            self.cards[k] = v

    def _table(self):
        tk.Label(self, text="EVALUATION & ANALYSIS", bg="white", fg=MUTED, font=("Consolas", 9)).pack(anchor="w", padx=14, pady=(6, 0))
        cols = ("seg", "dkm", "delev", "grad", "elev", "rel")
        heads = ("Segmen", "\u0394 Jarak", "\u0394 Elevasi", "Gradien", "Elevasi tujuan", "Dari unit 1 (\u0394 km / \u0394 m)")
        widths = (300, 110, 110, 90, 130, 240)
        self.tree = ttk.Treeview(self, columns=cols, show="headings", height=5)
        for c, h, w in zip(cols, heads, widths):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=w, anchor="w" if c == "seg" else "e")
        self.tree.tag_configure("tot", background="#eaf2ff", font=("Consolas", 10, "bold"))
        self.tree.pack(fill="x", padx=12, pady=(2, 10))

    # ---------- latar gambar ----------
    def pick_bg(self):
        f = filedialog.askopenfilename(filetypes=[("Gambar", "*.png *.jpg *.jpeg")])
        if f:
            self.bg_path = f
            if self.data:
                self._draw()

    def clear_bg(self):
        self.bg_path = None
        if self.data:
            self._draw()

    def _background(self, ax):
        """Latar pegunungan transparan: gambar pilihan, atau siluet bawaan 3 lapis."""
        if self.bg_path:
            try:
                img = matplotlib.image.imread(self.bg_path)
                ax.imshow(img, extent=(0, 1, 0, 1), transform=ax.transAxes, aspect="auto", alpha=0.18, zorder=0)
                return
            except Exception:
                self.bg_path = None
        xs = np.linspace(0, 1, 500)
        for seed, amp, base, alpha in ((1, .55, .25, .07), (2.3, .42, .09, .10), (4.1, .27, 0, .14)):
            h = base + amp * (1 - (0.6 * np.abs(np.sin(xs * np.pi * (3 + seed * 1.3) + seed))
                                   + 0.4 * np.abs(np.sin(xs * np.pi * (9 + seed * 2.1) + seed * 2))))
            ax.fill_between(xs, 0, h, transform=ax.transAxes, color=BLUE, alpha=alpha, lw=0, zorder=0)

    def _style_axes(self, ax):
        for sp in ax.spines.values():
            sp.set_color(EDGE)
        ax.tick_params(colors=MUTED, labelsize=9)
        ax.set_xlabel("Distance (km)", color=MUTED)
        ax.set_ylabel("Elevation (mdpl)", color=MUTED)
        ax.grid(True, color=EDGE, lw=0.8, alpha=.8, zorder=1)
        ax.set_axisbelow(True)

    def _empty_plot(self):
        self.ax.clear()
        self._background(self.ax)
        self._style_axes(self.ax)
        self.ax.set_xlim(0, 1)
        self.ax.set_ylim(0, 1)
        self.ax.set_title("ELEVATION PROFILE", color=MUTED, fontsize=10, loc="left")

    # ---------- util ----------
    def set_status(self, t):
        self.after(0, lambda: self.status.config(text="STATUS: " + t.upper()))

    def set_progress(self, a, b):
        self.after(0, lambda: self.pb.config(value=100 * a / max(b, 1)))

    def _uname(self, uid):
        return self.name_vars[uid].get().strip() or f"Unit {uid}"

    # ---------- proses ----------
    def run(self):
        links = [e.get().strip() for e in self.entries]
        if not links[0] or not links[1]:
            messagebox.showwarning("Input kurang", "Isi minimal START POINT dan Unit 1.")
            return
        items = [("START", 0, links[0])] + [(f"Unit {i}", i, l) for i, l in enumerate(links[1:], 1) if l]
        try:
            step = max(20, float(self.step.get()))
            win = int(float(self.smooth.get()))
        except ValueError:
            messagebox.showwarning("Input salah", "Interval & smoothing harus angka.")
            return
        self.btn_run.config(state="disabled")
        self.pb.config(value=0)
        threading.Thread(target=self._worker, args=(items, step, win, self.mode.get()), daemon=True).start()

    def _worker(self, items, step, win, mode):
        try:
            pts = []
            for label, uid, link in items:
                self.set_status(f"membaca koordinat {self._uname(uid) if uid else label}")
                pts.append(link_to_coords(link))
            self.set_status("menghitung rute")
            coords, legs = get_route(pts, mode)
            self.set_status("menyampling titik rute")
            dist_m, samples, total = resample(coords, step)
            self.set_status(f"mengambil elevasi ({len(samples)} titik)")
            elev_raw = fetch_elevation(samples, self.set_progress)
            elev = moving_average(elev_raw, win)

            lt = sum(legs) or 1
            marks, acc = [], 0
            for (_, uid, _), L in zip(items[1:], legs):
                acc += L
                marks.append({"uid": uid, "km": acc / lt * total / 1000})
            self.data = dict(samples=samples, dist_km=[d / 1000 for d in dist_m], elev=elev,
                             elev_raw=elev_raw, marks=marks, total_km=total / 1000)
            self.after(0, self._draw)
            self.set_status("selesai")
        except Exception as ex:
            self.set_status("gagal")
            msg = str(ex)
            self.after(0, lambda: messagebox.showerror("Error", msg))
        finally:
            self.after(0, lambda: self.btn_run.config(state="normal"))

    # ---------- render ----------
    def _draw(self):
        d = self.data
        x, y = d["dist_km"], d["elev"]
        ax = self.ax
        ax.clear()
        self._background(ax)
        self._style_axes(ax)

        lo, hi = min(y), max(y)
        pad = max((hi - lo) * 0.18, 10)
        ybot = lo - pad * 0.6
        ax.plot(x, y, lw=2.2, color=BLUE, zorder=3)
        ax.fill_between(x, y, ybot, color=BLUE, alpha=.12, zorder=2)
        ax.set_xlim(0, d["total_km"])
        ax.set_ylim(ybot, hi + pad * 2.6)

        ax.axvline(0, color=GREEN, ls=(0, (4, 3)), lw=1, zorder=2)
        ax.plot(0, y[0], "o", color=GREEN, ms=7, mec="white", mew=1.5, zorder=5)
        ax.annotate(f"START\n{y[0]:.0f} m", (0, y[0]), xytext=(8, 14), textcoords="offset points",
                    fontsize=8, color=GREEN, fontweight="bold")

        pts = [("START", 0.0, y[0])]
        for n, m in enumerate(d["marks"]):
            col = UNIT_COLORS[m["uid"] - 1]
            name = self._uname(m["uid"])
            idx = min(range(len(x)), key=lambda i: abs(x[i] - m["km"]))
            e = y[idx]
            m["elev"] = e
            pts.append((name, m["km"], e))
            ax.axvline(m["km"], color=col, ls=(0, (4, 3)), lw=1, zorder=2)
            ax.plot(m["km"], e, "o", color=col, ms=7, mec="white", mew=1.5, zorder=5)
            last = m["km"] > d["total_km"] * 0.88
            ax.annotate(f"{name}\n{m['km']:.2f} km | {e:.0f} m", (m["km"], e),
                        xytext=(-8 if last else 0, 22 + (n % 2) * 32), textcoords="offset points",
                        ha="right" if last else "center", fontsize=8, color=col, fontweight="bold",
                        bbox=dict(boxstyle="round,pad=0.25", fc="white", ec=col, lw=1), zorder=6)
        ax.set_title("PROFIL ELEVASI - EV FIELD TEST", color=MUTED, fontsize=10, loc="left")
        self.fig.tight_layout()
        self.canvas.draw()

        asc = sum(max(0, y[i] - y[i - 1]) for i in range(1, len(y)))
        dsc = sum(max(0, y[i - 1] - y[i]) for i in range(1, len(y)))
        vals = {"TOTAL DISTANCE": f"{d['total_km']:.2f} km", "MAX ELEVATION": f"{hi:.0f} mdpl",
                "MIN ELEVATION": f"{lo:.0f} mdpl", "ELEVATION GAIN ACC": f"{asc:.0f} m", "ELEVATION LOSS ACC": f"{dsc:.0f} m"}
        for k, v in vals.items():
            self.cards[k].config(text=v)
        self._fill_table(pts)
        self.pts = pts

    def _fill_table(self, pts):
        self.tree.delete(*self.tree.get_children())
        u1 = pts[1]
        for k in range(1, len(pts)):
            a, b = pts[k - 1], pts[k]
            dk, de = b[1] - a[1], b[2] - a[2]
            gr = de / (dk * 1000) * 100 if dk > 0 else 0
            rel = f"{b[1] - u1[1]:.2f} km / {sg(b[2] - u1[2])} m" if k >= 2 else "-"
            self.tree.insert("", "end", values=(f"{a[0]} \u2192 {b[0]}", f"{dk:.2f} km", f"{sg(de)} m",
                                                f"{gr:.1f}%", f"{b[2]:.0f} m", rel))
        if len(pts) > 2:
            a, b = pts[0], pts[-1]
            dk, de = b[1] - a[1], b[2] - a[2]
            self.tree.insert("", "end", tags=("tot",), values=(
                f"TOTAL: {a[0]} \u2192 {b[0]}", f"{dk:.2f} km", f"{sg(de)} m",
                f"{de / (dk * 1000) * 100:.1f}%", f"{b[2]:.0f} m", "-"))

    # ---------- ekspor ----------
    def save_png(self):
        if not self.data:
            return
        f = filedialog.asksaveasfilename(defaultextension=".png", filetypes=[("PNG", "*.png")])
        if f:
            self.fig.savefig(f, dpi=200, facecolor="white")

    def save_csv(self):
        if not self.data:
            return
        f = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not f:
            return
        d = self.data
        with open(f, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["RINGKASAN SELISIH ANTAR UNIT"])
            w.writerow(["segmen", "delta_jarak_km", "delta_elevasi_m", "gradien_%", "elevasi_tujuan_m"])
            for k in range(1, len(self.pts)):
                a, b = self.pts[k - 1], self.pts[k]
                dk, de = b[1] - a[1], b[2] - a[2]
                w.writerow([f"{a[0]} -> {b[0]}", f"{dk:.3f}", f"{de:.1f}",
                            f"{de / (dk * 1000) * 100:.2f}" if dk > 0 else 0, f"{b[2]:.1f}"])
            w.writerow([])
            w.writerow(["jarak_km", "lat", "lon", "elevasi_mentah_m", "elevasi_smoothing_m"])
            for i in range(len(d["dist_km"])):
                w.writerow([f"{d['dist_km'][i]:.4f}", f"{d['samples'][i][0]:.6f}", f"{d['samples'][i][1]:.6f}",
                            d["elev_raw"][i], f"{d['elev'][i]:.1f}"])


if __name__ == "__main__":
    App().mainloop()
