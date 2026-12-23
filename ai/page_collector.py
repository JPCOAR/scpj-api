"""
ページ収集モジュール。

指定URLのHTMLまたはPDFを取得し、テキストを抽出して返す。
関連リンク（投稿規程・著作権等）のトラバーサルもサポートする。
"""
import io
import logging
import os
import re
import unicodedata
import warnings

import chardet
import requests
import urllib3
from bs4 import BeautifulSoup
from pdfminer.high_level import extract_text as pdfminer_extract_text
from pdfminer.pdfparser import PDFSyntaxError
from requests.adapters import HTTPAdapter
from urllib.parse import urljoin, urlparse
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_HEADERS = {
    "User-Agent": "SCPJ-PolicyBot/1.0",
    "Accept-Language": "ja,en;q=0.9",
}

MAX_REDIRECTS = 5
MAX_TEXT_LENGTH = 20_000
# 使うのは先頭 MAX_TEXT_LENGTH 文字だけなので、冊子全体のPDFなどを最後まで解析しない
MAX_PDF_PAGES = 40

LINK_KEYWORDS = [
    "投稿規程",
    "著作権",
    "copyright",
    "license",
    "ライセンス",
    "掲載",
    "policy",
]

# "policy" に一致してしまう、著作権と無関係なページ
EXCLUDED_LINK_KEYWORDS = ["privacy", "cookie", "プライバシー", "個人情報"]

MAX_RELATED_LINKS = 3


# ---------------------------------------------------------------------------
# Session factory
# ---------------------------------------------------------------------------


def create_session() -> requests.Session:
    """リトライ設定済みのrequestsセッションを生成して返す。"""
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=1.0,
        status_forcelist=[429, 500, 502, 503],
        allowed_methods=["GET"],
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update(DEFAULT_HEADERS)
    session.max_redirects = MAX_REDIRECTS
    return session


# ---------------------------------------------------------------------------
# Fetch helper
# ---------------------------------------------------------------------------


def fetch_url(
    session: requests.Session, url: str, timeout: int = 30
) -> requests.Response | None:
    """
    GETリクエストを実行する。SSLエラー時はverify=Falseで再試行する。

    Args:
        session: requestsセッション
        url: 取得対象URL
        timeout: タイムアウト秒数

    Returns:
        requests.Response または None（取得失敗時）
    """
    try:
        return session.get(url, timeout=timeout, verify=True)
    except requests.exceptions.SSLError:
        logger.warning(
            "SSL verification failed for %s, retrying with verify=False", url
        )
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", urllib3.exceptions.InsecureRequestWarning)
                return session.get(url, timeout=timeout, verify=False)
        except Exception as exc:
            logger.error("Failed to fetch %s: %s", url, exc)
            return None
    except requests.exceptions.Timeout:
        logger.error("Timeout fetching %s", url)
        return None
    except Exception as exc:
        logger.error("Failed to fetch %s: %s", url, exc)
        return None


# ---------------------------------------------------------------------------
# Encoding detection
# ---------------------------------------------------------------------------


def detect_encoding(response: requests.Response) -> str:
    """
    HTTPレスポンスのエンコーディングを検出して返す。

    Content-Typeヘッダ → metaタグ → chardet の順で判定する。
    """
    content_type = response.headers.get("Content-Type", "")
    if "charset=" in content_type:
        charset = content_type.split("charset=")[-1].strip().split(";")[0]
        if charset:
            return charset

    snippet = response.content[:2048]
    soup = BeautifulSoup(snippet, "html.parser")

    meta = soup.find("meta", charset=True)
    if meta:
        return meta["charset"]

    meta_http = soup.find("meta", {"http-equiv": "Content-Type"})
    if meta_http and "charset=" in str(meta_http.get("content", "")):
        return str(meta_http["content"]).split("charset=")[-1].strip()

    detected = chardet.detect(response.content)
    return detected.get("encoding") or "utf-8"


