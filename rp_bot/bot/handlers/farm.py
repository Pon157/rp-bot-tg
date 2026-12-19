from __future__ import annotations

import datetime as dt
import logging
import random
import re

from aiogram import Router, F
from aiogram.types import Message

from bot import repo
from bot.rich import reply_rich, send_rich
from bot.config import settings
from bot.emojis import e
from bot.moderation import can_moderate
from bot.utils.formatting import fmt_timedelta, nick
from bot.utils.targets import Person, target_and_rest

logger = logging.getLogger("rp_bot.farm")
router = Router(name="farm")


@router.message(F.text.casefold().in_({"фарма", "ферма"}))
async def farm(message: Message) -> None:
    user_id = message.from_user.id
    last = await repo.get_last_farm_at(user_id)
    if last is not None:
        elapsed = (dt.datetime.utcnow() - last).total_seconds()
        remaining = settings.farm_cooldown_sec - elapsed
        if remaining > 0:
            await reply_rich(message, 
                f"{e('clock')} Следующая фарма через {fmt_timedelta(remaining)}.")
            return

    amount = random.randint(settings.farm_min_coins, settings.farm_max_coins)
    new_balance = await repo.add_coins(user_id, amount)
    await repo.set_last_farm_now(user_id)
    await reply_rich(message, 
        f"{e('coin')} Вы нафармили <b>{amount}</b> красных монет! Баланс: <b>{new_balance}</b>.",
    )


@router.message(F.text.casefold() == "баланс")
async def balance(message: Message) -> None:
    bal = await repo.get_balance(message.from_user.id)
    await reply_rich(message, f"{e('coin')} Ваш баланс: <b>{bal}</b> красных монет.")


# ------------------------------------------------------ передача монет ----

_TRANSFER = re.compile(r"(?i)^передать\s+(.+)$")
_AMOUNT = re.compile(r"\d{1,12}")


async def _split_target_and_amount(message: Message, args: str) -> tuple[Person | None, int | None]:
    """«передать 100» (ответом), «передать @nick 100», «передать 100 @nick», «передать 123456789 100»."""
    args = args.strip()
    rm = message.reply_to_message
    reply_user = rm.from_user if rm and rm.from_user and not rm.from_user.is_bot else None

    # ответом на сообщение и в тексте только сумма
    if reply_user and _AMOUNT.fullmatch(args):
        return Person.from_user(reply_user), int(args)

    first, _, tail = args.partition(" ")
    if _AMOUNT.fullmatch(first) and tail.strip():
        # «100 @nick» — сумма впереди, цель после неё
        person, _rest = await target_and_rest(message, tail.strip())
        if person is not None:
            return person, int(first)

    person, rest = await target_and_rest(message, args)
    rest = rest.strip()
    if person is not None and _AMOUNT.fullmatch(rest):
        return person, int(rest)
    return person, None


@router.message(F.text.regexp(_TRANSFER.pattern, flags=re.IGNORECASE))
async def transfer(message: Message) -> None:
    if message.from_user is None or message.chat.type == "private":
        return
    args = _TRANSFER.match(message.text.strip()).group(1)
    target, amount = await _split_target_and_amount(message, args)
    usage = (f"{e('info')} Как передать монеты:\n"
             "• ответом на сообщение: <code>передать 100</code>\n"
             "• по нику: <code>передать @nick 100</code>\n"
             "• по ID: <code>передать 123456789 100</code>")
    if target is None or amount is None:
        await reply_rich(message, usage)
        return
    if amount <= 0:
        await reply_rich(message, f"{e('warn')} Сумма должна быть больше нуля.")
        return
    if target.id == message.from_user.id:
        await reply_rich(message, f"{e('warn')} Самому себе передавать монеты нельзя.")
        return
    if target.is_bot:
        await reply_rich(message, f"{e('warn')} Ботам монеты не нужны.")
        return
    if await repo.get_user(target.id) is None:
        await reply_rich(message, f"{e('warn')} Этот человек ещё не писал в чате — передать монеты некому.")
        return

    if not await repo.transfer_coins(message.from_user.id, target.id, amount):
        bal = await repo.get_balance(message.from_user.id)
        await reply_rich(message, f"{e('coin')} Не хватает монет: у вас <b>{bal}</b>, а передать хотите <b>{amount}</b>.")
        return

    bal = await repo.get_balance(message.from_user.id)
    await reply_rich(
        message,
        f"{e('check')} {await nick(message.from_user.id)} передал(а) <b>{amount}</b> {e('coin')} "
        f"пользователю {await nick(target.id)}.\nВаш баланс: <b>{bal}</b>.",
    )


# ------------------------------------------- выдача/изъятие монет (админы) ----

_GRANT = re.compile(r"(?i)^(выдать|забрать)\s+(?:красные\s+)?(?:монет\w*|коин\w*)\b\s*(.*)$")


@router.message(F.text.regexp(_GRANT.pattern, flags=re.IGNORECASE))
async def grant_coins(message: Message) -> None:
    """Для модераторов/админов: «выдать монеты 500» (ответом), «выдать монеты @nick 500»,
    «выдать монеты 123456789 500», «забрать монеты ...». Себе тоже можно."""
    if message.from_user is None or message.chat.type == "private":
        return
    if not await can_moderate(message.bot, message.chat.id, message.from_user.id):
        return  # обычным участникам молча не отвечаем, как и остальные команды модерации

    m = _GRANT.match(message.text.strip())
    verb, args = m.group(1).casefold(), m.group(2)
    target, amount = await _split_target_and_amount(message, args)
    if target is None or amount is None or amount <= 0:
        await reply_rich(
            message,
            f"{e('info')} Как выдать монеты:\n"
            "• ответом: <code>выдать монеты 500</code>\n"
            "• по нику: <code>выдать монеты @nick 500</code>\n"
            "• по ID: <code>выдать монеты 123456789 500</code>\n"
            "Забрать: <code>забрать монеты @nick 500</code>",
        )
        return

    delta = amount if verb == "выдать" else -amount
    new_balance = await repo.add_coins(target.id, delta)
    logger.info("Монеты: %s %s %+d -> баланс %s (выдал %s)", verb, target.id, delta, new_balance, message.from_user.id)
    action = "выдано" if delta > 0 else "изъято"
    await reply_rich(
        message,
        f"{e('coin')} {action} <b>{amount}</b> монет · {await nick(target.id)}\n"
        f"Новый баланс: <b>{new_balance}</b>. Выдал: {await nick(message.from_user.id)}",
    )
