"""
page_collector モジュールの単体テスト。

HTTP リクエストはすべて pytest-mock / unittest.mock でモックする。
実際のネットワーク通信は行わない。
"""
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# conftest.py が src をパスに追加するが、明示的にも追加しておく
sys.path.insert(0, str(Path(__file__).parent.parent))

from page_collector import (
    extract_text_from_pdf,
    MAX_TEXT_LENGTH,
    collect_page,
    find_related_links,
    normalize_japanese_text,
)

# ---------------------------------------------------------------------------
# Fixtures directory
# ---------------------------------------------------------------------------
FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _load_fixture_html(filename: str) -> bytes:
    return (FIXTURES_DIR / filename).read_bytes()


# ---------------------------------------------------------------------------
# Minimal PDF constant (no external library needed)
# ---------------------------------------------------------------------------
MINIMAL_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj\n"
    b"<< /Type /Catalog /Pages 2 0 R >>\n"
    b"endobj\n"
    b"2 0 obj\n"
    b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>\n"
    b"endobj\n"
    b"3 0 obj\n"
    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\n"
    b"endobj\n"
    b"xref\n"
    b"0 4\n"
    b"0000000000 65535 f\n"
    b"0000000009 00000 n\n"
    b"0000000068 00000 n\n"
    b"0000000125 00000 n\n"
    b"trailer\n"
    b"<< /Size 4 /Root 1 0 R >>\n"
    b"startxref\n"
    b"191\n"
    b"%%EOF"
)


# ---------------------------------------------------------------------------
# Helper: build a mock requests.Response
# ---------------------------------------------------------------------------

def _make_mock_response(
    content: bytes = b"",
    status_code: int = 200,
    content_type: str = "text/html; charset=UTF-8",
    url: str = "http://example.com/",
) -> MagicMock:
    """テスト用の mock requests.Response を組み立てる。"""
    resp = MagicMock()
    resp.status_code = status_code
    resp.ok = (200 <= status_code < 300)
    resp.content = content
    resp.url = url
    resp.headers = {"Content-Type": content_type}
    resp.text = content.decode("utf-8", errors="replace")
    return resp


# ===========================================================================
# 1. HTML 正常取得
# ===========================================================================

class TestCollectPageHtmlSuccess:
    def test_success_flag_is_true(self, mocker):
        html_bytes = _load_fixture_html("sample_html_policy.html")
        mock_resp = _make_mock_response(content=html_bytes, url="http://example.com/policy")
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)
        mocker.patch.dict(os.environ, {"ENABLE_LINK_TRAVERSAL": "false"})

        result = collect_page("http://example.com/policy")

        assert result["success"] is True
        assert result["error"] is None

    def test_returns_html_content_type(self, mocker):
        html_bytes = _load_fixture_html("sample_html_policy.html")
        mock_resp = _make_mock_response(content=html_bytes, url="http://example.com/policy")
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)
        mocker.patch.dict(os.environ, {"ENABLE_LINK_TRAVERSAL": "false"})

        result = collect_page("http://example.com/policy")

        assert len(result["pages"]) >= 1
        assert result["pages"][0]["content_type"] == "html"

    def test_japanese_text_present_in_result(self, mocker):
        html_bytes = _load_fixture_html("sample_html_policy.html")
        mock_resp = _make_mock_response(content=html_bytes, url="http://example.com/policy")
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)
        mocker.patch.dict(os.environ, {"ENABLE_LINK_TRAVERSAL": "false"})

        result = collect_page("http://example.com/policy")

        text = result["pages"][0]["text"]
        # フィクスチャには「著作権」「機関リポジトリ」「CC BYライセンス」が含まれる
        assert "著作権" in text or "機関リポジトリ" in text or "CC BY" in text

    def test_url_is_preserved_in_page_entry(self, mocker):
        html_bytes = _load_fixture_html("sample_html_policy.html")
        target_url = "http://example.com/policy"
        mock_resp = _make_mock_response(content=html_bytes, url=target_url)
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)
        mocker.patch.dict(os.environ, {"ENABLE_LINK_TRAVERSAL": "false"})

        result = collect_page(target_url)

        assert result["pages"][0]["url"] == target_url


