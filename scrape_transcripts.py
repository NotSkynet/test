#!/usr/bin/env python3
"""Download every mission cutscene transcript from six.mics.dev into one .docx.

Usage:
    python3 scrape_transcripts.py [output.docx] [--spanish] [--delay SECONDS]

Reads the mission list from /missions (in chapter order), fetches each
mission page, pulls the subtitles from every cutscene, and writes them
to a Word document: one heading per mission, one subheading per cutscene.
"""
import argparse
import re
import sys
import time

import requests
from bs4 import BeautifulSoup
from docx import Document
from docx.enum.text import WD_BREAK
from docx.shared import Pt, RGBColor

BASE = "https://six.mics.dev"
HEADERS = {"User-Agent": "transcript-exporter/1.0"}


def get(session, path, delay, retries=4):
    for attempt in range(retries):
        try:
            r = session.get(BASE + path, headers=HEADERS, timeout=30)
            if r.status_code == 200:
                time.sleep(delay)
                return r.text
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 ** attempt * 2)
                continue
            r.raise_for_status()
        except requests.RequestException as e:
            if attempt == retries - 1:
                raise
            print(f"  retry {path}: {e}", file=sys.stderr)
            time.sleep(2 ** attempt * 2)
    raise RuntimeError(f"failed to fetch {path}")


def mission_list(session, delay):
    """Return [(section, path)] in the order the /missions page lists them."""
    soup = BeautifulSoup(get(session, "/missions", delay), "html.parser")
    main = soup.find(id="main") or soup
    out, seen, section = [], set(), ""
    for el in main.find_all(["h2", "a"]):
        if el.name == "h2":
            section = el.get_text(" ", strip=True)
            continue
        href = (el.get("href") or "").split("?")[0].split("#")[0]
        if re.fullmatch(r"/missions/[^/]+", href) and href not in seen:
            seen.add(href)
            out.append((section, href))
    return out


def parse_mission(html):
    soup = BeautifulSoup(html, "html.parser")
    main = soup.find(id="main") or soup
    h1 = main.find("h1")
    title = h1.get_text(" ", strip=True) if h1 else "Untitled"
    cutscenes = []
    for cs in main.select("li.cs"):
        name_el = cs.select_one(".cs-h b")
        meta_el = cs.select_one(".cs-h .cs-m")
        code_el = cs.select_one(".cs-row code")
        lines = []
        for li in cs.select("ul.cs-sub > li"):
            sp = li.select_one(".cs-sp")
            es = li.select_one(".mx-es")
            speaker = sp.get_text(strip=True) if sp else ""
            spanish = es.get_text(" ", strip=True) if es else ""
            if sp:
                sp.extract()
            if es:
                es.extract()
            text = li.get_text(" ", strip=True)
            if text:
                lines.append((speaker, text, spanish))
        cutscenes.append({
            "name": name_el.get_text(strip=True) if name_el else "",
            "meta": meta_el.get_text(" ", strip=True) if meta_el else "",
            "code": code_el.get_text(strip=True) if code_el else "",
            "lines": lines,
        })
    return title, cutscenes


def build_doc(missions, out_path, spanish):
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)

    doc.add_heading("Mission Transcripts", 0)
    total_lines = sum(len(c["lines"]) for m in missions for c in m["cutscenes"])
    with_text = [m for m in missions if any(c["lines"] for c in m["cutscenes"])]
    doc.add_paragraph(
        f"Cutscene subtitles from {BASE}/missions: {len(with_text)} missions "
        f"with transcripts, {total_lines:,} lines."
    )

    section = None
    for m in with_text:
        if m["section"] != section:
            section = m["section"]
            p = doc.add_paragraph()
            p.add_run().add_break(WD_BREAK.PAGE)
            doc.add_heading(section or "Missions", 1)
        doc.add_heading(m["title"], 2)
        doc.add_paragraph(BASE + m["path"]).runs[0].font.color.rgb = RGBColor(0x66, 0x66, 0x66)
        for c in m["cutscenes"]:
            if not c["lines"]:
                continue
            doc.add_heading(c["name"] or c["code"], 3)
            info = " · ".join(x for x in (c["code"], c["meta"]) if x)
            if info:
                r = doc.add_paragraph().add_run(info)
                r.italic = True
                r.font.size = Pt(9)
                r.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
            for speaker, text, es in c["lines"]:
                p = doc.add_paragraph()
                p.paragraph_format.space_after = Pt(2)
                if speaker:
                    p.add_run(speaker + ": ").bold = True
                p.add_run(text)
                if spanish and es:
                    r = p.add_run("\n" + es)
                    r.italic = True
                    r.font.color.rgb = RGBColor(0x55, 0x55, 0x55)
    doc.save(out_path)
    return len(with_text), total_lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("output", nargs="?", default="transcripts.docx")
    ap.add_argument("--spanish", action="store_true", help="include the Spanish line under each English line")
    ap.add_argument("--delay", type=float, default=0.5, help="seconds to wait between requests")
    args = ap.parse_args()

    session = requests.Session()
    entries = mission_list(session, args.delay)
    print(f"Found {len(entries)} missions")
    missions = []
    for i, (section, path) in enumerate(entries, 1):
        title, cutscenes = parse_mission(get(session, path, args.delay))
        n = sum(len(c["lines"]) for c in cutscenes)
        print(f"[{i}/{len(entries)}] {title}: {len(cutscenes)} cutscenes, {n} lines")
        missions.append({"section": section, "path": path, "title": title, "cutscenes": cutscenes})

    n_missions, n_lines = build_doc(missions, args.output, args.spanish)
    print(f"Wrote {args.output}: {n_missions} missions, {n_lines:,} lines")


if __name__ == "__main__":
    main()
