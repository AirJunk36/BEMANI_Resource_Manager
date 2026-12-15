"""Read standard BMS table data from an HTML page, header or data URL."""

from dataclasses import dataclass
import hashlib
from html.parser import HTMLParser
import json
import re
import ssl
import sys
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from .bms import difficulty_id, named_difficulty


MAX_BYTES = 16 * 1024 * 1024
HASHES = (("sha256", 64), ("md5", 32))


class TablePage(HTMLParser):
    header = ""

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            values = dict(attrs)
            if (values.get("name") or "").strip().casefold() == "bmstable" and not self.header:
                self.header = (values.get("content") or "").strip()


def download(url):
    try:
        parts = urlsplit(url)
    except ValueError:
        raise ValueError("请输入有效的 HTTP 或 HTTPS 难度表地址") from None
    if parts.scheme not in {"https", "http"} or not parts.hostname or parts.username is not None:
        raise ValueError("请输入有效的 HTTP 或 HTTPS 难度表地址")
    try:
        request = Request(url, headers={"User-Agent": "BEMANI Resource Manager",
                                        "Accept": "application/json, text/html, */*"})
        context = ssl.create_default_context()
        if sys.platform == "darwin" and not context.get_ca_certs():
            context.load_verify_locations("/etc/ssl/cert.pem")
        with urlopen(request, timeout=12, context=context) as response:
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError("在线难度表文件过大")
            return response.geturl(), raw.decode(response.headers.get_content_charset() or "utf-8-sig")
    except (OSError, UnicodeError, LookupError):
        raise ValueError("无法读取在线难度表") from None


@dataclass(frozen=True)
class Rating:
    label: str
    order: float | None
    difficulty: int | None


def rating(row, symbol, order):
    level = row.get("level")
    label = str(level).strip() if isinstance(level, (str, int, float)) else ""
    rank = order.get(label)
    if rank is None and re.fullmatch(r"\d{1,5}(?:\.\d{1,4})?", label):
        rank = float(label)
    difficulty = difficulty_id(row.get("difficulty")) or named_difficulty(label)
    return Rating((symbol + label)[:64] if label else "", rank, difficulty)


def table_json(text):
    try:
        return json.loads(text.lstrip("\ufeff"))
    except (json.JSONDecodeError, RecursionError):
        raise ValueError("BMS 难度表格式无效") from None


def ratings(url, paths):
    base, text = download(url.strip())
    page = TablePage()
    if text.lstrip("\ufeff \r\n\t").startswith("<"):
        page.feed(text)
        if not page.header:
            raise ValueError("网页没有 BMS 难度表")
        base, text = download(urljoin(base, page.header))
    data = table_json(text)
    header = data if isinstance(data, dict) else {}
    if header:
        data_url = header.get("data_url")
        if not isinstance(data_url, str) or not data_url.strip():
            raise ValueError("BMS 难度表格式无效")
        _, text = download(urljoin(base, data_url.strip()))
        data = table_json(text)
    if not isinstance(data, list):
        raise ValueError("BMS 难度表格式无效")

    wanted = {}
    for path in paths:
        raw = path.read_bytes()
        for kind, _ in HASHES:
            digest = hashlib.new(kind, raw, usedforsecurity=False).hexdigest()
            wanted.setdefault((kind, digest), []).append(path)
    level_order = header.get("level_order", [])
    order = {str(item): i for i, item in enumerate(level_order)} if isinstance(level_order, list) else {}
    symbol = str(header.get("symbol") or "")
    matched, priority = {}, {}
    for row in data:
        if not isinstance(row, dict):
            continue
        for i, (kind, size) in enumerate(HASHES):
            key = row.get(kind)
            if not isinstance(key, str) or len(key) != size:
                continue
            for path in wanted.get((kind, key.lower()), ()):
                if i < priority.get(path, len(HASHES)):
                    matched[path] = rating(row, symbol, order)
                    priority[path] = i
    return matched