# ===========================================================================
# 2. Content-Type: application/pdf によるPDF処理
# ===========================================================================

class TestCollectPagePdfByContentType:
    def test_content_type_pdf_returns_pdf_entry(self, mocker):
        mock_resp = _make_mock_response(
            content=MINIMAL_PDF,
            content_type="application/pdf",
            url="http://example.com/document",
        )
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)

        result = collect_page("http://example.com/document")

        assert result["success"] is True
        assert result["pages"][0]["content_type"] == "pdf"

    def test_pdf_text_is_string(self, mocker):
        mock_resp = _make_mock_response(
            content=MINIMAL_PDF,
            content_type="application/pdf",
            url="http://example.com/document",
        )
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)

        result = collect_page("http://example.com/document")

        assert isinstance(result["pages"][0]["text"], str)


# ===========================================================================
# 3. URL 末尾 .pdf によるPDF処理
# ===========================================================================

class TestCollectPagePdfByUrl:
    def test_pdf_url_triggers_pdf_processing(self, mocker):
        pdf_url = "http://example.com/paper.pdf"
        mock_resp = _make_mock_response(
            content=MINIMAL_PDF,
            content_type="application/octet-stream",
            url=pdf_url,
        )
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)

        result = collect_page(pdf_url)

        assert result["success"] is True
        assert result["pages"][0]["content_type"] == "pdf"

    def test_pdf_url_with_query_string(self, mocker):
        pdf_url = "http://example.com/paper.pdf?dl=1"
        mock_resp = _make_mock_response(
            content=MINIMAL_PDF,
            content_type="application/octet-stream",
            url=pdf_url,
        )
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)

        result = collect_page(pdf_url)

        assert result["success"] is True
        assert result["pages"][0]["content_type"] == "pdf"


# ===========================================================================
# 4. タイムアウト → success=False
# ===========================================================================

class TestCollectPageTimeout:
    def test_timeout_returns_failure(self, mocker):
        mocker.patch("page_collector.fetch_url", return_value=None)

        result = collect_page("http://example.com/slow", timeout=1)

        assert result["success"] is False

    def test_timeout_sets_error_field(self, mocker):
        mocker.patch("page_collector.fetch_url", return_value=None)

        result = collect_page("http://example.com/slow", timeout=1)

        assert result["error"] is not None
        assert isinstance(result["error"], str)
        assert len(result["error"]) > 0

    def test_timeout_pages_is_empty(self, mocker):
        mocker.patch("page_collector.fetch_url", return_value=None)

        result = collect_page("http://example.com/slow", timeout=1)

        assert result["pages"] == []


# ===========================================================================
# 5. SSLエラー → verify=False で再試行して成功
# ===========================================================================

class TestCollectPageSslError:
    def test_ssl_error_retried_and_succeeds(self, mocker):
        """
        fetch_url が SSLError なしで成功した場合のシミュレーション。
        page_collector.fetch_url 自体が SSLError を内部で処理し、
        verify=False で再試行して成功した Response を返す。
        この挙動は fetch_url の内部で行われるので、
        ここでは fetch_url がまず None を返し（SSL失敗）、
        次の呼び出しで有効な Response を返す実装にはなっていない。

        代わりに、fetch_url の実装（create_session -> session.get）レベルで
        SSL 再試行が働くことを検証する。
        """
        import requests as req

        html_bytes = _load_fixture_html("sample_html_policy.html")
        success_resp = _make_mock_response(
            content=html_bytes, url="https://example.com/policy"
        )

        # session.get を SSL 失敗 → 成功と模倣する
        mock_session = MagicMock()
        mock_session.get.side_effect = [
            req.exceptions.SSLError("SSL cert error"),
            success_resp,
        ]
        mock_session.headers = {}

        # create_session を差し替えて mock_session を返す
        mocker.patch("page_collector.create_session", return_value=mock_session)

        result = collect_page("https://example.com/policy")

        assert result["success"] is True
        assert result["pages"][0]["content_type"] == "html"

    def test_ssl_error_logs_warning(self, mocker, caplog):
        """SSLErrorが発生した際に警告ログが記録されることを確認する。"""
        import requests as req
        import logging

        html_bytes = _load_fixture_html("sample_html_policy.html")
        success_resp = _make_mock_response(
            content=html_bytes, url="https://example.com/policy"
        )

        mock_session = MagicMock()
        mock_session.get.side_effect = [
            req.exceptions.SSLError("SSL cert error"),
            success_resp,
        ]
        mock_session.headers = {}

        mocker.patch("page_collector.create_session", return_value=mock_session)
        mocker.patch.dict(os.environ, {"ENABLE_LINK_TRAVERSAL": "false"})

        with caplog.at_level(logging.WARNING, logger="page_collector"):
            collect_page("https://example.com/policy")

        assert any("SSL" in record.message for record in caplog.records)


