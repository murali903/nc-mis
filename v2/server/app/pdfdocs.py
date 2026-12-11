"""Printable documents as real PDF files: GRN, purchase order, indent and local purchase bill.

The same data the screens use (views.*_detail) is laid out on A4 in the standard form each
document has in a construction company: header with company details, reference block,
item table, remarks and signature boxes."""
from __future__ import annotations

import datetime as dt
import io
from decimal import Decimal
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import core, db, views
from .core import Ctx, NotFound  # noqa: F401
from .domain.model import RuleError

LOGO = Path(__file__).resolve().parents[2] / "web" / "img" / "navya-logo.png"
BRAND = colors.HexColor("#bf1e2e")
INK = colors.HexColor("#1f2933")
MUTED = colors.HexColor("#5f6b7a")
LINE = colors.HexColor("#b9c0c9")
HEAD = colors.HexColor("#eef0f3")
W = A4[0] - 28 * mm

S = {
    "body": ParagraphStyle("body", fontName="Helvetica", fontSize=9, leading=12, textColor=INK),
    "small": ParagraphStyle("small", fontName="Helvetica", fontSize=8, leading=10.5, textColor=MUTED),
    "label": ParagraphStyle("label", fontName="Helvetica-Bold", fontSize=7.5, leading=10, textColor=MUTED),
    "bold": ParagraphStyle("bold", fontName="Helvetica-Bold", fontSize=9, leading=12, textColor=INK),
    "title": ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=14, leading=18, alignment=1, textColor=INK, spaceBefore=6, spaceAfter=8),
    "co": ParagraphStyle("co", fontName="Helvetica-Bold", fontSize=15, leading=18, textColor=BRAND),
    "th": ParagraphStyle("th", fontName="Helvetica-Bold", fontSize=8, leading=10, textColor=INK),
    "thr": ParagraphStyle("thr", fontName="Helvetica-Bold", fontSize=8, leading=10, textColor=INK, alignment=2),
    "td": ParagraphStyle("td", fontName="Helvetica", fontSize=8.5, leading=11, textColor=INK),
    "tdr": ParagraphStyle("tdr", fontName="Helvetica", fontSize=8.5, leading=11, textColor=INK, alignment=2),
}


def esc(x) -> str:
    return str(x if x is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def P(text, style="body"):
    return Paragraph(esc(text).replace("\n", "<br/>"), S[style])


def fdate(s) -> str:
    if not s:
        return ""
    d = _when(s)
    if d is None:
        return str(s)
    return "%d %s %d" % (d.day, d.strftime("%b"), d.year)


def _when(s):
    """A date stays as it is; a stored time (UTC) is shown in India time."""
    txt = str(s)
    if len(txt) > 10:
        return core.to_ist(txt)
    try:
        return dt.datetime.fromisoformat(txt)
    except ValueError:
        return None


def fdatetime(s) -> str:
    if not s:
        return ""
    d = _when(s)
    if d is None:
        return str(s)
    return "%s, %s" % (fdate(s), d.strftime("%I:%M %p").lstrip("0"))


def inr(x) -> str:
    if x is None:
        return ""
    x = Decimal(str(x)).quantize(Decimal("0.01"))
    sign, x = ("-" if x < 0 else ""), abs(x)
    whole, frac = str(x).split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:]); head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return "%s%s.%s" % (sign, whole, frac)


def num(x) -> str:
    if x is None:
        return ""
    f = float(x)
    return str(int(f)) if f == int(f) else ("%.3f" % f).rstrip("0").rstrip(".")


_ONES = "Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen Fourteen Fifteen Sixteen Seventeen Eighteen Nineteen".split()
_TENS = "_ _ Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()


def _below100(n):
    return _ONES[n] if n < 20 else _TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else "")


