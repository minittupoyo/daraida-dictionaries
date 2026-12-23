#!/usr/bin/env python3
"""元データを取得して辞書を作り、前回のリリースから変わっていればrelease/に書く。

使い方: build.py <前回のリリースのファイルを置いたディレクトリ>
"""
import bz2
import gzip
import http.client
import math
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# Daraida本体に組み込まれている辞書と同じ版
MOZC_COMMIT = "12158a2d9f822f9ce259e8bd95925b6d886654f0"
MOZC_URL = f"https://raw.githubusercontent.com/google/mozc/{MOZC_COMMIT}/src/data/dictionary_oss"
SPARQL_URL = "https://query.wikidata.org/sparql"
ATTEMPTS = 4

CORPUS_WORDS = 250_000_000
MIN_COUNT = 20
MIN_COUNT_ASCII = 200
KANA_NAME = re.compile(r"(?=.*[ァ-ヶ])[ぁ-ゖァ-ヶー・!?☆★♪]+")
JAPANESE = re.compile(r"[ぁ-ゖァ-ヶ一-鿿]")

UT = "https://github.com/utuhiro78"
UT_SOURCES = [
    f"mozcdic-ut-jawiki ({UT}/mozcdic-ut-jawiki): CC BY-SA。日本語版Wikipedia (https://ja.wikipedia.org/) に基づく",
    f"mozcdic-ut-sudachidict ({UT}/mozcdic-ut-sudachidict): Apache License 2.0。SudachiDictに基づく",
    f"mozcdic-ut-personal-names ({UT}/mozcdic-ut-personal-names): Apache License 2.0",
    f"mozcdic-ut-place-names ({UT}/mozcdic-ut-place-names): Public Domain。日本郵便の郵便番号データに基づく",
]
NOTE = "上記から語を選別し、コストを付け直したもの。全体をCC BY-SAで配布する"
DICTIONARIES = {
    "anime": ("アニメ・ゲーム", [*UT_SOURCES, "Wikidata (https://www.wikidata.org/): CC0。語の選別と、作品名の略語に使用", NOTE]),
    "general": ("固有名詞・新語", [*UT_SOURCES, NOTE]),
    "abbreviations": ("略語", ["手作業で作成。CC BY-SAで配布する"]),
}
# 語数がこの割合を下回ったら、元データの異常とみなして公開しない
MIN_RATIO = 0.95
REQUIRED = {"anime": ["葬送のフリーレン", "推しの子", "竈門炭治郎"], "general": ["Gmail"], "abbreviations": ["今年もよろしくお願いします"]}
KANA = re.compile(r"[ぁ-ゖー]+")
TWO_MORAE = re.compile(r"(?:[^ぁぃぅぇぉゃゅょゎ][ぁぃぅぇぉゃゅょゎ]?){2}")
ABBREVIATION = re.compile(r"[ぁ-ゖァ-ヶー一-鿿]{2,7}")
MAX_ABBREVIATED_READINGS = 4
# 手書きの略語を、言語モデルが好む自然な文より前に出すための差
SHORT_BONUS = 3000
# 正式名称を略語より後ろに出すための差
EXPANSION_COST = 3000
PLAIN = re.compile(r"[ぁ-ゖァ-ヶー一-鿿・！？]+")

WORKS = {
    "anime": "Q1107 Q63952888 Q20650540 Q220898 Q117467246 Q11086742 Q202866",
    "manga": "Q21198342 Q8274",
    "novel": "Q747381 Q104213567",
    "game": "Q7889 Q7058673 Q116741534",
    "franchise": "Q196600 Q18591554",
    "character": "Q80447738 Q87576284 Q1569167",
}
OCCUPATIONS = {"person": "Q622807 Q55155641 Q191633"}


def fetch(url: str, data: dict[str, str] | None = None) -> bytes:
    body = urllib.parse.urlencode(data).encode() if data else None
    headers = {"Accept": "text/tab-separated-values, */*", "User-Agent": "daraida-dictionaries/1.0"}
    for attempt in range(ATTEMPTS):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, body, headers), timeout=90) as response:
                return response.read()
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError) as error:
            if attempt == ATTEMPTS - 1:
                raise
            print(f"retry: {url}: {error}", flush=True)
            time.sleep(20 * (attempt + 1))
    raise AssertionError


