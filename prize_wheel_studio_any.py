# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "numpy>=2.0.0",
#   "shapely>=2.1.0",
#   "fonttools>=4.69.1",
#   "pillow>=10.0.0",
# ]
#
# [tool.orcaslicer.plugin]
# name = "Prize Wheel Studio"
# version = "1.0.0"
# description = "Parametric 3D prize wheel & game spinner studio with 2-24 weighted slices, unlimited system fonts, icons & custom logos, carnival rims, swappable top signs, threaded knobs, optional 608 bearing, and auto-split up to 400 mm."
# author = "SevenLabs 3D"
# ///

"""Prize Wheel Studio v1.0.0 — SevenLabs 3D (OrcaSlicer 2.5+ Native Plugin).
100% Offline · Zero Supports · Flat-Bed Print-Ready · Watertight (0 Open Edges).
"""

from __future__ import annotations

import base64
import io
import json
import math
import os
import platform
import struct
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import shapely
from shapely import constrained_delaunay_triangles
from shapely.affinity import rotate as shp_rotate, scale as shp_scale, translate as shp_translate
from shapely.geometry import MultiPolygon, Point, Polygon, box as shp_box
from shapely.ops import unary_union

try:
    from fontTools.pens.basePen import BasePen
    from fontTools.pens.recordingPen import DecomposingRecordingPen
    from fontTools.ttLib import TTFont
except Exception:
    TTFont = None
    BasePen = object
    DecomposingRecordingPen = None

try:
    from PIL import Image
except Exception:
    Image = None

try:
    import orca  # type: ignore
    _HAS_ORCA = True
    _PagesBase = getattr(getattr(orca, "pages", None), "PagesPluginCapabilityBase", object)
    _ScriptBase = getattr(getattr(orca, "script", None), "ScriptPluginCapabilityBase", object)
except Exception:
    orca = None
    _HAS_ORCA = False
    _PagesBase = object
    _ScriptBase = object

PLUGIN_NAME = "Prize Wheel Studio"
PLUGIN_VERSION = "1.0.0"
PLUGIN_SLUG = "prize_wheel_studio"
CFG_DIR = Path.home() / ".orcaslicer_plugins" / PLUGIN_SLUG
CFG_FILE = CFG_DIR / "config.json"

DEFAULT_COLORS = [
    "#1e293b",  # E1: Base / Stand / Rim
    "#0ea5e9",  # E2: Slice Color 1
    "#f59e0b",  # E3: Slice Color 2
    "#10b981",  # E4: Slice Color 3
    "#ec4899",  # E5: Slice Color 4
    "#f8fafc",  # E6: Text / Icons / Accents
]

PRESET_LISTS: Dict[str, List[Dict[str, Any]]] = {
    "prizes": [
        {"text": "GRAND PRIZE", "weight": 1, "icon": "trophy"},
        {"text": "FREE GIFT", "weight": 2, "icon": "gift"},
        {"text": "10% OFF", "weight": 3, "icon": "ticket"},
        {"text": "TRY AGAIN", "weight": 3, "icon": "dice"},
        {"text": "20% OFF", "weight": 2, "icon": "star"},
        {"text": "BONUS SPIN", "weight": 2, "icon": "bolt"},
        {"text": "STICKER", "weight": 3, "icon": "heart"},
        {"text": "VIP PASS", "weight": 1, "icon": "crown"},
    ],
    "discounts": [
        {"text": "50% OFF", "weight": 1, "icon": "crown"},
        {"text": "5% OFF", "weight": 4, "icon": "ticket"},
        {"text": "10% OFF", "weight": 3, "icon": "ticket"},
        {"text": "FREE SHIP", "weight": 2, "icon": "gift"},
        {"text": "15% OFF", "weight": 2, "icon": "star"},
        {"text": "25% OFF", "weight": 1, "icon": "diamond"},
        {"text": "MYSTERY", "weight": 2, "icon": "sparkle"},
        {"text": "BUY 1 GET 1", "weight": 1, "icon": "fire"},
    ],
    "dinner": [
        {"text": "PIZZA", "weight": 2, "icon": "pizza"},
        {"text": "SUSHI", "weight": 2, "icon": "star"},
        {"text": "BURGERS", "weight": 2, "icon": "fire"},
        {"text": "TACOS", "weight": 2, "icon": "bolt"},
        {"text": "PASTA", "weight": 2, "icon": "heart"},
        {"text": "BBQ", "weight": 2, "icon": "crown"},
        {"text": "SALAD", "weight": 1, "icon": "check"},
        {"text": "CHEF CHOICE", "weight": 1, "icon": "sparkle"},
    ],
    "chores": [
        {"text": "DISHES", "weight": 2, "icon": "check"},
        {"text": "VACUUM", "weight": 2, "icon": "bolt"},
        {"text": "LAUNDRY", "weight": 2, "icon": "star"},
        {"text": "TRASH", "weight": 2, "icon": "dice"},
        {"text": "COOK", "weight": 2, "icon": "pizza"},
        {"text": "DAY OFF!", "weight": 1, "icon": "crown"},
    ],
    "classroom": [
        {"text": "EXTRA POINT", "weight": 2, "icon": "star"},
        {"text": "TEAM LEADER", "weight": 2, "icon": "crown"},
        {"text": "CHOOSE SONG", "weight": 2, "icon": "music"},
        {"text": "HOMEWORK PASS", "weight": 1, "icon": "trophy"},
        {"text": "PICK PARTNER", "weight": 2, "icon": "heart"},
        {"text": "QUIZ HINT", "weight": 2, "icon": "sparkle"},
        {"text": "GOLD STAR", "weight": 3, "icon": "diamond"},
        {"text": "FREE READ", "weight": 2, "icon": "check"},
    ],
    "yesno": [
        {"text": "YES!", "weight": 2, "icon": "check"},
        {"text": "NO", "weight": 2, "icon": "dice"},
        {"text": "YES!", "weight": 2, "icon": "star"},
        {"text": "NO", "weight": 2, "icon": "bolt"},
        {"text": "MAYBE", "weight": 1, "icon": "sparkle"},
        {"text": "SPIN AGAIN", "weight": 1, "icon": "fire"},
    ],
    "numbers": [{"text": str(i), "weight": 1, "icon": "none"} for i in range(1, 13)],
}


def _load_cfg() -> Dict[str, Any]:
    try:
        if CFG_FILE.is_file():
            return json.loads(CFG_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save_cfg(updates: Dict[str, Any]) -> Dict[str, Any]:
    cfg = _load_cfg()
    cfg.update(updates)
    try:
        CFG_DIR.mkdir(parents=True, exist_ok=True)
        CFG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return cfg


def _detect_orca_lang() -> str:
    cfg = _load_cfg()
    if cfg.get("lang"):
        return str(cfg["lang"])
    try:
        if _HAS_ORCA and hasattr(orca, "get_language"):
            lg = str(orca.get_language() or "").lower()
            if lg.startswith("pt"):
                return "pt_BR"
            for code in ("es", "de", "fr", "zh", "ja"):
                if lg.startswith(code):
                    return "zh_CN" if code == "zh" else code
    except Exception:
        pass
    return "en"


def _parse_printable_area(raw: Any) -> Optional[Tuple[float, float]]:
    pts: List[Tuple[float, float]] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            s = str(item).strip().lower().replace(",", "x")
            if "x" in s:
                parts_s = s.split("x")
                if len(parts_s) >= 2:
                    try:
                        pts.append((float(parts_s[0]), float(parts_s[1])))
                    except Exception:
                        pass
    elif isinstance(raw, str) and ("x" in raw.lower() or "," in raw):
        for tok in raw.replace(";", ",").split(","):
            tok = tok.strip().lower()
            if "x" in tok:
                a, b = tok.split("x", 1)
                try:
                    pts.append((float(a), float(b)))
                except Exception:
                    pass
    if len(pts) >= 3:
        xs = [pt[0] for pt in pts]
        ys = [pt[1] for pt in pts]
        bx = round(max(xs) - min(xs), 1)
        by = round(max(ys) - min(ys), 1)
        if bx >= 100.0 and by >= 100.0:
            return bx, by
    return None


def _detect_active_printer_bed() -> Dict[str, Any]:
    """Read live active printer name & build-plate dimensions from OrcaSlicer 2.5+ preset_bundle."""
    info: Dict[str, Any] = {"printer_name": "", "bed_x": 250.0, "bed_y": 250.0, "detected": False}
    if not _HAS_ORCA:
        return info
    try:
        host = getattr(orca, "host", None)
        bundle = host.preset_bundle() if (host is not None and hasattr(host, "preset_bundle")) else None
        if bundle is not None:
            # Printer name
            for key in ("printer_model", "printer_settings_id", "printer_variant"):
                if hasattr(bundle, "full_config_value"):
                    try:
                        v = bundle.full_config_value(key)
                        if v and str(v).strip():
                            info["printer_name"] = str(v).strip()
                            break
                    except Exception:
                        pass
            if not info["printer_name"] and hasattr(bundle, "printers"):
                try:
                    prn = bundle.printers.get_selected_preset() or bundle.printers.get_edited_preset()
                    if prn is not None:
                        nm = getattr(prn, "name", "")
                        info["printer_name"] = str(nm() if callable(nm) else nm).strip()
                except Exception:
                    pass
            # Bed size from printable_area / bed_shape
            for key in ("printable_area", "bed_shape"):
                if hasattr(bundle, "full_config_value"):
                    try:
                        parsed = _parse_printable_area(bundle.full_config_value(key))
                        if parsed:
                            info["bed_x"], info["bed_y"] = parsed
                            info["detected"] = True
                            return info
                    except Exception:
                        pass
        if hasattr(orca, "get_bed_size"):
            bs = orca.get_bed_size()
            if bs and len(bs) >= 2 and float(bs[0]) >= 100 and float(bs[1]) >= 100:
                info["bed_x"], info["bed_y"] = float(bs[0]), float(bs[1])
                info["detected"] = True
                return info
        if hasattr(orca, "get_config"):
            c = orca.get_config() or {}
            parsed = _parse_printable_area(c.get("printable_area") or c.get("bed_shape"))
            if parsed:
                info["bed_x"], info["bed_y"] = parsed
                info["detected"] = True
                return info
    except Exception:
        pass
    return info


def _get_live_bed_size() -> Tuple[float, float]:
    info = _detect_active_printer_bed()
    return float(info["bed_x"]), float(info["bed_y"])


def _get_project_filaments() -> List[str]:
    try:
        cols: List[str] = []
        if _HAS_ORCA and hasattr(orca, "host") and hasattr(orca.host, "preset_bundle"):
            bundle = orca.host.preset_bundle()
            if bundle is not None and hasattr(bundle, "full_config_value"):
                fc = bundle.full_config_value("filament_colour")
                if isinstance(fc, (list, tuple)) and fc:
                    cols = [str(c).strip() for c in fc if str(c).strip()]
        if not cols and _HAS_ORCA and hasattr(orca, "get_filament_colors"):
            cols = list(orca.get_filament_colors() or [])
        if cols:
            out = [c if str(c).startswith("#") else f"#{c}" for c in cols[:6]]
            while len(out) < 6:
                out.append(DEFAULT_COLORS[len(out)])
            return out
    except Exception:
        pass
    return list(DEFAULT_COLORS)


# ---------------------------------------------------------------------------
# System Font Scanner & TrueType Glyph Geometry (DecomposingRecordingPen)
# ---------------------------------------------------------------------------
_FONT_CACHE: Dict[str, Any] = {}
_SYS_FONTS_CACHE: Optional[List[Dict[str, str]]] = None


def _list_system_fonts() -> List[Dict[str, str]]:
    global _SYS_FONTS_CACHE
    if _SYS_FONTS_CACHE is not None:
        return _SYS_FONTS_CACHE
    dirs: List[Path] = []
    sys_name = platform.system().lower()
    if sys_name == "windows":
        windir = Path(os.environ.get("WINDIR", "C:/Windows"))
        dirs += [windir / "Fonts", Path.home() / "AppData/Local/Microsoft/Windows/Fonts"]
    elif sys_name == "darwin":
        dirs += [Path("/System/Library/Fonts"), Path("/Library/Fonts"), Path.home() / "Library/Fonts"]
    else:
        dirs += [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".local/share/fonts"]

    seen: Dict[str, Dict[str, str]] = {}
    for d in dirs:
        if not d.is_dir():
            continue
        for root, _, files in os.walk(d):
            for fn in files:
                low = fn.lower()
                if not (low.endswith(".ttf") or low.endswith(".otf")):
                    continue
                if any(bad in low for bad in ("emoji", "symbol", "wingd", "webd", "marlett", "math", "dingbat")):
                    continue
                full = str(Path(root) / fn)
                label = Path(fn).stem.replace("_", " ").replace("-", " ").strip()
                if label.lower() not in seen:
                    seen[label.lower()] = {"name": label, "path": full}
    items = sorted(seen.values(), key=lambda x: x["name"].lower())
    _SYS_FONTS_CACHE = items
    return items


def _default_bold_font_path() -> str:
    fonts = _list_system_fonts()
    preferred = [
        "arialbd", "arial bold", "dejavusans bold", "dejavusans-bold",
        "liberation sans bold", "liberationsans-bold", "noto sans bold",
        "segoeui bold", "segoeuib", "roboto bold", "helvetica", "freesansbold",
    ]
    for pref in preferred:
        for f in fonts:
            if pref in f["name"].lower() or pref in Path(f["path"]).stem.lower():
                return f["path"]
    for f in fonts:
        if "bold" in f["name"].lower() or "bd" in Path(f["path"]).stem.lower():
            return f["path"]
    return fonts[0]["path"] if fonts else ""


def _load_ttfont(font_path: str = "", custom_font_b64: str = "") -> Any:
    if TTFont is None:
        return None
    if custom_font_b64:
        key = f"b64:{hash(custom_font_b64)}"
        if key in _FONT_CACHE:
            return _FONT_CACHE[key]
        try:
            raw = custom_font_b64.split(",", 1)[-1]
            tt = TTFont(io.BytesIO(base64.b64decode(raw)))
            _FONT_CACHE[key] = tt
            return tt
        except Exception:
            pass
    fp = font_path or _default_bold_font_path()
    if not fp or not os.path.isfile(fp):
        fp = _default_bold_font_path()
    if not fp:
        return None
    if fp in _FONT_CACHE:
        return _FONT_CACHE[fp]
    try:
        tt = TTFont(fp)
        _FONT_CACHE[fp] = tt
        return tt
    except Exception:
        return None


class _PolyBuilderPen(BasePen):
    def __init__(self, glyphSet: Any = None, steps: int = 5):
        super().__init__(glyphSet)
        self.steps = steps
        self.contours: List[List[Tuple[float, float]]] = []
        self._cur: List[Tuple[float, float]] = []

    def _moveTo(self, p0):
        if len(self._cur) >= 3:
            self.contours.append(self._cur)
        self._cur = [(float(p0[0]), float(p0[1]))]

    def _lineTo(self, p1):
        self._cur.append((float(p1[0]), float(p1[1])))

    def _curveToOne(self, p1, p2, p3):
        p0 = self._cur[-1] if self._cur else (0.0, 0.0)
        for i in range(1, self.steps + 1):
            t = i / self.steps
            u = 1.0 - t
            self._cur.append((
                float(u**3 * p0[0] + 3 * u**2 * t * p1[0] + 3 * u * t**2 * p2[0] + t**3 * p3[0]),
                float(u**3 * p0[1] + 3 * u**2 * t * p1[1] + 3 * u * t**2 * p2[1] + t**3 * p3[1]),
            ))

    def _qCurveToOne(self, p1, p2):
        p0 = self._cur[-1] if self._cur else (0.0, 0.0)
        for i in range(1, self.steps + 1):
            t = i / self.steps
            u = 1.0 - t
            self._cur.append((
                float(u**2 * p0[0] + 2 * u * t * p1[0] + t**2 * p2[0]),
                float(u**2 * p0[1] + 2 * u * t * p1[1] + t**2 * p2[1]),
            ))

    def _closePath(self):
        if len(self._cur) >= 3:
            self.contours.append(self._cur)
        self._cur = []

    def _endPath(self):
        self._closePath()


def _contours_to_shapely(contours: List[List[Tuple[float, float]]]) -> Any:
    polys: List[Polygon] = []
    for pts in contours:
        if len(pts) < 3:
            continue
        p = Polygon(pts)
        if not p.is_valid:
            p = p.buffer(0)
        if p.is_empty or p.area < 1e-4:
            continue
        if isinstance(p, MultiPolygon):
            polys.extend(list(p.geoms))
        elif isinstance(p, Polygon):
            polys.append(p)
    if not polys:
        return Polygon()
    polys.sort(key=lambda g: g.area, reverse=True)
    result = Polygon()
    for p in polys:
        if result.is_empty:
            result = p
        else:
            inter = result.intersection(p)
            if not inter.is_empty and inter.area > 0.5 * p.area:
                result = result.difference(p)
            else:
                result = result.union(p)
    return result if result.is_valid else result.buffer(0)


def _text_to_shapely(text: str, target_h: float, max_w: float, font_path: str = "", custom_font_b64: str = "") -> Any:
    text = (text or "").strip()
    if not text:
        return Polygon()
    tt = _load_ttfont(font_path, custom_font_b64)
    if tt is None:
        return Polygon()
    cmap = tt.getBestCmap() or {}
    gset = tt.getGlyphSet()
    hmtx = tt["hmtx"].metrics
    upm = float(tt["head"].unitsPerEm or 1000.0)
    scale = target_h / (upm * 0.72)

    pen_geoms = []
    cursor_x = 0.0
    for ch in text:
        code = ord(ch)
        gname = cmap.get(code)
        if gname is None and ch.upper() != ch:
            gname = cmap.get(ord(ch.upper()))
        if gname is None or gname not in gset:
            cursor_x += upm * 0.42
            continue
        adv = float(hmtx.get(gname, (upm * 0.5, 0))[0])
        if not ch.isspace():
            if DecomposingRecordingPen is not None:
                rec = DecomposingRecordingPen(gset)
                gset[gname].draw(rec)
                pb = _PolyBuilderPen(gset, steps=4)
                rec.replay(pb)
            else:
                pb = _PolyBuilderPen(gset, steps=4)
                gset[gname].draw(pb)
            g = _contours_to_shapely(pb.contours)
            if not g.is_empty:
                pen_geoms.append(shp_translate(g, xoff=cursor_x, yoff=0.0))
        cursor_x += adv

    if not pen_geoms:
        return Polygon()
    merged = unary_union(pen_geoms)
    merged = shp_scale(merged, xfact=scale, yfact=scale, origin=(0.0, 0.0))
    minx, miny, maxx, maxy = merged.bounds
    w = max(maxx - minx, 1e-4)
    if max_w > 0 and w > max_w:
        s = max_w / w
        merged = shp_scale(merged, xfact=s, yfact=s, origin=(minx, miny))
        minx, miny, maxx, maxy = merged.bounds
    merged = shp_translate(merged, xoff=-0.5 * (minx + maxx), yoff=-0.5 * (miny + maxy))
    merged = merged.buffer(0.06, join_style=2)
    return merged


# ---------------------------------------------------------------------------
# Built-in Vector Icons (16) & Custom Image Silhouette Tracer
# ---------------------------------------------------------------------------
def _vector_icon(name: str, radius: float) -> Any:
    if not name or name == "none" or radius <= 0.5:
        return Polygon()
    r = float(radius)
    n = name.lower().strip()
    if n == "star":
        return Polygon([( (r if i%2==0 else r*0.44)*math.cos(math.radians(90+i*36)), (r if i%2==0 else r*0.44)*math.sin(math.radians(90+i*36)) ) for i in range(10)])
    if n == "heart":
        pts = []
        for i in range(36):
            t = 2 * math.pi * i / 36.0
            x = 16 * (math.sin(t) ** 3)
            y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
            pts.append((x * r / 17.5, y * r / 17.5))
        return Polygon(pts).buffer(0)
    if n == "diamond":
        return Polygon([(0, r), (r * 0.72, 0.15 * r), (0, -r), (-r * 0.72, 0.15 * r)])
    if n == "bolt":
        return Polygon([(0.15*r, r), (-0.55*r, -0.05*r), (-0.02*r, -0.05*r), (-0.22*r, -r), (0.55*r, 0.08*r), (0.04*r, 0.08*r)])
    if n == "crown":
        return Polygon([(-0.85*r,-0.55*r),(0.85*r,-0.55*r),(0.95*r,0.45*r),(0.42*r,-0.02*r),(0,0.75*r),(-0.42*r,-0.02*r),(-0.95*r,0.45*r)])
    if n == "trophy":
        cup = Polygon([(-0.62*r,0.8*r),(0.62*r,0.8*r),(0.42*r,-0.05*r),(-0.42*r,-0.05*r)])
        stem = shp_box(-0.16*r, -0.55*r, 0.16*r, 0.05*r)
        base = shp_box(-0.55*r, -0.82*r, 0.55*r, -0.48*r)
        lh = Point(-0.62*r, 0.42*r).buffer(0.32*r).difference(Point(-0.62*r, 0.42*r).buffer(0.16*r))
        rh = Point(0.62*r, 0.42*r).buffer(0.32*r).difference(Point(0.62*r, 0.42*r).buffer(0.16*r))
        return unary_union([cup, stem, base, lh, rh])
    if n == "gift":
        box_b = shp_box(-0.78*r,-0.82*r,0.78*r,0.28*r)
        lid = shp_box(-0.88*r,0.22*r,0.88*r,0.52*r)
        cut_v = shp_box(-0.12*r,-0.82*r,0.12*r,0.52*r)
        cut_h = shp_box(-0.78*r,-0.35*r,0.78*r,-0.15*r)
        return unary_union([box_b.difference(cut_v).difference(cut_h), lid, Point(-0.32*r,0.72*r).buffer(0.26*r), Point(0.32*r,0.72*r).buffer(0.26*r)])
    if n == "ticket":
        return shp_box(-0.92*r,-0.55*r,0.92*r,0.55*r).difference(Point(-0.92*r,0).buffer(0.24*r)).difference(Point(0.92*r,0).buffer(0.24*r)).difference(Point(0,0).buffer(0.22*r))
    if n == "pizza":
        sl = Polygon([(0,-0.85*r),(-0.75*r,0.72*r),(0.75*r,0.72*r)])
        return sl.difference(unary_union([Point(0,0.18*r).buffer(0.14*r), Point(-0.22*r,0.45*r).buffer(0.12*r), Point(0.22*r,0.45*r).buffer(0.12*r)]))
    if n == "coffee":
        return unary_union([shp_box(-0.62*r,-0.75*r,0.42*r,0.55*r), Point(0.42*r,-0.05*r).buffer(0.38*r).difference(Point(0.42*r,-0.05*r).buffer(0.20*r))])
    if n == "dice":
        sq = shp_box(-0.78*r,-0.78*r,0.78*r,0.78*r).buffer(0.12*r)
        pips = unary_union([Point(x*r,y*r).buffer(0.14*r) for x,y in [(0,0),(-0.42,0.42),(0.42,-0.42),(-0.42,-0.42),(0.42,0.42)]])
        return sq.difference(pips)
    if n == "sparkle":
        return Polygon([( (r if i%2==0 else r*0.28)*math.cos(math.radians(i*45)), (r if i%2==0 else r*0.28)*math.sin(math.radians(i*45)) ) for i in range(8)])
    if n == "fire":
        outer = Polygon([(0,r),(0.58*r,0.2*r),(0.68*r,-0.35*r),(0.32*r,-0.85*r),(-0.32*r,-0.85*r),(-0.68*r,-0.35*r),(-0.52*r,0.25*r)]).buffer(0.08*r)
        return outer.difference(Point(0,-0.32*r).buffer(0.24*r))
    if n == "music":
        return unary_union([Point(-0.42*r,-0.58*r).buffer(0.26*r), Point(0.45*r,-0.42*r).buffer(0.26*r), shp_box(-0.26*r,-0.55*r,-0.10*r,0.75*r), shp_box(0.60*r,-0.40*r,0.76*r,0.85*r), Polygon([(-0.26*r,0.56*r),(0.76*r,0.68*r),(0.76*r,0.88*r),(-0.26*r,0.76*r)])])
    if n == "check":
        return Polygon([(-0.82*r,0.02*r),(-0.25*r,-0.58*r),(0.85*r,0.62*r),(0.62*r,0.84*r),(-0.25*r,-0.12*r),(-0.60*r,0.24*r)])
    if n == "smile":
        face = Point(0,0).buffer(0.88*r)
        mouth = Point(0,-0.05*r).buffer(0.48*r).difference(Point(0,-0.05*r).buffer(0.32*r)).intersection(shp_box(-r,-r,r,-0.12*r))
        return face.difference(unary_union([Point(-0.30*r,0.25*r).buffer(0.13*r), Point(0.30*r,0.25*r).buffer(0.13*r), mouth]))
    return Polygon()


def _otsu_threshold(gray: np.ndarray) -> float:
    hist, _ = np.histogram(gray.ravel(), bins=256, range=(0, 256))
    total = float(gray.size)
    if total <= 0:
        return 128.0
    sum_total = float(np.dot(np.arange(256), hist))
    sum_b = 0.0
    w_b = 0.0
    max_var = -1.0
    thresh = 128.0
    for t in range(256):
        w_b += float(hist[t])
        if w_b <= 0.0:
            continue
        w_f = total - w_b
        if w_f <= 0.0:
            break
        sum_b += t * float(hist[t])
        m_b = sum_b / w_b
        m_f = (sum_total - sum_b) / w_f
        var_b = w_b * w_f * (m_b - m_f) ** 2
        if var_b > max_var:
            max_var = var_b
            thresh = float(t)
    return thresh


def _image_b64_to_shapely(img_b64: str, target_r: float) -> Any:
    if not img_b64 or Image is None or target_r <= 0.5:
        return Polygon()
    try:
        raw = img_b64.split(",", 1)[-1]
        im = Image.open(io.BytesIO(base64.b64decode(raw))).convert("RGBA")
        # Crop transparent margin if present so logo fills full target_r crisply
        bbox = im.getbbox()
        if bbox:
            im = im.crop(bbox)
        im.thumbnail((96, 96), Image.Resampling.LANCZOS)
        arr = np.asarray(im, dtype=np.uint8)
        alpha = arr[:, :, 3]
        gray = (0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]).astype(np.float32)
        if int((alpha < 128).sum()) > int(alpha.size * 0.08):
            # Transparent PNG: if opaque area is mostly solid badge/square (>78%), extract internal detail via Otsu
            opaque = alpha >= 128
            if float(opaque.mean()) > 0.78:
                t = _otsu_threshold(gray[opaque])
                border = np.concatenate([gray[0, :], gray[-1, :], gray[:, 0], gray[:, -1]])
                bg_luma = float(np.median(border)) if border.size else 0.0
                mask = opaque & ((gray > t) if bg_luma < t else (gray < t))
            else:
                mask = opaque
        else:
            t = _otsu_threshold(gray)
            border = np.concatenate([gray[0, :], gray[-1, :], gray[:, 0], gray[:, -1]])
            bg_luma = float(np.median(border)) if border.size else 255.0
            mask = (gray > t) if bg_luma < t else (gray < t)
        h, w = mask.shape
        if not mask.any():
            return Polygon()
        cell = (2.0 * target_r) / max(w, h)
        boxes = []
        for r_i in range(h):
            row = mask[r_i]
            c = 0
            while c < w:
                if row[c]:
                    c0 = c
                    while c < w and row[c]:
                        c += 1
                    boxes.append(shp_box((c0 - w / 2.0) * cell, (h / 2.0 - r_i - 1.0) * cell, (c - w / 2.0) * cell, (h / 2.0 - r_i) * cell))
                else:
                    c += 1
        g = unary_union(boxes).buffer(cell * 0.16, join_style=2).simplify(cell * 0.22, preserve_topology=True)
        return g if g.is_valid else g.buffer(0)
    except Exception:
        return Polygon()


