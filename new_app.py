
import hashlib
import hmac
import io
import os
import re
from datetime import datetime

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

# ───────────────────────────── page + style ─────────────────────────────
st.set_page_config(page_title="Glass Price Calculator", page_icon="🪟", layout="wide",
                   initial_sidebar_state="expanded" if st.session_state.get("authed") else "collapsed")

PALETTE = ["#6366F1", "#06B6D4", "#F59E0B", "#10B981", "#EF4444", "#8B5CF6", "#EC4899"]

st.markdown(
    """
<style>
.block-container {padding-top: 1.4rem; max-width: 1400px;}
.hero {background: linear-gradient(120deg,#4338CA 0%,#6366F1 45%,#06B6D4 100%);
       padding: 26px 32px; border-radius: 18px; color: #fff; margin-bottom: 18px;
       box-shadow: 0 10px 30px rgba(67,56,202,.25);}
.hero h1 {margin:0; font-size: 2rem; font-weight: 800; color:#fff;}
.hero p {margin:6px 0 0 0; opacity:.92; font-size: 1rem;}
.card {background: var(--secondary-background-color); border-radius: 16px; padding: 16px 18px;
       border: 1px solid rgba(128,128,128,.18); height: 100%;}
.card .lbl {font-size:.78rem; text-transform: uppercase; letter-spacing:.06em; opacity:.65;}
.card .val {font-size:1.65rem; font-weight:800; margin-top:2px;}
.card.grand {background: linear-gradient(120deg,#10B981,#059669); color:#fff; border:none;}
.card.grand .lbl {opacity:.9;}
.chip {display:inline-block; padding:2px 10px; border-radius:20px; background:#EEF2FF; color:#4338CA;
       font-size:.8rem; margin:2px 4px 2px 0; font-weight:600;}
</style>
""",
    unsafe_allow_html=True,
)

st.markdown(
    """
<div class="hero">
  <h1>🪟 Glass Price Calculator</h1>
  <p>Upload your glass schedule → glass thickness is pulled from each Description (PVB, airgap, argon ignored)
  → price = thickness × qty × area × rate → edit, chart, and export to Excel / PDF.</p>
</div>
""",
    unsafe_allow_html=True,
)

# ───────────────────────────── defaults ─────────────────────────────
DEFAULT_GLASS = [
    "clear", "toughened", "toughned", "tempered", "tg", "ctg",
    "float", "glass", "reflective", "tinted", "frosted", "low-e", "laminated",
]
DEFAULT_NON_GLASS = [
    "pvb", "sgp", "eva", "lpg", "hs", "heat strengthened", "annealed", "clear annealed r/g",
    "non toughened", "non-toughened", "non- toughened", "non toughned", "ntg", "cntg", "chs", "mesh", "interlayer", "film", "airgap", "air gap", "air", "agp", "gap",
    "argon", "arg", "gas", "fill", "filling", "krypton", "spacer",
]
DELIMS = {"Comma ( , )": ",", "Semicolon ( ; )": ";", "Pipe ( | )": "|", "New line": "\n", "Slash ( / )": "/"}

NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")


# ───────────────────────────── core logic ─────────────────────────────
def parse_list(text: str, delim: str):
    items = [t.strip().lower() for t in text.split(delim)]
    return [t for t in items if t]


def build_nonglass_regex(words):
    """Keyword must START a word (so 'large' never matches 'arg'), but may be a prefix
    (so 'arg' matches 'argon', 'fill' matches 'filling')."""
    if not words:
        return None
    parts = [re.escape(w).replace(r"\ ", r"\s*") for w in sorted(set(words), key=len, reverse=True)]
    return re.compile(r"(?:(?<![a-z])|(?<=mm))(?:" + "|".join(parts) + ")")


def fmt_num(x):
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


def judge_part(p, glass_kw, nonglass_re, tmin, tmax):
    """Decide whether one layer of the description is glass.  -> (used, thickness, reason)"""
    low = p.strip().lower()
    if nonglass_re is not None:
        m = nonglass_re.search(low)
        if m:
            return False, None, f"Ignore list: {m.group(0)}"  # PVB / airgap / argon / agp ...
    m = NUM_RE.search(low)
    if not m:
        return False, None, "No thickness number"
    val = float(m.group(1))
    has_kw = any(k in low for k in glass_kw)
    has_mm = re.search(r"\d\s*mm", low) is not None
    bare = re.fullmatch(r"\W*\d+(?:\.\d+)?\s*m*\W*", low) is not None  # e.g. "8mm", "5"
    if not (has_kw or has_mm or bare):
        return False, None, "Not recognised as glass"
    if not (tmin <= val <= tmax):
        return False, None, f"Thickness {val:g} mm outside {tmin:g}-{tmax:g} mm"
    return True, val, "Glass"


def analyze_detail(desc, glass_kw, nonglass_re, seps, tmin, tmax):
    """Every layer of the description with its verdict (used / discarded + reason).
    'unknown' = not used, not on the ignore list and no glass keyword in the text."""
    parts = re.split("|".join(re.escape(s) for s in seps), desc) if seps else [desc]
    out = []
    for p in parts:
        if not p.strip():
            continue
        used, val, reason = judge_part(p, glass_kw, nonglass_re, tmin, tmax)
        low = p.strip().lower()
        unknown = (not used) and (not reason.startswith("Ignore list")) and not any(k in low for k in glass_kw)
        out.append({"text": re.sub(r"\s+", " ", p).strip(), "used": used, "thickness": val, "reason": reason,
                    "unknown": unknown})
    return out


def analyze(desc, glass_kw, nonglass_re, seps, tmin, tmax):
    """Return list of glass-layer thicknesses (mm) found in the description."""
    return [t["thickness"] for t in analyze_detail(desc, glass_kw, nonglass_re, seps, tmin, tmax) if t["used"]]


def colored_description(desc, glass_kw, nonglass_re, seps, tmin, tmax):
    """HTML of the description: used layers green, discarded layers red."""
    import html as _html
    if seps:
        pieces = re.split("(" + "|".join(re.escape(x) for x in seps) + ")", desc)
    else:
        pieces = [desc]
    out = []
    for i, p in enumerate(pieces):
        if (seps and i % 2 == 1) or not p.strip():
            out.append(_html.escape(p))
            continue
        used = judge_part(p, glass_kw, nonglass_re, tmin, tmax)[0]
        out.append(f'<span class="{"gu" if used else "gx"}">{_html.escape(p)}</span>')
    return "".join(out)


