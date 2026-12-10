# Gapp.az

Агрегатор новостей азербайджанских изданий на русском языке, с азербайджанской версией в разделе `/az`. Сборщик читает RSS-ленты, убирает повторы, объединяет новости об одном событии в сюжет, а сайт показывает ленту и ведёт читателя на сайт источника.

## Как это устроено

- `gapp/collector.py` опрашивает ленты из `sources.yaml` раз в 3 минуты, берёт материалы на языке источника (`lang: ru` по умолчанию или `lang: az`), определяет рубрику и складывает всё в SQLite.
- `gapp/web.py` отдаёт готовый HTML без клиентского JavaScript: главная, рубрики, страница сюжета, поиск, `sitemap.xml`, `news-sitemap.xml`, `rss.xml`, `robots.txt`.
- Повторы отсекаются в три шага: канонический адрес, хеш заголовка внутри источника, сходство заголовков между источниками за 48 часов.
- Страница сюжета открыта для индексации, когда о событии написали минимум два издания. Остальные получают `noindex, follow`.

## Запуск на своём компьютере

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m gapp.check_feeds        # проверить, какие ленты отвечают
python -m gapp.collector --once   # один проход сборщика
uvicorn gapp.web:app --reload     # сайт на http://127.0.0.1:8000
pytest -q
```

## Источники

Список лежит в `sources.yaml`. Адреса лент нужно проверить командой `python -m gapp.check_feeds`: она покажет по каждой ленте статус и число записей. Неработающие адреса исправьте или поставьте источнику `enabled: false`.

### Сайт отказывает боту (403)

Бот всегда представляется честно: `GappBot/1.0 (+https://gapp.az/bot)`, под браузер не маскируется и защиту не обходит. Проверить, пускает ли сайт бота, и получить вывод для издания:

```bash
docker compose exec collector python -m gapp.check_access Oxu.az
```

Когда издание добавит бота в белый список, заново забрать текст статей за последние двое суток:

```bash
docker compose exec collector python -m gapp.refetch_bodies --blocked oxu.az
```

### Сайты без RSS

Сборщик умеет брать новости тремя способами: лента RSS, карта сайта и страница раздела. Подобрать способ для нового сайта помогает команда:

```bash
docker compose exec collector python -m gapp.discover https://site.az/ru/
```

Для азербайджанской версии добавьте `--lang az` перед адресом, а источнику в `sources.yaml` укажите `lang: az`. Если имя совпадает с русским источником, задайте уникальный `name` и имя для показа в `title`.

Она проверяет ленты, карты сайта и ссылки на главной, а в конце печатает готовый фрагмент для `sources.yaml`:

```yaml
  - name: Сайт
    site: https://site.az/ru
    feeds:
      - url: https://site.az/news-sitemap.xml
        type: sitemap            # карта сайта
      - url: https://site.az/ru/
        type: html               # страница раздела
        pattern: '^/ru/[^/]+/\d+'  # как выглядит адрес статьи
```

Для карты сайта и страницы раздела заголовок, анонс, картинка и дата берутся из разметки статьи (Open Graph, JSON-LD). За один обход с сайта скачивается не больше `GAPP_PAGE_FETCH_LIMIT` страниц (по умолчанию 10), каждая статья один раз. Сборщик соблюдает `robots.txt` и не маскируется под браузер: если сайт отвечает 403, нужна договорённость с изданием.

## Запуск на сервере

Нужен сервер с Docker и домен, записи A для `gapp.az` и `www.gapp.az` указывают на сервер.

```bash
git clone https://github.com/cavidkuliev-cmyk/gapp-az && cd gapp-az
docker compose up -d --build
docker compose exec collector python -m gapp.check_feeds
```

Caddy сам получит сертификат HTTPS. Для другого домена задайте `GAPP_DOMAIN=example.com` в файле `.env`. База лежит в томе `data`.

## Настройки

Переменные окружения: `GAPP_DB`, `GAPP_SOURCES`, `GAPP_SITE_URL`, `GAPP_USER_AGENT`, `GAPP_POLL_INTERVAL`, `GAPP_STORY_WINDOW_HOURS`, `GAPP_STORY_SIMILARITY`, `GAPP_INDEX_MIN_SOURCES`, `GAPP_PAGE_FETCH_LIMIT`. Значения по умолчанию смотрите в `gapp/config.py`.

## Полный текст, фото и видео

Сборщик сохраняет полный текст каждой статьи (`articles.body`) и адреса её фото и видео (`articles.media`). Страница новости показывает текст от первого источника, у которого он есть: абзацы, между ними фото и встроенные плееры (YouTube, Vimeo, Rutube, Dailymotion, OK, VK), ниже строка «Источник» со ссылкой на оригинал. Сами файлы не скачиваются, картинки грузятся с сайта издания. Для остальных видео выводится ссылка.

Текст берётся из ленты, если издание отдаёт его там, иначе со страницы статьи: не больше `GAPP_BODY_FETCH_PER_SITE` (4) страниц с сайта и `GAPP_BODY_FETCH_PER_PASS` (40) всего за обход, только для статей не старше 48 часов. Сайты, которые запрещают бота в robots.txt или отвечают 403, не запрашиваются.

Выключатели:
- `GAPP_SHOW_FULL_TEXT=0` скрывает полный текст на сайте для всех (страницы вернутся к заголовку и анонсу);
- `full_text: false` у источника в `sources.yaml` скрывает текст одного издания, например по его просьбе;
- `GAPP_FETCH_BODIES=0` совсем отключает сбор текста.

Сводка по источникам: `docker compose exec collector python -m gapp.body_stats`.

## Google Analytics

Счётчик Google Analytics 4 стоит в `<head>` всех страниц сайта, кроме админки. ID потока задан в `docker-compose.yml` (`G-0PL703YY34`). Другой ID: строка `GAPP_GA_ID=G-XXXXXXXXXX` в `.env` на сервере. Выключить: строка `GAPP_GA_ID=` (пусто). После правки `docker compose up -d`.

## Админка

Адрес `/admin`, включается паролем в `.env` на сервере: строка `GAPP_ADMIN_PASSWORD=...` (не короче 12 символов), затем `docker compose up -d`. Пока пароль не задан, `/admin` отвечает 404. В админке: статистика по источникам и диску, включение и выключение источников, показ полного текста по источнику, скрытие новости с сайта. Настройки из админки сильнее `sources.yaml`.

## Раздел «Видео»

Страница `/video`: популярные в Азербайджане ролики YouTube за последние 24 часа по числу просмотров. Данные берутся из официального YouTube Data API v3 (`chart=mostPopular`, регион `AZ`) раз в час. Включается ключом: строка `GAPP_YOUTUBE_API_KEY=...` в `.env` на сервере, затем `docker compose up -d`. Без ключа сбор выключен, страница пустая. Видео не копируются: превью с `i.ytimg.com`, плеер `youtube-nocookie.com` по нажатию на карточку. Настройки: `GAPP_VIDEO_REGION`, `GAPP_VIDEO_POLL_MINUTES`, `GAPP_VIDEO_WINDOW_HOURS`.

Страница `/video` состоит из двух блоков: «Популярное в Азербайджане» (список YouTube для региона AZ) и «Азербайджанские каналы» (свежие загрузки каналов за 24 часа). Список каналов: файл `video_channels.yaml` (по названию канала, сборщик находит их поиском), плюс каналы азербайджанских роликов (язык `az` или буква «ə» в названии) из списка популярных добавляются автоматически. В админке каналы можно выключать. Расход квоты: около 70 единиц в час.

## Автообновление сервера
Один раз на сервере: `cd ~/gapp-az && git pull && bash deploy/install-autodeploy.sh`. Дальше каждые 3 минуты сервер сам
проверяет `main` на GitHub и при новом коде делает `git merge --ff-only` и `docker compose up -d --build`.
Журнал: `/var/log/gapp-deploy.log`. Выключить: `systemctl disable --now gapp-deploy.timer`.

## Тренд-радар и дайджест дня

Обе функции живут на отдельных страницах, на главной их нет (ссылки стоят в подвале).

Страница «О чём пишут сейчас» (`/trendy`, `/az/trendler`): имена и названия, которые за последние 6 часов встречаются в заголовках заметно чаще, чем за предыдущие двое суток. Считает сборщик на каждом обходе по уже собранным заголовкам (`gapp/trends.py`), внешние сервисы не нужны. Настройки: `GAPP_TREND_WINDOW_HOURS`, `GAPP_TREND_BASE_HOURS`, `GAPP_TREND_MIN_ARTICLES`, `GAPP_TREND_LIMIT`. Раз в час (`GAPP_TRENDS_TELEGRAM_MINUTES`) новые русские темы уходят в Telegram-канал одним сообщением-списком. Тема, уже отправленная за последние сутки (`GAPP_TRENDS_TELEGRAM_REPEAT_HOURS`), повторно не отправляется; если новых тем нет, сообщения нет. Выключить: `GAPP_TRENDS_TELEGRAM=0`.

Дайджест дня (`/daydzhest`, `/az/xulase`, прошлые дни по дате): раз в сутки после 20:00 по Баку (`GAPP_DIGEST_HOUR`) собираются 7 сюжетов, о которых написало больше всего изданий. Сейчас это только заголовки и только на сайте. В коде есть два выключенных дополнения: `GAPP_DIGEST_TELEGRAM=1` отправляет русский дайджест в Telegram-канал, `GAPP_DIGEST_AI=1` вместе с `ANTHROPIC_API_KEY` добавляет к каждому сюжету пересказ от Claude (`GAPP_DIGEST_MODEL`). Проверка вручную: `docker compose exec collector python -m gapp.digest` (пересобрать за сегодня: `--redo`).

## Страница Facebook

Сборщик сам публикует подборки на страницу Facebook (`gapp/facebook.py`) через официальный Graph API. Раз в 2 часа (`GAPP_FACEBOOK_DIGEST_HOURS`) выходит пост из 5 главных историй (`GAPP_FACEBOOK_DIGEST_SIZE`) за эти 2 часа: заголовок и ссылка на сюжет на Gapp.az, списком. Берутся истории от 2 изданий (`GAPP_FACEBOOK_DIGEST_MIN_SOURCES`), уже бывшие в прошлых подборках не повторяются; если новых меньше трёх, пост пропускается. Не больше 12 постов в сутки (`GAPP_FACEBOOK_PER_DAY`). Старый режим «по одной истории со ссылкой»: `GAPP_FACEBOOK_MODE=single` (тогда `GAPP_FACEBOOK_MIN_SOURCES`, `GAPP_FACEBOOK_GAP_MINUTES`). Язык постов: `GAPP_FACEBOOK_LANG` (`ru` или `az`).

Без двух строк в `.env` на сервере публикации нет:

```
GAPP_FACEBOOK_PAGE_ID=числовой id страницы
GAPP_FACEBOOK_TOKEN=бессрочный токен страницы (pages_manage_posts)
```

Токен вписывается только на сервере, в git и переписку его не кладём. После `docker compose up -d` проверка (ничего не публикует): `docker compose exec collector python -m gapp.facebook`. Выставить подборку сразу, не дожидаясь двух часов: `docker compose exec collector python -m gapp.facebook --now`. Если токен истёк, в журнале сборщика будет «код 190». Выключить: убрать `GAPP_FACEBOOK_TOKEN` из `.env` и перезапустить.

## Instagram

Сборщик сам публикует выпуски в Instagram (`gapp/instagram.py`) через официальный Instagram Graph API. В 9, 14 и 20 часов по Баку (`GAPP_INSTAGRAM_HOURS`, выпуск возможен в течение двух часов после назначенного часа) берутся 5 главных историй (`GAPP_INSTAGRAM_SIZE`) за 8 часов (`GAPP_INSTAGRAM_WINDOW_HOURS`) от 2 изданий (`GAPP_INSTAGRAM_MIN_SOURCES`), ещё не бывшие в Instagram. Сервер рисует карточки (Pillow, шрифты Liberation/DejaVu): обложку со списком и по карточке на историю, с подписью «Подробнее на Gapp.az — ссылка в профиле». Картинки лежат в `/data/ig` три дня и отдаются сайтом по адресу `/ig/<имя>.jpg`, Instagram забирает их оттуда.

Режим `GAPP_INSTAGRAM_MODE=stories` (по умолчанию): обложка и карточки выходят отдельными историями 1080×1920. Ссылку-стикер API поставить не даёт. Режим `feed`: одна карусель 1080×1350 в ленте с подписью и хэштегами.

Нужен профессиональный аккаунт Instagram, привязанный к странице Facebook, и токен страницы с правами `instagram_basic`, `instagram_content_publish`, `pages_read_engagement` (по умолчанию берётся `GAPP_FACEBOOK_TOKEN`, отдельный можно задать в `GAPP_INSTAGRAM_TOKEN`). В `.env`:

```
GAPP_INSTAGRAM_ID=id аккаунта Instagram
```

Узнать id: `docker compose exec collector python -m gapp.instagram` (без `GAPP_INSTAGRAM_ID` команда найдёт аккаунт, привязанный к странице, и подскажет строку). Посмотреть карточки, ничего не публикуя: `... python -m gapp.instagram --preview` (печатает ссылки). Опубликовать выпуск сразу: `... python -m gapp.instagram --now`. Выключить: убрать `GAPP_INSTAGRAM_ID` из `.env` и перезапустить.
