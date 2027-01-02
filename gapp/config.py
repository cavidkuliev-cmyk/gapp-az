import os
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("GAPP_DB", BASE_DIR / "data" / "gapp.db"))
SOURCES_PATH = Path(os.environ.get("GAPP_SOURCES", BASE_DIR / "sources.yaml"))
SITE_URL = os.environ.get("GAPP_SITE_URL", "https://gapp.az").rstrip("/")
USER_AGENT = os.environ.get("GAPP_USER_AGENT", "GappBot/1.0 (+https://gapp.az/bot)")
# Адреса, с которых ходит GappBot: публикуются на gapp.az/bot и gapp.az/bot/ips.txt,
# чтобы сайты и Cloudflare (Verified Bots) могли проверить, что запрос пришёл от нас.
BOT_IPS = [ip.strip() for ip in os.environ.get("GAPP_BOT_IPS", "5.222.15.10").split(",") if ip.strip()]
# Сайты, чьи страницы забираются через другой сервер, потому что их защита проверяет всю
# сеть хостинга (Cloudflare на Oxu.az и сеть Hetzner). Бот и там представляется как GappBot.
# Формат: "oxu.az=http://1.2.3.4:8888", несколько через запятую.
FETCH_PROXIES = {
    host.strip().lower(): proxy.strip()
    for host, _, proxy in (part.partition("=") for part in os.environ.get("GAPP_FETCH_PROXY", "").split(","))
    if host.strip() and proxy.strip()
}
# Пауза между полными обходами лент, секунды.
POLL_INTERVAL = int(os.environ.get("GAPP_POLL_INTERVAL", "180"))
# Окно, в котором новости склеиваются в один сюжет, часы.
STORY_WINDOW_HOURS = int(os.environ.get("GAPP_STORY_WINDOW_HOURS", "48"))
# Порог сходства заголовков (коэффициент Жаккара) для склейки в сюжет.
STORY_SIMILARITY = float(os.environ.get("GAPP_STORY_SIMILARITY", "0.5"))
# Сколько источников нужно сюжету, чтобы страница индексировалась.
INDEX_MIN_SOURCES = int(os.environ.get("GAPP_INDEX_MIN_SOURCES", "2"))
# Сюжет без своего пересказа («Кратко») закрыт от индексации: в нём только тексты изданий.
# Выключить (индексировать все сюжеты от INDEX_MIN_SOURCES изданий): GAPP_INDEX_NEED_RECAP=0.
INDEX_NEED_RECAP = os.environ.get("GAPP_INDEX_NEED_RECAP", "1") in ("1", "true", "yes")

RUBRICS = [
    ("politika", "Политика"),
    ("obshestvo", "Общество"),
    ("proisshestviya", "Происшествия"),
    ("ekonomika", "Экономика"),
    ("kultura", "Культура"),
    ("nauka", "Наука и технологии"),
    ("sport", "Спорт"),
    ("internet", "Интернет"),
    ("avto", "Авто"),
    ("raznoe", "Разное"),
]
RUBRIC_NAMES = dict(RUBRICS)

# Пароль админки (/admin). Пока не задан или короче 12 символов, админка выключена.
ADMIN_PASSWORD = os.environ.get("GAPP_ADMIN_PASSWORD", "")

# Раздел «Видео»: популярные ролики YouTube в стране. Без ключа API сбор выключен.
# Ключ создаётся в Google Cloud (YouTube Data API v3) и вписывается в .env на сервере.
YOUTUBE_API_KEY = os.environ.get("GAPP_YOUTUBE_API_KEY", "")
VIDEO_REGION = os.environ.get("GAPP_VIDEO_REGION", "AZ")
# Telegram-канал: главные истории публикуются сами. Без токена и канала ничего не происходит.
TELEGRAM_TOKEN = os.environ.get("GAPP_TELEGRAM_TOKEN", "")
TELEGRAM_CHANNEL = os.environ.get("GAPP_TELEGRAM_CHANNEL", "")        # например @gappaznews
TELEGRAM_LANG = os.environ.get("GAPP_TELEGRAM_LANG", "ru")
# Публичный канал для кнопки «Подписаться» на главной. По умолчанию берётся GAPP_TELEGRAM_CHANNEL,
# если это @имя, иначе @gappaznews. Чтобы убрать блок, в .env строка GAPP_TELEGRAM_PUBLIC= (пусто).
_tg_public = os.environ.get("GAPP_TELEGRAM_PUBLIC")
if _tg_public is None:
    _tg_public = TELEGRAM_CHANNEL if TELEGRAM_CHANNEL.startswith("@") else "@gappaznews"
