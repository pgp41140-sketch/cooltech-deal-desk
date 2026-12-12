"""Lead Generation Agent: turns a website visitor into a negotiation.

1. A visitor fills in the quote form on the CoolTech website (ui/views/site.py).
2. Their company is registered as a prospect account (or matched to an existing customer).
3. The LLM writes a short personal invitation (template if offline or if the draft breaks a rule:
   no prices, discounts or links from the LLM).
4. Code adds the personal negotiation link (APP_URL/?invite=<token>) and emails it to the visitor.
5. The visitor clicks the link and negotiates live with the agents (ui/views/portal.py).
"""
import csv
import html
import os
import re
from email.message import EmailMessage
from typing import Optional

from pydantic import BaseModel

from app.llm import load_prompt, structured_call
from app.tools import data_loader as dl
from app.tools import portal_store as store
from app.tools.quotation import SELLER, deliver

EMAIL_RX = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
INDUSTRIES = {"pharma": "Pharma", "data_centre": "Data centre", "hospital": "Hospital", "manufacturing": "Manufacturing",
              "food_processing": "Food processing", "cold_chain": "Cold chain", "commercial_office": "Commercial office",
              "retail_mall": "Retail mall", "hospitality": "Hotel", "electronics": "Electronics"}
CITIES = ["Pune", "Mumbai", "Navi Mumbai", "Goa", "Vadodara", "Hyderabad", "Bengaluru", "Dholera", "Chennai", "Kochi",
          "Gurugram", "Jamshedpur"]
PRIMARY_VALUE = {"pharma": "uptime", "data_centre": "uptime", "hospital": "uptime", "electronics": "uptime",
                 "cold_chain": "uptime", "manufacturing": "price", "food_processing": "price", "retail_mall": "price",
                 "commercial_office": "payment_terms", "hospitality": "support"}
WHY = {"uptime": "keeping critical cooling running around the clock", "price": "keeping running costs low",
       "payment_terms": "comfortable payment milestones", "support": "dependable service and quick response"}


class LeadEmail(BaseModel):
    subject: str
    body: str


def register_prospect(company: str, industry: str, city: str) -> str:
    """Existing customer with the same name -> its id; otherwise a new prospect account P001, P002, ..."""
    cust = dl.customers()
    match = cust.index[cust["name"].str.lower().str.strip() == company.lower().strip()]
    if len(match):
        return str(match[0])
    path = dl.prospects_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = list(dl._load("customers.csv").columns)
    n = sum(1 for c in cust.index if str(c).startswith("P")) + 1
    cid = f"P{n:03d}"
    row = {c: "" for c in cols}
    row.update({"customer_id": cid, "name": company.strip(), "industry": industry, "city": city,
                "years_as_customer": 0, "installed_base_tr": 0, "installed_equipment": "none", "current_amc": "None",
                "amc_tr": 0, "amc_expiry": "", "annual_spares_spend": 0, "equipment_revenue_last_3y": 0,
                "orders_last_3y": 0, "payment_behaviour": "average", "avg_days_to_pay": 45, "churn_risk": "medium",
                "primary_value": PRIMARY_VALUE.get(industry, "price"), "notes": "New lead from the website"})
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        if new:
            w.writeheader()
        w.writerow(row)
    return cid


def _template(first: str, company: str, industry: str) -> LeadEmail:
    value = WHY[PRIMARY_VALUE.get(industry, "price")]
    return LeadEmail(
        subject=f"{first}, negotiate your cooling package with CoolTech online",
        body=(f"Dear {first},\n\nThank you for visiting CoolTech Engineering. For {company}, we know {value} matters "
              "most, and we would love to put together the right package of equipment, installation and AMC for you.\n\n"
              "You can now negotiate with our AI Deal Desk online: tell it what you need, discuss price, payment terms "
              "and service, and receive a formal quotation the moment you agree.\n\n"
              "Warm regards,\nCoolTech Sales Team"))


def _safe(draft: Optional[LeadEmail]) -> bool:
    """NG-7.1: the LLM may not promise numbers, discounts or add links (the system adds the only link)."""
    if not draft or not draft.body.strip() or len(draft.body) > 1500:
        return False
    return not re.search(r"%|₹|\brs\.?\s*\d|\bdiscount\b|\bnet\s*\d|https?://|www\.", draft.body + draft.subject, re.I)


