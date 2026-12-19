from __future__ import annotations

import random
import re

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message

from bot import repo
from bot.config import settings
from bot.emojis import e
from bot.handlers.pets import EGGS, FEED_COOLDOWN_SEC, PLAY_COOLDOWN_SEC, WALK_COOLDOWN_SEC
from bot.rich import answer_rich, rtable
from bot.utils.formatting import esc, fmt_timedelta, quote, user_link

router = Router(name="fun")


@router.message(F.text.casefold() == "кто админ")
async def who_admin(message: Message) -> None:
    await message.reply("а тебя это ебать не должно")


@router.message(F.text.regexp(r"(?i)^ботяра[,:]?\s+кто\s+(?P<q>.+)$"))
async def who_random(message: Message) -> None:
    q = re.match(r"(?i)^ботяра[,:]?\s+кто\s+(.+)$", message.text).group(1).strip()
    if q.casefold() in ("я", "админ"):
        return  # обрабатывается другими хэндлерами
    rows = await repo.recent_users(30)
    if not rows:
        await message.reply("В чате пока некого выбрать 🤷")
        return
    chosen = random.choice(rows)
    await message.reply(f"{esc(q.capitalize())} — {user_link(chosen['user_id'], chosen['first_name'], chosen['username'])}")


@router.message(F.text.regexp(r"^шанс\s+(?P<q>.+)$", flags=0))
async def chance(message: Message) -> None:
    q = message.text.split(" ", 1)[1].strip()
    percent = random.randint(0, 100)
    await message.reply(f"{e('search')} {esc(q)} — <b>{percent}%</b>")


def _sections_static_head():
    return [
        ("person", "Профиль", [
            ("кто я", "карточка профиля"),
            ("+описание текст", "описание в профиль"),
        ]),
        ("heart", "Отношения", [
            ("мутки", "предложить отношения (капли крови)"),
            ("брак", "предложить брак по расчёту (без капель)"),
            ("расторжение", "расторгнуть связь"),
            ("мои отношения", "ваши связи"),
            ("отношения", "список всех отношений"),
            ("браки", "список всех браков"),
        ]),
    ]


def _egg_rows() -> list:
    rows = [("яйца", "список яиц с ценами и тем, кто может вылупиться (или «магазин яиц», «купить яйцо»)")]
    for key, (_title, price, rarity, pool) in EGGS.items():
        effect = f"{price} монет"
        if pool is None:
            effect += ": 50% кицуне, 50% пусто (монеты не возвращаются)"
        rows.append((f"купить {key} яйцо", effect))
    return rows


def _hours(sec: int) -> str:
    h = sec // 3600
    word = "час" if h % 10 == 1 and h != 11 else "часа" if h % 10 in (2, 3, 4) and h not in (12, 13, 14) else "часов"
    return f"{h} {word}"


def _pet_rows() -> list:
    return [
        ("питомец", "мой питомец, питомцы", "нет", "Показывает статус: сытость, счастье, энергию, доход и состояние"),
        ("покормить", "кормить, покормить питомца", _hours(FEED_COOLDOWN_SEC),
         "Сытость 100%, +5 опыта. Будит спящего питомца и спасает его"),
        ("играть", "играть с питомцем, поиграть", _hours(PLAY_COOLDOWN_SEC),
         "Счастье +25, энергия −15, +8 опыта. Нужно минимум 10 энергии"),
        ("гулять", "погулять, гулять с питомцем, выгулять питомца", _hours(WALK_COOLDOWN_SEC),
         "Счастье +15, энергия +20, сытость −10, +10 опыта"),
        ("назвать питомца Рекс", "", "нет", "Переименовывает питомца (до 32 символов)"),
    ]