TELEGRAM_PUBLIC = _tg_public.strip().lstrip("@")
TELEGRAM_MIN_SOURCES = int(os.environ.get("GAPP_TELEGRAM_MIN_SOURCES", "4"))
TELEGRAM_PER_DAY = int(os.environ.get("GAPP_TELEGRAM_PER_DAY", "15"))
# Страница Facebook (например facebook.com/azenews.az): главные истории публикуются сами через Graph API.
# Без токена страницы и её id ничего не происходит. Токен вписывается только в .env на сервере.
FACEBOOK_TOKEN = os.environ.get("GAPP_FACEBOOK_TOKEN", "")
FACEBOOK_PAGE_ID = os.environ.get("GAPP_FACEBOOK_PAGE_ID", "")
FACEBOOK_LANG = os.environ.get("GAPP_FACEBOOK_LANG", "ru")
FACEBOOK_MIN_SOURCES = int(os.environ.get("GAPP_FACEBOOK_MIN_SOURCES", "4"))
FACEBOOK_PER_DAY = int(os.environ.get("GAPP_FACEBOOK_PER_DAY", "12"))
FACEBOOK_GAP_MINUTES = int(os.environ.get("GAPP_FACEBOOK_GAP_MINUTES", "90"))
# Режим digest (по умолчанию): раз в FACEBOOK_DIGEST_HOURS часа подборка из FACEBOOK_DIGEST_SIZE главных
# историй за это время, заголовок и ссылка. Режим single: по одной истории (FACEBOOK_MIN_SOURCES, GAP_MINUTES).
FACEBOOK_MODE = os.environ.get("GAPP_FACEBOOK_MODE", "digest")
FACEBOOK_DIGEST_HOURS = int(os.environ.get("GAPP_FACEBOOK_DIGEST_HOURS", "2"))
FACEBOOK_DIGEST_SIZE = int(os.environ.get("GAPP_FACEBOOK_DIGEST_SIZE", "5"))
FACEBOOK_DIGEST_MIN_SOURCES = int(os.environ.get("GAPP_FACEBOOK_DIGEST_MIN_SOURCES", "2"))
FACEBOOK_API_VERSION = os.environ.get("GAPP_FACEBOOK_API_VERSION", "v26.0")
# Instagram (профессиональный аккаунт, привязанный к странице Facebook): несколько раз в день карусель
# из карточек с заголовками главных историй. Без GAPP_INSTAGRAM_ID ничего не происходит. Токен по умолчанию
# тот же, что у Facebook (токен страницы с правами instagram_basic и instagram_content_publish).
INSTAGRAM_ID = os.environ.get("GAPP_INSTAGRAM_ID", "").strip()
INSTAGRAM_TOKEN = os.environ.get("GAPP_INSTAGRAM_TOKEN", "") or FACEBOOK_TOKEN
INSTAGRAM_LANG = os.environ.get("GAPP_INSTAGRAM_LANG", "ru")
# Часы выпуска по Баку через запятую. Выпуск идёт в течение двух часов после назначенного времени.
INSTAGRAM_HOURS = sorted({int(h) for h in os.environ.get("GAPP_INSTAGRAM_HOURS", "9,14,20").split(",") if h.strip()})
# both (по умолчанию): карусель в ленте и истории; stories: только истории; feed: только карусель.
INSTAGRAM_MODE = os.environ.get("GAPP_INSTAGRAM_MODE", "both")
INSTAGRAM_SIZE = int(os.environ.get("GAPP_INSTAGRAM_SIZE", "5"))
INSTAGRAM_MIN_SOURCES = int(os.environ.get("GAPP_INSTAGRAM_MIN_SOURCES", "2"))
INSTAGRAM_WINDOW_HOURS = int(os.environ.get("GAPP_INSTAGRAM_WINDOW_HOURS", "8"))
INSTAGRAM_API_VERSION = os.environ.get("GAPP_INSTAGRAM_API_VERSION", FACEBOOK_API_VERSION)
# Картинки карточек лежат рядом с базой (общий том web и collector) и отдаются сайтом по адресу /ig/<имя>.jpg:
# Instagram забирает картинку сам по публичной ссылке.
INSTAGRAM_DIR = Path(os.environ.get("GAPP_INSTAGRAM_DIR", DB_PATH.parent / "ig"))
# Тренд-радар «О чём пишут сейчас»: сравниваем последние часы с предыдущим периодом.
TREND_WINDOW_HOURS = int(os.environ.get("GAPP_TREND_WINDOW_HOURS", "6"))
TREND_BASE_HOURS = int(os.environ.get("GAPP_TREND_BASE_HOURS", "48"))
TREND_MIN_ARTICLES = int(os.environ.get("GAPP_TREND_MIN_ARTICLES", "4"))
TREND_LIMIT = int(os.environ.get("GAPP_TREND_LIMIT", "6"))
# Новые темы уходят в Telegram-канал списком не чаще раза в это число минут. Тема, уже отправленная
# за последние TRENDS_TELEGRAM_REPEAT_HOURS часов, повторно не отправляется.
TRENDS_TELEGRAM = os.environ.get("GAPP_TRENDS_TELEGRAM", "1") not in ("0", "false", "no", "")
TRENDS_TELEGRAM_MINUTES = int(os.environ.get("GAPP_TRENDS_TELEGRAM_MINUTES", "60"))
TRENDS_TELEGRAM_REPEAT_HOURS = int(os.environ.get("GAPP_TRENDS_TELEGRAM_REPEAT_HOURS", "24"))
# Дайджест дня: выходит раз в сутки после этого часа по Баку списком главных сюжетов.
DIGEST_HOUR = int(os.environ.get("GAPP_DIGEST_HOUR", "20"))
DIGEST_SIZE = int(os.environ.get("GAPP_DIGEST_SIZE", "7"))
DIGEST_MODEL = os.environ.get("GAPP_DIGEST_MODEL", "claude-haiku-5-5")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
# Пока дайджест выходит только заголовками и только на сайте. Пересказы ИИ и отправка в Telegram
# включаются отдельно: GAPP_DIGEST_AI=1 (нужен ещё ключ) и GAPP_DIGEST_TELEGRAM=1.
DIGEST_AI = os.environ.get("GAPP_DIGEST_AI", "0") in ("1", "true", "yes")
DIGEST_TELEGRAM = os.environ.get("GAPP_DIGEST_TELEGRAM", "0") in ("1", "true", "yes")

