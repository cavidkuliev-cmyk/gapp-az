"""Хранилище на SQLite: источники, статьи, сюжеты."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    site TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS feeds (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    url TEXT NOT NULL UNIQUE,
    etag TEXT,
    last_modified TEXT,
    last_checked TEXT,
    last_status TEXT,
    fail_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY,                 -- идентификатор ролика на YouTube
    title TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT '',
    channel_id TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL,
    views INTEGER NOT NULL DEFAULT 0,
    likes INTEGER NOT NULL DEFAULT 0,
    duration INTEGER NOT NULL DEFAULT 0, -- секунды, 0 для прямых эфиров
    hidden INTEGER NOT NULL DEFAULT 0,
    seen_at TEXT NOT NULL                -- когда ролик последний раз был в списке популярных
);
CREATE INDEX IF NOT EXISTS videos_published ON videos(published_at DESC);
CREATE TABLE IF NOT EXISTS video_channels (
    id TEXT PRIMARY KEY,                 -- идентификатор канала на YouTube (UC...)
    title TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL,                -- seed: из video_channels.yaml, auto: найден в списке популярных
    seed_name TEXT,                      -- имя из video_channels.yaml, по которому найден канал
    enabled INTEGER NOT NULL DEFAULT 1,
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS telegram_posted (
    story_id INTEGER PRIMARY KEY,
    posted_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS facebook_posted (
    story_id INTEGER PRIMARY KEY,
    posted_at TEXT NOT NULL,
    post_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS instagram_posted (
    story_id INTEGER PRIMARY KEY,
    posted_at TEXT NOT NULL,
    post_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS digests (
    day TEXT NOT NULL,                   -- дата по Баку, ГГГГ-ММ-ДД
    lang TEXT NOT NULL,
    items TEXT NOT NULL,                 -- JSON: сюжеты дня с пересказами
    ai INTEGER NOT NULL DEFAULT 0,       -- пересказы написаны моделью
    created_at TEXT NOT NULL,
    telegram_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (day, lang)
);
CREATE TABLE IF NOT EXISTS views (
    day TEXT NOT NULL,
    kind TEXT NOT NULL,                  -- site: все страницы, story: одна история (key = id)
    key INTEGER NOT NULL DEFAULT 0,
    views INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, kind, key)
);
CREATE TABLE IF NOT EXISTS stories (
    id INTEGER PRIMARY KEY,
    slug TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    image TEXT NOT NULL DEFAULT '',
    rubric TEXT NOT NULL DEFAULT 'raznoe',
    first_at TEXT NOT NULL,
    last_at TEXT NOT NULL,
    source_count INTEGER NOT NULL DEFAULT 1,
    article_count INTEGER NOT NULL DEFAULT 1,
    main_source TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS stories_last_at ON stories(last_at DESC);
CREATE INDEX IF NOT EXISTS stories_rubric ON stories(rubric, last_at DESC);
CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    story_id INTEGER NOT NULL REFERENCES stories(id),
    url TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    title_hash TEXT NOT NULL,
    tokens TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    image TEXT NOT NULL DEFAULT '',
    rubric TEXT NOT NULL DEFAULT 'raznoe',
    published_at TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS articles_source_title ON articles(source_id, title_hash);
CREATE INDEX IF NOT EXISTS articles_story ON articles(story_id);
CREATE INDEX IF NOT EXISTS articles_published ON articles(published_at DESC);
CREATE TABLE IF NOT EXISTS outages (     -- плановые отключения света, воды и газа в Баку (gapp/outages.py)
    id INTEGER PRIMARY KEY,
    service TEXT NOT NULL,               -- isiq, su, qaz
    kind TEXT NOT NULL DEFAULT 'plan',   -- plan или qeza (авария)
    day TEXT NOT NULL,                   -- ГГГГ-ММ-ДД по Баку
    day_end TEXT NOT NULL,               -- последний день, если работы на несколько дней
    time_from TEXT NOT NULL DEFAULT '',  -- ЧЧ:ММ, пусто если не указано
    time_to TEXT NOT NULL DEFAULT '',
    district TEXT NOT NULL DEFAULT '',   -- slug района из places.yaml, пусто если не назван
    settlement TEXT NOT NULL DEFAULT '', -- slug посёлка
    streets TEXT NOT NULL DEFAULT '[]',  -- JSON: улицы как в объявлении
    houses TEXT NOT NULL DEFAULT '',
    reason_az TEXT NOT NULL DEFAULT '',
    reason_ru TEXT NOT NULL DEFAULT '',
    agency TEXT NOT NULL DEFAULT '',
    disputed INTEGER NOT NULL DEFAULT 0, -- даты или часы в источниках расходятся
    note TEXT NOT NULL DEFAULT '',       -- кусок текста объявления об этом участке
    slug TEXT NOT NULL,
    hidden INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (service, slug)
);
CREATE INDEX IF NOT EXISTS outages_day ON outages(day, day_end);
CREATE TABLE IF NOT EXISTS streets (     -- улицы Баку из OpenStreetMap (gapp/streets.py)
    id INTEGER PRIMARY KEY,
    district TEXT NOT NULL,              -- slug района из places.yaml
    name_az TEXT NOT NULL DEFAULT '',
    name_ru TEXT NOT NULL DEFAULT '',
    variants TEXT NOT NULL DEFAULT '[]', -- JSON: все написания из OSM (name, name:az, name:ru, old_name...)
    words TEXT NOT NULL DEFAULT '',      -- значимые слова всех написаний, свёрнутые, через пробел
    kind TEXT NOT NULL DEFAULT 'kuce',
    osm_ids TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS streets_district ON streets(district);
CREATE TABLE IF NOT EXISTS outage_sources (
    outage_id INTEGER NOT NULL REFERENCES outages(id) ON DELETE CASCADE,
    article_id INTEGER NOT NULL,
    url TEXT NOT NULL,
    source TEXT NOT NULL,
    lang TEXT NOT NULL,
    published_at TEXT NOT NULL,
    PRIMARY KEY (outage_id, article_id)
);
CREATE TABLE IF NOT EXISTS outage_checked (  -- заметки, уже разобранные на отключения
    article_id INTEGER PRIMARY KEY,
    result TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    ai INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS en_news (    -- короткие новости на английском (gapp/english.py, раздел /en)
    id INTEGER PRIMARY KEY,
    story_id INTEGER NOT NULL UNIQUE,    -- сюжет, по которому написана новость
    status TEXT NOT NULL,                -- ok, dup (то же событие уже есть), skip (не новость), failed
    slug TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    section TEXT NOT NULL DEFAULT '',    -- раздел от модели (Politics, Economy...), пусто у старых
    created_at TEXT NOT NULL,
    hidden INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS en_news_created ON en_news(created_at DESC);
CREATE TABLE IF NOT EXISTS blog_posts (  -- блоги /blog/... (gapp/blog.py): пересказы и переводы пресс-релизов
    id INTEGER PRIMARY KEY,
    blog TEXT NOT NULL,                  -- адрес блога: avto, kiber
    kind TEXT NOT NULL,                  -- retell (пересказ) или press (перевод пресс-релиза)
    source TEXT NOT NULL,                -- издание или компания из blogs.yaml
    url TEXT NOT NULL UNIQUE,            -- оригинал на английском
    orig_title TEXT NOT NULL DEFAULT '',
    orig_text TEXT NOT NULL DEFAULT '',  -- текст из ленты (для модели, на сайте не показывается)
    image TEXT NOT NULL DEFAULT '',      -- главное фото оригинала, по ссылке
    published_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT '',     -- '' ждёт, ok, dup (уже было), skip (не по теме), failed, old (не успели)
    title_ru TEXT NOT NULL DEFAULT '', text_ru TEXT NOT NULL DEFAULT '', slug_ru TEXT NOT NULL DEFAULT '',
    title_az TEXT NOT NULL DEFAULT '', text_az TEXT NOT NULL DEFAULT '', slug_az TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,            -- когда нашли в ленте
    done_at TEXT NOT NULL DEFAULT '',    -- когда обработали (запрос к модели)
    hidden INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS blog_posts_list ON blog_posts(blog, status, done_at DESC);
CREATE TABLE IF NOT EXISTS indexnow_sent (  -- сюжеты, о которых уже сообщили Bing и Яндексу (gapp/indexnow.py)
    story_id INTEGER PRIMARY KEY,
    sent_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS seen_urls (
    url TEXT PRIMARY KEY,
    seen_at TEXT NOT NULL
);
"""


