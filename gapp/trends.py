"""Тренд-радар: имена и названия, о которых за последние часы стали писать заметно чаще обычного.

Считается по заголовкам уже собранных статей, без внешних сервисов. Сборщик кладёт результат в таблицу meta,
главная страница только читает его.
"""
import json
import os.path
import re
from collections import Counter
import logging
from datetime import datetime, timedelta, timezone
from html import escape

import httpx

from . import config, telegram
from .textutil import STOP_WORDS, _norm

_WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁёƏəĞğİıÖöŞşÜüÇç0-9]+")
log = logging.getLogger("gapp.trends")
STALE = timedelta(hours=2)      # если сборщик давно не обновлял список, блок не показываем


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# Должности и обращения: пишутся с большой буквы, но темой не являются и в имя не входят.
GENERIC = {_norm(w)[:6] for w in (
    "президент", "премьер", "министр", "глава", "депутат", "посол", "спикер", "господин", "лидер", "сегодня",
    "prezident", "nazir", "deputat", "səfir", "spiker", "cənab", "millət", "vəkil", "sədr", "rəhbər", "lider",
)}


def tokens(title: str) -> list[tuple[str, str, int, int]]:
    """Слова заголовка, годные для счёта: (как написано, ключ, начало, конец)."""
    found = []
    for match in _WORD_RE.finditer(title):
        word, norm = match.group(), _norm(match.group())
        if word.isdigit() or len(norm) < 3 or norm in STOP_WORDS:
            continue
        found.append((word, norm[:6], match.start(), match.end()))
    return found


def starts_phrase(title: str, start: int) -> bool:
    """Слово в начале заголовка или после двоеточия, точки, тире: большая буква там ничего не значит."""
    return title[:start].rstrip(" «\"“'").endswith((":", ".", "!", "?", "-", "–", "—")) or not title[:start].strip(" «\"“'")


def merge_forms(keys: set[str]) -> dict[str, str]:
    """Короткие слова в разных падежах («трамп», «трампа», «трампу») сводятся к самой короткой форме."""
    canon: dict[str, str] = {}
    for key in sorted(keys, key=len):
        for cut in (1, 2):
            base = key[:-cut]
            if len(base) >= 4 and base in keys:
                canon[key] = canon.get(base, base)
                break
    return canon


def display_name(forms: Counter) -> str:
    """Самая короткая форма слова: у русских имён это обычно именительный падеж, у азербайджанских основа.
    Если слово везде пишут заглавными, это сокращение, его не трогаем."""
    mixed = [w for w in forms if not w.isupper()] or list(forms)
    return min(mixed, key=lambda w: (len(w), -forms.get(w, 0), w))


def compute(conn, lang: str, now: datetime) -> list[dict]:
    window, base = config.TREND_WINDOW_HOURS, config.TREND_BASE_HOURS
    edge = iso(now - timedelta(hours=window))
    rows = conn.execute(
        "SELECT a.id, a.title, a.published_at, a.source_id, a.story_id FROM articles a "
        "JOIN stories s ON s.id = a.story_id WHERE s.lang = ? AND s.hidden = 0 AND a.published_at >= ? "
        "AND a.published_at <= ?", (lang, iso(now - timedelta(hours=window + base)), iso(now))).fetchall()
    parsed = [(row, tokens(row["title"])) for row in rows]
    canon = merge_forms({key for _, words in parsed for _, key, _, _ in words})
    parsed = [(row, [(word, canon.get(key, key), start, end) for word, key, start, end in words])
              for row, words in parsed]
    # С большой буквы в середине заголовка: имя. С маленькой: обычное слово. Первое слово ничего не говорит.
    names, lowers = Counter(), Counter()
    for row, words in parsed:
        for key in {k for w, k, start, _ in words if w[0].isupper() and not starts_phrase(row["title"], start)}:
            names[key] += 1
        for key in {k for w, k, _, _ in words if w[0].islower()}:
            lowers[key] += 1
    recent, before = Counter(), Counter()
    sources: dict[str, set] = {}
    articles: dict[str, set] = {}
    forms: dict[str, Counter] = {}
    stories: dict[str, Counter] = {}
    phrases: dict[str, dict[tuple, Counter]] = {}
    for row, words in parsed:
        keys = {key for _, key, _, _ in words}
        if row["published_at"] < edge:
            before.update(keys)
            continue
        recent.update(keys)
        for key in keys:
            sources.setdefault(key, set()).add(row["source_id"])
            articles.setdefault(key, set()).add(row["id"])
            stories.setdefault(key, Counter())[row["story_id"]] += 1
        for word, key, _, _ in words:
            if not word[0].islower():
                forms.setdefault(key, Counter())[word] += 1
        # Имя целиком: соседние слова с большой буквы («Ильхам Алиев»), должности в имя не входят.
        runs, run = [], []
        for word, key, start, end in words:
            capital = word[0].isupper() and key not in GENERIC and (
                names[key] or not starts_phrase(row["title"], start))
            if capital and run and row["title"][run[-1][3]:start] == " ":
                run.append((word, key, start, end))
                continue
            runs.append(run)
            run = [(word, key, start, end)] if capital else []
        for run in runs + [run]:
            parts = [run] if len(run) in (2, 3) else [run[i:i + 2] for i in range(len(run) - 1)]
            for part in parts:
                pair, text = tuple(k for _, k, _, _ in part), " ".join(w for w, _, _, _ in part)
                for key in set(pair):
                    phrases.setdefault(key, {}).setdefault(pair, Counter())[text] += 1
    scored = []
    for key, count in recent.items():
        expected = before[key] * window / base
        if count < config.TREND_MIN_ARTICLES or len(sources[key]) < 2 or count < 2 * expected:
            continue
        # Только имена и названия: слово, которое в заголовках чаще пишут с маленькой буквы, не подходит.
        if key in GENERIC or key not in forms or (lowers[key] and names[key] <= lowers[key]):
            continue
        # Слово, которое встречалось с большой буквы в середине заголовка, точно имя: оно идёт раньше остальных.
        scored.append((names[key] > 0, (count - expected) / (expected + 1) ** 0.5, count, key))
    picked: list[tuple[float, str, dict]] = []
    used = set()
    for _, score, count, key in sorted(scored, reverse=True):
        story_id = stories[key].most_common(1)[0][0]
        # Одно событие даёт одну строку: тот же сюжет или в основном те же статьи, что у уже выбранной темы.
        if story_id in used or any(
                len(articles[key] & articles[other]) >= 0.5 * min(len(articles[key]), len(articles[other]))
                for _, other, _ in picked):
            continue
        used.add(story_id)
        story = conn.execute("SELECT id, slug, title, lang FROM stories WHERE id = ?", (story_id,)).fetchone()
        name = display_name(forms[key])
        variants = [name] if name.isupper() else [w for w in forms[key] if not w.isupper()]
        pair, texts = max(phrases.get(key, {}).items(), key=lambda kv: sum(kv[1].values()), default=(None, Counter()))
        if pair and sum(texts.values()) >= 0.5 * count:
            name = min(texts, key=lambda t: (len(t), -texts[t], t))
            variants = list(texts)
        prefix = os.path.commonprefix(variants).strip()
        picked.append((score, key, {"name": name, "q": prefix if len(prefix) >= 4 else name, "count": count,
                                    "sources": len(sources[key]), "story": dict(story)}))
        if len(picked) >= config.TREND_LIMIT:
            break
    return [item for _, _, item in sorted(picked, key=lambda row: row[0], reverse=True)]


