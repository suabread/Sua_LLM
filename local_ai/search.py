"""Issue one approved search query. Never follow links from search results."""

from html.parser import HTMLParser
import html
import re
from urllib.parse import parse_qs, urlsplit

import httpx


class Results(HTMLParser):
    def __init__(self):
        super().__init__()
        self.field = None
        self.rows = []

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        if tag == "a" and "result__a" in classes:
            url = attr.get("href") or ""
            parsed = urlsplit(url)
            if parsed.hostname in ("duckduckgo.com", "html.duckduckgo.com"):
                url = parse_qs(parsed.query).get("uddg", [""])[0]
            self.rows.append(dict(url=url, title="", snippet=""))
            self.field = "title"
        if "result__snippet" in classes and self.rows:
            self.field = "snippet"

    def handle_endtag(self, tag):
        if tag == "a":
            self.field = None

    def handle_data(self, data):
        if self.field:
            self.rows[-1][self.field] += data


def search(query):
    with httpx.Client(timeout=12, trust_env=False, headers={
        "User-Agent": "Sua_LLM/1.0 (https://github.com/suabread/Sua_LLM)"
    }) as client:
        try:
            response = client.get("https://html.duckduckgo.com/html/", params={"q": query})
            parser = Results()
            parser.feed(response.raise_for_status().text)
            rows = [r for r in parser.rows if r["title"].strip()
                    and r["url"].startswith(("https://", "http://")) and len(r["url"]) < 1024]
        except (httpx.HTTPError, ValueError):
            rows = []
        if not rows:
            response = client.get("https://ko.wikipedia.org/w/api.php", params={
                "action": "query", "list": "search", "srsearch": query, "srlimit": 5, "format": "json",
            })
            items = response.raise_for_status().json()["query"]["search"]
            rows = [dict(title=i["title"], url=f"https://ko.wikipedia.org/?curid={int(i['pageid'])}",
                         snippet=html.unescape(re.sub("<[^>]+>", "", i["snippet"]))) for i in items]
        if not rows:
            raise ValueError("검색 결과가 없습니다. 검색어를 바꿔 주세요.")
        return [dict(title=r["title"].strip()[:160], url=r["url"],
                     snippet=" ".join(r["snippet"].split())[:350]) for r in rows[:5]]
