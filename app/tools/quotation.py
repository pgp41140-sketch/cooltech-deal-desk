"""Quotation (pre-invoice) PDF for a won deal, and the email to the procurement division.

Everything on the quotation comes from the pricing engine (price_offer), never from the LLM.
Costs and margins are never printed (POL-13.3).

Email: set SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, MAIL_FROM and PROCUREMENT_EMAIL in .env
(ACTION_PLAN_EMAIL optional: where the post-deal action plan goes; defaults to PROCUREMENT_EMAIL).
Without SMTP settings the email is saved as a .eml file in outputs/outbox/ instead (demo mode),
so nothing is ever sent by accident.
"""
import os
import smtplib
import ssl
import uuid
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.schemas import Offer
from app.tools import data_loader as dl
from app.tools.pricing_calc import price_offer

ROOT = Path(__file__).resolve().parents[2]
GST_PCT = 18.0
VALID_DAYS = 30
SELLER = {"name": "CoolTech Engineering Pvt. Ltd. (fictional)", "address": "Plot 12, MIDC Industrial Area, Pune 411019",
          "gstin": "27AAAAA0000A1Z5 (sample)", "email": "sales@cooltech.example"}


def output_dir() -> Path:
    d = Path(os.getenv("COOLTECH_OUTPUT_DIR", ROOT / "outputs"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def rupees(x: float) -> str:
    """Indian grouping, with 'Rs.' because the built-in PDF fonts have no ₹ glyph."""
    x = round(x)
    s = str(abs(int(x)))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return ("-" if x < 0 else "") + "Rs. " + s


def quotation_rows(offer: dict) -> tuple[list, float]:
    """Buyer-facing lines: description, qty, list value, discount, amount. Returns (rows, subtotal)."""
    deal = price_offer(Offer(**offer))
    sp = dl.spares()
    rows = []
    for l in deal.lines:
        if l.kind == "equipment":
            lst = l.revenue / (1 - l.discount_pct / 100) if l.discount_pct < 100 else 0
            rows.append([l.description, f"{l.qty:g}", rupees(lst), f"{l.discount_pct:g}%", rupees(l.revenue)])
        elif l.kind == "spares":
            lst = sp.loc[l.item_id, "list_price"] * l.qty
            disc = 0 if lst == 0 else round(100 * (1 - l.revenue / lst), 1)
            rows.append([f"Spares rate contract: {l.description}", f"{l.qty:g}", rupees(lst), f"{disc:g}%",
                         rupees(l.revenue)])
        elif l.kind == "amc":
            rows.append([f"Annual maintenance contract: {l.description}", "1", "-", "-", rupees(l.revenue)])
        elif l.kind in ("installation", "training", "warranty"):
            label = {"installation": "Installation and commissioning", "training": "Operator training (days)",
                     "warranty": l.description}[l.kind]
            rows.append([label, f"{l.qty:g}", "-", "Free" if l.revenue == 0 else "-",
                         "Included" if l.revenue == 0 else rupees(l.revenue)])
    return rows, deal.tcv


def closed_on(state: dict) -> date:
    """The date the negotiation ended (buyer accepted); today if the run has no closing time."""
    at = (state.get("final_summary") or {}).get("closed_at")
    return datetime.fromisoformat(at).date() if at else date.today()


def build_quotation(state: dict) -> dict:
    """Write the quotation PDF for the accepted offer. Returns {"number", "path", "total", ...}."""
    offer = state["last_sent_offer"]
    cust = dl.customer(state["customer_id"])
    o = Offer(**offer)
    issued = closed_on(state)
    number = f"QT-{issued:%Y%m%d}-{state['customer_id']}-{uuid.uuid4().hex[:4].upper()}"
    path = output_dir() / "quotations" / f"{number}.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows, subtotal = quotation_rows(offer)
    gst = subtotal * GST_PCT / 100
    total = subtotal + gst

    ss = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=ss["Normal"], fontSize=8, leading=10, textColor=colors.grey)
    cell = ParagraphStyle("cell", parent=ss["Normal"], fontSize=8.5, leading=11)
    story = [
        Paragraph(SELLER["name"], ss["Title"]),
        Paragraph(f"{SELLER['address']} | GSTIN {SELLER['gstin']} | {SELLER['email']}", small),
        Spacer(1, 6 * mm),
        Paragraph("QUOTATION / PRO-FORMA INVOICE", ss["Heading2"]),
        Table([["Quotation no.", number, "Date", f"{issued:%d %b %Y}"],
               ["Customer", f"{cust['name']} ({state['customer_id']})", "Valid until",
                f"{issued + timedelta(days=VALID_DAYS):%d %b %Y}"],
               ["Site", str(cust.get("city", "")), "Negotiation rounds", str(state.get("round", 0))]],
              colWidths=[30 * mm, 62 * mm, 34 * mm, 44 * mm],
              style=TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9), ("TEXTCOLOR", (0, 0), (0, -1), colors.grey),
                                ("TEXTCOLOR", (2, 0), (2, -1), colors.grey)])),
        Spacer(1, 5 * mm),
    ]
    table = [["Description", "Qty", "List value", "Discount", "Amount"]]
    table += [[Paragraph(r[0], cell)] + r[1:] for r in rows]
    table += [["", "", "", "Subtotal", rupees(subtotal)],
              ["", "", "", f"GST {GST_PCT:g}%", rupees(gst)],
              ["", "", "", "Total", rupees(total)]]
    t = Table(table, colWidths=[78 * mm, 14 * mm, 28 * mm, 20 * mm, 30 * mm], repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#257de0")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -4), 0.25, colors.lightgrey),
        ("FONTNAME", (3, -1), (-1, -1), "Helvetica-Bold"), ("LINEABOVE", (3, -3), (-1, -3), 0.5, colors.grey),
    ]))
    story += [t, Spacer(1, 6 * mm), Paragraph("Commercial terms", ss["Heading4"])]
    m = o.milestones
    terms = [f"Payment terms: Net {o.payment_terms_days} days.",
             f"Equipment milestones: {m.advance_pct:g}% advance, {m.on_delivery_pct:g}% on delivery, "
             f"{m.after_commissioning_pct:g}% after commissioning." if o.equipment else None,
             f"AMC: {o.amc.years}-year {o.amc.tier}, fixed price for the full term." if o.amc else None,
             f"Spares rate contract: prices fixed for {o.spares_contract.years} years; refrigerant at list price."
             if o.spares_contract else None,
             "Standard equipment warranty 12 months"
             + (f", extended by {o.warranty_extension_months} months at no charge." if o.warranty_extension_months else "."),
             f"GST shown at {GST_PCT:g}% for reference; final tax as per the tax invoice.",
             f"This quotation is valid for {VALID_DAYS} days and reflects the terms accepted in the negotiation."]
    story += [Paragraph("• " + x, cell) for x in terms if x]
    story += [Spacer(1, 8 * mm),
              Paragraph("Fictional data, for academic demo only. Customer names are real companies used as "
                        "examples; all prices and terms are invented.", small)]
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=15 * mm,
                      bottomMargin=15 * mm, title=number, author=SELLER["name"]).build(story)
    return {"number": number, "path": str(path), "subtotal": round(subtotal), "gst": round(gst),
            "total": round(total), "customer": cust["name"], "created_at": datetime.now().isoformat(timespec="seconds")}


