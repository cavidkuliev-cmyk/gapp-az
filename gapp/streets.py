"""Справочник улиц Баку из OpenStreetMap и сопоставление улиц из объявлений об отключениях.

Загрузка (один раз, потом по желанию раз в несколько месяцев), на сервере:
  python -m gapp.streets --fetch     скачать улицы районов через Overpass API (несколько минут); уже загруженные
                                     районы пропускаются, поэтому после сбоя команду можно просто повторить;
                                     кроме того, сборщик сам догружает недостающие районы раз в 20 минут
  python -m gapp.streets --fetch --all   скачать заново все районы
  python -m gapp.streets             сколько улиц в справочнике и сколько улиц из объявлений узнано
  python -m gapp.streets --rematch   заново сопоставить улицы всех записей outages

Сопоставление идёт по значимым словам названия: «M.Rahim küçəsi» находит «Mehdi Rahim küçəsi»
(инициалы пропускаются, слова сравниваются по началу, чтобы «Мехтиева» нашла «Мехтиев»).
Улица засчитывается, только если в районе нашлась ровно одна подходящая; иначе на сайте
показывается текст как в объявлении. Данные OpenStreetMap: © участники OpenStreetMap, лицензия ODbL.
"""
import json
import logging
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import httpx

from . import config, places
from .places import fold
from .textutil import slugify

log = logging.getLogger("gapp.streets")

OVERPASS = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
            "https://overpass.private.coffee/api/interpreter")
BBOX = "40.20,49.55,40.70,50.45"            # Баку с посёлками и островом Пираллахы
TAGS = ("name", "name:az", "name:ru", "name:en", "alt_name", "alt_name:az", "alt_name:ru", "old_name",
        "old_name:az", "old_name:ru", "short_name")

# Слова-типы, которые не участвуют в сравнении (az и ru, в свёрнутом виде).
_TYPE_WORDS = re.compile(
    r"^(kuce\w*|kuc|prospekt\w*|pr|dongesi?\w*|dalan\w*|sosse\w*|massiv\w*|bulvar\w*|meydan\w*|yolu?\w*|"
    r"kecid\w*|tupik\w*|qesebe\w*|yasayis|kompleks\w*|mehelle\w*|"
    r"улиц\w*|ул|проспект\w*|пр|переул\w*|пер|шоссе|бульвар\w*|площад\w*|тупик\w*|проезд\w*|дорог\w*|"
    r"street|avenue|lane|road)$")
_KIND = re.compile(r"(prospekt|проспект|avenue|sosse|шоссе|bulvar|бульвар|meydan|площад|dongesi|переул|dalan|тупик)")


def words(name: str) -> list[str]:
    """Значимые слова названия: без инициалов, типов улиц и коротких слов."""
    out = []
    for w in re.findall(r"\w+", fold(name)):
        if len(w) >= 3 and not w.isdigit() and not _TYPE_WORDS.match(w):
            out.append(w)
        elif w.isdigit():
            out.append(w)
    return out


def _kind(name: str) -> str:
    m = _KIND.search(fold(name))
    if not m:
        return "kuce"
    k = m.group(1)
    return {"проспект": "prospekt", "avenue": "prospekt", "шоссе": "sosse", "бульвар": "bulvar",
            "площад": "meydan", "переул": "dongesi", "тупик": "dalan"}.get(k, k)


def _same_word(a: str, b: str) -> bool:
    if a.isdigit() or b.isdigit():
        return a == b
    n = min(5, len(a), len(b))
    return a[:n] == b[:n] and abs(len(a) - len(b)) <= 4


# --- Загрузка из OpenStreetMap -----------------------------------------------------------------------

PAUSES = (20, 60, 120)                       # секунды между повторами, если Overpass занят


def _overpass(client: httpx.Client, query: str, pauses: tuple = PAUSES) -> dict:
    """Ответ Overpass. Занятый сервер отвечает 429/502/504 или страницей с ошибкой вместо JSON: ждём и повторяем,
    по очереди обращаясь к разным серверам."""
    last = None
    for attempt in range(len(pauses) + 1):
        url = OVERPASS[attempt % len(OVERPASS)]
        try:
            resp = client.post(url, data={"data": query})
            if resp.status_code == 200:
                data = resp.json()
                if "elements" in data and not data.get("remark", "").lower().startswith(("runtime error", "error")):
                    return data
                last = "ошибка в ответе: " + data.get("remark", "")[:120]
            else:
                last = f"HTTP {resp.status_code}"
        except (httpx.HTTPError, ValueError) as exc:
            last = type(exc).__name__
        if attempt < len(pauses):
            log.warning("Overpass: %s, повтор через %s с", last, pauses[attempt])
            time.sleep(pauses[attempt])
    raise RuntimeError(f"Overpass не ответил: {last}")


