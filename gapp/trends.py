"""Тренд-радар: имена и названия, о которых за последние часы стали писать заметно чаще обычного.

Считается по заголовкам уже собранных статей, без внешних сервисов. Сборщик кладёт результат в таблицу meta,
главная страница только читает его.
"""
import json
import os.path
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

from . import config
from .textutil import STOP_WORDS, _norm

_WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁёƏəĞğİıÖöŞşÜüÇç0-9]+")
STALE = timedelta(hours=2)      # если сборщик давно не обновлял список, блок не показываем


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def title_words(title: str) -> dict[str, tuple[str, str]]:
    """{ключ: (слово как в заголовке, вид)}; вид: name (с большой буквы не в начале), lower или first."""
    found: dict[str, tuple[str, str]] = {}
    for n, word in enumerate(_WORD_RE.findall(title)):
        norm = _norm(word)
        if word.isdigit() or len(norm) < 3 or norm in STOP_WORDS:
            continue
        kind = "first" if n == 0 else "name" if word[0].isupper() else "lower"
        key = norm[:6]
        if key not in found or (kind == "name" and found[key][1] != "name"):
            found[key] = (word, kind)
    return found


def display_name(forms: Counter) -> str:
    """Самая короткая форма слова: у русских имён это обычно именительный падеж, у азербайджанских основа."""
    mixed = [w for w in forms if not w.isupper()] or [w if len(w) <= 4 else w.capitalize() for w in forms]
    return min(mixed, key=lambda w: (len(w), -forms.get(w, 0), w))


def compute(conn, lang: str, now: datetime) -> list[dict]:
    window, base = config.TREND_WINDOW_HOURS, config.TREND_BASE_HOURS
    edge = iso(now - timedelta(hours=window))
    rows = conn.execute(
        "SELECT a.title, a.published_at, a.source_id, a.story_id FROM articles a "
        "JOIN stories s ON s.id = a.story_id WHERE s.lang = ? AND s.hidden = 0 AND a.published_at >= ? "
        "AND a.published_at <= ?", (lang, iso(now - timedelta(hours=window + base)), iso(now))).fetchall()
    recent, before, names, lowers = Counter(), Counter(), Counter(), Counter()
    sources: dict[str, set] = {}
    forms: dict[str, Counter] = {}
    stories: dict[str, Counter] = {}
    for row in rows:
        fresh = row["published_at"] >= edge
        for key, (word, kind) in title_words(row["title"]).items():
            if kind == "name":
                names[key] += 1
            elif kind == "lower":
                lowers[key] += 1
            if not fresh:
                before[key] += 1
                continue
            recent[key] += 1
            sources.setdefault(key, set()).add(row["source_id"])
            stories.setdefault(key, Counter())[row["story_id"]] += 1
            if kind != "lower":
                forms.setdefault(key, Counter())[word] += 1
    scored = []
    for key, count in recent.items():
        expected = before[key] * window / base
        if count < config.TREND_MIN_ARTICLES or len(sources[key]) < 2 or count < 2 * expected:
            continue
        # Только имена и названия: слово, которое в заголовках чаще пишут с маленькой буквы, не подходит.
        if key not in forms or (lowers[key] and names[key] <= lowers[key]):
            continue
        scored.append(((count - expected) / (expected + 1) ** 0.5, count, key))
    best: dict[int, tuple] = {}             # одно событие даёт одну строку, даже если в нём несколько имён
    for score, count, key in scored:
        story_id = stories[key].most_common(1)[0][0]
        story = conn.execute("SELECT id, slug, title, lang FROM stories WHERE id = ?", (story_id,)).fetchone()
        name = display_name(forms[key])
        place = story["title"].find(name)   # при равном счёте берём слово, стоящее в заголовке раньше
        # Слово, которое встречалось с большой буквы в середине заголовка, точно имя: оно важнее первого слова фразы.
        rank = (names[key] > 0, round(score, 3), count, -(place if place >= 0 else 999))
        if story_id not in best or rank > best[story_id][0]:
            prefix = os.path.commonprefix([w for w in forms[key] if not w.isupper()] or [name])
            best[story_id] = (rank, score, {"name": name, "q": prefix if len(prefix) >= 4 else name, "count": count,
                                            "sources": len(sources[key]), "story": dict(story)})
    items = [item for _, _, item in sorted(best.values(), key=lambda row: row[1], reverse=True)]
    return items[:config.TREND_LIMIT]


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