def _below1000(n):
    return (_ONES[n // 100] + " Hundred" + (" " + _below100(n % 100) if n % 100 else "")) if n >= 100 else _below100(n)


def rupees_in_words(amount) -> str:
    amount = Decimal(str(amount)).quantize(Decimal("0.01"))
    rupees, paise = int(amount), int((amount - int(amount)) * 100)
    parts, n = [], rupees
    for unit, div in (("Crore", 10 ** 7), ("Lakh", 10 ** 5), ("Thousand", 1000)):
        if n >= div:
            parts.append(_below100(n // div) + " " + unit if n // div < 100 else _below1000(n // div) + " " + unit); n %= div
    if n or not parts:
        parts.append(_below1000(n))
    out = " ".join(parts) + " Rupees"
    if paise:
        out += " and " + _below100(paise) + " Paise"
    return out + " Only"


# ---------------------------------------------------------------- building blocks
def _header(co: dict, office: dict | None = None) -> Table:
    """Company name, address, ids and phone; with an office, that office's address and phone as well."""
    logo = Image(str(LOGO), width=16 * mm, height=16 * mm, kind="proportional") if LOGO.exists() else ""
    lines = [Paragraph(esc(co.get("name") or co.get("legal_name") or ""), S["co"])]
    if co.get("legal_name") and co.get("legal_name") != co.get("name"):
        lines.append(P(co["legal_name"], "small"))
    if co.get("address"):
        lines.append(P(co["address"], "small"))
    ids = " · ".join(x for x in ("GSTIN " + co["gstin"] if co.get("gstin") else "", "PAN " + co["pan"] if co.get("pan") else "", "Ph " + co["phone"] if co.get("phone") else "") if x)
    if ids:
        lines.append(P(ids, "small"))
    if office and (office.get("office_address") or office.get("office_phone")):
        where = ", ".join(x for x in (office.get("office_address"), office.get("office_city")) if x)
        lines.append(P("%s office: %s" % (office.get("office_name") or "", " · ".join(x for x in (where, "Ph " + office["office_phone"] if office.get("office_phone") else "") if x)), "small"))
    t = Table([[logo, lines]], colWidths=[20 * mm, W - 20 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                           ("LINEBELOW", (0, 0), (-1, 0), 1.6, BRAND)]))
    return t


def office_lines(co: dict, o: dict) -> list[str]:
    """The issuing office as printed at the top of a PO: street lines, city and PIN, state, then GSTIN, PAN and contact."""
    out = [x.strip() for x in (o.get("address") or "").splitlines() if x.strip()]
    place = " ".join(x for x in (o.get("city"), o.get("pincode")) if x)
    if place or o.get("state"):
        out.append(", ".join(x for x in (place, o.get("state")) if x))
    ids = " · ".join(x for x in ("GSTIN " + (o.get("gstin") or co.get("gstin") or ""), "PAN " + co["pan"] if co.get("pan") else "") if x.strip() != "GSTIN")
    if ids:
        out.append(ids)
    contact = " · ".join(x for x in ("Ph " + (o.get("phone") or co.get("phone") or ""), o.get("email") or co.get("email") or "") if x and x != "Ph ")
    if contact:
        out.append(contact)
    return out


def po_parties(conn, p: dict) -> dict:
    """Bill to (the office the PO is issued from) and ship to (the delivery site), each with the GSTIN of its state."""
    co, o, s = p["company"], p["issuing_office"] or {}, p["site_detail"]
    so = _site_office(conn, p["site_id"])
    gstin = so.get("gstin") or co.get("gstin")
    ship = [x for x in (s.get("location"), so.get("state")) if x]
    return {"bill_to": {"name": co.get("name") or "", "lines": office_lines(co, o)},
            "ship_to": {"name": "%s (%s)" % (s["name"], s["code"]), "lines": ship + (["GSTIN " + gstin] if gstin else [])}}


def po_signatories(ctx: Ctx, p: dict) -> list[dict]:
    """The names a PO prints: who prepared it, the project manager, the procurement manager and the MD.
    A time is given only to someone who actually acted on this order or its indent; the others are named, not signed."""
    pid = p["id"]
    acted = []   # (member id, when), newest last
    for etype, eid, starts in (("indent", p.get("indent_id"), ("Approved",)), ("po", pid, ("Draft created", "Submitted", "Approved", "Issued"))):
        if eid:
            acted += [(t["actor_id"], t["at"]) for t in db.rows(ctx.conn, "SELECT at, actor_id, action FROM timeline WHERE entity_type=? AND entity_id=? ORDER BY id", (etype, eid))
                      if t["action"].startswith(starts)]
    people = db.rows(ctx.conn, "SELECT m.id, m.name, m.role_key, m.active, r.name role FROM members m LEFT JOIN roles r ON r.company_id=m.company_id AND r.key=m.role_key "
                     "WHERE m.company_id=? ORDER BY m.name", (ctx.company_id,))
    by_id = {m["id"]: m for m in people}
    at_site = {r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id FROM member_sites WHERE site_id=?", (p["site_id"],))}

    def slot(title, m, at):
        return {"title": title, "name": m["name"] if m else "", "role": (m["role"] or "") if m else "", "at": at}

    maker = db.row(ctx.conn, "SELECT created_by, created_at FROM pos WHERE id=?", (pid,))
    out = [slot("Prepared by", by_id.get(maker["created_by"]), maker["created_at"])]
    for title, key in (("Project Manager", "project_manager"), ("Procurement Manager", "procurement_manager"), ("Managing Director", "md")):
        hit = next(((by_id[who], at) for who, at in reversed(acted) if who in by_id and by_id[who]["role_key"] == key), None)
        if not hit:
            holders = [m for m in people if m["role_key"] == key and m["active"]]
            if key == "project_manager":
                holders = [m for m in holders if m["id"] in at_site] or holders
            hit = (holders[0], None) if len(holders) == 1 else (None, None)
        out.append(slot(title, hit[0], hit[1]))
    return out


def _both(left: Table, right: Table) -> Table:
    """Two boxes side by side, lined up with the full-width tables above and below."""
    t = _pair(left, right)
    t.hAlign = "CENTER"
    return t


def _po_parties_block(p: dict) -> Table:
    def box(label, who, width):
        rows = [[P(label.upper(), "label")], [P(who["name"], "bold")]] + [[P(x, "small")] for x in who["lines"]]
        t = Table(rows, colWidths=[width])
        t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, LINE), ("BACKGROUND", (0, 0), (-1, 0), HEAD), ("LEFTPADDING", (0, 0), (-1, -1), 6),
                               ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
        return t
    return _both(box("Bill to", p["bill_to"], W / 2 - 2 * mm), box("Ship to", p["ship_to"], W / 2 - 2 * mm))


def _po_signature_block(slots: list[dict]) -> Table:
    top, bottom = [], []
    for s in slots:
        top.append([Paragraph(esc(s["name"]), SIGN), Paragraph("Signed " + fdatetime(s["at"]), S["small"])] if s["at"] else "")
        bottom.append(Paragraph("<b>%s</b><br/>%s" % (esc(s["title"]), esc(s["name"])), S["small"]))
    t = Table([top, bottom], colWidths=[W / len(slots)] * len(slots), rowHeights=[17 * mm, None])
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, LINE), ("LINEAFTER", (0, 0), (-2, -1), 0.6, LINE), ("LINEABOVE", (0, 1), (-1, 1), 0.4, LINE),
                           ("VALIGN", (0, 0), (-1, 0), "BOTTOM"), ("VALIGN", (0, 1), (-1, 1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 5)]))
    return t