def _term_key(t):
    return re.sub(r"\s+", " ", t.lower()).strip(" -.,")


def _fmt_pos(pl):
    pl = [str(x) for x in pl]
    return ", ".join(pl[:15]) + (f" +{len(pl) - 15} more" if len(pl) > 15 else "")


def build_terms(res):
    """Unique fetched (used) and discarded glass terms across all rows."""
    used, disc = {}, {}
    for pos, terms in zip(res["Pos"], res["_terms"]):
        for t in terms:
            store = used if t["used"] else disc
            e = store.setdefault(_term_key(t["text"]), {"term": t["text"], "detail": t["thickness"] if t["used"] else t["reason"],
                                                         "times": 0, "pos": []})
            e["times"] += 1
            if pos not in e["pos"]:
                e["pos"].append(pos)

    def to_df(store, c1, c2, c3):
        rows = sorted(store.values(), key=lambda e: (-e["times"], e["term"].lower()))
        return pd.DataFrame({c1: [e["term"] for e in rows], c2: [e["detail"] for e in rows],
                             c3: [e["times"] for e in rows], "Rows (Pos)": [_fmt_pos(e["pos"]) for e in rows]})

    return (to_df(used, "Fetched glass term (used)", "Thickness (mm)", "Times used"),
            to_df(disc, "Discarded term (ignored)", "Reason", "Times discarded"))


def build_unknown_terms(res):
    """Layers that are neither in the ignore list nor recognised by the glass keyword list."""
    store = {}
    for pos, terms in zip(res["Pos"], res["_terms"]):
        for t in terms:
            if not t.get("unknown"):
                continue
            e = store.setdefault(_term_key(t["text"]), {"term": t["text"], "reason": t["reason"], "times": 0, "pos": []})
            e["times"] += 1
            if pos not in e["pos"]:
                e["pos"].append(pos)
    rows = sorted(store.values(), key=lambda e: (-e["times"], e["term"].lower()))
    return pd.DataFrame({"Not detected term": [e["term"] for e in rows], "Reason": [e["reason"] for e in rows],
                         "Times found": [e["times"] for e in rows], "Rows (Pos)": [_fmt_pos(e["pos"]) for e in rows]})


def classify(desc):
    low = re.sub(r"non[\s\-]*(?:toughened|toughned)|c?ntg", " ", desc.lower())  # "non toughened / NTG" is not toughened
    if re.search(r"(?<![a-z])hs(?![a-z])|heat[\s-]*strength", low):
        gtype = "Heat Strengthened (HS)"
    elif re.search(r"toughen|toughn|temper|tg(?![a-z])", low):
        gtype = "Toughened (TG)"
    else:
        gtype = "Clear / Annealed"
    lam = re.search(r"pvb|sgp|laminat", low) is not None
    igu = re.search(r"(?<![a-z])(air\s*gap|argon|arg|agp|gap)", low) is not None
    if lam and igu:
        cons = "Laminated DGU"
    elif lam:
        cons = "Laminated"
    elif igu:
        cons = "DGU (Double glazed)"
    else:
        cons = "Single glass"
    return gtype, cons


def to_num(v):
    if v is None:
        return np.nan
    if isinstance(v, (int, float, np.number)):
        return float(v)
    s = str(v).strip().replace(" ", "")
    if not s or s.lower() == "nan":
        return np.nan
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", s):
        s = s.replace(",", "")
    else:
        s = s.replace(",", ".")
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group()) if m else np.nan


def compute(df, glass_kw, nonglass_re, seps, tmin, tmax, rate):
    rows = []
    for i, r in df.reset_index(drop=True).iterrows():
        desc = "" if pd.isna(r.get("Description")) else str(r["Description"]).strip()
        if not desc or desc.lower() == "nan":
            continue
        terms = analyze_detail(desc, glass_kw, nonglass_re, seps, tmin, tmax)
        layers = [t["thickness"] for t in terms if t["used"]]
        auto_t = float(sum(layers))
        ov = r.get("Override thickness (mm)")
        thick = float(ov) if pd.notna(ov) else auto_t
        qty = to_num(r.get("Quantity"))
        w = to_num(r.get("Width (mm)"))
        h = to_num(r.get("Height (mm)"))
        qty = 0.0 if np.isnan(qty) else qty
        area_each = 0.0 if (np.isnan(w) or np.isnan(h)) else w * h / 1_000_000
        total_area = area_each * qty
        gtype, cons = classify(desc)
        rows.append(
            {
                "Row": len(rows) + 1,
                "Pos": "" if pd.isna(r.get("Pos")) else str(r["Pos"]),
                "Description": desc,
                "Glass Layers (mm)": " + ".join(fmt_num(x) for x in layers) if layers else "—",
                "Glass Thickness (mm)": thick,
                "Overridden": pd.notna(ov),
                "Glass Type": gtype,
                "Construction": cons,
                "Qty": qty,
                "Width (mm)": 0.0 if np.isnan(w) else w,
                "Height (mm)": 0.0 if np.isnan(h) else h,
                "Area (m²)": area_each,
                "Total Area (m²)": total_area,
                "Rate": rate,
                "Price": thick * qty * area_each * rate,
                "_layers": layers,
                "_terms": terms,
            }
        )
    return pd.DataFrame(rows)


# ───────────────────────────── file reading ─────────────────────────────
def find_header_row(raw):
    for i in range(min(len(raw), 50)):
        vals = [str(x).strip().lower() for x in raw.iloc[i].tolist() if pd.notna(x)]
        if any("desc" in v for v in vals) and any(re.search(r"qty|quant", v) for v in vals):
            return i
    return 0


@st.cache_data(show_spinner=False)
def sheet_names(b: bytes):
    return pd.ExcelFile(io.BytesIO(b)).sheet_names


@st.cache_data(show_spinner=False)
def read_table(b: bytes, filename: str, sheet):
    if filename.lower().endswith(".csv"):
        raw = pd.read_csv(io.BytesIO(b), header=None, dtype=object)
    else:
        raw = pd.read_excel(io.BytesIO(b), sheet_name=sheet, header=None, dtype=object)
    h = find_header_row(raw)
    cols, seen = [], {}
    for j, c in enumerate(raw.iloc[h].tolist()):
        name = str(c).strip() if pd.notna(c) else f"Column {j + 1}"
        seen[name] = seen.get(name, 0) + 1
        cols.append(name if seen[name] == 1 else f"{name}_{seen[name]}")
    df = raw.iloc[h + 1:].reset_index(drop=True)
    df.columns = cols
    return df.dropna(how="all")


