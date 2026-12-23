"""Проверка, пускает ли сайт нашего бота: `python -m gapp.check_access Oxu.az`.

Можно указать имя источника из sources.yaml или адрес статьи. Скрипт честно
представляется как GappBot (тот же User-Agent, что у сборщика), запрашивает
robots.txt, ленты источника и одну свежую статью и печатает ответ сайта.
Вывод можно целиком переслать изданию, если оно разбирается с блокировкой.
"""
import sys
from urllib.parse import urlsplit

import feedparser
import httpx
import yaml

from . import config, netclient, scrape

# Заголовки ответа, по которым видно, кто отказал: сам сайт или защита перед ним.
SHOW_HEADERS = ("server", "cf-ray", "cf-mitigated", "cf-cache-status", "x-cache", "retry-after")


def _source(name: str) -> dict | None:
    with open(config.SOURCES_PATH, encoding="utf-8") as fh:
        sources = (yaml.safe_load(fh) or {}).get("sources", [])
    for src in sources:
        if name.lower() in (src["name"].lower(), (src.get("title") or "").lower()):
            return src
    return None


def _show(client, url: str) -> httpx.Response | None:
    try:
        resp = client.get(url)
    except httpx.HTTPError as exc:
        print(f"  ОШИБКА {type(exc).__name__}  {url}")
        return None
    extra = ", ".join(f"{h}: {resp.headers[h]}" for h in SHOW_HEADERS if h in resp.headers)
    print(f"  {resp.status_code}  {url}" + (f"  ({extra})" if extra else ""))
    return resp


def _first_article(kind: str, body: bytes) -> str:
    if kind == "rss":
        entries = feedparser.parse(body).entries
        return entries[0].get("link", "") if entries else ""
    if kind == "sitemap":
        items = scrape.parse_sitemap(body)[1]
        return items[0]["url"] if items else ""
    return ""


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        sys.exit("Пример: python -m gapp.check_access Oxu.az")
    target = " ".join(argv)
    print(f"User-Agent: {config.USER_AGENT}")
    for host, proxy in config.FETCH_PROXIES.items():
        print(f"Через другой сервер: {host} → {proxy.split('@')[-1]}")
    with netclient.make_client() as client:
        articles = []
        if target.startswith(("http://", "https://")):
            articles.append(target)
        else:
            src = _source(target)
            if src is None:
                sys.exit(f"Источник {target!r} не найден в sources.yaml")
            print("Ленты:")
            for feed in src.get("feeds", []):
                feed = {"url": feed} if isinstance(feed, str) else feed
                resp = _show(client, feed["url"])
                if resp is not None and resp.status_code == 200 and not articles:
                    url = _first_article(feed.get("type", "rss"), resp.content)
                    if url:
                        articles.append(url)
        robots = scrape.Robots(client, config.USER_AGENT)
        for url in articles:
            parts = urlsplit(url)
            print("robots.txt:")
            _show(client, f"{parts.scheme}://{parts.netloc}/robots.txt")
            allowed = robots.allowed(url)
            print(f"  боту {'разрешено' if allowed else 'ЗАПРЕЩЕНО'} читать {url}")
            print("Статья:")
            resp = _show(client, url)
            if resp is None:
                continue
            if resp.status_code == 200:
                text, media = scrape.article_content(resp.text, url)
                print(f"  текст: {len(text)} знаков, фото и видео: {len(media)}")
                print("ИТОГ: сайт пускает бота, полный текст забирается." if text else
                      "ИТОГ: страница открылась, но текст не найден, нужна доработка разбора.")
            elif resp.status_code in (401, 403, 429, 503):
                challenge = resp.headers.get("cf-mitigated") == "challenge"
                print("ИТОГ: сайт отказывает боту. Нужно, чтобы издание добавило в белый список "
                      "наш User-Agent (GappBot) или IP-адрес сервера."
                      + (" Cloudflare проверяет всю сеть хостинга: можно брать статьи через другой "
                         "сервер (GAPP_FETCH_PROXY)." if challenge else ""))
            else:
                print(f"ИТОГ: неожиданный ответ {resp.status_code}.")
        if not articles:
            print("ИТОГ: не удалось найти ни одной статьи в лентах.")


if __name__ == "__main__":
    main()