def gst_kind(office: dict | None, vendor: dict | None) -> str:
    """Same state for the issuing office and the vendor: CGST and SGST. Different states: IGST. Unknown: plain GST."""
    a, b = ((office or {}).get("gstin") or "")[:2], ((vendor or {}).get("gstin") or "")[:2]
    if len(a) == 2 and len(b) == 2 and a.isdigit() and b.isdigit():
        return "intra" if a == b else "inter"
    return "unknown"


def _site_office(conn, site_id: str) -> dict:
    """The office a site belongs to: indents, receipts and local purchases print that office's letterhead."""
    return db.row(conn, "SELECT o.* FROM offices o JOIN sites s ON s.office_id=o.id WHERE s.id=?", (site_id,)) or {}


def _po_header(co: dict, o: dict) -> Table:
    """Letterhead of the office the PO is issued from, with that state's GSTIN."""
    logo = Image(str(LOGO), width=16 * mm, height=16 * mm, kind="proportional") if LOGO.exists() else ""
    lines = [Paragraph(esc(co.get("name") or co.get("legal_name") or ""), S["co"])]
    lines.append(P("%s office" % (o.get("name") or ""), "bold"))
    lines += [P(x, "small") for x in office_lines(co, o)]
    t = Table([[logo, lines]], colWidths=[20 * mm, W - 20 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                           ("LINEBELOW", (0, 0), (-1, 0), 1.6, BRAND)]))
    return t