def find_district_relations(client, pauses: tuple = PAUSES) -> tuple[dict[str, int], list[str]]:
    """Отношения OSM для 12 районов: {slug: id}. Второе значение — все найденные границы (для проверки)."""
    data = _overpass(client, f'[out:json][timeout:120];rel["boundary"="administrative"]({BBOX});out tags;', pauses)
    found, seen = {}, []
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        label = " / ".join(tags[k] for k in ("name", "name:az", "name:ru") if tags.get(k))
        seen.append(f"{el['id']} level {tags.get('admin_level', '?')}: {label}")
        text = fold(label)
        if not re.search(r"rayon|район|district", text) and tags.get("admin_level") not in ("6", "7"):
            continue
        for slug, place in places.districts().items():
            if fold(place.az) in text and slug not in found:
                found[slug] = el["id"]
    return found, seen


REL_KEY = "streets_relations"               # найденные id границ районов, чтобы не искать их каждый раз


def _relations(conn, client, pauses: tuple = PAUSES, fresh: bool = False) -> dict[str, int]:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (REL_KEY,)).fetchone()
    if row and not fresh:
        return json.loads(row[0])
    rels, seen = find_district_relations(client, pauses)
    missing = [s for s in places.districts() if s not in rels]
    if missing:
        log.warning("не нашлись границы районов: %s", ", ".join(missing))
        log.info("границы в OSM в этом прямоугольнике:\n  %s", "\n  ".join(seen[:80]))
    if rels:
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (REL_KEY, json.dumps(rels)))
        conn.commit()
    return rels


def _load_district(conn, client, slug: str, rel_id: int, pauses: tuple = PAUSES) -> int:
    """Скачивает улицы одного района и записывает их. Возвращает число улиц; RuntimeError, если Overpass не ответил."""
    query = (f"[out:json][timeout:180];area(id:{3600000000 + rel_id})->.a;"
             f'way(area.a)["highway"]["name"];out tags;')
    data = _overpass(client, query, pauses)
    rows: dict[str, dict] = {}
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        variants = [tags[k].strip() for k in TAGS if tags.get(k)]
        if not variants:
            continue
        name_az = tags.get("name:az") or next((v for v in variants if not re.search("[а-яё]", v.lower())), "")
        name_ru = tags.get("name:ru") or next((v for v in variants if re.search("[а-яё]", v.lower())), "")
        key = fold(name_az or name_ru)
        row = rows.setdefault(key, {"az": name_az, "ru": name_ru, "variants": [], "osm": []})
        row["variants"] += [v for v in variants if v not in row["variants"]]
        row["osm"].append(el["id"])
        row["ru"] = row["ru"] or name_ru
    conn.execute("DELETE FROM streets WHERE district = ?", (slug,))
    for row in rows.values():
        ws = sorted({w for v in row["variants"] for w in words(v)})
        conn.execute(
            "INSERT INTO streets(district, name_az, name_ru, variants, words, kind, osm_ids, updated_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (slug, row["az"], row["ru"], json.dumps(row["variants"], ensure_ascii=False), " ".join(ws),
             _kind(" ".join(row["variants"])), ",".join(map(str, row["osm"][:20])),
             datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
    conn.commit()
    return len(rows)


def _loaded(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT DISTINCT district FROM streets")}


def fetch(conn, client=None, refresh: bool = False) -> dict:
    """Загружает улицы районов. Уже загруженные районы пропускаются (если refresh=False),
    поэтому прерванную загрузку можно просто запустить ещё раз. Сбой одного района не останавливает остальные."""
    own = client is None
    client = client or httpx.Client(headers={"User-Agent": config.USER_AGENT}, timeout=240)
    stats = {}
    try:
        rels = _relations(conn, client, fresh=refresh)
        done = _loaded(conn)
        for slug, rel_id in rels.items():
            if slug in done and not refresh:
                print(f"{places.districts()[slug].az}: уже загружен, пропускаю")
                continue
            try:
                stats[slug] = _load_district(conn, client, slug, rel_id)
            except RuntimeError as exc:
                print(f"{places.districts()[slug].az}: не загружен ({exc}). Сборщик догрузит его сам.")
                stats["_failed"] = stats.get("_failed", 0) + 1
                continue
            print(f"{places.districts()[slug].az}: {stats[slug]} улиц")
            time.sleep(10)                  # Overpass просит не частить
    finally:
        if own:
            client.close()
    return stats


# --- Догрузка в фоне (из сборщика) -------------------------------------------------------------------

RETRY_KEY = "streets_next_try"
RETRY_EVERY = timedelta(minutes=20)
BACKGROUND_PAUSES = (5, 5)                  # по разу на каждый из трёх серверов, без долгих ожиданий


def background(conn, now: datetime, client=None) -> dict:
    """Раз в 20 минут пробует скачать улицы одного ещё не загруженного района. Так справочник
    собирается сам, даже если Overpass днём перегружен и ручной --fetch обрывается."""
    if not conn.execute("SELECT 1 FROM outages LIMIT 1").fetchone():
        return {}                           # пока нет ни одного объявления, справочник не нужен
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (RETRY_KEY,)).fetchone()
    if row and row[0] > now.isoformat():
        return {}
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (RETRY_KEY, (now + RETRY_EVERY).isoformat()))
    conn.commit()
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (REL_KEY,)).fetchone()
    if row and set(json.loads(row[0])) <= _loaded(conn):
        return {}                           # все найденные районы уже загружены
    own = client is None
    client = client or httpx.Client(headers={"User-Agent": config.USER_AGENT}, timeout=200)
    try:
        rels = _relations(conn, client, BACKGROUND_PAUSES)
        todo = [(s, r) for s, r in rels.items() if s not in _loaded(conn)]
        if not todo:
            return {}
        slug, rel_id = todo[0]
        n = _load_district(conn, client, slug, rel_id, BACKGROUND_PAUSES)
        rematch(conn)
        log.info("улицы: %s загружен, %s улиц", slug, n)
        return {"streets_loaded": n}
    except RuntimeError as exc:
        log.warning("улицы: Overpass не ответил (%s), попробую через 20 минут", exc)
        return {}
    finally:
        if own:
            client.close()