def guess(cols, pats):
    for p in pats:
        for c in cols:
            if re.search(p, c.lower()):
                return c
    return None


def _clean(v):
    return "" if pd.isna(v) else re.sub(r"\.0$", "", str(v).strip())


def build_base(df, m, sort_pos=True):
    n = len(df)
    pos = df[m["pos"]].map(_clean) if m["pos"] else pd.Series([str(i + 1) for i in range(n)], index=df.index)
    base = pd.DataFrame(
        {
            "Pos": pos.values,
            "Description": df[m["desc"]].map(lambda v: "" if pd.isna(v) else str(v).strip()).values,
            "Quantity": df[m["qty"]].map(to_num).values,
            "Width (mm)": df[m["w"]].map(to_num).values,
            "Height (mm)": df[m["h"]].map(to_num).values,
        }
    )
    base = base[base["Description"] != ""]
    base = base[~base["Description"].str.lower().str.match(r"^\s*(grand\s*)?(sub\s*)?total")]
    if sort_pos:
        key = pd.to_numeric(base["Pos"], errors="coerce")
        base = base.assign(_k=key).sort_values("_k", kind="stable", na_position="last").drop(columns="_k")
    missing_qty = int(base["Quantity"].isna().sum())
    base["Quantity"] = base["Quantity"].fillna(1)
    base["Override thickness (mm)"] = np.nan
    return base.reset_index(drop=True), missing_qty


@st.cache_data(show_spinner=False)
def read_meta(b: bytes, filename: str, sheet):
    """Company / order no. / date printed above the table."""
    meta = {}
    if filename.lower().endswith(".csv"):
        return meta
    raw = pd.read_excel(io.BytesIO(b), sheet_name=sheet, header=None, dtype=object)
    h = find_header_row(raw)
    texts = [str(v).strip() for v in raw.iloc[:h].values.ravel() if pd.notna(v) and str(v).strip()]
    for t in texts:
        if "company" not in meta and re.search(r"\b(pvt|ltd|limited|inc|gmbh|llp)\b", t, re.I):
            meta["company"] = t
        mo = re.search(r"order[\s\-]*(?:nr|no|number)\.?\s*[:\-]?\s*([\w/\-]+)", t, re.I)
        if mo and "order" not in meta:
            meta["order"] = mo.group(1)
        md = re.fullmatch(r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}", t)
        if md and "date" not in meta:
            meta["date"] = t
    return meta


DEMO_DESC = [
    "5 mm Clear Toughened",
    "8mm + 1.52 PVB + 8 mm Clear - Toughened bothsides",
    "8mm Clear HS+0.76 PVB+8mm Clear HS R/G",
    "10 mm + 2.28 PVB + 10 mm Clear - Toughened bothsides",
    "5mm Clear Toughened R/G+10mm Airgap+ 5mm Clear Toughened R/G",
    "5mm Clear + 12mm Argon gas + 5mm Clear Toughened bothsides",
    "6mm Clear TG R/G+ 12mm Airgap + 6mm Clear TG R/G",
    "8mm Clear HS R/G + 12mm airgap+argon+ 8mm Clear HS R/G",
    "LPG 16 Clear",
    "5mm +1.52 PVB+5 +10mm Airgap+ 5mm All Toughened Glass",
    "6mm + 1.52 PVB + 6 mm +12mm Argon Filling+6mm All Toughened",
    "8mmTG+2.28 PVB+8mmTG+12Arg+8mmClearTG",
    "LPG 14 +12 airgap+6 Clear Toughned",
    "LPG 20+12mm Airgap+Argon+8mmm CTG",
    "12 mm Clear Toughened",
    # ignore-list terms not covered above
    "6mm + 1.52 SGP + 6mm Clear Toughened",
    "6mm Clear TG + 1.14 EVA + 6mm Clear TG",
    "5mm Clear TG + 16mm Krypton Fill + 5mm Clear TG",
    "6mm Clear TG + Mesh + 6mm Clear TG",
    "8mm Clear Annealed + 8mm Non Toughened",
    "8mm CHS + 8mm NTG + 8mm Clear TG",
    # thickness problems (discarded, but glass-like)
    "100mm Clear Toughened",
    "Clear Toughened + 8mm Clear Toughened",
    # not-detected terms (in neither list)
    "6mm Clear TG + Ceramic Frit + 6mm Clear TG",
    "8mm Clear TG + Silver Coating 3 + 8mm Clear TG",
    "10mm Clear Toughened + Digital Print",
    "6mm Clear TG + Sandblasted Design + 6mm Clear TG",
    "5mm Clear Toughened + Acid Etched + 5mm Clear Toughened",
    "6mm Clear TG + Decorative Pattern 4 + 6mm Clear TG",
]


def demo_base():
    n = len(DEMO_DESC)
    return pd.DataFrame(
        {
            "Pos": [str(i + 1) for i in range(n)],
            "Description": DEMO_DESC,
            "Quantity": [1.0] * n,
            "Width (mm)": [1000.0] * n,
            "Height (mm)": [1000.0] * n,
            "Override thickness (mm)": [np.nan] * n,
        }
    )


