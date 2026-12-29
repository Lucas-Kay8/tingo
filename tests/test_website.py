"""Offline checks for the static download pages published from docs/."""

import csv
import json
import runpy
from html.parser import HTMLParser
from pathlib import Path
from struct import unpack
from urllib.parse import urldefrag, urljoin
from xml.etree import ElementTree

import pytest

DOCS = Path(__file__).resolve().parents[1] / "docs"
BASE = "https://tancheng33.github.io/tingo/"
LATEST = "https://github.com/tancheng33/tingo/releases/latest"


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.meta = {}
        self.canonical = []
        self.alternates = {}
        self.links = set()
        self.ids = set()
        self.installers = []
        self.scripts = set()
        self.images = []
        self.feed(path.read_text(encoding="utf-8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids.add(a["id"])
        if tag == "meta" and "content" in a:
            self.meta[a.get("property") or a.get("name")] = a["content"]
        if tag == "link" and a.get("rel") == "canonical":
            self.canonical.append(a["href"])
        if tag == "link" and a.get("rel") == "alternate" and "hreflang" in a:
            self.alternates[a["hreflang"]] = a["href"]
        if tag == "a" and "href" in a:
            self.links.add(a["href"])
            if "data-installer" in a:
                self.installers.append((a["data-installer"], a["href"]))
        if tag == "img" and "src" in a:
            self.images.append(a)
        if tag == "script" and "src" in a:
            self.scripts.add(a["src"])


def test_desktop_share_cards_match_language_and_png_size():
    for path in (DOCS / "index.html", DOCS / "en.html", *(DOCS / "guides").glob("*.html")):
        page = Page(path)
        language = "en" if page.canonical[0] == page.alternates["en"] else "zh"
        image = f"assets/desktop-{language}.png"
        meta = page.meta
        assert meta["og:image"] == meta["twitter:image"] == BASE + image, path
        assert meta["og:image:alt"] == meta["twitter:image:alt"], path
        assert all(platform in meta["og:image:alt"] for platform in ("Mac", "Windows")), path
        with (DOCS / image).open("rb") as f:
            header = f.read(24)
        assert header.startswith(b"\x89PNG\r\n\x1a\n") and meta["og:image:type"] == "image/png"
        assert unpack(">II", header[16:24]) == (int(meta["og:image:width"]), int(meta["og:image:height"]))


def test_sitemap_matches_pages_and_language_links():
    pages = {BASE + p.relative_to(DOCS).as_posix().removesuffix("index.html"): p for p in DOCS.rglob("*.html")}
    records = ElementTree.parse(DOCS / "sitemap.xml").getroot()
    languages = {}
    for item in records:
        url = item.findtext("{*}loc")
        assert url not in languages, url
        languages[url] = {link.get("hreflang"): link.get("href") for link in item.findall("{*}link")}
    assert languages.keys() == pages.keys()
    for url, path in pages.items():
        page = Page(path)
        assert page.canonical == [url], path
        assert url in page.alternates.values(), path
        assert page.alternates == languages[url], path
        for alternate in page.alternates.values():
            assert languages[alternate] == languages[url], path


@pytest.mark.parametrize("home,guide", [("index.html", "guides/install.html"), ("en.html", "guides/install.en.html")])
def test_installers_have_a_release_fallback(home, guide):
    assert guide in Page(DOCS / home).links
    for path in (home, guide):
        page = Page(DOCS / path)
        assert sorted(page.installers) == [("aarch64.dmg", LATEST), ("x64-setup.exe", LATEST)], path
        assert BASE + "assets/downloads.js" in {urljoin(BASE + path, src) for src in page.scripts}
    assert (DOCS / "assets/downloads.js").is_file()


@pytest.mark.parametrize("home,lang,mobile", [("index.html", "zh", "ios/"), ("en.html", "en", "ios/en/")])
def test_homepage_has_static_preview_and_direct_links(home, lang, mobile):
    page = Page(DOCS / home)
    assert mobile in page.links
    store = "https://apps.apple.com/app/id6831226378"
    readme = DOCS.parent / ("README.zh-CN.md" if lang == "zh" else "README.md")
    assert store in page.links
    assert store in Page(DOCS / mobile / "index.html").links
    assert store in Page(readme).links
    demo = f"screenshots/{lang}/demo.gif"
    assert demo in page.links and (DOCS / demo).is_file()
    screenshots = [a for a in page.images if a["src"].startswith("screenshots/")]
    assert screenshots
    for image in screenshots:
        assert image["src"].startswith(f"screenshots/{lang}/")
        assert not image["src"].endswith(".gif")
        assert (DOCS / image["src"]).is_file()
        assert image.get("alt") and int(image["width"]) > 0 and int(image["height"]) > 0


@pytest.mark.parametrize("lang,ext", [("zh", ".html"), ("en", ".en.html")])
def test_mac_guide_has_static_answers_and_localized_links(lang, ext):
    guide = "guides/mac-meeting-notes" + ext
    path = DOCS / guide
    page = Page(path)
    home = "index.html" if lang == "zh" else "en.html"
    assert guide in Page(DOCS / home).links
    assert {"call", "room", "file", "import", "local", "transcript", "other"} <= page.ids
    assert "mac.js" in page.scripts and (path.parent / "mac.js").is_file()
    for name in ("install", "free-meeting-notes", "record-online-meetings", "offline-transcription"):
        source = Page(path.parent / (name + ext))
        assert any(urldefrag(href).url == path.name for href in source.links)
    for link in page.links:
        url, fragment = urldefrag(urljoin(BASE + guide, link))
        if url.startswith(BASE + "guides/"):
            target = DOCS / url.removeprefix(BASE)
            assert target.is_file(), link
            assert (".en.html" in target.name) == (lang == "en") or url in page.alternates.values()
            assert not fragment or fragment in Page(target).ids, link


class BenchmarkRows(HTMLParser):
    """Collect visible cells by transcript link, independent of language and row order."""

    def __init__(self):
        super().__init__()
        self.results = {}
        self.cells = None

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href", "")
        if tag == "a" and href.endswith(".json") and "download" in dict(attrs):
            assert href not in self.results
            self.cells = self.results[href] = []
        if tag == "td" and self.cells is not None:
            self.cells.append("")

    def handle_data(self, data):
        if self.cells:
            self.cells[-1] += data.strip()

    def handle_endtag(self, tag):
        if tag == "tr":
            self.cells = None


def test_comparison_reproduces_transcript_results():
    results = DOCS / "benchmarks/2026-12-28"
    scoring = runpy.run_path(str(results / "score.py"))
    normalize = scoring["normalize_numbers"]
    assert normalize([{"text": "１２%、8.5%、40 秒"}]) == "百分之十二百分之八点五四十秒"
    assert normalize([{"text": "18 秒"}]) != normalize([{"text": "八秒"}])

    report = (results / "README.md").read_text(encoding="utf-8")
    expected = {}
    for path in results.glob("*.json"):
        errors, length, raw_errors, raw_length, groups, matched, duration = scoring["measure"](path)
        row = next(line for line in report.splitlines() if f"]({path.name})" in line)
        assert f"{errors} ({errors / length:.2%}) | {raw_errors} ({raw_errors / raw_length:.2%})" in row
        assert f"| {groups} | {matched:,} ms ({matched / duration:.2%})" in row
        expected[f"../benchmarks/{results.name}/{path.name}"] = [
            f"{errors / length:.2%} ({errors}/{length})",
            str(groups),
            f"{matched / duration:.2%}",
        ]
    assert len(expected) == 4
    for filename in ("meeting-tools.html", "meeting-tools.en.html"):
        page = BenchmarkRows()
        page.feed((DOCS / "guides" / filename).read_text(encoding="utf-8"))
        page.close()
        assert page.results == expected, filename


def test_trial_sheet_lists_the_tools_in_both_guides():
    with (DOCS / "guides/trial.csv").open(encoding="utf-8-sig", newline="") as stream:
        header, *tools = csv.reader(stream)
    names = [row[0].split()[0] for row in tools]
    assert len(set(names)) == len(tools) == 6
    assert all(len(row) == len(header) for row in tools)
    for filename in ("meeting-tools.html", "meeting-tools.en.html"):
        guide = DOCS / "guides" / filename
        assert "trial.csv" in Page(guide).links
        sources = guide.read_text(encoding="utf-8").split("</table>", 1)[0]
        assert all(name in sources for name in names)


class VoiceMemoPage(Page):
    def __init__(self, path):
        self.clips = []
        self.assets = set()
        self.downloads = set()
        super().__init__(path)

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        a = dict(attrs)
        if tag == "audio":
            self.audio = a["src"]
        if tag == "link" and a.get("rel") in {"stylesheet", "icon"}:
            self.assets.add(a["href"])
        if tag == "a" and "data-end" in a:
            self.clips.append((a["href"], a["data-end"]))
        if tag == "a" and "download" in a:
            self.downloads.add(a["href"])


@pytest.mark.parametrize("locale,subdir,ext", [("zh", "ios/", ".html"), ("en", "ios/en/", ".en.html")])
def test_voice_memo_discovery_and_downloads(locale, subdir, ext):
    guide = subdir + "voice-memos/"
    page = VoiceMemoPage(DOCS / guide / "index.html")
    help_page = Page(DOCS / subdir / "index.html")
    assert "voice-memos/" in help_page.links
    assert guide in Page(DOCS / ("index.html" if locale == "zh" else "en.html")).links
    readme = DOCS.parent / ("README.zh-CN.md" if locale == "zh" else "README.md")
    assert BASE + guide in Page(readme).links
    for guide_name in ("offline-transcription", "free-meeting-notes", "interview-notes"):
        source = Page(DOCS / "guides" / (guide_name + ext))
        assert any(
            urljoin(source.canonical[0], url) == BASE + guide and anchor in page.ids
            for url, anchor in map(urldefrag, source.links)
        )
    for link in page.links | page.assets | page.scripts | {a["src"] for a in page.images}:
        url, fragment = urldefrag(urljoin(BASE + guide, link))
        if url.startswith(BASE):
            target = DOCS / url.removeprefix(BASE)
            if target.is_dir():
                target /= "index.html"
            assert target.is_file(), link
            if target.suffix == ".html":
                assert not fragment or fragment in Page(target).ids, link
    assert {"import", "offline", "privacy", "sample", "transcript", "download"} <= page.ids
    campaign = "pt=129748054&ct=ios-guides&mt=8"
    assert f"https://apps.apple.com/app/apple-store/id6831226378?{campaign}" in page.links
    assert page.meta["apple-itunes-app"] == f"app-id=6831226378, affiliate-data={campaign}"
    image = f"ios/voice-memos-{locale}.png"
    assert page.meta["og:image"] == page.meta["twitter:image"] == BASE + image
    with (DOCS / image).open("rb") as f:
        header = f.read(24)
    assert header.startswith(b"\x89PNG\r\n\x1a\n") and unpack(">II", header[16:24]) == (1200, 630)


@pytest.mark.parametrize("subdir,language", [("ios/", "zh-Hans"), ("ios/en/", "en")])
def test_voice_memo_claims_and_audio_match_the_sample(subdir, language):
    path = DOCS / subdir / "voice-memos" / "index.html"
    page = VoiceMemoPage(path)
    html = path.read_text(encoding="utf-8")
    data = json.loads(html.split('<script type="application/ld+json">')[1].split("</script>")[0])
    assert data["inLanguage"] == language
    assert data["url"] == page.meta["og:url"] == page.canonical[0]
    assert data["description"] == page.meta["description"] == page.meta["og:description"]
    assert data["about"]["@id"] == BASE + "ios/#mobile"
    assert data["about"]["downloadUrl"] in Page(DOCS / subdir / "index.html").links
    assert data["citation"] in page.links
    assert data["associatedMedia"]["contentUrl"] == urljoin(data["url"], page.audio) == BASE + "guides/sample.m4a"
    assert page.audio in page.downloads
    sample = DOCS.parent / "src/tingo/sample"
    transcript = json.loads((sample / "transcript.json").read_text(encoding="utf-8"))
    assert (DOCS / "guides/sample.m4a").read_bytes() == (sample / transcript["source"]).read_bytes()
    timings = {(line["start_ms"], line["end_ms"]) for line in transcript["sentences"]}
    assert len(set(page.clips)) == 3
    for link, end in page.clips:
        audio, time = urldefrag(link)
        assert audio == page.audio and time.startswith("t=")
        start = float(time.removeprefix("t="))
        assert (round(start * 1000), round(float(end) * 1000)) in timings
        assert f"{int(start) // 60:02}:{int(start) % 60:02} · " in html
    if language == "zh-Hans":
        assert all(line["text"] in html for line in transcript["sentences"])