# ---------------------------------------------------------------------------
# Text normalisation
# ---------------------------------------------------------------------------


def normalize_japanese_text(text: str) -> str:
    """
    日本語テキストを正規化する。

    - NFKC Unicode正規化
    - 連続する空行を最大2行に圧縮
    - 水平方向の連続空白をスペース1つに圧縮
    """
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


# ---------------------------------------------------------------------------
# PDF extraction
# ---------------------------------------------------------------------------


def _is_garbled(text: str) -> bool:
    """文字に変換できず "(cid:1234)" だらけになったテキストか。"""
    return sum(map(len, re.findall(r"\(cid:\d+\)", text))) > len(text) * 0.3


def extract_text_from_pdf(content: bytes) -> str:
    """
    PDFバイト列からテキストを抽出して返す。

    pdfminer.sixを使用。文字化けや解析エラーの場合は空文字列を返す。
    """
    try:
        text = pdfminer_extract_text(io.BytesIO(content), maxpages=MAX_PDF_PAGES)
        if not text or not text.strip():
            return ""
        if _is_garbled(text):
            logger.warning("PDF text is unreadable (no character mapping)")
            return ""
        return normalize_japanese_text(text)
    except PDFSyntaxError:
        return ""
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Related link discovery
# ---------------------------------------------------------------------------


def find_related_links(
    html_content: str | bytes, base_url: str, max_links: int = MAX_RELATED_LINKS
) -> list[str]:
    """
    HTMLから関連リンクを抽出して返す。

    抽出条件:
    - アンカーテキストまたはhref属性にLINK_KEYWORDSのいずれかを含む
    - base_urlと同じドメインのリンクのみ
    - base_url自身は除外
    - フラグメントのみのリンク（#...）は除外

    Args:
        html_content: HTML文字列またはバイト列
        base_url: 基準となるURL
        max_links: 返すリンク数の上限

    Returns:
        絶対URLのリスト（最大max_links件）
    """
    soup = BeautifulSoup(html_content, "html.parser")
    base_domain = urlparse(base_url).netloc
    found: list[str] = []

    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"].strip()
        if href.startswith("#"):
            continue

        absolute_url = urljoin(base_url, href)
        parsed = urlparse(absolute_url)

        if parsed.netloc != base_domain:
            continue
        if not parsed.path:
            continue
        if absolute_url.rstrip("/") == base_url.rstrip("/"):
            continue

        anchor_text = a_tag.get_text(strip=True)
        if any(
            kw in anchor_text.lower() or kw in href.lower()
            for kw in EXCLUDED_LINK_KEYWORDS
        ):
            continue
        if any(
            kw in anchor_text or kw.lower() in href.lower()
            for kw in LINK_KEYWORDS
        ):
            if absolute_url not in found:
                found.append(absolute_url)
                if len(found) >= max_links:
                    break

    return found


# ---------------------------------------------------------------------------
# Core: determine if URL/response is PDF
# ---------------------------------------------------------------------------


def _is_pdf(response: requests.Response, url: str) -> bool:
    """レスポンスのContent-TypeまたはURLの拡張子からPDFか否かを判定する。"""
    content_type = response.headers.get("Content-Type", "").lower()
    if "application/pdf" in content_type:
        return True
    # URL（リダイレクト後の最終URLも考慮）で判定
    final_url = response.url if response.url else url
    if final_url.lower().split("?")[0].endswith(".pdf"):
        return True
    if url.lower().split("?")[0].endswith(".pdf"):
        return True
    return False


