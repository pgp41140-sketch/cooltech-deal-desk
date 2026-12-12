"""Post-deal action plan: what every department does after the buyer accepts.

Runs after the quotation is issued. All dates are computed in code from the accepted offer
(equipment lead times, payment milestones, payment terms, customer site, AMC and spares terms),
never by the LLM. Output: a PDF with key dates, a timeline chart and a task table per
department, plus an email to the operations mailbox (ACTION_PLAN_EMAIL, or PROCUREMENT_EMAIL
when that is not set). Costs and margins are never printed (POL-13.3).
"""
import os
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

from app.schemas import Offer
from app.tools import data_loader as dl
from app.tools.pricing_calc import price_offer
from app.tools.quotation import GST_PCT, SELLER, closed_on, deliver, output_dir, quotation_rows, rupees

PLANT = "Pune"
# Road transit from the Pune plant, in days (fictional planning values).
TRANSIT_DAYS = {"Pune": 1, "Mumbai": 1, "Navi Mumbai": 1, "Goa": 2, "Vadodara": 2, "Hyderabad": 2,
                "Bengaluru": 3, "Dholera": 3, "Chennai": 3, "Kochi": 4, "Gurugram": 4, "Jamshedpur": 5}
ADVANCE_DAYS = 7          # advance payment expected within 7 days of the invoice
FAT_DAYS = 3              # factory acceptance test
COMMISSION_DAYS = 3       # commissioning and performance test

