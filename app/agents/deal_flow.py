"""Send Offer, Human Approval and Close Deal nodes."""
from datetime import datetime

from langgraph.types import interrupt

from app import guardrails as G

from app.tools.pricing_calc import format_inr, price_offer
from app.schemas import Offer
from app.tools.data_loader import plain


def _round_updates(state: dict) -> dict:
    """Round counter (the manager review after round 4 is in manager_review_node)."""
    r = state.get("round", 0) + 1
    return {"round": r, "status": "negotiating", "audit_log": []}


def send_offer_node(state: dict) -> dict:
    offer = state["proposed_offer"]
    out = _round_updates(state)
    out["audit_log"].insert(0, {"agent": "orchestrator", "event": "offer_sent", "round": out["round"]})
    out.update({
        "messages": [{"role": "cooltech", "agent": "strategist", "text": state["draft_message"]}],
        "last_sent_offer": offer,
        "offer_history": [{"offer": offer, "margin_check": {k: state["margin_check"][k] for k in
                                                            ("decision", "tcv", "blended_margin_pct", "rule_ids")}}],
    })
    return out


def send_message_node(state: dict) -> dict:
    """NG-1.4/1.5: a reply with no new offer (holding message or clarifying question). Never an ending."""
    out = _round_updates(state)
    out["audit_log"].insert(0, {"agent": "orchestrator", "event": "message_sent", "round": out["round"]})
    out["messages"] = [{"role": "cooltech", "agent": "strategist", "text": state["draft_message"]}]
    return out


def human_approval_node(state: dict) -> dict:
    """Pauses the graph (LangGraph interrupt) until a manager approves or rejects.

    Resume with: graph.invoke(Command(resume={"approved": True, "by": "Priya (Sales Head)"}), config)
    For unattended runs, set state["auto_manager"] = "approve" or "reject".
    """
    mc = state["margin_check"]
    if mc["decision"] == "BLOCK":   # Strategist failed 3 times: hold the last approved offer (NG-1.5)
        count = state.get("hold_count", 0)
        return {"human_decision": {"approved": False, "by": "system", "note": "Repeated policy blocks"},
                "status": "negotiating", "draft_message": G.hold_message(state, "policy_block", count),
                "hold_count": count + 1,
                "audit_log": [{"agent": "human_approval", "event": "handed_to_manager", "rule_ids": mc["rule_ids"]},
                              G.audit("hold", "NG-1.5", "repeated policy blocks; last approved offer stays "
                                                        "on the table and the buyer is asked a question")]}
    line, facts = _offer_summary(state, state["proposed_offer"])
    request = {
        "type": "approval_request",
        "customer_id": state["customer_id"],
        "summary": ("Finance approval needed: the buyer asked for longer credit. " if any(
            f["rule_id"] == "POL-7.3" and f["severity"] == "escalate" for f in mc["findings"]) else "") + mc["summary"],
        "offer_line": line, "tcv": mc["tcv"], "discount_pct": facts["discount_pct"],
        "rounds": state.get("round", 0),
        "buyer_said": next((m["text"] for m in reversed(state.get("messages", [])) if m["role"] == "buyer"), ""),
        "reasons": [f for f in mc["findings"] if f["severity"] == "escalate"],
        "citations": mc["citations"],
        "draft_message": state.get("draft_message"),
    }
    auto = state.get("auto_manager")
    decision = {"approved": auto == "approve", "by": "auto_manager"} if auto else interrupt(request)
    if not isinstance(decision, dict):      # anything but a clear approval counts as "not approved"
        decision = {"approved": False, "by": "manager"}
    approved = bool(decision.get("approved"))
    out = {
        "human_decision": decision,
        "status": "approved_by_manager" if approved else "negotiating",
        "audit_log": [{"agent": "human_approval", "event": "APPROVED" if approved else "REJECTED",
                       "by": decision.get("by", "manager"), "rule_ids": mc["rule_ids"],
                       "summary": f"by {decision.get('by', 'manager')}"}],
    }
    esc = [f["rule_id"] for f in mc["findings"] if f["severity"] == "escalate"]
    if approved:       # e.g. Finance approved Net 60: don't ask again for the same rule in later rounds
        out["approved_escalations"] = sorted(set(state.get("approved_escalations") or []) | set(esc))
    if not approved:   # NG-1.4: a rejection does not end the deal; we tell the buyer and keep going
        count = state.get("hold_count", 0)
        reason = "finance_rejected" if "POL-7.3" in esc else "manager_rejected"
        out.update({"manager_rejected": state.get("manager_rejected", 0) + 1, "hold_count": count + 1,
                    "draft_message": G.hold_message(state, reason, count)})
        out["audit_log"].append(G.audit("hold", "NG-1.4", "manager rejected; negotiation continues and the "
                                                          "next offer will be revised"))
    return out


