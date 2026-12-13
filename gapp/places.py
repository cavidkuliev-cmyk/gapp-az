"""Справочник Баку (районы и посёлки) и поиск мест в тексте заметки.

Данные лежат в gapp/places.yaml. Сравнение идёт по «свёрнутому» тексту: нижний регистр,
азербайджанские буквы заменены латинскими (ə→e, ı→i, ş→s, ç→c, ğ→g, ö→o, ü→u), ё→е.
"""
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

PLACES_PATH = Path(__file__).with_name("places.yaml")

_FOLD = str.maketrans({"ə": "e", "ı": "i", "ş": "s", "ç": "c", "ğ": "g", "ö": "o", "ü": "u", "ё": "е",
                       "̇": None})


def fold(text: str) -> str:
    """Свёрнутый текст той же длины, что исходный (кроме редкой комбинируемой точки над i)."""
    return (text or "").replace("İ", "i").replace("I", "ı").lower().translate(_FOLD)


# После строгого имени должно идти одно из этих слов, либо перед ним «посёлок»/«район».
_STRICT_AFTER = re.compile(r"^\w*[\s-]+(rayon|r-n|retsi|etsi|qesebe|qes\b|район|р-н|пос[её]л|эцси|рэтси)")
_STRICT_BEFORE = re.compile(r"(посел\w*|посёл\w*|пос\.|район\w*|qesebesi)\s*$")
# Окончания, с которыми строгое имя засчитывается само: Nizamidə, Xətaidən, Nəsiminin.
_STRICT_SUFFIX = re.compile(r"^(?:de|da|nde|nda|den|dan|nden|ndan|nin|nun|in|un|ye|ya|e|a)$")


@dataclass(frozen=True)
class Place:
    kind: str          # district или settlement
    slug: str
    az: str
    ru: str
    district: str      # для района совпадает со slug


@dataclass(frozen=True)
class _Name:
    place: Place
    regex: re.Pattern
    strict: bool


@lru_cache(maxsize=1)
def load(path: str | None = None) -> tuple[dict[str, Place], dict[str, Place], list[_Name]]:
    data = yaml.safe_load(Path(path or PLACES_PATH).read_text(encoding="utf-8"))
    districts, settlements, names = {}, {}, []
    for kind, rows in (("district", data["districts"]), ("settlement", data["settlements"])):
        for row in rows:
            slug = str(row["slug"])
            place = Place(kind, slug, row["az"], row["ru"], row.get("district", slug))
            (districts if kind == "district" else settlements)[slug] = place
            for name in row.get("names") or [row["az"]]:
                folded = fold(str(name))
                body = r"[\s-]+".join(re.escape(part) for part in re.split(r"[\s-]+", folded))
                # Русские прилагательные (Хатаинский) однозначны, строгость к ним не относится.
                strict = bool(row.get("strict")) and not folded.endswith("ск")
                names.append(_Name(place, re.compile(r"(?<!\w)" + body + r"(\w*)"), strict))
    for place in settlements.values():
        if place.district not in districts:
            raise ValueError(f"places.yaml: у посёлка {place.slug} неизвестный район {place.district}")
    # Длинные имена первыми: «Yeni Suraxanı» раньше «Suraxanı», «Binəqədi» раньше «Binə».
    names.sort(key=lambda n: -len(n.regex.pattern))
    return districts, settlements, names


def districts() -> dict[str, Place]:
    return load()[0]


def settlements() -> dict[str, Place]:
    return load()[1]


def find(text: str) -> list[tuple[int, Place]]:
    """Места, упомянутые в тексте, в порядке появления: [(позиция, место)]. Пересечения не повторяются."""
    folded = fold(text)
    taken: list[tuple[int, int]] = []
    found: list[tuple[int, Place]] = []
    for name in load()[2]:
        for m in name.regex.finditer(folded):
            start, end = m.span()
            if any(start < b and a < end for a, b in taken):
                continue
            if name.strict and not (
                _STRICT_SUFFIX.match(m.group(1))
                or _STRICT_AFTER.match(folded[end - len(m.group(1)):])
                or _STRICT_BEFORE.search(folded[max(0, start - 20):start])
            ):
                continue
            taken.append((start, end))
            found.append((start, name.place))
    found.sort(key=lambda item: item[0])
    return found


_BAKU = re.compile(r"(?<!\w)(baki|baku|бакинск|баку)(?!\.ws|\w*\.ws)")      # Baku.ws — имя издания, не город

# Районы и города Азербайджана вне Баку и соседние страны: заметка о них не про бакинские отключения.
_REGIONS = re.compile(r"(?<!\w)(" + "|".join((
    "agcabedi", "agdam", "agdas", "agstafa", "agsu", "astara", "babek", "balaken", "berde", "beyleqan",
    "bilesuvar", "cebrayil", "celilabad", "culfa", "dasken", "fuzuli", "gedebey", "gence", "goranboy",
    "goycay", "goygol", "haciqabul", "imisli", "ismayilli", "kelbecer", "kengerli", "kurdemir", "lacin",
    "lenkeran", "lerik", "masalli", "mingecevir", "naftalan", "naxcivan", "neftcala", "oguz", "ordubad",
    "qax", "qazax", "qebele", "quba", "qusar", "saatli", "sabirabad", "sederek", "salyan", "samux",
    "serur", "siyezen", "sumqayit", "seki", "samaxi", "samkir", "sahbuz", "susa", "sirvan", "tovuz",
    "terter", "ucar", "xacmaz", "xankendi", "xizi", "xocali", "xocavend", "xirdalan", "yardimli", "yevlax",
    "zaqatala", "zengilan", "zerdab", "ermenistan", "irevan", "ukrayna", "gurcustan", "almaniya", "rusiya",
    "агджабеди", "агдам", "агдаш", "агстаф", "агсу", "астар", "бабек", "балакен", "барда", "бейлаган",
    "билясувар", "джебраил", "джалилабад", "джульф", "дашкесан", "физули", "гедабек", "гяндж", "горанбой",
    "гейчай", "гейгел", "гаджигабул", "имишли", "исмаиллы", "кельбаджар", "кюрдамир", "лачин", "ленкоран",
    "лянкяран", "лерик", "масаллы", "мингечевир", "нафталан", "нахчыван", "нефтчал", "огуз", "ордубад",
    "гах", "газах", "габал", "губ[аеыу]", "губадлы", "гусар", "саатл", "сабирабад", "садарак", "сальян",
    "самух", "шарур", "сиязан", "сумгайыт", "шеки", "шамах", "шамкир", "шахбуз", "шуш[аеиу]", "ширван",
    "товуз", "тертер", "уджар", "хачмаз", "ханкенди", "хызы", "ходжал", "ходжавенд", "хырдалан", "ярдымл",
    "евлах", "загатал", "зангилан", "зардаб", "ереван", "армени", "украин", "грузи", "герман", "фрг",
    "росси", "тернопол", "газ[аеуы]\\s+(?:за|несмотря)",
)) + ")")


def mentions_baku(text: str) -> bool:
    return bool(_BAKU.search(fold(text)))


def mentions_region(text: str) -> bool:
    """В тексте назван район или город Азербайджана вне Баку либо другая страна."""
    return bool(_REGIONS.search(fold(text)))