_ready: set[str] = set()   # базы, в которых схема уже проверена этим процессом


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path or config.DB_PATH)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    # Таблицы и новые столбцы проверяем один раз на процесс, а не при каждом открытии страницы.
    key = str(path.resolve()) if str(path) != ":memory:" else None
    if key is None or key not in _ready:
        conn.executescript(SCHEMA)
        _migrate(conn)
        if key:
            _ready.add(key)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Добавляет столбцы, появившиеся после первого запуска."""
    for table, name, ddl in (
        ("feeds", "kind", "TEXT NOT NULL DEFAULT 'rss'"),    # rss, sitemap или html
        ("feeds", "pattern", "TEXT NOT NULL DEFAULT ''"),    # шаблон адреса статьи для html
        ("sources", "lang", "TEXT NOT NULL DEFAULT 'ru'"),   # язык источника: ru или az
        ("sources", "title", "TEXT NOT NULL DEFAULT ''"),    # имя для показа, если отличается от name
        ("stories", "lang", "TEXT NOT NULL DEFAULT 'ru'"),
        # Полный текст статьи: хранится для анализа, на сайте не показывается.
        ("articles", "body", "TEXT NOT NULL DEFAULT ''"),
        # '' ещё не пробовали, feed из ленты, page со страницы, blocked сайт не пускает, failed не вышло
        ("articles", "body_status", "TEXT NOT NULL DEFAULT ''"),
        # Фото и видео статьи: JSON-список {"type": "image"|"video", "url": ...}. Только адреса.
        ("articles", "media", "TEXT NOT NULL DEFAULT '[]'"),
        # Сколько раз страница статьи не открылась (тайм-аут, 429, 5xx): после 3 попыток сдаёмся.
        ("articles", "body_tries", "INTEGER NOT NULL DEFAULT 0"),
        # Показывать ли полный текст статей источника на сайте (sources.yaml: full_text)
        ("sources", "show_text", "INTEGER NOT NULL DEFAULT 1"),
        # Ручные настройки из админки: NULL значит «как в sources.yaml».
        ("sources", "admin_active", "INTEGER"),
        ("sources", "admin_show_text", "INTEGER"),
        # Откуда ролик: из списка популярных в регионе и/или со свежих загрузок азербайджанских каналов.
        ("videos", "popular", "INTEGER NOT NULL DEFAULT 1"),
        ("videos", "from_channel", "INTEGER NOT NULL DEFAULT 0"),
        ("videos", "is_az", "INTEGER NOT NULL DEFAULT 0"),   # название или язык ролика азербайджанские
        # Сюжет скрыт с сайта вручную (админка).
        ("stories", "hidden", "INTEGER NOT NULL DEFAULT 0"),
        # Свой пересказ сюжета (gapp/recap.py): текст, когда написан или была попытка, от скольких изданий.
        ("stories", "recap", "TEXT NOT NULL DEFAULT ''"),
        ("stories", "recap_at", "TEXT NOT NULL DEFAULT ''"),
        ("stories", "recap_sources", "INTEGER NOT NULL DEFAULT 0"),
        # Версия пересказа (recap.VERSION): по ней короткие старые пересказы крупных сюжетов переписываются.
        ("stories", "recap_v", "INTEGER NOT NULL DEFAULT 0"),
        # Свой заголовок сюжета, написанный вместе с пересказом: для title и H1 страницы сюжета.
        ("stories", "recap_title", "TEXT NOT NULL DEFAULT ''"),
        # Улицы отключения, сопоставленные со справочником streets: [{"raw", "az", "ru", "slug"} или {"raw"}].
        ("outages", "streets_matched", "TEXT NOT NULL DEFAULT '[]'"),
        # Раздел английской новости (gapp/english.py).
        ("en_news", "section", "TEXT NOT NULL DEFAULT ''"),
        # Фото и видео оригинала материала блога (только адреса) и были ли они уже собраны.
        ("blog_posts", "media", "TEXT NOT NULL DEFAULT '[]'"),
        ("blog_posts", "media_done", "INTEGER NOT NULL DEFAULT 0"),
        # Язык оригинала материала блога (en, ru...), из blogs.yaml.
        ("blog_posts", "lang", "TEXT NOT NULL DEFAULT 'en'"),
    ):
        have = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if name not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
    conn.execute("CREATE INDEX IF NOT EXISTS stories_lang ON stories(lang, last_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS articles_body_todo ON articles(published_at DESC) "
                 "WHERE body_status = ''")
    conn.commit()


def indexable_sql() -> str:
    """Условие «сюжет открыт для поиска» для запросов к stories (параметр: config.INDEX_MIN_SOURCES)."""
    return "source_count >= ? AND hidden = 0" + (" AND recap != ''" if config.INDEX_NEED_RECAP else "")


@contextmanager
def session(path: Path | str | None = None):
    conn = connect(path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
