"""Проверка всех источников: у кого статьи выходят без текста, фото или видео.

`python -m gapp.source_audit` печатает таблицу по каждому источнику за двое суток:
сколько статей, у скольких есть полный текст, фото и видео, и почему текста нет
(сайт не пускает бота, не вышло разобрать страницу, ещё в очереди).

`python -m gapp.source_audit --check` дополнительно открывает по одной свежей статье
без текста у каждого проблемного источника и показывает, что вернул сайт и что из
страницы удалось достать. Бот представляется честно (GappBot), robots.txt соблюдается.
Вывод можно целиком прислать Claude.
"""
import json
import sys
import time

import httpx

from . import config, db, scrape

GOOD_SHARE = 0.8  # источник в порядке, если текст есть хотя бы у 80% статей


def _pct(part: int, total: int) -> str:
    return f"{round(100 * part / total)}%" if total else "-"


def stats(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT s.id, COALESCE(NULLIF(s.title, ''), s.name) AS name, s.name AS key, s.lang, "
        "a.body, a.body_status, a.image, a.media, a.url "
        "FROM articles a JOIN sources s ON s.id = a.source_id "
        "WHERE a.published_at >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?) "
        "ORDER BY a.published_at DESC",
        (f"-{config.BODY_MAX_AGE_HOURS} hours",),
    ).fetchall()
    result: dict[int, dict] = {}
    for r in rows:
        s = result.setdefault(r["id"], {
            "name": r["name"], "key": r["key"], "lang": r["lang"], "total": 0, "text": 0, "photo": 0,
            "video": 0, "blocked": 0, "failed": 0, "waiting": 0, "sample": ""})
        try:
            media = json.loads(r["media"] or "[]")
        except ValueError:
            media = []
        s["total"] += 1
        s["text"] += bool(r["body"])
        s["photo"] += bool(r["image"] or any(m.get("type") == "image" for m in media))
        s["video"] += any(m.get("type") == "video" for m in media)
        status = r["body_status"]
        if not r["body"]:
            s["blocked" if status == "blocked" else "waiting" if status == "" else "failed"] += 1
            if status != "" and not s["sample"]:
                s["sample"] = r["url"]  # самая свежая статья без текста
    return sorted(result.values(), key=lambda s: (s["lang"] != "ru", s["text"] / s["total"], s["name"]))


def check(client, robots, url: str) -> str:
    if not robots.allowed(url):
        return "robots.txt запрещает бота"
    try:
        resp = client.get(url)
    except httpx.HTTPError as exc:
        return f"ошибка связи: {type(exc).__name__}"
    if resp.status_code != 200:
        server = resp.headers.get("server", "")
        return f"HTTP {resp.status_code}" + (f" (server: {server})" if server else "")
    text, media = scrape.article_content(resp.text, str(resp.url))
    meta = scrape.article_meta(resp.text)
    photos = sum(m["type"] == "image" for m in media)
    videos = sum(m["type"] == "video" for m in media)
    tags = resp.text.lower().count("<p")
    return (f"HTTP 200, {len(resp.text)} знаков HTML, тегов <p>: {tags}; текст {len(text)} знаков, "
            f"фото {photos}, видео {videos}; анонс в разметке: {'да' if meta['summary'] else 'нет'}, "
            f"фото в разметке: {'да' if meta['image'] else 'нет'}")


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    with db.session() as conn:
        rows = stats(conn)
    print(f"Статьи за {config.BODY_MAX_AGE_HOURS} ч. «запрет» = сайт не пускает бота, "
          "«не вышло» = страницу не удалось разобрать, «очередь» = ещё не брали.")
    print(f"{'источник':<20} {'яз':<3} {'статей':>6} {'текст':>6} {'фото':>5} {'видео':>5} "
          f"{'запрет':>6} {'не вышло':>8} {'очередь':>7}")
    for s in rows:
        mark = "" if s["text"] >= GOOD_SHARE * s["total"] else "  <-- проблема"
        print(f"{s['name'][:20]:<20} {s['lang']:<3} {s['total']:>6} {_pct(s['text'], s['total']):>6} "
              f"{_pct(s['photo'], s['total']):>5} {_pct(s['video'], s['total']):>5} {s['blocked']:>6} "
              f"{s['failed']:>8} {s['waiting']:>7}{mark}")
    if "--check" not in argv:
        print("\nПодробнее по проблемным: python -m gapp.source_audit --check")
        return
    print(f"\nПроверка одной статьи без текста у каждого проблемного источника (User-Agent: {config.USER_AGENT}):")
    with httpx.Client(headers={"User-Agent": config.USER_AGENT}, timeout=20, follow_redirects=True) as client:
        robots = scrape.Robots(client, config.USER_AGENT)
        for s in rows:
            if s["text"] >= GOOD_SHARE * s["total"] or not s["sample"]:
                continue
            print(f"\n{s['name']} ({s['lang']}): {s['sample']}")
            print("  " + check(client, robots, s["sample"]))
            time.sleep(1)


if __name__ == "__main__":
    main()
