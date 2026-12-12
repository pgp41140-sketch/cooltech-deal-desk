"""Purchase order approval: after the action plan is created, the manager approves or rejects the order.

1. request_po_approval(): stores a PO request and emails the manager (MANAGER_EMAIL, else PROCUREMENT_EMAIL)
   with Approve / Reject links to the Manager window (APP_URL/?po=<token>&decision=approve|reject).
2. decide(): called from the Manager window. Approve -> purchase order PDF + email to the departments
   (manufacturing starts on the planned date). Reject -> status rejected + email to Sales/Procurement.
Never prints costs or margins (POL-13.3). Fictional data, for academic demo only.
"""
import html
import os
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.tools import data_loader as dl
from app.tools import portal_store as store
from app.tools.quotation import SELLER, deliver, output_dir, procurement_email, quotation_rows, rupees

STORE = "po_requests"


def manager_email() -> str:
    return os.getenv("MANAGER_EMAIL") or procurement_email()


def departments_email() -> str:
    return os.getenv("ACTION_PLAN_EMAIL") or procurement_email()


def _sender() -> str:
    return os.getenv("MAIL_FROM") or os.getenv("SMTP_USER") or SELLER["email"]


def links(token: str) -> dict:
    base = f"{store.app_url()}/?po={token}"
    return {"open": base, "approve": f"{base}&decision=approve", "reject": f"{base}&decision=reject"}


def _btn(label: str, url: str, bg: str) -> str:
    return (f'<a href="{html.escape(url)}" target="_blank" style="display:inline-block;background:{bg};color:#ffffff;'
            f'text-decoration:none;font-weight:700;font-size:16px;padding:14px 34px;border-radius:8px;'
            f'font-family:Arial,sans-serif;margin:0 8px;">{label}</a>')


def approval_html(customer: str, quote: dict, key_dates: list, links: dict) -> str:
    """HTML body with real Approve / Reject buttons; the links sit behind the buttons."""
    rows = "".join(f'<tr><td style="padding:4px 12px 4px 0;color:#475569;">{html.escape(k)}</td>'
                   f'<td style="padding:4px 0;font-weight:600;">{html.escape(str(v))}</td></tr>'
                   for k, v in key_dates)
    return f"""<!DOCTYPE html><html><body style="margin:0;background:#eef3fb;font-family:Arial,sans-serif;">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#eef3fb;padding:24px 0;"><tr><td align="center">
<table width="560" cellpadding="0" cellspacing="0" style="background:#ffffff;border-radius:12px;overflow:hidden;">
<tr><td style="background:#0B2A6B;color:#ffffff;padding:20px 28px;font-size:20px;font-weight:700;">
&#10052; CoolTech Engineering &middot; Purchase order approval</td></tr>
<tr><td style="padding:24px 28px;color:#0f172a;font-size:15px;line-height:1.5;">
<p style="margin:0 0 12px;">Hello,</p>
<p style="margin:0 0 16px;"><b>{html.escape(customer)}</b> has accepted our offer. Please approve or reject the
purchase order so manufacturing can start.</p>
<table cellpadding="0" cellspacing="0" style="font-size:14px;margin-bottom:8px;">
<tr><td style="padding:4px 12px 4px 0;color:#475569;">Quotation</td><td style="font-weight:600;">{html.escape(quote['number'])}</td></tr>
<tr><td style="padding:4px 12px 4px 0;color:#475569;">Contract value</td><td style="font-weight:600;">{html.escape(rupees(quote['subtotal']))} (excl. GST)</td></tr>
<tr><td style="padding:4px 12px 4px 0;color:#475569;">Quotation PDF</td><td style="font-weight:600;">attached</td></tr>
<tr><td colspan="2" style="padding:12px 0 4px;color:#0B2A6B;font-weight:700;">Proposed schedule</td></tr>
{rows}</table>
<p style="color:#475569;font-size:13px;margin:8px 0 0;">On approval, the action plan and the purchase order are
created and emailed to the departments.</p>
<p style="text-align:center;margin:28px 0 8px;">{_btn("&#10004; Approve", links["approve"], "#16a34a")}
{_btn("&#10006; Reject", links["reject"], "#dc2626")}</p>
<p style="text-align:center;color:#64748b;font-size:12px;margin:8px 0 0;">The button opens a confirmation page.
Purchase orders can only be approved from this email.</p>
</td></tr>
<tr><td style="background:#f1f5f9;color:#64748b;font-size:11px;padding:12px 28px;">CoolTech Agentic Deal Desk
(automated message) &middot; Fictional data, for academic demo only.</td></tr>
</table></td></tr></table></body></html>"""