# Свои пересказы сюжетов (gapp/recap.py). Работают, только если в .env есть ANTHROPIC_API_KEY.
RECAP_ON = os.environ.get("GAPP_RECAP", "1") in ("1", "true", "yes")
RECAP_MODEL = os.environ.get("GAPP_RECAP_MODEL", "claude-haiku-5-5")
RECAP_MIN_SOURCES = int(os.environ.get("GAPP_RECAP_MIN_SOURCES", "2"))
# Потолок запросов к Claude за сутки и за один обход: всплеск новостей не раздует счёт.
RECAP_DAILY_LIMIT = int(os.environ.get("GAPP_RECAP_DAILY_LIMIT", "300"))
RECAP_PER_PASS = int(os.environ.get("GAPP_RECAP_PER_PASS", "15"))
# Пересказ переписывается, когда изданий стало вдвое больше, пока их меньше этого числа.
RECAP_REFRESH_UNTIL = int(os.environ.get("GAPP_RECAP_REFRESH_UNTIL", "6"))
# Короткие пересказы прежней версии переписываются у сюжетов от стольких изданий (когда очередь пуста); 0 выключает.
RECAP_UPGRADE_MIN_SOURCES = int(os.environ.get("GAPP_RECAP_UPGRADE_MIN_SOURCES", "4"))
# Свой заголовок сюжета тем же запросом, что и пересказ (идёт в title и H1 страницы сюжета). Выключить: GAPP_RECAP_TITLE=0.
RECAP_TITLE = os.environ.get("GAPP_RECAP_TITLE", "1") in ("1", "true", "yes")
# Насколько старые сюжеты дописывать.
RECAP_BACKFILL_DAYS = int(os.environ.get("GAPP_RECAP_BACKFILL_DAYS", "30"))
# Раздел отключений света, воды и газа (gapp/outages.py). Выключить разбор: GAPP_OUTAGES=0.
OUTAGES_ON = os.environ.get("GAPP_OUTAGES", "1") not in ("0", "false", "no", "")
# Короткие новости на английском (gapp/english.py, раздел /en). Работают, только если в .env есть
# ANTHROPIC_API_KEY. Выключить: GAPP_EN=0.
EN_ON = os.environ.get("GAPP_EN", "1") in ("1", "true", "yes")
EN_MODEL = os.environ.get("GAPP_EN_MODEL", "claude-haiku-5-5")
EN_MIN_SOURCES = int(os.environ.get("GAPP_EN_MIN_SOURCES", "3"))     # в раздел идут сюжеты от стольких изданий
EN_DAILY_LIMIT = int(os.environ.get("GAPP_EN_DAILY_LIMIT", "40"))    # запросов к модели за сутки
EN_HOURLY_LIMIT = int(os.environ.get("GAPP_EN_HOURLY_LIMIT", "2"))   # за час: суточный предел на весь день
EN_PER_PASS = int(os.environ.get("GAPP_EN_PER_PASS", "4"))           # за один обход сборщика
EN_WINDOW_HOURS = int(os.environ.get("GAPP_EN_WINDOW_HOURS", "24"))  # сюжеты не старше этого

