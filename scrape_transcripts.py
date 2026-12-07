#!/usr/bin/env python3
"""Download every transcript on six.mics.dev into separate .txt files.

Usage:
    python3 scrape_transcripts.py [output_dir] [--spanish] [--delay SECONDS]

Writes one file per source into output_dir (default: transcripts/):
    mission_cutscenes.txt  cutscene subtitles from each /missions/<slug> page
    dialogue/              every line from /dialogue, one file per story chapter
                           and one per side storyline or activity (see its README.txt)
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


def mission_code(main):
    """The game's mission code from the page's 'Mission data' block (e.g. INT_PROLO)."""
    lines = [l.strip() for l in main.get_text("\n").splitlines() if l.strip()]
    if "Mission code" in lines:
        i = lines.index("Mission code")
        if i + 1 < len(lines):
            return lines[i + 1]
    return ""


def do_missions(f, out_dir, spanish, missions):
    o = Out(os.path.join(out_dir, "mission_cutscenes.txt"),
            "MISSION CUTSCENE TRANSCRIPTS", BASE + "/missions")
    entries = mission_list(f)
    section = None
    n_missions = 0
    for i, (sec, path) in enumerate(entries, 1):
        main = main_of(f.get(path))
        h1 = main.find("h1")
        title = h1.get_text(" ", strip=True) if h1 else path
        missions.append({"section": sec, "title": title, "path": path, "code": mission_code(main)})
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


# Side content: (regex on the dialogue code, file name, description). First match wins.
SIDE_ARCS = [
    (r"CSC_STU", "side_audacity_stunts", "AudaCity / The Unknown Stuntman"),
    (r"CSC_ECO", "side_eco_activists", "Eco activists (Twin Flames, The Chimpathon, VC Oceanarium)"),
    (r"CSC_MLM", "side_cellerica", "Cellerica (Puff Puff Pass, Climbing the Cellerichain)"),
    (r"CSC_DRT", "side_billy", "Billy (Job Offer, The Impaler, Mall Rats)"),
    (r"CSC_SRS", "side_bumper_to_bumper", "Bumper to Bumper"),
    (r"CSC_TRH|CON_KRTH", "side_kenton_treasure", "Kenton and treasure hunting"),
    (r"CSC_", "side_character_stories_other", "Other character stories (CSC_*)"),
    (r"IE_", "side_random_encounters", "Random encounters around the map (IE_*)"),
    (r"CI_", "side_character_interactions", "Character interactions (CI_*)"),
    (r"CON_", "side_contacts", "Contacts: Randy's showroom, hunting, Moses and others (CON_*)"),
    (r"CSS_", "side_quests", "Side quests (CSS_*)"),
    (r"CTI_", "side_car_thefts", "Car thefts and deliveries (CTI_*)"),
    (r"(VR|VRC|VRE|ACRSR|ACRDR|ACRTR)(_|$)", "side_racing", "Races (street, superbike, elimination, trials)"),
    (r"AG_", "side_arcade_games", "Arcade games (AG_*)"),
    (r"HO_", "side_hangouts", "Hangouts (Coffee Break, Couples Tattoo and more)"),
    (r"(CMP|FRO)_", "side_properties_and_businesses", "Properties, labs and businesses (CMP_*, FRO_*)"),
    (r"(DISCO|PUZZ|SECRE|COLLE)", "side_discoveries_puzzles_collectibles", "Discoveries, puzzles, secrets and collectibles"),
    (r"(AC_|ACGYM|ACBBL)", "side_activities", "Activities: gym, basketball, shooting range"),
    (r"SFH_", "side_safehouse", "Safehouse (SFH_*)"),
    (r"COM_", "side_jobs_other", "Other jobs (COM_*)"),
]
# Dialogue codes that belong to a story mission under a slightly different code.
MISSION_ALIASES = {"ROB_BOAT": "ROB_BOAT_J", "ANT_SEARCH": "ANT_SRCH"}
# Between-mission dialogue tied to a chapter: (regex, chapter group(1) or fixed, label)
CHAPTER_EXTRAS = [
    (r"SFH_CH(\d)", None, "Safehouse chatter"),
    (r"PTFR_C(\d)", None, "Partner chatter between missions"),
    (r"COM_KBOS", "1", "Brian's odd jobs"),
]


def label_stem(label):
    """Line label without its trailing speaker code and number:
    CSC_SRS_BYBST_LINGER_GB4_01 -> CSC_SRS_BYBST_LINGER, so related lines stay together."""
    label = re.sub(r"_\d+[A-Z]?$", "", label)
    return re.sub(r"_[A-Z0-9]{1,4}$", "", label)


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def do_dialogue(f, out_dir, spanish, ver, missions):
    base = "/explorer/data/dialogue/"
    index = f.json(f"{base}index.json?v={ver}")
    titles = {root: en for root, en, *_ in index.get("titled", [])}
    by_code = {m["code"]: m for m in missions if m["code"]}
    codes = sorted(by_code, key=len, reverse=True)
    sections = []  # story files in /missions order
    for m in missions:
        if m["section"] not in sections and not m["section"].lower().startswith("other entries"):
            sections.append(m["section"])

    def story_file(section):
        m = re.match(r"Chapter (\d+)", section)
        if m:
            return f"story_chapter_{m.group(1)}"
        return "story_no_chapter" if "no chapter" in section.lower() else f"story_{slug(section)}"

    def classify(root):
        """Return (file, group key, group title)."""
        r = root
        for alias, code in MISSION_ALIASES.items():
            if r == alias or r.startswith(alias + "_"):
                r = code
        for c in codes:
            if r == c or r.startswith(c + "_"):
                m = by_code[c]
                if not m["section"].lower().startswith("other entries"):
                    return story_file(m["section"]), "M:" + c, f"MISSION: {m['title']} ({c})"
        for rx, ch, label in CHAPTER_EXTRAS:
            mm = re.match(rx, root)
            if mm:
                n = ch or mm.group(1)
                return f"story_chapter_{n}", "X:" + label, f"BETWEEN MISSIONS: {label}"
        for rx, name, _ in SIDE_ARCS:
            if re.match(rx, root):
                break
        else:
            name = "side_misc"
        return name, "R:" + root, f"{titles[root]} ({root})" if root in titles else root

    buckets = {}  # file -> {group key: (title, [rows])}
    for n, shard in enumerate(index["shards"], 1):
        print(f"  shard {n}/{len(index['shards'])}: {shard}")
        for r in f.json(f"{base}{shard}?v={ver}") or []:
            conv = r[1]
            root = conv.split("AU_")[0] if "AU_" in conv else conv
            fname, key, title = classify(root)
            buckets.setdefault(fname, {}).setdefault(key, (title, []))[1].append(r)

    sub = os.path.join(out_dir, "dialogue")
    os.makedirs(sub, exist_ok=True)
    side_desc = {name: desc for _, name, desc in SIDE_ARCS}
    side_desc["side_misc"] = "Everything else: crowd chatter, performers, vehicles, small activities"
    order = [story_file(s) for s in sections] + [n for _, n, _ in SIDE_ARCS] + ["side_misc"]
    order = list(dict.fromkeys(order))
    written = []
    for fname in order:
        groups = buckets.get(fname)
        if not groups:
            continue
        if fname.startswith("story_"):
            sec = next(s for s in sections if story_file(s) == fname)
            heading = f"STORY DIALOGUE: {sec.upper()}"
            # missions in /missions page order, then between-mission extras
            rank = {"M:" + m["code"]: i for i, m in enumerate(missions)}
            keys = sorted(groups, key=lambda k: (k[0] != "M", rank.get(k, 0)))
        else:
            heading = f"SIDE CONTENT: {side_desc[fname].upper()}"
            keys = list(groups)
        o = Out(os.path.join(sub, fname + ".txt"), heading, BASE + "/dialogue")
        o.w("Speaker codes are the game's own voice labels (e.g. J, L). A blank line")
        o.w("separates exchanges. Lines with no English subtitle show the Latin American")
        o.w("Spanish one, marked (ES).")
        for key in keys:
            title, rows = groups[key]
            o.w()
            o.w(RULE)
            o.w(title)
            o.w(RULE)
            cur = None
            for r in rows:
                speaker, conv, label, en, es, la = (list(r) + [""] * 7)[:6]
                group = label_stem(label or conv)
                if group != cur:
                    if cur is not None:
                        o.w()
                    cur = group
                second = la or es
                if en:
                    o.line(en, speaker, spanish=second, show_spanish=spanish)
                elif second:
                    o.line(f"(ES) {second}", speaker)
        o.close()
        written.append((o, len(groups)))

    with open(os.path.join(sub, "README.txt"), "w", encoding="utf-8") as fh:
        fh.write("Dialogue from https://six.mics.dev/dialogue, split into files.\n")
        fh.write("story_chapter_N: story missions in the order of the /missions page, plus\n")
        fh.write("between-mission chatter for that chapter. side_*: side content by storyline\n")
        fh.write("or activity (names are our grouping of the game's dialogue codes).\n\n")
        for o, g in written:
            fh.write(f"{os.path.basename(o.path):45} {o.lines:7,} lines  {g:5} groups\n")
    total = sum(o.lines for o, _ in written)
    return written, f"{len(written)} files, {total:,} lines written"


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
    missions = []
    jobs = [
        ("Mission cutscenes", lambda: do_missions(f, args.output_dir, args.spanish, missions)),
        ("TV shows", lambda: do_tv_page(f, args.output_dir, args.spanish, "/tv-shows",
                                        "tv_shows.txt", "TV SHOWS, PROMOS AND ADS")),
        ("TV news", lambda: do_tv_page(f, args.output_dir, args.spanish, "/extras/tv-news",
                                       "tv_news.txt", "TV NEWS BROADCASTS")),
        ("Video subtitles", lambda: do_videos(f, args.output_dir, args.spanish, ver)),
        ("All dialogue", lambda: do_dialogue(f, args.output_dir, args.spanish, ver, missions)),
    ]
    summary = []
    for name, job in jobs:
        print(name)
        o, what = job()
        if isinstance(o, list):
            summary.append(f"{args.output_dir}/dialogue/: {what}")
        else:
            summary.append(f"{o.path}: {what}, {o.lines:,} lines written")
    print()
    print("\n".join(summary))


if __name__ == "__main__":
    main()
