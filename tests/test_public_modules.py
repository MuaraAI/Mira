import json
import re
from pathlib import Path
from types import SimpleNamespace

from app.modules.news import parse_wp_posts, parse_wp_post_detail
from app.modules.repository import (
    RepositoryClient,
    parse_repository_files,
    parse_repository_item_detail,
    parse_repository_items,
    parse_repository_listing,
    parse_repository_search_payload,
)
from app.modules.ejournal import parse_journal_catalog

FIXTURES = Path(__file__).parent / "fixtures"
REPO_ITEM_URL = re.compile(r"^https://repository\.bsi\.ac\.id/repo/\d+/")

def test_parse_wp_posts():
    sample_raw = [
        {
            "id": 101,
            "date": "2026-09-25T16:18:15",
            "link": "https://news.bsi.ac.id/berita/sample-post/",
            "title": {"rendered": "Tim Cilok Cinta UBSI Lolos KMI Expo XVII 2026"},
            "excerpt": {"rendered": "<p>Ringkasan berita singkat...</p>"},
            "_embedded": {
                "author": [{"name": "Fachrurozi"}],
                "wp:featuredmedia": [{"source_url": "https://news.bsi.ac.id/wp-content/uploads/foto.jpg"}]
            }
        }
    ]
    posts = parse_wp_posts(sample_raw)
    assert len(posts) == 1
    p = posts[0]
    assert p["id"] == "101"
    assert p["title"] == "Tim Cilok Cinta UBSI Lolos KMI Expo XVII 2026"
    assert p["author"] == "Fachrurozi"
    assert p["featured_image"] == "https://news.bsi.ac.id/wp-content/uploads/foto.jpg"
    assert "Ringkasan" in p["excerpt"]

def test_parse_wp_post_detail():
    sample_detail = {
        "id": 101,
        "date": "2026-09-25T16:18:15",
        "link": "https://news.bsi.ac.id/berita/sample-post/",
        "title": {"rendered": "Judul Lengkap"},
        "content": {"rendered": "<p>Paragraf isi berita...</p>"},
        "excerpt": {"rendered": "<p>Ringkasan...</p>"},
        "_embedded": {
            "author": [{"name": "Admin"}]
        }
    }
    d = parse_wp_post_detail(sample_detail)
    assert d["id"] == "101"
    assert d["title"] == "Judul Lengkap"
    assert "Paragraf isi" in d["content"]

def test_parse_repository_items():
    sample_html = """
    <div class="ep_view_blurb">
      <a href="https://repository.bsi.ac.id/index.php/repo/viewitem/1234">Sistem Informasi Penjualan</a> (2026)
    </div>
    <div class="ep_view_blurb">
      <a href="/index.php/repo/viewitem/5678">Analisis Algoritma K-Means</a> (2025)
    </div>
    """
    items = parse_repository_items(sample_html)
    assert len(items) == 2
    assert items[0]["id"] == "1234"
    assert items[0]["title"] == "Sistem Informasi Penjualan"
    assert items[1]["id"] == "5678"

def test_parse_repository_items_home_live_fixture():
    html = (FIXTURES / "repo_home.html").read_text(encoding="utf-8")
    items = parse_repository_items(html)
    assert len(items) >= 5
    assert all(REPO_ITEM_URL.match(i["url"]) for i in items)
    assert not any("hits" in i["title"] for i in items)


def test_parse_repository_search_item_cards():
    html = (FIXTURES / "repo_search_item.html").read_text(encoding="utf-8")
    items = parse_repository_items(html)
    assert len(items) == 2
    first = items[0]
    assert first["id"] == "111111"
    assert first["title"] == "SISTEM INFORMASI DUMMY"
    assert first["date"] == "2026-12-18T10:00:00"
    assert first["year"] == 2026
    assert first["authors"] == ["PENULIS, DUMMY"]
    assert first["views"] == 42
    assert "Ringkasan dummy" in first["abstract"]
    assert first["thumbnail"].endswith("/repo/111111/thumb.jpg")


