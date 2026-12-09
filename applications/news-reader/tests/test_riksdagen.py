"""Riksdagen as a build source (F6: R16.1 to R16.4, R16.6, R16.7, R9.1 `linkHosts`).

Uses hand-written, invented samples in the shape of the Riksdag document list and the
project's own `sources.json` (the real entry is `enabled: true` since D48, which reversed D41;
Nya lagar, R20, comes from the SFS feed with the dates of the run). Nothing touches the network.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from newsreader.build import build
from newsreader.fetch import FetchError
from newsreader.parse import MAX_RESPONSE_BYTES, FeedError, parse_rss
from newsreader.select import check_url
from newsreader.timeutil import display_time, parse_time, published_utc
from tests.fakes import APP, NOW, RIKSDAGEN_SFS_BASE, FakeFetch, riksdagen_sfs_url
from tests.test_build import ROBOTS_OK, previous_v2, run, source_entry

FEED_URL = ("https://data.riksdagen.se/dokumentlista/?doktyp=prop,bet&sort=datum&sortorder=desc"
            "&utformat=rss&a=s&sz=50")
ROBOTS = "https://data.riksdagen.se/robots.txt"
BASE = "https://www.riksdagen.se/sv/dokument-och-lagar/dokument/"
SAMPLE = (APP / "tests" / "fixtures" / "rss_riksdagen_shape.xml").read_bytes()
SFS_SAMPLE = (APP / "tests" / "fixtures" / "rss_riksdagen_sfs_shape.xml").read_bytes()
SFS_URL = riksdagen_sfs_url(NOW)  # the address of the run at NOW (R20.3)
SFS_ANY = RIKSDAGEN_SFS_BASE + "&from=*"  # the address of a run at any time (a "prefix*" key of FakeFetch)
LAWS = BASE + "svensk-forfattningssamling/"
NOT_FOUND = FetchError("status", "HTTP status 404", 404)  # R6.6: no rules, allowed


def real_riksdagen(enabled=True):
    sources = json.loads((APP / "sources.json").read_text(encoding="utf-8"))["sources"]
    entry = next(s for s in sources if s["id"] == "riksdagen")
    return {**entry, "enabled": enabled}


def setup(project, enabled=True):
    project.write_sources(real_riksdagen(enabled))


def items_of(document):
    return {i["url"][len(BASE):]: i for i in document["items"]}


def feed(*items, channel=""):
    """items: (title, link, pubDate) -> RSS 2.0 bytes in the Riksdag shape."""
    body = "".join("<item><title>%s</title><link>%s</link><pubDate>%s</pubDate>"
                   "<description>bet. 2026/27:X</description></item>" % i for i in items)
    return ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>x</title>%s%s'
            "</channel></rss>" % (channel, body)).encode("utf-8")


def good_fetch(body=SAMPLE, laws=SFS_SAMPLE):
    return FakeFetch({ROBOTS: NOT_FOUND, FEED_URL: body, SFS_ANY: laws})


def news_only(document):
    """The items of the document that do not belong to Nya lagar (the prop and bet feed)."""
    return [i for i in document["items"] if "new-laws" not in i["topics"]]


def laws_only(document):
    return [i for i in document["items"] if "new-laws" in i["topics"]]


# ---- the sample ---------------------------------------------------------

def test_the_sample_gives_six_news_items_and_four_laws_with_title_link_and_time_only(project):
    setup(project)
    fetch = good_fetch()
    document = run(project, fetch)
    assert source_entry(document, "riksdagen")["status"] == "ok"
    assert len(news_only(document)) == 6 and len(laws_only(document)) == 4
    assert len(document["items"]) == 10
    for item in document["items"]:
        assert set(item) == {"id", "sourceId", "sourceName", "title", "url", "published",
                             "publishedDisplay", "topics"}
        assert item["sourceId"] == "riksdagen" and item["sourceName"] == "Riksdagen"
        assert item["url"].startswith(BASE)


def test_one_robots_read_and_two_feed_requests_for_the_four_feed_entries(project):
    # R16.3, R16.4, R20.3: the feed host is data.riksdagen.se; the build never fetches www.riksdagen.se.
    # The three news entries share one request; the laws are a second one, dated by the clock of the run.
    setup(project)
    fetch = good_fetch()
    run(project, fetch)
    assert fetch.calls == [ROBOTS, FEED_URL, SFS_URL]
    assert all("://www.riksdagen.se" not in call for call in fetch.calls)


def test_robots_404_means_allowed_and_robots_rules_are_obeyed(project):
    setup(project)
    blocked = FakeFetch({ROBOTS: b"User-agent: *\nDisallow: /dokumentlista/\n", FEED_URL: SAMPLE, SFS_ANY: SFS_SAMPLE})
    document = run(project, blocked)
    assert source_entry(document, "riksdagen")["status"] == "blocked-by-robots"
    assert document["items"] == []
    assert blocked.calls == [ROBOTS]  # robots.txt is read once for both addresses (R15.2)


def test_topics_all_news_and_politics_for_every_item_and_ai_by_the_title_only(project):
    setup(project)
    items = items_of({"items": news_only(run(project, good_fetch()))})
    assert len(items) == 6
    ai = [i for i in items.values() if "ai" in i["topics"]]
    assert [i["title"] for i in ai] == ["Betänkande om AI i offentlig sektor"]
    # An AI word only in the description gives no AI topic (matchOn title, R16.2).
    water = items["betankande/vattenforsorjning_hc01mju2"]
    assert water["topics"] == ["all-news", "politics"]
    for item in items.values():
        assert item["topics"][:2] == ["all-news", "politics"]


def test_there_is_no_nature_item_even_for_a_nature_headline(project):
    setup(project)
    document = run(project, good_fetch())
    wolf = items_of(document)["betankande/vargen_hc01mju3"]
    assert wolf["title"] == "Betänkande om skydd av vargen och naturreservat"
    assert wolf["topics"] == ["all-news", "politics"]
    assert all("nature" not in i["topics"] for i in document["items"])
    feeds = source_entry(document, "riksdagen")["feeds"]
    assert [f["topic"] for f in feeds] == ["all-news", "politics", "ai", "new-laws"]
    assert [f["itemCount"] for f in feeds] == [6, 6, 1, 4]


def test_budget_items_with_the_same_number_are_distinct_items(project):
    # Duplicates are removed by normalised link (R5.3), not by title or number: the budget
    # propositions share "prop. 2026/27:1" but have different titles and links.
    setup(project)
    items = items_of(run(project, good_fetch()))
    one = items["proposition/budgetpropositionen-for-2027_hc031-uo1"]
    two = items["proposition/budgetpropositionen-for-2027_hc031-uo2"]
    assert one["id"] != two["id"]
    assert one["title"] == "Budgetpropositionen för 2027 – Utgiftsområde 1 Rikets styrelse"
    assert two["title"].endswith("Utgiftsområde 2 Samhällsekonomi")


def test_the_same_link_twice_is_still_one_item(project):
    setup(project)
    link = BASE + "proposition/x_hc1"
    body = feed(("Första rubriken", link, "Fri, 13 Nov 2026 10:00:00 +0200"),
                ("Andra rubriken", link + "?a=1", "Fri, 13 Nov 2026 09:00:00 +0200"))
    items = news_only(run(project, good_fetch(body)))
    assert [i["title"] for i in items] == ["Första rubriken"]


def test_titles_are_cleaned_and_never_cut(project):
    setup(project)
    items = items_of(run(project, good_fetch()))
    assert items["betankande/ai-i-offentlig-sektor_hc01ku4"]["title"] == "Betänkande om AI i offentlig sektor"
    long_title = "Betänkande " + "mycket långt ".join([""] * 40) + "slut"
    body = feed((long_title, BASE + "betankande/long_hc1", "Fri, 13 Nov 2026 10:00:00 +0200"))
    assert news_only(run(project, good_fetch(body)))[0]["title"] == " ".join(long_title.split())


def test_description_author_guid_and_images_never_reach_the_output(project):
    setup(project)
    run(project, good_fetch())
    text = (project.out / "news.json").read_text(encoding="utf-8")
    for forbidden in ("prop. 2026/27", "bild-exempel", "logo-exempel", "riksdagsinformation",
                      "data.riksdagen.se", ".png", "Handlar om artificiell"):
        assert forbidden not in text


def test_the_parser_reads_only_title_link_and_pubdate_of_the_items():
    entries = parse_rss(SAMPLE)
    assert len(entries) == 6
    assert entries[0].link == BASE + "proposition/exempelproposition-om-skatt_hc0310"
    assert entries[0].time_text == "Fri, 13 Nov 2026 10:17:04 +0200"
    assert not any("riksdagsinformation" in e.title + e.link + e.time_text for e in entries)


# ---- the real file ------------------------------------------------------

def test_the_real_file_has_riksdagen_enabled_so_it_is_fetched(project, tmp_path):
    # R16.9, D48: the owner switched Riksdagen on again on 2026-12-09 (D41 reversed); the credit text is on the page.
    sources = json.loads((APP / "sources.json").read_text(encoding="utf-8"))["sources"]
    assert next(s for s in sources if s["id"] == "riksdagen")["enabled"] is True
    fetch = FakeFetch({"https://www.svt.se/robots.txt": ROBOTS_OK, ROBOTS: NOT_FOUND, FEED_URL: SAMPLE,
                       SFS_URL: SFS_SAMPLE})
    document = build(tmp_path / "out", NOW, fetch)  # the project's own sources.json
    assert [s["id"] for s in document["sources"]] == ["svt", "riksdagen"]
    assert source_entry(document, "riksdagen")["status"] == "ok"
    assert {i["sourceId"] for i in document["items"]} == {"riksdagen"}  # SVT has no response here: error, no items
    assert fetch.calls[-3:] == [ROBOTS, FEED_URL, SFS_URL]


# ---- failure isolation --------------------------------------------------

BAD_RESPONSES = {
    "malformed": b"<rss version='2.0'><channel><item><title>x</title></channel>",
    "not rss": b"<html><body>Tekniskt fel</body></html>",
    "empty body": b"",
    "no items": feed(),
    "oversized": b"<rss><channel>" + b"x" * (MAX_RESPONSE_BYTES + 1) + b"</channel></rss>",
    "http 500": FetchError("status", "HTTP status 500", 500),
    "timeout": FetchError("timeout", "timed out"),
    "unexpected exception": RuntimeError("boom"),
}


@pytest.mark.parametrize("name", list(BAD_RESPONSES))
def test_a_bad_riksdagen_response_fails_only_riksdagen(project, name):
    sources = json.loads((APP / "sources.json").read_text(encoding="utf-8"))["sources"]
    svt = next(s for s in sources if s["id"] == "svt")
    project.write_sources(svt, real_riksdagen())
    svt_body = feed(("Exempelnyhet från SVT", "https://www.svt.se/nyheter/inrikes/a",
                     "Fri, 13 Nov 2026 11:00:00 GMT"))
    fetch = FakeFetch({"https://www.svt.se/robots.txt": ROBOTS_OK, ROBOTS: NOT_FOUND,
                       "https://www.svt.se/nyheter/rss.xml": svt_body,
                       "https://www.svt.se/nyheter/inrikes/rss.xml": svt_body,
                       FEED_URL: BAD_RESPONSES[name]})
    document = run(project, fetch)
    assert source_entry(document, "svt")["status"] == "ok"
    assert source_entry(document, "riksdagen")["status"] == "error"
    # The bad response is on the news address; the laws address has no response (404): both fail, the build goes on.
    assert [f["status"] for f in source_entry(document, "riksdagen")["feeds"]] == ["error"] * 4
    assert {i["sourceId"] for i in document["items"]} == {"svt"}
    assert "Tekniskt fel" not in json.dumps(document)


def test_a_failed_riksdagen_fetch_keeps_the_previous_riksdagen_items_for_24_hours(project):
    setup(project)
    run(project, good_fetch())
    later = NOW.replace(hour=14)
    failing = FakeFetch({ROBOTS: NOT_FOUND, FEED_URL: FetchError("timeout", "timed out"),
                         SFS_ANY: FetchError("timeout", "timed out")})
    document = run(project, failing, now=later)
    assert source_entry(document, "riksdagen")["status"] == "error"
    assert len(document["items"]) == 10  # the fallback (R19.4) applies the link rule again; the laws too


# ---- hostile links (R9.1, R16.2) ---------------------------------------

HOSTILE = [
    "https://data.riksdagen.se/dokument/hc0310",
    "https://riksdagen.se/sv/dokument-och-lagar/dokument/a",
    "https://docs.riksdagen.se/a",
    "https://www.riksdagen.se.evil.example.org/a",
    "https://evil.example.org/www.riksdagen.se/a",
    "https://www.riksdagen.se@evil.example.org/a",
    "https://www.riksdagen.se:8443/a",
    "https://www.riksdagen.se\\@evil.example.org/a",
    "https://notwww.riksdagen.se/a",
    "https://wwwriksdagen.se/a",
    "javascript:alert(1)",
    "JaVaScRiPt://www.riksdagen.se/%0aalert(1)",
    "data:text/html,<b>x</b>",
    "ftp://www.riksdagen.se/a",
    "//www.riksdagen.se/a",
    "www.riksdagen.se/a",
    "/sv/dokument-och-lagar/dokument/a",
    "",
]


@pytest.mark.parametrize("link", HOSTILE)
def test_links_on_other_hosts_or_schemes_are_dropped(project, link):
    setup(project)
    good = BASE + "proposition/ok_hc1"
    body = feed(("Hotfull rubrik", link, "Fri, 13 Nov 2026 11:00:00 +0200"),
                ("Fin rubrik", good, "Fri, 13 Nov 2026 10:00:00 +0200"))
    document = run(project, good_fetch(body))
    assert [i["url"] for i in news_only(document)] == [good]


def test_link_hosts_must_match_exactly_but_the_scheme_and_case_follow_r9_1():
    allowed, link_hosts = ["riksdagen.se"], ["www.riksdagen.se"]
    assert check_url("https://www.riksdagen.se/a/b/", allowed, link_hosts) == "https://riksdagen.se/a/b"
    assert check_url("https://WWW.Riksdagen.SE/a", allowed, link_hosts) == "https://riksdagen.se/a"
    assert check_url("https://data.riksdagen.se/a", allowed, link_hosts) is None
    assert check_url("https://riksdagen.se/a", allowed, link_hosts) is None
    # Without linkHosts a subdomain is fine, as for every other source (R9.1).
    assert check_url("https://data.riksdagen.se/a", allowed) == "https://data.riksdagen.se/a"
    # linkHosts never widens allowedHosts.
    assert check_url("https://www.example.org/a", allowed, ["www.example.org"]) is None


def test_a_previous_item_on_the_wrong_host_is_not_kept_by_the_fallback(project):
    setup(project)
    run(project, good_fetch())
    news = json.loads((project.out / "news.json").read_text(encoding="utf-8"))
    news["items"][0]["url"] = "https://data.riksdagen.se/dokument/hc0310"
    (project.out / "news.json").write_text(json.dumps(news), encoding="utf-8")
    failing = FakeFetch({ROBOTS: NOT_FOUND, FEED_URL: FetchError("timeout", "timed out"),
                         SFS_ANY: FetchError("timeout", "timed out")})
    document = run(project, failing, now=NOW.replace(hour=14))
    assert len(document["items"]) == 9
    assert all(i["url"].startswith(BASE) for i in document["items"])


# ---- time (R16.7) -------------------------------------------------------

def utc(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def test_winter_clock_time_is_stockholm_time_not_the_wrong_plus_0200():
    text = "Fri, 13 Nov 2026 10:17:04 +0200"
    assert parse_time(text, local_clock=True) == utc("2026-11-13T09:17:04Z")
    assert parse_time(text) == utc("2026-11-13T08:17:04Z")  # without the option the offset is trusted
    published = published_utc(text, NOW, local_clock=True)
    assert published == "2026-11-13T09:17:04Z"
    assert display_time(published) == "2026-11-13 10:17"  # the clock digits of the feed


def test_summer_clock_time_is_stockholm_time_and_agrees_with_the_offset():
    text = "Mon, 15 Jun 2026 10:00:00 +0200"
    assert parse_time(text, local_clock=True) == utc("2026-06-15T08:00:00Z")
    assert parse_time(text) == utc("2026-06-15T08:00:00Z")
    now = utc("2026-06-15T12:00:00Z")
    assert published_utc(text, now, local_clock=True) == "2026-06-15T08:00:00Z"
    assert display_time("2026-06-15T08:00:00Z") == "2026-06-15 10:00"


@pytest.mark.parametrize("zone", ["+0200", "+0100", "-0500", "GMT", "UT", "Z", "EST", "", " +0000"])
def test_the_stated_zone_is_ignored_with_local_clock(zone):
    text = ("Fri, 13 Nov 2026 10:17:04 " + zone).rstrip()
    assert parse_time(text, local_clock=True) == utc("2026-11-13T09:17:04Z")


def test_local_clock_also_reads_iso_text_and_the_switch_hours_follow_the_general_rules():
    assert parse_time("2026-11-13T10:17:04+02:00", local_clock=True) == utc("2026-11-13T09:17:04Z")
    assert parse_time("Sun, 29 Mar 2026 02:30:00 +0200", local_clock=True) == utc("2026-03-29T01:30:00Z")
    assert parse_time("Sun, 25 Oct 2026 02:30:00 +0200", local_clock=True) == utc("2026-10-25T00:30:00Z")


@pytest.mark.parametrize("text", ["", "not a date", "Fri, 32 Nov 2026 10:00:00 +0200",
                                  "Fri, 13 Nov 2026 25:00:00 +0200", "Fri, 13 Foo 2026 10:00:00 +0200"])
def test_local_clock_still_refuses_unusable_text(text):
    assert parse_time(text, local_clock=True) is None


def test_the_build_reads_the_riksdag_dates_as_stockholm_time(project):
    setup(project)
    items = items_of(run(project, good_fetch()))
    one = items["proposition/exempelproposition-om-skatt_hc0310"]
    assert one["published"] == "2026-11-13T09:17:04Z" and one["publishedDisplay"] == "2026-11-13 10:17"
    assert items["betankande/ai-i-offentlig-sektor_hc01ku4"]["published"] == "2026-11-11T13:30:00Z"


def test_the_build_reads_a_summer_date_as_stockholm_time(project):
    setup(project)
    now = utc("2026-06-15T12:00:00Z")
    body = feed(("Sommarbetänkande", BASE + "betankande/sommar_hc1", "Mon, 15 Jun 2026 10:00:00 +0200"))
    item = news_only(run(project, good_fetch(body), now=now))[0]
    assert item["published"] == "2026-06-15T08:00:00Z"
    assert item["publishedDisplay"] == "2026-06-15 10:00"


def test_other_sources_keep_trusting_the_offset(project):
    # The option is per source: a source without `timeZone` reads +0200 as given.
    project.write_sources({k: v for k, v in real_riksdagen().items() if k != "timeZone"})
    item = news_only(run(project, good_fetch()))[0]
    assert item["published"] == "2026-11-13T08:17:04Z"


# ---- Nya lagar: the SFS feed (R20) -------------------------------------

def law(number, when, title=None):
    """One RSS item of the SFS feed: `when` is the clock text read as Stockholm time (R16.7)."""
    return (title or "Lag (2026:%d) om något påhittat" % number, LAWS + "_sfs-2026-%d/" % number, when)


def test_laws_are_listed_under_nya_lagar_only_and_link_to_www_riksdagen_se(project):
    setup(project)
    document = run(project, good_fetch())
    laws = laws_only(document)
    assert len(laws) == 4
    for item in laws:
        assert item["topics"] == ["new-laws"]  # not Alla nyheter, Politik or AI (R20.1)
        assert item["url"].startswith("https://www.riksdagen.se/sv/dokument-och-lagar/dokument/svensk-forfattningssamling/")
        assert item["sourceId"] == "riksdagen" and item["sourceName"] == "Riksdagen"
        assert set(item) == {"id", "sourceId", "sourceName", "title", "url", "published", "publishedDisplay", "topics"}
    # A law title with AI words and "vargen" gets no other topic: the SFS feed has one `feed` entry only.
    ai_law = items_of(document)["svensk-forfattningssamling/_sfs-2026-9004/"]
    assert ai_law["topics"] == ["new-laws"]
    # The news items never get Nya lagar.
    assert all("new-laws" not in i["topics"] for i in news_only(document))
    assert [i["title"] for i in laws][:2] == [
        "Lag (2026:9004) om ett påhittat ämne med artificiell intelligens och vargen",
        "Lag (2026:9001) om en påhittad e-legitimation"]  # newest first


def test_titles_without_a_number_are_kept_and_the_hostile_link_is_dropped(project):
    setup(project)
    titles = [i["title"] for i in laws_only(run(project, good_fetch()))]
    assert "Förordning om upphävande av en påhittad kungörelse" in titles
    assert not any("fel värd" in t for t in titles)  # its link is on data.riksdagen.se (R16.2)


def test_the_age_limit_of_the_laws_is_366_days(project):
    # The feed itself returns the laws issued in the window; the build also applies maxAgeDays (R20.4).
    setup(project)
    exactly = law(1, "Wed, 12 Nov 2025 13:00:00 +0100")        # 12:00:00Z: exactly 366 days before NOW
    one_second_older = law(2, "Wed, 12 Nov 2025 12:59:59 +0100")
    far_back = law(3, "Mon, 04 Mar 2024 08:00:00 +0100")
    recent = law(4, "Fri, 13 Nov 2026 12:30:00 +0100")
    items = laws_only(run(project, good_fetch(laws=feed(exactly, one_second_older, far_back, recent))))
    assert [i["url"][len(LAWS):] for i in items] == ["_sfs-2026-4/", "_sfs-2026-1/"]


def test_the_news_feeds_keep_the_7_day_limit_and_the_cap_of_20_while_laws_have_their_own(project):
    setup(project)
    fresh = [("Betänkande %d" % n, BASE + "betankande/b%d" % n, "Fri, 13 Nov 2026 %02d:%02d:00 +0200" % (n // 60, n % 60))
             for n in range(25)]  # 25 items, all 13 Nov
    old = ("Gammalt betänkande", BASE + "betankande/old", "Thu, 05 Nov 2026 10:00:00 +0200")  # 8 days back: dropped
    document = run(project, good_fetch(feed(*fresh, old), laws=feed(law(1, "Mon, 09 Mar 2026 10:00:00 +0100"))))
    news = news_only(document)
    assert len(news) == 20 and all(i["title"] != "Gammalt betänkande" for i in news)
    assert [f["itemCount"] for f in source_entry(document, "riksdagen")["feeds"]] == [20, 20, 0, 1]
    assert len(laws_only(document)) == 1  # 8 months old: kept for Nya lagar, not for the news topics


def test_nya_lagar_keeps_the_500_newest_laws(project):
    setup(project)
    start = datetime(2026, 11, 13, 13, 0, tzinfo=timezone.utc)
    rows = [law(n, (start - timedelta(minutes=10 * n)).strftime("%a, %d %b %Y %H:%M:%S +0100")) for n in range(600)]
    document = run(project, good_fetch(laws=feed(*rows)))
    laws = laws_only(document)
    assert len(laws) == 500
    assert laws[0]["url"].endswith("_sfs-2026-0/") and laws[-1]["url"].endswith("_sfs-2026-499/")
    assert source_entry(document, "riksdagen")["feeds"][3]["itemCount"] == 500
    assert source_entry(document, "riksdagen")["itemCount"] == 500 + 6


def test_a_failing_laws_feed_marks_only_nya_lagar_and_the_news_stay_current(project):
    setup(project)
    fetch = FakeFetch({ROBOTS: NOT_FOUND, FEED_URL: SAMPLE, SFS_ANY: FetchError("timeout", "timed out")})
    document = run(project, fetch)
    entry = source_entry(document, "riksdagen")
    assert [f["status"] for f in entry["feeds"]] == ["ok", "ok", "ok", "error"]
    assert entry["status"] == "error" and entry["message"] == entry["feeds"][3]["message"]
    assert len(news_only(document)) == 6 and laws_only(document) == []  # nothing earlier to fall back on


def test_a_failing_laws_feed_keeps_the_laws_of_the_last_good_build_for_24_hours(project):
    setup(project)
    run(project, good_fetch())  # a good build at NOW
    failing = FakeFetch({ROBOTS: NOT_FOUND, FEED_URL: SAMPLE, SFS_ANY: FetchError("timeout", "timed out")})
    document = run(project, failing, now=NOW.replace(hour=14))
    assert source_entry(document, "riksdagen")["feeds"][3]["status"] == "error"
    assert len(laws_only(document)) == 4 and all(i["topics"] == ["new-laws"] for i in laws_only(document))
    assert len(news_only(document)) == 6


def test_the_fallback_uses_the_laws_age_limit_not_the_7_days_of_the_news(project):
    setup(project)
    nearly = law(1, "Wed, 12 Nov 2025 14:00:00 +0100")  # 13:00Z: 365 d 23 h before NOW
    run(project, good_fetch(laws=feed(nearly, law(2, "Mon, 09 Mar 2026 10:00:00 +0100"))))
    failing = FakeFetch({ROBOTS: NOT_FOUND, FEED_URL: SAMPLE, SFS_ANY: FetchError("timeout", "timed out")})
    # 30 minutes later: both laws are still inside 366 days (and far outside 7 days).
    document = run(project, failing, now=NOW + timedelta(minutes=30))
    assert sorted(i["url"][len(LAWS):] for i in laws_only(document)) == ["_sfs-2026-1/", "_sfs-2026-2/"]
    # 2 hours later the first one is older than 366 days, and the fallback drops it as a fresh build would.
    document = run(project, failing, now=NOW + timedelta(hours=2))
    assert [i["url"][len(LAWS):] for i in laws_only(document)] == ["_sfs-2026-2/"]


def test_the_fallback_drops_an_old_news_item_but_keeps_the_laws(project):
    # A previous item that is a law has only the topic new-laws; a previous news item 8 days old is dropped (R5.2).
    setup(project)
    run(project, good_fetch(laws=feed(law(1, "Mon, 09 Mar 2026 10:00:00 +0100"))))
    news = json.loads((project.out / "news.json").read_text(encoding="utf-8"))
    news["items"].append({"id": "0123456789abcdef", "sourceId": "riksdagen", "sourceName": "Riksdagen",
                          "title": "Gammal proposition", "url": BASE + "proposition/gammal_1",
                          "published": "2026-11-05T09:00:00Z", "publishedDisplay": "2026-11-05 10:00",
                          "topics": ["all-news", "politics"]})
    (project.out / "news.json").write_text(json.dumps(news), encoding="utf-8")
    failing = FakeFetch({ROBOTS: NOT_FOUND, FEED_URL: FetchError("timeout", "t"), SFS_ANY: FetchError("timeout", "t")})
    document = run(project, failing, now=NOW.replace(hour=14))
    titles = [i["title"] for i in document["items"]]
    assert "Gammal proposition" not in titles
    assert len(laws_only(document)) == 1 and len(news_only(document)) == 6


def test_the_dates_of_the_laws_address_follow_the_clock_of_each_run(project):
    # R20.3: "from" and "tom" are computed on every run, as Stockholm dates, not written into sources.json.
    setup(project)
    assert "from=" not in json.loads((project.root / "sources.json").read_text(encoding="utf-8"))["sources"][0]["feeds"][3]["url"]
    first = good_fetch()
    run(project, first, now=NOW)
    second = good_fetch()
    run(project, second, now=NOW + timedelta(days=3))
    assert first.calls[2] == RIKSDAGEN_SFS_BASE + "&from=2025-11-13&tom=2026-11-13"
    assert second.calls[2] == RIKSDAGEN_SFS_BASE + "&from=2025-11-16&tom=2026-11-16"
    late = utc("2026-12-31T23:30:00Z")  # already 1 January in Stockholm
    third = good_fetch()
    run(project, third, now=late)
    assert third.calls[2] == RIKSDAGEN_SFS_BASE + "&from=2026-01-01&tom=2027-01-01"


def test_the_dedupe_of_feed_addresses_works_on_the_final_address(project):
    # R15.1: two entries with the same base and the same window are one request; with different windows, two.
    entry = real_riksdagen()
    entry["feeds"] = [dict(entry["feeds"][3]), dict(entry["feeds"][3], topic="all-news")]
    entry["feeds"][1].pop("maxItems")
    project.write_sources(entry)
    fetch = FakeFetch({ROBOTS: NOT_FOUND, SFS_ANY: SFS_SAMPLE})
    run(project, fetch)
    assert fetch.calls == [ROBOTS, SFS_URL]  # one request for both entries
    entry["feeds"][1]["dateWindowDays"] = 30
    project.write_sources(entry)
    fetch = FakeFetch({ROBOTS: NOT_FOUND, SFS_ANY: SFS_SAMPLE})
    run(project, fetch)
    assert len(fetch.calls) == 3 and fetch.calls[1] != fetch.calls[2]
