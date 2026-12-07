#!/usr/bin/env python3
"""Download every transcript on six.mics.dev into separate .txt files.

Usage:
    python3 scrape_transcripts.py [output_dir] [--spanish] [--delay SECONDS]

Writes one file per source into output_dir (default: transcripts/):
    mission_cutscenes.txt  cutscene subtitles from each /missions/<slug> page
    dialogue_all.txt       every line from /dialogue (story and world dialogue)
    tv_shows.txt           /tv-shows: TV shows, promos and ads
    tv_news.txt            /extras/tv-news: Weazel News and other broadcasts
    video_subtitles.txt    subtitles of every video on /movies that has them

--spanish adds the Spanish line under each English line where the site has one.
"""
import argparse
import json
import os
import re
import sys
import time

import requests
from bs4 import BeautifulSoup

BASE = "https://six.mics.dev"
HEADERS = {"User-Agent": "transcript-exporter/1.0"}
RULE = "=" * 72


class Fetcher:
    def __init__(self, delay):
        self.s = requests.Session()
        self.delay = delay

    def get(self, path, retries=4):
        url = path if path.startswith("http") else BASE + path
        for attempt in range(retries):
            try:
                r = self.s.get(url, headers=HEADERS, timeout=60)
                if r.status_code == 200:
                    time.sleep(self.delay)
                    r.encoding = "utf-8"
                    return r.text
                if r.status_code == 404:
                    return None
                if r.status_code in (429, 500, 502, 503, 504):
                    time.sleep(2 ** attempt * 2)
                    continue
                r.raise_for_status()
            except requests.RequestException as e:
                if attempt == retries - 1:
                    raise
                print(f"  retry {url}: {e}", file=sys.stderr)
                time.sleep(2 ** attempt * 2)
        raise RuntimeError(f"failed to fetch {url}")

    def json(self, path):
        text = self.get(path)
        return json.loads(text) if text else None


def explorer_version(f):
    """The cache-busting version the site's explorer uses for its data files."""
    html = f.get("/dialogue")
    m = re.search(r'/js/explorer\.js\?v=([\w.-]+)', html)
    return m.group(1) if m else ""


def main_of(html):
    soup = BeautifulSoup(html, "html.parser")
    return soup.find(id="main") or soup


def pop_text(el, selector):
    """Remove a child matching selector and return its text."""
    child = el.select_one(selector)
    if not child:
        return ""
    t = child.get_text(" ", strip=True)
    child.extract()
    return t


class Out:
    def __init__(self, path, title, source):
        self.fh = open(path, "w", encoding="utf-8")
        self.path = path
        self.lines = 0
        self.w(title)
        self.w(f"Source: {source}")
        self.w(RULE)

    def w(self, s=""):
        self.fh.write(s + "\n")

    def line(self, text, speaker="", time_="", spanish="", show_spanish=False):
        prefix = f"[{time_}] " if time_ else ""
        who = f"{speaker}: " if speaker else ""
        self.w(f"{prefix}{who}{text}")
        if show_spanish and spanish:
            self.w(f"{' ' * len(prefix)}    {spanish}")
        self.lines += 1

    def close(self):
        self.fh.close()


# ---------------------------------------------------------------- missions

def mission_list(f):
    main = main_of(f.get("/missions"))
    out, seen, section = [], set(), ""
    for el in main.find_all(["h2", "a"]):
        if el.name == "h2":
            section = el.get_text(" ", strip=True)
            continue
        href = (el.get("href") or "").split("?")[0].split("#")[0]
        if re.fullmatch(r"/missions/[^/]+", href) and href not in seen and href != "/missions/cutscenes":
            seen.add(href)
            out.append((section, href))
    return out