PLAN_STATE_KEYS = ("last_sent_offer", "customer_id", "round", "final_summary", "thread_id")


def request_po_approval(state: dict, quote: dict) -> dict:
    """Store the PO request and email the manager Approve / Reject buttons, with the quotation attached.
    Nothing else is created yet: the action plan and the PO follow the manager's approval."""
    from app.tools.action_plan import plan_tasks
    token = store.new_token()
    cust = dl.customer(state["customer_id"])
    planned = [(k, f"{v:%d %b %Y}") for k, v in plan_tasks(state, quote)["key_dates"]]   # proposed dates only
    rec = {"token": token, "status": "pending", "created": store.now(), "customer": cust["name"],
           "customer_id": state["customer_id"], "city": str(cust.get("city", "")),
           "quote_number": quote["number"], "quote_path": quote["path"], "contract_value": quote["subtotal"],
           "total_incl_gst": quote["total"], "quote": {k: quote[k] for k in quote if k != "rows"},
           "key_dates": planned, "offer": state["last_sent_offer"],
           "plan_state": {k: state.get(k) for k in PLAN_STATE_KEYS},
           "thread_id": (state.get("thread_id") or ""), "links": links(token)}
    store.put(STORE, token, rec)
    to = manager_email()
    msg = EmailMessage()
    msg["Subject"] = f"Approval needed: purchase order for {cust['name']} (quotation {quote['number']})"
    msg["From"], msg["To"] = _sender(), to
    body = [f"Hello,\n\n{cust['name']} has accepted our offer. Please approve or reject the purchase order so "
            "manufacturing can start.\n",
            f"Quotation: {quote['number']} (attached)  |  Contract value: {rupees(quote['subtotal'])} (excl. GST)",
            "Proposed schedule (the action plan is sent to the departments after your approval):"]
    body += [f"  {k}: {v}" for k, v in planned]
    body += ["", "Use the Approve or Reject button in this email (HTML view).",
             "", "CoolTech Agentic Deal Desk (automated message)", "Fictional data, for academic demo only."]
    msg.set_content("\n".join(body))
    msg.add_alternative(approval_html(cust["name"], quote, planned, rec["links"]), subtype="html")
    msg.add_attachment(Path(quote["path"]).read_bytes(), maintype="application", subtype="pdf",
                       filename=Path(quote["path"]).name)
    mail = deliver(msg, f"POREQ-{token}", to)
    store.update(STORE, token, email_status=mail["status"])
    return {**rec, "email": mail}


def build_po_pdf(rec: dict, by: str) -> dict:
    number = rec["quote_number"].replace("QT-", "PO-")
    path = output_dir() / "purchase_orders" / f"{number}.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    ss = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=ss["Normal"], fontSize=8, leading=10, textColor=colors.grey)
    cell = ParagraphStyle("cell", parent=ss["Normal"], fontSize=8.5, leading=11)
    key = dict(rec["key_dates"])
    rows, total = quotation_rows(rec["offer"])
    story = [Paragraph(SELLER["name"], ss["Title"]),
             Paragraph(f"{SELLER['address']} | GSTIN {SELLER['gstin']}", small), Spacer(1, 5 * mm),
             Paragraph("PURCHASE ORDER / PRODUCTION RELEASE", ss["Heading2"]),
             Table([["PO number", number, "Approved by", by],
                    ["Customer", f"{rec['customer']} ({rec['customer_id']})", "Approved on",
                     datetime.now().strftime("%d %b %Y, %H:%M")],
                    ["Site", rec["city"], "Quotation", rec["quote_number"]],
                    ["Action plan", rec["plan_number"], "Production start", key.get("Production starts", "-")]],
                   colWidths=[30 * mm, 60 * mm, 32 * mm, 48 * mm],
                   style=TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9), ("TEXTCOLOR", (0, 0), (0, -1), colors.grey),
                                     ("TEXTCOLOR", (2, 0), (2, -1), colors.grey)])),
             Spacer(1, 5 * mm)]
    t = [["Item", "Qty", "List value", "Discount", "Agreed value"]] + [[Paragraph(r[0], cell)] + r[1:] for r in rows]
    t += [["", "", "", "Contract value", rupees(total)]]
    tb = Table(t, colWidths=[78 * mm, 14 * mm, 28 * mm, 22 * mm, 30 * mm], repeatRows=1)
    tb.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0B2A6B")),
                            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                            ("ALIGN", (1, 0), (-1, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("LINEBELOW", (0, 0), (-1, -2), 0.25, colors.lightgrey),
                            ("FONTNAME", (3, -1), (-1, -1), "Helvetica-Bold")]))
    story += [tb, Spacer(1, 5 * mm), Paragraph("Release instructions", ss["Heading4"])]
    for line in [f"Manufacturing: start the build on {key.get('Production starts', 'the planned date')}.",
                 "Procurement: release vendor orders for long-lead components today.",
                 f"Quality: book the factory acceptance test before dispatch ({key.get('Dispatch from plant', '-')}).",
                 f"Logistics: plan transport for delivery at site on {key.get('Delivery at site', '-')}.",
                 f"Installation: crew ready for handover on {key.get('Handover', '-')}."]:
        story.append(Paragraph("• " + line, cell))
    story += [Spacer(1, 6 * mm), Paragraph("Fictional data, for academic demo only.", small)]
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=15 * mm,
                      bottomMargin=15 * mm, title=number, author=SELLER["name"]).build(story)
    return {"po_number": number, "po_path": str(path)}


