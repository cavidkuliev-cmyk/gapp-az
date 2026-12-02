"""Заново забрать полный текст свежих статей после улучшения чистки.

`python -m gapp.refetch_bodies [часов]` (по умолчанию 48) ставит статьи со страниц
изданий в очередь, и сборщик постепенно перечитывает их в обычном темпе, с теми же
ограничениями на число запросов и с проверкой robots.txt. Если страница больше
не открывается, сохранённый текст остаётся.
"""
import sys

from . import config, db


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    hours = int(argv[0]) if argv else config.BODY_MAX_AGE_HOURS
    hours = min(hours, config.BODY_MAX_AGE_HOURS)  # старше сборщик всё равно не берёт
    with db.session() as conn:
        cur = conn.execute(
            "UPDATE articles SET body_status = '' WHERE body_status = 'page' "
            "AND published_at >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
            (f"-{hours} hours",),
        )
        conn.commit()
    print(f"В очереди на повторную загрузку текста: {cur.rowcount} статей за {hours} ч.")


if __name__ == "__main__":
    main()