def _is_binary(content: bytes) -> bool:
    """Word文書や画像など、文字として読めないファイルか（PDFは先に判定しておく）。"""
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):  # UTF-16 のHTML
        return False
    return b"\x00" in content[:4096]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def collect_page(url: str, timeout: int = 30) -> dict:
    """
    指定URLのページを収集し、テキストを抽出して返す。

    HTMLの場合は関連リンク（投稿規程・著作権等）のトラバーサルも行う。
    環境変数 ENABLE_LINK_TRAVERSAL=false でトラバーサルを無効化できる。

    Args:
        url: 収集対象URL
        timeout: HTTP取得のタイムアウト秒数（デフォルト30秒）

    Returns:
        {
            "success": bool,
            "pages": [
                {
                    "url": str,
                    "content_type": "html" | "pdf" | "other",
                    "text": str   # 最大20,000文字/ページ
                }
            ],
            "error": str | None
        }
    """
    enable_traversal = os.environ.get("ENABLE_LINK_TRAVERSAL", "").lower() != "false"

    session = create_session()
    pages: list[dict] = []

    # ------------------------------------------------------------------
    # Fetch primary URL
    # ------------------------------------------------------------------
    response = fetch_url(session, url, timeout=timeout)

    if response is None:
        return {"success": False, "pages": [], "error": "Failed to fetch URL"}

    if not response.ok:
        return {
            "success": False,
            "pages": [],
            "error": f"HTTP {response.status_code} for {url}",
        }

    # ------------------------------------------------------------------
    # Determine content type and extract text
    # ------------------------------------------------------------------
    if _is_pdf(response, url):
        pdf_text = extract_text_from_pdf(response.content)
        pages.append(
            {
                "url": url,
                "content_type": "pdf",
                "text": pdf_text[:MAX_TEXT_LENGTH],
            }
        )
    elif _is_binary(response.content):
        logger.warning("Unsupported file type: %s", url)
        pages.append({"url": url, "content_type": "other", "text": ""})
    else:
        # HTML processing
        encoding = detect_encoding(response)
        try:
            html_text = response.content.decode(encoding, errors="replace")
        except (LookupError, ValueError):
            html_text = response.content.decode("utf-8", errors="replace")

        soup = BeautifulSoup(html_text, "html.parser")

        # Remove script/style tags before text extraction
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()

        raw_text = soup.get_text(separator="\n")
        normalized = normalize_japanese_text(raw_text)

        pages.append(
            {
                "url": url,
                "content_type": "html",
                "text": normalized[:MAX_TEXT_LENGTH],
            }
        )

        # --------------------------------------------------------------
        # Related link traversal (HTML only)
        # --------------------------------------------------------------
        if enable_traversal:
            related_urls = find_related_links(html_text, url)
            for related_url in related_urls:
                rel_response = fetch_url(session, related_url, timeout=timeout)
                if rel_response is None or not rel_response.ok:
                    continue

                if _is_pdf(rel_response, related_url):
                    rel_text = extract_text_from_pdf(rel_response.content)
                    pages.append(
                        {
                            "url": related_url,
                            "content_type": "pdf",
                            "text": rel_text[:MAX_TEXT_LENGTH],
                        }
                    )
                elif _is_binary(rel_response.content):
                    logger.warning("Unsupported file type: %s", related_url)
                else:
                    rel_encoding = detect_encoding(rel_response)
                    try:
                        rel_html = rel_response.content.decode(
                            rel_encoding, errors="replace"
                        )
                    except (LookupError, ValueError):
                        rel_html = rel_response.content.decode(
                            "utf-8", errors="replace"
                        )

                    rel_soup = BeautifulSoup(rel_html, "html.parser")
                    for tag in rel_soup(["script", "style", "noscript"]):
                        tag.decompose()
                    rel_raw = rel_soup.get_text(separator="\n")
                    rel_normalized = normalize_japanese_text(rel_raw)

                    pages.append(
                        {
                            "url": related_url,
                            "content_type": "html",
                            "text": rel_normalized[:MAX_TEXT_LENGTH],
                        }
                    )

    for page in pages:
        if len(page["text"]) >= MAX_TEXT_LENGTH:
            logger.warning(
                "Text reached the %d character limit and may be cut off: %s",
                MAX_TEXT_LENGTH,
                page["url"],
            )

    return {"success": True, "pages": pages, "error": None}