# ---------------------------------------------------------------------------
# Pure-NumPy + Shapely Watertight MeshKit (0 Open Edges Guaranteed, Zero C++ Deps)
# ---------------------------------------------------------------------------
VF = Tuple[np.ndarray, np.ndarray]


class MeshKit:
    @staticmethod
    def empty() -> VF:
        return np.zeros((0, 3), dtype=np.float32), np.zeros((0, 3), dtype=np.int32)

    @staticmethod
    def merge(meshes: Sequence[VF]) -> VF:
        vs, fs, off = [], [], 0
        for v, f in meshes:
            if len(v) == 0 or len(f) == 0:
                continue
            vs.append(np.asarray(v, dtype=np.float32))
            fs.append(np.asarray(f, dtype=np.int32) + off)
            off += len(v)
        return (np.vstack(vs), np.vstack(fs)) if vs else MeshKit.empty()

    @staticmethod
    def shift(vf: VF, dx: float = 0.0, dy: float = 0.0, dz: float = 0.0) -> VF:
        v, f = vf
        if len(v) == 0:
            return v, f
        nv = v.copy()
        nv[:, 0] += dx
        nv[:, 1] += dy
        nv[:, 2] += dz
        return nv, f

    @staticmethod
    def bbox(vf: VF) -> Tuple[float, float, float, float, float, float]:
        v = vf[0]
        if len(v) == 0:
            return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        return (float(v[:, 0].min()), float(v[:, 1].min()), float(v[:, 2].min()),
                float(v[:, 0].max()), float(v[:, 1].max()), float(v[:, 2].max()))

    @staticmethod
    def count_open_edges(faces: np.ndarray) -> int:
        if len(faces) == 0:
            return 0
        edges = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
        edges = np.sort(edges, axis=1)
        _, counts = np.unique(edges, axis=0, return_counts=True)
        return int(np.sum(counts != 2))

    @staticmethod
    def _extract_polys(geom: Any) -> List[Polygon]:
        if geom is None or geom.is_empty:
            return []
        if isinstance(geom, Polygon):
            return [geom] if geom.area > 1e-5 else []
        if isinstance(geom, MultiPolygon):
            return [g for g in geom.geoms if g.area > 1e-5]
        if hasattr(geom, "geoms"):
            out = []
            for g in geom.geoms:
                out.extend(MeshKit._extract_polys(g))
            return out
        return []

    @staticmethod
    def extrude_poly(geom: Any, z0: float, z1: float) -> VF:
        if z1 <= z0 + 1e-5:
            return MeshKit.empty()
        clean = geom.buffer(0) if not geom.is_valid else geom
        polys = MeshKit._extract_polys(clean)
        if not polys:
            return MeshKit.empty()
        parts: List[VF] = []
        for poly in polys:
            p = shapely.geometry.polygon.orient(poly, sign=1.0)
            if p.area <= 1e-5:
                continue
            cdt = constrained_delaunay_triangles(p)
            v_list: List[Tuple[float, float, float]] = []
            f_list: List[Tuple[int, int, int]] = []
            v_map: Dict[Tuple[int, int, int], int] = {}

            def get_v(x: float, y: float, top: int) -> int:
                k = (int(round(x * 10000.0)), int(round(y * 10000.0)), top)
                idx = v_map.get(k)
                if idx is None:
                    idx = len(v_list)
                    v_list.append((x, y, z1 if top else z0))
                    v_map[k] = idx
                return idx

            # Track boundary edges from caps to stitch exact watertight side walls!
            edge_count: Dict[Tuple[int, int], int] = {}
            dir_edges: List[Tuple[int, int]] = []
            for tri in cdt.geoms:
                coords = list(tri.exterior.coords)[:-1]
                if len(coords) != 3:
                    continue
                (x0, y0), (x1, y1), (x2, y2) = coords
                cross = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
                if abs(cross) < 1e-9:
                    continue
                if cross < 0:
                    x1, y1, x2, y2 = x2, y2, x1, y1
                t0, t1, t2 = get_v(x0, y0, 1), get_v(x1, y1, 1), get_v(x2, y2, 1)
                b0, b1, b2 = get_v(x0, y0, 0), get_v(x1, y1, 0), get_v(x2, y2, 0)
                f_list.append((t0, t1, t2))
                f_list.append((b0, b2, b1))
                for u, w in ((t0, t1), (t1, t2), (t2, t0)):
                    ek = (u, w) if u < w else (w, u)
                    edge_count[ek] = edge_count.get(ek, 0) + 1
                    dir_edges.append((u, w))

            # Every top boundary edge (count == 1) gets an exact quad wall to its bottom twin!
            top_to_bot = {}
            for (rx, ry, top_flag), vi in v_map.items():
                if top_flag == 1:
                    top_to_bot[vi] = v_map[(rx, ry, 0)]
            for u, w in dir_edges:
                ek = (u, w) if u < w else (w, u)
                if edge_count.get(ek) == 1:
                    bu, bw = top_to_bot[u], top_to_bot[w]
                    f_list.append((u, bu, bw))
                    f_list.append((u, bw, w))

            if f_list:
                parts.append((np.asarray(v_list, dtype=np.float32), np.asarray(f_list, dtype=np.int32)))
        return MeshKit.merge(parts)

    @staticmethod
    def cylinder(cx: float, cy: float, z0: float, z1: float, r_bot: float, r_top: Optional[float] = None, segs: int = 28) -> VF:
        rt = r_bot if r_top is None else r_top
        ang = np.linspace(0.0, 2.0 * math.pi, segs, endpoint=False)
        ca, sa = np.cos(ang), np.sin(ang)
        verts = np.zeros((2 * segs + 2, 3), dtype=np.float32)
        verts[:segs, 0] = cx + r_bot * ca
        verts[:segs, 1] = cy + r_bot * sa
        verts[:segs, 2] = z0
        verts[segs:2 * segs, 0] = cx + rt * ca
        verts[segs:2 * segs, 1] = cy + rt * sa
        verts[segs:2 * segs, 2] = z1
        verts[2 * segs] = (cx, cy, z0)
        verts[2 * segs + 1] = (cx, cy, z1)
        bc, tc = 2 * segs, 2 * segs + 1
        faces = []
        for i in range(segs):
            j = (i + 1) % segs
            faces.append((bc, j, i))
            faces.append((tc, segs + i, segs + j))
            faces.append((i, j, segs + j))
            faces.append((i, segs + j, segs + i))
        return verts, np.asarray(faces, dtype=np.int32)

    @staticmethod
    def thread_rod(cx: float, cy: float, z0: float, height: float, major_r: float, pitch: float = 2.5, depth: float = 0.75, segs: int = 28) -> VF:
        """Watertight self-supporting 3D-printable helical trapezoidal thread rod (0 open edges)."""
        minor_r = max(1.8, major_r - depth)
        n_turns = max(1.0, height / pitch)
        n_rings = max(12, int(round(n_turns * 10)))
        zs = np.linspace(z0, z0 + height, n_rings + 1)
        verts = np.zeros(((n_rings + 1) * segs + 2, 3), dtype=np.float32)
        for ri, z in enumerate(zs):
            t_h = (z - z0) / height
            lead_taper = min(1.0, (1.0 - t_h) * 8.0)  # gentle lead-in chamfer at top
            twist = 2.0 * math.pi * n_turns * t_h
            for si in range(segs):
                ang = 2.0 * math.pi * si / segs
                phase = ((ang - twist) / (2.0 * math.pi)) % 1.0
                tri = 1.0 - abs(2.0 * phase - 1.0)
                r = minor_r + depth * lead_taper * min(1.0, max(0.0, tri * 1.25 - 0.12))
                verts[ri * segs + si] = (cx + r * math.cos(ang), cy + r * math.sin(ang), z)
        bc = (n_rings + 1) * segs
        tc = bc + 1
        verts[bc] = (cx, cy, z0)
        verts[tc] = (cx, cy, z0 + height)
        faces = []
        for i in range(segs):
            j = (i + 1) % segs
            faces.append((bc, j, i))
            top_off = n_rings * segs
            faces.append((tc, top_off + i, top_off + j))
        for ri in range(n_rings):
            a0 = ri * segs
            a1 = (ri + 1) * segs
            for i in range(segs):
                j = (i + 1) % segs
                faces.append((a0 + i, a0 + j, a1 + j))
                faces.append((a0 + i, a1 + j, a1 + i))
        return verts, np.asarray(faces, dtype=np.int32)

    @staticmethod
    def knurled_threaded_knob(outer_r: float, height: float, bore_r: float, flutes: int = 18, icon_name: str = "none", logo_b64: str = "") -> Tuple[VF, Optional[VF]]:
        """Flat-bed knurled knob (prints cap-down at z=0, internal thread ribs open UP, 0 supports, 0 open edges!)."""
        steps = flutes * 4
        outer_pts = []
        for i in range(steps):
            ang = 2.0 * math.pi * i / steps
            r = outer_r - 0.85 * 0.5 * (1.0 + math.cos(flutes * ang))
            outer_pts.append((r * math.cos(ang), r * math.sin(ang)))
        outer_poly = Polygon(outer_pts).buffer(0)
        # Solid cap from z=0..2.4, threaded barrel wall from z=2.4..height
        cap_h = 2.4
        cap_poly = outer_poly
        icon_vf = None
        icon_g = _image_b64_to_shapely(logo_b64, outer_r * 0.54) if logo_b64 else _vector_icon(icon_name, outer_r * 0.52)
        if icon_g is not None and not icon_g.is_empty:
            icon_g = shp_scale(icon_g, xfact=-1.0, yfact=1.0, origin=(0, 0))
            icon_vf = MeshKit.extrude_poly(icon_g, 0.0, 0.8)
            cap_bot = MeshKit.extrude_poly(cap_poly.difference(icon_g), 0.0, 0.8)
            cap_top = MeshKit.extrude_poly(cap_poly, 0.8, cap_h)
            cap_vf = MeshKit.merge([cap_bot, cap_top])
        else:
            cap_vf = MeshKit.extrude_poly(cap_poly, 0.0, cap_h)

        # Barrel ring with self-tapping internal thread ribs (prints cleanly without supports!)
        bore_pts = []
        b_steps = 36
        for i in range(b_steps):
            ang = 2.0 * math.pi * i / b_steps
            # 3-lobe self-centering internal grip matching the printed helical rod
            r = bore_r - 0.35 * max(0.0, math.cos(3 * ang))
            bore_pts.append((r * math.cos(ang), r * math.sin(ang)))
        ring_poly = outer_poly.difference(Polygon(bore_pts).buffer(0))
        barrel_vf = MeshKit.extrude_poly(ring_poly, cap_h, height)
        return MeshKit.merge([cap_vf, barrel_vf]), icon_vf


# ---------------------------------------------------------------------------
# Parametric Prize Wheel Builder (All Modes + Auto-Split up to 400mm)
# ---------------------------------------------------------------------------
def _make_dovetail_tab(length: float, neck_w: float, head_w: float, clearance: float = 0.0) -> Polygon:
    nw = neck_w * 0.5 + clearance
    hw = head_w * 0.5 + clearance
    L = length + clearance
    return Polygon([(-0.5, -nw), (L * 0.35, -nw), (L, -hw), (L, hw), (L * 0.35, nw), (-0.5, nw)])


def _assign_slice_colors(n_slices: int, num_colors: int) -> List[int]:
    nc = max(2, min(4, int(num_colors)))
    cols = [2 + (i % nc) for i in range(n_slices)]
    if n_slices > 2 and cols[-1] == cols[0]:
        for alt in range(2, 2 + nc):
            if alt != cols[0] and alt != cols[-2]:
                cols[-1] = alt
                break
    return cols


def _normalize_slices(raw_slices: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw_slices, list) or len(raw_slices) < 2:
        raw_slices = PRESET_LISTS["prizes"]
    out: List[Dict[str, Any]] = []
    for item in raw_slices[:24]:
        if isinstance(item, str):
            out.append({"text": item.strip()[:28], "weight": 1, "icon": "none", "image_b64": ""})
        elif isinstance(item, dict):
            out.append({
                "text": str(item.get("text", "")).strip()[:28],
                "weight": max(1, min(5, int(item.get("weight", 1) or 1))),
                "icon": str(item.get("icon", "none") or "none"),
                "image_b64": str(item.get("image_b64", "") or ""),
            })
    while len(out) < 2:
        out.append({"text": f"PRIZE {len(out)+1}", "weight": 1, "icon": "star", "image_b64": ""})
    return out