def test_parse_repository_file_cards():
    html = (FIXTURES / "repo_search_file.html").read_text(encoding="utf-8")
    files = parse_repository_files(html)
    assert files == [
        {
            "file_id": "222222",
            "filename": "Dokumen Dummy.pdf",
            "url": "https://repository.bsi.ac.id/repo/files/222222/download/Dokumen%20Dummy.pdf",
            "thumbnail": "https://repository.bsi.ac.id/repo/files/222222/thumbnails.jpg",
            "created_at": "",
            "last_downloaded_at": "2026-12-18 10:00:00",
            "downloads": 7,
        }
    ]


def test_parse_repository_listing_excludes_sidebar_and_reads_pages():
    html = (FIXTURES / "repo_latest.html").read_text(encoding="utf-8")
    page = parse_repository_listing(html, page=2)
    assert [item["id"] for item in page["items"]] == ["333331", "333332"]
    assert page["page"] == 2
    assert page["total_pages"] == 3
    assert page["has_more"] is True
    assert all(item["id"] != "999999" for item in page["items"])


def test_parse_repository_search_payload_uses_last_page_and_type():
    html = (FIXTURES / "repo_search_file.html").read_text(encoding="utf-8")
    payload = parse_repository_search_payload(
        {
            "result": 1,
            "type": "file",
            "keysearch": "dummy",
            "current_page": 2,
            "last_page": 4,
            "html": html,
        }
    )
    assert payload["query"] == "dummy"
    assert payload["type"] == "file"
    assert payload["page"] == 2
    assert payload["total_pages"] == 4
    assert payload["has_more"] is True
    assert payload["items"][0]["file_id"] == "222222"


def test_parse_repository_item_detail():
    html = (FIXTURES / "repo_item.html").read_text(encoding="utf-8")
    item = parse_repository_item_detail(html)
    assert item["id"] == "333333"
    assert item["title"] == "SISTEM INFORMASI DUMMY"
    assert item["authors"] == ["PENULIS, DUMMY"]
    assert item["abstract"] == "Abstrak dummy untuk pengujian detail repository."
    assert item["keywords"] == ["sistem informasi", "dummy"]
    assert item["field"] == "Sistem Informasi"
    assert item["category"] == "D3 - Sistem Informasi"
    assert item["year"] == 2026
    assert item["date"] == "2026-12-18"
    assert item["views"] == 12
    assert item["files"][0]["file_id"] == "444444"
    assert item["files"][0]["filename"].startswith("Dokumen Dummy.pdf")
    assert item["files"][0]["downloads"] == 9
    assert item["files"][0]["size"] == "12 KB"


class FakeFetcherSession:
    def __init__(self, responses, **kwargs):
        self.responses = list(responses)
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, url, params=None, headers=None):
        self.calls.append({"url": url, "params": params, "headers": headers})
        return self.responses.pop(0)


def test_repository_fetch_search_uses_cookie_session_and_token(monkeypatch):
    import app.modules.repository as repo_mod

    item_html = (FIXTURES / "repo_search_item.html").read_text(encoding="utf-8")
    payload = {
        "result": 1,
        "type": "item",
        "keysearch": "sistem informasi",
        "current_page": 1,
        "last_page": 846,
        "html": item_html,
    }
    responses = [
        SimpleNamespace(status=200, body=b'<script>var searchToken = "token-dummy";</script>'),
        SimpleNamespace(status=200, body=json.dumps(payload).encode()),
    ]
    sessions: list[FakeFetcherSession] = []

    def session_factory(**kwargs):
        session = FakeFetcherSession(responses)
        sessions.append(session)
        return session

    monkeypatch.setattr(repo_mod, "FetcherSession", session_factory)
    result = RepositoryClient().fetch_search("sistem informasi", "item", 1)

    assert result["last_page"] == 846
    assert len(sessions) == 1
    calls = sessions[0].calls
    assert calls[0]["url"].endswith("/repo/cari?q=sistem+informasi")
    assert calls[1]["url"].endswith("/repo/search-q/sistem%20informasi")
    assert calls[1]["params"] == {"type": "item", "page": 1}
    assert calls[1]["headers"]["X-Search-Token"] == "token-dummy"
    assert calls[1]["headers"]["X-Requested-With"] == "XMLHttpRequest"


