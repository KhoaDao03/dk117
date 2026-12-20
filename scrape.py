"""Normalize public English Zendesk articles without scraping page chrome."""
import hashlib
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup
from markdownify import MarkdownConverter

HOST = "support.optisigns.com"
INDEX = f"https://{HOST}/api/v2/help_center/en-us/articles.json?per_page=100&sort_by=updated_at&sort_order=desc"


@dataclass(frozen=True)
class Article:
    id: str
    title: str
    url: str
    body: str

    @property
    def header(self):
        return f"# {self.title}\n\nArticle URL: {self.url}\n\n"

    @property
    def markdown(self):
        return self.header + self.body + "\n"

    @property
    def digest(self):
        return hashlib.sha256(self.markdown.encode()).hexdigest()

    def save(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.id}.md"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(self.markdown, encoding="utf8")
        tmp.replace(path)


class Markdown(MarkdownConverter):
    def convert_pre(self, el, text, parent_tags):
        raw = el.get_text().strip("\n")
        lang = ""
        for tag in (el, el.code):
            if tag:
                for cls in tag.get("class", []):
                    if cls.startswith("language-"):
                        lang = cls.removeprefix("language-")
        longest = max((len(m) for m in re.findall(r"`+", raw)), default=0)
        fence = "`" * max(3, longest + 1)
        return f"\n\n{fence}{lang}\n{raw}\n{fence}\n\n"


def normalize(item):
    url = item["html_url"]
    if urlsplit(url).netloc != HOST or urlsplit(url).scheme != "https":
        raise ValueError("Unexpected article origin")
    soup = BeautifulSoup(item["body"], "html.parser")
    for node in soup.select("script, style, nav, aside, footer, form, .advertisement, .ads, [hidden]"):
        node.decompose()
    for frame in soup.select("iframe[src]"):
        link = soup.new_tag("a", href=frame["src"])
        link.string = frame.get("title") or "Watch video"
        frame.replace_with(link)
    for tag in soup.select("a[href], img[src]"):
        attr = "href" if tag.name == "a" else "src"
        value = tag[attr].strip()
        if urlsplit(value).scheme.lower() not in ("", "https", "http", "mailto", "tel"):
            del tag[attr]
        else:
            tag[attr] = value.replace(" ", "%20").replace("(", "%28").replace(")", "%29")
    # Keep explicit in-page targets when Markdown's generated anchors differ.
    targets = {a["href"][1:] for a in soup.select('a[href^="#"]')}
    for anchor in soup.select("a[name]"):
        anchor["id"] = anchor["name"]
    for node in soup.select("[id]"):
        if node["id"] in targets and re.fullmatch(r"[\w:.-]+", node["id"]):
            node.insert_before(f'<a id="{node["id"]}"></a>\n\n')
    title = " ".join(item["title"].split())
    if soup.h1 and soup.h1.get_text(strip=True) == title:
        soup.h1.decompose()
    body = Markdown(heading_style="ATX", bullets="-", escape_underscores=False,
                    keep_inline_images_in=["a", "td", "th"]).convert_soup(soup).strip()
    return Article(str(int(item["id"])), title, url, body)


def fetch_page(client, url):
    if urlsplit(url).netloc != HOST or urlsplit(url).scheme != "https":
        raise ValueError("Unexpected pagination origin")
    for attempt in range(4):
        try:
            response = client.get(url)
            if response.status_code != 429 and response.status_code < 500:
                response.raise_for_status()
                return response.json()
            if attempt == 3:
                response.raise_for_status()
            delay = response.headers.get("Retry-After", "")
        except httpx.TransportError:
            if attempt == 3:
                raise
            delay = ""
        time.sleep(min(60, int(delay)) if delay.isdigit() else 2 ** attempt)


def scrape(client):
    url, seen, articles = INDEX, set(), {}
    while url:
        if url in seen:
            raise ValueError("Repeated page in Zendesk pagination")
        seen.add(url)
        page = fetch_page(client, url)
        for raw in page["articles"]:
            if raw.get("draft") or not raw.get("body"):
                continue
            article = normalize(raw)
            if article.body:
                articles.setdefault(article.id, article)
        url = page["next_page"]
    return list(articles.values())