def demo_inbox() -> str:
    """One inbox for the whole demo: DEMO_EMAIL, else the Gmail account that sends the mail."""
    return os.getenv("DEMO_EMAIL") or os.getenv("SMTP_USER") or "procurement@example.com"


def procurement_email() -> str:
    return os.getenv("PROCUREMENT_EMAIL") or demo_inbox()


def send_to_procurement(quote: dict, state: dict) -> dict:
    """Email the quotation PDF to the procurement division (or save it to outputs/outbox/ in demo mode)."""
    to = procurement_email()
    sender = os.getenv("MAIL_FROM") or os.getenv("SMTP_USER") or SELLER["email"]
    msg = EmailMessage()
    msg["Subject"] = f"Quotation {quote['number']} for {quote['customer']}: deal accepted"
    msg["From"], msg["To"] = sender, to
    summary = (state.get("final_summary") or {}).get("text", "")
    msg.set_content(
        f"Hello Procurement team,\n\n{quote['customer']} has accepted our offer. The quotation / pro-forma invoice "
        f"{quote['number']} is attached.\n\nSubtotal: {rupees(quote['subtotal'])}\nGST {GST_PCT:g}%: "
        f"{rupees(quote['gst'])}\nTotal: {rupees(quote['total'])}\n\nDeal summary: {summary}\n\n"
        "Please raise the purchase order and arrange delivery scheduling.\n\n"
        "CoolTech Agentic Deal Desk (automated message)\n"
        "Fictional data, for academic demo only.")
    msg.add_attachment(Path(quote["path"]).read_bytes(), maintype="application", subtype="pdf",
                       filename=Path(quote["path"]).name)
    return deliver(msg, quote["number"], to)


def deliver(msg: EmailMessage, stem: str, to: str) -> dict:
    """Send by SMTP, or save to outputs/outbox/<stem>.eml when SMTP is not set up or sending fails."""
    host = os.getenv("SMTP_HOST")
    out = output_dir() / "outbox" / f"{stem}.eml"
    if not host:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(bytes(msg))
        return {"status": "saved", "to": to, "path": str(out),
                "note": "SMTP not configured, so the email was saved to the outbox folder instead of being sent."}
    try:
        port = int(os.getenv("SMTP_PORT", "587"))
        with smtplib.SMTP(host, port, timeout=20) as s:
            s.starttls(context=ssl.create_default_context())
            if os.getenv("SMTP_USER"):
                s.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD", ""))
            s.send_message(msg)
        return {"status": "sent", "to": to}
    except Exception as e:   # never lose a won deal because the mail server is down
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(bytes(msg))
        return {"status": "failed", "to": to, "path": str(out), "note": f"Sending failed ({type(e).__name__}); saved to outbox."}


def issue_documents_node(state: dict) -> dict:
    """Runs after a WON deal: quotation PDF + email to procurement, then the purchase order approval request to
    the manager. The action plan and the purchase order are created ONLY after the manager approves
    (purchase_order.decide). All logged in the audit trail."""
    quote = build_quotation(state)
    mail = send_to_procurement(quote, state)
    from app.tools.purchase_order import request_po_approval
    po = request_po_approval(state, quote)
    po_public = {k: po[k] for k in ("token", "status", "links", "created")} | {"email": po["email"]}
    return {"quotation": quote, "email": mail, "po_request": po_public,
            "audit_log": [{"agent": "documents", "event": "quotation_created", "summary": f"{quote['number']} "
                           f"total {rupees(quote['total'])} incl. GST"},
                          {"agent": "documents", "event": f"email_{mail['status']}",
                           "summary": f"Quotation emailed to procurement ({mail['to']}): {mail['status']}"},
                          {"agent": "documents", "event": f"po_approval_email_{po['email']['status']}",
                           "summary": f"Purchase order approval requested from the manager ({po['email']['to']}): "
                                      f"{po['email']['status']}. Action plan follows the approval."}]}