# ───────────────────────────── exports ─────────────────────────────
def build_excel(res, rate, currency, summaries, meta=None):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    meta = meta or {}
    wb = Workbook()
    ws = wb.active
    ws.title = "Glass Pricing"
    head_fill = PatternFill("solid", fgColor="4338CA")
    zebra = PatternFill("solid", fgColor="EEF2FF")
    thin = Side(style="thin", color="C7D2FE")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    title = "Glass Price Schedule" + (f" – Order {meta['order']}" if meta.get("order") else "")
    ws["A1"] = title
    ws["A1"].font = Font(size=16, bold=True, color="4338CA")
    sub = "  |  ".join(x for x in [meta.get("company"), meta.get("date")] if x)
    ws["A2"] = sub or f"Generated {datetime.now():%d %b %Y}"
    ws["A2"].font = Font(bold=True, color="334155")
    ws["A3"] = f"Price = Glass thickness × Quantity × Area (m²) × Rate   |   Rate = {rate:g} per mm per m²   |   PVB / airgap / argon excluded"
    ws["A3"].font = Font(italic=True, color="64748B")

    headers = ["Pos.", "Description", "Quantity", "Width (mm)", "Height (mm)", "Area m²", "Glass Layers (mm)",
               "Glass Thickness (mm)", "Glass Type", "Construction", "Rate", f"Price ({currency})"]
    hr = 5
    for c, h in enumerate(headers, 1):
        cell = ws.cell(row=hr, column=c, value=h)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    ws.row_dimensions[hr].height = 32

    r0 = hr + 1
    for i, row in enumerate(res.itertuples(index=False), start=r0):
        pos = int(row.Pos) if str(row.Pos).isdigit() else row.Pos
        vals = [pos, row.Description, row.Qty, row[9], row[10], f"=D{i}*E{i}/1000000", row[3], row[4], row[6], row[7],
                row.Rate, f"=H{i}*C{i}*F{i}*K{i}"]
        for c, v in enumerate(vals, 1):
            cell = ws.cell(row=i, column=c, value=v)
            cell.border = border
            if (i - r0) % 2 == 1:
                cell.fill = zebra
            if c == 2:
                cell.alignment = Alignment(wrap_text=True, vertical="center")
            elif c != 12:
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.cell(row=i, column=6).number_format = "0.00"
        ws.cell(row=i, column=11).number_format = "0.00"
        ws.cell(row=i, column=12).number_format = "#,##0.00"

    last = r0 + len(res) - 1
    tr = last + 1
    ws.cell(row=tr, column=2, value="Total / GRAND TOTAL")
    ws.cell(row=tr, column=3, value=f"=SUM(C{r0}:C{last})")
    ws.cell(row=tr, column=6, value=f"=SUMPRODUCT(C{r0}:C{last},F{r0}:F{last})")
    ws.cell(row=tr, column=12, value=f"=SUM(L{r0}:L{last})")
    ws.cell(row=tr, column=6).number_format = "0.00"
    ws.cell(row=tr, column=12).number_format = f'"{currency}" #,##0.00'
    for c in range(1, 13):
        cell = ws.cell(row=tr, column=c)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="059669")
        cell.border = border
        cell.alignment = Alignment(horizontal="center" if c not in (2, 12) else "left" if c == 2 else "right")
    ws.cell(row=tr + 1, column=2, value="Total area on the total row = Σ (Quantity × Area).").font = Font(italic=True, color="64748B")

    for col, w in zip("ABCDEFGHIJKL", [7, 58, 10, 11, 11, 10, 18, 14, 22, 20, 8, 16]):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = ws.cell(row=r0, column=1)
    ws.auto_filter.ref = f"A{hr}:L{last}"

    ws2 = wb.create_sheet("Summary")
    ws2["A1"] = "Summary Report" + (f" – Order {meta['order']}" if meta.get("order") else "")
    ws2["A1"].font = Font(size=16, bold=True, color="4338CA")
    r = 3
    for ttl, df in summaries.items():
        ws2.cell(row=r, column=1, value=ttl).font = Font(bold=True, size=12, color="4338CA")
        r += 1
        for c, col in enumerate(df.columns, 1):
            cell = ws2.cell(row=r, column=c, value=col)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = head_fill
        for row in df.itertuples(index=False):
            r += 1
            for c, v in enumerate(row, 1):
                if isinstance(v, (np.floating, float)):
                    v = round(float(v), 3)
                elif isinstance(v, np.integer):
                    v = int(v)
                ws2.cell(row=r, column=c, value=v)
        r += 3
    for c in range(1, 8):
        ws2.column_dimensions[get_column_letter(c)].width = 24

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def build_pdf(res, rate, currency, kpis, summaries, meta=None):
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    meta = meta or {}
    cur = "Rs." if currency.strip() in ("₹", "") else currency
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=28, rightMargin=28, topMargin=28, bottomMargin=28,
                            title="Glass Price Schedule")
    ss = getSampleStyleSheet()
    indigo, green, soft, grid = colors.HexColor("#4338CA"), colors.HexColor("#059669"), colors.HexColor("#EEF2FF"), colors.HexColor("#C7D2FE")

    def S(name, **kw):  # wordWrap="CJK" lets even long unbroken text break inside its cell
        opts = dict(wordWrap="CJK", fontSize=7.6, leading=9.4)
        opts.update(kw)
        return ParagraphStyle(name, parent=ss["Normal"], **opts)

    c_l, c_c, c_r = S("cl"), S("cc", alignment=1), S("cr", alignment=2)
    hd = S("hd", alignment=1, textColor=colors.white, fontName="Helvetica-Bold")
    t_l = S("tl", textColor=colors.white, fontName="Helvetica-Bold", fontSize=8.6, leading=10.6)
    t_c = S("tc", alignment=1, textColor=colors.white, fontName="Helvetica-Bold", fontSize=8.6, leading=10.6)
    t_r = S("tr", alignment=2, textColor=colors.white, fontName="Helvetica-Bold", fontSize=8.6, leading=10.6)
    k_v = S("kv", alignment=1, fontName="Helvetica-Bold", fontSize=12, leading=14)
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=indigo, alignment=0, fontSize=20)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=indigo, fontSize=12)

    def P(t, style):
        return Paragraph(escape(str(t)).replace("²", "<super>2</super>"), style)

    ttl = "Glass Price Schedule" + (f" - Order {meta['order']}" if meta.get("order") else "")
    who = " &nbsp;|&nbsp; ".join(escape(x) for x in [meta.get("company"), meta.get("date")] if x)
    el = [Paragraph(escape(ttl), h1),
          Paragraph((who + "<br/>") if who else "", ss["Normal"]),
          Paragraph(f"Generated {datetime.now():%d %b %Y %H:%M} &nbsp;|&nbsp; Price = Glass thickness × Qty × Area × {rate:g} per mm/m²", ss["Normal"]),
          Spacer(1, 10)]

    kw = doc.width / len(kpis)
    k = Table([[P(a, hd) for a, _ in kpis], [P(b_, k_v) for _, b_ in kpis]], colWidths=[kw] * len(kpis), hAlign="LEFT")
    k.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), indigo), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                           ("BOX", (0, 0), (-1, -1), .6, indigo), ("INNERGRID", (0, 0), (-1, -1), .3, grid),
                           ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    el += [k, Spacer(1, 12)]

    hdr = ["#", "Pos", "Description", "Layers (mm)", "Thick. (mm)", "Qty", "W (mm)", "H (mm)", "Tot. area m²", f"Price ({cur})"]
    data = [[P(h, hd) for h in hdr]]
    for r in res.itertuples(index=False):
        data.append([P(r.Row, c_c), P(r.Pos, c_c), P(r.Description, c_l), P(r[3], c_c), P(fmt_num(r[4]), c_c),
                     P(fmt_num(r.Qty), c_c), P(fmt_num(r[9]), c_c), P(fmt_num(r[10]), c_c), P(f"{r[12]:.3f}", c_c),
                     P(f"{r.Price:,.2f}", c_r)])
    data.append(["", "", P("GRAND TOTAL", t_l), "", P(fmt_num(res["Glass Thickness (mm)"].sum()), t_c),
                 P(fmt_num(res["Qty"].sum()), t_c), "", "", P(f"{res['Total Area (m²)'].sum():.3f}", t_c),
                 P(f"{res['Price'].sum():,.2f}", t_r)])
    t = Table(data, colWidths=[24, 34, 340, 84, 44, 34, 44, 44, 54, 80], repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), indigo),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, soft]),
        ("GRID", (0, 0), (-1, -1), .3, grid),
        ("BACKGROUND", (0, -1), (-1, -1), green),
    ]))
    el += [t, Spacer(1, 14)]

    for title, df in summaries.items():
        n = len(df.columns)
        first = 170
        other = min(95, (doc.width - first) / max(n - 1, 1))
        d = [[P(c, hd) for c in df.columns]]
        for row in df.itertuples(index=False):
            d.append([P((f"{v:,.2f}" if isinstance(v, (float, np.floating)) else v), c_l if j == 0 else c_c)
                      for j, v in enumerate(row)])
        st_ = Table(d, colWidths=[first] + [other] * (n - 1), hAlign="LEFT", repeatRows=1)
        st_.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), indigo), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                 ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                                 ("GRID", (0, 0), (-1, -1), .3, grid),
                                 ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, soft])]))
        el += [KeepTogether([Paragraph(escape(title), h2), st_]), Spacer(1, 8)]
    if el and isinstance(el[-1], Spacer):
        el.pop()  # a trailing spacer can spill onto an empty last page
    doc.build(el)
    return buf.getvalue()