# Блоги /blog/... (gapp/blog.py): пересказы зарубежных авто- и киберизданий и переводы пресс-релизов на русский
# и азербайджанский. Источники в blogs.yaml. Работают, только если задан ANTHROPIC_API_KEY. Выключить: GAPP_BLOG=0.
BLOGS_PATH = Path(os.environ.get("GAPP_BLOGS", BASE_DIR / "blogs.yaml"))
BLOG_ON = os.environ.get("GAPP_BLOG", "1") in ("1", "true", "yes")
BLOG_MODEL = os.environ.get("GAPP_BLOG_MODEL", "claude-haiku-5-5")
BLOG_DAILY_LIMIT = int(os.environ.get("GAPP_BLOG_DAILY_LIMIT", "40"))   # материалов (запросов к модели) за сутки
BLOG_HOURLY_LIMIT = int(os.environ.get("GAPP_BLOG_HOURLY_LIMIT", "2"))  # за час: суточный предел на весь день
BLOG_PER_PASS = int(os.environ.get("GAPP_BLOG_PER_PASS", "1"))          # за один обход сборщика
BLOG_POLL_MINUTES = int(os.environ.get("GAPP_BLOG_POLL_MINUTES", "30"))  # как часто читать ленты блогов
# Фото и видео оригинала у пересказов (по ссылке, к нам не скачиваются). Выключить: GAPP_BLOG_MEDIA=0.
BLOG_MEDIA = os.environ.get("GAPP_BLOG_MEDIA", "1") not in ("0", "false", "no", "")
BLOG_MAX_AGE_HOURS = int(os.environ.get("GAPP_BLOG_MAX_AGE_HOURS", "48"))  # статьи старше этого не берём
# Блоги: адрес → название и описание по языкам. Ссылки в меню в этом порядке. Лимиты выше общие на все блоги.
BLOGS = {
    "avto": {
        "ru": {"name": "Автоблог", "h1": "Автоблог: новости мирового автопрома",
               "desc": "Новинки, тест-драйвы и новости автопрома из ведущих мировых автоизданий и пресс-центров "
                       "автопроизводителей, на русском языке.",
               "lead": "Главное из мировых автоизданий и пресс-релизы автопроизводителей. Пересказы ведут на оригинал."},
        "az": {"name": "Avtobloq", "h1": "Avtobloq: dünya avtomobil sənayesinin xəbərləri",
               "desc": "Aparıcı dünya avtomobil nəşrlərindən və avtomobil istehsalçılarının mətbuat mərkəzlərindən "
                       "yeniliklər, test-sürüşlər və sənaye xəbərləri, Azərbaycan dilində.",
               "lead": "Dünya avtomobil nəşrlərindən əsas xəbərlər və istehsalçıların press-relizləri. "
                       "Xülasələrdə orijinala keçid var."},
    },
    "kiber": {
        "ru": {"name": "Кибербезопасность", "h1": "Кибербезопасность: хакерские атаки, утечки и уязвимости",
               "desc": "Новости кибербезопасности на русском языке: хакерские атаки и вымогатели, утечки данных, "
                       "уязвимости и обновления, по материалам ведущих мировых изданий.",
               "lead": "Главное о хакерских атаках, утечках данных и уязвимостях из ведущих изданий о кибербезопасности. "
                       "Пересказы ведут на оригинал."},
        "az": {"name": "Kibertəhlükəsizlik", "h1": "Kibertəhlükəsizlik: haker hücumları, sızmalar və boşluqlar",
               "desc": "Azərbaycan dilində kibertəhlükəsizlik xəbərləri: haker hücumları və fidyə proqramları, "
                       "məlumat sızmaları, boşluqlar və yeniləmələr, aparıcı dünya nəşrlərinin materialları əsasında.",
               "lead": "Kibertəhlükəsizlik üzrə aparıcı nəşrlərdən haker hücumları, məlumat sızmaları və boşluqlar "
                       "haqqında əsas xəbərlər. Xülasələrdə orijinala keçid var."},
    },
}

# Улицы и дома разбирает Claude, если задан ANTHROPIC_API_KEY. Только правила: GAPP_OUTAGES_AI=0.
OUTAGES_AI = os.environ.get("GAPP_OUTAGES_AI", "1") not in ("0", "false", "no", "")
OUTAGES_MODEL = os.environ.get("GAPP_OUTAGES_MODEL", "claude-haiku-5-5")
OUTAGES_AI_DAILY_LIMIT = int(os.environ.get("GAPP_OUTAGES_AI_DAILY_LIMIT", "100"))

# Как часто обновлять список, минуты. Один запрос стоит 1 единицу из 10 000 в сутки.
VIDEO_POLL_MINUTES = int(os.environ.get("GAPP_VIDEO_POLL_MINUTES", "60"))
# В списке показываются ролики, опубликованные не раньше этого числа часов назад.
VIDEO_WINDOW_HOURS = int(os.environ.get("GAPP_VIDEO_WINDOW_HOURS", "24"))

# Google Analytics 4: ID потока вида G-XXXXXXXXXX. Пустая строка выключает счётчик.
# В админке счётчика нет. Значение не того вида игнорируется.
def clean_ga_id(value: str) -> str:
    value = (value or "").strip()
    return value if re.fullmatch(r"G-[A-Z0-9]{4,20}", value) else ""


GA_ID = clean_ga_id(os.environ.get("GAPP_GA_ID", ""))


# Google AdSense: ID издателя вида ca-pub-1234567890123456 (можно pub-… или только цифры).
# Пустая строка выключает рекламный код и /ads.txt. В админке кода нет.
def clean_adsense_id(value: str) -> str:
    m = re.fullmatch(r"(?:ca-)?(?:pub-)?(\d{10,20})", (value or "").strip())
    return f"ca-pub-{m.group(1)}" if m else ""


ADSENSE_ID = clean_adsense_id(os.environ.get("GAPP_ADSENSE_ID", ""))


# Подтверждение сайта в вебмастерах: код из мета-тега (то, что в content="...") или весь тег целиком.
# Google Search Console: GAPP_GOOGLE_VERIFY, Bing Webmaster Tools: GAPP_BING_VERIFY,
# Яндекс Вебмастер: GAPP_YANDEX_VERIFY. Пусто: тега нет. Значение не того вида игнорируется.
def clean_verify(value: str) -> str:
    value = (value or "").strip()
    m = re.search(r"content\s*=\s*[\"']([^\"']*)[\"']", value)
    if m:
        value = m.group(1).strip()
    return value if re.fullmatch(r"[A-Za-z0-9_\-]{6,100}", value) else ""


