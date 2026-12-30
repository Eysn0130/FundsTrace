"""Check the eight published reading paths and their shared local movies, without network access.

Use --probe to check MP4 streams with ffprobe. A bare run needs only Python 3.11.
"""

import argparse
import hashlib
import json
import re
import stat
import subprocess
from decimal import Decimal
from html.parser import HTMLParser
from itertools import accumulate
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
LANGUAGES = ("zh-CN", "en", "ja", "fr", "ru", "pt-BR", "ko", "zh-TW")
GUIDE = "https://fundstrace.cn/download.html"
LATEST = "https://github.com/Eysn0130/FundsTrace/releases/latest"
# Basename, poster, seconds, frames per second, cues per language.
MOVIES = (
    ("panorama", "opening", 33, 30, 10),
    ("analysis", "payments", 54, 30, 13),
    ("conversation", "north", 42, 24, 8),
    ("library", "library", 35, 24, 6),
    ("citations", "note-path", 24, 24, 7),
    ("follow", "trace", 42, 24, 8),
    ("coast", "coast", 27, 24, 6),
    ("meeting", "warehouse-centre", 26, 24, 6),
    ("scope", "scope", 25, 24, 5),
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.links = []
        self.resources = set()
        self.players = {}
        self.clips = {}
        self.lines = {}
        self.current = None
        self.language = None
        self.feed(path.read_text(encoding="utf-8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for key in ('href', 'src', 'srcset', 'poster'):
            if a.get(key):
                self.resources.add(a[key])
        if tag == 'meta' and a.get('property') == 'og:image':
            self.resources.add(a['content'])
        if tag == "html":
            self.language = a.get("lang")
        elif tag == "a":
            self.links.append(a)
        elif tag == "img":
            require("alt" in a, "Image without alt attribute")
        elif tag == "video":
            self.current = a["src"]
            require(self.current not in self.players, "Duplicate video")
            self.players[self.current] = a
            self.lines[self.current] = []
        elif tag == "track":
            require(self.current not in self.clips, "Duplicate track")
            self.clips[self.current] = a
        elif tag == "li" and "data-cue" in a:
            start, end = map(Decimal, a["data-range"].split())
            self.lines[self.current].append((start, end, a["data-cue"]))


def seconds(timecode):
    require(re.fullmatch(r"00:[0-5]\d:[0-5]\d\.\d{3}", timecode), timecode)
    _, minutes, tail = timecode.split(":")
    return 60 * Decimal(minutes) + Decimal(tail)


def read_track(path, duration):
    header, *sections = path.read_text(encoding="utf-8").strip().split("\n\n")
    require(header == "WEBVTT", path.name)
    cues = []
    cursor = Decimal(0)
    for section in sections:
        timing, *lines = section.splitlines()
        start, end = map(seconds, timing.split(" --> "))
        require(start == cursor and end > start, timing)
        require(0 < len(lines) <= 2 and all(s.strip() for s in lines), timing)
        cues.append((start, end, "\n".join(lines)))
        cursor = end
    require(cursor == duration, f"{path.name} end time")
    return cues


def check_paths(language, films):
    first = language == "zh-CN"
    site = ROOT / "site" / ("index.html" if first else language + ".html")
    home = ROOT.parent / "README.md" if first else ROOT / f"README.{language}.md"
    guide = ROOT / ("film.md" if first else f"film.{language}.md")
    article = home.read_text(encoding="utf-8")
    text = guide.read_text(encoding="utf-8")
    page = Page(site)
    require(page.language == language, site.name)
    links = {a["href"] for a in page.links}
    downloads = [a["href"] for a in page.links if "download" in a]
    expected = {"../assets/" + entry[0] + ".mp4" for entry in MOVIES}
    require(set(page.players) == set(page.clips) == expected, site.name)
    require({GUIDE, LATEST} <= links, f"{language} Windows links")
    require(all(f'href="{u}"' in article for u in (GUIDE, LATEST)), home.name)
    starts = [a.get("href") for a in page.links if a.get("data-start") == "film"]
    require(starts == ["#film"], f"{language} start")
    follow = [a["href"] for a in page.links if a.get("data-start") == "analysis"]
    require(follow == ["#analysis"], f"{language} payment replay")
    prefix = "showcase-021/" if first else ""
    for filename in ("analysis.docx", "concentration.pptx", "transfers.xlsx", "connections.canvas",
                     "S-1024.csv", "selected.csv"):
        link = f"samples/{filename}"
        require((ROOT / link).is_file(), filename)
        require(downloads.count("../" + link) == 1, f"{language} download {filename}")
        require(f'href="{prefix}{link}?raw=1"' in article, f"{language} sample {filename}")
    for n in range(1, 11):
        proof = f"assets/folio/{n:02d}.webp"
        require((ROOT / proof).is_file(), proof)
        require("../" + proof in links and f"{prefix}{proof}?raw=1" in article, proof)
    for name in ("payments", "recipients", "work", "references"):
        motion = f"assets/{name}-motion.webp"
        require((ROOT / motion).is_file(), motion)
        require("../" + motion in page.resources and f'srcset="{prefix}{motion}"' in article, motion)
    for name, poster, duration, _, count in films:
        raw = f"assets/{name}.mp4?raw=1"
        src = f"../assets/{name}.mp4"
        track_path = f"tracks/{language}/{name}.vtt"
        require('href="' + ("showcase-021/" if first else "") + raw + '"' in article, raw)
        require(f"]({raw})" in text and f"](site/{track_path}?raw=1)" in text, guide.name)
        require(downloads.count(src) == downloads.count(track_path) == 1, src)
        player, track = page.players[src], page.clips[src]
        require(player["poster"] == f"../assets/{poster}.webp", src)
        require((site.parent / player["poster"]).is_file(), poster)
        require(player["preload"] == "none" and "autoplay" not in player, src)
        require({"controls", "playsinline"} <= player.keys(), src)
        require(track["src"] == track_path and track["srclang"] == language, track_path)
        require(track["kind"] == "captions" and track["label"], track_path)
        cues = read_track(site.parent / track_path, duration)
        require(len(cues) == count and page.lines[src] == cues, track_path)


def check_sequence():
    """Compare the on-page reading aid and its static fallback with the original statement."""
    from verify_network import HUB, NEXT, SOURCE, parse

    names, ledger = parse(SOURCE.read_bytes())
    deposit, = (p for p in ledger if (p.payer, p.payee) == (HUB, NEXT))
    payments = [p for p in ledger if p.payer == NEXT and p.time > deposit.time]
    expected = [[p.row, str(p.time), names[p.payee], p.cents] for p in payments]
    js = (ROOT / "site/campaign.js").read_text(encoding="utf-8")
    # Read only the literal data. No JavaScript execution is needed.
    table, = re.findall(r"const transfers\s*=\s*(\[.*?\])\s*;", js, re.DOTALL)
    require(json.loads(table) == expected, "Interactive statement rows")

    totals = list(accumulate(p.cents for p in payments))
    crossing = next(i for i, total in enumerate(totals, 1) if total > deposit.cents)
    require((deposit.row, len(totals), crossing) == (443, 11, 8), "Payment timeline")
    row, stamp, recipient, amount = expected[crossing - 1]

    def y(cents):
        return round(282 - cents / 210_000)

    def profile(count):
        return "M18 282" + "".join(
            f" H{18 + 54 * n}V{y(cents)}" for n, cents in enumerate(totals[:count], 1)
        )

    for lang in LANGUAGES:
        name = "index" if lang == "zh-CN" else lang
        markup = (ROOT / "site" / f"{name}.html").read_text(encoding="utf-8")
        section, = re.findall(r'<details [^>]*id="sequence".*?</details>', markup, re.DOTALL)
        values = dict(re.findall(r'<dd data-entry="(\w+)"[^>]*>([^<]+)</dd>', section))
        running, = re.findall(r'class="running">([^<]+)<', section)
        incoming, = re.findall(r"<b>([^<]+) CNY</b>", section)

        def monetary(fen):
            number = f"{Decimal(fen) / 100:,.2f}"
            if lang in ("fr", "ru", "pt-BR"):
                group = "." if lang == "pt-BR" else "\u202f"
                return number.translate(str.maketrans({",": group, ".": ","}))
            return number

        require(values == dict(source=str(row), recipient=recipient, when=stamp, amount=monetary(amount)),
                f"{lang} initial payment")
        require((running, incoming) == (monetary(totals[crossing - 1]), monetary(deposit.cents)),
                f"{lang} initial totals")
        for key, line in (("course", profile(len(payments))), ("past", profile(crossing)),
                          ("threshold", f"M18 {y(deposit.cents)}H612")):
            require(f'class="{key}" d="{line}"' in section, f"{lang} {key}")
        require('download href="../samples/chronology.md"' in section, f"{lang} timeline notes")
    print(len(expected), "transfers checked against the CSV and eight static charts")


def probe(path, duration, rate):
    data = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_chapters",
        "-show_format", "-of", "json", str(path),
    ]))
    require(len(data["streams"]) == 1 and not data["chapters"], path.name)
    video = data["streams"][0]
    require((video["codec_name"], video["pix_fmt"]) == ("h264", "yuv420p"), path.name)
    require((video["width"], video["height"]) == (1920, 1080), path.name)
    require(video["r_frame_rate"] == f"{rate}/1", path.name)
    require(Decimal(video["duration"]) == duration, path.name)
    require(int(video["nb_frames"]) == duration * rate, path.name)
    if path.name in {"panorama.mp4", "analysis.mp4"}:
        require(video.get("field_order") == "progressive", "Expected progressive frames")
        require(video.get("sample_aspect_ratio") == "1:1", "Expected square pixels")
        require(video.get("color_range") == "tv", "Expected limited-range video")
        for field in ("color_space", "color_primaries", "color_transfer"):
            require(video.get(field) == "bt709", f"Expected BT.709 for {field}")
    fields = set(data["format"].get("tags", {})) | set(video.get("tags", {}))
    allowed = {"major_brand", "minor_version", "compatible_brands", "language",
               "handler_name", "vendor_id", "encoder"}
    require(fields <= allowed, f"{path.name} unexpected tags")