# ───────────────────────────── sidebar (login-protected) ─────────────────────────────
def _secret(name):
    """Read from Streamlit secrets (.streamlit/secrets.toml) or an environment variable."""
    try:
        v = st.secrets[name]
    except Exception:
        v = os.environ.get(name)
    return None if v is None else str(v)


def _login_ok(email, password):
    e0, p0 = _secret("APP_EMAIL"), _secret("APP_PASSWORD")
    if not e0 or not p0:
        return None  # not configured
    a = hmac.compare_digest(email.strip().lower().encode(), e0.strip().lower().encode())
    b = hmac.compare_digest(password.encode(), p0.encode())
    return a and b


authed = bool(st.session_state.get("authed", False))

# defaults used while logged out
rate, currency = 70.0, "₹"
delim, sort_pos = ",", True
glass_kw, non_list = list(DEFAULT_GLASS), list(DEFAULT_NON_GLASS)
seps_txt, tmin, tmax = "+", 2.0, 70.0

with st.sidebar:
    if not authed:
        st.header("🔐 Login")
        st.caption("Log in to open the settings (rate, glass names, ignore list).")
        with st.form("login_form"):
            em = st.text_input("Email")
            pw = st.text_input("Password", type="password")
            go_login = st.form_submit_button("Log in", type="primary")
        if go_login:
            ok = _login_ok(em, pw)
            if ok is None:
                st.error("Login is not configured. Set APP_EMAIL and APP_PASSWORD in Streamlit secrets or environment.")
            elif ok:
                st.session_state["authed"] = True
                st.rerun()
            else:
                st.error("Wrong email or password.")
    else:
        st.header("⚙️ Settings")
        rate = st.number_input("Rate (per mm per m²)", min_value=0.0, value=70.0, step=1.0)
        currency = st.text_input("Currency symbol", value="₹", max_chars=4)

        st.subheader("🔧 Glass names")
        dlabel = st.selectbox("Delimiter for the lists below", list(DELIMS.keys()), index=0)
        delim = DELIMS[dlabel]
        glass_txt = st.text_area(
            "Glass keywords (recognised as glass)",
            value=delim.join(DEFAULT_GLASS),
            height=130,
            help="Add more glass names here, separated by the chosen delimiter. e.g. frosted, bronze, ceramic frit",
        )
        extra = st.text_input("➕ Quick-add glass names", placeholder=f"e.g. bronze{delim if delim.strip() else ','} reflective blue")
        non_txt = st.text_area(
            "Ignore keywords (NOT glass)",
            value=delim.join(DEFAULT_NON_GLASS),
            height=110,
            help="Layers containing these words (PVB, airgap, argon, AGP, LPG, HS, Annealed, Non-toughened, NTG, CNTG, CHS, Mesh …) are skipped.",
        )
        seps_txt = st.text_input("Layer separator(s)", value="+", help="Characters that split the Description into layers. Use the same delimiter to add several.")
        sort_pos = st.checkbox("Sort rows by Pos number", value=True, help="Your sheet lists 1, 10, 11 … 2, 20 – this puts them in 1, 2, 3 … order")
        c1, c2 = st.columns(2)
        tmin = c1.number_input("Min glass mm", value=2.0, step=0.5)
        tmax = c2.number_input("Max glass mm", value=70.0, step=1.0)
        glass_kw = parse_list(glass_txt, delim) + (parse_list(extra, delim if delim.strip() else ",") if extra else [])
        non_list = parse_list(non_txt, delim)
        st.divider()
        st.caption("After changing settings press **▶ Run / Apply changes** on the main page.")
        if st.button("Log out"):
            st.session_state["authed"] = False
            st.rerun()

seps = [s for s in re.split(r"[,\s]+", seps_txt) if s] or ["+"]
if not seps_txt.strip():
    seps = []

if not authed:
    st.info("🔒Open the sidebar (arrow at top-left) and log in to change the settings.")

# ───────────────────────────── input ─────────────────────────────
up = st.file_uploader("📂 Upload your glass Excel sheet (.xlsx / .xls / .csv)", type=["xlsx", "xls", "csv"])
use_demo = st.toggle("Use demo data", value=False, help="Try the app with a sample schedule")

