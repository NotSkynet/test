#!/usr/bin/env python3
"""Download every named thing on six.mics.dev into one set of .txt files per category.

Usage:
    python3 scrape_names.py [output_dir] [--max-lines N] [--delay SECONDS]

Two kinds of source:
  * the explorer's data files (props, characters, clothes, weapons, vehicles,
    interiors, customization lists, map places, animations, videos, radio,
    social posts): one line per item, one file per category and sub-category;
  * every other page on the site (UI art, street signs, tattoos, products,
    enemies, hunting, weather, brands, the guide pages...): the page's readable
    text, one file per page.

Any category longer than --max-lines (default 10,000) is split into
<name>_part1.txt, <name>_part2.txt, ... Each part repeats the header.
A README.txt lists every file with its line count.
"""
import argparse
import json
import os
import re
import sys
import time
from collections import OrderedDict

import requests
from bs4 import BeautifulSoup

BASE = "https://six.mics.dev"
HEADERS = {"User-Agent": "names-exporter/1.0"}

# Pages that are built in the browser from the data files handled below, or
# that hold transcripts already exported by scrape_transcripts.py.
SKIP_PAGES = {
    "/", "/about", "/countdown", "/all", "/news", "/dialogue", "/tv-shows",
    "/extras/tv-news", "/characters", "/clothes", "/customization", "/extras",
    "/interiors", "/map", "/movies", "/props", "/radio", "/social", "/vehicles",
    "/weapons", "/tuning",
}
# Section sub-pages linked from the site menu but shaped like item pages.
EXTRA_PAGES = [
    "/characters/hair", "/radio/schedule", "/radio/soundtrack", "/radio/stations",
    "/vehicles/stats", "/vehicles/trains", "/vehicles/wheels", "/weapons/ballistics",
    "/weapons/stats",
]
ITEM_PAGE = re.compile(r"^/(vehicles|weapons|missions|characters|radio|news|map)/[^/]+$")


class Fetcher:
    def __init__(self, delay):
        self.s = requests.Session()
        self.delay = delay

    def get(self, path, retries=4):
        url = path if path.startswith("http") else BASE + path
        for attempt in range(retries):
            try:
                r = self.s.get(url, headers=HEADERS, timeout=90)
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


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "other"


class Writer:
    """Writes one category, rolling over to a new part file every max_lines lines."""

    def __init__(self, out_dir, name, title, source, max_lines, index):
        self.out_dir, self.name, self.title, self.source = out_dir, name, title, source
        self.max_lines, self.index = max_lines, index
        self.parts = []  # [path, lines]
        self.fh = None
        self.lines_in_part = 0

    def _open(self):
        if self.fh:
            self.fh.close()
        n = len(self.parts) + 1
        path = os.path.join(self.out_dir, f"{self.name}_part{n}.txt")
        self.fh = open(path, "w", encoding="utf-8")
        self.parts.append([path, 0])
        self.fh.write(f"{self.title}\nSource: {self.source}\n")
        if n > 1:
            self.fh.write(f"(part {n}, continued)\n")
        self.fh.write("=" * 72 + "\n")
        self.lines_in_part = 0

    def w(self, line=""):
        if self.fh is None or self.lines_in_part >= self.max_lines:
            self._open()
        self.fh.write(line + "\n")
        self.lines_in_part += 1
        self.parts[-1][1] += 1

    def block(self, lines):
        """Write lines that should stay in one part when they fit."""
        if self.fh is not None and self.lines_in_part + len(lines) > self.max_lines and len(lines) < self.max_lines:
            self._open()
        for l in lines:
            self.w(l)

    def close(self):
        if not self.parts:
            return
        self.fh.close()
        if len(self.parts) == 1:  # a single part needs no _part1 suffix
            old = self.parts[0][0]
            new = os.path.join(self.out_dir, f"{self.name}.txt")
            os.replace(old, new)
            self.parts[0][0] = new
        for path, n in self.parts:
            self.index.append((os.path.basename(path), n, self.title))


