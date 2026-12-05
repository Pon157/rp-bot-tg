"""Бан на анонимные комментарии — отдельный от обычного бана в чате список.

Работает даже для тех, кто вообще не состоит в чате/группе обсуждений (это же
весь смысл анонимных комментариев): команда просто помечает Telegram ID как
запрещённый для публикации анонимных комментариев, безо всяких вызовов
Telegram API банить-в-чате. Обычный «бан» (bot/handlers/modcmds.py) — про сам
чат, этот — только про функцию анонимных комментариев.
"""
from __future__ import annotations

import re

from aiogram import Router, F
from aiogram.types import Message

from bot import repo
from bot.emojis import e
from bot.rich import reply_rich
from bot.moderation import can_moderate
from bot.utils.formatting import esc, fmt_date, nicks, quote
from bot.utils.targets import target_and_rest

router = Router(name="anonban")

HINT = (
    f"{e('info')} Не понял, кого забанить для анонимных комментариев. Варианты:\n"
    "• ответом на анонимный комментарий (так же, как для «ботяра кто»)\n"
    "• по ID: <code>забанить анона 123456789 причина</code>\n"
    "• по нику: <code>забанить анона @nick причина</code> (если он уже писал в чат)"
)


async def _moderator(message: Message) -> bool:
    if message.sender_chat and message.sender_chat.id == message.chat.id:
        return True
    if not message.from_user:
        return False
    return await can_moderate(message.bot, message.chat.id, message.from_user.id)


async def _resolve_target(message: Message, args: str):
    """Для анон-бана цель можно указать ещё и ответом на сам анонимный комментарий бота."""
    rm = message.reply_to_message
    if rm and rm.from_user and rm.from_user.is_bot:
        author = await repo.get_anon_comment_author(rm.chat.id, rm.message_id)
        if author is not None:
            return author["author_user_id"]
    target, _ = await target_and_rest(message, args)
    return target.id if target else None


@router.message(F.text.regexp(r"(?i)^забанить\s+анона\b"))
async def cmd_ban_anon(message: Message) -> None:
    if not await _moderator(message):
        return
    text = message.text or ""
    args = re.sub(r"(?i)^забанить\s+анона\b", "", text).strip()
    # если args начинается с ID/@ника — заберём как цель, остаток — причина
    first, _, tail = args.partition(" ")
    user_id = await _resolve_target(message, args)
    if user_id is None:
        await reply_rich(message, HINT)
        return
    reason = tail.strip() if (first.startswith("@") or re.fullmatch(r"\d{7,}", first)) else args
    actor = message.from_user.id if message.from_user else None
    await repo.ban_anon_user(user_id, reason, actor)
    await reply_rich(
        message,
        f"{e('alert')} <b>Анон-бан</b> · ID <code>{user_id}</code>\n"
        + quote(f"Причина: {esc(reason) if reason else 'не указана'}\nТеперь не сможет писать анонимные комментарии."),
    )


@router.message(F.text.regexp(r"(?i)^разбанить\s+анона\b"))
async def cmd_unban_anon(message: Message) -> None:
    if not await _moderator(message):
        return
    text = message.text or ""
    args = re.sub(r"(?i)^разбанить\s+анона\b", "", text).strip()
    user_id = await _resolve_target(message, args)
    if user_id is None:
        await reply_rich(message, HINT)
        return
    ok = await repo.unban_anon_user(user_id)
    if ok:
        await reply_rich(message, f"{e('check')} ID <code>{user_id}</code> снова может писать анонимные комментарии.")
    else:
        await reply_rich(message, f"{e('info')} ID <code>{user_id}</code> и так не был забанен для анонимок.")


@router.message(F.text.casefold() == "анон-баны")
async def cmd_list_anon_bans(message: Message) -> None:
    if not await _moderator(message):
        return
    rows = await repo.list_anon_banned()
    if not rows:
        await reply_rich(message, f"{e('check')} Анон-банов нет.")
        return
    names = await nicks([r["user_id"] for r in rows])
    lines = [
        f"{i}. {names[r['user_id']]} (<code>{r['user_id']}</code>)"
        + (f" — {esc(r['reason'])}" if r["reason"] else "")
        + f" · {fmt_date(r['created_at'])}"
        for i, r in enumerate(rows, 1)
    ]
    await reply_rich(message, f"{e('alert')} <b>Анон-баны</b> · {len(rows)}\n" + "\n".join(lines))