base, file_id, missing_qty, meta, sheet_total_qty = None, "demo", 0, {}, None
if up is not None:
    b = up.getvalue()
    sheet = 0
    if not up.name.lower().endswith(".csv"):
        names = sheet_names(b)
        sheet = st.selectbox("Sheet", names) if len(names) > 1 else names[0]
    try:
        raw_df = read_table(b, up.name, sheet)
    except Exception as e:
        st.error(f"Could not read the file: {e}")
        st.stop()
    cols = list(raw_df.columns)
    g = {
        "desc": guess(cols, ["desc"]),
        "qty": guess(cols, ["qty", "quant"]),
        "w": guess(cols, ["width", r"\bw\b"]),
        "h": guess(cols, ["height", "hight", r"\bh\b"]),
        "pos": guess(cols, [r"^pos", r"^sr", r"^s\.?\s?no", r"^no\b"]),
    }
    with st.expander("🧭 Column mapping (auto-detected – change if needed)", expanded=not all([g["desc"], g["qty"], g["w"], g["h"]])):
        m1, m2, m3, m4, m5 = st.columns(5)

        def pick(col, label, key, optional=False):
            opts = ([None] if optional else []) + cols
            idx = opts.index(g[key]) if g[key] in opts else 0
            return col.selectbox(label, opts, index=idx, key=f"map_{key}", format_func=lambda x: "— none —" if x is None else x)

        mapping = {
            "desc": pick(m1, "Description", "desc"),
            "qty": pick(m2, "Quantity", "qty"),
            "w": pick(m3, "Width (mm)", "w"),
            "h": pick(m4, "Height (mm)", "h"),
            "pos": pick(m5, "Pos (optional)", "pos", optional=True),
        }
    base, missing_qty = build_base(raw_df, mapping, sort_pos)
    meta = read_meta(b, up.name, sheet)
    tot_rows = raw_df[raw_df[mapping["desc"]].map(lambda v: isinstance(v, str) and v.strip().lower().startswith("total"))]
    if len(tot_rows):
        v = to_num(tot_rows.iloc[0][mapping["qty"]])
        sheet_total_qty = None if np.isnan(v) else v
    file_id = hashlib.md5(b + str(sorted((k, str(v)) for k, v in mapping.items())).encode()).hexdigest()[:10] + str(sheet) + str(sort_pos)
elif use_demo:
    base = demo_base()
else:
    st.info("⬆️ Upload your Excel sheet (columns: Pos, Description, Quantity, Width, Height, Area) or switch on **Use demo data**.")
    st.stop()

if meta:
    st.markdown(
        '<div class="card" style="margin-bottom:12px">'
        + "".join(f'<span class="chip">{k.title()}: {v}</span>' for k, v in meta.items())
        + "</div>",
        unsafe_allow_html=True,
    )

if missing_qty:
    st.warning(f"{missing_qty} row(s) had no quantity – assumed **1**. You can edit it below.")

# ───────────────────────────── layout ─────────────────────────────
bar_btn, bar_msg = st.columns([1, 3])
run_clicked = bar_btn.button("▶ Run / Apply changes", type="primary", width="stretch",
                             help="Re-calculate everything with the current settings and table edits")
status_box = bar_msg.empty()
kpi_box = st.container()
tab_data, tab_sum, tab_chart, tab_terms, tab_export = st.tabs(["📋 Data & Edit", "📊 Summary report", "📈 Charts", "🔎 Glass terms", "⬇️ Export"])

with tab_data:
    st.caption("Edit any cell, add rows (＋ at the bottom) or delete rows. Use **Override thickness** to force a value for a row – "
               "otherwise the thickness is auto-extracted from the Description.")
    edited = st.data_editor(
        base,
        num_rows="dynamic",
        key=f"editor_{file_id}",
        width="stretch",
        height=330,
        column_config={
            "Pos": st.column_config.TextColumn("Pos", width="small"),
            "Description": st.column_config.TextColumn("Description", width="large"),
            "Quantity": st.column_config.NumberColumn("Quantity", min_value=0, step=1),
            "Width (mm)": st.column_config.NumberColumn("Width (mm)", min_value=0),
            "Height (mm)": st.column_config.NumberColumn("Height (mm)", min_value=0),
            "Override thickness (mm)": st.column_config.NumberColumn("Override thickness (mm)", min_value=0, help="Leave empty for auto"),
        },
    )

cfg_live = {"rate": rate, "currency": currency, "glass_kw": tuple(glass_kw), "non_list": tuple(non_list),
            "seps": tuple(seps), "tmin": tmin, "tmax": tmax}
snap = st.session_state.get("applied")
if snap is None or snap["file"] != file_id or run_clicked:
    snap = {"cfg": cfg_live, "data": edited.copy(), "file": file_id}
    st.session_state["applied"] = snap
pending = snap["cfg"] != cfg_live or not snap["data"].equals(edited)
if pending:
    status_box.warning("✏️ You have changes that are not applied yet – press **▶ Run / Apply changes**.")
else:
    status_box.success("✅ Results are up to date with your settings and table.")

A = snap["cfg"]
rate, currency, tmin, tmax = A["rate"], A["currency"], A["tmin"], A["tmax"]
glass_kw, seps = list(A["glass_kw"]), list(A["seps"])
nonglass_re = build_nonglass_regex(list(A["non_list"]))
res = compute(snap["data"], glass_kw, nonglass_re, seps, tmin, tmax, rate)
if res.empty:
    st.warning("No valid rows found.")
    st.stop()

grand = res["Price"].sum()
tot_area = res["Total Area (m²)"].sum()
tot_pieces = res["Qty"].sum()
tot_thick = res["Glass Thickness (mm)"].sum()
cur = currency or ""
if sheet_total_qty is not None:
    if abs(tot_pieces - sheet_total_qty) < 1e-9:
        st.success(f"✅ Quantity check: {tot_pieces:,.0f} pieces – matches the Total row of your sheet.")
    else:
        st.warning(f"⚠️ Quantity check: app total is {tot_pieces:,.0f} but the sheet's Total row says {sheet_total_qty:,.0f}. "
                   "Rows may have been edited, or a row was skipped.")
order_tag = (meta.get("order") or "").replace("/", "-")
fname = f"glass_price_{order_tag}" if order_tag else "glass_price_schedule"

with kpi_box:
    cols_k = st.columns(5)
    items = [
        ("Rows", f"{len(res)}", ""),
        ("Total pieces", f"{tot_pieces:,.0f}", ""),
        ("Total area (m²)", f"{tot_area:,.2f}", ""),
        ("Avg price / row", f"{cur}{grand / len(res):,.2f}", ""),
        ("GRAND TOTAL", f"{cur}{grand:,.2f}", "grand"),
    ]
    for c, (l, v, cls) in zip(cols_k, items):
        c.markdown(f'<div class="card {cls}"><div class="lbl">{l}</div><div class="val">{v}</div></div>', unsafe_allow_html=True)
    st.write("")

