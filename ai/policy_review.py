"""
1誌分のポリシーを読み取り、現在の値と比べて、レビュー用の結果を作る。

シートの読み書きはしない。既存の値を空欄にする提案は作らず、
ページで確認できなかったことを STATUS_UNCONFIRMED として知らせるだけにする。
"""
from dataclasses import dataclass, field

import anthropic

from ai_extractor import ExtractionError, extract_by_ai
from field_spec import FIELD_DEFINITIONS, SUPPLEMENT_FIELDS, normalize_value, split_field
from page_collector import collect_page

# AIで補完した誌に付ける Applicability の値
AI_APPLICABILITY = "AI+SCPJ review"

STATUS_ADD = "追加"  # 現在は空欄。提案を採用すると値が入る
STATUS_CHANGE = "変更"  # 現在の値とページの記述が食い違う
STATUS_SAME = "一致"  # 現在の値をページで確認できた
STATUS_REFERENCE = "参考"  # 現在の値があり、AIの文面は比較用に示すだけ
STATUS_UNCONFIRMED = "空欄候補"  # 現在の値をページで確認できない。値は残す

# 採用すると本番の値が変わるもの
APPLICABLE_STATUSES = (STATUS_ADD, STATUS_CHANGE)


@dataclass
class JournalReview:
    journal_id: str
    error: str = ""
    pages: list[dict] = field(default_factory=list)
    items: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    model: str = ""

    @property
    def needs_review(self) -> bool:
        """人の確認が必要か。一致と参考だけなら不要。"""
        return any(
            i["status"] in (*APPLICABLE_STATUSES, STATUS_UNCONFIRMED) for i in self.items
        )


def is_target(row: dict) -> bool:
    """AIで読み取る誌か。URL欄には「冊子に記載」のような文字が入ることもある。"""
    return bool(row.get("Journal_ID", "").strip()) and row.get(
        "Policy_URL", ""
    ).strip().startswith(("http://", "https://"))


def scpj_column(name: str) -> str:
    """SCPJシートの列名を返す。エンバーゴの列だけ単位が付く。"""
    return f"{name}(months)" if "_Embargo_" in name else name


def compare(row: dict, accepted: dict) -> list[dict]:
    """
    現在の値とAIの提案を項目ごとに比べる。

    Args:
        row: SCPJシートの1行 {列名: 値}
        accepted: 検査を通った提案 {field: {"value", "evidence"}}

    Returns:
        [{"field", "status", "current", "proposed", "evidence"}]
        現在の値も提案もない項目は含めない。
    """
    items = []
    for name in SUPPLEMENT_FIELDS:
        current = row.get(scpj_column(name), "").strip()
        proposal = accepted.get(name)
        if not current and not proposal:
            continue

        proposed = proposal["value"] if proposal else ""
        if not proposal:
            status = STATUS_UNCONFIRMED
        elif not current:
            status = STATUS_ADD
        elif (normalize_value(name, current) or current) == proposed:
            status = STATUS_SAME
        elif _is_free_text(name, proposed):
            # 文面は毎回異なり、違いが内容の違いを示さないので置き換えない
            status = STATUS_REFERENCE
        else:
            status = STATUS_CHANGE
        items.append({
            "field": name,
            "status": status,
            "current": current,
            "proposed": proposed,
            "evidence": proposal["evidence"] if proposal else "",
        })

    if not row.get("Applicability", "").strip() and any(
        i["status"] in APPLICABLE_STATUSES for i in items
    ):
        items.append({
            "field": "Applicability",
            "status": STATUS_ADD,
            "current": "",
            "proposed": AI_APPLICABILITY,
            "evidence": "",
        })
    return items


def _is_free_text(name: str, value: str) -> bool:
    definition = FIELD_DEFINITIONS[split_field(name)[1]]
    return definition["free_text"] and value not in definition["values"]


def review_journal(row: dict, client: anthropic.Anthropic | None = None) -> JournalReview:
    """
    ページを取得し、AIで読み取り、現在の値と比べる。

    ページの取得や読み取りに失敗した場合は error に理由を入れ、items は空にする。
    失敗した誌の既存値を「確認できない」と扱わないため。

    Raises:
        ExtractionSetupError: 認証エラーなど、続けても全件失敗する場合
    """
    review = JournalReview(journal_id=row["Journal_ID"].strip())

    collected = collect_page(row["Policy_URL"].strip())
    if not collected["success"]:
        review.error = f"取得失敗: {collected['error']}"
        return review
    review.pages = [p for p in collected["pages"] if p["text"].strip()]
    if not review.pages:
        review.error = "本文なし"
        return review

    text = "\n\n".join(p["text"] for p in review.pages)
    try:
        extraction = extract_by_ai(
            text, SUPPLEMENT_FIELDS, row.get("Journal_Title", ""), client=client
        )
    except ExtractionError as e:
        review.error = f"読み取り失敗: {e}"
        return review

    review.model = extraction.model
    review.rejected = extraction.rejected
    review.items = compare(row, extraction.accepted)
    return review
