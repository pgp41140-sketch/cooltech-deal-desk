"""The policy RAG adapts on its own: new plain-English rules, edits and removals are picked up live."""
import time

from app.tools import rag as R


def _rag(tmp_path, monkeypatch):
    monkeypatch.setenv("COOLTECH_POLICY_UPDATES_DIR", str(tmp_path / "upd"))
    return R.PolicyRAG(embeddings="hash")


def test_base_policy_keeps_its_codes(tmp_path, monkeypatch):
    rag = _rag(tmp_path, monkeypatch)
    assert rag.get_rule("POL-2.1") and len(rag.chunks) >= 47
    assert rag.added_rules() == []


def test_plain_english_update_is_found_without_codes(tmp_path, monkeypatch):
    rag = _rag(tmp_path, monkeypatch)
    p = R.save_policy_update("- Free delivery within 200 km for orders above 20 lakh.\n"
                             "Data centre buyers get a two hour response time on Premium AMC.",
                             "tester", "Delivery")
    rag._checked = 0
    hits = rag.search("can you deliver free of charge within 200 km", k=3)
    assert any("Free delivery" in h["text"] for h in hits)
    ids = [c.rule_id for c in rag.added_rules()]
    assert len(ids) == 2 and all(i.startswith(R.update_prefix(p)) for i in ids)


def test_edit_and_remove_refresh_the_index(tmp_path, monkeypatch):
    rag = _rag(tmp_path, monkeypatch)
    p = R.save_policy_update("- Free delivery within 200 km.", "tester", "Delivery")
    rag._checked = 0
    rid = rag.added_rules()[0].rule_id
    time.sleep(0.01)
    p.write_text("## Delivery\n\n- Free delivery within 500 km.\n", encoding="utf-8")
    rag._checked = 0
    assert "500 km" in rag.get_rule(rid).text
    p.unlink()
    rag._checked = 0
    assert rag.get_rule(rid) is None
    assert rid not in rag.collection.get()["ids"]


def test_update_can_override_a_coded_rule(tmp_path, monkeypatch):
    rag = _rag(tmp_path, monkeypatch)
    R.save_policy_update("- **POL-6.3** Free training is up to 2 days on deals of 50 lakh or more.", "t", "Training")
    rag._checked = 0
    assert "2 days" in rag.get_rule("POL-6.3").text


def test_demo_inbox_receives_all_company_mail(monkeypatch):
    from app.tools import purchase_order as PO, quotation as Q
    for k in ("PROCUREMENT_EMAIL", "MANAGER_EMAIL", "ACTION_PLAN_EMAIL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DEMO_EMAIL", "demo@example.com")
    assert Q.procurement_email() == PO.manager_email() == PO.departments_email() == "demo@example.com"
    monkeypatch.setenv("MANAGER_EMAIL", "boss@example.com")
    assert PO.manager_email() == "boss@example.com"