def _box(label: str, rows: list[tuple[str, str]], width: float) -> Table:
    body = [[P(label.upper(), "label"), ""]] + [[P(k, "small"), P(v, "bold")] for k, v in rows if v not in (None, "")]
    t = Table(body, colWidths=[width * 0.36, width * 0.64])
    t.setStyle(TableStyle([("SPAN", (0, 0), (1, 0)), ("BOX", (0, 0), (-1, -1), 0.6, LINE), ("BACKGROUND", (0, 0), (-1, 0), HEAD), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("LEFTPADDING", (0, 0), (-1, -1), 6)]))
    return t


def _pair(left: Table, right: Table) -> Table:
    t = Table([[left, "", right]], colWidths=[W / 2 - 2 * mm, 4 * mm, W / 2 - 2 * mm], hAlign="LEFT")
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    return t


def _table(head: list[tuple[str, bool]], rows: list[list[str]], widths: list[float], total_rows: list[list] | None = None) -> Table:
    data = [[Paragraph(esc(h), S["thr" if r else "th"]) for h, r in head]]
    for row in rows:
        data.append([Paragraph(esc(c).replace("\n", "<br/>"), S["tdr" if head[i][1] else "td"]) for i, c in enumerate(row)])
    n = len(data)
    t = Table(data, colWidths=widths, repeatRows=1)
    style = [("GRID", (0, 0), (-1, -1), 0.5, LINE), ("BACKGROUND", (0, 0), (-1, 0), HEAD), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4), ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5)]
    t.setStyle(TableStyle(style))
    return t


def signer(ctx: Ctx, etype: str, eid: str, *starts: str, fallback_id: str | None = None, fallback_at: str | None = None):
    """Who signed: the person behind the latest history entry whose action begins with one of `starts`.
    Returns (name, designation, when) or None when nobody has done it yet."""
    who, at = None, None
    for t in db.rows(ctx.conn, "SELECT at, actor_id, action FROM timeline WHERE entity_type=? AND entity_id=? ORDER BY id", (etype, eid)):
        if any(t["action"].startswith(p) for p in starts):
            who, at = t["actor_id"], t["at"]
    if not who and fallback_id:
        who, at = fallback_id, fallback_at
    m = db.row(ctx.conn, "SELECT m.name, r.name role FROM members m LEFT JOIN roles r ON r.company_id=m.company_id AND r.key=m.role_key WHERE m.id=?", (who,)) if who else None
    return (m["name"], m["role"] or "", at) if m else None


SIGN = ParagraphStyle("sign", fontName="Times-BoldItalic", fontSize=11.5, leading=14, textColor=colors.HexColor("#1b3a6b"))


def _signatures(slots: list[tuple[str, object]]) -> Table:
    """Each slot is (heading, signer tuple or None). A signed slot shows the person's name as the signature,
    their designation and the date and time they acted."""
    cols = len(slots)
    top, bottom = [], []
    for role, sg in slots:
        if sg:
            top.append([Paragraph(esc(sg[0]), SIGN), Paragraph("Signed " + fdatetime(sg[2]), S["small"])])
            bottom.append(Paragraph("<b>%s</b><br/>%s" % (esc(role), esc(sg[1])), S["small"]))
        else:
            top.append(""); bottom.append(Paragraph("<b>%s</b>" % esc(role), S["small"]))
    t = Table([top, bottom], colWidths=[W / cols] * cols, rowHeights=[22 * mm, None])
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, LINE), ("LINEAFTER", (0, 0), (-2, -1), 0.6, LINE), ("LINEABOVE", (0, 1), (-1, 1), 0.4, LINE),
                           ("VALIGN", (0, 0), (-1, 0), "BOTTOM"), ("VALIGN", (0, 1), (-1, 1), "TOP"), ("TOPPADDING", (0, 1), (-1, 1), 3), ("LEFTPADDING", (0, 0), (-1, -1), 6)]))
    return t