def check_archive(path):
    """Compare a portable campaign export with the checkout. Never extract archive files."""
    files = {"assets/flags/NOTICE.md": ROOT / "assets/flags/NOTICE.md"}
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        files[name] = ROOT.parents[1] / name
    for lang in LANGUAGES:
        site = ROOT / "site" / ("index.html" if lang == "zh-CN" else lang + ".html")
        files[site.relative_to(ROOT).as_posix()] = site
        for source in Page(site).resources:
            ref = urlsplit(source)
            if ref.scheme or ref.netloc or not ref.path:
                continue
            linked = (site.parent / unquote(ref.path)).resolve()
            require(linked.is_relative_to(ROOT) and linked.is_file(), source)
            files[linked.relative_to(ROOT).as_posix()] = linked
    prefix = "FundsTrace/"
    index = "SHA256SUMS.txt"
    readme = "START.txt"
    names = {prefix + key for key in set(files) | {index, readme}}
    checksums = {}
    with ZipFile(path) as archive:
        require(not archive.comment, "Unexpected archive comment")
        require(len(names) == len(archive.namelist()) and names == set(archive.namelist()),
                "Archive members differ from the site and required notices")
        for member in archive.infolist():
            require(not member.extra and not member.comment, member.filename)
            require(stat.S_ISREG(member.external_attr >> 16), member.filename)
            key = member.filename[len(prefix):]
            if key in (index, readme):
                require(member.file_size <= 65536, key)
            else:
                require(member.file_size == files[key].stat().st_size, key)
            if key == index:
                continue
            with archive.open(member) as compressed:
                digest = hashlib.file_digest(compressed, "sha256").hexdigest()
            if key != readme:
                with files[key].open("rb") as local:
                    require(digest == hashlib.file_digest(local, "sha256").hexdigest(), key)
            checksums[key] = digest
        expected = "".join(f"{digest}  {key}\n" for key, digest in sorted(checksums.items()))
        require(archive.read(prefix + index) == expected.encode("utf-8"), index)
    print("Checked", len(names), "campaign files including license, instructions and checksums")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--probe", action="store_true", help="Check MP4 headers with ffprobe")
    cli.add_argument("--only", choices=[m[0] for m in MOVIES], help="Check one movie")
    cli.add_argument("--archive", type=Path, help="Check the portable site ZIP against this checkout")
    args = cli.parse_args()
    if args.archive:
        check_archive(args.archive)
    check_sequence()
    films = [m for m in MOVIES if not args.only or args.only == m[0]]
    for language in LANGUAGES:
        check_paths(language, films)
    for name, _, duration, rate, _ in films:
        path = ROOT / "assets" / (name + ".mp4")
        if args.probe:
            probe(path, duration, rate)
        with path.open("rb") as stream:
            print(hashlib.file_digest(stream, "sha256").hexdigest(), path.name)
    print(len(films) * len(LANGUAGES), "tracks across", len(LANGUAGES), "languages")


if __name__ == "__main__":
    main()