# ===========================================================================
# 6. 関連リンクの同一ドメインフィルタ
# ===========================================================================

class TestLinkTraversalSameDomainOnly:
    def test_only_same_domain_links_are_followed(self, mocker):
        html_bytes = _load_fixture_html("sample_html_policy.html")
        base_url = "http://example.com/policy"

        # フィクスチャ HTML には otherdomain.example.com への外部リンクが含まれる
        links = find_related_links(html_bytes.decode("utf-8"), base_url)

        for link in links:
            from urllib.parse import urlparse
            assert urlparse(link).netloc == urlparse(base_url).netloc, (
                f"External domain link should be excluded: {link}"
            )

    def test_max_three_links_returned(self, mocker):
        html_bytes = _load_fixture_html("sample_html_policy.html")
        base_url = "http://example.com/policy"

        links = find_related_links(html_bytes.decode("utf-8"), base_url)

        assert len(links) <= 3

    def test_base_url_itself_not_included(self, mocker):
        html_bytes = _load_fixture_html("sample_html_policy.html")
        base_url = "http://example.com/policy"

        links = find_related_links(html_bytes.decode("utf-8"), base_url)

        assert base_url not in links
        assert base_url.rstrip("/") not in [l.rstrip("/") for l in links]

    def test_fragment_only_links_excluded(self):
        html = '<html><body><a href="#section">著作権</a></body></html>'
        links = find_related_links(html, "http://example.com/")
        assert links == []

    def test_traversal_fetches_related_pages(self, mocker):
        """HTMLページの収集時に関連リンクもフェッチされることを確認する。"""
        html_bytes = _load_fixture_html("sample_html_policy.html")
        # フィクスチャには /submission.html と /copyright.html へのリンクがある
        main_resp = _make_mock_response(
            content=html_bytes, url="http://example.com/policy"
        )
        related_resp = _make_mock_response(
            content="<html><body><p>投稿規程ページです</p></body></html>".encode("utf-8"),
            url="http://example.com/submission.html",
        )

        # fetch_url: 最初の呼び出しはメインURL、残りは関連URL
        fetch_calls = [main_resp, related_resp, related_resp, related_resp]
        mocker.patch("page_collector.fetch_url", side_effect=fetch_calls)
        mocker.patch.dict(os.environ, {"ENABLE_LINK_TRAVERSAL": "true"})

        result = collect_page("http://example.com/policy")

        # メインページ + 関連ページが1件以上取得されること
        assert len(result["pages"]) >= 2


# ===========================================================================
# 7. ENABLE_LINK_TRAVERSAL=false でリンクトラバーサル無効
# ===========================================================================