with tab_data:
    st.subheader("Extracted glass & price per row")
    show = res.drop(columns=["_layers", "_terms", "Row", "Overridden", "Rate"]).copy()
    colour_on = st.toggle("🎨 Colour glass terms:  🟢 used (fetched)  /  🔴 discarded", value=True, key="colour_terms",
                          help="Turn ON to colour every layer of the Description – green = counted as glass, red = discarded. Turn OFF for the plain table.")
    if colour_on:
        st.markdown(
            """<style>
.gtwrap{max-height:430px;overflow:auto;border:1px solid rgba(128,128,128,.25);border-radius:12px}
table.gt{width:100%;border-collapse:collapse;font-size:.84rem}
table.gt th{position:sticky;top:0;background:#4338CA;color:#fff;padding:7px 8px;text-align:center;font-weight:700;z-index:1}
table.gt td{padding:6px 8px;border-bottom:1px solid rgba(128,128,128,.18);text-align:center;vertical-align:middle}
table.gt td.d{text-align:left}
table.gt td.p{text-align:right;font-weight:700}
table.gt tr:nth-child(even) td{background:rgba(99,102,241,.07)}
.gu{color:#059669;font-weight:700;background:rgba(16,185,129,.14);border-radius:4px;padding:0 3px}
.gx{color:#DC2626;font-weight:700;background:rgba(239,68,68,.13);border-radius:4px;padding:0 3px}
</style>""", unsafe_allow_html=True)
        import html as _h
        heads = ["Pos", "Description", "Glass Layers (mm)", "Glass mm", "Glass Type", "Construction", "Qty", "Width (mm)", "Height (mm)",
                 "Area (m²)", "Total Area (m²)", f"Price ({cur})"]
        rows_html = []
        for _, r in res.iterrows():
            rows_html.append(
                "<tr>"
                f"<td>{_h.escape(str(r['Pos']))}</td>"
                f"<td class='d'>{colored_description(r['Description'], glass_kw, nonglass_re, seps, tmin, tmax)}</td>"
                f"<td>{_h.escape(str(r['Glass Layers (mm)']))}</td><td>{r['Glass Thickness (mm)']:.2f}</td>"
                f"<td>{_h.escape(r['Glass Type'])}</td><td>{_h.escape(r['Construction'])}</td>"
                f"<td>{r['Qty']:g}</td><td>{r['Width (mm)']:g}</td><td>{r['Height (mm)']:g}</td>"
                f"<td>{r['Area (m²)']:.3f}</td><td>{r['Total Area (m²)']:.3f}</td><td class='p'>{r['Price']:,.2f}</td></tr>")
        st.markdown(
            "<div class='gtwrap'><table class='gt'><thead><tr>" + "".join(f"<th>{h}</th>" for h in heads)
            + "</tr></thead><tbody>" + "".join(rows_html) + "</tbody></table></div>", unsafe_allow_html=True)
    else:
        st.dataframe(
            show,
            width="stretch",
            height=420,
            hide_index=True,
            column_config={
                "Description": st.column_config.TextColumn("Description", width="large"),
                "Glass Thickness (mm)": st.column_config.NumberColumn("Glass mm", format="%.2f"),
                "Area (m²)": st.column_config.NumberColumn(format="%.3f"),
                "Total Area (m²)": st.column_config.NumberColumn(format="%.3f"),
                "Price": st.column_config.NumberColumn(f"Price ({cur})", format="%.2f"),
            },
        )
    st.markdown(f"### 🧾 Grand Total: **{cur}{grand:,.2f}**")
    bad = res[(res["Glass Thickness (mm)"] <= 0) | (res["Area (m²)"] <= 0)]
    if len(bad):
        st.warning(f"{len(bad)} row(s) have zero thickness or zero area – check: "
                   + ", ".join(f"#{r.Row} (Pos {r.Pos})" for r in bad.itertuples()))

# summaries
def agg(by):
    g = res.groupby(by).agg(Rows=("Row", "count"), Pieces=("Qty", "sum"), Area_m2=("Total Area (m²)", "sum"), Price=("Price", "sum")).reset_index()
    g["Share %"] = g["Price"] / grand * 100 if grand else 0
    g.columns = [c.replace("_m2", " (m²)") for c in g.columns]
    return g.sort_values("Price", ascending=False)

by_type, by_cons = agg("Glass Type"), agg("Construction")
by_thick = agg("Glass Thickness (mm)").sort_values("Glass Thickness (mm)")
lites = res[["Qty", "Area (m²)", "_layers"]].explode("_layers").dropna(subset=["_layers"])
lites["_layers"] = lites["_layers"].astype(float)
if not lites.empty:
    lites["lite_area"] = lites["Qty"] * lites["Area (m²)"]
    lites_g = lites.groupby("_layers").agg(Lites=("Qty", "sum"), Area_m2=("lite_area", "sum")).reset_index()
    lites_g.columns = ["Single lite thickness (mm)", "Lites (pcs)", "Lite area (m²)"]
else:
    lites_g = pd.DataFrame(columns=["Single lite thickness (mm)", "Lites (pcs)", "Lite area (m²)"])

fetched_df, discarded_df = build_terms(res)
unknown_df = build_unknown_terms(res)
summaries = {"By glass type": by_type, "By construction": by_cons, "By total glass thickness": by_thick, "Individual glass lites": lites_g}

summaries_x = {**summaries, "Fetched glass terms (used)": fetched_df, "Discarded terms (ignored)": discarded_df}

with tab_terms:
    st.markdown("Every layer of every Description is judged separately. **Fetched** terms are counted as glass thickness; "
                "**discarded** terms are ignored (with the reason). Change the lists in the sidebar and press **▶ Run / Apply changes**.")
    g1, g2, g3 = st.columns(3)
    g1.markdown(f'<div class="card" style="border-left:6px solid #059669"><div class="lbl">Unique fetched terms</div><div class="val" style="color:#059669">{len(fetched_df)}</div></div>', unsafe_allow_html=True)
    g2.markdown(f'<div class="card" style="border-left:6px solid #DC2626"><div class="lbl">Unique discarded terms</div><div class="val" style="color:#DC2626">{len(discarded_df)}</div></div>', unsafe_allow_html=True)
    g3.markdown(f'<div class="card" style="border-left:6px solid #F59E0B"><div class="lbl">Unique not-detected terms</div><div class="val" style="color:#F59E0B">{len(unknown_df)}</div></div>', unsafe_allow_html=True)
    st.write("")
    st.markdown("#### 🟢 Fetched glass terms (used in price)")
    st.dataframe(fetched_df, width="stretch", hide_index=True)
    st.markdown("#### 🔴 Discarded terms (ignored)")
    st.dataframe(discarded_df, width="stretch", hide_index=True)
    st.markdown("#### 🟠 Not detected terms (neither in the glass list nor in the ignore list)")
    st.caption("Add these to **Glass keywords** if they are glass, or to **Ignore keywords** if they are not, then press **▶ Run / Apply changes**.")
    if unknown_df.empty:
        st.success("No unknown terms – every layer matched the glass or ignore list.")
    else:
        st.dataframe(unknown_df, width="stretch", hide_index=True)