# How the plan changes by customer industry (fictional planning rules). Each extra task is
# (department, task, anchor, start offset days, end offset days, note); anchors are plan milestones.
INDUSTRY = {
    "pharma": {
        "label": "Pharma (GMP)", "install_extra": 3, "commission": 5, "crew": "5 technicians, 1 supervisor, 1 validation engineer",
        "site": "Customer site ready: GMP-compliant plinths, power, chilled-water piping; QA change control approved",
        "fat": "Factory acceptance test witnessed by the customer's QA team; GMP test certificates",
        "extra": [("Quality", "Prepare the validation pack: DQ, IQ and OQ protocols for customer QA approval", "d0", 3, 14, "GMP: QA must approve before installation."),
                  ("Projects (site)", "Raise the change control with customer QA for the sterile block works", "d0", 2, 6, "No work starts without an approved change control."),
                  ("Quality", "Execute IQ / OQ at site and hand over signed qualification reports", "handover", -4, 0, "PQ is run by the customer after handover."),
                  ("Installation", "Clean-room air change and pressure cascade test with the customer's QA", "handover", -2, 0, "")]},
    "data_centre": {
        "label": "Data centre (live site)", "install_extra": 2, "commission": 6, "crew": "6 technicians, 1 supervisor (24x7 shifts)",
        "site": "Customer site ready: N+1 plinths, power and piping; live-site access and MOP approvals",
        "fat": "Factory acceptance test incl. N+1 failover simulation and test certificates",
        "extra": [("Projects (site)", "Write the Method of Procedure (MOP) for each step on the live floor; get it signed by the customer's facility team", "d0", 3, 12, "No unplanned downtime: every step needs an approved MOP."),
                  ("Installation", "Phased cut-over: one cooling unit at a time, keeping N+1 redundancy", "delivery", 2, 8, "Night shifts; the customer's NOC is on call."),
                  ("Quality", "Integrated Systems Test (IST): failover, load bank and alarm test", "handover", -3, 0, "Level 5 commissioning."),
                  ("Service & AMC", "Stock critical spares on site and set up the 4-hour response roster", "handover", -5, 0, "Matches the customer's SLA.")]},
    "hospital": {
        "label": "Hospital (patient areas)", "install_extra": 3, "commission": 4, "crew": "4 technicians, 1 supervisor (night shifts)",
        "site": "Customer site ready: plinths, power and piping; infection control plan approved by the hospital",
        "fat": "Factory acceptance test incl. HEPA filter integrity check and test certificates",
        "extra": [("Projects (site)", "Infection Control Risk Assessment (ICRA) and phased work plan with the hospital", "d0", 3, 10, "Work around operation theatre schedules."),
                  ("Installation", "Work only in night shifts in patient areas; dust barriers and negative pressure", "delivery", 1, 6, ""),
                  ("Quality", "OT air change, pressure and particle count validation (NABH records)", "handover", -3, 0, "")]},
    "retail_mall": {
        "label": "Retail mall (open to the public)", "install_extra": 2, "commission": 3, "crew": "4 technicians, 1 supervisor (night shifts)",
        "site": "Customer site ready: plinths, power and piping; mall work permits and crane slot after closing time",
        "fat": "Factory acceptance test and test certificates",
        "extra": [("Projects (site)", "Get mall management work permits and a night-time crane slot", "d0", 4, 12, "Heavy lifts only after the mall closes."),
                  ("Installation", "Night-only installation (11 pm to 7 am); noise limits and tenant notices", "delivery", 1, 4, ""),
                  ("Sales", "Agree the cut-over date with the mall before the festive peak season", "d0", 2, 5, "")]},
    "manufacturing": {
        "label": "Manufacturing plant", "install_extra": 1, "commission": 3, "crew": "4 technicians, 1 supervisor",
        "site": "Customer site ready: plinths, power, process cooling piping; plant shutdown window confirmed",
        "fat": "Factory acceptance test and test certificates",
        "extra": [("Projects (site)", "Lock the plant shutdown window with the customer's production planning", "d0", 3, 8, "Tie-in work only during the planned shutdown."),
                  ("Installation", "Hot-work and height permits; tie-in to the process cooling line during the shutdown", "delivery", 2, 5, ""),
                  ("Quality", "Process cooling load test at full production load", "handover", -2, 0, "")]},
    "food_processing": {
        "label": "Food processing (FSSAI / HACCP)", "install_extra": 1, "commission": 4, "crew": "4 technicians, 1 supervisor",
        "site": "Customer site ready: plinths, power and piping; HACCP hygiene zone access agreed",
        "fat": "Factory acceptance test; food-grade material and wash-down rating checked",
        "extra": [("Procurement", "Confirm food-grade coatings and stainless drain pans with vendors", "d0", 2, 7, ""),
                  ("Installation", "Hygiene protocol at site (HACCP zones, no glass, tool control)", "delivery", 1, 3, ""),
                  ("Quality", "Temperature mapping of the production and storage rooms", "handover", -3, 0, "Records for the FSSAI audit.")]},
    "cold_chain": {
        "label": "Cold chain warehouse", "install_extra": 2, "commission": 5, "crew": "4 technicians, 1 refrigeration engineer",
        "site": "Customer site ready: plinths, power, insulated panels; stock moved out of the work zone",
        "fat": "Factory acceptance test incl. low-temperature performance run",
        "extra": [("Projects (site)", "Plan stock transfer with the customer so chambers can be emptied in turn", "d0", 4, 10, ""),
                  ("Quality", "Pull-down test and 72-hour temperature mapping per chamber", "handover", -4, 0, ""),
                  ("Service & AMC", "Set up 24x7 remote temperature alarms and escalation contacts", "handover", -1, 0, "")]},
    "commercial_office": {
        "label": "Commercial office", "install_extra": 0, "commission": 3, "crew": "4 technicians, 1 supervisor (weekends)",
        "site": "Customer site ready: plinths, power and piping; tenant notices issued",
        "fat": "Factory acceptance test and test certificates",
        "extra": [("Installation", "Weekend shutdowns for tie-in; tenant notices one week ahead", "delivery", 1, 6, ""),
                  ("Projects (site)", "Integrate the new units with the building management system (BMS)", "handover", -4, 0, ""),
                  ("Quality", "Energy performance records for the green building (IGBC / LEED) file", "handover", -1, 1, "")]},
    "electronics": {
        "label": "Electronics plant (clean room)", "install_extra": 3, "commission": 5, "crew": "5 technicians, 1 supervisor, 1 clean-room engineer",
        "site": "Customer site ready: plinths, power and piping; clean-room gowning and ESD rules agreed",
        "fat": "Factory acceptance test incl. humidity control accuracy (+/- 2% RH)",
        "extra": [("Procurement", "Order precision humidity sensors and controls", "d0", 2, 9, ""),
                  ("Quality", "Clean-room certification: particle count, temperature and humidity stability", "handover", -4, 0, "ISO 14644 class check.")]},
    "hospitality": {
        "label": "Hotel (guests in house)", "install_extra": 1, "commission": 3, "crew": "4 technicians, 1 supervisor",
        "site": "Customer site ready: plinths, power and piping; low-occupancy work window agreed",
        "fat": "Factory acceptance test incl. noise level check",
        "extra": [("Sales", "Agree the installation window with the hotel in the low-occupancy season", "d0", 2, 5, ""),
                  ("Installation", "Quiet hours 10 pm to 8 am; guest areas screened", "delivery", 1, 5, ""),
                  ("Quality", "Guest room temperature and noise survey", "handover", -2, 0, "")]},
}
DEFAULT_INDUSTRY = {"label": "General", "install_extra": 0, "commission": COMMISSION_DAYS, "crew": "4 technicians, 1 supervisor",
                    "site": "Customer site ready: foundations, power, chilled-water piping, crane access",
                    "fat": "Factory acceptance test (FAT) and test certificates", "extra": []}