class TestLinkTraversalDisabled:
    def test_no_extra_pages_when_disabled(self, mocker):
        html_bytes = _load_fixture_html("sample_html_policy.html")
        mock_resp = _make_mock_response(
            content=html_bytes, url="http://example.com/policy"
        )
        fetch_mock = mocker.patch(
            "page_collector.fetch_url", return_value=mock_resp
        )
        mocker.patch.dict(os.environ, {"ENABLE_LINK_TRAVERSAL": "false"})

        result = collect_page("http://example.com/policy")

        # fetch_url はメインURLの1回だけ呼ばれること
        assert fetch_mock.call_count == 1
        assert len(result["pages"]) == 1

    def test_result_has_single_page_entry(self, mocker):
        html_bytes = _load_fixture_html("sample_html_policy.html")
        mock_resp = _make_mock_response(
            content=html_bytes, url="http://example.com/policy"
        )
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)
        mocker.patch.dict(os.environ, {"ENABLE_LINK_TRAVERSAL": "false"})

        result = collect_page("http://example.com/policy")

        assert len(result["pages"]) == 1
        assert result["pages"][0]["url"] == "http://example.com/policy"

    def test_env_var_false_lowercase(self, mocker):
        """ENABLE_LINK_TRAVERSAL=false（小文字）で正しく無効化されること。"""
        html_bytes = _load_fixture_html("sample_html_policy.html")
        mock_resp = _make_mock_response(
            content=html_bytes, url="http://example.com/policy"
        )
        fetch_mock = mocker.patch(
            "page_collector.fetch_url", return_value=mock_resp
        )
        mocker.patch.dict(os.environ, {"ENABLE_LINK_TRAVERSAL": "false"})

        collect_page("http://example.com/policy")

        assert fetch_mock.call_count == 1


# ===========================================================================
# 8. テキスト20,000文字切り詰め
# ===========================================================================

class TestTextTruncation:
    def test_html_text_truncated_to_max_length(self, mocker):
        # 25,000文字のテキストを持つHTMLを生成
        long_body = "あ" * 25_000
        html = f"<html><body><p>{long_body}</p></body></html>"
        mock_resp = _make_mock_response(
            content=html.encode("utf-8"), url="http://example.com/"
        )
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)
        mocker.patch.dict(os.environ, {"ENABLE_LINK_TRAVERSAL": "false"})

        result = collect_page("http://example.com/")

        assert len(result["pages"][0]["text"]) <= MAX_TEXT_LENGTH

    def test_pdf_text_truncated_to_max_length(self, mocker):
        """PDF テキストも 20,000 文字に切り詰められることを確認。"""
        long_text = "A" * 25_000

        mock_resp = _make_mock_response(
            content=MINIMAL_PDF,
            content_type="application/pdf",
            url="http://example.com/doc.pdf",
        )
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)
        mocker.patch(
            "page_collector.extract_text_from_pdf",
            return_value=long_text,
        )

        result = collect_page("http://example.com/doc.pdf")

        assert len(result["pages"][0]["text"]) <= MAX_TEXT_LENGTH

    def test_text_exactly_at_limit_not_further_truncated(self, mocker):
        exact_text = "あ" * MAX_TEXT_LENGTH
        html = f"<html><body><p>{exact_text}</p></body></html>"
        mock_resp = _make_mock_response(
            content=html.encode("utf-8"), url="http://example.com/"
        )
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)
        mocker.patch.dict(os.environ, {"ENABLE_LINK_TRAVERSAL": "false"})

        result = collect_page("http://example.com/")

        assert len(result["pages"][0]["text"]) <= MAX_TEXT_LENGTH


# ===========================================================================
# 9. HTTP エラー (404/500) → success=False
# ===========================================================================

class TestCollectPageHttpError:
    def test_404_returns_failure(self, mocker):
        mock_resp = _make_mock_response(
            content=b"Not Found",
            status_code=404,
            url="http://example.com/missing",
        )
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)

        result = collect_page("http://example.com/missing")

        assert result["success"] is False

    def test_500_returns_failure(self, mocker):
        mock_resp = _make_mock_response(
            content=b"Internal Server Error",
            status_code=500,
            url="http://example.com/broken",
        )
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)

        result = collect_page("http://example.com/broken")

        assert result["success"] is False

    def test_http_error_sets_error_message(self, mocker):
        mock_resp = _make_mock_response(
            content=b"Not Found",
            status_code=404,
            url="http://example.com/missing",
        )
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)

        result = collect_page("http://example.com/missing")

        assert result["error"] is not None
        assert "404" in result["error"]

    def test_http_error_returns_empty_pages(self, mocker):
        mock_resp = _make_mock_response(
            content=b"Internal Server Error",
            status_code=500,
            url="http://example.com/broken",
        )
        mocker.patch("page_collector.fetch_url", return_value=mock_resp)

        result = collect_page("http://example.com/broken")

        assert result["pages"] == []


# ===========================================================================
# Additional: normalize_japanese_text unit tests
# ===========================================================================