def clean(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def item_line(*fields, desc=""):
    """'Name (code) - description', dropping repeats and blanks."""
    parts = []
    for f in fields:
        f = clean(f)
        if f and f not in parts:
            parts.append(f)
    line = parts[0] if parts else ""
    if len(parts) > 1:
        line += " (" + ", ".join(parts[1:]) + ")"
    desc = clean(desc)
    return f"{line} - {desc}" if desc else line


# ------------------------------------------------------------- data sections

def models_by_sub(f, ver, section):
    d = f.json(f"/explorer/data/{section}.json?v={ver}") or {}
    groups = OrderedDict()
    for m in d.get("models", []):
        groups.setdefault(m.get("sub") or m.get("categoryLabel") or "Other", []).append(m)
    return groups


def do_models(f, ver, section, mk, args, index):
    groups = models_by_sub(f, ver, section)
    total = sum(len(v) for v in groups.values())
    w = Writer(args.output_dir, section, f"{section.upper()} ({total:,})", f"{BASE}/{section}",
               args.max_lines, index)
    for sub, models in groups.items():
        w.block(["", f"## {sub} ({len(models):,})"] + [mk(m) for m in sorted(models, key=lambda m: m.get("name", ""))])
        print(f"  {section}/{sub}: {len(models):,}")
    w.close()


def do_vehicles(f, ver, args, index):
    do_models(f, ver, "vehicles", lambda m: item_line(
        m.get("displayName"), m.get("name"), desc=m.get("description")), args, index)


def do_weapons(f, ver, args, index):
    do_models(f, ver, "weapons", lambda m: item_line(
        m.get("displayName") or m.get("prettyName"), m.get("name"), desc=m.get("description")), args, index)


def do_props(f, ver, args, index):
    do_models(f, ver, "props", lambda m: item_line(m.get("name"), desc=m.get("cnote")), args, index)


def do_characters(f, ver, args, index):
    do_models(f, ver, "characters", lambda m: item_line(
        m.get("prettyName"), m.get("name"), desc=m.get("description")), args, index)


def do_clothes(f, ver, args, index):
    do_models(f, ver, "clothes", lambda m: item_line(
        m.get("prettyName"), m.get("name"), desc=m.get("description")), args, index)


def do_interiors(f, ver, args, index):
    d = f.json(f"/explorer/data/interiors.json?v={ver}")
    types = d.get("types", {})
    items = d.get("items", [])
    w = Writer(args.output_dir, "interiors", f"INTERIORS ({len(items):,}; type is the site's guess)",
               f"{BASE}/interiors", args.max_lines, index)
    for it in sorted(items, key=lambda i: (types.get(i.get("t"), i.get("t") or ""), i.get("n", ""))):
        w.w(f"{it.get('n')}  [{types.get(it.get('t'), it.get('t') or '?')}]")
    w.close()
    print(f"  interiors: {len(items):,}")


def do_customization(f, ver, args, index):
    d = f.json(f"/explorer/data/customization.json?v={ver}")
    w = Writer(args.output_dir, "customization", "CUSTOMIZATION", f"{BASE}/customization",
               args.max_lines, index)
    for lst in d.get("lists", []):
        items = lst.get("items", [])
        by = OrderedDict()
        for it in sorted(items, key=lambda i: (i.get("k") or "", i.get("n") or "")):
            by.setdefault(it.get("k") or "Other", []).append(clean(it.get("n")))
        w.block(["", "#" * 72, f"# {lst.get('label', lst['id'])} ({len(items):,})", "#" * 72])
        for k, names in by.items():
            w.block(["", f"## {k} ({len(names)})"] + names)
        print(f"  customization/{lst['id']}: {len(items):,}")
    w.close()


def do_map(f, ver, args, index):
    d = f.json(f"/explorer/data/map_pois.json?v={ver}")
    cats = d.get("cats", [])
    by = OrderedDict((i, []) for i in range(len(cats)))
    for p in d.get("pois", []):
        name = next((x for x in p if isinstance(x, str)), "")
        by.setdefault(p[0], []).append(name)
    w = Writer(args.output_dir, "map_places", f"MAP PLACES ({len(d.get('pois', [])):,})",
               f"{BASE}/map", args.max_lines, index)
    for i, names in by.items():
        label = cats[i]["label"] if i < len(cats) else f"Category {i}"
        w.block(["", f"## {label} ({len(names)})"] + sorted(names))
    w.close()
    print(f"  map places: {len(d.get('pois', [])):,}")


def do_anim_clips(f, ver, args, index):
    d = f.json("/animations/anims.json?v=3") or {}
    names = d.get("n", [])
    by = OrderedDict()
    for n in sorted(names):
        by.setdefault("@".join(n.split("@")[:2]) if "@" in n else "other", []).append(n)
    w = Writer(args.output_dir, "animations", f"ANIMATIONS ({len(names):,})", f"{BASE}/animations",
               args.max_lines, index)
    for k, ns in by.items():
        w.block(["", f"## {k} ({len(ns):,})"] + ns)
    w.close()
    print(f"  animations: {len(names):,}")


def do_effects(f, ver, args, index):
    page = f.get("/effects") or ""
    m = re.search(r"\bV\s*=\s*'([^']+)'", page)
    d = f.json(f"/explorer/assets/effects/effects.json?v={m.group(1) if m else ''}") or {}
    cats = {c.get("id"): c.get("n") for c in d.get("cats", [])}
    by = OrderedDict()
    for fx in d.get("fx", []):
        by.setdefault(cats.get(fx[2], fx[2]) if len(fx) > 2 else "Other", []).append(
            item_line(fx[1] if len(fx) > 1 else "", fx[0]))
    w = Writer(args.output_dir, "particle_effects", f"PARTICLE EFFECTS ({len(d.get('fx', [])):,})",
               f"{BASE}/effects", args.max_lines, index)
    for k, ls in by.items():
        w.block(["", f"## {k} ({len(ls):,})"] + sorted(ls))
    w.close()
    print(f"  effects: {len(d.get('fx', [])):,}")


def do_animations(f, ver, args, index):
    d = f.json(f"/explorer/data/animations.json?v={ver}")
    rigs = d.get("rigsets", [])
    w = Writer(args.output_dir, "animation_sets", f"ANIMATION SETS ({len(rigs):,})",
               f"{BASE}/animations", args.max_lines, index)
    for r in sorted(rigs, key=lambda r: r.get("key", "")):
        w.w(f"{r.get('key')}  ({r.get('entryCount', '?')} entries)")
    w.close()
    print(f"  animations: {len(rigs):,}")


def do_movies(f, ver, args, index):
    d = f.json(f"/explorer/data/movies.json?v={ver}")
    vids = d.get("movies", [])
    w = Writer(args.output_dir, "videos", f"VIDEOS ({len(vids):,})", f"{BASE}/movies", args.max_lines, index)
    cat = None
    for m in sorted(vids, key=lambda m: (m.get("cat", ""), m.get("path", ""))):
        if m.get("cat") != cat:
            cat = m.get("cat")
            w.w()
            w.w(f"## {cat}")
        w.w(item_line(m.get("path"), desc=m.get("caption")))
    w.close()
    print(f"  videos: {len(vids):,}")


def do_radio(f, ver, args, index):
    tracks = f.json(f"/explorer/data/radio_music.json?v={ver}") or []
    w = Writer(args.output_dir, "radio_tracks", f"RADIO TRACKS ({len(tracks):,})", f"{BASE}/radio",
               args.max_lines, index)
    by = OrderedDict()
    for t in tracks:
        by.setdefault(t.get("stationName") or t.get("station") or "Other", []).append(t)
    for st, ts in sorted(by.items()):
        lines = ["", f"## {st} ({len(ts)})"]
        for t in sorted(ts, key=lambda t: (t.get("kind", ""), t.get("title") or t.get("name") or "")):
            if t.get("title"):
                lines.append(f"{t['title']} - {t.get('artist', '')}".rstrip(" -"))
            else:
                lines.append(f"{t.get('name')}  [{t.get('kind', '')}]")
        w.block(lines)
    w.close()
    print(f"  radio tracks: {len(tracks):,}")


def do_social(f, ver, args, index):
    d = f.json(f"/explorer/data/social.json?v={ver}")
    posts = d.get("p", [])
    w = Writer(args.output_dir, "social_posts", f"SOCIAL POSTS ({len(posts):,})", f"{BASE}/social",
               args.max_lines, index)
    for p in posts:
        texts = [x for x in p if isinstance(x, str)]
        w.block([l for t in texts for l in t.splitlines() if l.strip()] + [""])
    for chat in (d.get("chat") or {}).values():
        w.block(["", f"## {chat.get('name', 'Chat')}"] + [clean(l) for l in chat.get("lines", [])])
    w.close()
    print(f"  social posts: {len(posts):,}")


def do_tuning(f, ver, args, index):
    veh = {m["id"]: m.get("displayName") or m.get("name") for m in
           (f.json(f"/explorer/data/vehicles.json?v={ver}") or {}).get("models", [])}
    tuning = f.json(f"/explorer/data/tuning.json?v={ver}") or {}
    w = Writer(args.output_dir, "tuning_parts", f"VEHICLE TUNING PARTS ({len(tuning)} vehicles)",
               f"{BASE}/tuning", args.max_lines, index)
    for vid, d in tuning.items():
        name = veh.get(vid) or vid.split("_", 2)[-1]
        lines = ["", f"## {name}"]
        for slot in d.get("slots", []):
            parts = slot.get("parts", [])
            lines.append(f"{slot.get('label')}: " + ", ".join(
                f"{p[1]} ({p[0]})" if isinstance(p, list) and len(p) > 1 else str(p) for p in parts))
        w.block(lines)
    w.close()
    wheels = f.json(f"/explorer/data/wheels.json?v={ver}") or {}
    w = Writer(args.output_dir, "wheels", "WHEELS AND RIMS", f"{BASE}/vehicles/wheels", args.max_lines, index)
    for fam in wheels.get("fams", []):
        name, rims = fam[0], fam[1] if len(fam) > 1 else []
        w.block(["", f"## {name} ({len(rims)})"] + list(rims))
    w.close()
    print(f"  tuning: {len(tuning)} vehicles, wheels: {len(wheels.get('fams', []))} families")


# -------------------------------------------------------------------- pages

def _literal_end(js, i):
    """Index just past the bracketed literal starting at js[i], or -1."""
    depth, q, esc = 0, None, False
    for j in range(i, len(js)):
        c = js[j]
        if q:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == q:
                q = None
        elif c in "\"'`":
            q = c
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
            if depth == 0:
                return j + 1
    return -1


def embedded_data(soup):
    """JSON data a page carries for its own scripts: <script type=application/json>
    blocks, and large JSON literals assigned in inline scripts."""
    found = []
    for sc in soup.find_all("script"):
        if sc.get("src"):
            continue
        text = sc.string or sc.get_text() or ""
        if sc.get("type") == "application/json":
            try:
                found.append((sc.get("id") or "data", json.loads(text)))
            except ValueError:
                pass
            continue
        if sc.get("type") == "application/ld+json":
            continue
        for m in re.finditer(r"(?:\b(?:const|let|var)\s+|,\s*)([A-Za-z_$][\w$]*)\s*=\s*(?=[\[{])", text):
            start = m.end()
            end = _literal_end(text, start)
            if end < 0 or end - start < 500:
                continue
            try:
                found.append((m.group(1), json.loads(text[start:end])))
            except ValueError:
                pass
    return found


def _keep(sv):
    return sv and not sv.startswith(("/", "http", "data:", "#")) and not re.fullmatch(r"[0-9a-f]{10,}", sv)


def _strings(x, skip_keys=("es", "la", "s", "u", "url", "img", "thumb", "src")):
    if isinstance(x, str):
        sv = clean(x)
        return [sv] if _keep(sv) else []
    if isinstance(x, list):
        return [s for v in x for s in _strings(v)]
    if isinstance(x, dict):
        return [s for k, v in x.items() if k not in skip_keys for s in _strings(v)]
    return []


def format_embedded(name, data):
    lines = []
    if isinstance(data, dict) and isinstance(data.get("i"), list) and isinstance(data.get("c"), list):
        cats = data["c"]
        by = OrderedDict()
        for row in data["i"]:
            ci = row[1] if len(row) > 1 and isinstance(row[1], int) else 0
            label = clean(row[2]) if len(row) > 2 else ""
            tex = clean(row[3]) if len(row) > 3 and isinstance(row[3], str) else ""
            line = label if not tex or tex == label or re.fullmatch(r"[0-9a-f]{10,}", tex) else f"{label}  [{tex}]"
            by.setdefault(cats[ci] if ci < len(cats) else "Other", []).append(line)
        for c, ls in by.items():
            lines += ["", f"## {c} ({len(ls):,})"] + ls
        return lines
    if isinstance(data, list):
        for row in data:
            t = " | ".join(dict.fromkeys(_strings(row)))
            if t:
                lines.append(t)
        return lines
    if isinstance(data, dict):
        for k, v in data.items():
            sub = format_embedded(k, v) if isinstance(v, (list, dict)) else _strings(v)
            if sub:
                lines += ["", f"## {k}"] + sub
    return lines


def page_lines(html):
    soup = BeautifulSoup(html, "html.parser")
    data = embedded_data(soup)
    main =soup.find(id="main") or soup.body or soup
    for t in main.find_all(["script", "style", "svg", "noscript", "button", "template"]):
        t.decompose()
    for t in main.select("nav.crumbs, .gx-toc, .ad, ins"):
        t.decompose()
    for br in main.find_all("br"):
        br.replace_with("\n")
    # put block-level elements on their own lines, keep inline text together
    for t in main.find_all(["p", "li", "h1", "h2", "h3", "h4", "tr", "div", "dt", "dd", "summary", "figcaption"]):
        t.insert_before("\n")
        t.insert_after("\n")
    for t in main.find_all(["td", "th"]):
        t.insert_after(" | ")
    text = main.get_text("")
    out, blank = [], False
    for l in text.splitlines():
        l = re.sub(r"[ \t ]+", " ", l).strip().strip("|").strip()
        if not l:
            if not blank and out:
                out.append("")
            blank = True
            continue
        out.append(l)
        blank = False
    for name, d in data:
        ls = format_embedded(name, d)
        if len(ls) > 3:
            out += ["", "-" * 72, f"LISTED ON THIS PAGE ({name})", "-" * 72] + ls
    h1 = soup.find("h1")
    return (h1.get_text(" ", strip=True) if h1 else ""), out


def page_list(f):
    sm = f.get("/sitemap.xml") or ""
    paths = [u.replace(BASE, "") or "/" for u in re.findall(r"<loc>([^<]+)</loc>", sm)]
    singles, brands, profiles = [], [], []
    for p in paths:
        if p in SKIP_PAGES:
            continue
        if p.startswith("/brands/"):
            brands.append(p)
        elif re.match(r"^/characters/[^/]+$", p):
            profiles.append(p)
        elif ITEM_PAGE.match(p):
            continue
        else:
            singles.append(p)
    for p in EXTRA_PAGES:
        if p not in singles:
            singles.append(p)
    return singles, brands, profiles


def do_pages(f, args, index):
    singles, brands, profiles = page_list(f)
    print(f"  {len(singles)} pages, {len(brands)} brand pages, {len(profiles)} character pages")
    for i, p in enumerate(singles, 1):
        html = f.get(p)
        if not html:
            continue
        title, lines = page_lines(html)
        title = title or p
        w = Writer(args.output_dir, "page_" + slug(p), f"PAGE: {title}", BASE + p, args.max_lines, index)
        for l in lines:
            w.w(l)
        w.close()
        print(f"  [{i}/{len(singles)}] {p}: {len(lines):,} lines")
    for name, group, title in (("brands", brands, "BRANDS"), ("character_profiles", profiles, "CHARACTER PROFILES")):
        if not group:
            continue
        w = Writer(args.output_dir, name, title, BASE, args.max_lines, index)
        for p in group:
            html = f.get(p)
            if html:
                w.block(["", "#" * 72, f"# {BASE}{p}", "#" * 72] + page_lines(html)[1])
        w.close()
        print(f"  {name}: {len(group)} pages")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("output_dir", nargs="?", default="game_names")
    ap.add_argument("--max-lines", type=int, default=10000, help="most lines in one file")
    ap.add_argument("--delay", type=float, default=0.5, help="seconds to wait between requests")
    args = ap.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    f = Fetcher(args.delay)
    html = f.get("/dialogue") or ""
    m = re.search(r"/js/explorer\.js\?v=([\w.-]+)", html)
    ver = m.group(1) if m else ""

    index = []
    for name, job in [
        ("Props", do_props), ("Characters", do_characters), ("Clothes", do_clothes),
        ("Weapons", do_weapons), ("Vehicles", do_vehicles), ("Interiors", do_interiors),
        ("Customization", do_customization), ("Map places", do_map), ("Animation sets", do_animations),
        ("Videos", do_movies), ("Radio", do_radio), ("Social posts", do_social),
        ("Tuning and wheels", do_tuning), ("Animations", do_anim_clips), ("Effects", do_effects),
    ]:
        print(name)
        job(f, ver, args, index)
    print("Pages")
    do_pages(f, args, index)

    with open(os.path.join(args.output_dir, "README.txt"), "w", encoding="utf-8") as fh:
        fh.write(f"Everything with a name on {BASE}, one file per category.\n")
        fh.write(f"Files over {args.max_lines:,} lines are split into _part1, _part2, ...\n")
        fh.write("page_* files hold the readable text of one site page.\n\n")
        for fn, n, title in index:
            fh.write(f"{fn:60} {n:7,} lines  {title}\n")
    print(f"\n{len(index)} files, {sum(n for _, n, _ in index):,} lines in {args.output_dir}/")


if __name__ == "__main__":
    main()
