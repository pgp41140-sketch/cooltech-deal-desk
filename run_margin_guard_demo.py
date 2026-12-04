"""python run_margin_guard_demo.py  — prices the Cipla deal and shows Margin Guard's verdicts."""
from app.agents.margin_guard import check_offer
from app.tools.pricing_calc import format_inr
from scenarios import cipla_buyer_ask, cipla_counter


def show(title, offer):
    v = check_offer(offer)
    print(f"\n=== {title} ===")
    for l in v["pricing"]["lines"]:
        m = "FREE (cost counted)" if l["revenue"] == 0 else f"margin {l['margin_pct']:6.1f}%"
        print(f"  {l['description'][:48]:48} {format_inr(l['revenue']):>14}  {m}")
    print(f"  TCV {format_inr(v['tcv'])} | blended margin {v['blended_margin_pct']:.1f}%")
    print(f"  DECISION: {v['decision']}")
    for f in v["findings"]:
        print(f"   - [{f['rule_id']}] {f['severity']}: {f['message']}")


if __name__ == "__main__":
    show("Buyer's ask: 22% off, Net 90", cipla_buyer_ask())
    show("Strategist counter: 10% off + free install + 3-yr AMC + 2-yr spares", cipla_counter(3))
    show("Variant: same terms with a 5-yr AMC", cipla_counter(5))