def refresh(conn, now: datetime) -> dict:
    total = 0
    for lang in config.LANGS:
        items = compute(conn, lang, now)
        total += len(items)
        conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (f"trends:{lang}", json.dumps({"at": iso(now), "items": items}, ensure_ascii=False)))
    conn.commit()
    return {"trends": total}


def current(conn, lang: str, now: datetime | None = None) -> list[dict]:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (f"trends:{lang}",)).fetchone()
    if not row:
        return []
    data = json.loads(row[0])
    at = datetime.strptime(data["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if (now or datetime.now(timezone.utc)) - at > STALE:
        return []
    hidden = {r[0] for r in conn.execute("SELECT id FROM stories WHERE hidden = 1 AND id IN (%s)" % ",".join(
        str(int(i["story"]["id"])) for i in data["items"]))} if data["items"] else set()
    return [i for i in data["items"] if i["story"]["id"] not in hidden]


def _pubs(n: int, lang: str) -> str:
    if lang == "az":
        return f"{n} xəbər"
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} публикация"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} публикации"
    return f"{n} публикаций"


def telegram_text(items: list[dict], lang: str) -> str:
    L = config.I18N[lang]
    lines = [f"<b>{escape(L['trends'])}</b>"]
    for n, item in enumerate(items, 1):
        lines.append(f"\n{n}. <b>{escape(item['name'])}</b> · {_pubs(item['count'], lang)}\n"
                     f"<a href=\"{telegram.story_url(item['story'])}\">{escape(item['story']['title'])}</a>")
    lines.append(f"\n{config.SITE_URL}{L['trends_path']}")
    return "\n".join(lines)


def post_telegram(conn, client: httpx.Client, now: datetime) -> dict:
    """Раз в час отправляет в Telegram-канал список новых тем. Тема, которую уже отправляли за последние сутки,
    повторно не уходит; если новых тем нет, сообщения нет."""
    stats = {"trends_telegram": 0}
    if not (config.TRENDS_TELEGRAM and telegram.enabled()):
        return stats
    row = conn.execute("SELECT value FROM meta WHERE key = 'trends:telegram'").fetchone()
    last = json.loads(row[0]) if row else {"at": "", "sent": {}}
    if last["at"] and last["at"] > iso(now - timedelta(minutes=config.TRENDS_TELEGRAM_MINUTES)):
        return stats
    day_ago = iso(now - timedelta(hours=config.TRENDS_TELEGRAM_REPEAT_HOURS))
    sent = {name: at for name, at in last.get("sent", {}).items() if at > day_ago}
    items = [item for item in current(conn, config.TELEGRAM_LANG, now) if item["name"] not in sent]
    if not items:
        return stats
    try:
        resp = client.post(f"{telegram.API}/bot{config.TELEGRAM_TOKEN}/sendMessage", json={
            "chat_id": config.TELEGRAM_CHANNEL, "text": telegram_text(items, config.TELEGRAM_LANG),
            "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}})
    except httpx.HTTPError as exc:
        log.warning("тренды в Telegram: %s", type(exc).__name__)
        return stats
    if resp.status_code != 200:
        log.warning("тренды в Telegram: HTTP %s", resp.status_code)
        return stats
    sent.update({item["name"]: iso(now) for item in items})
    conn.execute(
        "INSERT INTO meta(key, value) VALUES('trends:telegram', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (json.dumps({"at": iso(now), "sent": sent}, ensure_ascii=False),))
    conn.commit()
    stats["trends_telegram"] = 1
    return stats