def query(prop: str, classes: str, label: str) -> str:
    values = " ".join(f"wd:{c}" for c in classes.split())
    return f"""SELECT DISTINCT ?name ?links WHERE {{
  VALUES ?class {{ {values} }}
  ?item wdt:{prop} ?class ; wikibase:sitelinks ?links ; {label} ?name .
  FILTER(LANG(?name) = "ja")
}}"""


def alias_query(classes: str) -> str:
    """作品名と、その別名の組。"""
    values = " ".join(f"wd:{c}" for c in classes.split())
    return f"""SELECT DISTINCT ?name ?alias WHERE {{
  # 件数の少ない順に絞り込まないと、制限時間に収まらない
  hint:Query hint:optimizer "None" .
  VALUES ?class {{ {values} }}
  ?item wdt:P31 ?class .
  ?item skos:altLabel ?alias . FILTER(LANG(?alias) = "ja")
  ?item rdfs:label ?name . FILTER(LANG(?name) = "ja")
}}"""


def fetch_rows(sparql: str) -> bytes:
    """結果を「文字列\\t値」の行にして返す。"""
    for attempt in range(ATTEMPTS):
        lines = fetch(SPARQL_URL, {"query": sparql}).decode().splitlines()[1:]
        # 時間切れになると、途中までの結果の後ろに例外が続く
        if lines and all(line.startswith('"') and "\t" in line for line in lines):
            rows = (line.removesuffix('"@ja').replace('"@ja\t"', "\t").replace('"@ja\t', "\t") for line in lines)
            return "".join(f"{row[1:]}\n" for row in rows).encode()
        print(f"retry: incomplete result ({len(lines)} lines)", flush=True)
        time.sleep(20 * (attempt + 1))
    raise RuntimeError("Wikidataの結果が不完全です")


def download(cache: Path) -> None:
    def save(target: Path, load: Callable[[], bytes]) -> None:
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(load())
        print(f"{target.relative_to(cache)}: {target.stat().st_size} bytes", flush=True)

    jobs = []
    for i in range(10):
        name = f"dictionary{i:02}.txt"
        jobs.append((cache / "mozc" / name, lambda name=name: fetch(f"{MOZC_URL}/{name}")))
    for name in ("jawiki", "sudachidict", "personal-names", "place-names"):
        url = f"{UT}/mozcdic-ut-{name}/raw/HEAD/mozcdic-ut-{name}.txt.bz2"
        jobs.append((cache / "ut" / f"{name}.txt", lambda url=url: bz2.decompress(fetch(url))))
    for name, classes in WORKS.items():
        if name != "character":
            sparql = alias_query(classes)
            jobs.append((cache / "aliases" / f"{name}.tsv", lambda sparql=sparql: fetch_rows(sparql)))
    for prop, groups in (("P31", WORKS), ("P106", OCCUPATIONS)):
        for name, classes in groups.items():
            for suffix, label in (("", "rdfs:label"), ("_alias", "skos:altLabel")):
                sparql = query(prop, classes, label)
                jobs.append((cache / "wikidata" / f"{name}{suffix}.tsv", lambda sparql=sparql: fetch_rows(sparql)))
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda job: save(*job), jobs))


def load_mozc(cache: Path) -> tuple[set[tuple[str, str]], set[str]]:
    pairs = set()
    for path in (cache / "mozc").glob("*.txt"):
        for line in path.read_text(encoding="utf-8").splitlines():
            fields = line.split("\t")
            pairs.add((fields[0], fields[4]))
    return pairs, {surface for _, surface in pairs}


def normalize(name: str) -> str:
    return unicodedata.normalize("NFKC", name)


def load_titles(cache: Path) -> dict[str, int]:
    """作品名・人物名と、その記事がある言語の数(知名度の目安)。"""
    titles = {}
    for path in (cache / "wikidata").glob("*.tsv"):
        for line in path.read_text(encoding="utf-8").splitlines():
            name, links = line.rsplit("\t", 1)
            name = normalize(name)
            titles[name] = max(titles.get(name, 0), int(links))
    return titles


def kana_reading(name: str) -> str:
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in re.sub("[・!?☆★♪]", "", name))


def title_cost(reading: str, links: int) -> float:
    cost = 8500 - 600 * math.log(1 + links)
    # 短い読みは普通の語と衝突しやすい
    return max(cost, {2: 9000, 3: 7500}.get(len(reading), 5500))


def build_titles(readings: dict[str, set[str]], titles: dict[str, int], mozc: set[tuple[str, str]]) -> list[tuple]:
    rows = []
    for surface, candidates in readings.items():
        written = full_width(surface)
        for reading in candidates:
            if (reading, surface) not in mozc:
                rows.append((reading, written, round(title_cost(reading, titles[surface]))))
    return rows


