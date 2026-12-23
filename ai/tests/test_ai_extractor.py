"""ai_extractor のテスト。APIは呼ばず、HTTP応答だけを差し替えて実物のSDKを通す。"""
import json

import anthropic
import httpx2
import pytest

from ai_extractor import (
    ExtractionError,
    ExtractionSetupError,
    build_field_instructions,
    build_schema,
    extract_by_ai,
)
from field_spec import SUPPLEMENT_FIELDS

TEXT = "著者最終稿は機関リポジトリに掲載できます。"
PROPOSAL = {"field": "Accepted_Location_IR", "evidence": TEXT, "value": "OK"}


def make_client(status=200, proposals=(PROPOSAL,), raw=None, stop_reason="end_turn"):
    """決まった応答を返すクライアントと、送信内容の記録を返す。"""
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        if status != 200:
            message = raw or "error"
            body = {"type": "error", "error": {"type": "api_error", "message": message}}
            return httpx2.Response(status, json=body)
        text = raw if raw is not None else json.dumps({"proposals": list(proposals)})
        return httpx2.Response(200, json={
            "id": "msg_test", "type": "message", "role": "assistant",
            "model": "claude-haiku-5-5", "stop_reason": stop_reason,
            "stop_sequence": None,
            "content": [
                {"type": "thinking", "thinking": "", "signature": "x"},
                {"type": "text", "text": text},
            ],
            "usage": {"input_tokens": 10, "output_tokens": 5},
        })

    client = anthropic.Anthropic(
        api_key="test",
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(
            transport=httpx2.MockTransport(handler)
        ),
    )
    return client, requests


def test_returns_checked_proposals_after_thinking_block():
    client, _ = make_client()
    result = extract_by_ai(TEXT, SUPPLEMENT_FIELDS, client=client)
    assert result.accepted == {
        "Accepted_Location_IR": {
            "value": "OK", "source": "ai_inferred", "evidence": TEXT,
        }
    }
    assert (result.input_tokens, result.output_tokens) == (10, 5)


def test_fabricated_evidence_is_rejected():
    client, _ = make_client(proposals=[{**PROPOSAL, "evidence": "自由に公開できます。"}])
    result = extract_by_ai(TEXT, SUPPLEMENT_FIELDS, client=client)
    assert result.accepted == {}
    assert len(result.rejected) == 1


def test_request_contains_text_title_schema_and_only_target_fields():
    client, requests = make_client(proposals=[])
    extract_by_ai(TEXT, ["Accepted_Location_IR"], "地球科学", client=client)
    body = requests[0]
    prompt = body["messages"][0]["content"]
    assert TEXT in prompt and "地球科学" in prompt
    assert "Published_" not in prompt
    schema = body["output_config"]["format"]["schema"]
    item = schema["properties"]["proposals"]["items"]
    assert item["properties"]["field"]["enum"] == ["Accepted_Location_IR"]
    assert not {"temperature", "top_p", "top_k"} & body.keys()


@pytest.mark.parametrize("stop_reason", ["max_tokens", "refusal"])
def test_incomplete_response_is_an_error_even_if_parsable(stop_reason):
    client, _ = make_client(stop_reason=stop_reason)
    with pytest.raises(ExtractionError):
        extract_by_ai(TEXT, SUPPLEMENT_FIELDS, client=client)


def test_unparsable_response_is_an_error():
    client, _ = make_client(raw="JSONではない")
    with pytest.raises(ExtractionError):
        extract_by_ai(TEXT, SUPPLEMENT_FIELDS, client=client)


@pytest.mark.parametrize("status", [401, 403, 404])
def test_setup_errors_stop_everything(status):
    client, _ = make_client(status=status)
    with pytest.raises(ExtractionSetupError):
        extract_by_ai(TEXT, SUPPLEMENT_FIELDS, client=client)


def test_low_credit_balance_stops_everything():
    client, _ = make_client(status=400, raw="Your credit balance is too low")
    with pytest.raises(ExtractionSetupError):
        extract_by_ai(TEXT, SUPPLEMENT_FIELDS, client=client)


@pytest.mark.parametrize("status", [400, 429, 500])
def test_other_api_errors_affect_one_journal(status):
    client, _ = make_client(status=status)
    with pytest.raises(ExtractionError):
        extract_by_ai(TEXT, SUPPLEMENT_FIELDS, client=client)


@pytest.mark.parametrize("text,fields", [("", SUPPLEMENT_FIELDS), (TEXT, [])])
def test_nothing_to_extract_makes_no_request(text, fields):
    client, requests = make_client()
    assert extract_by_ai(text, fields, client=client).accepted == {}
    assert requests == []


def test_field_instructions_show_the_values_of_the_spec():
    text = build_field_instructions(
        ["Accepted_Archivability", "Accepted_Embargo_General", "Published_Licence"]
    )
    assert "「OK」 / 「不可」" in text
    assert "条件付き可" not in text
    assert "整数" in text
    assert "「CC BY」" in text and "自由記述" in text


def test_schema_stays_within_api_limits():
    """union型は16個、任意項目は24個まで。35項目すべてでも使わない形にしている。"""
    schema = json.dumps(build_schema(SUPPLEMENT_FIELDS))
    assert "anyOf" not in schema and "null" not in schema