def _offer_summary(state: dict, offer: dict) -> tuple[str, dict]:
    from app.agents import strategist as S
    o = Offer(**offer)
    facts = S.describe({"label": "final", "offer": offer,
                        "discount_pct": o.equipment[0].discount_pct if o.equipment else 0})
    return S.package_line(facts), facts


def manager_review_node(state: dict) -> dict:
    """POL-13.2 / POL-1.2: the manager approves the FINAL NEGOTIATED offer (the one actually on the table).

    reason "round_limit": 4 rounds without agreement -> approve the last offer as our final offer.
    reason "deal_size":   the buyer accepted a deal above ₹1 crore -> approve that exact accepted value.
    """
    from app.agents.margin_guard import check_offer
    from app.tools.rag import get_policy_rag
    offer = state["last_sent_offer"]
    reason = "deal_size" if state.get("buyer_action") == "accept" else "round_limit"
    verdict = check_offer(Offer(**offer))
    line, facts = _offer_summary(state, offer)
    last_buyer = next((m["text"] for m in reversed(state.get("messages", [])) if m["role"] == "buyer"), "")
    rule = "POL-1.2" if reason == "deal_size" else "POL-13.2"
    headline = (f"The buyer ACCEPTED a deal of {format_inr(verdict['tcv'])} (above ₹1 crore). Approve to close it "
                f"and issue the quotation." if reason == "deal_size" else
                ("The agent has reached its maximum and stated the final price, but the buyer has not accepted. "
                 if state.get("final_price_stated") and state.get("round", 0) < G.MANAGER_NOTIFY_ROUND else
                 f"{state.get('round', 0)} rounds without agreement. ")
                + f"Approve this final negotiated offer "
                f"({format_inr(verdict['tcv'])}) to send it to the buyer as our manager-approved final offer.")
    request = {"type": "approval_request", "reason": reason, "customer_id": state["customer_id"],
               "summary": headline, "offer_line": line, "buyer_said": last_buyer,
               "tcv": verdict["tcv"], "blended_margin_pct": verdict["blended_margin_pct"],
               "discount_pct": facts["discount_pct"], "rounds": state.get("round", 0),
               "reasons": [{"rule_id": rule, "severity": "escalate", "message": headline}],
               "citations": get_policy_rag().cite([rule])}
    request = plain(request)
    auto = state.get("auto_manager")
    decision = {"approved": auto == "approve", "by": "auto_manager"} if auto else interrupt(request)
    if not isinstance(decision, dict):      # anything but a clear approval counts as "not approved"
        decision = {"approved": False, "by": "manager"}
    approved = bool(decision.get("approved"))
    by = decision.get("by", "manager")
    out = {"human_decision": {**decision, "reason": reason}, "manager_reviewed": True, "manager_notified": True,
           "audit_log": [{"agent": "human_approval", "event": "APPROVED" if approved else "REJECTED", "by": by,
                          "rule_ids": [rule], "summary": f"{'Approved' if approved else 'Rejected'} by {by}: "
                          f"final negotiated offer {facts['discount_pct']:g}% off, TCV {format_inr(verdict['tcv'])}"}]}
    name = (state.get("customer_profile") or {}).get("name", "there")
    if approved:
        out.update({"final_approved": True, "status": "approved_by_manager"})
        if reason == "round_limit":
            out["draft_message"] = (
                f"Thank you for your patience, {name}. I took your request to our Sales Head, who has approved "
                f"this package as our final offer:\n{line}\n"
                f"Altogether you save {format_inr(facts['total_saving'])} against list prices"
                + (f", plus free services worth {format_inr(facts['free_worth'])}." if facts["free_worth"] else ".")
                + "\nShall we go ahead? I will send you the formal quotation as soon as you confirm.")
    else:
        count = state.get("hold_count", 0)
        out.update({"manager_rejected": state.get("manager_rejected", 0) + 1, "status": "negotiating",
                    "hold_count": count + 1, "draft_message": G.hold_message(state, "manager_rejected", count)})
        out["audit_log"].append(G.audit("hold", "NG-1.4", "manager did not approve the final offer; "
                                                          "negotiation continues"))
    return plain(out)