def industry_profile(industry: str) -> dict:
    return INDUSTRY.get(str(industry), DEFAULT_INDUSTRY)

DEPT_COLOURS = {"Sales": "#0B2A6B", "Finance": "#1E5BD8", "Procurement": "#2F80FF", "Projects (site)": "#5FA2FF",
                "Manufacturing": "#0E7490", "Quality": "#0891B2", "Logistics": "#F59E0B",
                "Installation": "#16A34A", "Service & AMC": "#7C3AED"}


def _workday(d: date) -> date:
    """Milestones never land on a Sunday."""
    return d + timedelta(days=1) if d.weekday() == 6 else d


def _install_days(offer: Offer) -> int:
    """3 days base + 2 per chiller / cooling tower + 1 per AHU or other unit, capped at 25."""
    eq = dl.equipment()
    days = 3
    for line in offer.equipment:
        heavy = eq.loc[line.item_id, "capacity_tr"] >= 100
        days += line.qty * (2 if heavy else 1)
    return min(days, 25)


def plan_tasks(state: dict, quote: dict, start: date | None = None) -> dict:
    """Every task with department, dates and dependency. Pure Python: the same input gives the same plan."""
    o = Offer(**state["last_sent_offer"])
    cust = dl.customer(state["customer_id"])
    eq = dl.equipment()
    deal = price_offer(o)
    d0 = start or closed_on(state)           # the plan starts the day the negotiation ended
    city = str(cust.get("city", ""))
    prof = industry_profile(cust.get("industry", ""))
    transit = TRANSIT_DAYS.get(city, 5)
    lead_weeks = max([int(eq.loc[l.item_id, "lead_time_weeks"]) for l in o.equipment] or [0])
    equip_value = sum(l.revenue for l in deal.lines if l.kind in ("equipment", "installation"))
    gst = 1 + GST_PCT / 100
    m = o.milestones
    net = o.payment_terms_days
    items = ", ".join(f"{l.qty} x {eq.loc[l.item_id, 'name']}" for l in o.equipment) or "no equipment"

    tasks = []

    def add(dept, task, s, e, depends="", detail=""):
        s, e = _workday(s), _workday(max(e, s))
        tasks.append({"dept": dept, "task": task, "start": s, "end": e, "depends": depends, "detail": detail})
        return e

    add("Sales", "Hand over the deal file (quotation, accepted terms, contacts) to Finance and Operations",
        d0, d0 + timedelta(days=1), "Deal accepted")
    inv = add("Finance", f"Raise the advance invoice ({m.advance_pct:g}% of equipment: {rupees(equip_value * m.advance_pct / 100 * gst)} incl. GST)",
              d0 + timedelta(days=1), d0 + timedelta(days=1), "Deal file")
    adv = add("Finance", "Receive the advance payment; release the order to the plant",
              inv, inv + timedelta(days=ADVANCE_DAYS), "Advance invoice",
              "Gate: production starts only after the advance is received.")
    add("Procurement", "Confirm the customer's purchase order and send the order acknowledgement",
        d0 + timedelta(days=1), d0 + timedelta(days=3), "Deal file")
    add("Procurement", "Order long-lead components (compressors, coils, fan motors) from vendors",
        d0 + timedelta(days=2), d0 + timedelta(days=7), "Customer PO")
    survey_end = add("Projects (site)", "Site survey and installation drawings shared with the customer",
                     d0 + timedelta(days=3), d0 + timedelta(days=10), "Customer PO")

    if o.equipment:
        build_days = max(lead_weeks * 7 - FAT_DAYS - 2, 7)
        build_end = add("Manufacturing", f"Build {items}", adv, adv + timedelta(days=build_days),
                        "Advance received", f"Longest lead time {lead_weeks} weeks.")
        fat_end = add("Quality", prof["fat"],
                      build_end, build_end + timedelta(days=FAT_DAYS), "Build complete")
        dispatch = fat_end + timedelta(days=1)
        add("Logistics", "Book trucks / containers, transit insurance and e-way bill",
            dispatch - timedelta(days=10), dispatch - timedelta(days=3), "Production plan",
            "Book 10 days ahead; trailer size per equipment dimensions.")
        add("Logistics", f"Pack and dispatch from the {PLANT} plant", fat_end, dispatch, "FAT passed")
        delivery = add("Logistics", f"Road transit to {city} ({transit} days) and unloading with crane / rigging",
                       dispatch, dispatch + timedelta(days=transit), "Dispatch")
        add("Projects (site)", prof["site"],
            survey_end, delivery - timedelta(days=2), "Site survey",
            "Customer responsibility; confirm in writing 1 week before dispatch.")
        due_d = delivery + timedelta(days=net)
        add("Finance", f"Raise the delivery invoice ({m.on_delivery_pct:g}%: {rupees(equip_value * m.on_delivery_pct / 100 * gst)} incl. GST), "
                       f"due {_workday(due_d):%d %b %Y} (Net {net})", delivery, delivery, "Delivery")
        inst_end = add("Installation", "Mechanical and electrical installation",
                       delivery + timedelta(days=1), delivery + timedelta(days=_install_days(o) + prof["install_extra"]),
                       "Delivery + site ready", f"Crew: {prof['crew']}.")
        handover = add("Installation", "Commissioning, performance test and handover with customer sign-off",
                       inst_end, inst_end + timedelta(days=prof["commission"]), "Installation complete")
        due_f = handover + timedelta(days=net)
        add("Finance", f"Raise the final invoice ({m.after_commissioning_pct:g}%: {rupees(equip_value * m.after_commissioning_pct / 100 * gst)} incl. GST), "
                       f"due {_workday(due_f):%d %b %Y}", handover, handover, "Handover")
        if o.free_training_days:
            add("Service & AMC", f"Operator training ({o.free_training_days} day, at no charge)",
                handover + timedelta(days=1), handover + timedelta(days=o.free_training_days), "Handover")
        warranty = 12 + o.warranty_extension_months
        add("Service & AMC", f"Start the {warranty}-month warranty and register the assets in the service system",
            handover, handover, "Handover")
    else:
        handover = d0 + timedelta(days=7)
        delivery = dispatch = None
    if o.amc:
        visits = int(dl.services().loc[{"Basic": "AMC-BASIC", "Comprehensive": "AMC-COMP", "Premium": "AMC-PREM"}[o.amc.tier], "visits_per_year"])
        add("Service & AMC", f"Activate the {o.amc.years}-year {o.amc.tier} AMC for {o.amc.tr:g} TR", handover, handover, "Handover")
        add("Service & AMC", f"First preventive maintenance visit ({visits} visits a year)",
            handover + timedelta(days=365 // visits), handover + timedelta(days=365 // visits), "AMC active")
    if o.spares_contract:
        add("Service & AMC", f"Stock the spares rate contract basket ({o.spares_contract.years} years, prices fixed)",
            handover - timedelta(days=7), handover, "Handover")

    # industry-specific steps, placed against the plan's own milestones
    anchors = {"d0": d0, "delivery": delivery, "handover": handover}
    for dept, task, anchor, a, b, note in prof["extra"]:
        if anchors.get(anchor) is not None:
            add(dept, task, anchors[anchor] + timedelta(days=a), anchors[anchor] + timedelta(days=b),
                {"d0": "Deal accepted", "delivery": "Delivery", "handover": "Handover"}[anchor], note)
    # customer-specific steps from the account record
    if str(cust.get("current_amc", "None")) not in ("None", "", "nan") and o.amc:
        add("Service & AMC", f"Merge the new units into the existing {cust['current_amc']} AMC contract "
                             f"(expires {cust.get('amc_expiry') or 'n/a'}) so there is one service schedule",
            handover - timedelta(days=5), handover, "AMC active")
    pay_days = int(cust.get("avg_days_to_pay") or 0)
    if o.equipment and pay_days > net:
        add("Finance", f"Payment follow-up: this customer pays in about {pay_days} days against Net {net}; "
                       "send reminders 7 days before each due date", delivery + timedelta(days=max(net - 7, 0)),
            delivery + timedelta(days=net), "Delivery invoice")

    tasks.sort(key=lambda t: (t["start"], t["end"]))
    key_dates = [("Deal accepted", d0), ("Advance due", adv)]
    if o.equipment:
        key_dates += [("Production starts", adv), ("Dispatch from plant", _workday(dispatch)),
                      ("Delivery at site", _workday(delivery)), ("Handover", _workday(handover))]
    if o.amc:
        key_dates.append(("AMC starts", _workday(handover)))
    return {"tasks": tasks, "key_dates": key_dates, "customer": cust["name"], "city": city,
            "industry": prof["label"], "offer": o, "rounds": state.get("round", 0),
            "closed_at": (state.get("final_summary") or {}).get("closed_at"),
            "start": d0, "end": max(t["end"] for t in tasks), "items": items, "net": net,
            "handover": _workday(handover)}


def scope_terms(plan: dict) -> list[str]:
    """The contract terms as signed in the negotiation (prices to the customer only, never costs)."""
    o = plan["offer"]
    m = o.milestones
    terms = [f"Payment terms Net {o.payment_terms_days} days"]
    if o.equipment:
        terms.append(f"milestones {m.advance_pct:g}% advance / {m.on_delivery_pct:g}% on delivery / "
                     f"{m.after_commissioning_pct:g}% after commissioning")
        terms.append(f"warranty {12 + o.warranty_extension_months} months")
    if o.amc:
        terms.append(f"{o.amc.years}-year {o.amc.tier} AMC for {o.amc.tr:g} TR")
    if o.spares_contract:
        terms.append(f"spares rate contract {o.spares_contract.years} years")
    if o.free_training_days:
        terms.append(f"{o.free_training_days} day(s) free operator training")
    return terms


def _closed_text(plan: dict) -> str:
    at = plan.get("closed_at")
    when = datetime.fromisoformat(at).strftime("%d %b %Y, %H:%M") if at else f"{plan['start']:%d %b %Y}"
    return f"Negotiation closed {when} after {plan['rounds']} round{'s' if plan['rounds'] != 1 else ''}"


def _gantt(plan: dict, width: float) -> Drawing:
    # long-tail items (e.g. the first AMC visit months later) stay in the tables, not the chart
    limit = plan["handover"] + timedelta(days=21)
    tasks = [t for t in plan["tasks"] if t["start"] <= limit]
    row_h, label_w, top = 13, 235, 18
    h = top + row_h * len(tasks) + 10
    d = Drawing(width, h)
    span = max((max(t["end"] for t in tasks) - plan["start"]).days + 1, 1)
    chart_w = width - label_w - 10
    x = lambda dt: label_w + chart_w * (dt - plan["start"]).days / span
    weeks = span // 7 + 1
    for w in range(weeks + 1):
        xx = label_w + chart_w * min(w * 7, span) / span
        d.add(Line(xx, 6, xx, h - top + 4, strokeColor=colors.HexColor("#E2E8F0"), strokeWidth=0.5))
        if w % max(1, weeks // 12) == 0 and (w * 7 <= span - 4 or w == 0):
            d.add(String(xx, h - 10, f"W{w}", fontName="Helvetica", fontSize=6.5, fillColor=colors.HexColor("#64748B"), textAnchor="middle"))
    for i, t in enumerate(tasks):
        y = h - top - (i + 1) * row_h
        label = t["dept"] + ": " + t["task"]
        label = label if len(label) <= 62 else label[:60] + "..."
        d.add(String(0, y + 3, label, fontName="Helvetica", fontSize=6.5, fillColor=colors.HexColor("#0A1F44")))
        x0, x1 = x(t["start"]), x(t["end"] + timedelta(days=1))
        d.add(Rect(x0, y + 1, max(x1 - x0, 2.5), row_h - 4, fillColor=colors.HexColor(DEPT_COLOURS[t["dept"]]),
                   strokeColor=None, rx=2, ry=2))
    return d


def build_action_plan(state: dict, quote: dict, start: date | None = None) -> dict:
    plan = plan_tasks(state, quote, start)
    number = quote["number"].replace("QT-", "AP-")
    path = output_dir() / "action_plans" / f"{number}.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)

    ss = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=ss["Normal"], fontSize=8, leading=10, textColor=colors.grey)
    cell = ParagraphStyle("cell", parent=ss["Normal"], fontSize=8, leading=10)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=colors.HexColor("#0B2A6B"))
    page_w = landscape(A4)[0] - 30 * mm
    story = [
        Paragraph(f"Post-deal action plan: {plan['customer']}", ss["Title"]),
        Paragraph(f"{SELLER['name']} | Plan {number} | Quotation {quote['number']} | Site: {plan['city']} | "
                  f"Industry: {plan['industry']} | {_closed_text(plan)}", small),
        Spacer(1, 3 * mm),
        Paragraph("Final negotiated scope", h2),
    ]
    rows, tcv = quotation_rows(plan["offer"].model_dump())
    sc = [["Item (as accepted)", "Qty", "List value", "Discount", "Agreed value"]]
    sc += [[Paragraph(r[0], cell)] + r[1:] for r in rows]
    sc += [["", "", "", "Contract value", rupees(tcv)]]
    st = Table(sc, colWidths=[page_w * 0.52, page_w * 0.08, page_w * 0.14, page_w * 0.11, page_w * 0.15], repeatRows=1)
    st.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0B2A6B")),
                            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTSIZE", (0, 0), (-1, -1), 8),
                            ("ALIGN", (1, 0), (-1, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("LINEBELOW", (0, 0), (-1, -2), 0.25, colors.HexColor("#CBD5E1")),
                            ("FONTNAME", (3, -1), (-1, -1), "Helvetica-Bold")]))
    story += [st, Spacer(1, 2 * mm),
              Paragraph("<b>Terms signed:</b> " + "; ".join(scope_terms(plan)) + ". "
                        f"Plan runs {plan['start']:%d %b %Y} to {plan['end']:%d %b %Y} "
                        f"({(plan['end'] - plan['start']).days} days).", cell),
              Spacer(1, 4 * mm), Paragraph("Key dates", h2)]
    kd = Table([[k for k, _ in plan["key_dates"]], [f"{v:%d %b %Y}" for _, v in plan["key_dates"]]],
               colWidths=[page_w / len(plan["key_dates"])] * len(plan["key_dates"]))
    kd.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EAF2FF")),
                            ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#3D5A86")),
                            ("FONTSIZE", (0, 0), (-1, 0), 7.5), ("FONTSIZE", (0, 1), (-1, 1), 10),
                            ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"), ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#BFD9F7")),
                            ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#BFD9F7"))]))
    story += [kd, PageBreak(), Paragraph("Timeline to handover (weeks from the day the negotiation closed)", h2),
              _gantt(plan, page_w)]
    legend = "  ".join(f'<font color="{c}">■</font> {d}' for d, c in DEPT_COLOURS.items()
                       if any(t["dept"] == d for t in plan["tasks"]))
    story += [Paragraph(legend, small), PageBreak(), Paragraph("What each department does next", h2)]
    for dept in DEPT_COLOURS:
        rows = [t for t in plan["tasks"] if t["dept"] == dept]
        if not rows:
            continue
        table = [["Task", "Start", "End", "Depends on", "Notes"]]
        table += [[Paragraph(t["task"], cell), f"{t['start']:%d %b}", f"{t['end']:%d %b}",
                   Paragraph(t["depends"], cell), Paragraph(t["detail"], cell)] for t in rows]
        tb = Table(table, colWidths=[page_w * 0.42, page_w * 0.08, page_w * 0.08, page_w * 0.16, page_w * 0.26], repeatRows=1)
        tb.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(DEPT_COLOURS[dept])),
                                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTSIZE", (0, 0), (-1, -1), 8),
                                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#CBD5E1"))]))
        story.append(KeepTogether([Paragraph(f"<b>{dept}</b>", ss["Heading4"]), tb, Spacer(1, 3 * mm)]))
    story += [Spacer(1, 4 * mm),
              Paragraph("Dates are planning estimates from standard lead times and transit days; the plant confirms "
                        "the production slot on receipt of the advance. Fictional data, for academic demo only.", small)]
    SimpleDocTemplate(str(path), pagesize=landscape(A4), leftMargin=15 * mm, rightMargin=15 * mm,
                      topMargin=12 * mm, bottomMargin=12 * mm, title=number, author=SELLER["name"]).build(story)
    return {"number": number, "path": str(path), "customer": plan["customer"],
            "industry": plan["industry"], "closed": _closed_text(plan),
            "key_dates": [(k, f"{v:%d %b %Y}") for k, v in plan["key_dates"]],
            "tasks": len(plan["tasks"]), "end": f"{plan['end']:%d %b %Y}", "_plan": plan}