def _build_wheel_parts(params: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    D = max(140.0, min(400.0, float(params.get("diameter_mm", 210.0))))
    R = D * 0.5
    slices = _normalize_slices(params.get("slices"))
    num_colors = max(2, min(4, int(params.get("num_colors", 3))))
    text_orient = str(params.get("text_orientation", "radial"))
    rim_style = str(params.get("rim_style", "carnival"))
    stand_style = str(params.get("stand_style", "foot"))
    monochrome_icons = bool(params.get("monochrome_icons", False))
    bearing_608 = bool(params.get("bearing_608", False))
    shaft_clear = max(0.15, min(0.65, float(params.get("shaft_clearance_mm", 0.30))))
    enable_top_sign = bool(params.get("enable_top_sign", True))
    top_sign_text = str(params.get("top_sign_text", "SPIN TO WIN!")).strip()
    foot_title = str(params.get("foot_title", "PRIZE WHEEL")).strip()
    center_icon = str(params.get("center_icon", "star"))
    center_logo_b64 = str(params.get("center_logo_b64", ""))
    font_path = str(params.get("font_path", ""))
    custom_font_b64 = str(params.get("custom_font_b64", ""))
    prn_info = _detect_active_printer_bed()
    bed_override = float(params.get("bed_size_mm") or 0.0)
    if bed_override >= 140.0:
        bed_w = bed_d = bed_override
    else:
        bed_w, bed_d = float(prn_info["bed_x"]), float(prn_info["bed_y"])
    bed_limit = max(140.0, min(bed_w, bed_d) - 14.0)
    is_split = bool(params.get("force_split", False)) or (D > bed_limit)

    t_wheel = 5.0
    t_color = 1.0
    t_relief = 0.85
    rim_w = max(8.5, R * 0.085)
    inner_hub_r = max(18.0, R * 0.16)
    slice_outer_r = R - rim_w
    hub_hole_r = (11.0 + shaft_clear * 0.5) if bearing_608 else (6.0 + shaft_clear)

    # 2D Base disc with center bore (or 608 bearing pocket)
    outer_disc = Point(0, 0).buffer(R, resolution=40)
    bore_circle = Point(0, 0).buffer(6.8 if bearing_608 else hub_hole_r, resolution=32)
    wheel_lower_2d = outer_disc.difference(bore_circle)
    rim_ring_2d = outer_disc.difference(Point(0, 0).buffer(slice_outer_r, resolution=40))
    rim_h = 1.6 if rim_style == "smooth" else 2.2

    # Slices 2D polygons & text/icons
    total_w = sum(s["weight"] for s in slices)
    slice_colors = _assign_slice_colors(len(slices), num_colors)
    color_polys: Dict[int, List[Any]] = {2: [], 3: [], 4: [], 5: []}
    icon_color_polys: Dict[int, List[Any]] = {2: [], 3: [], 4: [], 5: []}
    text_icon_polys: List[Any] = []
    _ICON_PREF_SLOT = {
        "star": 3, "trophy": 3, "crown": 3, "bolt": 3, "fire": 3, "pizza": 3, "smile": 3,
        "diamond": 2, "music": 2, "dice": 2, "sparkle": 2,
        "check": 4, "coffee": 4,
        "heart": 5, "gift": 5, "ticket": 5,
    }
    peg_coords: List[Tuple[float, float]] = []
    slice_meta: List[Dict[str, Any]] = []

    cur_ang = 90.0
    for idx, sl in enumerate(slices):
        span = 360.0 * (sl["weight"] / total_w)
        a0, a1 = cur_ang, cur_ang - span
        mid_ang = 0.5 * (a0 + a1)
        cur_ang = a1
        slice_meta.append({
            "index": idx, "text": sl["text"], "weight": sl["weight"],
            "pct": round(100.0 * sl["weight"] / total_w, 1),
            "a0": a0, "a1": a1, "mid": mid_ang,
            "color_slot": slice_colors[idx], "icon": sl["icon"],
        })

        steps = max(6, int(math.ceil(span / 7.0)))
        pts_sec = [(slice_outer_r * math.cos(math.radians(a0 - span*si/steps)), slice_outer_r * math.sin(math.radians(a0 - span*si/steps))) for si in range(steps + 1)]
        pts_sec += [(inner_hub_r * math.cos(math.radians(a0 - span*si/steps)), inner_hub_r * math.sin(math.radians(a0 - span*si/steps))) for si in range(steps, -1, -1)]
        sec_poly = Polygon(pts_sec).buffer(-0.24, join_style=2)
        if not sec_poly.is_empty:
            color_polys[slice_colors[idx]].append(sec_poly)

        peg_r = slice_outer_r + rim_w * 0.42
        peg_coords.append((peg_r * math.cos(math.radians(a0)), peg_r * math.sin(math.radians(a0))))

        rad_len = slice_outer_r - inner_hub_r - 8.0
        mid_r = inner_hub_r + rad_len * 0.50 + 3.0
        chord_at_mid = 2.0 * mid_r * math.sin(math.radians(min(span, 60.0) * 0.42))
        has_icon = bool((sl["icon"] and sl["icon"] != "none") or sl["image_b64"])

        if sl["text"]:
            if text_orient == "radial":
                txt_h = max(4.2, min(11.5, chord_at_mid * 0.48))
                tg = _text_to_shapely(sl["text"], txt_h, rad_len * (0.64 if has_icon else 0.86), font_path, custom_font_b64)
                if not tg.is_empty:
                    r_txt = inner_hub_r + rad_len * (0.40 if has_icon else 0.52) + 3.0
                    tg = shp_translate(shp_rotate(tg, mid_ang, origin=(0, 0)), xoff=r_txt*math.cos(math.radians(mid_ang)), yoff=r_txt*math.sin(math.radians(mid_ang)))
                    text_icon_polys.append(tg)
            else:
                r_txt = inner_hub_r + rad_len * (0.44 if has_icon else 0.56) + 3.0
                chord_w = 2.0 * r_txt * math.sin(math.radians(min(span, 70.0) * 0.40))
                txt_h = max(4.0, min(10.5, rad_len * 0.28, chord_w * 0.34))
                tg = _text_to_shapely(sl["text"], txt_h, max(10.0, chord_w), font_path, custom_font_b64)
                if not tg.is_empty:
                    tg = shp_translate(shp_rotate(tg, mid_ang - 90.0, origin=(0, 0)), xoff=r_txt*math.cos(math.radians(mid_ang)), yoff=r_txt*math.sin(math.radians(mid_ang)))
                    text_icon_polys.append(tg)

        if has_icon:
            r_ic = slice_outer_r - max(10.0, rad_len * 0.19)
            ic_chord = 2.0 * r_ic * math.sin(math.radians(min(span, 60.0) * 0.38))
            ic_rad = max(3.6, min(9.5, ic_chord * 0.38, rad_len * 0.16))
            ig = _image_b64_to_shapely(sl["image_b64"], ic_rad) if sl["image_b64"] else _vector_icon(sl["icon"], ic_rad)
            if not ig.is_empty:
                ig = shp_translate(shp_rotate(ig, mid_ang - 90.0, origin=(0, 0)), xoff=r_ic*math.cos(math.radians(mid_ang)), yoff=r_ic*math.sin(math.radians(mid_ang)))
                if monochrome_icons:
                    text_icon_polys.append(ig)
                else:
                    pref = _ICON_PREF_SLOT.get(sl["icon"], 3)
                    max_slot = 1 + max(2, num_colors)
                    if pref > max_slot:
                        pref = 2 + ((pref - 2) % max(2, num_colors))
                    if pref == slice_colors[idx]:
                        pref = 2 + ((slice_colors[idx] - 2 + 1) % max(2, num_colors))
                    icon_color_polys[pref].append(ig)

    all_inlays_2d = unary_union([p for lst in color_polys.values() for p in lst]) if any(color_polys.values()) else Polygon()
    top_base_2d = wheel_lower_2d.difference(all_inlays_2d)

    # Rim accent geometry (frame / carnival bulb dots)
    rim_accent_vfs: List[VF] = []
    if rim_style == "frame":
        fr_2d = Point(0, 0).buffer(slice_outer_r + 2.6, resolution=40).difference(Point(0, 0).buffer(slice_outer_r + 0.8, resolution=40))
        rim_accent_vfs.append(MeshKit.extrude_poly(fr_2d, t_wheel + rim_h, t_wheel + rim_h + 0.8))
    elif rim_style == "carnival":
        n_bulbs = max(16, min(36, int(round(D / 10.5))))
        bulb_r = max(2.2, min(3.6, rim_w * 0.25))
        bulb_orbit = slice_outer_r + rim_w * 0.54
        for bi in range(n_bulbs):
            ang = 2.0 * math.pi * bi / n_bulbs
            rim_accent_vfs.append(MeshKit.cylinder(bulb_orbit*math.cos(ang), bulb_orbit*math.sin(ang), t_wheel + rim_h, t_wheel + rim_h + 1.1, bulb_r, bulb_r * 0.72, 14))

    parts: List[Dict[str, Any]] = []

    def _emit_wheel_region(clip_2d: Optional[Polygon], prefix: str, gid: str) -> None:
        # Base lower layer (z=0..t_wheel-t_color) + upper divider skeleton (z=t_wheel-t_color..t_wheel) + rim + hub boss + pegs
        low_2d = wheel_lower_2d.intersection(clip_2d) if clip_2d is not None else wheel_lower_2d
        up_2d = top_base_2d.intersection(clip_2d) if clip_2d is not None else top_base_2d
        rm_2d = rim_ring_2d.intersection(clip_2d) if clip_2d is not None else rim_ring_2d

        base_chunks: List[VF] = []
        if bearing_608:
            # 608 pocket starts at z=1.2..8.2; bottom 0..1.2 has 6.8mm through-bore
            pock_ring = Point(0, 0).buffer(16.5, resolution=36).difference(Point(0, 0).buffer(hub_hole_r, resolution=36))
            if clip_2d is not None:
                pock_ring = pock_ring.intersection(clip_2d)
            base_chunks.append(MeshKit.extrude_poly(low_2d, 0.0, 1.2))
            low_pock = low_2d.difference(Point(0, 0).buffer(hub_hole_r, resolution=36))
            base_chunks.append(MeshKit.extrude_poly(low_pock, 1.2, t_wheel - t_color))
            base_chunks.append(MeshKit.extrude_poly(up_2d.difference(Point(0, 0).buffer(hub_hole_r, resolution=36)), t_wheel - t_color, t_wheel))
            base_chunks.append(MeshKit.extrude_poly(pock_ring, t_wheel, 8.2))
        else:
            boss_ring = Point(0, 0).buffer(13.0, resolution=36).difference(bore_circle)
            if clip_2d is not None:
                boss_ring = boss_ring.intersection(clip_2d)
            base_chunks.append(MeshKit.extrude_poly(low_2d, 0.0, t_wheel - t_color))
            base_chunks.append(MeshKit.extrude_poly(up_2d, t_wheel - t_color, t_wheel))
            base_chunks.append(MeshKit.extrude_poly(boss_ring, t_wheel, t_wheel + 2.0))

        base_chunks.append(MeshKit.extrude_poly(rm_2d, t_wheel, t_wheel + rim_h))
        for px, py in peg_coords:
            if clip_2d is None or clip_2d.contains(Point(px, py)):
                base_chunks.append(MeshKit.cylinder(px, py, t_wheel + rim_h, t_wheel + rim_h + 6.0, 2.0, 1.85, 14))

        bm = MeshKit.merge(base_chunks)
        if len(bm[1]) > 0:
            parts.append({"name": f"{prefix}_Base", "vf": bm, "extruder": 1, "group": gid})

        for slot, lst in color_polys.items():
            if not lst:
                continue
            u = unary_union(lst)
            if clip_2d is not None:
                u = u.intersection(clip_2d)
            if not u.is_empty:
                cm = MeshKit.extrude_poly(u, t_wheel - t_color, t_wheel)
                if len(cm[1]) > 0:
                    parts.append({"name": f"{prefix}_C{slot}", "vf": cm, "extruder": slot, "group": gid})

        txt_chunks: List[VF] = []
        if text_icon_polys:
            tu = unary_union(text_icon_polys)
            if clip_2d is not None:
                tu = tu.intersection(clip_2d)
            if not tu.is_empty:
                txt_chunks.append(MeshKit.extrude_poly(tu, t_wheel, t_wheel + t_relief))
        if clip_2d is None:
            txt_chunks.extend(rim_accent_vfs)
        elif rim_style == "frame":
            fr_2d = Point(0, 0).buffer(slice_outer_r + 2.6, resolution=40).difference(Point(0, 0).buffer(slice_outer_r + 0.8, resolution=40)).intersection(clip_2d)
            txt_chunks.append(MeshKit.extrude_poly(fr_2d, t_wheel + rim_h, t_wheel + rim_h + 0.8))
        elif rim_style == "carnival":
            n_bulbs = max(16, min(36, int(round(D / 10.5))))
            bulb_r = max(2.2, min(3.6, rim_w * 0.25))
            bulb_orbit = slice_outer_r + rim_w * 0.54
            for bi in range(n_bulbs):
                ang = 2.0 * math.pi * bi / n_bulbs
                bx, by = bulb_orbit * math.cos(ang), bulb_orbit * math.sin(ang)
                if clip_2d.contains(Point(bx, by)):
                    txt_chunks.append(MeshKit.cylinder(bx, by, t_wheel + rim_h, t_wheel + rim_h + 1.1, bulb_r, bulb_r * 0.72, 14))
        tm = MeshKit.merge(txt_chunks)
        if len(tm[1]) > 0:
            parts.append({"name": f"{prefix}_Text", "vf": tm, "extruder": 6, "group": gid})

        for slot, ilst in icon_color_polys.items():
            if not ilst:
                continue
            iu = unary_union(ilst)
            if clip_2d is not None:
                iu = iu.intersection(clip_2d)
            if not iu.is_empty:
                im = MeshKit.extrude_poly(iu, t_wheel, t_wheel + t_relief)
                if len(im[1]) > 0:
                    parts.append({"name": f"{prefix}_Icons_C{slot}", "vf": im, "extruder": slot, "group": gid})

    if not is_split:
        _emit_wheel_region(None, "Wheel", "wheel")
    else:
        big = R + 20.0
        tab_r = R * 0.58
        tab_male = _make_dovetail_tab(11.0, 9.0, 15.0, 0.0)
        tab_fem = _make_dovetail_tab(11.0, 9.0, 15.0, 0.22)
        q_boxes = [shp_box(0, 0, big, big), shp_box(-big, 0, 0, big), shp_box(-big, -big, 0, 0), shp_box(0, -big, big, 0)]
        for qi in range(4):
            ang_m = (qi + 1) * 90.0
            ang_f = qi * 90.0
            tm = shp_translate(shp_rotate(tab_male, ang_m + 90.0, origin=(0, 0)), xoff=tab_r*math.cos(math.radians(ang_m)), yoff=tab_r*math.sin(math.radians(ang_m)))
            tf = shp_translate(shp_rotate(tab_fem, ang_f + 90.0, origin=(0, 0)), xoff=tab_r*math.cos(math.radians(ang_f)), yoff=tab_r*math.sin(math.radians(ang_f)))
            qp = q_boxes[qi].union(tm).difference(tf)
            _emit_wheel_region(qp, f"Wheel_Q{qi+1}", f"wheel_q{qi+1}")

    # 3. Upright Stand + Integrated Threaded Main Axle + Pointer Pivot Pin (Flat on Bed, 0 Supports!)
    # Auto-splits with tight dovetail joints whenever total height exceeds the active printer bed!
    axle_y = R + 15.0
    ptr_pin_y = axle_y + R + 9.0
    stand_h = ptr_pin_y + (12.0 if enable_top_sign else 10.0)
    stand_t = 7.0
    col_w = max(36.0, min(D * 0.18, 68.0))
    pin_dx = max(14.0, col_w * 0.34)
    pin_protrude = 7.0

    if stand_style == "wall":
        plate_w = min(max(54.0, col_w * 1.4), bed_limit - 10.0)
        st_2d = shp_box(-plate_w * 0.5, 0.0, plate_w * 0.5, stand_h).buffer(4.0, join_style=2)
        h1 = Point(0.0, 22.0).buffer(2.4)
        h2 = Point(0.0, max(54.0, axle_y - R * 0.45)).buffer(2.4)
        cs1 = Point(0.0, 22.0).buffer(4.8)
        cs2 = Point(0.0, max(54.0, axle_y - R * 0.45)).buffer(4.8)
        stand_layers_2d = [
            (st_2d.difference(unary_union([h1, h2])), 0.0, stand_t - 2.4),
            (st_2d.difference(unary_union([cs1, cs2])), stand_t - 2.4, stand_t),
        ]
    elif stand_style == "open":
        base_span = min(max(106.0, D * 0.54), bed_limit - 8.0)
        outer_a = Polygon([(-base_span*0.5, 0), (base_span*0.5, 0), (col_w*0.65, stand_h), (-col_w*0.65, stand_h)]).buffer(3.5, join_style=2)
        cut_a = Polygon([(-base_span*0.28, 16), (base_span*0.28, 16), (col_w*0.20, max(28.0, axle_y - 26)), (-col_w*0.20, max(28.0, axle_y - 26))])
        stand_layers_2d = [(outer_a.difference(cut_a), 0.0, stand_t)]
    else:
        col = Polygon([(-col_w*0.68, 12), (col_w*0.68, 12), (col_w*0.52, stand_h), (-col_w*0.52, stand_h)]).buffer(3.0, join_style=2)
        tenon = shp_box(-col_w*0.45, 0.0, col_w*0.45, 14.0)
        stand_layers_2d = [(unary_union([col, tenon]), 0.0, stand_t)]

    # Build top sign pins, main axle, and pointer pivot chunks (assigned to whichever segment owns their Y)
    top_pin_chunks: List[VF] = []
    if enable_top_sign:
        for sx in (-pin_dx, pin_dx):
            pin_2d = shp_box(sx - 3.0, stand_h - 1.0, sx + 3.0, stand_h + pin_protrude).buffer(0.6, join_style=2)
            top_pin_chunks.append(MeshKit.extrude_poly(pin_2d, 0.0, stand_t - 1.0))

    axle_standoff_h = 5.5
    axle_chunks: List[VF] = []
    if bearing_608:
        axle_chunks.append(MeshKit.cylinder(0.0, axle_y, stand_t, stand_t + axle_standoff_h, 9.5, 7.5, 28))
        axle_chunks.append(MeshKit.cylinder(0.0, axle_y, stand_t + axle_standoff_h, stand_t + axle_standoff_h + 7.4, 3.92, 3.92, 28))
        axle_chunks.append(MeshKit.thread_rod(0.0, axle_y, stand_t + axle_standoff_h + 7.4, 8.5, 3.9, pitch=2.0, depth=0.60, segs=24))
        big_bore_r = 3.9 + shaft_clear
    else:
        axle_chunks.append(MeshKit.cylinder(0.0, axle_y, stand_t, stand_t + axle_standoff_h, 9.5, 8.0, 28))
        axle_chunks.append(MeshKit.cylinder(0.0, axle_y, stand_t + axle_standoff_h, stand_t + axle_standoff_h + t_wheel + 2.6, 5.95, 5.95, 28))
        axle_chunks.append(MeshKit.thread_rod(0.0, axle_y, stand_t + axle_standoff_h + t_wheel + 2.6, 9.5, 5.9, pitch=2.5, depth=0.75, segs=28))
        big_bore_r = 5.9 + shaft_clear

    ptr_pin_chunks: List[VF] = [
        MeshKit.cylinder(0.0, ptr_pin_y, stand_t, stand_t + axle_standoff_h + 2.0, 6.2, 5.2, 24),
        MeshKit.cylinder(0.0, ptr_pin_y, stand_t + axle_standoff_h + 2.0, stand_t + axle_standoff_h + 7.4, 3.9, 3.9, 24),
        MeshKit.thread_rod(0.0, ptr_pin_y, stand_t + axle_standoff_h + 7.4, 7.5, 3.85, pitch=2.0, depth=0.60, segs=24),
    ]

    # Measure real stand Y extent and auto-split into dovetail-interlocking segments if > bed_limit
    st_bounds = unary_union([g for g, _, _ in stand_layers_2d]).bounds
    stand_min_y = st_bounds[1]
    stand_max_y = max(st_bounds[3], (stand_h + pin_protrude + 0.6) if enable_top_sign else st_bounds[3])
    stand_total_h = stand_max_y - stand_min_y
    dt_h = 9.0
    stand_cut_ys: List[float] = []
    if stand_total_h > bed_limit:
        max_seg = max(72.0, bed_limit - dt_h - 22.0)
        n_segs = max(2, int(math.ceil(stand_total_h / max_seg)))
        keepouts = [(axle_y - 16.0, axle_y + 16.0), (ptr_pin_y - 14.0, ptr_pin_y + 14.0), (stand_min_y, stand_min_y + 24.0)]
        for ci in range(1, n_segs):
            cy = stand_min_y + stand_total_h * (ci / n_segs)
            for klo, khi in keepouts:
                if klo <= cy <= khi:
                    # Push to whichever side stays inside segment budget
                    cy = khi + 2.0 if (khi + 2.0 - stand_min_y) <= max_seg * ci else klo - 2.0
            stand_cut_ys.append(round(cy, 2))
        stand_cut_ys = sorted(set(stand_cut_ys))

    stand_parts_count = len(stand_cut_ys) + 1
    if stand_parts_count == 1:
        stand_chunks = [MeshKit.extrude_poly(g, z0, z1) for g, z0, z1 in stand_layers_2d]
        stand_chunks.extend(top_pin_chunks)
        stand_chunks.extend(axle_chunks)
        stand_chunks.extend(ptr_pin_chunks)
        parts.append({"name": "Stand_Upright", "vf": MeshKit.merge(stand_chunks), "extruder": 1, "group": "stand"})
    else:
        dt_w_base = max(10.0, min(14.0, col_w * 0.34))
        dt_w_tip = max(14.0, min(19.0, col_w * 0.48))
        dt_male = shp_rotate(_make_dovetail_tab(dt_h, dt_w_base, dt_w_tip, 0.0), 90.0, origin=(0, 0))
        dt_fem = shp_rotate(_make_dovetail_tab(dt_h, dt_w_base, dt_w_tip, 0.22), 90.0, origin=(0, 0))
        y_edges = [stand_min_y - 10.0] + stand_cut_ys + [stand_max_y + 20.0]
        big_x = max(260.0, bed_w)
        for si in range(stand_parts_count):
            y0, y1 = y_edges[si], y_edges[si + 1]
            clip = shp_box(-big_x, y0, big_x, y1)
            if si < stand_parts_count - 1:
                clip = clip.union(shp_translate(dt_male, xoff=0.0, yoff=y1))
            if si > 0:
                clip = clip.difference(shp_translate(dt_fem, xoff=0.0, yoff=y0))
            seg_chunks: List[VF] = []
            for g, z0, z1 in stand_layers_2d:
                sg = g.intersection(clip)
                if not sg.is_empty:
                    seg_chunks.append(MeshKit.extrude_poly(sg, z0, z1))
            if y0 <= axle_y < y1:
                seg_chunks.extend(axle_chunks)
            if y0 <= ptr_pin_y < y1:
                seg_chunks.extend(ptr_pin_chunks)
            if si == stand_parts_count - 1:
                seg_chunks.extend(top_pin_chunks)
            sm = MeshKit.merge(seg_chunks)
            if len(sm[1]) > 0:
                parts.append({"name": f"Stand_Upright_P{si+1}", "vf": sm, "extruder": 1, "group": f"stand_p{si+1}"})

    # 4. Flat Tabletop Foot with Engraved Title
    if stand_style == "foot":
        foot_w = min(max(120.0, D * 0.62), bed_limit - 12.0)
        foot_d = min(max(54.0, D * 0.27), bed_limit - 12.0)
        foot_h = 10.0
        foot_2d = shp_box(-foot_w * 0.5, -foot_d * 0.5, foot_w * 0.5, foot_d * 0.5).buffer(6.0, join_style=2)
        slot_2d = shp_box(-(col_w * 0.45 + 0.22), -(stand_t * 0.5 + 0.22), (col_w * 0.45 + 0.22), (stand_t * 0.5 + 0.22))
        foot_vf = MeshKit.merge([
            MeshKit.extrude_poly(foot_2d, 0.0, 2.2),
            MeshKit.extrude_poly(foot_2d.difference(slot_2d), 2.2, foot_h),
        ])
        parts.append({"name": "Stand_Foot", "vf": foot_vf, "extruder": 1, "group": "foot"})
        if foot_title:
            ft_g = _text_to_shapely(foot_title, min(11.0, foot_d * 0.26), foot_w * 0.82, font_path, custom_font_b64)
            if not ft_g.is_empty:
                ft_g = shp_translate(ft_g, xoff=0.0, yoff=-foot_d * 0.27)
                parts.append({"name": "Foot_Title_Text", "vf": MeshKit.extrude_poly(ft_g, foot_h, foot_h + 0.85), "extruder": 6, "group": "foot"})

    # 5. Rigid Swinging Pointer (Pivots freely, never bends!)
    ptr_2d = Polygon([(0, -26), (7.5, -4), (8.2, 4), (5.5, 9.5), (-5.5, 9.5), (-8.2, 4), (-7.5, -4)]).buffer(1.2, join_style=2)
    ptr_vf = MeshKit.extrude_poly(ptr_2d.difference(Point(0, 0).buffer(3.9 + shaft_clear)), 0.0, 5.0)
    parts.append({"name": "Pointer_Clicker", "vf": ptr_vf, "extruder": 3, "group": "pointer"})

    # 6. Large Center Threaded Knob + Small Pointer Threaded Knob
    big_knob_r = max(14.0, min(22.0, inner_hub_r * 0.72))
    bk_vf, bk_icon = MeshKit.knurled_threaded_knob(big_knob_r, 11.5, big_bore_r, flutes=20, icon_name=center_icon, logo_b64=center_logo_b64)
    parts.append({"name": "Knob_Center_Large", "vf": bk_vf, "extruder": 1, "group": "knob_big"})
    if bk_icon is not None and len(bk_icon[1]) > 0:
        parts.append({"name": "Knob_Center_Logo", "vf": bk_icon, "extruder": 6, "group": "knob_big"})

    sk_vf, _ = MeshKit.knurled_threaded_knob(9.5, 9.5, 3.85 + shaft_clear, flutes=14)
    parts.append({"name": "Knob_Pointer_Small", "vf": sk_vf, "extruder": 1, "group": "knob_small"})

    # 7. Swappable Top Header Sign (2-Pin Slide-On Mount, 100% Flat on Bed, 0 Supports!)
    if enable_top_sign:
        sign_w = min(max(92.0, min(D * 0.72, 200.0)), bed_limit - 10.0)
        sign_h = 34.0
        sign_t = 6.5
        s2d = shp_box(-sign_w * 0.5, 0.0, sign_w * 0.5, sign_h).buffer(4.0, join_style=2)
        # 2 mating notches on bottom edge that slide over the 2 stand top pins!
        notches = unary_union([shp_box(sx - 3.3, -1.0, sx + 3.3, pin_protrude + 1.0) for sx in (-pin_dx, pin_dx)])
        sign_vf = MeshKit.merge([
            MeshKit.extrude_poly(s2d.difference(notches), 0.0, sign_t - 1.2),
            MeshKit.extrude_poly(s2d, sign_t - 1.2, sign_t),
        ])
        parts.append({"name": "Top_Sign_Plate", "vf": sign_vf, "extruder": 2, "group": "top_sign"})
        if top_sign_text:
            st_g = _text_to_shapely(top_sign_text, 12.5, sign_w * 0.84, font_path, custom_font_b64)
            if not st_g.is_empty:
                st_g = shp_translate(st_g, xoff=0.0, yoff=sign_h * 0.56)
                parts.append({"name": "Top_Sign_Text", "vf": MeshKit.extrude_poly(st_g, sign_t, sign_t + 0.9), "extruder": 6, "group": "top_sign"})

    meta = {
        "diameter_mm": D, "is_split": is_split, "stand_split": stand_parts_count > 1,
        "stand_parts": stand_parts_count, "bed_size": [bed_w, bed_d],
        "printer_name": prn_info.get("printer_name", ""), "bed_detected": bool(prn_info.get("detected", False)),
        "slices": slice_meta, "rim_style": rim_style, "stand_style": stand_style,
        "bearing_608": bearing_608, "enable_top_sign": enable_top_sign,
    }
    return parts, meta


def _pack_groups_maxrects(parts: List[Dict[str, Any]], gap: float = 8.0) -> List[Dict[str, Any]]:
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for p in parts:
        groups.setdefault(p["group"], []).append(p)
    g_info = []
    for gid, plist in groups.items():
        minx = miny = minz = 1e9
        maxx = maxy = maxz = -1e9
        for p in plist:
            bb = MeshKit.bbox(p["vf"])
            minx, miny, minz = min(minx, bb[0]), min(miny, bb[1]), min(minz, bb[2])
            maxx, maxy, maxz = max(maxx, bb[3]), max(maxy, bb[4]), max(maxz, bb[5])
        g_info.append({"gid": gid, "plist": plist, "minx": minx, "miny": miny, "minz": minz, "w": (maxx - minx) + gap, "h": (maxy - miny) + gap})

    g_info.sort(key=lambda g: max(g["w"], g["h"]) * (g["w"] * g["h"]) ** 0.35, reverse=True)
    free_rects: List[Tuple[float, float, float, float]] = [(0.0, 0.0, 1400.0, 1400.0)]
    placed = []
    cur_w, cur_h = 0.0, 0.0
    for g in g_info:
        gw, gh = g["w"], g["h"]
        best_score = (1e18, 1e18, 1e18)
        best_pos = (0.0, 0.0)
        for rx, ry, rw, rh in free_rects:
            if gw <= rw + 1e-6 and gh <= rh + 1e-6:
                nw = max(cur_w, rx + gw)
                nh = max(cur_h, ry + gh)
                # Prefer compact square footprint (minimizes max side, then area, then distance from origin)
                score = (max(nw, nh), nw * nh, rx + ry)
                if score < best_score:
                    best_score = score
                    best_pos = (rx, ry)
        px, py = best_pos
        cur_w = max(cur_w, px + gw)
        cur_h = max(cur_h, py + gh)
        placed.append((g, px, py))
        new_free: List[Tuple[float, float, float, float]] = []
        for rx, ry, rw, rh in free_rects:
            if px >= rx + rw or px + gw <= rx or py >= ry + rh or py + gh <= ry:
                new_free.append((rx, ry, rw, rh))
                continue
            if px > rx:
                new_free.append((rx, ry, px - rx, rh))
            if px + gw < rx + rw:
                new_free.append((px + gw, ry, (rx + rw) - (px + gw), rh))
            if py > ry:
                new_free.append((rx, ry, rw, py - ry))
            if py + gh < ry + rh:
                new_free.append((rx, py + gh, rw, (ry + rh) - (py + gh)))
        # Prune contained rects
        pruned: List[Tuple[float, float, float, float]] = []
        for i, a in enumerate(new_free):
            ax, ay, aw, ah = a
            if aw < 2.0 or ah < 2.0:
                continue
            contained = False
            for j, b in enumerate(new_free):
                if i == j:
                    continue
                bx, by, bw, bh = b
                if ax >= bx - 1e-6 and ay >= by - 1e-6 and ax + aw <= bx + bw + 1e-6 and ay + ah <= by + bh + 1e-6:
                    contained = True
                    break
            if not contained:
                pruned.append(a)
        free_rects = pruned

    # Center entire packed layout around (0, 0) on Z=0
    out: List[Dict[str, Any]] = []
    cx = cur_w * 0.5
    cy = cur_h * 0.5
    for g, px, py in placed:
        dx = px - g["minx"] - cx
        dy = py - g["miny"] - cy
        dz = -g["minz"]
        for p in g["plist"]:
            out.append({
                "name": p["name"],
                "vf": (p["vf"][0] + np.array([dx, dy, dz], dtype=np.float32), p["vf"][1]),
                "extruder": p["extruder"],
                "group": p["group"],
            })
    return out

def _export_stl_bytes(parts: List[Dict[str, Any]]) -> bytes:
    verts, faces = MeshKit.merge([p["vf"] for p in parts])
    if len(faces) == 0:
        return b""
    buf = io.BytesIO()
    buf.write(b"Prize Wheel Studio v1.0.0 - SevenLabs 3D".ljust(80, b" "))
    buf.write(struct.pack("<I", len(faces)))
    tri = verts[faces]
    v0, v1, v2 = tri[:, 0], tri[:, 1], tri[:, 2]
    normals = np.cross(v1 - v0, v2 - v0)
    norms = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.divide(normals, norms, out=np.zeros_like(normals), where=norms > 1e-8)
    dtype = np.dtype([("n", "<3f4"), ("v0", "<3f4"), ("v1", "<3f4"), ("v2", "<3f4"), ("attr", "<u2")])
    rec = np.empty(len(faces), dtype=dtype)
    rec["n"], rec["v0"], rec["v1"], rec["v2"], rec["attr"] = normals, v0, v1, v2, 0
    buf.write(rec.tobytes())
    return buf.getvalue()


def _export_3mf_bytes(parts: List[Dict[str, Any]], colors: List[str]) -> bytes:
    """Export printer-preserving multi-object .3MF where each physical piece is an independent build item."""
    GROUP_NAMES = {
        "wheel": "Prize_Wheel",
        "wheel_q1": "Prize_Wheel_Q1",
        "wheel_q2": "Prize_Wheel_Q2",
        "wheel_q3": "Prize_Wheel_Q3",
        "wheel_q4": "Prize_Wheel_Q4",
        "stand": "Stand_Upright",
        "stand_p1": "Stand_Upright_Lower",
        "stand_p2": "Stand_Upright_Upper",
        "stand_p3": "Stand_Upright_Top",
        "foot": "Stand_Foot",
        "pointer": "Pointer_Clicker",
        "knob_big": "Knob_Center_Large",
        "knob_small": "Knob_Pointer_Small",
        "top_sign": "Top_Sign_Plate",
    }
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for p in parts:
        v, f = p["vf"]
        if len(f) == 0:
            continue
        grouped.setdefault(str(p.get("group", "part")), []).append(p)

    objs_xml: List[str] = []
    build_items_xml: List[str] = []
    meta_objs_xml: List[str] = []
    oid = 1

    for gid, plist in grouped.items():
        gname = GROUP_NAMES.get(gid, gid)
        if len(plist) == 1:
            p = plist[0]
            v, f = p["vf"]
            v_lines = "".join(f'<vertex x="{x:.4f}" y="{y:.4f}" z="{z:.4f}"/>' for x, y, z in v)
            f_lines = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in f)
            objs_xml.append(f'  <object id="{oid}" type="model"><mesh><vertices>{v_lines}</vertices><triangles>{f_lines}</triangles></mesh></object>')
            build_items_xml.append(f'  <item objectid="{oid}"/>')
            ext = max(1, min(6, int(p.get("extruder", 1))))
            meta_objs_xml.append(
                f'  <object id="{oid}">\n'
                f'    <metadata key="name" value="{gname}"/>\n'
                f'    <metadata key="extruder" value="{ext}"/>\n'
                f'  </object>'
            )
            oid += 1
        else:
            comp_xml: List[str] = []
            meta_parts_xml: List[str] = []
            for p in plist:
                v, f = p["vf"]
                v_lines = "".join(f'<vertex x="{x:.4f}" y="{y:.4f}" z="{z:.4f}"/>' for x, y, z in v)
                f_lines = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in f)
                objs_xml.append(f'  <object id="{oid}" type="model"><mesh><vertices>{v_lines}</vertices><triangles>{f_lines}</triangles></mesh></object>')
                comp_xml.append(f'<component objectid="{oid}"/>')
                ext = max(1, min(6, int(p.get("extruder", 1))))
                meta_parts_xml.append(f'    <part id="{oid}" subtype="normal_part"><metadata key="name" value="{p["name"]}"/><metadata key="extruder" value="{ext}"/></part>')
                oid += 1
            asm_id = oid
            oid += 1
            objs_xml.append(f'  <object id="{asm_id}" type="model"><components>{"".join(comp_xml)}</components></object>')
            build_items_xml.append(f'  <item objectid="{asm_id}"/>')
            meta_objs_xml.append(
                f'  <object id="{asm_id}">\n'
                f'    <metadata key="name" value="{gname}"/>\n' +
                "\n".join(meta_parts_xml) +
                '\n  </object>'
            )

    model_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
        ' <resources>\n' + "\n".join(objs_xml) + '\n </resources>\n'
        ' <build>\n' + "\n".join(build_items_xml) + '\n </build>\n</model>\n'
    )
    model_settings_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<config>\n' +
        "\n".join(meta_objs_xml) + '\n</config>\n'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
        '<Default Extension="config" ContentType="text/xml"/></Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("3D/3dmodel.model", model_xml)
        zf.writestr("Metadata/model_settings.config", model_settings_xml)
    return buf.getvalue()