def _send(to: str, subject: str, body: str, link: str, ref: str) -> dict:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.getenv("MAIL_FROM") or os.getenv("SMTP_USER") or SELLER["email"]
    msg["To"] = to
    msg.set_content(body.rstrip() + f"\n\nStart your negotiation here:\n{link}\n\n"
                    "This link is personal to you. Fictional company, for an academic demo only.")
    paras = "".join(f'<p style="margin:0 0 12px;">{html.escape(p).replace(chr(10), "<br>")}</p>'
                    for p in body.strip().split("\n\n"))
    msg.add_alternative(f"""<!DOCTYPE html><html><body style="margin:0;background:#eef3fb;font-family:Arial,sans-serif;">
<table width="100%" cellpadding="0" cellspacing="0" style="padding:24px 0;"><tr><td align="center">
<table width="560" cellpadding="0" cellspacing="0" style="background:#fff;border-radius:12px;overflow:hidden;">
<tr><td style="background:#0B2A6B;color:#fff;padding:20px 28px;font-size:20px;font-weight:700;">&#10052; CoolTech Engineering</td></tr>
<tr><td style="padding:24px 28px;color:#0f172a;font-size:15px;line-height:1.5;">{paras}
<p style="text-align:center;margin:24px 0;"><a href="{html.escape(link)}" target="_blank" style="display:inline-block;
background:#1E5BD8;color:#fff;text-decoration:none;font-weight:700;font-size:16px;padding:14px 34px;border-radius:8px;">
&#129309; Start negotiating</a></p>
<p style="color:#64748b;font-size:12px;text-align:center;margin:0;">This button is personal to you.</p></td></tr>
<tr><td style="background:#f1f5f9;color:#64748b;font-size:11px;padding:12px 28px;">Fictional company, for an academic demo only.</td></tr>
</table></td></tr></table></body></html>""", subtype="html")
    return deliver(msg, ref, to)


def resend_invite(token: str) -> dict:
    """Email an existing personal negotiation link again (after the buyer logs in on the website)."""
    rec = store.get("invites", token)
    if not rec:
        raise ValueError("We could not find your negotiation. Please sign up again.")
    first = rec["name"].split()[0].title()
    result = _send(rec["email"], "Your CoolTech negotiation link",
                   f"Hello {first},\n\nWelcome back to CoolTech Engineering. Your personal negotiation with our "
                   "AI Deal Desk is waiting for you, and you can pick up where you left off.\n\n"
                   "Regards,\nCoolTech Engineering Sales", rec["link"], f"LEAD-{token}-{store.new_token()[:4]}")
    store.update("invites", token, email_status=result["status"], last_email=store.now())
    return {**rec, "email": result}


def lead_gen_agent(name: str, email: str, company: str, industry: str, city: str, need: str = "") -> dict:
    """Register the visitor, write the invitation and email the personal negotiation link."""
    if not EMAIL_RX.match(email or ""):
        raise ValueError("Please enter a valid email address.")
    if not (name or "").strip():
        raise ValueError("Please enter your name.")
    company = (company or "").strip() or name.strip()
    customer_id = register_prospect(company, industry, city)
    token = store.new_token()
    link = f"{store.app_url()}/?invite={token}"
    first = name.strip().split()[0].title()
    draft = structured_call(LeadEmail, load_prompt("lead_gen"),
                            f"Visitor: {name} ({email}), {company}, industry {INDUSTRIES.get(industry, industry)}, "
                            f"site in {city}. What they need: {need or 'not specified'}")
    method = "llm" if _safe(draft) else "template"
    mail = draft if method == "llm" else _template(first, company.strip(), industry)

    result = _send(email, mail.subject, mail.body, link, f"LEAD-{token}")
    record = {"token": token, "name": name.strip(), "email": email.strip(), "company": company.strip(),
              "industry": industry, "city": city, "need": need, "customer_id": customer_id, "link": link,
              "created": store.now(), "email_status": result["status"], "method": method,
              "thread_id": f"invite-{token}", "status": "invited"}
    store.put("invites", token, record)
    return {**record, "email": result}