def _build(title_for_meta: str, story: list, footer_note: str) -> bytes:
    buf = io.BytesIO()

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(LINE); canvas.setLineWidth(0.5); canvas.line(14 * mm, 12 * mm, A4[0] - 14 * mm, 12 * mm)
        canvas.setFont("Helvetica", 7.5); canvas.setFillColor(MUTED)
        canvas.drawString(14 * mm, 8 * mm, footer_note)
        canvas.drawRightString(A4[0] - 14 * mm, 8 * mm, "Page %d" % doc.page)
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=18 * mm, title=title_for_meta, author="Navya Procure")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def _company(ctx: Ctx) -> dict:
    return db.row(ctx.conn, "SELECT * FROM companies WHERE id=?", (ctx.company_id,))


def _stamp() -> str:
    return "Generated by Navya Procure on " + core.ist().strftime("%d %b %Y, %I:%M %p")


# ---------------------------------------------------------------- GRN
def grn_pdf(ctx: Ctx, grn_id: str) -> tuple[bytes, str]:
    g = views.grn_detail(ctx, grn_id)
    raw = db.row(ctx.conn, "SELECT * FROM grns WHERE id=?", (grn_id,))
    po = db.row(ctx.conn, "SELECT * FROM pos WHERE id=?", (raw["po_id"],)) if raw["po_id"] else None
    vendor = db.row(ctx.conn, "SELECT * FROM vendors WHERE id=?", (po["vendor_id"],)) if po and po["vendor_id"] else None
    site = db.row(ctx.conn, "SELECT s.*, o.name office_name FROM sites s JOIN offices o ON o.id=s.office_id WHERE s.id=?", (raw["site_id"],))
    co = _company(ctx)
    items = db.rows(ctx.conn, "SELECT gi.*, pi.quantity ordered, pi.received received_total FROM grn_items gi LEFT JOIN po_items pi ON pi.id=gi.po_item_id WHERE gi.grn_id=? ORDER BY gi.id", (grn_id,))
    story = [_po_header(co, _site_office(ctx.conn, raw["site_id"])), P("GOODS RECEIPT NOTE", "title"),
             _pair(_box("Receipt", [("GRN no.", g["number"]), ("Date and time", fdatetime(g["received_at"])), ("Against PO", g["po_number"] or "Direct dispatch (no purchase order)"),
                                    ("Indent", g["indent_number"]), ("Challan / invoice", g["challan_no"])], W / 2 - 2 * mm),
                   _box("Supplier and store", [("Supplier", vendor["name"] if vendor else ("Sent from company stock" if not po else "")), ("Supplier GSTIN", vendor["gstin"] if vendor else ""),
                                               ("Received at", "%s (%s)" % (site["name"], site["code"])), ("Location", site["location"]), ("Received by", g["received_by"])], W / 2 - 2 * mm)),
             Spacer(1, 6 * mm)]
    rows = []
    for i, x in enumerate(items, 1):
        cond = {"good": "Good", "partially_damaged": "Partly damaged", "damaged": "Damaged", "rejected": "Rejected"}.get(x["condition"], x["condition"])
        rows.append([str(i), x["description"], x["unit"], num(x["ordered"]) if x["ordered"] is not None else "-", num(x["quantity"]), cond, x["note"] or ""])
    cw = [9 * mm, 62 * mm, 14 * mm, 22 * mm, 22 * mm, 20 * mm, W - 149 * mm]
    story.append(_table([("Sr", False), ("Description of material", False), ("Unit", False), ("Ordered qty", True), ("Received qty", True), ("Condition", False), ("Remarks", False)], rows, cw))
    flagged = [x for x in items if x["condition"] != "good"]
    story.append(Spacer(1, 4 * mm))
    story.append(P(("Inspection: %d line(s) were received partly damaged, damaged or rejected and are noted above. Procurement has been informed." % len(flagged)) if flagged else "Inspection: all material was received in good condition.", "body"))
    if g.get("remarks"):
        story += [Spacer(1, 3 * mm), P("Remarks", "label"), P(g["remarks"])]
    if g["documents"]:
        story += [Spacer(1, 3 * mm), P("Attached: " + ", ".join(d["filename"] for d in g["documents"]), "small")]
    story += [Spacer(1, 12 * mm), KeepTogether(_signatures([("Received by (Storekeeper)", signer(ctx, "po", raw["po_id"], "Received: GRN " + g["number"]) if raw["po_id"] else signer(ctx, "indent", raw["indent_id"], "Material received: GRN " + g["number"])),
                                                    ("Indent raised by (Site)", signer(ctx, "indent", raw["indent_id"], "Submitted for approval", "Resubmitted for approval")),
                                                    ("Indent approved by", signer(ctx, "indent", raw["indent_id"], "Approved")),
                                                    ("PO issued by (Procurement)", signer(ctx, "po", raw["po_id"], "Issued") if raw["po_id"] else None)]))]
    return _build("GRN " + g["number"], story, "%s  |  %s" % (g["number"], _stamp())), g["number"]