def send_action_plan(ap: dict, quote: dict) -> dict:
    """Email the action plan PDF to the operations mailbox (same address as procurement unless set)."""
    to = os.getenv("ACTION_PLAN_EMAIL") or _procurement_email()
    sender = os.getenv("MAIL_FROM") or os.getenv("SMTP_USER") or SELLER["email"]
    plan = ap["_plan"]
    msg = EmailMessage()
    msg["Subject"] = f"Action plan {ap['number']}: next steps for {ap['customer']} (quotation {quote['number']})"
    msg["From"], msg["To"] = sender, to
    lines = [f"Hello team,\n\n{ap['customer']} has accepted our offer (quotation {quote['number']}). "
             "Here is what each department needs to do next. The full plan with the timeline is attached.\n",
             f"{_closed_text(plan)}. Industry: {plan['industry']}.\n",
             "FINAL NEGOTIATED SCOPE"]
    rows, tcv = quotation_rows(plan["offer"].model_dump())
    lines += [f"  - {r[0]} x {r[1]}: {r[4]}" for r in rows]
    lines += [f"  Contract value: {rupees(tcv)} (excl. GST)", "  Terms: " + "; ".join(scope_terms(plan)), "", "KEY DATES"]
    lines += [f"  {k}: {v}" for k, v in ap["key_dates"]]
    for dept in DEPT_COLOURS:
        rows = [t for t in plan["tasks"] if t["dept"] == dept]
        if rows:
            lines.append(f"\n{dept.upper()}")
            lines += [f"  - {t['task']} ({t['start']:%d %b} to {t['end']:%d %b})" for t in rows]
    lines.append("\nCoolTech Agentic Deal Desk (automated message)\nFictional data, for academic demo only.")
    msg.set_content("\n".join(lines))
    msg.add_attachment(Path(ap["path"]).read_bytes(), maintype="application", subtype="pdf",
                       filename=Path(ap["path"]).name)
    return deliver(msg, ap["number"], to)


def public(ap: dict) -> dict:
    """The plan summary kept in the graph state (no date objects)."""
    return {k: v for k, v in ap.items() if k != "_plan"}


def _procurement_email() -> str:
    from app.tools.quotation import procurement_email
    return procurement_email()