def _build_preview_payload(params: Dict[str, Any]) -> Dict[str, Any]:
    t0 = time.perf_counter()
    parts, meta = _build_wheel_parts(params)
    packed = _pack_groups_maxrects(parts, gap=8.0)
    meshes_out = []
    total_tris = 0
    open_edges = 0
    minx = miny = minz = 1e9
    maxx = maxy = maxz = -1e9
    for p in packed:
        v, f = p["vf"]
        if len(f) == 0:
            continue
        total_tris += len(f)
        open_edges += MeshKit.count_open_edges(f)
        minx, miny, minz = min(minx, float(v[:, 0].min())), min(miny, float(v[:, 1].min())), min(minz, float(v[:, 2].min()))
        maxx, maxy, maxz = max(maxx, float(v[:, 0].max())), max(maxy, float(v[:, 1].max())), max(maxz, float(v[:, 2].max()))
        meshes_out.append({"name": p["name"], "extruder": p["extruder"], "group": p["group"], "v": np.round(v, 2).ravel().tolist(), "f": f.ravel().tolist()})
    return {
        "ok": True,
        "meta": meta,
        "stats": {
            "parts": len(meshes_out), "tris": total_tris, "open_edges": open_edges,
            "ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "dims": [round(maxx - minx, 1), round(maxy - miny, 1), round(maxz - minz, 1)] if total_tris else [0, 0, 0],
        },
        "meshes": meshes_out,
    }


def _export_file(params: Dict[str, Any], fmt: str = "3mf") -> Dict[str, Any]:
    parts, meta = _build_wheel_parts(params)
    packed = _pack_groups_maxrects(parts, gap=8.0)
    colors = params.get("colors") or DEFAULT_COLORS
    cfg = _load_cfg()
    export_dir = Path(cfg.get("export_dir") or (Path.home() / "Downloads"))
    try:
        export_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        export_dir = Path.home() / "Downloads"
        export_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    ext = "stl" if fmt.lower() == "stl" else "3mf"
    fname = f"prize_wheel_{int(meta['diameter_mm'])}mm_{ts}.{ext}"
    out_path = export_dir / fname
    raw = _export_stl_bytes(packed) if ext == "stl" else _export_3mf_bytes(packed, colors)
    out_path.write_bytes(raw)
    opened = False
    if _HAS_ORCA and hasattr(orca, "import_file"):
        try:
            orca.import_file(str(out_path))
            opened = True
        except Exception:
            pass
    return {"ok": True, "path": str(out_path), "filename": fname, "bytes": len(raw), "opened_in_orca": opened}