def route_after_manager_review(state: dict) -> str:
    approved = state["human_decision"].get("approved")
    if state["human_decision"].get("reason") == "deal_size":
        return "close_deal" if approved else "send_message"
    return "send_message" if approved else "input_guard"


def route_after_human(state: dict) -> str:
    return "send_offer" if state["human_decision"].get("approved") else "send_message"


def close_deal_node(state: dict) -> dict:
    closed, _ = G.can_close(state)
    status = "won" if closed else "open"     # NG-1.1 / NG-1.8: never "lost"; unattended cap leaves it open
    offer = state.get("last_sent_offer")
    req = state.get("buyer_request") or {}
    summary = {"status": status, "rounds": state.get("round", 0),
               "injections_blocked": state.get("injection_count", 0),
               "escalations": sum(1 for e in state.get("audit_log", []) if e["agent"] == "human_approval"),
               # the moment the negotiation ended: the quotation and action plan are dated from here
               "closed_at": datetime.now().isoformat(timespec="seconds")}
    if offer:
        deal = price_offer(Offer(**offer))
        eq_list = deal.equipment_list_value
        final_disc = offer["equipment"][0]["discount_pct"] if offer.get("equipment") else 0
        asked = req.get("requested_discount_pct") or 0
        opening = next((e for e in state.get("audit_log", []) if e["agent"] == "parser"), None)
        recurring = sum(l.revenue for l in deal.lines if l.kind in ("amc", "spares"))
        summary.update({
            "final_terms": offer,
            "tcv": round(deal.tcv), "blended_margin_pct": round(deal.blended_margin_pct, 2),
            "final_equipment_discount_pct": final_disc,
            "recurring_revenue_locked": round(recurring),
            "text": (f"{status.upper()} after {summary['rounds']} round{'s' if summary['rounds'] != 1 else ''}. Final: {final_disc:g}% off equipment, "
                     f"TCV {format_inr(deal.tcv)}, blended margin {deal.blended_margin_pct:.1f}%, "
                     f"{format_inr(recurring)} of AMC and spares revenue locked in. "
                     f"Injection attempts blocked: {summary['injections_blocked']}."),
        })
    else:
        summary["text"] = f"{status.upper()} after {summary['rounds']} rounds with no offer accepted."
    if status == "open":
        summary["text"] = summary["text"].replace("Final:", "Last offer:") + (
            " Still OPEN: the buyer has not accepted, so the deal is not closed (NG-1.1). "
            "The final offer went to a sales manager after round 4 (POL-13.2), who continues the negotiation.")
    summary = plain(summary)
    return {"status": status, "final_summary": summary,
            "audit_log": [{"agent": "close_deal", "event": status, "summary": summary["text"]}]}