VERIFY = {name: code for name, code in (
    ("google-site-verification", clean_verify(os.environ.get("GAPP_GOOGLE_VERIFY", ""))),
    ("msvalidate.01", clean_verify(os.environ.get("GAPP_BING_VERIFY", ""))),
    ("yandex-verification", clean_verify(os.environ.get("GAPP_YANDEX_VERIFY", ""))),
) if code}

# IndexNow: сборщик сообщает Bing и Яндексу о новых сюжетах, открытых для поиска.
# Ключ создаётся сам и хранится в базе, файл ключа отдаёт сайт (/<ключ>.txt). Выключить: GAPP_INDEXNOW=0.
INDEXNOW_ON = os.environ.get("GAPP_INDEXNOW", "1") in ("1", "true", "yes")
INDEXNOW_ENDPOINTS = [u.strip() for u in os.environ.get(
    "GAPP_INDEXNOW_ENDPOINTS", "https://www.bing.com/indexnow,https://yandex.com/indexnow").split(",") if u.strip()]
INDEXNOW_HOURS = int(os.environ.get("GAPP_INDEXNOW_HOURS", "48"))    # сообщаем только о сюжетах не старше
INDEXNOW_BATCH = int(os.environ.get("GAPP_INDEXNOW_BATCH", "500"))   # адресов за один обход

# Показывать ли на страницах новостей полный текст, фото и видео. Общий выключатель;
# отдельному источнику показ отключается в sources.yaml строкой `full_text: false`.
SHOW_FULL_TEXT = os.environ.get("GAPP_SHOW_FULL_TEXT", "1") not in ("0", "false", "no", "")

# Сколько страниц статей можно скачать с одного сайта за обход (для сайтов без RSS).
PAGE_FETCH_LIMIT = int(os.environ.get("GAPP_PAGE_FETCH_LIMIT", "10"))

# Сохранять ли полный текст статей в базе (для анализа, на сайте не показывается).
FETCH_BODIES = os.environ.get("GAPP_FETCH_BODIES", "1") not in ("0", "false", "no", "")
# Сколько страниц статей можно скачать ради текста за обход: с одного сайта и всего.
BODY_FETCH_PER_SITE = int(os.environ.get("GAPP_BODY_FETCH_PER_SITE", "4"))
BODY_FETCH_PER_PASS = int(os.environ.get("GAPP_BODY_FETCH_PER_PASS", "40"))
# Текст добирается только для статей не старше этого числа часов.
BODY_MAX_AGE_HOURS = int(os.environ.get("GAPP_BODY_MAX_AGE_HOURS", "48"))

# --- Языковые версии сайта: русская в корне, азербайджанская в /az ---
LANGS = ("ru", "az")

RUBRICS_AZ = [
    ("politika", "Siyasət"),
    ("obshestvo", "Cəmiyyət"),
    ("proisshestviya", "Hadisə"),
    ("ekonomika", "İqtisadiyyat"),
    ("kultura", "Mədəniyyət"),
    ("nauka", "Elm və texnologiya"),
    ("sport", "İdman"),
    ("internet", "İnternet"),
    ("avto", "Avto"),
    ("raznoe", "Digər"),
]

