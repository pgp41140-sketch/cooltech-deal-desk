from app.agents import margin_guard as mg
from app.simulator import fairness, kpis, policy, run_deal, run_portfolio

IDS = ["C001", "C003", "C004", "C009", "C002"]


def test_portfolio_kpis_and_policy_restored():
    df = run_portfolio(customer_ids=IDS)
    k = kpis(df)
    assert k["deals"] == 5 and k["won"] >= 3
    assert k["avg_given_pct"] <= k["avg_asked_pct"]
    assert (df[df.status == "won"].blended_margin_pct >= 22).all()
    assert mg.BLENDED_MIN == 22.0 and mg.DISCOUNT_LIMITS[3][0] == 10.0   # what-if undone


def test_stricter_policy_never_lowers_margin():
    base, strict = run_portfolio(customer_ids=IDS), run_portfolio(blended_min=26, customer_ids=IDS)
    won = strict[strict.status == "won"]
    assert (won.blended_margin_pct >= 26).all()
    assert kpis(strict)["won"] <= kpis(base)["won"]


def test_policy_context_forces_offline_llm():
    from app import llm
    with policy():
        assert llm.model_name() == "offline"
    assert llm.FORCE_OFFLINE is False


def test_fairness_table():
    f = fairness(run_portfolio(customer_ids=IDS))
    assert set(f.columns) >= {"tier", "spread", "flag"}


def test_slow_price_buyer_does_not_get_a_big_discount():
    r = run_deal("C004")   # Grand Arcade: slow payer, price-driven, high churn
    assert r["status"] == "open" or r["final_discount_pct"] <= 3     # never "lost" (NG-1.1)
