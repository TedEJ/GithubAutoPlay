"""Helpers for the build tests: a fake fetch layer and invented sources and feeds.

Nothing here touches the network. Hosts are `*.example.invalid`, headlines are invented.
"""
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from newsreader.fetch import FetchError

APP = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 11, 13, 12, 0, 0, tzinfo=timezone.utc)
FEED_URL = "https://news.example.invalid/politics/rss.xml"
ROBOTS_URL = "https://news.example.invalid/robots.txt"
BROWSER_FEED_URL = "https://live.example.invalid/atom.xml"


def _symlinks_work():
    """Try once to create a link; only this probe decides whether symlink tests are skipped."""
    with tempfile.TemporaryDirectory() as folder:
        try:
            os.symlink(os.path.join(folder, "target"), os.path.join(folder, "link"))
        except (OSError, NotImplementedError):  # e.g. WinError 1314 without the privilege
            return False
    return True


SYMLINKS_AVAILABLE = _symlinks_work()
requires_symlinks = pytest.mark.skipif(not SYMLINKS_AVAILABLE, reason="symlinks are not available")


TOPICS = [
    {"id": "all-news", "label": "Alla nyheter"},
    {"id": "politics", "label": "Politik", "keywords": "politics-keywords.json"},
    {"id": "nature", "label": "Natur", "keywords": "nature-keywords.json"},
    {"id": "ai", "label": "AI", "keywords": "ai-keywords.json"},
    {"id": "new-laws", "label": "Nya lagar"},
]


def politics(url=FEED_URL, method="keywordFilter"):
    """The `feeds` list of a source that offers only the topic politics."""
    return [{"topic": "politics", "method": method, "url": url}]


def sources_file(*sources):
    """A `sources.json` document of version 2 (R14.1)."""
    return {"version": 2, "topics": TOPICS, "sources": list(sources)}


def source(**changes):
    entry = {
        "id": "test-news", "name": "Test News", "enabled": True, "fetchedBy": "build",
        "storageAllowed": True, "homepage": "https://news.example.invalid/",
        "allowedHosts": ["example.invalid"],
        "feeds": politics(),
    }
    entry.update(changes)
    return entry


def browser_source(**changes):
    entry = source(id="live-radio", name="Live Radio", fetchedBy="browser", storageAllowed=False)
    entry["feeds"] = politics(BROWSER_FEED_URL)
    entry.update(changes)
    return entry


def rss(*items):
    """items: (title, path, pubDate) tuples -> RSS 2.0 bytes."""
    body = "".join(
        "<item><title>%s</title><link>https://news.example.invalid%s</link><pubDate>%s</pubDate>"
        "<description>Invented description</description></item>" % item for item in items)
    return ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>x</title>%s'
            "</channel></rss>" % body).encode("utf-8")


GOOD_FEED = rss(
    ("Riksdagen debatterar exempelfrågan", "/a/1", "Fri, 13 Nov 2026 11:00:00 GMT"),
    ("Regeringen presenterar ett påhittat förslag", "/a/2", "Fri, 13 Nov 2026 10:00:00 GMT"),
    ("Vädret blir fint i helgen", "/a/3", "Fri, 13 Nov 2026 09:00:00 GMT"),
)


class FakeFetch:
    """A fake fetch layer: maps a URL to bytes, an exception, or a function (url -> bytes)."""

    def __init__(self, responses=None):
        self.responses = dict(responses or {})
        self.calls = []

    def __call__(self, url, allowed_hosts):
        self.calls.append(url)
        key = url if url in self.responses else next(
            (k for k in self.responses if k.endswith("*") and url.startswith(k[:-1])), None)  # "prefix*" key
        if key is None:
            raise FetchError("status", "HTTP status 404", 404)
        response = self.responses[key]
        if callable(response):
            response = response(url)
        if isinstance(response, Exception):
            raise response
        return response


# --- Riksdagen as in the project's own sources.json (R16, R20) ---------------------------------

RIKSDAGEN_ROBOTS = "https://data.riksdagen.se/robots.txt"
RIKSDAGEN_NEWS_URL = ("https://data.riksdagen.se/dokumentlista/?doktyp=prop,bet&sort=datum&sortorder=desc"
                      "&utformat=rss&a=s&sz=50")
RIKSDAGEN_SFS_BASE = ("https://data.riksdagen.se/dokumentlista/?doktyp=sfs&sort=datum&sortorder=desc"
                      "&utformat=rss&a=s&sz=500")


def riksdagen_sfs_url(now=NOW):
    """The address of the SFS feed that the build requests at `now` (R20.3): `dateWindowDays` 365,
    dates in Europe/Stockholm."""
    from zoneinfo import ZoneInfo
    from datetime import timedelta
    today = now.astimezone(ZoneInfo("Europe/Stockholm")).date()
    return "%s&from=%s&tom=%s" % (RIKSDAGEN_SFS_BASE, (today - timedelta(days=365)).isoformat(), today.isoformat())


def riksdagen_responses(now=NOW):
    """Responses for the real Riksdagen entry: robots.txt 404 (no rules) and one invented item per
    feed address, so a build with the project's own sources.json can run without a network."""
    stamp = now.strftime("%a, %d %b %Y %H:%M:%S GMT")
    news = rss(("Påhittad proposition", "/sv/dokument-och-lagar/dokument/proposition/x_1", stamp))
    laws = rss(("Lag (2026:9999) om något påhittat", "/sv/dokument-och-lagar/dokument/svensk-forfattningssamling/_sfs-2026-9999/", stamp))
    return {RIKSDAGEN_ROBOTS: FetchError("status", "HTTP status 404", 404),
            RIKSDAGEN_NEWS_URL: news.replace(b"news.example.invalid", b"www.riksdagen.se"),
            riksdagen_sfs_url(now): laws.replace(b"news.example.invalid", b"www.riksdagen.se")}
