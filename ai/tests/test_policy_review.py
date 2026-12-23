"""現在の値との比較と、1誌分の処理のテスト。通信はしない。"""
import pytest

import policy_review as pr
from ai_extractor import Extraction, ExtractionError, ExtractionSetupError

ROW = {"Journal_ID": "J1", "Journal_Title": "誌", "Policy_URL": "https://example.org/p"}


def accepted(**values):
    return {f: {"value": v, "evidence": "根拠"} for f, v in values.items()}


def statuses(row, proposals):
    return {i["field"]: i["status"] for i in pr.compare(row, proposals)}


@pytest.mark.parametrize("field,column,current,proposed,expected", [
    ("Accepted_Archivability", None, "", "OK", "追加"),
    ("Accepted_Archivability", None, "不可", "OK", "変更"),
    ("Accepted_Archivability", None, "ok", "OK", "一致"),
    ("Accepted_Archivability", None, "OK", None, "空欄候補"),
    ("Accepted_Embargo_General", "Accepted_Embargo_General(months)", "6", "6", "一致"),
    ("Accepted_Embargo_General", "Accepted_Embargo_General(months)", "12", "6", "変更"),
    ("Accepted_Terms_Notes", None, "学会の備考", "AIの備考", "参考"),
    ("Accepted_Terms_Notes", None, "同じ備考", "同じ備考", "一致"),
    ("Accepted_Licence", None, "CC BY", "独自ライセンス", "参考"),
    ("Accepted_Licence", None, "独自ライセンス", "CC BY", "変更"),
])
def test_status(field, column, current, proposed, expected):
    row = {column or field: current, "Applicability": "OK"}
    proposals = accepted(**{field: proposed}) if proposed else {}
    assert statuses(row, proposals) == {field: expected}


def test_no_item_ever_proposes_a_blank_over_an_existing_value():
    row = {pr.scpj_column(f): "OK" for f in pr.SUPPLEMENT_FIELDS} | {"Applicability": "OK"}
    items = pr.compare(row, {})
    assert len(items) == 35
    assert all(i["status"] == "空欄候補" and i["current"] == "OK" for i in items)
    assert not any(i["status"] in pr.APPLICABLE_STATUSES for i in items)


@pytest.mark.parametrize("applicability,current,added", [
    ("", "", True), ("", "OK", False), ("OK", "", False),
    ("不可", "", False), ("AI+SCPJ review", "", False),
])
def test_applicability_is_added_only_when_blank_and_something_is_proposed(
    applicability, current, added
):
    row = {"Applicability": applicability, "Accepted_Archivability": current}
    result = statuses(row, accepted(Accepted_Archivability="OK"))
    assert ("Applicability" in result) is added


@pytest.mark.parametrize("row,expected", [
    (ROW, True),
    ({**ROW, "Policy_URL": "冊子に記載"}, False),
    ({**ROW, "Journal_ID": ""}, False),
    ({}, False),
])
def test_is_target(row, expected):
    assert pr.is_target(row) is expected


@pytest.fixture
def stub(monkeypatch):
    def apply(pages=("本文",), success=True, outcome=None):
        monkeypatch.setattr(pr, "collect_page", lambda url: {
            "success": success, "error": None if success else "HTTP 404",
            "pages": [{"url": url, "content_type": "html", "text": t} for t in pages],
        })

        def extract(*args, **kwargs):
            if isinstance(outcome, Exception):
                raise outcome
            return Extraction(accepted=outcome or {}, model="m")
        monkeypatch.setattr(pr, "extract_by_ai", extract)
    return apply


def test_review_returns_pages_and_items(stub):
    stub(pages=("本文", " "), outcome=accepted(Accepted_Archivability="OK"))
    review = pr.review_journal(ROW)
    assert (review.error, review.model, review.needs_review) == ("", "m", True)
    assert [p["text"] for p in review.pages] == ["本文"]
    assert [i["field"] for i in review.items] == ["Accepted_Archivability", "Applicability"]


@pytest.mark.parametrize("setup,error", [
    ({"success": False, "pages": ()}, "取得失敗"),
    ({"pages": ("",)}, "本文なし"),
    ({"outcome": ExtractionError("x")}, "読み取り失敗"),
])
def test_failures_do_not_mark_existing_values_as_unconfirmed(stub, setup, error):
    stub(**setup)
    review = pr.review_journal({**ROW, "Accepted_Archivability": "OK"})
    assert review.error.startswith(error)
    assert review.items == [] and not review.needs_review


def test_setup_error_stops_everything(stub):
    stub(outcome=ExtractionSetupError("401"))
    with pytest.raises(ExtractionSetupError):
        pr.review_journal(ROW)


def test_only_matches_need_no_review(stub):
    stub(outcome=accepted(Accepted_Archivability="OK"))
    review = pr.review_journal({**ROW, "Accepted_Archivability": "OK", "Applicability": "OK"})
    assert [i["status"] for i in review.items] == ["一致"]
    assert not review.needs_review
