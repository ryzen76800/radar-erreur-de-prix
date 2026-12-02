import re
import time
import html
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

SITEMAP = "https://www.ldlc.com/products_sitemap.xml"
NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"

class Metadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self.in_title = False
        self.og_title = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "title":
            self.in_title = True
        if tag == "meta" and attrs.get("property") == "og:title":
            self.og_title = attrs.get("content", "")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data

def lire(url, limite=1000000):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "RadarPrix/1.0 (personal research)"}
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        data = r.read(limite + 1)
        if len(data) > limite:
            raise ValueError("Reponse trop volumineuse")
        return data

try:
    root = ET.fromstring(lire(SITEMAP, 10000000))
    urls = [
        e.text for e in root.iter(NS + "loc")
        if e.text and re.fullmatch(
            r"https://www\.ldlc\.com/fiche/PB\d+\.html",
            e.text.strip()
        )
    ][:1000]

    print("References examinees :", len(urls))

    for position in [0, 200, 500, 900]:
        if position >= len(urls):
            continue

        url = urls[position]
        print("\nProduit :", url)

        try:
            page = lire(url, 1500000).decode(
                "utf-8", errors="replace"
            )
            meta = Metadata()
            meta.feed(page)
            title = html.unescape(
                meta.og_title or meta.title
            ).strip()

            print("Titre :", title[:200] or "Non trouve")
        except urllib.error.HTTPError as e:
            print("HTTP :", e.code)
        except Exception as e:
            print("Erreur :", type(e).__name__)

        time.sleep(2)

except Exception as e:
    print("Erreur sitemap :", type(e).__name__, str(e)[:120])