# ---------------------------------------------------------------------------
# 7-Language UI (EN, PT-BR, ES, DE, FR, ZH-CN, JA) + Interactive 2D Spin + WebGL 3D
# ---------------------------------------------------------------------------
UI_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Prize Wheel Studio</title>
<style>
:root{--bg:#f8fafc;--card:#ffffff;--fg:#0f172a;--muted:#64748b;--border:#e2e8f0;--accent:#0ea5e9;--accent2:#10b981;--danger:#ef4444;--panel-bg:#f1f5f9;}
[data-theme="dark"]{--bg:#0f172a;--card:#1e293b;--fg:#f1f5f9;--muted:#94a3b8;--border:#334155;--accent:#38bdf8;--accent2:#34d399;--danger:#f87171;--panel-bg:#0b1220;}
*{box-sizing:border-box;margin:0;padding:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;}
body{background:var(--bg);color:var(--fg);height:100vh;display:flex;flex-direction:column;overflow:hidden;font-size:12.5px;}
.topbar{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 14px;background:var(--card);border-bottom:1px solid var(--border);flex-shrink:0;}
.brand{display:flex;align-items:center;gap:8px;font-weight:800;font-size:14px;}
.ver{font-size:10.5px;padding:2px 7px;border-radius:999px;background:rgba(14,165,233,.14);color:var(--accent);font-weight:700;}
.top-actions{display:flex;align-items:center;gap:6px;}
.btn{border:1px solid var(--border);background:var(--card);color:var(--fg);padding:5px 10px;border-radius:7px;font-size:11.5px;font-weight:700;cursor:pointer;display:inline-flex;align-items:center;gap:5px;}
.btn:hover{border-color:var(--accent);}
.btn-primary{background:var(--accent);border-color:var(--accent);color:#fff;}
.btn-primary:hover{filter:brightness(1.06);}
.btn-green{background:var(--accent2);border-color:var(--accent2);color:#fff;}
.main{flex:1;display:grid;grid-template-columns:360px 1fr;min-height:0;}
.sidebar{background:var(--card);border-right:1px solid var(--border);overflow-y:auto;height:100%;min-height:0;padding:10px 10px 24px 10px;display:block;}
.sec{border:1px solid var(--border);border-radius:9px;background:var(--bg);margin-bottom:8px;overflow:visible;}
.sec summary{list-style:none;cursor:pointer;padding:8px 10px;font-weight:800;font-size:11.5px;display:flex;align-items:center;justify-content:space-between;background:var(--card);user-select:none;}
.sec summary::-webkit-details-marker{display:none;}
.sec summary::after{content:'▸';color:var(--muted);transition:transform .15s;}
.sec[open] summary::after{transform:rotate(90deg);}
.sec[open] summary{border-bottom:1px solid var(--border);}
.sec-body{padding:9px;display:flex;flex-direction:column;gap:7px;}
label.lbl{display:flex;justify-content:space-between;align-items:center;font-size:11px;font-weight:700;color:var(--muted);}
input[type=text],input[type=number],select,textarea{width:100%;padding:6px 8px;border:1px solid var(--border);border-radius:6px;background:var(--card);color:var(--fg);font-size:12px;}
input[type=range]{width:100%;accent-color:var(--accent);}
.row2{display:grid;grid-template-columns:1fr 1fr;gap:6px;}
.row3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:5px;}
.pill-row{display:flex;flex-wrap:wrap;gap:4px;}
.pill{padding:4px 8px;border-radius:6px;border:1px solid var(--border);background:var(--card);color:var(--fg);font-size:11px;font-weight:700;cursor:pointer;}
.pill.active{background:var(--accent);border-color:var(--accent);color:#fff;}
.slice-list{display:flex;flex-direction:column;gap:4px;max-height:240px;overflow-y:auto;padding-right:2px;}
.slice-row{display:grid;grid-template-columns:14px 1fr 48px 48px 26px 22px;gap:3px;align-items:center;background:var(--card);border:1px solid var(--border);border-radius:6px;padding:4px;}
.btn-img-on{background:rgba(16,185,129,.18)!important;border-color:var(--accent2)!important;color:var(--accent2)!important;}
.slice-dot{width:16px;height:16px;border-radius:50%;margin:0 auto;border:1px solid rgba(0,0,0,.2);}
.slice-row input,.slice-row select{padding:3px 5px;font-size:11px;}
.pct-tag{font-size:9.5px;color:var(--muted);text-align:right;font-weight:700;}
.viewport{position:relative;background:var(--panel-bg);display:flex;flex-direction:column;min-height:0;min-width:0;overflow:hidden;}
.cam3d-bar{position:absolute;bottom:14px;right:14px;display:none;gap:6px;z-index:10;background:var(--card);border:1px solid var(--border);padding:5px 7px;border-radius:10px;box-shadow:0 6px 18px rgba(0,0,0,.14);}
.vp-bar{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 12px;background:var(--card);border-bottom:1px solid var(--border);flex-wrap:wrap;}
.vp-tabs{display:flex;gap:5px;}
.vp-stats{display:flex;gap:6px;flex-wrap:wrap;font-size:11px;font-weight:700;}
.stat-pill{padding:3px 8px;border-radius:999px;background:var(--bg);border:1px solid var(--border);color:var(--fg);}
.stat-pill.ok{background:rgba(16,185,129,.14);border-color:var(--accent2);color:var(--accent2);}
.canvas-wrap{flex:1;position:relative;overflow:hidden;display:flex;align-items:center;justify-content:center;}
canvas{display:block;width:100%;height:100%;}
.spin-overlay{position:absolute;bottom:16px;left:50%;transform:translateX(-50%);display:flex;align-items:center;gap:10px;background:var(--card);border:1.5px solid var(--border);padding:8px 14px;border-radius:999px;box-shadow:0 6px 20px rgba(0,0,0,.15);}
.winner-badge{font-weight:800;font-size:13px;color:var(--accent2);}
.export-bar{padding:8px 10px;border-top:1px solid var(--border);background:var(--card);display:grid;grid-template-columns:1fr 1fr;gap:6px;flex-shrink:0;}
.toast{position:fixed;bottom:18px;right:18px;background:#0f172a;color:#fff;padding:10px 14px;border-radius:9px;font-size:12px;font-weight:700;box-shadow:0 10px 25px rgba(0,0,0,.3);display:none;z-index:99;max-width:360px;}
.color-grid{display:grid;grid-template-columns:repeat(6,1fr);gap:4px;}
.color-chip{display:flex;flex-direction:column;align-items:center;gap:2px;font-size:9.5px;font-weight:700;color:var(--muted);}
.color-chip input[type=color]{width:100%;height:24px;border:1px solid var(--border);border-radius:5px;padding:0;background:none;cursor:pointer;}
.chk-row{display:flex;align-items:center;gap:6px;font-size:11.5px;font-weight:700;cursor:pointer;}
@media(max-width:860px){.main{grid-template-columns:1fr;grid-template-rows:1fr 1fr;}}
</style>
</head>
<body>
<div class="topbar">
  <div class="brand">🎡 <span data-i18n="title">Prize Wheel Studio</span> <span class="ver">v1.0.0</span></div>
  <div class="top-actions">
    <select id="langSel" style="width:auto;padding:4px 6px;font-size:11px;font-weight:700;">
      <option value="en">🇺🇸 EN</option>
      <option value="pt_BR">🇧🇷 PT-BR</option>
      <option value="es">🇪🇸 ES</option>
      <option value="de">🇩🇪 DE</option>
      <option value="fr">🇫🇷 FR</option>
      <option value="zh_CN">🇨🇳 中文</option>
      <option value="ja">🇯🇵 日本語</option>
    </select>
    <button class="btn" id="btnTheme">🌙</button>
    <button class="btn" id="btnRebuild">🔄 <span data-i18n="rebuild">Update 3D</span></button>
  </div>
</div>

<div class="main">
  <div class="sidebar">
    <!-- 1. Fields & Probabilities -->
    <details class="sec" open>
      <summary><span>🎯 <span data-i18n="sec_fields">1. Fields, Weights & Presets</span></span></summary>
      <div class="sec-body">
        <div class="pill-row" id="presetBar">
          <button class="pill" data-preset="prizes" data-i18n="p_prizes">🎁 Prizes</button>
          <button class="pill" data-preset="discounts" data-i18n="p_discounts">🏷️ Discounts</button>
          <button class="pill" data-preset="dinner" data-i18n="p_dinner">🍕 Dinner</button>
          <button class="pill" data-preset="chores" data-i18n="p_chores">🧹 Chores</button>
          <button class="pill" data-preset="classroom" data-i18n="p_classroom">🎓 Classroom</button>
          <button class="pill" data-preset="yesno" data-i18n="p_yesno">✅ Yes/No</button>
          <button class="pill" data-preset="numbers" data-i18n="p_numbers">🔢 1–12</button>
        </div>
        <div class="row2">
          <button class="btn" id="btnAddSlice">➕ <span data-i18n="add_field">Add Field</span></button>
          <button class="btn" id="btnPasteToggle">📋 <span data-i18n="paste_list">Paste List</span></button>
        </div>
        <div id="pasteBox" style="display:none;flex-direction:column;gap:4px;">
          <textarea id="pasteArea" rows="4" placeholder="One item per line (2–24 lines)..."></textarea>
          <button class="btn btn-primary" id="btnApplyPaste" data-i18n="apply_list">Apply List</button>
        </div>
        <div style="font-size:10px;color:var(--muted);" data-i18n="weight_hint">Weight 1×–5× sets slice width &amp; real odds (%).</div>
        <div class="slice-list" id="sliceList"></div>
      </div>
    </details>

    <!-- 2. Typography, Icons & Colors -->
    <details class="sec">
      <summary><span>🎨 <span data-i18n="sec_style">2. Fonts, Colors & Rim</span></span></summary>
      <div class="sec-body">
        <div class="row2">
          <div>
            <label class="lbl"><span data-i18n="slice_colors">Slice Colors</span></label>
            <select id="numColors"><option value="2">2</option><option value="3" selected>3</option><option value="4">4</option></select>
          </div>
          <div>
            <label class="lbl"><span data-i18n="text_dir">Text Layout</span></label>
            <select id="textOrient">
              <option value="radial" data-i18n="opt_radial">Along Slice (Radial)</option>
              <option value="tangential" data-i18n="opt_tangential">Across Slice</option>
            </select>
          </div>
        </div>
        <label class="lbl"><span data-i18n="rim_style">Rim Style</span></label>
        <div class="row3" id="rimBar">
          <button class="pill" data-rim="smooth" data-i18n="rim_smooth">Smooth</button>
          <button class="pill" data-rim="frame" data-i18n="rim_frame">Frame</button>
          <button class="pill active" data-rim="carnival" data-i18n="rim_carnival">🎪 Carnival</button>
        </div>
        <label class="lbl"><span data-i18n="sys_font">System Font</span></label>
        <input type="text" id="fontFilter" placeholder="Filter fonts..."/>
        <select id="fontSelect"></select>
        <div class="row2">
          <label class="btn" style="justify-content:center;">🔤 <span data-i18n="upload_ttf">Upload TTF/OTF</span><input type="file" id="ttfInput" accept=".ttf,.otf" hidden/></label>
          <label class="btn" style="justify-content:center;">🖼️ <span data-i18n="center_logo">Center Logo</span><input type="file" id="centerLogoInput" accept="image/*" hidden/></label>
        </div>
        <label class="lbl"><span data-i18n="center_icon">Center Knob Icon</span></label>
        <select id="centerIcon"></select>
        <label class="chk-row"><input type="checkbox" id="chkMonoIcons"/> <span data-i18n="mono_icons">Monochrome Icons (match text color)</span></label>
        <label class="lbl"><span data-i18n="filaments">Filament Colors (AMS / Swap)</span></label>
        <div class="color-grid" id="colorGrid"></div>
      </div>
    </details>

    <!-- 3. Stand, Top Sign & Size / Bearing -->
    <details class="sec">
      <summary><span>⚙️ <span data-i18n="sec_mech">3. Size, Stand, Top Sign & Spin Fit</span></span></summary>
      <div class="sec-body">
        <label class="lbl"><span data-i18n="printer_bed">Printer Build Plate</span><span id="bedBadge" style="color:var(--accent);font-weight:800;">Auto</span></label>
        <select id="bedSel">
          <option value="0" selected data-i18n="bed_auto">Auto (Active OrcaSlicer Printer)</option>
          <option value="180">180 × 180 mm (Mini)</option>
          <option value="220">220 × 220 mm</option>
          <option value="250">250 × 250 mm (Kobra 4 / MK4)</option>
          <option value="256">256 × 256 mm (P1S / X1C / A1)</option>
          <option value="300">300 × 300 mm</option>
          <option value="350">350 × 350 mm (Large)</option>
        </select>
        <label class="lbl"><span data-i18n="wheel_dia">Wheel Diameter</span><span id="diaVal">210 mm</span></label>
        <input type="range" id="diaRange" min="140" max="400" step="10" value="210"/>
        <label class="chk-row"><input type="checkbox" id="chkForceSplit"/><span data-i18n="force_split">Force 4-Piece Puzzle Split (for giant wheels / small beds)</span></label>
        <label class="lbl"><span data-i18n="stand_style">Stand / Mount</span></label>
        <div class="row3" id="standBar">
          <button class="pill active" data-stand="foot" data-i18n="st_foot">Foot + Title</button>
          <button class="pill" data-stand="open" data-i18n="st_open">Open Frame</button>
          <button class="pill" data-stand="wall" data-i18n="st_wall">Wall (2 Screws)</button>
        </div>
        <div id="footTitleWrap">
          <label class="lbl"><span data-i18n="foot_title">Foot Title</span></label>
          <input type="text" id="footTitle" value="PRIZE WHEEL"/>
        </div>
        <label class="chk-row"><input type="checkbox" id="chkTopSign" checked/><span data-i18n="top_sign_chk">Swappable Top Sign (2-Pin Mount)</span></label>
        <input type="text" id="topSignText" value="SPIN TO WIN!"/>
        <label class="chk-row"><input type="checkbox" id="chkBearing608"/><span data-i18n="bearing_chk">Use 608 Bearing (22×8×7 mm) for longer spins</span></label>
        <label class="lbl"><span data-i18n="spin_fit">Spin &amp; Fit Clearance</span><span id="clearVal">0.30 mm</span></label>
        <input type="range" id="clearRange" min="0.15" max="0.60" step="0.05" value="0.30"/>
      </div>
    </details>

    <!-- 4. Export Folder -->
    <details class="sec">
      <summary><span>📁 <span data-i18n="sec_export">4. Export Folder</span></span></summary>
      <div class="sec-body">
        <label class="lbl"><span data-i18n="export_dir">Custom Export Directory (optional)</span></label>
        <input type="text" id="exportDir" placeholder="Default: Downloads"/>
        <button class="btn" id="btnSaveDir" data-i18n="save_dir">Save Folder</button>
      </div>
    </details>

    <div class="export-bar">
      <button class="btn btn-primary" id="btnExport3mf">📦 <span data-i18n="exp_3mf">Export .3MF (AMS)</span></button>
      <button class="btn" id="btnExportStl">🧱 <span data-i18n="exp_stl">Export .STL</span></button>
    </div>
  </div>

  <div class="viewport">
    <div class="vp-bar">
      <div class="vp-tabs">
        <button class="pill active" id="tab2d">🎡 <span data-i18n="view_2d">2D Spin Preview</span></button>
        <button class="pill" id="tab3d">📐 <span data-i18n="view_3d">3D Print Plate</span></button>
      </div>
      <div class="vp-stats">
        <span class="stat-pill" id="stPrinter" style="display:none;">🖨️ --</span>
        <span class="stat-pill" id="stDims">--</span>
        <span class="stat-pill" id="stParts">--</span>
        <span class="stat-pill ok" id="stWatertight">0 open edges</span>
        <span class="stat-pill" id="stSplit" style="display:none;">🧩 4-Piece Split</span>
      </div>
    </div>
    <div class="canvas-wrap">
      <canvas id="cv2d"></canvas>
      <canvas id="cv3d" style="display:none;"></canvas>
      <div class="spin-overlay" id="spinBar">
        <button class="btn btn-green" id="btnSpin">🎡 <span data-i18n="spin_now">Spin Wheel!</span></button>
        <span class="winner-badge" id="winnerTxt">—</span>
      </div>
      <div class="cam3d-bar" id="cam3dBar">
        <button class="btn" id="btnCamIso" style="padding:4px 8px;font-size:11px;">Iso</button>
        <button class="btn" id="btnCamTop" style="padding:4px 8px;font-size:11px;">Top</button>
        <button class="btn" id="btnCamFront" style="padding:4px 8px;font-size:11px;">Front</button>
        <button class="btn" id="btnCamBot" style="padding:4px 8px;font-size:11px;">Bottom</button>
        <button class="btn" id="btnCamFit" style="padding:4px 8px;font-size:11px;">Fit</button>
      </div>
    </div>
  </div>
</div>
<div class="toast" id="toast"></div>

<script>
const I18N = {
  en:{title:"Prize Wheel Studio",rebuild:"Update 3D",sec_fields:"1. Fields, Weights & Presets",p_prizes:"🎁 Prizes",p_discounts:"🏷️ Discounts",p_dinner:"🍕 Dinner",p_chores:"🧹 Chores",p_classroom:"🎓 Classroom",p_yesno:"✅ Yes/No",p_numbers:"🔢 1–12",add_field:"Add Field",paste_list:"Paste List",apply_list:"Apply List",weight_hint:"Weight 1×–5× sets slice width & real odds (%).",sec_style:"2. Fonts, Colors & Rim",slice_colors:"Slice Colors",text_dir:"Text Layout",opt_radial:"Along Slice (Radial)",opt_tangential:"Across Slice",rim_style:"Rim Style",rim_smooth:"Smooth",rim_frame:"Frame",rim_carnival:"🎪 Carnival",sys_font:"System Font",upload_ttf:"Upload TTF/OTF",center_logo:"Center Logo",center_icon:"Center Knob Icon",filaments:"Filament Colors (AMS / Swap)",sec_mech:"3. Size, Stand, Top Sign & Spin Fit",wheel_dia:"Wheel Diameter",force_split:"Force 4-Piece Puzzle Split (giant wheels / small beds)",stand_style:"Stand / Mount",st_foot:"Foot + Title",st_open:"Open Frame",st_wall:"Wall (2 Screws)",foot_title:"Foot Title",top_sign_chk:"Swappable Top Sign (2-Pin Mount)",bearing_chk:"Use 608 Bearing (22×8×7 mm) for longer spins",spin_fit:"Spin & Fit Clearance",sec_export:"4. Export Folder",export_dir:"Custom Export Directory (optional)",save_dir:"Save Folder",exp_3mf:"Export .3MF (AMS)",exp_stl:"Export .STL",view_2d:"2D Spin Preview",view_3d:"3D Print Plate",spin_now:"Spin Wheel!",mono_icons:"Monochrome Icons (match text color)",def_top:"SPIN TO WIN!",def_foot:"PRIZE WHEEL",printer_bed:"Printer Build Plate",bed_auto:"Auto (Active OrcaSlicer Printer)"},
  pt_BR:{title:"Prize Wheel Studio",rebuild:"Atualizar 3D",sec_fields:"1. Campos, Chances e Exemplos",p_prizes:"🎁 Prêmios",p_discounts:"🏷️ Descontos",p_dinner:"🍕 Jantar",p_chores:"🧹 Tarefas",p_classroom:"🎓 Sala de Aula",p_yesno:"✅ Sim/Não",p_numbers:"🔢 1–12",add_field:"Novo Campo",paste_list:"Colar Lista",apply_list:"Aplicar Lista",weight_hint:"Peso 1×–5× define a largura da fatia e a % real.",sec_style:"2. Fontes, Cores e Borda",slice_colors:"Cores de Fatia",text_dir:"Texto na Fatia",opt_radial:"Ao longo (Radial)",opt_tangential:"Através da fatia",rim_style:"Estilo da Borda",rim_smooth:"Lisa",rim_frame:"Moldura",rim_carnival:"🎪 Parque",sys_font:"Fonte do Sistema",upload_ttf:"Enviar TTF/OTF",center_logo:"Logo Central",center_icon:"Ícone do Botão Central",filaments:"Cores dos Filamentos (AMS)",sec_mech:"3. Tamanho, Suporte, Placa e Giro",wheel_dia:"Diâmetro da Roleta",force_split:"Dividir em 4 Peças (roletas grandes / mesa pequena)",stand_style:"Suporte / Fixação",st_foot:"Pé + Título",st_open:"Suporte Aberto",st_wall:"Parede (2 Paraf.)",foot_title:"Título no Pé",top_sign_chk:"Placa Superior Trocável (2 Pinos)",bearing_chk:"Usar Rolamento 608 (22×8×7 mm) p/ giro longo",spin_fit:"Folga do Eixo (Giro e Ajuste)",sec_export:"4. Pasta de Exportação",export_dir:"Pasta Personalizada (opcional)",save_dir:"Salvar Pasta",exp_3mf:"Exportar .3MF (AMS)",exp_stl:"Exportar .STL",view_2d:"Prévia 2D & Girar",view_3d:"Mesa 3D Plana",spin_now:"Girar Roleta!",mono_icons:"Ícones Monocolor (cor do texto)",def_top:"GIRE PARA GANHAR!",def_foot:"ROLETA DE PRÊMIOS",printer_bed:"Mesa da Impressora",bed_auto:"Auto (Impressora Ativa no Orca)"},
  es:{title:"Prize Wheel Studio",rebuild:"Actualizar 3D",sec_fields:"1. Campos, Probabilidades y Ejemplos",p_prizes:"🎁 Premios",p_discounts:"🏷️ Descuentos",p_dinner:"🍕 Cena",p_chores:"🧹 Tareas",p_classroom:"🎓 Aula",p_yesno:"✅ Sí/No",p_numbers:"🔢 1–12",add_field:"Añadir Campo",paste_list:"Pegar Lista",apply_list:"Aplicar Lista",weight_hint:"Peso 1×–5× define el ancho y la probabilidad (%).",sec_style:"2. Fuentes, Colores y Borde",slice_colors:"Colores",text_dir:"Texto",opt_radial:"Radial",opt_tangential:"Transversal",rim_style:"Estilo de Borde",rim_smooth:"Liso",rim_frame:"Marco",rim_carnival:"🎪 Feria",sys_font:"Fuente del Sistema",upload_ttf:"Subir TTF/OTF",center_logo:"Logo Central",center_icon:"Icono del Botón",filaments:"Colores de Filamento",sec_mech:"3. Tamaño, Soporte, Letrero y Giro",wheel_dia:"Diámetro",force_split:"Dividir en 4 Piezas (ruletas grandes)",stand_style:"Soporte",st_foot:"Pie + Título",st_open:"Abierto",st_wall:"Pared (2 Torn.)",foot_title:"Título del Pie",top_sign_chk:"Letrero Superior Intercambiable (2 Pines)",bearing_chk:"Usar Rodamiento 608 (giro largo)",spin_fit:"Holgura del Eje",sec_export:"4. Carpeta de Exportación",export_dir:"Carpeta personalizada",save_dir:"Guardar",exp_3mf:"Exportar .3MF",exp_stl:"Exportar .STL",view_2d:"Vista 2D y Girar",view_3d:"Placa 3D",spin_now:"¡Girar!",mono_icons:"Iconos Monocromo (color del texto)",def_top:"¡GIRA Y GANA!",def_foot:"RULETA DE PREMIOS",printer_bed:"Cama de la Impresora",bed_auto:"Auto (Impresora Activa)"},
  de:{title:"Prize Wheel Studio",rebuild:"3D aktualisieren",sec_fields:"1. Felder, Chancen & Vorlagen",p_prizes:"🎁 Preise",p_discounts:"🏷️ Rabatte",p_dinner:"🍕 Essen",p_chores:"🧹 Haushalt",p_classroom:"🎓 Schule",p_yesno:"✅ Ja/Nein",p_numbers:"🔢 1–12",add_field:"Feld hinzu",paste_list:"Liste einfügen",apply_list:"Übernehmen",weight_hint:"Gewicht 1×–5× steuert Breite & Chance (%).",sec_style:"2. Schrift, Farben & Rand",slice_colors:"Segmentfarben",text_dir:"Textausrichtung",opt_radial:"Radial",opt_tangential:"Quer",rim_style:"Randstil",rim_smooth:"Glatt",rim_frame:"Rahmen",rim_carnival:"🎪 Jahrmarkt",sys_font:"Systemschrift",upload_ttf:"TTF/OTF laden",center_logo:"Mitten-Logo",center_icon:"Knopf-Symbol",filaments:"Filamentfarben",sec_mech:"3. Größe, Ständer, Schild & Lauf",wheel_dia:"Durchmesser",force_split:"4-teiliger Puzzle-Split (bis 400 mm)",stand_style:"Ständer",st_foot:"Fuß + Titel",st_open:"Offen",st_wall:"Wand (2 Schr.)",foot_title:"Fuß-Titel",top_sign_chk:"Wechselschild oben (2 Stifte)",bearing_chk:"608-Kugellager nutzen",spin_fit:"Achsspiel",sec_export:"4. Exportordner",export_dir:"Eigener Ordner",save_dir:"Speichern",exp_3mf:".3MF exportieren",exp_stl:".STL exportieren",view_2d:"2D-Drehvorschau",view_3d:"3D-Druckplatte",spin_now:"Drehen!",mono_icons:"Einfarbige Symbole (Textfarbe)",def_top:"DREHEN & GEWINNEN!",def_foot:"GLÜCKSRAD",printer_bed:"Druckbett-Größe",bed_auto:"Auto (Aktiver Drucker)"},
  fr:{title:"Prize Wheel Studio",rebuild:"Actualiser 3D",sec_fields:"1. Champs, Chances & Exemples",p_prizes:"🎁 Prix",p_discounts:"🏷️ Remises",p_dinner:"🍕 Dîner",p_chores:"🧹 Corvées",p_classroom:"🎓 Classe",p_yesno:"✅ Oui/Non",p_numbers:"🔢 1–12",add_field:"Ajouter",paste_list:"Coller Liste",apply_list:"Appliquer",weight_hint:"Poids 1×–5× règle la largeur et le % réel.",sec_style:"2. Polices, Couleurs & Bordure",slice_colors:"Couleurs",text_dir:"Texte",opt_radial:"Radial",opt_tangential:"Transversal",rim_style:"Bordure",rim_smooth:"Lisse",rim_frame:"Cadre",rim_carnival:"🎪 Fête",sys_font:"Police Système",upload_ttf:"Importer TTF/OTF",center_logo:"Logo Central",center_icon:"Icône du Bouton",filaments:"Couleurs Filament",sec_mech:"3. Taille, Support, Panneau & Jeu",wheel_dia:"Diamètre",force_split:"Découpe 4 pièces (grandes roues)",stand_style:"Support",st_foot:"Pied + Titre",st_open:"Ouvert",st_wall:"Mur (2 Vis)",foot_title:"Titre du Pied",top_sign_chk:"Panneau supérieur amovible (2 broches)",bearing_chk:"Roulement 608 optionnel",spin_fit:"Jeu d'axe",sec_export:"4. Dossier d'export",export_dir:"Dossier personnalisé",save_dir:"Enregistrer",exp_3mf:"Exporter .3MF",exp_stl:"Exporter .STL",view_2d:"Aperçu 2D & Lancer",view_3d:"Plateau 3D",spin_now:"Lancer la roue !",mono_icons:"Icônes Monochromes (couleur texte)",def_top:"TOURNEZ & GAGNEZ!",def_foot:"ROUE DES PRIX",printer_bed:"Plateau Imprimante",bed_auto:"Auto (Imprimante Active)"},
  zh_CN:{title:"Prize Wheel Studio",rebuild:"更新 3D",sec_fields:"1. 奖项、概率与模板",p_prizes:"🎁 奖品",p_discounts:"🏷️ 折扣",p_dinner:"🍕 晚餐",p_chores:"🧹 家务",p_classroom:"🎓 课堂",p_yesno:"✅ 是/否",p_numbers:"🔢 1–12",add_field:"添加扇区",paste_list:"粘贴列表",apply_list:"应用列表",weight_hint:"权重 1×–5× 决定扇区宽度和真实概率（%）。",sec_style:"2. 字体、配色与边框",slice_colors:"扇区颜色数",text_dir:"文字方向",opt_radial:"沿半径排列",opt_tangential:"横向排列",rim_style:"边框样式",rim_smooth:"平滑",rim_frame:"经典框",rim_carnival:"🎪 游乐园圆点",sys_font:"系统字体",upload_ttf:"上传 TTF/OTF",center_logo:"中心 Logo",center_icon:"中心旋钮图标",filaments:"耗材颜色 (AMS)",sec_mech:"3. 尺寸、支架、顶牌与间隙",wheel_dia:"转盘直径",force_split:"强制 4 块拼接（超大转盘）",stand_style:"支架方式",st_foot:"底座+标题",st_open:"镂空支架",st_wall:"壁挂（2孔）",foot_title:"底座标题",top_sign_chk:"可更换顶部招牌（双插销）",bearing_chk:"使用 608 轴承（旋转更持久）",spin_fit:"转轴间隙",sec_export:"4. 导出目录",export_dir:"自定义导出文件夹",save_dir:"保存目录",exp_3mf:"导出 .3MF (多色)",exp_stl:"导出 .STL",view_2d:"2D 试转预览",view_3d:"3D 打印板",spin_now:"转动转盘！",mono_icons:"单色图标（与文字同色）",def_top:"旋转赢大奖!",def_foot:"幸运大转盘",printer_bed:"打印机热床尺寸",bed_auto:"自动（读取当前打印机）"},
  ja:{title:"Prize Wheel Studio",rebuild:"3D 更新",sec_fields:"1. 項目・確率・テンプレート",p_prizes:"🎁 景品",p_discounts:"🏷️ 割引",p_dinner:"🍕 夕食",p_chores:"🧹 家事",p_classroom:"🎓 教室",p_yesno:"✅ Yes/No",p_numbers:"🔢 1–12",add_field:"項目追加",paste_list:"一括貼付",apply_list:"適用",weight_hint:"重み 1×–5× で幅と当選確率(%)を設定。",sec_style:"2. フォント・配色・縁デザイン",slice_colors:"色数",text_dir:"文字向き",opt_radial:"放射状",opt_tangential:"横向き",rim_style:"縁スタイル",rim_smooth:"フラット",rim_frame:"フレーム",rim_carnival:"🎪 カーニバル",sys_font:"システムフォント",upload_ttf:"TTF/OTF 読込",center_logo:"中央ロゴ",center_icon:"中央ノブアイコン",filaments:"フィラメント色",sec_mech:"3. サイズ・スタンド・上部看板",wheel_dia:"直径",force_split:"4分割パズル（大型ホイール用）",stand_style:"スタンド",st_foot:"台座+タイトル",st_open:"オープン枠",st_wall:"壁掛け(2穴)",foot_title:"台座タイトル",top_sign_chk:"着脱式トップ看板（2ピン）",bearing_chk:"608ベアリング対応",spin_fit:"軸クリアランス",sec_export:"4. 出力フォルダ",export_dir:"カスタム出力先",save_dir:"保存",exp_3mf:".3MF 出力",exp_stl:".STL 出力",view_2d:"2D 回転プレビュー",view_3d:"3D プレート",spin_now:"ルーレットを回す！",mono_icons:"単色アイコン（文字色に合わせる）",def_top:"回して当てよう!",def_foot:"プライズホイール",printer_bed:"ビルドプレートサイズ",bed_auto:"自動（現在のプリンター）"}
};

const ICONS = [
  ["none","—"],["star","⭐"],["gift","🎁"],["trophy","🏆"],["heart","❤️"],["bolt","⚡"],
  ["crown","👑"],["ticket","🎟️"],["pizza","🍕"],["coffee","☕"],["diamond","💎"],
  ["dice","🎲"],["sparkle","✨"],["fire","🔥"],["music","🎵"],["check","✅"],["smile","😄"]
];
const PRESETS_I18N = {
  pt_BR: {
    prizes: [
      {text:"PRÊMIO MÁX",weight:1,icon:"trophy"},{text:"BRINDE GRÁTIS",weight:2,icon:"gift"},
      {text:"10% OFF",weight:3,icon:"ticket"},{text:"TENTE DE NOVO",weight:3,icon:"dice"},
      {text:"20% OFF",weight:2,icon:"star"},{text:"GIRO EXTRA",weight:2,icon:"bolt"},
      {text:"ADESIVO",weight:3,icon:"heart"},{text:"PASSE VIP",weight:1,icon:"crown"}
    ],
    discounts: [
      {text:"50% OFF",weight:1,icon:"crown"},{text:"5% OFF",weight:4,icon:"ticket"},
      {text:"10% OFF",weight:3,icon:"ticket"},{text:"FRETE GRÁTIS",weight:3,icon:"gift"},
      {text:"15% OFF",weight:2,icon:"star"},{text:"25% OFF",weight:1,icon:"diamond"},
      {text:"SURPRESA",weight:2,icon:"sparkle"},{text:"LEVE 2 PAGUE 1",weight:1,icon:"fire"}
    ],
    dinner: [
      {text:"PIZZA",weight:2,icon:"pizza"},{text:"SUSHI",weight:2,icon:"star"},
      {text:"HAMBÚRGUER",weight:2,icon:"fire"},{text:"TACOS",weight:2,icon:"bolt"},
      {text:"MASSA",weight:2,icon:"heart"},{text:"SALADA",weight:1,icon:"check"},
      {text:"CHURRASCO",weight:2,icon:"crown"},{text:"DOCE",weight:1,icon:"gift"}
    ],
    chores: [
      {text:"LOUÇA",weight:2,icon:"bolt"},{text:"ASPIRAR",weight:2,icon:"star"},
      {text:"LIXO",weight:2,icon:"dice"},{text:"ROUPAS",weight:2,icon:"heart"},
      {text:"FOLGA!",weight:1,icon:"crown"},{text:"BANHEIRO",weight:1,icon:"fire"},
      {text:"PASSEAR PET",weight:2,icon:"gift"},{text:"COZINHAR",weight:2,icon:"pizza"}
    ],
    classroom: [
      {text:"SEM TAREFA",weight:1,icon:"trophy"},{text:"ESCOLHER DUPLA",weight:2,icon:"heart"},
      {text:"DICA NA PROVA",weight:2,icon:"sparkle"},{text:"ESTRELA OURO",weight:3,icon:"diamond"},
      {text:"LEITURA LIVRE",weight:2,icon:"check"},{text:"LÍDER DO DIA",weight:2,icon:"crown"},
      {text:"PONTO EXTRA",weight:2,icon:"star"},{text:"ESCOLHER MÚSICA",weight:2,icon:"music"}
    ],
    yesno: [
      {text:"SIM",weight:1,icon:"check"},{text:"NÃO",weight:1,icon:"dice"},
      {text:"SIM",weight:1,icon:"check"},{text:"NÃO",weight:1,icon:"dice"},
      {text:"SIM",weight:1,icon:"check"},{text:"NÃO",weight:1,icon:"dice"}
    ],
    numbers: Array.from({length:12}, (_,i)=>({text:String(i+1),weight:1,icon:"none"}))
  },
  es: {
    prizes: [
      {text:"GRAN PREMIO",weight:1,icon:"trophy"},{text:"REGALO GRATIS",weight:2,icon:"gift"},
      {text:"10% OFF",weight:3,icon:"ticket"},{text:"OTRA VEZ",weight:3,icon:"dice"},
      {text:"20% OFF",weight:2,icon:"star"},{text:"GIRO EXTRA",weight:2,icon:"bolt"},
      {text:"PEGATINA",weight:3,icon:"heart"},{text:"PASE VIP",weight:1,icon:"crown"}
    ],
    discounts: [
      {text:"50% OFF",weight:1,icon:"crown"},{text:"5% OFF",weight:4,icon:"ticket"},
      {text:"10% OFF",weight:3,icon:"ticket"},{text:"ENVÍO GRATIS",weight:3,icon:"gift"},
      {text:"15% OFF",weight:2,icon:"star"},{text:"25% OFF",weight:1,icon:"diamond"},
      {text:"SORPRESA",weight:2,icon:"sparkle"},{text:"2 POR 1",weight:1,icon:"fire"}
    ],
    dinner: [
      {text:"PIZZA",weight:2,icon:"pizza"},{text:"SUSHI",weight:2,icon:"star"},
      {text:"HAMBURGUESA",weight:2,icon:"fire"},{text:"TACOS",weight:2,icon:"bolt"},
      {text:"PASTA",weight:2,icon:"heart"},{text:"ENSALADA",weight:1,icon:"check"},
      {text:"PARRILLA",weight:2,icon:"crown"},{text:"POSTRE",weight:1,icon:"gift"}
    ],
    chores: [
      {text:"PLATOS",weight:2,icon:"bolt"},{text:"ASPIRAR",weight:2,icon:"star"},
      {text:"BASURA",weight:2,icon:"dice"},{text:"ROPA",weight:2,icon:"heart"},
      {text:"¡DÍA LIBRE!",weight:1,icon:"crown"},{text:"BAÑO",weight:1,icon:"fire"},
      {text:"PASEAR PERRO",weight:2,icon:"gift"},{text:"COCINAR",weight:2,icon:"pizza"}
    ],
    classroom: [
      {text:"SIN TAREA",weight:1,icon:"trophy"},{text:"ELEGIR PAREJA",weight:2,icon:"heart"},
      {text:"PISTA EXAMEN",weight:2,icon:"sparkle"},{text:"ESTRELLA ORO",weight:3,icon:"diamond"},
      {text:"LECTURA LIBRE",weight:2,icon:"check"},{text:"LÍDER EQUIPO",weight:2,icon:"crown"},
      {text:"PUNTO EXTRA",weight:2,icon:"star"},{text:"ELEGIR MÚSICA",weight:2,icon:"music"}
    ],
    yesno: [
      {text:"SÍ",weight:1,icon:"check"},{text:"NO",weight:1,icon:"dice"},
      {text:"SÍ",weight:1,icon:"check"},{text:"NO",weight:1,icon:"dice"},
      {text:"SÍ",weight:1,icon:"check"},{text:"NO",weight:1,icon:"dice"}
    ],
    numbers: Array.from({length:12}, (_,i)=>({text:String(i+1),weight:1,icon:"none"}))
  },
  de: {
    prizes: [
      {text:"HAUPTPREIS",weight:1,icon:"trophy"},{text:"GESCHENK",weight:2,icon:"gift"},
      {text:"10% RABATT",weight:3,icon:"ticket"},{text:"NOCHMAL",weight:3,icon:"dice"},
      {text:"20% RABATT",weight:2,icon:"star"},{text:"EXTRA DREH",weight:2,icon:"bolt"},
      {text:"STICKER",weight:3,icon:"heart"},{text:"VIP PASS",weight:1,icon:"crown"}
    ],
    discounts: [
      {text:"50% RABATT",weight:1,icon:"crown"},{text:"5% RABATT",weight:4,icon:"ticket"},
      {text:"10% RABATT",weight:3,icon:"ticket"},{text:"GRATIS VERSAND",weight:3,icon:"gift"},
      {text:"15% RABATT",weight:2,icon:"star"},{text:"25% RABATT",weight:1,icon:"diamond"},
      {text:"ÜBERRASCHUNG",weight:2,icon:"sparkle"},{text:"2 FÜR 1",weight:1,icon:"fire"}
    ],
    dinner: [
      {text:"PIZZA",weight:2,icon:"pizza"},{text:"SUSHI",weight:2,icon:"star"},
      {text:"BURGER",weight:2,icon:"fire"},{text:"TACOS",weight:2,icon:"bolt"},
      {text:"PASTA",weight:2,icon:"heart"},{text:"SALAT",weight:1,icon:"check"},
      {text:"GRILLEN",weight:2,icon:"crown"},{text:"DESSERT",weight:1,icon:"gift"}
    ],
    chores: [
      {text:"ABWASCH",weight:2,icon:"bolt"},{text:"STAUBSAUGEN",weight:2,icon:"star"},
      {text:"MÜLL",weight:2,icon:"dice"},{text:"WÄSCHE",weight:2,icon:"heart"},
      {text:"FREI!",weight:1,icon:"crown"},{text:"BAD PUTZEN",weight:1,icon:"fire"},
      {text:"HUND GASSI",weight:2,icon:"gift"},{text:"KOCHEN",weight:2,icon:"pizza"}
    ],
    classroom: [
      {text:"HAUSAUFGABENFREI",weight:1,icon:"trophy"},{text:"PARTNER WÄHLEN",weight:2,icon:"heart"},
      {text:"QUIZ-TIPP",weight:2,icon:"sparkle"},{text:"GOLDSTERN",weight:3,icon:"diamond"},
      {text:"FREIES LESEN",weight:2,icon:"check"},{text:"TEAMLEITER",weight:2,icon:"crown"},
      {text:"EXTRAPUNKT",weight:2,icon:"star"},{text:"LIED WÄHLEN",weight:2,icon:"music"}
    ],
    yesno: [
      {text:"JA",weight:1,icon:"check"},{text:"NEIN",weight:1,icon:"dice"},
      {text:"JA",weight:1,icon:"check"},{text:"NEIN",weight:1,icon:"dice"},
      {text:"JA",weight:1,icon:"check"},{text:"NEIN",weight:1,icon:"dice"}
    ],
    numbers: Array.from({length:12}, (_,i)=>({text:String(i+1),weight:1,icon:"none"}))
  },
  fr: {
    prizes: [
      {text:"GRAND PRIX",weight:1,icon:"trophy"},{text:"CADEAU",weight:2,icon:"gift"},
      {text:"-10%",weight:3,icon:"ticket"},{text:"REJOUER",weight:3,icon:"dice"},
      {text:"-20%",weight:2,icon:"star"},{text:"TOUR BONUS",weight:2,icon:"bolt"},
      {text:"STICKER",weight:3,icon:"heart"},{text:"PASS VIP",weight:1,icon:"crown"}
    ],
    discounts: [
      {text:"-50%",weight:1,icon:"crown"},{text:"-5%",weight:4,icon:"ticket"},
      {text:"-10%",weight:3,icon:"ticket"},{text:"PORT OFFERT",weight:3,icon:"gift"},
      {text:"-15%",weight:2,icon:"star"},{text:"-25%",weight:1,icon:"diamond"},
      {text:"MYSTÈRE",weight:2,icon:"sparkle"},{text:"1 ACHETÉ 1 OFFERT",weight:1,icon:"fire"}
    ],
    dinner: [
      {text:"PIZZA",weight:2,icon:"pizza"},{text:"SUSHI",weight:2,icon:"star"},
      {text:"BURGER",weight:2,icon:"fire"},{text:"TACOS",weight:2,icon:"bolt"},
      {text:"PÂTES",weight:2,icon:"heart"},{text:"SALADE",weight:1,icon:"check"},
      {text:"GRILLADE",weight:2,icon:"crown"},{text:"DESSERT",weight:1,icon:"gift"}
    ],
    chores: [
      {text:"VAISSELLE",weight:2,icon:"bolt"},{text:"ASPIRATEUR",weight:2,icon:"star"},
      {text:"POUBELLE",weight:2,icon:"dice"},{text:"LESSIVE",weight:2,icon:"heart"},
      {text:"REPOS!",weight:1,icon:"crown"},{text:"SALLE DE BAIN",weight:1,icon:"fire"},
      {text:"SORTIR CHIEN",weight:2,icon:"gift"},{text:"CUISINER",weight:2,icon:"pizza"}
    ],
    classroom: [
      {text:"SANS DEVOIRS",weight:1,icon:"trophy"},{text:"CHOIX BINÔME",weight:2,icon:"heart"},
      {text:"INDICE QUIZ",weight:2,icon:"sparkle"},{text:"ÉTOILE D'OR",weight:3,icon:"diamond"},
      {text:"LECTURE LIBRE",weight:2,icon:"check"},{text:"CHEF D'ÉQUIPE",weight:2,icon:"crown"},
      {text:"POINT BONUS",weight:2,icon:"star"},{text:"CHOIX MUSIQUE",weight:2,icon:"music"}
    ],
    yesno: [
      {text:"OUI",weight:1,icon:"check"},{text:"NON",weight:1,icon:"dice"},
      {text:"OUI",weight:1,icon:"check"},{text:"NON",weight:1,icon:"dice"},
      {text:"OUI",weight:1,icon:"check"},{text:"NON",weight:1,icon:"dice"}
    ],
    numbers: Array.from({length:12}, (_,i)=>({text:String(i+1),weight:1,icon:"none"}))
  },
  zh_CN: {
    prizes: [
      {text:"特等奖",weight:1,icon:"trophy"},{text:"免费礼品",weight:2,icon:"gift"},
      {text:"9折优惠",weight:3,icon:"ticket"},{text:"再来一次",weight:3,icon:"dice"},
      {text:"8折优惠",weight:2,icon:"star"},{text:"额外旋转",weight:2,icon:"bolt"},
      {text:"精美贴纸",weight:3,icon:"heart"},{text:"VIP通行证",weight:1,icon:"crown"}
    ],
    discounts: [
      {text:"半价5折",weight:1,icon:"crown"},{text:"95折",weight:4,icon:"ticket"},
      {text:"9折",weight:3,icon:"ticket"},{text:"免运费",weight:3,icon:"gift"},
      {text:"85折",weight:2,icon:"star"},{text:"75折",weight:1,icon:"diamond"},
      {text:"神秘礼盒",weight:2,icon:"sparkle"},{text:"买一送一",weight:1,icon:"fire"}
    ],
    dinner: [
      {text:"披萨",weight:2,icon:"pizza"},{text:"寿司",weight:2,icon:"star"},
      {text:"汉堡",weight:2,icon:"fire"},{text:"火锅",weight:2,icon:"bolt"},
      {text:"意面",weight:2,icon:"heart"},{text:"沙拉",weight:1,icon:"check"},
      {text:"烧烤",weight:2,icon:"crown"},{text:"甜品",weight:1,icon:"gift"}
    ],
    chores: [
      {text:"洗碗",weight:2,icon:"bolt"},{text:"吸尘",weight:2,icon:"star"},
      {text:"倒垃圾",weight:2,icon:"dice"},{text:"洗衣服",weight:2,icon:"heart"},
      {text:"休息一天",weight:1,icon:"crown"},{text:"打扫卫生间",weight:1,icon:"fire"},
      {text:"遛狗",weight:2,icon:"gift"},{text:"做饭",weight:2,icon:"pizza"}
    ],
    classroom: [
      {text:"免作业券",weight:1,icon:"trophy"},{text:"自选搭档",weight:2,icon:"heart"},
      {text:"答题提示",weight:2,icon:"sparkle"},{text:"金色星星",weight:3,icon:"diamond"},
      {text:"自由阅读",weight:2,icon:"check"},{text:"小组长",weight:2,icon:"crown"},
      {text:"额外加分",weight:2,icon:"star"},{text:"点播歌曲",weight:2,icon:"music"}
    ],
    yesno: [
      {text:"是",weight:1,icon:"check"},{text:"否",weight:1,icon:"dice"},
      {text:"是",weight:1,icon:"check"},{text:"否",weight:1,icon:"dice"},
      {text:"是",weight:1,icon:"check"},{text:"否",weight:1,icon:"dice"}
    ],
    numbers: Array.from({length:12}, (_,i)=>({text:String(i+1),weight:1,icon:"none"}))
  },
  ja: {
    prizes: [
      {text:"特賞",weight:1,icon:"trophy"},{text:"無料ギフト",weight:2,icon:"gift"},
      {text:"10% OFF",weight:3,icon:"ticket"},{text:"もう一回",weight:3,icon:"dice"},
      {text:"20% OFF",weight:2,icon:"star"},{text:"ボーナス",weight:2,icon:"bolt"},
      {text:"ステッカー",weight:3,icon:"heart"},{text:"VIPパス",weight:1,icon:"crown"}
    ],
    discounts: [
      {text:"50% OFF",weight:1,icon:"crown"},{text:"5% OFF",weight:4,icon:"ticket"},
      {text:"10% OFF",weight:3,icon:"ticket"},{text:"送料無料",weight:3,icon:"gift"},
      {text:"15% OFF",weight:2,icon:"star"},{text:"25% OFF",weight:1,icon:"diamond"},
      {text:"シークレット",weight:2,icon:"sparkle"},{text:"1つ無料",weight:1,icon:"fire"}
    ],
    dinner: [
      {text:"ピザ",weight:2,icon:"pizza"},{text:"お寿司",weight:2,icon:"star"},
      {text:"バーガー",weight:2,icon:"fire"},{text:"ラーメン",weight:2,icon:"bolt"},
      {text:"パスタ",weight:2,icon:"heart"},{text:"サラダ",weight:1,icon:"check"},
      {text:"焼肉",weight:2,icon:"crown"},{text:"スイーツ",weight:1,icon:"gift"}
    ],
    chores: [
      {text:"皿洗い",weight:2,icon:"bolt"},{text:"掃除機",weight:2,icon:"star"},
      {text:"ゴミ出し",weight:2,icon:"dice"},{text:"洗濯",weight:2,icon:"heart"},
      {text:"お休み!",weight:1,icon:"crown"},{text:"お風呂掃除",weight:1,icon:"fire"},
      {text:"犬の散歩",weight:2,icon:"gift"},{text:"料理",weight:2,icon:"pizza"}
    ],
    classroom: [
      {text:"宿題パス",weight:1,icon:"trophy"},{text:"ペア選択",weight:2,icon:"heart"},
      {text:"クイズヒント",weight:2,icon:"sparkle"},{text:"金メダル",weight:3,icon:"diamond"},
      {text:"自由読書",weight:2,icon:"check"},{text:"リーダー",weight:2,icon:"crown"},
      {text:"ボーナス点",weight:2,icon:"star"},{text:"曲リクエスト",weight:2,icon:"music"}
    ],
    yesno: [
      {text:"はい",weight:1,icon:"check"},{text:"いいえ",weight:1,icon:"dice"},
      {text:"はい",weight:1,icon:"check"},{text:"いいえ",weight:1,icon:"dice"},
      {text:"はい",weight:1,icon:"check"},{text:"いいえ",weight:1,icon:"dice"}
    ],
    numbers: Array.from({length:12}, (_,i)=>({text:String(i+1),weight:1,icon:"none"}))
  }
};

function getLocalizedPreset(key, lang){
  const loc = PRESETS_I18N[lang];
  if(loc && loc[key]) return JSON.parse(JSON.stringify(loc[key]));
  if(window.__PRESETS__ && window.__PRESETS__[key]) return JSON.parse(JSON.stringify(window.__PRESETS__[key]));
  return [];
}


let state = {
  lang: "en",
  theme: "light",
  view: "2d",
  diameter_mm: 210, bed_size_mm: 0,
  num_colors: 3,
  text_orientation: "radial",
  rim_style: "carnival",
  stand_style: "foot",
  foot_title: "PRIZE WHEEL",
  enable_top_sign: true,
  top_sign_text: "SPIN TO WIN!",
  bearing_608: false,
  shaft_clearance_mm: 0.30,
  force_split: false,
  font_path: "",
  custom_font_b64: "",
  center_icon: "star",
  center_logo_b64: "",
  colors: ["#1e293b","#0ea5e9","#f59e0b","#10b981","#ec4899","#f8fafc"],
  slices: [],
  fonts: [],
  meshes: [],
  angle: 0,
  angVel: 0,
  spinning: false,
  ptrBounce: 0,
  monochrome_icons: false,
  active_preset: "prizes"
};

function sendMsg(payload){
  if(window.orca && typeof window.orca.postMessage === "function"){
    window.orca.postMessage(JSON.stringify(payload));
  } else if(window.chrome && window.chrome.webview){
    window.chrome.webview.postMessage(JSON.stringify(payload));
  }
}

function showToast(msg){
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.style.display = "block";
  clearTimeout(t._tm);
  t._tm = setTimeout(()=>{t.style.display="none";}, 3800);
}

function applyLang(l){
  state.lang = I18N[l] ? l : "en";
  const d = I18N[state.lang];
  document.getElementById("langSel").value = state.lang;
  document.querySelectorAll("[data-i18n]").forEach(el=>{
    const k = el.getAttribute("data-i18n");
    if(d[k]) el.textContent = d[k];
  });
}

function assignSliceColorSlots(n, nc){
  const out = [];
  for(let i=0;i<n;i++) out.push(2 + (i % nc));
  if(n > 2 && out[n-1] === out[0]){
    for(let a=2;a<2+nc;a++){ if(a!==out[0] && a!==out[n-2]){ out[n-1]=a; break; } }
  }
  return out;
}

function renderSliceList(){
  const wrap = document.getElementById("sliceList");
  wrap.innerHTML = "";
  const totalW = state.slices.reduce((a,s)=>a+(s.weight||1), 0) || 1;
  const slots = assignSliceColorSlots(state.slices.length, state.num_colors);
  state.slices.forEach((sl, idx)=>{
    const row = document.createElement("div");
    row.className = "slice-row";
    const pct = ((sl.weight||1)*100/totalW).toFixed(0) + "%";
    const dot = document.createElement("div");
    dot.className = "slice-dot";
    dot.style.background = state.colors[slots[idx]-1] || "#0ea5e9";
    const inp = document.createElement("input");
    inp.type = "text"; inp.value = sl.text;
    inp.addEventListener("input", ()=>{ sl.text = inp.value; onChange(false); });
    const wSel = document.createElement("select");
    for(let w=1;w<=5;w++){
      const o = document.createElement("option");
      o.value = String(w); o.textContent = w+"× "+Math.round(w*100/(totalW - sl.weight + w))+"%";
      if(w === sl.weight) o.selected = true;
      wSel.appendChild(o);
    }
    wSel.title = pct;
    wSel.addEventListener("change", ()=>{ sl.weight = parseInt(wSel.value)||1; renderSliceList(); onChange(true); });
    const icSel = document.createElement("select");
    ICONS.forEach(([k,em])=>{
      const o = document.createElement("option");
      o.value = k; o.textContent = em;
      if(k === (sl.icon||"none")) o.selected = true;
      icSel.appendChild(o);
    });
    icSel.addEventListener("change", ()=>{ sl.icon = icSel.value; sl.image_b64 = ""; renderSliceList(); onChange(true); });

    // Per-slice custom icon/image upload button (click to upload PNG/JPG, right-click to clear)
    const imgBtn = document.createElement("button");
    imgBtn.className = "btn" + (sl.image_b64 ? " btn-img-on" : "");
    imgBtn.style.padding = "2px 3px";
    imgBtn.style.fontSize = "11px";
    imgBtn.textContent = sl.image_b64 ? "✅" : "🖼️";
    imgBtn.title = sl.image_b64 ? "Custom icon loaded (click to replace, right-click to clear)" : "Upload custom PNG/JPG icon for this slice";
    const fInp = document.createElement("input");
    fInp.type = "file"; fInp.accept = "image/png,image/jpeg,image/webp"; fInp.style.display = "none";
    fInp.addEventListener("change", e=>{
      const f = e.target.files && e.target.files[0]; if(!f) return;
      const r = new FileReader();
      r.onload = ()=>{
        sl.image_b64 = r.result;
        showToast("🖼️ Custom icon loaded: " + f.name);
        renderSliceList();
        onChange(true);
      };
      r.readAsDataURL(f);
    });
    imgBtn.addEventListener("click", ()=>fInp.click());
    imgBtn.addEventListener("contextmenu", e=>{
      e.preventDefault();
      if(sl.image_b64){ sl.image_b64 = ""; showToast("Cleared custom slice icon"); renderSliceList(); onChange(true); }
    });

    const del = document.createElement("button");
    del.className = "btn"; del.style.padding = "2px 4px"; del.textContent = "×";
    del.addEventListener("click", ()=>{
      if(state.slices.length <= 2) return;
      state.slices.splice(idx, 1);
      renderSliceList(); onChange(true);
    });
    row.append(dot, inp, wSel, icSel, imgBtn, del, fInp);
    wrap.appendChild(row);
  });
}

function renderColors(){
  const g = document.getElementById("colorGrid");
  g.innerHTML = "";
  const names = ["Base","C1","C2","C3","C4","Text"];
  state.colors.forEach((c, i)=>{
    const d = document.createElement("div");
    d.className = "color-chip";
    const inp = document.createElement("input");
    inp.type = "color"; inp.value = c;
    inp.addEventListener("input", ()=>{ state.colors[i] = inp.value; renderSliceList(); draw2D(); draw3D(); });
    const sp = document.createElement("span"); sp.textContent = names[i];
    d.append(inp, sp);
    g.appendChild(d);
  });
}

function renderFonts(filterText){
  const sel = document.getElementById("fontSelect");
  const q = (filterText||"").toLowerCase();
  sel.innerHTML = '<option value="">Auto Bold System Font</option>';
  (state.fonts||[]).forEach(f=>{
    if(q && !f.name.toLowerCase().includes(q)) return;
    const o = document.createElement("option");
    o.value = f.path; o.textContent = f.name;
    if(f.path === state.font_path) o.selected = true;
    sel.appendChild(o);
  });
}

// ---------------------------------------------------------------------------
// 2D Interactive Spin Canvas
// ---------------------------------------------------------------------------
const _imgCache = new Map();
function getCachedImg(dataUrl){
  if(!dataUrl) return null;
  let im = _imgCache.get(dataUrl);
  if(!im){
    im = new Image();
    im.onload = () => draw2D();
    im.src = dataUrl;
    _imgCache.set(dataUrl, im);
  }
  return (im.complete && im.naturalWidth > 0) ? im : null;
}

let _monoCv = null;
function drawIcon2D(ctx, img, emoji, sizePx, monoColor){
  if(img){
    const ar = img.naturalWidth / Math.max(1, img.naturalHeight);
    const dw = ar >= 1 ? sizePx : sizePx * ar;
    const dh = ar >= 1 ? sizePx / ar : sizePx;
    if(monoColor){
      if(!_monoCv) _monoCv = document.createElement("canvas");
      const s = Math.max(24, Math.ceil(sizePx * 2));
      _monoCv.width = s; _monoCv.height = s;
      const mc = _monoCv.getContext("2d");
      mc.clearRect(0, 0, s, s);
      const mdw = ar >= 1 ? s * 0.9 : s * 0.9 * ar;
      const mdh = ar >= 1 ? s * 0.9 / ar : s * 0.9;
      mc.drawImage(img, (s - mdw)*0.5, (s - mdh)*0.5, mdw, mdh);
      mc.globalCompositeOperation = "source-in";
      mc.fillStyle = monoColor;
      mc.fillRect(0, 0, s, s);
      mc.globalCompositeOperation = "source-over";
      ctx.drawImage(_monoCv, -sizePx*0.55, -sizePx*0.55, sizePx*1.1, sizePx*1.1);
    } else {
      ctx.drawImage(img, -dw*0.5, -dh*0.5, dw, dh);
    }
  } else if(emoji){
    if(monoColor){
      if(!_monoCv) _monoCv = document.createElement("canvas");
      const s = Math.max(28, Math.ceil(sizePx * 2.2));
      _monoCv.width = s; _monoCv.height = s;
      const mc = _monoCv.getContext("2d");
      mc.clearRect(0, 0, s, s);
      mc.font = Math.round(sizePx * 1.5) + "px system-ui";
      mc.textAlign = "center"; mc.textBaseline = "middle";
      mc.fillStyle = monoColor;
      mc.fillText(emoji, s*0.5, s*0.54);
      mc.globalCompositeOperation = "source-in";
      mc.fillStyle = monoColor;
      mc.fillRect(0, 0, s, s);
      mc.globalCompositeOperation = "source-over";
      ctx.drawImage(_monoCv, -sizePx*0.65, -sizePx*0.65, sizePx*1.3, sizePx*1.3);
    } else {
      ctx.font = Math.round(sizePx) + "px system-ui";
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(emoji, 0, 0);
    }
  }
}

function fillFittedText(ctx, text, x, y, maxW, maxPx, minPx){
  const t = String(text || "");
  if(!t) return;
  let sz = maxPx;
  ctx.font = "800 " + sz + "px system-ui";
  const measured = ctx.measureText(t).width;
  if(measured > maxW && measured > 0){
    sz = Math.max(minPx || 8, Math.floor(sz * (maxW / measured)));
    ctx.font = "800 " + sz + "px system-ui";
  }
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(t, x, y, maxW);
}

function draw2D(){
  const cv = document.getElementById("cv2d");
  if(!cv || cv.style.display === "none") return;
  const rect = cv.parentElement.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  cv.width = Math.max(300, Math.floor(rect.width * dpr));
  cv.height = Math.max(300, Math.floor(rect.height * dpr));
  const ctx = cv.getContext("2d");
  ctx.scale(dpr, dpr);
  const W = rect.width, H = rect.height;
  ctx.clearRect(0, 0, W, H);

  const cx = W * 0.5;
  const cy = H * 0.50 + (state.enable_top_sign ? 14 : 0);
  const R = Math.min(W, H) * 0.34;
  const rimW = R * 0.095;
  const sliceR = R - rimW;
  const hubR = R * 0.16;

  // Stand silhouette behind wheel
  ctx.save();
  ctx.fillStyle = state.colors[0];
  ctx.globalAlpha = 0.85;
  if(state.stand_style === "foot"){
    ctx.fillRect(cx - R*0.14, cy, R*0.28, R*1.12);
    ctx.beginPath();
    ctx.roundRect(cx - R*0.62, cy + R*1.04, R*1.24, R*0.18, 6);
    ctx.fill();
    if(state.foot_title){
      ctx.globalAlpha = 1;
      ctx.fillStyle = state.colors[5];
      fillFittedText(ctx, state.foot_title, cx, cy + R*1.13, R*1.12, Math.max(10, Math.round(R*0.095)), 7);
    }
  } else if(state.stand_style === "open"){
    ctx.beginPath();
    ctx.moveTo(cx - R*0.56, cy + R*1.18);
    ctx.lineTo(cx - R*0.18, cy - R*1.02);
    ctx.lineTo(cx + R*0.18, cy - R*1.02);
    ctx.lineTo(cx + R*0.56, cy + R*1.18);
    ctx.lineTo(cx + R*0.36, cy + R*1.18);
    ctx.lineTo(cx, cy + R*0.15);
    ctx.lineTo(cx - R*0.36, cy + R*1.18);
    ctx.closePath(); ctx.fill();
  }
  ctx.restore();

  // Swappable Top Sign
  if(state.enable_top_sign){
    const sw = R * 1.15, sh = R * 0.24;
    const sy = cy - R - sh - 18;
    ctx.save();
    ctx.fillStyle = state.colors[1];
    ctx.strokeStyle = state.colors[0];
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.roundRect(cx - sw*0.5, sy, sw, sh, 7); ctx.fill(); ctx.stroke();
    ctx.fillStyle = state.colors[5];
    fillFittedText(ctx, state.top_sign_text || "SPIN TO WIN!", cx, sy + sh*0.52, sw * 0.88, Math.max(11, Math.round(sh*0.48)), 8);
    ctx.restore();
  }

  // Wheel body rotated by state.angle
  ctx.save();
  ctx.translate(cx, cy);
  ctx.rotate(state.angle);

  // Outer rim
  ctx.beginPath(); ctx.arc(0, 0, R, 0, Math.PI*2);
  ctx.fillStyle = state.colors[0]; ctx.fill();

  const totalW = state.slices.reduce((a,s)=>a+(s.weight||1), 0) || 1;
  const slots = assignSliceColorSlots(state.slices.length, state.num_colors);
  let a = -Math.PI/2;
  const icMap = Object.fromEntries(ICONS);

  state.slices.forEach((sl, idx)=>{
    const span = Math.PI * 2 * ((sl.weight||1) / totalW);
    const a1 = a + span;
    const mid = 0.5 * (a + a1);
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.arc(0, 0, sliceR, a, a1);
    ctx.closePath();
    ctx.fillStyle = state.colors[slots[idx]-1] || "#0ea5e9";
    ctx.fill();
    ctx.strokeStyle = state.colors[0];
    ctx.lineWidth = 1.6;
    ctx.stroke();

    // Text & icon
    ctx.save();
    ctx.rotate(mid);
    ctx.fillStyle = state.colors[5];
    const hasIc = (sl.icon && sl.icon !== "none") || !!sl.image_b64;
    const fsz = Math.max(9, Math.min(15, Math.round(sliceR * span * 0.22)));
    ctx.font = "800 "+fsz+"px system-ui";
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    if(state.text_orientation === "radial"){
      ctx.fillText((sl.text||"").slice(0,18), hubR + (sliceR - hubR)*(hasIc ? 0.44 : 0.52), 0);
    } else {
      ctx.save();
      ctx.translate(hubR + (sliceR - hubR)*(hasIc ? 0.44 : 0.55), 0);
      ctx.rotate(Math.PI/2);
      ctx.fillText((sl.text||"").slice(0,14), 0, 0);
      ctx.restore();
    }
    if(hasIc){
      const monoCol = state.monochrome_icons ? state.colors[5] : null;
      const img = sl.image_b64 ? getCachedImg(sl.image_b64) : null;
      const sz = sl.image_b64 ? Math.max(16, Math.min(28, Math.round(sliceR * span * 0.34))) : Math.max(12, Math.round(fsz*1.15));
      ctx.save();
      ctx.translate(sliceR - 18, 0);
      if(sl.image_b64) ctx.rotate(Math.PI/2);
      drawIcon2D(ctx, img, sl.image_b64 ? null : (icMap[sl.icon] || "⭐"), sz, monoCol);
      ctx.restore();
    }
    ctx.restore();

    // Rim clicker peg
    const px = (sliceR + rimW*0.42) * Math.cos(a);
    const py = (sliceR + rimW*0.42) * Math.sin(a);
    ctx.beginPath(); ctx.arc(px, py, 3.2, 0, Math.PI*2);
    ctx.fillStyle = "#e2e8f0"; ctx.fill(); ctx.strokeStyle = "#0f172a"; ctx.lineWidth = 1; ctx.stroke();
    a = a1;
  });

  // Carnival bulb dots
  if(state.rim_style === "carnival"){
    const nb = 24;
    for(let i=0;i<nb;i++){
      const ba = (Math.PI*2*i)/nb;
      ctx.beginPath();
      ctx.arc((sliceR + rimW*0.55)*Math.cos(ba), (sliceR + rimW*0.55)*Math.sin(ba), 2.5, 0, Math.PI*2);
      ctx.fillStyle = state.colors[5]; ctx.fill();
    }
  } else if(state.rim_style === "frame"){
    ctx.beginPath(); ctx.arc(0, 0, sliceR + 3, 0, Math.PI*2);
    ctx.strokeStyle = state.colors[5]; ctx.lineWidth = 2; ctx.stroke();
  }

  // Center Threaded Knob
  ctx.beginPath(); ctx.arc(0, 0, hubR, 0, Math.PI*2);
  ctx.fillStyle = state.colors[0]; ctx.fill();
  ctx.strokeStyle = state.colors[5]; ctx.lineWidth = 2; ctx.stroke();
  const cMono = state.monochrome_icons ? state.colors[5] : null;
  if(state.center_logo_b64){
    const cimg = getCachedImg(state.center_logo_b64);
    if(cimg){
      ctx.save();
      ctx.beginPath(); ctx.arc(0, 0, hubR * 0.78, 0, Math.PI*2); ctx.clip();
      drawIcon2D(ctx, cimg, null, hubR * 1.42, null);
      ctx.restore();
    }
  } else if(state.center_icon && state.center_icon !== "none"){
    ctx.save();
    ctx.fillStyle = state.colors[5];
    drawIcon2D(ctx, null, icMap[state.center_icon] || "⭐", Math.round(hubR*0.95), cMono);
    ctx.restore();
  }
  ctx.restore();

  // Swinging Rigid Pointer at 12 o'clock
  ctx.save();
  ctx.translate(cx, cy - R - 6);
  ctx.rotate(state.ptrBounce);
  ctx.beginPath();
  ctx.moveTo(0, 22); ctx.lineTo(9, -2); ctx.lineTo(-9, -2); ctx.closePath();
  ctx.fillStyle = state.colors[2] || "#f59e0b";
  ctx.fill(); ctx.strokeStyle = state.colors[0]; ctx.lineWidth = 1.8; ctx.stroke();
  ctx.beginPath(); ctx.arc(0, 0, 5, 0, Math.PI*2);
  ctx.fillStyle = state.colors[0]; ctx.fill();
  ctx.restore();
}

function getWinningSlice(){
  const totalW = state.slices.reduce((a,s)=>a+(s.weight||1), 0) || 1;
  // Pointer is at -PI/2; normalize wheel angle
  let norm = ((-state.angle) % (Math.PI*2) + Math.PI*2) % (Math.PI*2);
  let acc = 0;
  for(const sl of state.slices){
    const span = Math.PI * 2 * ((sl.weight||1)/totalW);
    if(norm >= acc && norm < acc + span) return sl;
    acc += span;
  }
  return state.slices[0] || {text:"—"};
}

let lastPegIdx = -1;
function tickSpin(){
  if(!state.spinning) return;
  state.angle += state.angVel;
  state.angVel *= 0.985;
  // Pointer peg click bounce
  const pegIdx = Math.floor((state.angle / (Math.PI*2)) * state.slices.length);
  if(pegIdx !== lastPegIdx){
    lastPegIdx = pegIdx;
    state.ptrBounce = -0.32 * Math.min(1, state.angVel * 5);
  }
  state.ptrBounce *= 0.78;
  draw2D();
  if(state.angVel < 0.0025){
    state.spinning = false;
    state.ptrBounce = 0;
    draw2D();
    const w = getWinningSlice();
    document.getElementById("winnerTxt").textContent = "🎉 " + (w.text || "WINNER");
    return;
  }
  requestAnimationFrame(tickSpin);
}

// ---------------------------------------------------------------------------
// Lightweight 3D WebGL / Canvas Painter for Flat Print-Plate View
// ---------------------------------------------------------------------------
let cam = {yaw: -0.45, pitch: 0.88, dist: 380, cx: 0, cy: 0, cz: 4};
let dragging = false, dragBtn = 0, lastX = 0, lastY = 0;
let gl = null, glProg = null, glMeshes = [], glGridBuf = null, glGridCount = 0;

function hexToRgb01(h){
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(h || "#0ea5e9");
  return m ? [parseInt(m[1],16)/255, parseInt(m[2],16)/255, parseInt(m[3],16)/255] : [0.05,0.65,0.91];
}

function initWebGL(){
  const cv = document.getElementById("cv3d");
  if(!cv || gl) return;
  gl = cv.getContext("webgl", {antialias: true, alpha: true, preserveDrawingBuffer: true});
  if(!gl) return;
  const vs = `attribute vec3 aP; attribute vec3 aN; uniform mat4 uMVP; varying vec3 vN;
    void main(){ vN = aN; gl_Position = uMVP * vec4(aP, 1.0); }`;
  const fs = `precision mediump float; varying vec3 vN; uniform vec3 uCol; uniform float uGrid;
    void main(){
      if(uGrid > 0.5){ gl_FragColor = vec4(uCol, 0.32); return; }
      vec3 n = normalize(vN);
      vec3 l1 = normalize(vec3(0.55, 0.45, 0.85));
      vec3 l2 = normalize(vec3(-0.65, -0.35, 0.50));
      float d1 = max(dot(n, l1), 0.0);
      float d2 = max(dot(n, l2), 0.0) * 0.38;
      float hemi = 0.30 + 0.18 * (n.z * 0.5 + 0.5);
      vec3 h = normalize(l1 + vec3(0.0, -0.25, 0.95));
      float spec = pow(max(dot(n, h), 0.0), 28.0) * 0.20;
      vec3 c = uCol * (hemi + d1 * 0.68 + d2) + vec3(spec);
      gl_FragColor = vec4(c, 1.0);
    }`;
  function sh(t, s){ const o = gl.createShader(t); gl.shaderSource(o, s); gl.compileShader(o); return o; }
  glProg = gl.createProgram();
  gl.attachShader(glProg, sh(gl.VERTEX_SHADER, vs));
  gl.attachShader(glProg, sh(gl.FRAGMENT_SHADER, fs));
  gl.linkProgram(glProg);
  gl.useProgram(glProg);
  gl.enable(gl.DEPTH_TEST);
  gl.depthFunc(gl.LEQUAL);
  gl.enable(gl.POLYGON_OFFSET_FILL);
  gl.polygonOffset(1.0, 1.0);

  const lines = [];
  for(let k=-200; k<=200; k+=20){
    lines.push(k,-200,-0.08, k,200,-0.08, -200,k,-0.08, 200,k,-0.08);
  }
  glGridBuf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, glGridBuf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(lines), gl.STATIC_DRAW);
  glGridCount = lines.length / 3;
}

function uploadWebGLMeshes(fitCamera){
  initWebGL();
  if(!gl) return;
  glMeshes.forEach(m=>{ gl.deleteBuffer(m.vb); gl.deleteBuffer(m.nb); });
  glMeshes = [];
  let x0=1e9, y0=1e9, z0=1e9, x1=-1e9, y1=-1e9, z1=-1e9;
  (state.meshes || []).forEach(m=>{
    const v = m.v || [], f = m.f || [];
    const nTris = Math.floor(f.length / 3);
    if(!nTris) return;
    const pos = new Float32Array(nTris * 9);
    const nrm = new Float32Array(nTris * 9);
    for(let i=0;i<nTris;i++){
      const i0=f[i*3]*3, i1=f[i*3+1]*3, i2=f[i*3+2]*3;
      const ax=v[i0], ay=v[i0+1], az=v[i0+2];
      const bx=v[i1], by=v[i1+1], bz=v[i1+2];
      const cx=v[i2], cy=v[i2+1], cz=v[i2+2];
      if(ax<x0)x0=ax; if(ax>x1)x1=ax; if(ay<y0)y0=ay; if(ay>y1)y1=ay; if(az<z0)z0=az; if(az>z1)z1=az;
      if(bx<x0)x0=bx; if(bx>x1)x1=bx; if(by<y0)y0=by; if(by>y1)y1=by; if(bz<z0)z0=bz; if(bz>z1)z1=bz;
      if(cx<x0)x0=cx; if(cx>x1)x1=cx; if(cy<y0)y0=cy; if(cy>y1)y1=cy; if(cz<z0)z0=cz; if(cz>z1)z1=cz;
      const ux=bx-ax, uy=by-ay, uz=bz-az;
      const vx=cx-ax, vy=cy-ay, vz=cz-az;
      let nx=uy*vz-uz*vy, ny=uz*vx-ux*vz, nz=ux*vy-uy*vx;
      const nl=Math.hypot(nx,ny,nz)||1; nx/=nl; ny/=nl; nz/=nl;
      const o=i*9;
      pos[o]=ax; pos[o+1]=ay; pos[o+2]=az;
      pos[o+3]=bx; pos[o+4]=by; pos[o+5]=bz;
      pos[o+6]=cx; pos[o+7]=cy; pos[o+8]=cz;
      nrm[o]=nx; nrm[o+1]=ny; nrm[o+2]=nz;
      nrm[o+3]=nx; nrm[o+4]=ny; nrm[o+5]=nz;
      nrm[o+6]=nx; nrm[o+7]=ny; nrm[o+8]=nz;
    }
    const vb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, vb); gl.bufferData(gl.ARRAY_BUFFER, pos, gl.STATIC_DRAW);
    const nb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, nb); gl.bufferData(gl.ARRAY_BUFFER, nrm, gl.STATIC_DRAW);
    glMeshes.push({vb, nb, count: nTris*3, extruder: m.extruder || 1});
  });
  if(fitCamera && x1 > x0){
    cam.cx = (x0 + x1) * 0.5;
    cam.cy = (y0 + y1) * 0.5;
    cam.cz = (z0 + z1) * 0.35;
    const span = Math.max(120, x1 - x0, y1 - y0);
    cam.dist = span * 1.42;
  }
}

function mul4(a, b){
  const o = new Float32Array(16);
  for(let r=0;r<4;r++) for(let c=0;c<4;c++)
    o[c*4+r] = a[r]*b[c*4] + a[4+r]*b[c*4+1] + a[8+r]*b[c*4+2] + a[12+r]*b[c*4+3];
  return o;
}

function draw3D(){
  const cv = document.getElementById("cv3d");
  if(!cv || cv.style.display === "none") return;
  initWebGL();
  if(!gl || !glProg) return;
  const rect = cv.parentElement.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  const w = Math.max(2, Math.floor(rect.width * dpr));
  const h = Math.max(2, Math.floor(rect.height * dpr));
  if(cv.width !== w || cv.height !== h){ cv.width = w; cv.height = h; }
  gl.viewport(0, 0, w, h);
  gl.clearColor(0, 0, 0, 0);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

  const aspect = w / h, fov = 0.72, f = 1 / Math.tan(fov / 2), near = 1.0, far = 4000.0;
  const proj = new Float32Array([f/aspect,0,0,0, 0,f,0,0, 0,0,(far+near)/(near-far),-1, 0,0,(2*far*near)/(near-far),0]);
  const ex = cam.cx + cam.dist * Math.cos(cam.pitch) * Math.sin(cam.yaw);
  const ey = cam.cy - cam.dist * Math.cos(cam.pitch) * Math.cos(cam.yaw);
  const ez = cam.cz + cam.dist * Math.sin(cam.pitch);
  let zx=ex-cam.cx, zy=ey-cam.cy, zz=ez-cam.cz;
  let zl=Math.hypot(zx,zy,zz)||1; zx/=zl; zy/=zl; zz/=zl;
  let xx=-zy, xy=zx, xz=0;
  let xl=Math.hypot(xx,xy)||1; xx/=xl; xy/=xl;
  let yx=zy*xz-zz*xy, yy=zz*xx-zx*xz, yz=zx*xy-zy*xx;
  const view = new Float32Array([
    xx,yx,zx,0, xy,yy,zy,0, xz,yz,zz,0,
    -(xx*ex+xy*ey+xz*ez), -(yx*ex+yy*ey+yz*ez), -(zx*ex+zy*ey+zz*ez), 1
  ]);
  const mvp = mul4(proj, view);
  gl.useProgram(glProg);
  gl.uniformMatrix4fv(gl.getUniformLocation(glProg, "uMVP"), false, mvp);
  const aP = gl.getAttribLocation(glProg, "aP");
  const aN = gl.getAttribLocation(glProg, "aN");
  const uCol = gl.getUniformLocation(glProg, "uCol");
  const uGrid = gl.getUniformLocation(glProg, "uGrid");

  // Draw build plate grid
  gl.uniform1f(uGrid, 1.0);
  gl.uniform3f(uCol, 0.45, 0.55, 0.68);
  gl.bindBuffer(gl.ARRAY_BUFFER, glGridBuf);
  gl.enableVertexAttribArray(aP);
  gl.vertexAttribPointer(aP, 3, gl.FLOAT, false, 0, 0);
  gl.disableVertexAttribArray(aN);
  gl.drawArrays(gl.LINES, 0, glGridCount);

  // Draw solid Z-buffered 3D meshes
  gl.uniform1f(uGrid, 0.0);
  gl.enableVertexAttribArray(aN);
  for(const m of glMeshes){
    const rgb = hexToRgb01(state.colors[(m.extruder || 1) - 1] || "#0ea5e9");
    gl.uniform3f(uCol, rgb[0], rgb[1], rgb[2]);
    gl.bindBuffer(gl.ARRAY_BUFFER, m.vb);
    gl.vertexAttribPointer(aP, 3, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, m.nb);
    gl.vertexAttribPointer(aN, 3, gl.FLOAT, false, 0, 0);
    gl.drawArrays(gl.TRIANGLES, 0, m.count);
  }
}

function collectParams(){
  return {
    slices: state.slices,
    num_colors: state.num_colors,
    text_orientation: state.text_orientation,
    rim_style: state.rim_style,
    stand_style: state.stand_style,
    font_path: state.font_path,
    custom_font_b64: state.custom_font_b64,
    center_icon: state.center_icon,
    center_logo_b64: state.center_logo_b64,
    diameter_mm: state.diameter_mm,
    bed_size_mm: state.bed_size_mm,
    force_split: state.force_split,
    shaft_clearance_mm: state.shaft_clearance_mm,
    bearing_608: state.bearing_608,
    foot_title: state.foot_title,
    enable_top_sign: state.enable_top_sign,
    top_sign_text: state.top_sign_text,
    monochrome_icons: state.monochrome_icons,
    colors: state.colors,
  };
}

let _rebuildTimer = null;
function requestRebuild(delayMs){
  clearTimeout(_rebuildTimer);
  _rebuildTimer = setTimeout(()=>{
    sendMsg({type:"preview", params: collectParams()});
  }, typeof delayMs === "number" ? delayMs : 60);
}
function onChange(fast){
  draw2D();
  requestRebuild(fast ? 60 : 280);
}

// Inbound messages from Python
window.onOrcaMessage = function(raw){
  try{
    const msg = typeof raw === "string" ? JSON.parse(raw) : raw;
    if(msg.type === "init"){
      state.fonts = msg.fonts || [];
      if(msg.colors && msg.colors.length >= 6) state.colors = msg.colors.slice(0,6);
      if(msg.export_dir) document.getElementById("exportDir").value = msg.export_dir;
      if(msg.presets) window.__PRESETS__ = msg.presets;
      if(msg.printer){
        const pr = msg.printer;
        const bx = Math.round(pr.bed_x||250), by = Math.round(pr.bed_y||250);
        const lbl = (pr.printer_name ? (pr.printer_name + " · ") : "") + bx + "×" + by + " mm";
        const sp = document.getElementById("stPrinter");
        if(sp){ sp.textContent = "🖨️ " + lbl; sp.style.display = "inline-flex"; }
        const bb = document.getElementById("bedBadge");
        if(bb) bb.textContent = bx + "×" + by + " mm" + (pr.detected ? " ✓" : "");
      }
      applyLang(msg.lang || "en");
      const initD = I18N[state.lang] || I18N.en;
      state.top_sign_text = initD.def_top || "SPIN TO WIN!";
      state.foot_title = initD.def_foot || "PRIZE WHEEL";
      document.getElementById("topSignText").value = state.top_sign_text;
      document.getElementById("footTitle").value = state.foot_title;
      state.active_preset = "prizes";
      state.slices = getLocalizedPreset("prizes", state.lang);
      renderFonts("");
      renderColors();
      renderSliceList();
      draw2D();
      requestRebuild();
    } else if(msg.type === "preview_result"){
      state.meshes = msg.meshes || [];
      uploadWebGLMeshes(glMeshes.length === 0);
      const st = msg.stats || {};
      document.getElementById("stDims").textContent = (st.dims||[0,0,0]).join(" × ") + " mm";
      document.getElementById("stParts").textContent = (st.parts||0) + " parts · " + (st.tris||0).toLocaleString() + " tris · " + (st.ms||0) + " ms";
      document.getElementById("stWatertight").textContent = (st.open_edges||0) + " open edges";
      const m = msg.meta || {};
      const stSplitEl = document.getElementById("stSplit");
      if(m.is_split || m.stand_split){
        const tags = [];
        if(m.is_split) tags.push("4-Piece Wheel");
        if(m.stand_split) tags.push("Stand " + (m.stand_parts||2) + " pcs");
        stSplitEl.textContent = "🧩 Auto-Split: " + tags.join(" + ");
        stSplitEl.style.display = "inline-flex";
      } else {
        stSplitEl.style.display = "none";
      }
      if(m.bed_size && m.bed_size.length >= 2){
        const sp = document.getElementById("stPrinter");
        const bx = Math.round(m.bed_size[0]), by = Math.round(m.bed_size[1]);
        const pn = (state.bed_size_mm === 0 && m.printer_name) ? (m.printer_name + " · ") : "";
        if(sp){ sp.textContent = "🖨️ " + pn + bx + "×" + by + " mm"; sp.style.display = "inline-flex"; }
        const bb = document.getElementById("bedBadge");
        if(bb) bb.textContent = bx + "×" + by + " mm";
      }
      draw3D();
    } else if(msg.type === "export_result"){
      showToast(msg.ok ? ("✅ Saved: " + msg.filename + (msg.opened_in_orca ? " (loaded in OrcaSlicer)" : "")) : ("❌ " + (msg.error||"Export failed")));
    }
  }catch(e){ console.error(e); }
};
if(window.orca && typeof window.orca.onMessage === "function") window.orca.onMessage(window.onOrcaMessage);
window.__orca_on_message = window.onOrcaMessage;
window.addEventListener("message", e=>{ try{ window.onOrcaMessage(e.data); }catch(_){} });
if(window.chrome && window.chrome.webview) window.chrome.webview.addEventListener("message", e=>{ try{ window.onOrcaMessage(e.data); }catch(_){} });

// Event Wiring
document.addEventListener("DOMContentLoaded", ()=>{
  const ci = document.getElementById("centerIcon");
  ICONS.forEach(([k,em])=>{ const o=document.createElement("option"); o.value=k; o.textContent=em+" "+k; if(k==="star")o.selected=true; ci.appendChild(o); });
  ci.addEventListener("change", ()=>{ state.center_icon = ci.value; state.center_logo_b64 = ""; onChange(true); });

  document.getElementById("langSel").addEventListener("change", e=>{
    const prevLang = state.lang;
    const newLang = e.target.value;
    const prevD = I18N[prevLang] || I18N.en;
    const nextD = I18N[newLang] || I18N.en;
    applyLang(newLang);
    if(!state.top_sign_text || state.top_sign_text === prevD.def_top || state.top_sign_text === "SPIN TO WIN!"){
      state.top_sign_text = nextD.def_top || "SPIN TO WIN!";
      document.getElementById("topSignText").value = state.top_sign_text;
    }
    if(!state.foot_title || state.foot_title === prevD.def_foot || state.foot_title === "PRIZE WHEEL"){
      state.foot_title = nextD.def_foot || "PRIZE WHEEL";
      document.getElementById("footTitle").value = state.foot_title;
    }
    if(state.active_preset){
      const locSl = getLocalizedPreset(state.active_preset, newLang);
      if(locSl.length >= 2){
        state.slices = locSl;
        renderSliceList();
      }
    }
    sendMsg({type:"save_cfg", lang:newLang});
    onChange(true);
  });
  document.getElementById("chkMonoIcons").addEventListener("change", e=>{ state.monochrome_icons = e.target.checked; onChange(true); });
  document.getElementById("btnTheme").addEventListener("click", ()=>{
    state.theme = state.theme === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", state.theme);
    document.getElementById("btnTheme").textContent = state.theme === "dark" ? "☀️" : "🌙";
    draw2D(); draw3D();
  });
  document.getElementById("btnRebuild").addEventListener("click", requestRebuild);

  document.querySelectorAll("#presetBar .pill").forEach(btn=>{
    btn.addEventListener("click", ()=>{
      const k = btn.getAttribute("data-preset");
      const locSl = getLocalizedPreset(k, state.lang);
      if(locSl.length >= 2){
        state.active_preset = k;
        state.slices = locSl;
        renderSliceList(); onChange(true);
      }
    });
  });

  document.getElementById("btnAddSlice").addEventListener("click", ()=>{
    if(state.slices.length >= 24) return;
    state.slices.push({text:"PRIZE "+(state.slices.length+1), weight:1, icon:"star", image_b64:""});
    renderSliceList(); onChange(true);
  });
  document.getElementById("btnPasteToggle").addEventListener("click", ()=>{
    const b = document.getElementById("pasteBox");
    b.style.display = b.style.display === "none" ? "flex" : "none";
  });
  document.getElementById("btnApplyPaste").addEventListener("click", ()=>{
    const lines = document.getElementById("pasteArea").value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean).slice(0,24);
    if(lines.length >= 2){
      state.active_preset = ""; state.slices = lines.map(t=>({text:t, weight:1, icon:"none", image_b64:""}));
      renderSliceList(); onChange(true);
      document.getElementById("pasteBox").style.display = "none";
    }
  });

  document.getElementById("numColors").addEventListener("change", e=>{ state.num_colors = parseInt(e.target.value)||3; renderSliceList(); onChange(true); });
  document.getElementById("textOrient").addEventListener("change", e=>{ state.text_orientation = e.target.value; onChange(true); });
  document.querySelectorAll("#rimBar .pill").forEach(b=>b.addEventListener("click", ()=>{
    document.querySelectorAll("#rimBar .pill").forEach(x=>x.classList.remove("active"));
    b.classList.add("active"); state.rim_style = b.getAttribute("data-rim"); onChange(true);
  }));
  document.querySelectorAll("#standBar .pill").forEach(b=>b.addEventListener("click", ()=>{
    document.querySelectorAll("#standBar .pill").forEach(x=>x.classList.remove("active"));
    b.classList.add("active"); state.stand_style = b.getAttribute("data-stand");
    document.getElementById("footTitleWrap").style.display = state.stand_style === "foot" ? "block" : "none";
    onChange(true);
  }));
  document.getElementById("fontFilter").addEventListener("input", e=>renderFonts(e.target.value));
  document.getElementById("fontSelect").addEventListener("change", e=>{ state.font_path = e.target.value; onChange(true); });
  document.getElementById("ttfInput").addEventListener("change", e=>{
    const f = e.target.files[0]; if(!f) return;
    const r = new FileReader(); r.onload = ()=>{ state.custom_font_b64 = r.result; showToast("🔤 Font loaded: " + f.name); onChange(true); }; r.readAsDataURL(f);
  });
  document.getElementById("centerLogoInput").addEventListener("change", e=>{
    const f = e.target.files[0]; if(!f) return;
    const r = new FileReader(); r.onload = ()=>{ state.center_logo_b64 = r.result; showToast("🖼️ Center logo loaded: " + f.name); onChange(true); }; r.readAsDataURL(f);
  });
  document.getElementById("bedSel").addEventListener("change", e=>{ state.bed_size_mm = parseFloat(e.target.value) || 0; onChange(true); });
  document.getElementById("diaRange").addEventListener("input", e=>{ state.diameter_mm = parseFloat(e.target.value); document.getElementById("diaVal").textContent = state.diameter_mm + " mm"; onChange(false); });
  document.getElementById("clearRange").addEventListener("input", e=>{ state.shaft_clearance_mm = parseFloat(e.target.value); document.getElementById("clearVal").textContent = state.shaft_clearance_mm.toFixed(2) + " mm"; onChange(false); });
  document.getElementById("chkForceSplit").addEventListener("change", e=>{ state.force_split = e.target.checked; onChange(true); });
  document.getElementById("footTitle").addEventListener("input", e=>{ state.foot_title = e.target.value; onChange(false); });
  document.getElementById("chkTopSign").addEventListener("change", e=>{ state.enable_top_sign = e.target.checked; onChange(true); });
  document.getElementById("topSignText").addEventListener("input", e=>{ state.top_sign_text = e.target.value; onChange(false); });
  document.getElementById("chkBearing608").addEventListener("change", e=>{ state.bearing_608 = e.target.checked; onChange(true); });
  document.getElementById("btnSaveDir").addEventListener("click", ()=>{ sendMsg({type:"save_cfg", export_dir:document.getElementById("exportDir").value.trim()}); showToast("📁 Export folder saved!"); });

  document.getElementById("btnExport3mf").addEventListener("click", ()=>sendMsg({type:"export", format:"3mf", params:collectParams()}));
  document.getElementById("btnExportStl").addEventListener("click", ()=>sendMsg({type:"export", format:"stl", params:collectParams()}));

  document.getElementById("tab2d").addEventListener("click", ()=>{
    state.view = "2d";
    document.getElementById("tab2d").classList.add("active"); document.getElementById("tab3d").classList.remove("active");
    document.getElementById("cv2d").style.display = "block"; document.getElementById("cv3d").style.display = "none";
    document.getElementById("spinBar").style.display = "flex"; document.getElementById("cam3dBar").style.display = "none";
    draw2D();
  });
  document.getElementById("tab3d").addEventListener("click", ()=>{
    state.view = "3d";
    document.getElementById("tab3d").classList.add("active"); document.getElementById("tab2d").classList.remove("active");
    document.getElementById("cv2d").style.display = "none"; document.getElementById("cv3d").style.display = "block";
    document.getElementById("spinBar").style.display = "none"; document.getElementById("cam3dBar").style.display = "flex"; uploadWebGLMeshes(true);
    requestRebuild();
  });

  document.getElementById("btnSpin").addEventListener("click", ()=>{
    state.angVel = 0.28 + Math.random() * 0.24;
    state.spinning = true;
    document.getElementById("winnerTxt").textContent = "🎡 ...";
    requestAnimationFrame(tickSpin);
  });

  const cv3d = document.getElementById("cv3d");
  cv3d.addEventListener("contextmenu", e=>e.preventDefault());
  cv3d.addEventListener("mousedown", e=>{ dragging=true; dragBtn=e.button; lastX=e.clientX; lastY=e.clientY; });
  window.addEventListener("mouseup", ()=>{ dragging=false; });
  window.addEventListener("mousemove", e=>{
    if(!dragging) return;
    const dx = e.clientX - lastX, dy = e.clientY - lastY;
    lastX = e.clientX; lastY = e.clientY;
    if(dragBtn === 2 || e.shiftKey){
      const pan = cam.dist * 0.0018;
      cam.cx -= (dx * Math.cos(cam.yaw) - dy * Math.sin(cam.yaw)) * pan;
      cam.cy += (dx * Math.sin(cam.yaw) + dy * Math.cos(cam.yaw)) * pan;
    } else {
      cam.yaw -= dx * 0.008;
      cam.pitch = Math.max(-1.54, Math.min(1.54, cam.pitch + dy * 0.008));
    }
    draw3D();
  });
  cv3d.addEventListener("wheel", e=>{ e.preventDefault(); cam.dist = Math.max(80, Math.min(1800, cam.dist * (e.deltaY > 0 ? 1.10 : 0.90))); draw3D(); }, {passive:false});
  document.getElementById("btnCamIso").addEventListener("click", ()=>{ cam.yaw=-0.45; cam.pitch=0.88; uploadWebGLMeshes(true); draw3D(); });
  document.getElementById("btnCamTop").addEventListener("click", ()=>{ cam.yaw=0.0; cam.pitch=1.54; uploadWebGLMeshes(true); draw3D(); });
  document.getElementById("btnCamFront").addEventListener("click", ()=>{ cam.yaw=0.0; cam.pitch=0.22; uploadWebGLMeshes(true); draw3D(); });
  document.getElementById("btnCamBot").addEventListener("click", ()=>{ cam.yaw=0.0; cam.pitch=-1.52; uploadWebGLMeshes(true); draw3D(); });
  document.getElementById("btnCamFit").addEventListener("click", ()=>{ uploadWebGLMeshes(true); draw3D(); });
  window.addEventListener("resize", ()=>{ draw2D(); draw3D(); });

  sendMsg({type:"init"});
});
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# OrcaSlicer 2.5+ Native Plugin Controller & Capabilities
# ---------------------------------------------------------------------------
_PluginBase = getattr(orca, "base", object) if _HAS_ORCA else object


class PrizeWheelController:
    _dock: Any = None

    @classmethod
    def handle_message(cls, message: Any, post_fn: Any = None) -> Dict[str, Any]:
        try:
            msg = json.loads(message) if isinstance(message, str) else dict(message or {})
            mtype = str(msg.get("type", ""))
            if mtype == "init":
                cfg = _load_cfg()
                resp: Dict[str, Any] = {
                    "type": "init",
                    "lang": _detect_orca_lang(),
                    "fonts": _list_system_fonts(),
                    "colors": _get_project_filaments(),
                    "export_dir": cfg.get("export_dir", ""),
                    "presets": PRESET_LISTS,
                    "printer": _detect_active_printer_bed(),
                }
            elif mtype == "save_cfg":
                updates: Dict[str, Any] = {}
                if "lang" in msg:
                    updates["lang"] = str(msg["lang"])
                if "export_dir" in msg:
                    updates["export_dir"] = str(msg["export_dir"])
                _save_cfg(updates)
                resp = {"type": "cfg_saved", "ok": True}
            elif mtype == "preview":
                resp = _build_preview_payload(msg.get("params") or {})
                resp["type"] = "preview_result"
            elif mtype == "export":
                resp = _export_file(msg.get("params") or {}, fmt=str(msg.get("format", "3mf")))
                resp["type"] = "export_result"
            else:
                resp = {"ok": True}
        except Exception as exc:
            resp = {"type": "error", "ok": False, "error": str(exc)}
        if callable(post_fn):
            try:
                post_fn(resp)
            except Exception:
                pass
        return resp

    @classmethod
    def open_or_show_dock(cls) -> Any:
        if cls._dock is not None:
            try:
                cls._dock.show()
                return cls._dock
            except Exception:
                cls._dock = None
        ui = getattr(orca, "ui", None) if _HAS_ORCA else None
        if ui is None or not hasattr(ui, "create_dock_panel"):
            return None

        def _on_msg(raw: Any) -> None:
            post_fn = (
                (lambda m: cls._dock.post(json.dumps(m)))
                if cls._dock is not None and hasattr(cls._dock, "post")
                else None
            )
            cls.handle_message(raw, post_fn)

        def _on_close() -> None:
            cls._dock = None

        cls._dock = ui.create_dock_panel(
            html=UI_HTML,
            title=f"🎡 {PLUGIN_NAME} v{PLUGIN_VERSION}",
            width=1120,
            height=740,
            on_message=_on_msg,
            on_close=_on_close,
            dock="right",
        )
        return cls._dock

    @classmethod
    def close_dock(cls) -> None:
        if cls._dock is not None:
            try:
                cls._dock.close()
            except Exception:
                pass
            cls._dock = None


class PrizeWheelPageCapability(_PagesBase):
    def get_name(self) -> str:
        return f"🎡 {PLUGIN_NAME}"

    def get_title(self) -> str:
        return PLUGIN_NAME

    def get_ui(self) -> str:
        return UI_HTML

    def get_html(self) -> str:
        return UI_HTML

    def on_message(self, message: Any) -> str:
        post_fn = (
            (lambda m: self.post_message(json.dumps(m)))
            if hasattr(self, "post_message")
            else None
        )
        resp = PrizeWheelController.handle_message(message, post_fn)
        return json.dumps(resp)


class PrizeWheelScriptCapability(_ScriptBase):
    def get_name(self) -> str:
        return f"🎡 {PLUGIN_NAME}"

    def on_unload(self) -> None:
        PrizeWheelController.close_dock()

    def execute(self) -> Any:
        if not _HAS_ORCA:
            _run_self_test()
            return None
        PrizeWheelController.open_or_show_dock()
        return orca.ExecutionResult.success(f"{PLUGIN_NAME} v{PLUGIN_VERSION} ready.")


if _HAS_ORCA and hasattr(orca, "plugin"):
    @orca.plugin
    class PrizeWheelStudioPlugin(_PluginBase):
        def register_capabilities(self) -> None:
            orca.register_capability(PrizeWheelScriptCapability)
            orca.register_capability(PrizeWheelPageCapability)


# ---------------------------------------------------------------------------
# Self-Test Suite (Watertight 0-Open-Edges Verification across All Modes)
# ---------------------------------------------------------------------------
def _run_self_test() -> None:
    cases = [
        ("210mm Foot + Carnival on 250x250 Kobra 4", {"diameter_mm": 210, "bed_size_mm": 250, "stand_style": "foot", "rim_style": "carnival", "enable_top_sign": True, "text_orientation": "radial", "slices": PRESET_LISTS["prizes"]}),
        ("180mm 608 Bearing + Open Frame on 180x180 Mini", {"diameter_mm": 180, "bed_size_mm": 180, "stand_style": "open", "rim_style": "frame", "bearing_608": True, "text_orientation": "tangential", "slices": PRESET_LISTS["discounts"]}),
        ("200mm Wall Mount + Smooth on 250x250", {"diameter_mm": 200, "bed_size_mm": 250, "stand_style": "wall", "rim_style": "smooth", "enable_top_sign": False, "slices": PRESET_LISTS["numbers"]}),
        ("Giant 360mm Auto-Split on 250x250", {"diameter_mm": 360, "bed_size_mm": 250, "stand_style": "foot", "rim_style": "carnival", "enable_top_sign": True, "slices": PRESET_LISTS["classroom"]}),
    ]
    for label, p in cases:
        parts_chk, meta_chk = _build_wheel_parts(p)
        bed_max = float(p.get("bed_size_mm") or 250.0) - 4.0
        by_grp: Dict[str, List[Any]] = {}
        for pt in parts_chk:
            by_grp.setdefault(pt["group"], []).append(pt["vf"])
        max_obj_dim = 0.0
        for gid, vfs in by_grp.items():
            mnx = min(MeshKit.bbox(vf)[0] for vf in vfs)
            mny = min(MeshKit.bbox(vf)[1] for vf in vfs)
            mxx = max(MeshKit.bbox(vf)[3] for vf in vfs)
            mxy = max(MeshKit.bbox(vf)[4] for vf in vfs)
            ow, oh = mxx - mnx, mxy - mny
            max_obj_dim = max(max_obj_dim, ow, oh)
            assert ow <= bed_max and oh <= bed_max, f"Object {gid} ({ow:.1f}x{oh:.1f} mm) exceeds bed {bed_max} mm in {label}!"
        res = _build_preview_payload(p)
        st = res["stats"]
        assert st["parts"] > 0 and st["tris"] > 0, f"Empty mesh in {label}"
        assert st["open_edges"] == 0, f"Open edges ({st['open_edges']}) in {label}"
        print(f"  [PASS] {label}: {st['parts']} meshes | {len(by_grp)} objs (max {max_obj_dim:.1f} mm <= {bed_max:.0f} mm) | {st['tris']:,} tris | {st['open_edges']} open edges | {st['ms']} ms")
    # Test 3MF & STL export bytes
    parts, _ = _build_wheel_parts(cases[0][1])
    packed = _pack_groups_maxrects(parts)
    b3mf = _export_3mf_bytes(packed, DEFAULT_COLORS)
    bstl = _export_stl_bytes(packed)
    assert len(b3mf) > 1000 and len(bstl) > 1000
    with zipfile.ZipFile(io.BytesIO(b3mf), "r") as zf:
        names = zf.namelist()
        assert "3D/3dmodel.model" in names and "Metadata/model_settings.config" in names
        assert "Metadata/project_settings.config" not in names, "Must NOT include project_settings.config!"
    print(f"  [PASS] Printer-preserving .3MF ({len(b3mf):,} B) & .STL ({len(bstl):,} B) verified.")
    print(f"Self-test PASSED for {PLUGIN_NAME} v{PLUGIN_VERSION}.")


if __name__ == "__main__":
    _run_self_test()