class TestNormalizeJapaneseText:
    def test_multiple_blank_lines_compressed(self):
        text = "行1\n\n\n\n行2"
        result = normalize_japanese_text(text)
        assert "\n\n\n" not in result
        assert "行1" in result
        assert "行2" in result

    def test_horizontal_whitespace_compressed(self):
        text = "単語1     単語2\t\t単語3"
        result = normalize_japanese_text(text)
        assert "  " not in result

    def test_nfkc_normalization_applied(self):
        # 全角英数字はNFKCでASCIIに変換される
        text = "ＡＢＣ１２３"
        result = normalize_japanese_text(text)
        assert result == "ABC123"

    def test_leading_trailing_whitespace_stripped(self):
        text = "   テスト   "
        result = normalize_japanese_text(text)
        assert result == "テスト"


# ===========================================================================
# Additional: find_related_links unit tests
# ===========================================================================

class TestFindRelatedLinks:
    def test_finds_keyword_in_anchor_text(self):
        html = """
        <html><body>
          <a href="/policy.html">著作権方針</a>
          <a href="/other.html">その他</a>
        </body></html>
        """
        links = find_related_links(html, "http://example.com/")
        assert any("policy.html" in l for l in links)

    def test_finds_keyword_in_href(self):
        html = """
        <html><body>
          <a href="/copyright-policy.html">詳細はこちら</a>
        </body></html>
        """
        links = find_related_links(html, "http://example.com/")
        assert any("copyright-policy.html" in l for l in links)

    def test_external_links_excluded(self):
        html = """
        <html><body>
          <a href="http://other.com/copyright.html">著作権</a>
        </body></html>
        """
        links = find_related_links(html, "http://example.com/")
        assert links == []

    def test_max_links_limit_respected(self):
        html = """
        <html><body>
          <a href="/p1.html">著作権1</a>
          <a href="/p2.html">著作権2</a>
          <a href="/p3.html">著作権3</a>
          <a href="/p4.html">著作権4</a>
          <a href="/p5.html">著作権5</a>
        </body></html>
        """
        links = find_related_links(html, "http://example.com/", max_links=3)
        assert len(links) <= 3

    def test_no_duplicate_links(self):
        html = """
        <html><body>
          <a href="/policy.html">著作権</a>
          <a href="/policy.html">著作権（再掲）</a>
        </body></html>
        """
        links = find_related_links(html, "http://example.com/")
        assert len(links) == len(set(links))

    def test_keyword_case_insensitive_for_href(self):
        """href中のcopyright/licenseは大文字小文字を区別しない。"""
        html = """
        <html><body>
          <a href="/Copyright-Info.html">詳細</a>
        </body></html>
        """
        links = find_related_links(html, "http://example.com/")
        assert len(links) >= 1


def test_privacy_policy_links_are_not_followed():
    html = (
        '<a href="/privacy-policy">Privacy Policy</a>'
        '<a href="/p">プライバシーポリシー policy</a>'
        '<a href="/copyright">Copyright</a>'
    )
    assert find_related_links(html, "http://example.com/") == [
        "http://example.com/copyright"
    ]


def test_pdf_without_character_mapping_is_treated_as_no_text():
    garbled = "(cid:4070)(cid:3592)\n" * 50
    with patch("page_collector.pdfminer_extract_text", return_value=garbled):
        assert extract_text_from_pdf(b"x") == ""
    with patch("page_collector.pdfminer_extract_text", return_value="著作権規程 (cid:12)" + "本会に帰属する。" * 5):
        assert "著作権規程" in extract_text_from_pdf(b"x")


def test_word_documents_are_not_read_as_text(mocker):
    word = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 16
    page = "<p>規程</p><a href='/copyright.doc'>著作権</a>".encode()
    mocker.patch.dict(os.environ, {"ENABLE_LINK_TRAVERSAL": "true"})
    mocker.patch("page_collector.fetch_url", side_effect=[
        _make_mock_response(page), _make_mock_response(word),
    ])
    assert len(collect_page("http://example.com/")["pages"]) == 1

    mocker.patch("page_collector.fetch_url", return_value=_make_mock_response(word))
    assert collect_page("http://example.com/a.doc")["pages"][0]["text"] == ""