def _sections_static_tail():
    return [
        ("coin", "Монеты и игры", [
            ("фарма / ферма", "монеты раз в 4 часа"),
            ("баланс", "ваши монеты"),
            ("передать 100", "передать монеты: ответом на сообщение, либо «передать @ник 100» / «передать ID 100»"),
            ("кости, дуэль, монеточка, пианино", "игры; добавьте «ставка 50» — на монеты, иначе на наказание"),
        ]),
        ("gift", "Яйца", _egg_rows()),
        ("heart", "Питомцы", _pet_rows(), ["Команда", "Варианты", "Кулдаун", "Эффект"]),
        ("megaphone", "Репорты", [
            ("репорт причина", "ответом на сообщение нарушителя; карточка уходит модераторам в личку"),
        ]),
        ("book", "Прочее", [
            ("правила", "правила чата"),
            ("варны", "ваши нарушения"),
            ("ботяра кто <вопрос>", "случайный участник"),
            ("шанс <событие>", "случайный процент"),
            ("/links", "ссылки"),
            ("стараяверсия · новаяверсия", "ответы мне без таблиц (для старого Telegram) · с таблицами"),
        ]),
        ("chain", "Модераторам", [
            ("варн · снять варн", "предупреждение"),
            ("мут 2ч причина · размут", "срок: 30м, 2ч, 1д, навсегда"),
            ("бан · разбан · кик", "блокировка"),
            ("муты · баны", "списки"),
            ("выдать монеты @ник 500", "выдать монеты (или ответом: «выдать монеты 500»)"),
            ("забрать монеты @ник 500", "забрать монеты"),
            ("whois", "карточка участника (ответом, @ник или ID); на анон-комментарий — автор. "
                      "В личке бота: /whois ссылка на сообщение"),
        ]),
    ]


def _target_hint(template: str) -> str:
    """Подсказка, что делает RP-команда: «{1} ударил {2}» -> «ударил»."""
    text = re.sub(r"\{e:\w+\}", "", template)
    text = text.replace("{1}", "").replace("{2}", "").strip(" .,")
    return text or "действие"


async def build_help_sections() -> list:
    """Разделы справки. Команды капель крови и RP-действия читаются из базы,
    поэтому всё, что добавлено в админ-панели, появляется здесь автоматически."""
    sections = _sections_static_head()

    blood = await repo.list_blood_commands()
    if blood:
        rows = []
        for c in blood:
            cd = "без кулдауна" if not c["cooldown_sec"] else f"кулдаун {fmt_timedelta(c['cooldown_sec'])}"
            rows.append((f"{c['trigger']} @ник", f"+{c['amount']} капель крови, {cd}"))
        sections.append(("heart", "Команды отношений (капли крови)", rows))

    rp = await repo.list_rp_commands()
    if rp:
        rows = []
        for c in rp:
            options = [v for v in (c["variants"] or "").splitlines() if v.strip()]
            if options:
                rows.append((f"{c['trigger']} @ник", f"случайно: {len(options)} вариантов"))
            else:
                rows.append((f"{c['trigger']} @ник", _target_hint(c["template"])))
        sections.append(("fire", "RP-действия (без наград)", rows))

    sections += _sections_static_tail()
    return sections


@router.message(Command("help"))
async def help_cmd(message: Message) -> None:
    intro = (f"{e('info')} <b>Команды бота</b>\n"
             "<i>Кого-то указываем ответом на его сообщение или через @ник (человек должен хоть раз писать в чат).</i>\n")
    sections = await build_help_sections()
    rich, classic = [intro], [intro]
    for section in sections:
        emoji, title, items = section[:3]
        headers = section[3] if len(section) > 3 else ["Команда", "Что делает"]
        head = f"\n{e(emoji)} <b>{title}</b>\n"
        first_is_cmd = lambda row: [f"<code>{esc(row[0])}</code>"] + [esc(c) for c in row[1:]]
        rich.append(head + rtable(headers, [first_is_cmd(r) for r in items]))
        if len(headers) == 2:
            lines = [f"<code>{esc(c)}</code> — {esc(d)}" for c, d in items]
        else:
            lines = [f"<code>{esc(r[0])}</code> — {esc(r[-1])}" + (f" (кулдаун: {esc(r[2])})" if r[2] != "нет" else "")
                     for r in items]
        classic.append(head + quote("\n".join(lines)))
    await answer_rich(message, "".join(rich), fallback="".join(classic))


@router.message(Command("links"))
async def links_cmd(message: Message) -> None:
    text = (
        f"{e('link')} <b>Ссылки</b>\n\n"
        f"{e('info')} Наш бот: @{settings.bot_username}\n"
        f"{e('megaphone')} Наш тгк: {settings.bot_channel_url}"
    )
    await message.answer(text, parse_mode="HTML")
