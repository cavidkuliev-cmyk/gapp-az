"""Заново забрать полный текст свежих статей.

`python -m gapp.refetch_bodies [часов]` (по умолчанию 48) ставит статьи со страниц
изданий в очередь после улучшения чистки текста, вместе со статьями, у которых текст
раньше не вышел.

`python -m gapp.refetch_bodies --blocked oxu.az [часов]` ставит в очередь статьи
сайта, который раньше отказывал боту (403), например после того, как издание
добавило наш сервер в белый список.

Сборщик потом перечитывает их в обычном темпе, с теми же ограничениями на число
запросов и с проверкой robots.txt. Если страница больше не открывается,
сохранённый текст остаётся.
"""
import sys

from . import config, db


def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    host = ""
    if argv and argv[0] == "--blocked":
        if len(argv) < 2:
            sys.exit("Укажите сайт: python -m gapp.refetch_bodies --blocked oxu.az")
        host = argv[1].lower().removeprefix("https://").removeprefix("http://").strip("/")
        argv = argv[2:]
    hours = int(argv[0]) if argv else config.BODY_MAX_AGE_HOURS
    hours = min(hours, config.BODY_MAX_AGE_HOURS)  # старше сборщик всё равно не берёт
    since = f"-{hours} hours"
    with db.session() as conn:
        if host:
            # Адрес статьи начинается с https://host/ или https://поддомен.host/.
            cur = conn.execute(
                "UPDATE articles SET body_status = '', body_tries = 0 WHERE body_status IN ('blocked', 'failed') "
                "AND published_at >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?) "
                "AND (url LIKE ? OR url LIKE ? OR url LIKE ? OR url LIKE ?)",
                (since, f"https://{host}/%", f"http://{host}/%", f"https://%.{host}/%", f"http://%.{host}/%"),
            )
        else:
            cur = conn.execute(
                "UPDATE articles SET body_status = '', body_tries = 0 WHERE body_status IN ('page', 'failed') "
                "AND published_at >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
                (since,),
            )
        conn.commit()
    what = f"с сайта {host} " if host else ""
    print(f"В очереди на повторную загрузку текста: {cur.rowcount} статей {what}за {hours} ч.")


if __name__ == "__main__":
    main()