def do_missions(f, out_dir, spanish):
    o = Out(os.path.join(out_dir, "mission_cutscenes.txt"),
            "MISSION CUTSCENE TRANSCRIPTS", BASE + "/missions")
    entries = mission_list(f)
    section = None
    n_missions = 0
    for i, (sec, path) in enumerate(entries, 1):
        main = main_of(f.get(path))
        h1 = main.find("h1")
        title = h1.get_text(" ", strip=True) if h1 else path
        cutscenes = main.select("li.cs")
        has_lines = any(cs.select("ul.cs-sub > li") for cs in cutscenes)
        print(f"  [{i}/{len(entries)}] {title}")
        if not has_lines:
            continue
        n_missions += 1
        if sec != section:
            section = sec
            o.w()
            o.w()
            o.w(f"##### {section.upper()} #####")
        o.w()
        o.w(RULE)
        o.w(f"MISSION: {title}")
        o.w(BASE + path)
        o.w(RULE)
        for cs in cutscenes:
            lines = cs.select("ul.cs-sub > li")
            if not lines:
                continue
            name = cs.select_one(".cs-h b")
            meta = cs.select_one(".cs-h .cs-m")
            code = cs.select_one(".cs-row code")
            o.w()
            o.w(f"--- {name.get_text(strip=True) if name else ''} "
                f"({' · '.join(x.get_text(' ', strip=True) for x in (code, meta) if x)}) ---")
            for li in lines:
                speaker = pop_text(li, ".cs-sp")
                es = pop_text(li, ".mx-es")
                text = li.get_text(" ", strip=True)
                if text:
                    o.line(text, speaker, spanish=es, show_spanish=spanish)
    o.close()
    return o, f"{n_missions} missions"


# ---------------------------------------------------------------- dialogue

def label_stem(label):
    """Line label without its trailing speaker code and number:
    CSC_SRS_BYBST_LINGER_GB4_01 -> CSC_SRS_BYBST_LINGER, so related lines stay together."""
    label = re.sub(r"_\d+[A-Z]?$", "", label)
    return re.sub(r"_[A-Z0-9]{1,4}$", "", label)


def do_dialogue(f, out_dir, spanish, ver):
    base = f"/explorer/data/dialogue/"
    index = f.json(f"{base}index.json?v={ver}")
    titles = {root: en for root, en, *_ in index.get("titled", [])}
    o = Out(os.path.join(out_dir, "dialogue_all.txt"),
            "ALL DIALOGUE (story and world)", BASE + "/dialogue")
    o.w("Grouped by mission or activity code; a blank line separates exchanges.")
    o.w("Speaker codes are the game's own voice labels (e.g. J, L). Lines with no")
    o.w("English subtitle show the Latin American Spanish one, marked (ES).")
    cur_root = cur_conv = None
    for n, shard in enumerate(index["shards"], 1):
        print(f"  shard {n}/{len(index['shards'])}: {shard}")
        rows = f.json(f"{base}{shard}?v={ver}") or []
        for r in rows:
            speaker, conv, label, en, es, la = (list(r) + [""] * 7)[:6]
            root = conv.split("AU_")[0] if "AU_" in conv else conv
            if root != cur_root:
                cur_root = root
                o.w()
                o.w(RULE)
                o.w(f"{titles[root]} ({root})" if root in titles else root)
                o.w(RULE)
                cur_conv = None
            group = label_stem(label or conv)
            if group != cur_conv:
                if cur_conv is not None:
                    o.w()
                cur_conv = group
            second = la or es
            if en:
                o.line(en, speaker, spanish=second, show_spanish=spanish)
            elif second:
                o.line(f"(ES) {second}", speaker)
    o.close()
    return o, f"{index.get('total', 0):,} lines listed by the site"


# ---------------------------------------------------------- tv shows / news

def card_lines(o, card, spanish):
    for li in card.select("ol.gx-lines > li"):
        t = li.select_one(".gx-t")
        time_ = t.get_text(strip=True) if t else ""
        if t:
            t.extract()
        speaker = pop_text(li, ".tv-who")
        es = pop_text(li, ".gx-es")
        text = li.get_text(" ", strip=True)
        if text:
            o.line(text, speaker, time_, es, spanish)


