"""Opens one public web page and gives its text and its links. For research.py.

Pages are written by strangers, so this is strict about where it goes. Only https, only addresses on the public internet
(never the router or anything else at home), checked again at every redirect. The connection goes to the very address that was
checked. Nothing is sent but the request itself: no cookies, no sign-in, no forms. If a site refuses, that is the end of it.

There is no real browser in here, so a page that builds itself with JavaScript is empty. A PDF is read by pdf_text.py.
"""

import http.client
import ipaddress
import json
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
import zlib
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

import certifi

MOST_BYTES = 3_000_000  # of a page, also after unpacking
MOST_PDF_BYTES = 15_000_000
PDF_S = 12  # to take the text out of a PDF
TIME_S = 12  # for one page, with its redirects
REDIRECTS = 5
LITTLE = 200  # characters. A web page with less than this probably needs a real browser
MOST_LINKS = 1500
MOST_PRICES = 60  # sizes and versions of one page
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; LocalVoiceAssistant/1.0)", "Accept": "text/html,application/xhtml+xml,text/plain,application/json,application/xml;q=0.9,*/*;q=0.5",
           "Accept-Language": "en-US,en;q=0.8", "Accept-Encoding": "gzip", "Connection": "close"}
_secure = ssl.create_default_context()
_secure.load_verify_locations(certifi.where())  # Windows has some certificates only after a browser needed them


class CantOpen(Exception):
    """The text says why."""


def clean(url: str) -> str:
    """The address in one form, so that the same page isn't opened twice. Raises CantOpen if it is no address for us."""
    try:
        parts = urlsplit(url.strip())
        host, port = (parts.hostname or "").rstrip(".").encode("idna").decode().lower(), parts.port
    except ValueError:
        raise CantOpen("that isn't a proper address") from None
    if parts.scheme not in ("http", "https") or not host or parts.username or parts.password or port not in (None, 80, 443):
        raise CantOpen("only ordinary public web pages can be opened")
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=~-._")
    return urlunsplit(("https", host, path, quote(parts.query, safe="=&%:@!$'()*+,;/?~-._"), ""))


def public(host: str) -> list[str]:
    """The addresses of this name. Raises CantOpen if one of them isn't on the public internet."""
    try:
        found = list(dict.fromkeys(entry[4][0] for entry in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)))
    except (OSError, UnicodeError):
        raise CantOpen("there is no site with that name") from None
    for one in found:
        address = ipaddress.ip_address(one.split("%")[0])
        # An IPv6 address can have an ordinary one inside it, which would be the one that is reached.
        if not address.is_global or address.is_multicast or address.version == 6 and (address.ipv4_mapped or address.sixtofour or address.teredo or one.lower().startswith("64:ff9b") or int(address) < 2**32):
            raise CantOpen("that address isn't on the public internet")
    if not found:
        raise CantOpen("there is no site with that name")
    return found


class _Connection(http.client.HTTPSConnection):
    """Connects to an address that was checked, so that the name can't lead somewhere else a moment later."""

    def __init__(self, host, addresses, timeout):
        super().__init__(host, 443, timeout=timeout, context=_secure)
        self.addresses, self.line = addresses, None

    def cut(self):
        """The time is up, whatever it is waiting for."""
        try:
            self.line and self.line.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def connect(self):
        trouble = None
        for address in self.addresses[:3]:
            try:
                plain = socket.create_connection((address, 443), self.timeout)
                break
            except OSError as e:
                trouble = e
        else:
            raise trouble or OSError("no address")
        try:
            self.sock = self.line = _secure.wrap_socket(plain, server_hostname=self.host)
        except BaseException:
            plain.close()
            raise


def _ask(url: str, end: float) -> tuple[int, dict, bytes]:
    """One request. The status, the headers and what came back."""
    parts = urlsplit(url)
    connection = _Connection(parts.hostname, public(parts.hostname), max(0.5, end - time.monotonic()))
    clock = threading.Timer(max(0.5, end - time.monotonic()), connection.cut)  # a timeout alone starts again with every byte
    clock.daemon = True
    clock.start()
    try:
        connection.request("GET", urlunsplit(("", "", parts.path, parts.query, "")), headers=HEADERS)
        answer = connection.getresponse()
        headers = {k.lower(): v for k, v in answer.getheaders()}
        if answer.status != 200:
            return answer.status, headers, b""
        unpack = zlib.decompressobj(47) if headers.get("content-encoding", "").lower() in ("gzip", "x-gzip", "deflate") else None
        body, most = b"", MOST_PDF_BYTES if "pdf" in headers.get("content-type", "").lower() else MOST_BYTES
        while len(body) < most:
            if time.monotonic() >= end:
                raise CantOpen("the site was too slow")
            piece = answer.read1(65536)
            if not piece:
                break
            body += unpack.decompress(piece, most - len(body)) if unpack else piece
        return 200, headers, body[:most]
    finally:
        clock.cancel()
        connection.close()


def fetch(url: str) -> tuple[str, str, bytes]:
    """The address it ended at, the kind of page, and the page. Raises CantOpen."""
    end = time.monotonic() + TIME_S
    for _ in range(REDIRECTS + 1):
        url = clean(url)
        try:
            status, headers, body = _ask(url, end)
        except CantOpen:
            raise
        except (OSError, http.client.HTTPException, zlib.error, ValueError) as e:
            raise CantOpen("the site was too slow" if isinstance(e, TimeoutError) or time.monotonic() >= end else "the site couldn't be reached safely" if isinstance(e, ssl.SSLError)
                           else "the site couldn't be reached") from None
        if status in (301, 302, 303, 307, 308) and headers.get("location"):
            try:
                url = urljoin(url, headers["location"])
            except ValueError:
                raise CantOpen("the site sends us to an address that isn't right") from None
            continue
        if status != 200:
            raise CantOpen({404: "the page isn't there", 410: "the page isn't there any more", 401: "it needs a sign-in", 403: "the site doesn't allow it", 429: "the site doesn't allow it now"}.get(
                status, f"the site answered with error {status}"))
        return url, headers.get("content-type", ""), body
    raise CantOpen("the site keeps sending us on")


class _Page(HTMLParser):
    """The words of a page, with table cells kept apart, and its links."""

    SKIP = {"script", "style", "template", "svg", "noscript", "iframe", "select", "button", "textarea"}
    ASIDE = {"nav", "footer", "aside"}  # their words are menus, but their links can be just what is needed
    BREAK = {"p", "div", "br", "li", "ul", "ol", "tr", "table", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "main", "header", "dt", "dd", "dl", "pre", "blockquote", "hr", "option", *ASIDE}
    EMPTY = {"br", "hr", "img", "input", "meta", "link", "source", "wbr", "area", "base", "col", "embed", "track", "param"}

    def __init__(self, url):
        super().__init__()
        self.base, self.title, self.words, self.menus, self.links = url, "", [], [], []
        self.skip, self.aside, self.in_title, self.link = [], [], False, None

    def handle_starttag(self, tag, given):
        given = dict(given)
        if self.skip:
            if tag == self.skip[0]:
                self.skip.append(tag)
            return
        if tag in self.SKIP:
            self.skip.append(tag)
        elif tag == "title":
            self.in_title = not self.title
        elif tag == "base" and given.get("href"):
            try:
                self.base = urljoin(self.base, given["href"])
            except ValueError:
                pass
        elif tag == "a":
            self.end_link()
            self.link = [given.get("href") or "", [given.get("aria-label") or given.get("title") or ""], bool(self.aside)]
        elif tag == "img" and self.link and given.get("alt"):
            self.link[1].append(given["alt"])
        elif tag in ("td", "th"):
            self.words.append(" | ")
        if tag in self.ASIDE:
            self.aside.append(tag)
        if tag in self.BREAK:
            self.words.append("\n")

    def handle_startendtag(self, tag, given):
        self.handle_starttag(tag, given)
        if tag not in self.EMPTY:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip[0]:
                self.skip.pop()
            return
        if tag == "title":
            self.in_title = False
        elif tag == "a":
            self.end_link()
        if self.aside and tag == self.aside[-1]:
            self.aside.pop()
        if tag in self.BREAK:
            self.words.append("\n")

    def handle_data(self, data):
        if self.skip:
            return
        if self.in_title:
            self.title += data
            return
        if self.link:
            self.link[1].append(data)
        self.words.append(data) if not self.aside else self.menus.append(data)

    def end_link(self):
        if self.link and len(self.links) < MOST_LINKS:
            self.links.append((self.link[0], " ".join(" ".join(self.link[1]).split())[:120], self.link[2]))
        self.link = None


ENCODINGS = re.compile(r"utf-?(8|16)|(us-)?ascii|iso-?8859-\d+|latin-?1|windows-\d+|cp\d+|gbk|gb2312|gb18030|big5|shift[_-]jis|euc-(jp|kr)|koi8-[ru]", re.I)


def _decode(kind: str, body: bytes) -> str:
    named = re.search(r"charset=[\"']?([\w.-]+)", kind, re.I) or re.search(rb"<meta[^>]{0,200}charset=[\"']?([\w.-]+)", body[:3000], re.I)
    name = named[1].decode() if named and isinstance(named[1], bytes) else named[1] if named else "utf-8"
    if not ENCODINGS.fullmatch(name):  # Python knows some very odd ones, which can fail or take for ever
        name = "utf-8"
    try:
        return body.decode(name, "replace")
    except (LookupError, ValueError):
        return body.decode("utf-8", "replace")


def tidy(text: str) -> str:
    text = re.sub(r"[^\S\n]+", " ", text.replace("\x00", ""))
    text = re.sub(r"(?: ?\| ?){2,}", " | ", text)
    return re.sub(r" ?\n[\n ]*", "\n", text).strip(" \n|")


def prices(page: str) -> str:
    """What a shop's page tells search engines and its own scripts: the price of each size or version. On the page it often shows only after a click."""
    found, decoder = {}, json.JSONDecoder()

    def add(name, price, currency="", stock=None):
        name = tidy(str(name or ""))[:100]
        try:
            price = f"{float(price):.2f}"
        except (TypeError, ValueError):
            return
        if name and len(found) < MOST_PRICES:
            found.setdefault((name, price), f"{name}: {price} {str(currency or '')[:3]}".strip() + ("" if stock is None else ", in stock" if stock else ", sold out"))

    def product(item, name="", depth=0):
        if depth > 8:
            return
        if isinstance(item, list):
            for x in item[:200]:
                product(x, name, depth + 1)
        elif isinstance(item, dict):
            name = item.get("name") if "Product" in str(item.get("@type")) and item.get("name") else name
            for offer in (offers if isinstance(offers := item.get("offers"), list) else [offers])[:200]:
                if isinstance(offer, dict):
                    if "lowPrice" in offer:
                        add(f"{name}, from", offer["lowPrice"], offer.get("priceCurrency"))
                    stock = str(offer.get("availability") or "").lower()
                    more = offer.get("priceSpecification")
                    price = offer.get("price") or (next((x.get("price") for x in (more if isinstance(more, list) else [more]) if isinstance(x, dict)), None))
                    add(offer.get("name") or name, price, offer.get("priceCurrency"), None if not stock else not re.search("outofstock|soldout|discontinued", stock))
            for key in ("@graph", "hasVariant", "mainEntity", "itemListElement", "item", "offers"):
                if key in item:
                    product(item[key], name, depth + 1)

    for m in list(re.finditer(r'"(?:variants|productVariants)"\s*:\s*(?=\[\s*\{)', page))[:5]:  # first, because these name the sizes best
        try:
            items = decoder.raw_decode(page, m.end())[0]
        except (ValueError, RecursionError):
            continue
        for x in items[:200]:
            if isinstance(x, dict):
                price, whole = x.get("price"), x.get("title") or x.get("name")
                if isinstance(price, dict):
                    add(whole, price.get("amount"), price.get("currencyCode"))
                elif isinstance(price, int) and not isinstance(price, bool):  # in cents
                    add(whole, price / 100, "", x.get("available"))
                else:
                    add(whole, price, "", x.get("available"))
    for m in list(re.finditer(r"<script[^>]{0,200}application/ld\+json[^>]{0,200}>(.*?)</script>", page, re.S | re.I))[:20]:
        try:
            product(json.loads(m[1]))
        except (ValueError, RecursionError):
            continue
    return "\n".join(found.values())


def _pdf(url: str, body: bytes) -> dict:
    """The text of a PDF, read by a program of its own that is stopped if it takes too long."""
    try:
        done = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).with_name("pdf_text.py"))], input=body, capture_output=True, timeout=PDF_S,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        found = json.loads(done.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        raise CantOpen("it is a PDF that couldn't be read") from None
    if found.get("trouble"):
        raise CantOpen(found["trouble"])
    if len(text := tidy(found["text"])) < 40:
        raise CantOpen("it is a PDF with pictures only, without text")
    return {"url": url, "site": site(url), "title": tidy(found["title"])[:150], "text": text, "prices": "", "links": []}


def read(url: str) -> dict:
    """Open a page. Gives url, site, title, text, prices, and links as (address, words). Raises CantOpen."""
    url, kind, body = fetch(url)
    plain = kind.split(";")[0].strip().lower()
    if "pdf" in plain or body.startswith(b"%PDF-"):
        return _pdf(url, body)
    if plain and not re.match(r"text/|application/(json|xml|xhtml\+xml|rss\+xml|atom\+xml|ld\+json)", plain) or b"\x00" in body[:1000]:
        raise CantOpen("it isn't a page with text")
    text = _decode(kind, body)
    if plain not in ("", "text/html", "application/xhtml+xml") or not plain and "<" not in text[:500]:
        return {"url": url, "site": site(url), "title": "", "text": tidy(text), "prices": "", "links": []}
    page = _Page(url)
    try:
        page.feed(text)
        page.close()
    except (ValueError, AssertionError, RecursionError):  # a badly broken page: what was read so far
        pass
    page.end_link()
    links, seen = [], {url}
    for href, words, _ in sorted(page.links, key=lambda link: link[2]):  # those in the text first, and then the menus
        try:
            to = clean(urljoin(page.base, href))
        except (CantOpen, ValueError):
            continue
        if to not in seen and not re.search(r"\.(?:bin|zip|gz|exe|msi|dmg|img|iso|png|jpe?g|gif|webp|svg|mp[34]|mov|avi|css|js|ico|woff2?|apk|tar)$", urlsplit(to).path, re.I):
            seen.add(to)
            links.append((to, words))
    words = tidy("".join(page.words))
    if len(words) < LITTLE:  # everything is in a menu, or in one that was never closed
        words = tidy(words + "\n" + " ".join(page.menus))
    found = {"url": url, "site": site(url), "title": tidy(page.title)[:150], "text": words, "prices": prices(text), "links": links}
    if len(found["text"]) < LITTLE and not links and not found["prices"]:
        raise CantOpen("the page is empty without a real browser")
    return found


def site(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


COMMON = set("a an the of to in on at for from and or is are was were be do does did what when where which who how many much that this it its my your i me we you with by as "
             "latest newest current now today there have has can will about".split())


def words_of(text: str) -> set[str]:
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[^\W_]+(?:[.'-][^\W_]+)*", text.lower())} - COMMON


def passages(text: str, about: str, most: int) -> str:
    """The parts of a long text that have to do with the question, in their order. All of it, if it fits."""
    if len(text) <= most:
        return text
    pieces, piece = [], ""
    for line in text.split("\n"):
        for part in [line[i:i + 600] for i in range(0, len(line), 600)] or [""]:
            if len(piece) + len(part) > 600 and piece:
                pieces.append(piece)
                piece = ""
            piece += part + "\n"
    pieces.append(piece)
    wanted = words_of(about)
    found = [wanted & words_of(p) for p in pieces]
    rare = {w: 1 / sum(w in f for f in found) for w in wanted if any(w in f for f in found)}  # a word that is everywhere says little
    score = [sum(rare[w] for w in f) for f in found]
    for i in range(len(pieces)):  # what is around a good piece often has the answer
        near = max(score[i - 1] if i else 0, score[i + 1] if i + 1 < len(score) else 0)
        found[i] = score[i] + 0.4 * near + (0.5 if i == 0 else 0)
    chosen, size = set(), 0
    for i in sorted(range(len(pieces)), key=lambda i: (-found[i], i)):
        if size + len(pieces[i]) > most:
            break
        chosen.add(i)
        size += len(pieces[i])
    out, last = [], -1
    for i in sorted(chosen):
        out.append(("[…]\n" if i != last + 1 else "") + pieces[i])
        last = i
    return "".join(out) + ("[…]" if last != len(pieces) - 1 else "")
