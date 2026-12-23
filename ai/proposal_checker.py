"""
AIの提案を採用してよいか検査する。

判断のルールは README.md を参照。
  - 値が仕様の選択肢にあること
  - 根拠の原文が、取得した本文に実在すること
  - 掲載が「不可」の版に、掲載場所・エンバーゴ・掲載条件を付けないこと
"""
import re
import unicodedata

from field_spec import normalize_value, split_field

# これより短い根拠は、どの文書にも現れうるので根拠と認めない
MIN_EVIDENCE_LENGTH = 5

REASON_UNKNOWN_FIELD = "対象外の項目"
REASON_INVALID_VALUE = "使えない値"
REASON_SHORT_EVIDENCE = "根拠が短すぎる"
REASON_EVIDENCE_NOT_FOUND = "根拠が本文にない"
REASON_LICENCE_MISMATCH = "根拠とライセンスが不一致"
REASON_CONFLICT = "同じ項目に異なる値"
REASON_NOT_ARCHIVABLE = "掲載不可の版への付随項目"

_CC_PATTERN = re.compile(
    r"(?:CC[\s-]*|licenses/)(BY(?:[\s-]*NC)?(?:[\s-]*(?:ND|SA))?)(?![A-Za-z])",
    re.IGNORECASE,
)


def _compact(text: str) -> str:
    """空白・改行・全角半角・大文字小文字の違いを無視して比べるための形にする。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold()


def _cc_licences(text: str) -> set[str]:
    text = unicodedata.normalize("NFKC", text)
    return {
        "CC " + re.sub(r"[\s-]+", "-", m.group(1).upper())
        for m in _CC_PATTERN.finditer(text)
    }


def check_proposals(
    proposals: list[dict], text: str, target_fields: list[str]
) -> tuple[dict, list[dict]]:
    """
    Args:
        proposals: [{"field", "value", "evidence"}]
        text: AIに渡した本文
        target_fields: 補完してよい項目

    Returns:
        (採用した提案 {field: {"value", "source", "evidence"}},
         採用しなかった提案 [{"field", "value", "evidence", "reason"}])
    """
    haystack = _compact(text)
    accepted: dict[str, dict] = {}
    rejected: list[dict] = []
    conflicted: set[str] = set()

    def reject(field, value, evidence, reason):
        rejected.append(
            {"field": field, "value": value, "evidence": evidence, "reason": reason}
        )

    for proposal in proposals:
        field = proposal.get("field")
        raw_value = proposal.get("value")
        evidence = (proposal.get("evidence") or "").strip()

        if field not in target_fields:
            reject(field, raw_value, evidence, REASON_UNKNOWN_FIELD)
            continue
        value = normalize_value(field, raw_value)
        if value is None:
            reject(field, raw_value, evidence, REASON_INVALID_VALUE)
            continue
        needle = _compact(evidence)
        if len(needle) < MIN_EVIDENCE_LENGTH and not _cc_licences(evidence):
            reject(field, value, evidence, REASON_SHORT_EVIDENCE)
            continue
        if needle not in haystack:
            reject(field, value, evidence, REASON_EVIDENCE_NOT_FOUND)
            continue
        if split_field(field)[1] == "Licence" and value.startswith("CC "):
            found = _cc_licences(evidence)
            if found and value not in found:
                reject(field, value, evidence, REASON_LICENCE_MISMATCH)
                continue

        # 食い違う提案はどちらが正しいか決められないので、両方とも採用しない
        if field in conflicted:
            reject(field, value, evidence, REASON_CONFLICT)
            continue
        previous = accepted.get(field)
        if previous and previous["value"] != value:
            conflicted.add(field)
            del accepted[field]
            reject(field, previous["value"], previous["evidence"], REASON_CONFLICT)
            reject(field, value, evidence, REASON_CONFLICT)
            continue
        if previous is None:
            accepted[field] = {
                "value": value,
                "source": "ai_inferred",
                "evidence": evidence,
            }

    for field in list(accepted):
        version, key = split_field(field)
        if not key.startswith(("Location_", "Embargo_", "Terms_")):
            continue
        archivability = accepted.get(f"{version}_Archivability")
        if archivability and archivability["value"] == "不可":
            dropped = accepted.pop(field)
            reject(field, dropped["value"], dropped["evidence"], REASON_NOT_ARCHIVABLE)

    return accepted, rejected