def test_repository_fetch_search_retries_invalid_token(monkeypatch):
    import app.modules.repository as repo_mod

    item_html = (FIXTURES / "repo_search_item.html").read_text(encoding="utf-8")
    payload = {
        "result": 1,
        "type": "item",
        "keysearch": "sistem informasi",
        "current_page": 1,
        "last_page": 1,
        "html": item_html,
    }
    responses = [
        SimpleNamespace(status=200, body=b'<script>var searchToken = "token-lama";</script>'),
        SimpleNamespace(status=200, body=json.dumps({"message": "Token pencarian tidak valid"}).encode()),
        SimpleNamespace(status=200, body=b'<script>var searchToken = "token-baru";</script>'),
        SimpleNamespace(status=200, body=json.dumps(payload).encode()),
    ]
    sessions: list[FakeFetcherSession] = []

    def session_factory(**kwargs):
        session = FakeFetcherSession(responses)
        sessions.append(session)
        return session

    monkeypatch.setattr(repo_mod, "FetcherSession", session_factory)
    result = RepositoryClient().fetch_search("sistem informasi")

    assert result["result"] == 1
    assert len(sessions[0].calls) == 4
    assert sessions[0].calls[1]["headers"]["X-Search-Token"] == "token-lama"
    assert sessions[0].calls[3]["headers"]["X-Search-Token"] == "token-baru"


def test_repository_fetch_recent_uses_latest_page(monkeypatch):
    import app.modules.repository as repo_mod

    calls: list[str] = []
    body = (FIXTURES / "repo_latest.html").read_text(encoding="utf-8").encode()

    class FakeFetcher:
        @staticmethod
        def get(url, timeout=None, impersonate=None, proxy=None):
            calls.append(url)
            return SimpleNamespace(status=200, body=body)

    monkeypatch.setattr(repo_mod, "Fetcher", FakeFetcher)
    html = RepositoryClient().fetch_recent(page=2)
    assert html
    assert calls == ["https://repository.bsi.ac.id/repo/latest?page=2"]


def test_repository_fetch_item_uses_viewitem_fallback(monkeypatch):
    import app.modules.repository as repo_mod

    calls: list[str] = []
    body = (FIXTURES / "repo_item.html").read_text(encoding="utf-8").encode()

    class FakeFetcher:
        @staticmethod
        def get(url, timeout=None, impersonate=None, proxy=None):
            calls.append(url)
            return SimpleNamespace(status=200, body=body)

    monkeypatch.setattr(repo_mod, "Fetcher", FakeFetcher)
    html = RepositoryClient().fetch_item("333333")
    assert html
    assert calls == ["https://repository.bsi.ac.id/index.php/repo/viewitem/333333"]


def test_parse_journal_catalog():
    sample_html = """
    <ul>
      <li><a href="/ejurnal/index.php/Bianglala/">Bianglala Informatika</a></li>
      <li><a href="/ejurnal/index.php/wanastra/">Wanastra: Jurnal Bahasa dan Sastra</a></li>
      <li><a href="https://ejournal.bsi.ac.id/ejurnal/index.php/khatulistiwa/">Jurnal Khatulistiwa</a></li>
    </ul>
    """
    catalog = parse_journal_catalog(sample_html)
    assert len(catalog) == 3
    assert catalog[0]["slug"] == "bianglala"
    assert catalog[1]["slug"] == "wanastra"
    assert catalog[2]["slug"] == "khatulistiwa"
