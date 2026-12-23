"""field_spec / proposal_checker のテスト。"""
import pytest

import proposal_checker as pc
from field_spec import SUPPLEMENT_FIELDS, normalize_value

TEXT = """投稿規程
著者最終稿は、出版後12ヶ月を経過した後に
機関リポジトリで公開できる。
出版社版の公開は認めない。
本誌の論文は CC BY-NC 4.0 で公開する。"""


def check(*proposals, text=TEXT, targets=SUPPLEMENT_FIELDS):
    items = [dict(zip(("field", "value", "evidence"), p)) for p in proposals]
    return pc.check_proposals(items, text, targets)


def reasons(rejected):
    return [r["reason"] for r in rejected]


def test_spec_has_35_fields():
    assert len(SUPPLEMENT_FIELDS) == 35
    assert "Applicability" not in SUPPLEMENT_FIELDS
    assert "Submitted_Licence" not in SUPPLEMENT_FIELDS


@pytest.mark.parametrize("field,value,expected", [
    ("Accepted_Archivability", "ok", "OK"),
    ("Accepted_Archivability", "可", None),
    ("Accepted_Archivability", "条件付き可", None),
    ("Published_Licence", "cc by-nc", "CC BY-NC"),
    ("Published_Licence", "J-STAGEの利用規約による", "J-STAGEの利用規約による"),
    ("Published_CopyrightOwner", "学会／出版社", "学会/出版社"),
    ("Accepted_Embargo_General", "１２", "12"),
    ("Accepted_Embargo_General", "0", "0"),
    ("Accepted_Embargo_General", "12ヶ月", None),
    ("Accepted_Embargo_General", "-1", None),
    ("Accepted_Embargo_Funded", "免除する", "免除する"),
    ("Accepted_Terms_By", "必要", "必要"),
    ("Accepted_Terms_Notes", "あ" * 301, None),
    ("Accepted_Archivability", " ", None),
    ("Applicability", "OK", None),
])
def test_normalize_value(field, value, expected):
    assert normalize_value(field, value) == expected


def test_evidence_matches_across_line_breaks_and_width():
    accepted, rejected = check(
        ("Accepted_Embargo_General", "12", "出版後１２ヶ月を経過した後に機関リポジトリで公開できる。")
    )
    assert accepted["Accepted_Embargo_General"]["value"] == "12"
    assert rejected == []


def test_evidence_must_exist_in_text():
    accepted, rejected = check(
        ("Accepted_Location_IR", "OK", "著者最終稿は自由に公開できる。")
    )
    assert accepted == {}
    assert reasons(rejected) == [pc.REASON_EVIDENCE_NOT_FOUND]


@pytest.mark.parametrize("evidence", ["", None, "公開"])
def test_short_evidence_is_rejected(evidence):
    _, rejected = check(("Accepted_Location_IR", "OK", evidence))
    assert reasons(rejected) == [pc.REASON_SHORT_EVIDENCE]


def test_fields_outside_targets_are_rejected():
    _, rejected = check(
        ("Published_Archivability", "不可", "出版社版の公開は認めない。"),
        targets=["Accepted_Archivability"],
    )
    assert reasons(rejected) == [pc.REASON_UNKNOWN_FIELD]


def test_dependent_fields_are_dropped_when_not_archivable():
    evidence = "出版社版の公開は認めない。"
    accepted, rejected = check(
        ("Published_Location_IR", "不可", evidence),
        ("Published_Terms_By", "必要", evidence),
        ("Published_Archivability", "不可", evidence),
        ("Published_CopyrightOwner", "学会/出版社", evidence),
        ("Accepted_Location_IR", "OK", "機関リポジトリで公開できる。"),
    )
    assert set(accepted) == {
        "Published_Archivability", "Published_CopyrightOwner", "Accepted_Location_IR",
    }
    assert reasons(rejected) == [pc.REASON_NOT_ARCHIVABLE] * 2


def test_conflicting_values_are_all_rejected():
    a, b = "出版社版の公開は認めない。", "機関リポジトリで公開できる。"
    accepted, rejected = check(
        ("Published_Archivability", "不可", a),
        ("Published_Archivability", "OK", b),
        ("Published_Archivability", "OK", b),
    )
    assert accepted == {}
    assert reasons(rejected) == [pc.REASON_CONFLICT] * 3


def test_same_value_twice_is_not_a_conflict():
    p = ("Published_Archivability", "不可", "出版社版の公開は認めない。")
    accepted, rejected = check(p, p)
    assert len(accepted) == 1 and rejected == []


@pytest.mark.parametrize("value,ok", [("CC BY-NC", True), ("CC BY", False)])
def test_licence_must_match_evidence(value, ok):
    accepted, rejected = check(
        ("Published_Licence", value, "本誌の論文は CC BY-NC 4.0 で公開する。")
    )
    assert bool(accepted) is ok
    assert reasons(rejected) == ([] if ok else [pc.REASON_LICENCE_MISMATCH])


@pytest.mark.parametrize("text,expected", [
    ("CC BYで公開", {"CC BY"}),
    ("CC-BY-NC-ND 4.0", {"CC BY-NC-ND"}),
    ("ＣＣ ＢＹ－ＳＡ", {"CC BY-SA"}),
    ("https://creativecommons.org/licenses/by-nc-sa/4.0/", {"CC BY-NC-SA"}),
    ("CC BYLAWS", set()),
    ("CC BY and CC BY-NC", {"CC BY", "CC BY-NC"}),
])
def test_cc_licences(text, expected):
    assert pc._cc_licences(text) == expected