I18N = {
    "ru": {
        "html_lang": "ru", "locale": "ru_RU", "other": "az",
        "rubrics": RUBRICS, "rubric_names": RUBRIC_NAMES,
        # адреса разделов
        "video": "Видео", "home": "/", "rubric": "/rubrika/", "story": "/novost/", "source": "/istochnik/", "search": "/poisk",
        "about": "/o-proekte", "rss": "/rss.xml", "main_news": "/glavnoe",
        "hot": "Горячее", "main_news_title": "Главные новости дня: что пишут издания Азербайджана | Gapp.az",
        "main_news_desc": "Главные новости Азербайджана за сутки: сюжеты, о которых пишет больше всего изданий.",
        "top_rubric": "Главное в рубрике", "top_all": "Все главные новости",
        "most_read": "Самое читаемое",
        "trends_path": "/trendy", "trends_title": "О чём пишут сейчас: темы дня в новостях Азербайджана | Gapp.az",
        "trends_desc": "Имена и названия, о которых азербайджанские издания за последние часы стали писать заметно чаще.",
        "trends_empty": "Сейчас заметных всплесков нет. Загляните позже.",
        "trends": "О чём пишут сейчас", "trends_note": "Имена и названия, которые за последние часы стали упоминать заметно чаще",
        "digest": "/daydzhest", "digest_link": "Дайджест дня", "digest_h": "Главное за день",
        "digest_title": "Главное за день, {date}: дайджест новостей Азербайджана | Gapp.az",
        "digest_desc": "Короткая сводка главных новостей Азербайджана за день: события, о которых написало больше всего изданий.",
        "digest_note_ai": "Пересказы написаны автоматически, с помощью ИИ, по материалам изданий. Подробности по ссылкам.",
        "digest_note": "Сводка собрана автоматически: это события, о которых за сутки написало больше всего изданий.",
        "digest_archive": "Прошлые дни", "digest_empty": "Первый дайджест выйдет сегодня вечером.",
        "months": ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
                   "октября", "ноября", "декабря"],
        "info": "/kurs", "info_link": "Курс и погода", "info_title": "Курс валют ЦБ Азербайджана и погода в Баку | Gapp.az",
        "info_desc": "Официальный курс маната к доллару, евро и рублю и погода в Баку на 5 дней.",
        "info_h": "Курс валют и погода в Баку", "rates_h": "Официальный курс ЦБ Азербайджана", "rates_per": "AZN за 1 единицу",
        "rates_date": "на", "weather_h": "Погода в Баку", "wind": "ветер", "humidity": "влажность", "ms": "м/с",
        "no_data": "Пока нет данных, обновление идёт.", "info_src": "Источники: Центральный банк Азербайджана, MET Norway.",
        "cur": {"USD": "Доллар США", "EUR": "Евро", "RUB": "Российский рубль", "TRY": "Турецкая лира",
                "GBP": "Фунт стерлингов", "GEL": "Грузинский лари"},
        "baku": "Баку", "weekdays": ["пн", "вт", "ср", "чт", "пт", "сб", "вс"],
        # тексты
        "home_title": "Gapp.az: новости Азербайджана из всех изданий",
        "home_desc": ("Все новости Азербайджана на русском в одной ленте: политика, экономика, общество, "
                      "происшествия и спорт из ведущих изданий. Обновляется каждые несколько минут."),
        "rubric_title": "{name}: новости Азербайджана | Gapp.az",
        "rubric_desc": "Новости рубрики «{name}» из азербайджанских изданий на русском языке.",
        "rss_desc": "Новости Азербайджана из всех изданий",
        "search_title": "Поиск по новостям | Gapp.az", "search_desc": "Поиск по новостям Gapp.az.",
        "about_title": "О проекте | Gapp.az",
        "about_desc": "Что такое Gapp.az, как собираются новости и как связаться с нами.",
        "logo_label": "Gapp.az, на главную", "nav_label": "Рубрики",
        "search_word": "Поиск", "search_placeholder": "по новостям", "find": "Найти",
        "top": "Главные новости", "top_note": "Сюжеты, о которых сейчас пишет больше всего изданий",
        "all": "Все новости", "all_h1": "Новости Азербайджана сегодня",
        "notfound_h": "Страница не найдена", "notfound_text": "Такой страницы нет: возможно, новость удалена или адрес набран с ошибкой.",
        "notfound_home": "На главную", "notfound_fresh": "Свежие новости", "sources": "Источники", "empty": "Пока здесь нет новостей.",
        "pages": "Страницы", "newer": "Новее", "more": "Показать ещё", "also": "ещё",
        "min_query": "Введите не меньше трёх букв.", "main": "Главная", "crumbs": "Навигация",
        "share": "Поделиться", "share_label": "Поделиться новостью",
        "tg_join": "Главные новости Азербайджана в нашем Telegram-канале", "tg_button": "Подписаться",
        "recap_h": "Кратко", "recap_note": "Пересказ Gapp.az · {n}",
        "who": "Кто об этом пишет", "read_at": "Читать на сайте {name}", "photo": "Фото",
        "related_label": "Ещё по теме", "related": "{name}: ещё новости",
        "source_word": "Источник", "original": "оригинал статьи", "site_link": "Сайт издания",
        "source_title": "{name}: все новости | Gapp.az",
        "source_desc": "Все новости издания {name}, собранные на Gapp.az.",
        "foot": "Gapp.az собирает новости азербайджанских изданий и ведёт на сайт источника",
        "about_link": "О проекте", "rights": "Правообладателям", "bot": "О боте",
        # блоги (/blog/...)
        "blog": "/blog/", "blog_retell": "Пересказ материала {name}", "blog_press": "Пресс-релиз {name}",
        "blog_orig": "Читать оригинал на сайте {name} ({lang})",
        "blog_langs": {"en": "на английском", "ru": "на русском", "de": "на немецком", "tr": "на турецком"},
        "blog_press_orig": "Оригинал пресс-релиза на сайте {name} (на английском)",
        "blog_note": ("Пересказ подготовлен Gapp.az автоматически, с помощью ИИ, по материалу зарубежного издания. "
                      "Подробности в оригинале."),
        "blog_press_note": "Перевод пресс-релиза выполнен автоматически, с помощью ИИ. Официальный текст на английском по ссылке.",
        "blog_more": "Ещё в разделе «{name}»", "blog_empty": "Первые материалы появятся в ближайшие часы.",
        "blog_photo": "Фото: {name}", "blog_kind_press": "Пресс-релиз", "blog_press_h": "Пресс-релизы", "blog_kind_retell": "Пересказ",
    },
    "az": {
        "html_lang": "az", "locale": "az_AZ", "other": "ru",
        "rubrics": RUBRICS_AZ, "rubric_names": dict(RUBRICS_AZ),
        "video": "Video", "home": "/az", "rubric": "/az/rubrika/", "story": "/az/xeber/", "source": "/az/menbe/", "search": "/az/axtar",
        "about": "/az/haqqinda", "rss": "/az/rss.xml", "main_news": "/az/esas",
        "hot": "Qaynar", "main_news_title": "Günün əsas xəbərləri: Azərbaycan nəşrləri nə yazır | Gapp.az",
        "main_news_desc": "Son sutkanın əsas xəbərləri: ən çox nəşrin yazdığı mövzular.",
        "top_rubric": "Bölmədə əsas", "top_all": "Bütün əsas xəbərlər",
        "most_read": "Ən çox oxunan",
        "trends_path": "/az/trendler", "trends_title": "İndi nədən yazırlar: Azərbaycan xəbərlərində günün mövzuları | Gapp.az",
        "trends_desc": "Azərbaycan nəşrlərinin son saatlarda daha tez-tez yazdığı adlar və mövzular.",
        "trends_empty": "Hazırda nəzərəçarpan artım yoxdur. Bir az sonra baxın.",
        "trends": "İndi nədən yazırlar", "trends_note": "Son saatlarda daha tez-tez çəkilən adlar",
        "digest": "/az/xulase", "digest_link": "Günün xülasəsi", "digest_h": "Günün əsas xəbərləri",
        "digest_title": "Günün əsas xəbərləri, {date}: Azərbaycan xəbərlərinin xülasəsi | Gapp.az",
        "digest_desc": "Günün əsas Azərbaycan xəbərlərinin qısa xülasəsi: ən çox nəşrin yazdığı hadisələr.",
        "digest_note_ai": "Xülasələr nəşrlərin materialları əsasında süni intellekt vasitəsilə avtomatik yazılıb. Ətraflı keçidlərdə.",
        "digest_note": "Xülasə avtomatik tərtib olunub: bunlar sutka ərzində ən çox nəşrin yazdığı hadisələrdir.",
        "digest_archive": "Əvvəlki günlər", "digest_empty": "İlk xülasə bu axşam dərc olunacaq.",
        "months": ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avqust", "sentyabr",
                   "oktyabr", "noyabr", "dekabr"],
        "info": "/az/kurs", "info_link": "Valyuta və hava", "info_title": "Azərbaycan Mərkəzi Bankının valyuta məzənnələri və Bakıda hava | Gapp.az",
        "info_desc": "Manatın dollara, avroya və rubla rəsmi məzənnəsi və Bakıda 5 günlük hava proqnozu.",
        "info_h": "Valyuta məzənnələri və Bakıda hava", "rates_h": "Azərbaycan Mərkəzi Bankının rəsmi məzənnəsi", "rates_per": "1 vahid üçün AZN",
        "rates_date": "tarixə", "weather_h": "Bakıda hava", "wind": "külək", "humidity": "rütubət", "ms": "m/s",
        "no_data": "Hələlik məlumat yoxdur, yenilənir.", "info_src": "Mənbələr: Azərbaycan Mərkəzi Bankı, MET Norway.",
        "cur": {"USD": "ABŞ dolları", "EUR": "Avro", "RUB": "Rusiya rublu", "TRY": "Türkiyə lirəsi",
                "GBP": "Funt sterlinq", "GEL": "Gürcü larisi"},
        "baku": "Bakı", "weekdays": ["B.e.", "Ç.a.", "Çər.", "C.a.", "Cümə", "Şən.", "Baz."],
        "home_title": "Gapp.az: bütün nəşrlərdən Azərbaycan xəbərləri",
        "home_desc": ("Azərbaycanın bütün xəbərləri bir lentdə: siyasət, iqtisadiyyat, cəmiyyət, hadisələr və idman "
                      "aparıcı nəşrlərdən. Lent hər bir neçə dəqiqədən bir yenilənir."),
        "rubric_title": "{name}: Azərbaycan xəbərləri | Gapp.az",
        "rubric_desc": "Azərbaycan nəşrlərindən «{name}» rubrikasının xəbərləri.",
        "rss_desc": "Bütün nəşrlərdən Azərbaycan xəbərləri",
        "search_title": "Xəbərlərdə axtarış | Gapp.az", "search_desc": "Gapp.az xəbərlərində axtarış.",
        "about_title": "Layihə haqqında | Gapp.az",
        "about_desc": "Gapp.az nədir, xəbərlər necə toplanır və bizimlə necə əlaqə saxlamaq olar.",
        "logo_label": "Gapp.az, ana səhifə", "nav_label": "Rubrikalar",
        "search_word": "Axtarış", "search_placeholder": "xəbərlərdə", "find": "Axtar",
        "top": "Əsas xəbərlər", "top_note": "Hazırda ən çox nəşrin yazdığı mövzular",
        "all": "Bütün xəbərlər", "all_h1": "Azərbaycan xəbərləri bu gün",
        "notfound_h": "Səhifə tapılmadı", "notfound_text": "Belə səhifə yoxdur: ola bilsin, xəbər silinib və ya ünvan səhv yazılıb.",
        "notfound_home": "Ana səhifəyə", "notfound_fresh": "Son xəbərlər", "sources": "Mənbələr", "empty": "Hələlik burada xəbər yoxdur.",
        "pages": "Səhifələr", "newer": "Daha yeni", "more": "Daha çox", "also": "daha",
        "min_query": "Ən azı üç hərf daxil edin.", "main": "Ana səhifə", "crumbs": "Naviqasiya",
        "share": "Paylaş", "share_label": "Xəbəri paylaş",
        "tg_join": "Azərbaycanın əsas xəbərləri Telegram kanalımızda", "tg_button": "Abunə ol",
        "recap_h": "Qısaca", "recap_note": "Gapp.az xülasəsi · {n}",
        "who": "Bu barədə kim yazır", "read_at": "{name} saytında oxu", "photo": "Foto",
        "related_label": "Mövzu üzrə", "related": "{name}: digər xəbərlər",
        "source_word": "Mənbə", "original": "orijinal məqalə", "site_link": "Nəşrin saytı",
        "source_title": "{name}: bütün xəbərlər | Gapp.az",
        "source_desc": "Gapp.az-da toplanmış {name} nəşrinin bütün xəbərləri.",
        "foot": "Gapp.az Azərbaycan nəşrlərinin xəbərlərini toplayır və mənbənin saytına yönləndirir",
        "about_link": "Layihə haqqında", "rights": "Müəllif hüququ sahiblərinə", "bot": "Bot haqqında",
        "blog": "/az/blog/", "blog_retell": "{name} materialının xülasəsi", "blog_press": "{name} press-relizi",
        "blog_orig": "Orijinalı {name} saytında oxu ({lang})",
        "blog_langs": {"en": "ingilis dilində", "ru": "rus dilində", "de": "alman dilində", "tr": "türk dilində"},
        "blog_press_orig": "Press-relizin orijinalı {name} saytında (ingilis dilində)",
        "blog_note": ("Xülasə xarici nəşrin materialı əsasında Gapp.az tərəfindən süni intellekt vasitəsilə avtomatik "
                      "hazırlanıb. Ətraflı məlumat orijinaldadır."),
        "blog_press_note": "Press-relizin tərcüməsi süni intellekt vasitəsilə avtomatik edilib. Rəsmi ingiliscə mətn keçiddədir.",
        "blog_more": "«{name}» bölməsində daha", "blog_empty": "İlk materiallar yaxın saatlarda dərc olunacaq.",
        "blog_photo": "Foto: {name}", "blog_kind_press": "Press-reliz", "blog_press_h": "Press-relizlər", "blog_kind_retell": "Xülasə",
    },
}