def do_tv_page(f, out_dir, spanish, path, filename, title):
    o = Out(os.path.join(out_dir, filename), title, BASE + path)
    main = main_of(f.get(path))
    n = 0
    for el in main.find_all(["h2", "li"]):
        if el.name == "h2" and el.find_parent("li", class_="gx-card") is None:
            heading = el.get_text(" ", strip=True)
            if heading and not heading.lower().startswith("the full list"):
                o.w()
                o.w()
                o.w(f"##### {heading.upper()} #####")
            continue
        if el.name != "li" or "gx-card" not in (el.get("class") or []):
            continue
        if not el.select("ol.gx-lines > li"):
            continue
        n += 1
        h3 = el.find("h3")
        if h3:
            pop_text(h3, ".gx-es")
        o.w()
        o.w(RULE)
        o.w(h3.get_text(" ", strip=True) if h3 else f"Item {n}")
        for sub in el.select("p.gx-sub"):
            o.w(sub.get_text(" ", strip=True))
        o.w(RULE)
        card_lines(o, el, spanish)
    o.close()
    return o, f"{n} transcripts"


# ------------------------------------------------------------------ videos

def parse_vtt(text):
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "")):
        lines = [l for l in block.split("\n") if l.strip()]
        for i, l in enumerate(lines):
            m = re.match(r"(\d+):(\d\d):(\d\d)[.,]\d+\s+-->", l)
            if m:
                h, mi, s = map(int, m.groups())
                stamp = f"{h * 60 + mi}:{s:02d}"
                body = " ".join(re.sub(r"<[^>]+>", "", x) for x in lines[i + 1:]).strip()
                if body:
                    cues.append((stamp, body))
                break
    return cues


def do_videos(f, out_dir, spanish, ver):
    data = f.json(f"/explorer/data/movies.json?v={ver}")
    vids = [m for m in data["movies"] if m.get("subs")]
    o = Out(os.path.join(out_dir, "video_subtitles.txt"),
            "VIDEO SUBTITLES (TV ads, broadcasts, story videos)", BASE + "/movies")
    o.w("Many TV shows and news broadcasts also appear in tv_shows.txt and tv_news.txt.")
    cat = None
    for i, m in enumerate(sorted(vids, key=lambda m: (m["cat"], m["name"])), 1):
        print(f"  [{i}/{len(vids)}] {m['cat']}/{m['name']}")
        if m["cat"] != cat:
            cat = m["cat"]
            o.w()
            o.w()
            o.w(f"##### {cat.upper()} #####")
        en = parse_vtt(f.get(f"/explorer/assets/subs/{m['id']}.en.vtt?v={ver}") or "")
        es = {}
        if spanish and "es-ES" in m["subs"]:
            es = dict(parse_vtt(f.get(f"/explorer/assets/subs/{m['id']}.es-ES.vtt?v={ver}") or ""))
        o.w()
        o.w(RULE)
        name = m["name"].rsplit(".", 1)[0]
        o.w(f"{m.get('caption') or name}  ({name}, {int(m['sec'] // 60)}:{int(m['sec'] % 60):02d})")
        o.w(f"{BASE}/movies?v={m['id']}")
        o.w(RULE)
        for stamp, text in en:
            o.line(text, time_=stamp, spanish=es.get(stamp, ""), show_spanish=spanish)
    o.close()
    return o, f"{len(vids)} videos"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("output_dir", nargs="?", default="transcripts")
    ap.add_argument("--spanish", action="store_true", help="add the Spanish line under each English line")
    ap.add_argument("--delay", type=float, default=0.5, help="seconds to wait between requests")
    args = ap.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    f = Fetcher(args.delay)
    ver = explorer_version(f)
    jobs = [
        ("Mission cutscenes", lambda: do_missions(f, args.output_dir, args.spanish)),
        ("TV shows", lambda: do_tv_page(f, args.output_dir, args.spanish, "/tv-shows",
                                        "tv_shows.txt", "TV SHOWS, PROMOS AND ADS")),
        ("TV news", lambda: do_tv_page(f, args.output_dir, args.spanish, "/extras/tv-news",
                                       "tv_news.txt", "TV NEWS BROADCASTS")),
        ("Video subtitles", lambda: do_videos(f, args.output_dir, args.spanish, ver)),
        ("All dialogue", lambda: do_dialogue(f, args.output_dir, args.spanish, ver)),
    ]
    summary = []
    for name, job in jobs:
        print(name)
        o, what = job()
        summary.append(f"{o.path}: {what}, {o.lines:,} lines written")
    print()
    print("\n".join(summary))


if __name__ == "__main__":
    main()
