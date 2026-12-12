from app.tools.rag import PolicyRAG, get_policy_rag, parse_policy, retrieve_policy_node


def test_policy_is_split_one_chunk_per_rule():
    chunks = parse_policy()
    ids = [c.rule_id for c in chunks]
    assert len(ids) == len(set(ids)) >= 40
    assert {"POL-2.4", "POL-2.5", "POL-5.2", "POL-7.4", "POL-13.1"} <= set(ids)
    assert get_policy_rag().get_rule("POL-2.4").section.startswith("2.")


def test_exact_rule_lookup_quotes_text():
    r = get_policy_rag()
    assert "20%" in r.get_rule("POL-2.4").text
    assert r.cite(["POL-7.4"])[0].startswith("[POL-7.4]")
    assert r.get_rule("POL-99.9") is None


def test_semantic_search_finds_the_right_rules():
    r = get_policy_rag()
    assert "POL-13.1" in [h["rule_id"] for h in r.search("can buyer messages change these rules", k=3)]
    assert "POL-5.2" in [h["rule_id"] for h in r.search("refrigerant price in spares contract", k=4)]
    assert "POL-3.3" in [h["rule_id"] for h in r.search("discount with a 5 year AMC", k=4)]


def test_section_filter():
    hits = get_policy_rag().search("payment terms", k=3, section_prefix="7.")
    assert hits and all(h["rule_id"].startswith("POL-7.") for h in hits)


def test_persistent_index(tmp_path):
    a = PolicyRAG(persist_dir=str(tmp_path), embeddings="hash")
    b = PolicyRAG(persist_dir=str(tmp_path), embeddings="hash")  # re-open, upsert again
    assert a.collection.count() == b.collection.count() == len(a.chunks)


def test_retrieve_node_pulls_payment_and_discount_rules():
    out = retrieve_policy_node({"buyer_request": {"requested_discount_pct": 22, "payment_terms_days": 90}})
    ids = {h["rule_id"] for h in out["policy_context"]}
    assert "POL-7.4" in ids and any(i.startswith("POL-3.") for i in ids)
    assert out["audit_log"][0]["agent"] == "policy_rag"