# --- Сопоставление ------------------------------------------------------------------------------------

def match(conn, district: str, raw: str) -> dict | None:
    """Улица справочника для названия из объявления, или None, если подходящих нет или их несколько."""
    want = words(raw)
    if not want:
        return None
    sql = "SELECT * FROM streets" + (" WHERE district = ?" if district else "")
    hits = []
    for row in conn.execute(sql, (district,) if district else ()):
        have = row["words"].split()
        if all(any(_same_word(w, h) for h in have) for w in want):
            hits.append(row)
    if len(hits) > 1:
        kind = _kind(raw)
        hits = [h for h in hits if h["kind"] == kind] or hits
    if len(hits) > 1:
        # Точное совпадение по всем словам сильнее частичного: «Nizami» против «Nizami Gəncəvi».
        exact = [h for h in hits if len(h["words"].split()) == len(want)]
        hits = exact if len(exact) == 1 else hits
    names = {(h["name_az"] or h["name_ru"]) for h in hits}
    if len(names) != 1:
        return None
    h = hits[0]
    return {"raw": raw, "az": h["name_az"] or h["name_ru"], "ru": h["name_ru"] or h["name_az"],
            "district": h["district"], "slug": slugify(fold(h["name_az"] or h["name_ru"]), 60)}


def resolve(conn, district: str, streets: list[str]) -> tuple[str, list[dict]]:
    """Сопоставляет улицы участка. Если район не назван, а все узнанные улицы из одного района, он подставляется."""
    if not conn.execute("SELECT 1 FROM streets LIMIT 1").fetchone():
        return district, [{"raw": s} for s in streets]
    out = []
    for raw in streets:
        out.append(match(conn, district, raw) or {"raw": raw})
    if not district:
        found = {m["district"] for m in out if "district" in m}
        if len(found) == 1:
            district = found.pop()
    for m in out:
        m.pop("district", None)
    return district, out


def rematch(conn) -> int:
    n = 0
    for row in conn.execute("SELECT id, district, streets FROM outages").fetchall():
        _, matched = resolve(conn, row["district"], json.loads(row["streets"]))
        conn.execute("UPDATE outages SET streets_matched = ? WHERE id = ?",
                     (json.dumps(matched, ensure_ascii=False), row["id"]))
        n += 1
    conn.commit()
    return n


def main() -> None:
    from . import db
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    conn = db.connect()
    if "--fetch" in sys.argv[1:]:
        stats = fetch(conn, refresh="--all" in sys.argv[1:])
        failed = stats.pop("_failed", 0)
        print(f"Загружено сейчас: {sum(stats.values())} улиц в {len(stats)} районах."
              + (f" Не загрузились районы: {failed}, сборщик будет догружать их сам раз в 20 минут." if failed else ""))
        print(f"Сопоставлено записей: {rematch(conn)}")
        return
    if "--rematch" in sys.argv[1:]:
        print(f"Сопоставлено записей: {rematch(conn)}")
    for row in conn.execute("SELECT district, COUNT(*) AS n FROM streets GROUP BY district ORDER BY district"):
        print(f"{row['district']}: {row['n']} улиц")
    total = known = 0
    unknown = []
    for row in conn.execute("SELECT streets_matched FROM outages"):
        for m in json.loads(row["streets_matched"] or "[]"):
            total += 1
            known += "az" in m
            if "az" not in m:
                unknown.append(m["raw"])
    print(f"Улиц в объявлениях: {total}, узнано по справочнику: {known}.")
    if unknown:
        print("Не узнаны (первые 30): " + "; ".join(unknown[:30]))


if __name__ == "__main__":
    main()