def decide(token: str, approve: bool, by: str, reason: str = "") -> dict:
    """NG-7.2: manager's decision from the email link. Only a pending request can be decided, once."""
    rec = store.get(STORE, token)
    if not rec:
        raise KeyError("Unknown purchase order request")
    if rec["status"] != "pending":
        return rec
    msg = EmailMessage()
    msg["From"], msg["To"] = _sender(), departments_email()
    if approve:
        from app.tools.action_plan import build_action_plan, send_action_plan
        ap = build_action_plan(rec["plan_state"], rec["quote"])           # created only now, after approval
        ap_mail = send_action_plan(ap, rec["quote"])
        rec = store.update(STORE, token, plan_number=ap["number"], plan_path=ap["path"], key_dates=ap["key_dates"],
                           plan_email_status=ap_mail["status"], plan_email_path=ap_mail.get("path", ""), plan_industry=ap.get("industry", ""),
                           plan_tasks=ap.get("tasks"), plan_end=ap.get("end"))
        po = build_po_pdf(rec, by)
        key = dict(rec["key_dates"])
        msg["Subject"] = f"Purchase order {po['po_number']} approved: manufacturing starts for {rec['customer']}"
        msg.set_content("\n".join([
            f"Hello team,\n\n{by} approved purchase order {po['po_number']} for {rec['customer']} "
            f"(quotation {rec['quote_number']}). The PO is attached.\n",
            f"Manufacturing starts: {key.get('Production starts', '-')}",
            f"Dispatch from plant:  {key.get('Dispatch from plant', '-')}",
            f"Delivery at site:     {key.get('Delivery at site', '-')}",
            f"Handover:             {key.get('Handover', '-')}",
            f"\nPlease follow action plan {rec['plan_number']} for your department's tasks.",
            "\nCoolTech Agentic Deal Desk (automated message)\nFictional data, for academic demo only."]))
        msg.add_attachment(Path(po["po_path"]).read_bytes(), maintype="application", subtype="pdf",
                           filename=Path(po["po_path"]).name)
        mail = deliver(msg, po["po_number"], departments_email())
        return store.update(STORE, token, status="approved", decided_by=by, decided_at=store.now(),
                            reason=reason, po_email_status=mail["status"], **po)
    msg["Subject"] = f"Purchase order rejected for {rec['customer']} (quotation {rec['quote_number']})"
    msg.set_content(f"Hello team,\n\n{by} rejected the purchase order for {rec['customer']} "
                    f"(quotation {rec['quote_number']}).\nReason: {reason or 'not given'}\n\n"
                    "Sales: please contact the customer before any work starts.\n\n"
                    "CoolTech Agentic Deal Desk (automated message)\nFictional data, for academic demo only.")
    mail = deliver(msg, f"POREJ-{token}", departments_email())
    return store.update(STORE, token, status="rejected", decided_by=by, decided_at=store.now(),
                        reason=reason, po_email_status=mail["status"])


def requests(status: str | None = None) -> list:
    items = sorted(store.load(STORE).values(), key=lambda r: r.get("created", ""), reverse=True)
    return [r for r in items if status is None or r["status"] == status]