def abbreviated_readings(alias: str, title: str, reading: str, kanji: dict[str, set[str]]) -> set[str]:
    """作品名の略語の読みを、正式名称の読みから推定する。略語でなければ空。"""
    position = 0
    paths = {("", 0)}
    for ch in alias:
        kana = kana_reading(ch)
        if not KANA.fullmatch(kana):
            position = title.find(ch, position) + 1
            if position == 0:
                return set()
        options = {kana} if KANA.fullmatch(kana) else kanji.get(ch, set())
        # 「妹」を「いも」と略すように、漢字の読みは2拍に縮めることがある
        options = options | {short.group() for option in options if (short := TWO_MORAE.match(option))}
        found = {(option, reading.find(option, end)) for _, end in paths for option in options}
        found = {option for option, start in found if start >= 0}
        if any(len(option) > 1 for option in found):
            found = {option for option in found if len(option) > 1}
        paths = {
            (text + option, reading.find(option, end) + len(option))
            for text, end in paths for option in found if reading.find(option, end) >= 0
        }
    return {text for text, _ in paths if 2 <= len(text) <= 9 and len(text) < len(reading) * 0.7}


def build_title_abbreviations(cache: Path, readings: dict[str, set[str]], titles: dict[str, int], mozc: set[tuple[str, str]]) -> list[tuple]:
    kanji, known = defaultdict(set), defaultdict(set)
    for surface, candidates in readings.items():
        known[compact(surface)] |= candidates
    for reading, surface in mozc:
        if len(surface) == 1:
            kanji[surface].add(reading)
        known[compact(normalize(surface))].add(reading)
    rows = []
    pairs = {
        tuple(map(normalize, line.split("\t")))
        for path in (cache / "aliases").glob("*.tsv") for line in path.read_text(encoding="utf-8").splitlines()
    }
    for title, alias in sorted(pairs):
        if not ABBREVIATION.fullmatch(alias) or len(alias) > len(title) * 0.6:
            continue
        for reading in known.get(compact(title), ()):
            for short in sorted(abbreviated_readings(alias, title, reading, kanji))[:MAX_ABBREVIATED_READINGS]:
                cost = round(title_cost(short, titles.get(title, 0)))
                if (short, alias) not in mozc:
                    rows.append((short, alias, cost))
                # 正式名称は略語より後ろに出す
                rows.append((short, full_width(title), max(cost, 7000) + EXPANSION_COST))
    return rows


