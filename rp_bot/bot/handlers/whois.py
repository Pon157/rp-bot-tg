"""Команда whois — только для модераторов/админов.

Показывает карточку пользователя: ID, ник, роль, варны, мут, дата в чате,
баланс монет, питомец. Поддерживает те же способы указать цель, что и другие
команды модерации: ответом на сообщение, @ник, ID.

Отдельно: если ответить командой whois на опубликованный ботом анонимный
комментарий (под постом канала), бот деанонимизирует автора и покажет, кто
его реально написал. Это единственный способ узнать автора анонимного
комментария — работает только для модераторов/админов, никакой другой
командой (в том числе игрой «ботяра кто ...» из bot/handlers/fun.py) это не
делается.

Сама карточка — чувствительная информация (особенно деанонимизация), поэтому
бот присылает её запросившему модератору в личные сообщения, а в чате/группе
обсуждений оставляет только короткое подтверждение без подробностей. Строки
карточки собраны таблицей (rtable), а не просто через "\\n".join(...) — голый
перенос строки внутри rich-сообщения схлопывается в пробел, и без таблицы
всё поле уезжает в одну нечитаемую простыню текста.
"""
from __future__ import annotations

import re

from aiogram import Router, F
from aiogram.exceptions import TelegramForbiddenError
from aiogram.types import Message

from bot import repo
from bot.emojis import e
from bot.rich import reply_rich, send_rich, rtable
from bot.moderation import can_moderate
from bot.utils.formatting import esc, fmt_date, mention
from bot.utils.targets import Person, target_and_rest

router = Router(name="whois")


async def _is_mod(message: Message) -> bool:
    if message.sender_chat and message.sender_chat.id == message.chat.id:
        return True
    if not message.from_user:
        return False
    return await can_moderate(message.bot, message.chat.id, message.from_user.id)


async def _is_anon_comment(message: Message) -> bool:
    rm = message.reply_to_message
    return bool(rm and rm.from_user and rm.from_user.is_bot)


def _who_line(person: Person) -> str:
    if person.username:
        return f"@{esc(person.username)}"
    return mention(person)


async def _card(person: Person) -> str:
    """Карточка пользователя: заголовок + таблица из двух колонок (строки гарантированно
    переносятся — в отличие от обычного "\\n" внутри rich-сообщения)."""
    header = f"{e('person')} <b>Whois</b> {_who_line(person)}\n"
    row = await repo.get_user(person.id)

    if row is None:
        return header + f"{e('warn')} Этот пользователь ещё не писал в чате (данных нет).\n{e('info')} ID: <code>{person.id}</code>"

    role = row["role"] or ("админ" if await repo.is_admin(person.id) else "участник")
    pairs = [
        ("ID", f"<code>{person.id}</code>"),
        ("Роль", f"<b>{esc(role)}</b>"),
        ("Варны", f"<b>{row['warns']}</b>"),
    ]
    if row["banned"]:
        pairs.append(("Бан", "🚫 да"))
    if row["muted_until"]:
        pairs.append(("Мут до", f"<b>{fmt_date(row['muted_until'])}</b>"))
    pairs.append(("В чате с", f"<b>{fmt_date(row['joined_at'])}</b>"))
    pairs.append(("Сообщений всего", f"<b>{row['messages_total']}</b>"))

    balance = await repo.get_balance(person.id)
    pairs.append(("Баланс", f"<b>{balance}</b>"))

    pet = await repo.get_pet(person.id)
    if pet:
        pairs.append(("Питомец", f"<b>{esc(pet['name'])}</b> ({esc(pet['species'])}, ур. {pet['level']})"))

    table = rtable(["Параметр", "Значение"], [[k, v] for k, v in pairs], align=["left", "left"])
    return header + table


async def _deliver(message: Message, html: str) -> None:
    """Отправляет чувствительный ответ запросившему модератору в личку; в чате,
    где был задан вопрос, оставляет только короткое подтверждение без деталей."""
    mod_id = message.from_user.id if message.from_user else None
    if mod_id is None:
        return
    try:
        await send_rich(message.bot, mod_id, html)
    except TelegramForbiddenError:
        await reply_rich(
            message,
            f"{e('warn')} Не получилось написать вам в личку — сначала откройте диалог с ботом "
            f"(напишите ему /start), а потом повторите whois.",
        )
        return
    await reply_rich(message, f"{e('check')} Отправил результат вам в личные сообщения.")


async def _try_deanonymize(message: Message) -> bool:
    """Если это ответ на анонимный комментарий бота — присылает в личку модератору,
    кто его написал, и возвращает True. Иначе ничего не делает и возвращает False."""
    if not await _is_anon_comment(message):
        return False
    rm = message.reply_to_message
    author = await repo.get_anon_comment_author(rm.chat.id, rm.message_id)
    if author is None:
        return False
    person = Person(author["author_user_id"])
    row = await repo.get_user(person.id)
    if row:
        person = Person(row["user_id"], row["first_name"], row["username"])
    card = await _card(person)
    await _deliver(
        message,
        f"👁 Этот анонимный комментарий написал:\n\n{card}\n\n"
        f"{e('info')} Чтобы запретить ему писать анонимные комментарии: "
        f"<code>забанить анона {person.id}</code>",
    )
    return True


TRIGGER = re.compile(r"(?i)^/?whois(@\w+)?\b")


@router.message(F.text.regexp(TRIGGER.pattern))
async def cmd_whois(message: Message) -> None:
    if not await _is_mod(message):
        return  # обычным участникам молча не отвечаем, как и остальные команды модерации

    if await _try_deanonymize(message):
        return

    text = message.text or ""
    m = TRIGGER.match(text)
    args = text[m.end():].strip() if m else ""
    target, _ = await target_and_rest(message, args)
    if target is None:
        await reply_rich(
            message,
            f"{e('info')} Не понял, о ком речь. Варианты:\n"
            "• ответом на сообщение: <code>whois</code>\n"
            "• по нику: <code>whois @nick</code>\n"
            "• по ID: <code>whois 123456789</code>",
        )
        return
    await _deliver(message, await _card(target))