# Английский раздел /en: не полная языковая версия (рубрик, поиска и курса там нет), а короткие новости
# для иностранцев. Подвал и шапка берут отсюда только нужные строки; LANGS он не входит.
EN_RUBRICS = {
    "politika": "Politics", "obshestvo": "Society", "proisshestviya": "Incidents", "ekonomika": "Economy",
    "kultura": "Culture", "nauka": "Science & tech", "sport": "Sport", "internet": "Internet", "avto": "Auto",
    "raznoe": "Other",
}
# Разделы английской версии: адрес, название (его же выбирает модель в gapp/english.py) и рубрики
# сюжетов, по которым раздел определяется у старых новостей без раздела от модели.
EN_SECTIONS = [
    ("politics", "Politics", ("politika",)),
    ("economy", "Economy", ("ekonomika",)),
    ("society", "Society", ("obshestvo",)),
    ("incidents", "Incidents", ("proisshestviya",)),
    ("sport", "Sport", ("sport",)),
    ("culture", "Culture", ("kultura",)),
    ("tech", "Science & tech", ("nauka", "internet")),
]
I18N["en"] = {
    "html_lang": "en", "locale": "en_US", "home": "/en", "rss": "/en/rss.xml", "story": "/en/news/",
    "rubrics": [(slug, name) for slug, name, _ in EN_SECTIONS], "rubric": "/en/section/",
    "rubric_names": EN_RUBRICS, "logo_label": "Gapp.az English, home", "nav_label": "Sections",
    "main": "Home", "crumbs": "Navigation", "months": ["January", "February", "March", "April", "May", "June", "July",
                                                      "August", "September", "October", "November", "December"],
    "title": "Azerbaijan news in English: top stories in brief | Gapp.az",
    "desc": ("The day's main news from Azerbaijan in English: short summaries of the stories most covered "
             "by Azerbaijani media, with links to the original reports."),
    "h1": "Azerbaijan news in English",
    "lead": ("The biggest stories of the day from Azerbaijani media, summarised in English. "
             "Each story is covered by at least three outlets; links lead to the original reports."),
    "note": ("Summaries are written automatically with AI from reports in Russian and Azerbaijani. "
             "Check the original sources for details."),
    "sources": "Sources", "original_lang": {"ru": "in Russian", "az": "in Azerbaijani"},
    "full_story": "All coverage on Gapp.az ({lang})", "newer": "Newer", "more": "Older news", "pages": "Pages",
    "empty": "The first English summaries will appear shortly.", "latest": "Latest in English",
    "foot": "Gapp.az collects news from Azerbaijani media and links to the original sources",
    "outlets": "{n} outlets", "baku": "Baku",
    "top": "Top stories", "top_note": "Stories most covered by Azerbaijani media in the last 24 hours",
    "all": "Latest news", "sections": "Sections", "photo": "Photo", "read_more": "Read more",
    "share": "Share", "share_label": "Share this story", "section_more": "More in {name}",
    "section_title": "{name}: Azerbaijan news in English | Gapp.az",
    "section_desc": "{name} news from Azerbaijan in English: short summaries of stories covered by Azerbaijani media.",
    "about": "/en/about", "about_link": "About Gapp.az", "about_title": "About Gapp.az | Gapp.az",
    "about_desc": "Gapp.az collects news from Azerbaijani media. How stories are selected and how to contact us.",
}