def load_abbreviations() -> list[tuple]:
    rows = []
    for line in (ROOT / "data/abbreviations.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            continue
        reading, short, expansions = line.split("\t")
        cost = {1: 9000, 2: 8000}.get(len(reading), 6500)
        rows.append((reading, short, cost - SHORT_BONUS))
        rows += ((reading, text, cost + EXPANSION_COST + i * 200) for i, text in enumerate(expansions.split("/")))
    return sorted(rows)


def compact(name: str) -> str:
    """データによって有無が違う、空白と句点を除く。"""
    return re.sub(r"[\s。]", "", name)


def full_width(name: str) -> str:
    """日本語の名前では、全角の記号を使う。"""
    return name.translate(str.maketrans("!?:~", "！？：～")) if JAPANESE.search(name) else name


def build(cache: Path) -> dict[str, list[tuple]]:
    counts = {}
    for line in gzip.decompress((ROOT / "data/counts.tsv.gz").read_bytes()).decode().splitlines():
        count, surface = line.split("\t")
        counts[surface] = int(count)
    mozc_pairs, mozc_surfaces = load_mozc(cache)

    titles = load_titles(cache)
    title_readings = defaultdict(set)
    for name, links in titles.items():
        if links >= 3 and len(name) >= 3 and KANA_NAME.fullmatch(name):
            title_readings[name].add(kana_reading(name))

    readings = defaultdict(set)
    for path in sorted((cache / "ut").glob("*.txt")):
        for line in path.read_text(encoding="utf-8").splitlines():
            reading, _, _, _, surface = line.split("\t")
            if len(reading) >= 2 and len(surface) >= 2 and normalize(surface) in titles:
                title_readings[normalize(surface)].add(reading)
            minimum = MIN_COUNT_ASCII if surface.isascii() else MIN_COUNT
            if len(reading) < 2 or len(surface) < 2 or counts.get(surface, 0) < minimum:
                continue
            if (reading, surface) not in mozc_pairs:
                readings[surface].add(reading)

    rows = []
    for surface, candidates in readings.items():
        cost = -500 * math.log(counts[surface] / CORPUS_WORDS)
        # 短い語は他の語の一部として数えられやすい
        cost = max(cost, {2: 7500, 3: 6500}.get(len(surface), 5500))
        # 別の読みで登録済みの語は、珍しい読みとみなす
        if surface in mozc_surfaces:
            cost += 2500
        elif len(candidates) > 1:
            cost += 1000
        for reading in candidates:
            rows.append((reading, surface, round(cost)))
    rows += build_titles(title_readings, titles, mozc_pairs)
    rows += build_title_abbreviations(cache, title_readings, titles, mozc_pairs)
    cheapest = {}
    for row in sorted(rows, key=lambda row: (row[2], row)):
        cheapest.setdefault((row[0], normalize(row[1])), row)
    split = {"anime": [], "general": []}
    for row in sorted(cheapest.values()):
        split["anime" if normalize(row[1]) in titles else "general"].append(row)
    split["abbreviations"] = load_abbreviations()
    return split


def read_release(path: Path) -> tuple[str, list[tuple]]:
    if not path.exists():
        return "", []
    version, words = "", []
    for line in gzip.decompress(path.read_bytes()).decode().splitlines():
        if line.startswith("# version: "):
            version = line.removeprefix("# version: ")
        elif not line.startswith("#"):
            reading, surface, cost = line.split("\t")
            words.append((reading, surface, int(cost)))
    return version, words


def next_version(previous: str) -> str:
    today = f"{date.today():%Y.%m.%d}"
    if not previous.startswith(today):
        return today
    return f"{today}.{int(previous.removeprefix(today).lstrip('.') or 0) + 1}"


def check(name: str, words: list[tuple], previous: list[tuple]) -> None:
    surfaces = {word[1] for word in words}
    missing = [word for word in REQUIRED[name] if word not in surfaces]
    if missing or len(words) < len(previous) * MIN_RATIO:
        sys.exit(f"{name}: 元データに異常があります({len(previous)}語→{len(words)}語、見つからない語: {missing})")


def write_dictionary(name: str, words: list[tuple], version: str) -> None:
    title, sources = DICTIONARIES[name]
    headers = [f"# name: {title}", f"# version: {version}", *(f"# license: {source}" for source in sources)]
    text = "\n".join([*headers, *("\t".join(map(str, word)) for word in words)]) + "\n"
    release = ROOT / f"release/daraida-{name}.txt.gz"
    release.parent.mkdir(exist_ok=True)
    release.write_bytes(gzip.compress(text.encode(), mtime=0))


def describe(name: str, words: list[tuple], previous: list[tuple]) -> str:
    """リリースノートに載せる、前回からの変化。"""
    old, new = {word[1] for word in previous}, {word[1] for word in words}
    text = f"- {DICTIONARIES[name][0]}: {len(words):,}語(追加{len(new - old):,}、削除{len(old - new):,})"
    added = [word[1] for word in sorted(words, key=lambda word: word[2]) if word[1] not in old and PLAIN.fullmatch(word[1])]
    examples = "、".join(list(dict.fromkeys(added))[:10])
    return f"{text}\n  - 追加した語の例: {examples}" if examples else text


def main() -> None:
    cache = ROOT / "cache"
    download(cache)
    dictionaries = build(cache)
    previous = {name: read_release(Path(sys.argv[1]) / f"daraida-{name}.txt.gz") for name in dictionaries}
    for name, words in dictionaries.items():
        check(name, words, previous[name][1])
    if all(words == previous[name][1] for name, words in dictionaries.items()):
        print("前回のリリースから変化なし")
        return
    version = next_version(previous["anime"][0])
    for name, words in dictionaries.items():
        write_dictionary(name, words, version)
    notes = [describe(name, words, previous[name][1]) for name, words in dictionaries.items()]
    (ROOT / "release/notes.md").write_text("\n".join(notes) + "\n", encoding="utf-8")
    (ROOT / "release/version").write_text(version, encoding="utf-8")
    with open(ROOT / "HISTORY.md", "a", encoding="utf-8") as f:
        f.write(f"| {' | '.join([version, *(f'{len(words):,}' for words in dictionaries.values())])} |\n")
    print("\n".join([version, *notes]))


if __name__ == "__main__":
    main()
