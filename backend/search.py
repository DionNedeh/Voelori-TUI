import json
import html as html_lib
import random
import re
import time
from datetime import datetime
import urllib.parse
import urllib.request

try:
    from bs4 import BeautifulSoup
except Exception:
    BeautifulSoup = None


def _strip_tags(html):
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html or "")).strip()
    return html_lib.unescape(text)


class SearchService:
    USER_AGENTS = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
    ]

    def web_search(self, query, settings=None, limit=5):
        settings = settings or {}
        tavily_key = (settings.get("tavily_api_key") or "").strip()
        if tavily_key:
            try:
                return self._tavily(query, tavily_key, limit=limit)
            except Exception:
                pass
        return self._duckduckgo(query, limit=limit)

    def current_date_line(self):
        return f"Current date: {datetime.now().strftime('%B %d, %Y')}."

    def quick_search_context(self, query, settings=None, limit=3, max_chars=1500, read_pages=True):
        results = self.web_search(query, settings or {}, limit=limit)
        if not results:
            return {"results": [], "context": f"{self.current_date_line()}\nNo live web results were found."}

        sections = [self.current_date_line()]
        for index, result in enumerate(results[:limit], start=1):
            url = result.get("url", "")
            excerpt = ""
            if read_pages and url:
                excerpt = self.read_url(url, max_chars=max_chars)
            sections.append(
                f"--- Source {index}: {result.get('title', 'Search Result')} ---\n"
                f"URL: {url}\n"
                f"Search Snippet: {result.get('content', '')}\n"
                f"Page Excerpt:\n{excerpt}"
            )
        return {"results": results[:limit], "context": "\n\n".join(sections)}

    def _tavily(self, query, key, limit=5):
        payload = json.dumps({
            "api_key": key,
            "query": query,
            "search_depth": "basic",
            "include_answer": False,
            "max_results": limit,
        }).encode("utf-8")
        request = urllib.request.Request("https://api.tavily.com/search", data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
        return [
            {"title": item.get("title", "Search Result"), "url": item.get("url", ""), "content": item.get("content", "")}
            for item in data.get("results", [])[:limit]
            if item.get("url")
        ]

    def _duckduckgo(self, query, limit=5):
        encoded = urllib.parse.urlencode({"q": query})
        for attempt in range(3):
            try:
                request = urllib.request.Request(
                    "https://html.duckduckgo.com/html/",
                    data=encoded.encode("utf-8"),
                    headers={"User-Agent": random.choice(self.USER_AGENTS), "Content-Type": "application/x-www-form-urlencoded"},
                )
                with urllib.request.urlopen(request, timeout=20) as response:
                    html = response.read().decode("utf-8", errors="ignore")
                results = self._parse_duckduckgo_html(html, limit=limit)
                time.sleep(0.25)
                return results
            except Exception:
                if attempt == 2:
                    return []
                time.sleep(1.0)
        return []

    def _parse_duckduckgo_html(self, html, limit=5):
        if BeautifulSoup is not None:
            soup = BeautifulSoup(html or "", "html.parser")
            results = []
            anchors = soup.select("a.result__a")
            if not anchors:
                anchors = soup.select("a.result__url")
            for anchor in anchors:
                raw_url = anchor.get("href", "")
                title = anchor.get_text(" ", strip=True) or "Search Result"
                container = anchor.find_parent(class_=re.compile(r"\bresult\b")) or anchor.parent
                snippet_node = container.select_one(".result__snippet") if container else None
                snippet = snippet_node.get_text(" ", strip=True) if snippet_node else ""
                url = self._clean_duckduckgo_url(raw_url)
                if not url:
                    continue
                results.append({"title": title, "url": url, "content": snippet})
                if len(results) >= limit:
                    break
            if results:
                return results

        results = []
        blocks = re.split(r'<div[^>]+class="[^"]*\bresult\b[^"]*"', html or "", flags=re.S)[1:]
        if not blocks:
            blocks = re.findall(r"<a[^>]+class=\"result__a\".*?</a>", html or "", flags=re.S)

        for block in blocks:
            anchor = re.search(r"<a[^>]+class=\"result__a\"[^>]*href=\"([^\"]+)\"[^>]*>(.*?)</a>", block, flags=re.S)
            if anchor:
                raw_url = anchor.group(1)
                title = _strip_tags(anchor.group(2))
            else:
                href = re.search(r"href=\"([^\"]+)\"", block)
                if not href:
                    continue
                raw_url = href.group(1)
                title = _strip_tags(block)

            snippet_match = re.search(r"<a[^>]+class=\"result__snippet\"[^>]*>(.*?)</a>", block, flags=re.S)
            if not snippet_match:
                snippet_match = re.search(r"<div[^>]+class=\"result__snippet\"[^>]*>(.*?)</div>", block, flags=re.S)
            snippet = _strip_tags(snippet_match.group(1)) if snippet_match else ""
            url = self._clean_duckduckgo_url(raw_url)
            if not url:
                continue
            results.append({"title": title or "Search Result", "url": url, "content": snippet})
            if len(results) >= limit:
                break
        return results

    @staticmethod
    def _clean_duckduckgo_url(raw_url):
        url = html_lib.unescape(urllib.parse.unquote(raw_url or ""))
        if url.startswith("//"):
            url = "https:" + url
        parsed = urllib.parse.urlparse(url)
        if "duckduckgo.com/l/" in url or parsed.path.startswith("/l/"):
            query = urllib.parse.parse_qs(parsed.query)
            url = query.get("uddg", [url])[0]
        return url

    def read_url(self, url, max_chars=4000):
        parsed = urllib.parse.urlparse(url or "")
        if parsed.scheme not in ("http", "https"):
            return f"Rejected: read_url only accepts http/https URLs, got '{parsed.scheme}'."
        try:
            request = urllib.request.Request(url, headers={"User-Agent": random.choice(self.USER_AGENTS)})
            with urllib.request.urlopen(request, timeout=20) as response:
                html = response.read().decode("utf-8", errors="ignore")
            body_start = html.find("<body")
            if body_start != -1:
                html = html[body_start:]
            text = _strip_tags(html)
            if len(text) > max_chars:
                return text[:max_chars] + "...\n[TRUNCATED]"
            return text
        except Exception as exc:
            return f"Failed to read: {exc}"
