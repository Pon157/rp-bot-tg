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

В личке с ботом (как в Ирисе): модератор пишет <code>/whois ссылка_на_сообщение</code> —
ссылка на анонимный комментарий (в Telegram: «Копировать ссылку»), и бот отвечает
карточкой автора прямо в диалоге. Также в личке работают <code>/whois @ник</code> и
<code>/whois ID</code>.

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
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.types import Message

from bot import repo
from bot.emojis import e
from bot.config import settings
from bot.rich import reply_rich, send_rich, rtable
from bot.moderation import can_moderate
from bot.utils.formatting import esc, fmt_date, mention
from bot.utils.targets import Person, target_and_rest

router = Router(name="whois")


async def _is_mod(message: Message) -> bool:
    if message.chat.type == "private":
        # в личке «модератор» = админ панели или админ основного чата
        if not message.from_user:
            return False
        return await can_moderate(message.bot, settings.allowed_chat_id, message.from_user.id)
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
    if message.chat.type == "private":
        await reply_rich(message, html)  # уже в личке — отвечаем прямо здесь
        return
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


async def _deanonymize(message: Message, chat_id: int, message_id: int) -> bool:
    """Ищет автора анонимного комментария (chat_id, message_id) и шлёт карточку модератору.
    True — автор найден и карточка отправлена."""
    author = await repo.get_anon_comment_author(chat_id, message_id)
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


async def _try_deanonymize(message: Message) -> bool:
    """Если это ответ на анонимный комментарий бота — присылает в личку модератору,
    кто его написал, и возвращает True. Иначе ничего не делает и возвращает False."""
    if not await _is_anon_comment(message):
        return False
    rm = message.reply_to_message
    return await _deanonymize(message, rm.chat.id, rm.message_id)


# t.me/c/1234567890/55, t.me/c/1234567890/12/55, t.me/c/1234567890/55?thread=12, t.me/username/55
LINK_RE = re.compile(r"(?i)(?:https?://)?(?:t\.me|telegram\.me)/(c/)?([A-Za-z0-9_]+)/(\d+)(?:/(\d+))?")


async def _parse_message_link(message: Message, text: str) -> tuple[int, int] | None:
    """Ссылка на сообщение -> (chat_id, message_id). Номер сообщения — последнее число в пути."""
    # t.me/канал/пост?comment=N — N это номер комментария в группе обсуждений
    cm = re.search(r"[?&]comment=(\d+)", text)
    if cm:
        group_id = int(await repo.get_meta("comments_group_id", "0") or 0)
        if group_id:
            return group_id, int(cm.group(1))
    m = LINK_RE.search(text)
    if not m:
        return None
    is_private_link, chat_part, first, second = m.groups()
    msg_id = int(second or first)
    if is_private_link:
        return int(f"-100{chat_part}"), msg_id
    try:
        chat = await message.bot.get_chat(f"@{chat_part}")
    except TelegramAPIError:
        return None
    return chat.id, msg_id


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

    # whois <ссылка на сообщение с анонимом> — работает и в личке с ботом
    if args and LINK_RE.search(args):
        parsed = await _parse_message_link(message, args)
        if parsed is not None:
            if await _deanonymize(message, *parsed):
                return
            # запасной вариант: номер сообщения в группе обсуждений канала с анон-комментариями
            group_id = int(await repo.get_meta("comments_group_id", "0") or 0)
            if group_id and group_id != parsed[0] and await _deanonymize(message, group_id, parsed[1]):
                return
        await reply_rich(
            message,
            f"{e('warn')} По этой ссылке не нашёл автора. Нужна ссылка именно на анонимный комментарий бота "
            f"(«Копировать ссылку» на его сообщении). Комментарии, опубликованные до появления учёта авторов, "
            f"деанонимизировать нельзя.",
        )
        return

    target, _ = await target_and_rest(message, args)
    if target is None:
        await reply_rich(
            message,
            f"{e('info')} Не понял, о ком речь. Варианты:\n"
            "• ответом на сообщение: <code>whois</code>\n"
            "• по нику: <code>whois @nick</code>\n"
            "• по ID: <code>whois 123456789</code>\n"
            "• по ссылке на анон-комментарий (можно в личке бота): <code>/whois https://t.me/c/…/55</code>",
        )
        return
    await _deliver(message, await _card(target))