with tab_sum:
    top = res.sort_values("Price", ascending=False).iloc[0]
    low = res[res["Price"] > 0].sort_values("Price").iloc[0] if (res["Price"] > 0).any() else top
    st.markdown(
        f"""
**Quick read-out**

- **{len(res)} rows / {tot_pieces:,.0f} pieces / {tot_area:,.2f} m²** of finished area, total glass thickness added across rows = **{tot_thick:,.1f} mm**.
- **Grand total = {cur}{grand:,.2f}** at a rate of {cur}{rate:g} per mm per m².
- Most expensive row: **#{top.Row} (Pos {top.Pos})** – {top['Glass Layers (mm)']} mm = **{cur}{top.Price:,.2f}**.
- Cheapest priced row: **#{low.Row} (Pos {low.Pos})** – {low['Glass Layers (mm)']} mm = **{cur}{low.Price:,.2f}**.
- Biggest cost driver by glass type: **{by_type.iloc[0]['Glass Type']}** ({by_type.iloc[0]['Share %']:.1f}% of total).
- Biggest cost driver by construction: **{by_cons.iloc[0]['Construction']}** ({by_cons.iloc[0]['Share %']:.1f}% of total).
"""
    )
    fmt = {"Price": "{:,.2f}", "Area (m²)": "{:,.3f}", "Share %": "{:.1f}", "Pieces": "{:,.0f}"}
    for title, df in summaries.items():
        st.markdown(f"#### {title}")
        st.dataframe(df, width="stretch", hide_index=True)

with tab_chart:
    lay = dict(template="plotly_white", font=dict(family="Inter, sans-serif"), margin=dict(l=10, r=10, t=50, b=10),
               colorway=PALETTE, legend=dict(orientation="h", y=-0.2))
    res_c = res.copy()
    res_c["Label"] = res_c.apply(lambda r: f"#{r.Row} · Pos {r.Pos}", axis=1)

    a, b_ = st.columns(2)
    f1 = px.bar(res_c, x="Label", y="Price", color="Glass Type", hover_data=["Description", "Glass Layers (mm)", "Glass Thickness (mm)"],
                title="Price per row", color_discrete_sequence=PALETTE)
    f1.update_layout(**lay, xaxis_title=None, yaxis_title=f"Price ({cur})", xaxis_tickangle=-60)
    a.plotly_chart(f1)

    f2 = px.pie(by_type, names="Glass Type", values="Price", hole=.55, title="Price share by glass type", color_discrete_sequence=PALETTE)
    f2.update_traces(textinfo="percent+label")
    f2.update_layout(**lay, showlegend=False)
    b_.plotly_chart(f2)

    c, d = st.columns(2)
    f3 = px.bar(by_thick, x="Glass Thickness (mm)", y="Price", text_auto=".2s", title="Price by total glass thickness (mm)",
                color="Price", color_continuous_scale=["#C7D2FE", "#4338CA"])
    f3.update_layout(**lay, coloraxis_showscale=False, xaxis=dict(type="category"), yaxis_title=f"Price ({cur})")
    c.plotly_chart(f3)

    f4 = px.pie(by_cons, names="Construction", values="Price", title="Price share by construction", color_discrete_sequence=PALETTE[2:])
    f4.update_traces(textinfo="percent+label")
    f4.update_layout(**lay, showlegend=False)
    d.plotly_chart(f4)

    e, f_ = st.columns(2)
    if not lites_g.empty:
        f5 = px.bar(lites_g, x="Single lite thickness (mm)", y="Lite area (m²)", text_auto=".2f",
                    title="Glass area by individual lite thickness (PVB / gaps excluded)", color_discrete_sequence=["#06B6D4"])
        f5.update_layout(**lay, xaxis=dict(type="category"))
        e.plotly_chart(f5)

    cum = res_c.assign(Cumulative=res_c["Price"].cumsum())
    f6 = go.Figure()
    f6.add_bar(x=cum["Label"], y=cum["Price"], name="Row price", marker_color="#A5B4FC")
    f6.add_scatter(x=cum["Label"], y=cum["Cumulative"], name="Cumulative", mode="lines+markers", line=dict(color="#10B981", width=3))
    f6.update_layout(**lay, title="Cumulative cost build-up", xaxis_tickangle=-60, yaxis_title=f"Price ({cur})")
    f_.plotly_chart(f6)

    f7 = px.treemap(res_c[res_c["Price"] > 0], path=[px.Constant("All glass"), "Glass Type", "Construction", "Label"], values="Price",
                    title="Where the money goes (type → construction → row)", color_discrete_sequence=PALETTE)
    f7.update_layout(**lay)
    st.plotly_chart(f7)

with tab_export:
    kpis = [("ROWS", str(len(res))), ("PIECES", f"{tot_pieces:,.0f}"), ("TOTAL AREA m²", f"{tot_area:,.2f}"),
            ("RATE", f"{rate:g}"), ("GRAND TOTAL", f"{('Rs.' if cur in ('₹', '') else cur)} {grand:,.2f}")]
    st.write("Excel contains **live formulas** (Area, Price, Grand total) so you can keep editing it after download.")
    x1, x2, x3 = st.columns(3)
    try:
        x1.download_button("📗 Download Excel (.xlsx)", build_excel(res, rate, cur, summaries_x, meta), f"{fname}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch", type="primary")
    except Exception as e:
        x1.error(f"Excel export failed: {e}")
    try:
        x2.download_button("📕 Download PDF", build_pdf(res, rate, cur, kpis, summaries_x, meta), f"{fname}.pdf",
                           "application/pdf", width="stretch", type="primary")
    except Exception as e:
        x2.error(f"PDF export failed: {e}")
    x3.download_button("📄 Download CSV", res.drop(columns=["_layers", "_terms"]).to_csv(index=False).encode("utf-8"),
                       f"{fname}.csv", "text/csv", width="stretch")

st.caption("Rule: Price = Σ glass thickness (mm) × Quantity × (Width × Height ÷ 1,000,000) × Rate.  PVB, airgap, argon, AGP are excluded.")