# ---------------------------------------------------------------- Purchase order
def po_pdf(ctx: Ctx, po_id: str) -> tuple[bytes, str]:
    p = views.po_detail(ctx, po_id)
    if p["status"] == "draft":
        raise RuleError("A draft has no printed form yet")
    co, s, v = p["company"], p["site_detail"], p["vendor_detail"] or {}
    if p["total"] is None:
        return _po_delivery_copy(ctx, p, co, s)
    story = [_po_header(co, p["issuing_office"]), P("PURCHASE ORDER", "title"),
             _both(_box("Order", [("PO no.", p["number"]), ("Date", fdate(p["issued_at"] or p["created_at"])), ("Indent", p["indent_number"]), ("Delivery by", fdate(p["delivery_date"]))], W / 2 - 2 * mm),
                   _box("Vendor", [("Name", v.get("name")), ("GSTIN", v.get("gstin") or "Not on record"), ("Contact", ", ".join(x for x in (v.get("contact"), v.get("phone")) if x)), ("Address", v.get("address"))], W / 2 - 2 * mm)),
             Spacer(1, 3 * mm), _po_parties_block(p),
             Spacer(1, 5 * mm)]
    rows, sub, gst_total = [], Decimal(0), Decimal(0)
    for i, x in enumerate(p["items"], 1):
        q, r, g = Decimal(str(x["quantity"])), Decimal(str(x["rate"] or 0)), Decimal(str(x["gst_pct"] or 0))
        amt = q * r
        sub += amt; gst_total += amt * g / 100
        rows.append([str(i), x["description"], x["unit"], num(q), inr(r), num(g) + "%", inr(amt)])
    cw = [9 * mm, 64 * mm, 15 * mm, 20 * mm, 24 * mm, 16 * mm, W - 148 * mm]
    story.append(_table([("Sr", False), ("Description", False), ("Unit", False), ("Qty", True), ("Rate (Rs.)", True), ("GST", True), ("Amount (Rs.)", True)], rows, cw))
    kind = gst_kind(p["issuing_office"], v)
    if kind == "intra":
        half = (gst_total / 2).quantize(Decimal("0.01"))
        tax_rows = [[P("CGST", "body"), P(inr(half), "body")], [P("SGST", "body"), P(inr(gst_total - half), "body")]]
    else:
        tax_rows = [[P("IGST" if kind == "inter" else "GST", "body"), P(inr(gst_total), "body")]]
    tot = Table([[P("Sub total", "body"), P(inr(sub), "body")]] + tax_rows + [[P("Total (Rs.)", "bold"), P(inr(sub + gst_total), "bold")]], colWidths=[W - 40 * mm, 40 * mm])
    tot.setStyle(TableStyle([("ALIGN", (1, 0), (1, -1), "RIGHT"), ("LINEABOVE", (0, 2), (-1, 2), 0.8, INK), ("BOX", (0, 0), (-1, -1), 0.5, LINE), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    story += [tot, Spacer(1, 3 * mm), P("Amount in words: " + rupees_in_words(sub + gst_total), "bold"), Spacer(1, 4 * mm)]
    terms = [("Payment", p["terms"].get("payment")), ("Delivery", p["terms"].get("delivery")), ("Freight", p["terms"].get("freight")), ("Warranty", p["terms"].get("warranty")), ("Other", p["terms"].get("notes"))]
    story.append(_box("Terms and conditions", [(k, x) for k, x in terms if x], W))
    story += [Spacer(1, 6 * mm), KeepTogether(_po_signature_block(p["signatories"]))]
    return _build("PO " + p["number"], story, "%s  |  %s" % (p["number"], _stamp())), p["number"]


def _po_delivery_copy(ctx: Ctx, p: dict, co: dict, s: dict) -> tuple[bytes, str]:
    """For people who may not see rates: what is coming and where, with no money on it at all."""
    story = [_po_header(co, p["issuing_office"]), P("PURCHASE ORDER: DELIVERY COPY", "title"),
             _box("Order", [("PO no.", p["number"]), ("Date", fdate(p["issued_at"] or p["created_at"])), ("Indent", p["indent_number"]), ("Delivery by", fdate(p["delivery_date"]))], W),
             Spacer(1, 3 * mm), _po_parties_block(p), Spacer(1, 3 * mm), _box("Vendor", [("Name", p["vendor"])], W), Spacer(1, 5 * mm)]
    rows = [[str(i), x["description"], x["unit"], num(Decimal(str(x["quantity"]))), num(Decimal(str(x["received"] or 0)))] for i, x in enumerate(p["items"], 1)]
    story.append(_table([("Sr", False), ("Description", False), ("Unit", False), ("Ordered", True), ("Received", True)], rows, [9 * mm, W - 83 * mm, 18 * mm, 28 * mm, 28 * mm]))
    story += [Spacer(1, 10 * mm), KeepTogether(_po_signature_block(p["signatories"]))]
    story += [Spacer(1, 3 * mm), P("This copy is for receiving the material at site. Prices are on the vendor's copy only.", "small")]
    return _build("PO " + p["number"], story, "%s  |  delivery copy  |  %s" % (p["number"], _stamp())), p["number"]


# ---------------------------------------------------------------- Indent
def indent_pdf(ctx: Ctx, indent_id: str) -> tuple[bytes, str]:
    i = views.indent_detail(ctx, indent_id)
    co = _company(ctx)
    site = db.row(ctx.conn, "SELECT * FROM sites WHERE id=?", (i["site_id"],))
    story = [_po_header(co, _site_office(ctx.conn, i["site_id"])), P("MATERIAL INDENT", "title"),
             _pair(_box("Indent", [("Indent no.", i["number"] or "Draft"), ("Status", i["status"].replace("_", " ").title()), ("Raised by", i["creator"]), ("Submitted", fdatetime(i["submitted_at"]))], W / 2 - 2 * mm),
                   _box("Site", [("Site", "%s (%s)" % (site["name"], site["code"])), ("Needed by", fdate(i["required_date"])), ("Priority", i["priority"].title()), ("Purpose", i["purpose"])], W / 2 - 2 * mm)),
             Spacer(1, 6 * mm)]
    rows = [[str(x["line_no"]), x["description"] + (("\n" + x["remarks"]) if x["remarks"] else ""), x["unit"], num(x["quantity"]), num(x["ordered"]), num(x["received"]), num(x["closed_short"])] for x in i["items"]]
    cw = [9 * mm, 70 * mm, 15 * mm, 20 * mm, 20 * mm, 22 * mm, W - 156 * mm]
    story.append(_table([("Sr", False), ("Material", False), ("Unit", False), ("Asked", True), ("On PO", True), ("Received", True), ("Short", True)], rows, cw))
    approvals = [t for t in i["timeline"] if any(k in t["action"].lower() for k in ("approved", "rejected", "returned", "submitted", "escalated"))]
    if approvals:
        story += [Spacer(1, 6 * mm), P("APPROVAL TRAIL", "label"), Spacer(1, 1 * mm),
                  _table([("When", False), ("Action", False), ("By", False), ("Remarks", False)], [[fdatetime(t["at"]), t["action"], t["actor"], t["remarks"] or ""] for t in reversed(approvals)], [34 * mm, 42 * mm, 36 * mm, W - 112 * mm])]
    story += [Spacer(1, 12 * mm), KeepTogether(_signatures([("Raised by", signer(ctx, "indent", indent_id, "Submitted for approval", "Resubmitted for approval", "Draft created")),
                                                    ("Approved by", signer(ctx, "indent", indent_id, "Approved")),
                                                    ("Procurement", signer(ctx, "indent", indent_id, "Assigned to", "Dispatched to site"))]))]
    return _build("Indent " + (i["number"] or "draft"), story, "%s  |  %s" % (i["number"] or "Draft", _stamp())), i["number"] or "draft-indent"


# ---------------------------------------------------------------- Local purchase
def lp_pdf(ctx: Ctx, lp_id: str) -> tuple[bytes, str]:
    lp = views.lp_detail(ctx, lp_id)
    co = _company(ctx)
    story = [_po_header(co, _site_office(ctx.conn, db.row(ctx.conn, "SELECT site_id FROM local_purchases WHERE id=?", (lp_id,))["site_id"])), P("LOCAL PURCHASE RECORD", "title"),
             _pair(_box("Record", [("Reference", lp["number"]), ("Status", lp["status"].replace("_", " ").title()), ("Recorded by", lp["recorded_by"]), ("Site", "%s (%s)" % (lp["site"], lp["site_code"]))], W / 2 - 2 * mm),
                   _box("Bill", [("Shop", lp["vendor_name"]), ("Bill no.", lp["bill_no"]), ("Bill date", fdate(lp["bill_date"])), ("Bill total (Rs.)", inr(lp["total"]))], W / 2 - 2 * mm)),
             Spacer(1, 6 * mm)]
    rows = [[str(i), x["description"], x["unit"], num(x["quantity"]), inr(x["amount"])] for i, x in enumerate(lp["items"], 1)]
    story.append(_table([("Sr", False), ("Item on the bill", False), ("Unit", False), ("Qty", True), ("Amount (Rs.)", True)], rows, [9 * mm, W - 83 * mm, 18 * mm, 22 * mm, 34 * mm]))
    story += [Spacer(1, 3 * mm), P("Total: Rs. %s  (%s)" % (inr(lp["total"]), rupees_in_words(lp["total"])), "bold")]
    if lp["reason"]:
        story += [Spacer(1, 3 * mm), P("Why it was bought locally", "label"), P(lp["reason"])]
    if lp["decided_by"]:
        story += [Spacer(1, 3 * mm), P("Decision", "label"), P("%s by %s on %s. %s" % (lp["status"].replace("_", " ").title(), lp["decided_by"], fdatetime(lp["decided_at"]), lp["decision_remarks"] or ""))]
    story += [Spacer(1, 12 * mm), KeepTogether(_signatures([("Recorded by", signer(ctx, "lp", lp_id, "Recorded")), ("Approved by", signer(ctx, "lp", lp_id, "Approved")), ("Accounts", None)]))]
    return _build("Local purchase " + lp["number"], story, "%s  |  %s" % (lp["number"], _stamp())), lp["number"]


BUILDERS = {"grn": grn_pdf, "po": po_pdf, "indent": indent_pdf, "local": lp_pdf}
