"""
補完対象フィールドの定義と、値の検査。

使える値は field_definitions.json を唯一の定義元とする。
判断のルールは README.md を参照。
"""
import json
import re
import unicodedata
from pathlib import Path

VERSIONS = ("Published", "Accepted", "Submitted")

_CONFIG_PATH = Path(__file__).parent / "field_definitions.json"

with open(_CONFIG_PATH, encoding="utf-8") as _f:
    FIELD_DEFINITIONS: dict = json.load(_f)

# 版 → 項目の順に並べる（例: Published_CopyrightOwner, Published_Licence, ...）
SUPPLEMENT_FIELDS: list[str] = [
    f"{version}_{key}"
    for version in VERSIONS
    for key, definition in FIELD_DEFINITIONS.items()
    if version in definition["versions"]
]

# 自由記述の上限。セルに長文が入るのを防ぐ
MAX_FREE_TEXT_LENGTH = 300


def split_field(field: str) -> tuple[str, str]:
    """"Published_Licence" → ("Published", "Licence")"""
    version, key = field.split("_", 1)
    return version, key


def normalize_value(field: str, value) -> str | None:
    """
    値を仕様の表記に揃えて返す。使えない値なら None を返す。

    選択肢の項目は大文字小文字・全角半角・空白の違いだけを吸収する。
    """
    if field not in SUPPLEMENT_FIELDS or value is None:
        return None
    text = unicodedata.normalize("NFKC", str(value)).strip()
    if not text:
        return None

    definition = FIELD_DEFINITIONS[split_field(field)[1]]
    if definition.get("type") == "integer":
        return str(int(text)) if re.fullmatch(r"[0-9]{1,3}", text) else None

    compact = re.sub(r"\s+", "", text).casefold()
    for allowed in definition["values"]:
        if compact == re.sub(r"\s+", "", allowed).casefold():
            return allowed

    if definition["free_text"] and len(text) <= MAX_FREE_TEXT_LENGTH:
        return text
    return None
