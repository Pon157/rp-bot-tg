"""Система питомцев.

Редкости и доход в сутки:
  обычный      — 0 монет (просто для красоты)
  необычный    — 1..5
  редкий       — 6..10
  эпический    — 11..20
  легендарный  — 21..50
  мифический   — 51..100
  секретный    — 101..300

Яйца (стоимость -> кто может вылупиться -> редкость):
  обычное     100  — кошка/собака/хомяк/курица            (обычный)
  необычное   300  — хомяк/крыса/мышь/кролик               (необычный)
  редкое      500  — попугай/обезьянка/летучая мышь/лиса    (редкий)
  эпическое   800  — горилла/полярный медведь/тигр/кенгуру  (эпический)
  легендарное 1000 — фенек/лошадь/сурикат/капибара          (легендарный)
  мифическое  1500 — аксолотль/дракон/гидра/феникс          (мифический)
  секретное   3000 — 50% кицуне (секретный), 50% пусто

Уход и голод (отсчёт от последнего кормления):
  0..3 дня   — всё хорошо, доход начисляется
  3..6 дней  — доход не начисляется (но питомец жив)
  6+ дней    — питомец засыпает; если не покормить в течение 24 часов после
               этого — пропадает насовсем, и нужно покупать новое яйцо
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import random

from aiogram import Router, F, Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from bot import repo
from bot.rich import reply_rich, send_rich
from bot.config import settings
from bot.emojis import e
from bot.utils.formatting import esc, fmt_timedelta

logger = logging.getLogger("rp_bot.pets")
router = Router(name="pets")

# ------------------------------------------------------------- редкости ----

RARITY_INCOME = {
    "обычный": (0, 0),
    "необычный": (1, 5),
    "редкий": (6, 10),
    "эпический": (11, 20),
    "легендарный": (21, 50),
    "мифический": (51, 100),
    "секретный": (101, 300),
}
RARITY_ICON = {
    "обычный": "⚪️",
    "необычный": "🟢",
    "редкий": "🔵",
    "эпический": "🟣",
    "легендарный": "🟠",
    "мифический": "🔴",
    "секретный": "⚫️",
}

SPECIES_ICON = {
    "кошка": "🐱", "собака": "🐶", "хомяк": "🐹", "курица": "🐔",
    "крыса": "🐀", "мышь": "🐭", "кролик": "🐰",
    "попугай": "🦜", "обезьянка": "🐒", "летучая мышь": "🦇", "лиса": "🦊",
    "горилла": "🦍", "полярный медведь": "🐻‍❄️", "тигр": "🐯", "кенгуру": "🦘",
    "фенек": "🦊", "лошадь": "🐴", "сурикат": "🐿️", "капибара": "🦫",
    "аксолотль": "🦎", "дракон": "🐲", "гидра": "🐍", "феникс": "🔥",
    "кицуне": "🦊",
}

# ключ яйца -> (отображаемое имя, цена, редкость, список видов | None для секретного)
EGGS = {
    "обычное": ("Обычное яйцо", 100, "обычный", ["кошка", "собака", "хомяк", "курица"]),
    "необычное": ("Необычное яйцо", 300, "необычный", ["хомяк", "крыса", "мышь", "кролик"]),
    "редкое": ("Редкое яйцо", 500, "редкий", ["попугай", "обезьянка", "летучая мышь", "лиса"]),
    "эпическое": ("Эпическое яйцо", 800, "эпический", ["горилла", "полярный медведь", "тигр", "кенгуру"]),
    "легендарное": ("Легендарное яйцо", 1000, "легендарный", ["фенек", "лошадь", "сурикат", "капибара"]),
    "мифическое": ("Мифическое яйцо", 1500, "мифический", ["аксолотль", "дракон", "гидра", "феникс"]),
    "секретное": ("Секретное яйцо", 3000, "секретный", None),  # особая механика — см. hatch_egg
}

FEED_COOLDOWN_SEC = 2 * 60 * 60
PLAY_COOLDOWN_SEC = 2 * 60 * 60
WALK_COOLDOWN_SEC = 3 * 60 * 60

NO_INCOME_AFTER_DAYS = 3     # после 3 суток без еды доход перестаёт начисляться
SLEEP_AFTER_DAYS = 6        # после 6 суток без еды питомец засыпает
SLEEP_GRACE_HOURS = 24      # после этого есть 24 часа, чтобы покормить и спасти


def _icon(species: str) -> str:
    return SPECIES_ICON.get(species, "🐾")


def _hours_since(iso: str | None) -> float:
    if not iso:
        return 10 ** 9  # «давным-давно», если кормления ещё не было
    return (dt.datetime.utcnow() - dt.datetime.fromisoformat(iso)).total_seconds() / 3600


def hunger_percent(pet) -> int:
    """Сытость: 100% при кормлении, линейно падает до 0% за NO_INCOME_AFTER_DAYS суток
    (ровно тогда, когда питомец перестаёт приносить доход)."""
    hours = _hours_since(pet["last_fed_at"] or pet["created_at"])
    return max(0, min(100, round(100 - hours / (NO_INCOME_AFTER_DAYS * 24) * 100)))


def _bar(value: int) -> str:
    value = max(0, min(100, value))
    filled = round(value / 10)
    return "█" * filled + "░" * (10 - filled) + f" {value}%"


def hatch_egg(egg_key: str) -> tuple[str, str] | None:
    """Возвращает (вид, редкость) или None (секретное яйцо выпало пустым)."""
    _, _, rarity, pool = EGGS[egg_key]
    if pool is None:  # секретное
        if random.random() < 0.5:
            return "кицуне", "секретный"
        return None
    return random.choice(pool), rarity


# ------------------------------------------------------- фоновая задача ----

async def pets_tick_loop(bot: Bot, poll_seconds: int = 900) -> None:
    """Раз в ~15 минут: начисляет доход живым питомцам и укладывает спать/убирает голодных."""
    while True:
        try:
            await _tick_all(bot)
        except Exception:
            logger.exception("Ошибка в pets_tick_loop")
        await asyncio.sleep(poll_seconds)


async def _tick_all(bot: Bot) -> None:
    now = dt.datetime.utcnow()
    for pet in await repo.all_pets():
        hours_since_fed = _hours_since(pet["last_fed_at"] or pet["created_at"])
        days_since_fed = hours_since_fed / 24

        # 1) питомец уже спит -> проверяем, не истекли ли сутки на спасение
        if pet["is_asleep"]:
            asleep_hours = _hours_since(pet["sleep_started_at"])
            if asleep_hours >= SLEEP_GRACE_HOURS:
                await repo.delete_pet(pet["user_id"])
                try:
                    await bot.send_message(
                        pet["user_id"],
                        f"{e('warn')} Ваш питомец {esc(pet['name'])} не дождался еды и пропал навсегда. "
                        f"Придётся покупать новое яйцо.",
                    )
                except TelegramAPIError:
                    pass
            continue

        # 2) ещё не спит, но пора уснуть
        if days_since_fed >= SLEEP_AFTER_DAYS:
            await repo.set_pet_asleep(pet["user_id"])
            try:
                await bot.send_message(
                    pet["user_id"],
                    f"{e('warn')} {esc(pet['name'])} заснул от голода! Покормите его в течение 24 часов, "
                    f"иначе он пропадёт.",
                )
            except TelegramAPIError:
                pass
            continue

        # 3) доход идёт только до момента «последнее кормление + NO_INCOME_AFTER_DAYS суток».
        #    Целые монеты считаются через floor, а last_income_at сдвигается ровно на время,
        #    которое «оплатили» — дробный остаток не теряется и не округляется вверх
        #    (раньше round() выдавал низкодоходным питомцам почти вдвое больше нормы).
        if pet["income_per_day"] <= 0:
            continue
        fed_at = dt.datetime.fromisoformat(pet["last_fed_at"] or pet["created_at"])
        income_end = min(now, fed_at + dt.timedelta(days=NO_INCOME_AFTER_DAYS))
        last_income = dt.datetime.fromisoformat(pet["last_income_at"] or pet["created_at"])
        elapsed_hours = (income_end - last_income).total_seconds() / 3600
        if elapsed_hours <= 0:
            continue
        amount = int(pet["income_per_day"] * elapsed_hours / 24)
        if amount > 0:
            paid_until = last_income + dt.timedelta(hours=amount * 24 / pet["income_per_day"])
            await repo.add_coins(pet["user_id"], amount)
            await repo.mark_pet_income(pet["user_id"], paid_until.isoformat())


async def _ticked_pet(user_id: int):
    """Отдаёт питомца с пересчитанными по времени характеристиками (хендер/счастье/энергия)."""
    pet = await repo.get_pet(user_id)
    if pet is None:
        return None
    last_tick = dt.datetime.fromisoformat(pet["last_tick_at"])
    hours = max(0.0, (dt.datetime.utcnow() - last_tick).total_seconds() / 3600)
    if hours <= 0:
        return pet
    decay = {"hunger": 0, "happiness": 2, "energy": 3}  # сытость считается от last_fed_at (hunger_percent)
    hunger = max(0, pet["hunger"] - round(decay["hunger"] * hours))
    happiness = max(0, pet["happiness"] - round(decay["happiness"] * hours))
    energy = max(0, pet["energy"] - round(decay["energy"] * hours))
    if (hunger, happiness, energy) != (pet["hunger"], pet["happiness"], pet["energy"]):
        await repo.apply_pet_tick(user_id, hunger, happiness, energy)
        pet = await repo.get_pet(user_id)
    return pet


def _status_line(pet) -> str:
    icon = _icon(pet["species"])
    rarity = pet["rarity"]
    r_icon = RARITY_ICON.get(rarity, "⚪️")
    lo, hi = RARITY_INCOME.get(rarity, (0, 0))
    income_line = (
        f"{e('coin')} Доход: <b>{pet['income_per_day']}</b>/сутки"
        if pet["income_per_day"] else f"{e('coin')} Доход: не приносит монет"
    )

    hours_since_fed = _hours_since(pet["last_fed_at"] or pet["created_at"])
    days_since_fed = hours_since_fed / 24
    if pet["is_asleep"]:
        left = SLEEP_GRACE_HOURS - _hours_since(pet["sleep_started_at"])
        state = f"{e('alert')} Спит от голода! Покормите за {fmt_timedelta(max(0, left) * 3600)}, иначе пропадёт."
    elif days_since_fed >= NO_INCOME_AFTER_DAYS:
        state = f"{e('warn')} Давно не кормлен — доход не начисляется (через {SLEEP_AFTER_DAYS - days_since_fed:.1f} дн. уснёт)."
    else:
        state = f"{e('check')} Накормлен, всё в порядке."

    return (
        f"{icon} <b>{esc(pet['name'])}</b> · {r_icon} {rarity} ({pet['species']})\n"
        f"Уровень {pet['level']} · опыт {pet['xp']}/{pet['level'] * 100}\n"
        f"{income_line}" + (f" (диапазон {lo}-{hi})" if hi else "") + "\n"
        f"🍖 Сытость: {_bar(hunger_percent(pet))}\n"
        f"💖 Счастье: {_bar(pet['happiness'])}\n"
        f"⚡ Энергия: {_bar(pet['energy'])}\n"
        f"{state}"
    )


def _cooldown_left(stamp: str | None, cooldown_sec: int) -> float:
    if not stamp:
        return 0.0
    elapsed = (dt.datetime.utcnow() - dt.datetime.fromisoformat(stamp)).total_seconds()
    return max(0.0, cooldown_sec - elapsed)


# ------------------------------------------------------------- команды ----

@router.message(F.text.casefold().in_({"яйца", "магазин яиц", "купить яйцо"}))
async def list_eggs(message: Message) -> None:
    lines = [f"{e('gift')} <b>Яйца с питомцами</b> — пишите «купить &lt;тип&gt; яйцо», например «купить редкое яйцо»:\n"]
    for key, (title, price, rarity, pool) in EGGS.items():
        r_icon = RARITY_ICON.get(rarity, "⚪️")
        if pool is None:
            who = "50% шанс получить кицуне, 50% — ничего"
        else:
            who = ", ".join(pool)
        lines.append(f"{r_icon} <b>{esc(title)}</b> — {price} {e('coin')}\n   └ {esc(who)}")
    await reply_rich(message, "\n".join(lines))


@router.message(F.text.casefold().regexp(r"^купить (обычное|необычное|редкое|эпическое|легендарное|мифическое|секретное) яйцо$"))
async def buy_egg(message: Message) -> None:
    user_id = message.from_user.id
    existing = await repo.get_pet(user_id)
    if existing is not None:
        await reply_rich(message,
            f"{e('warn')} У вас уже есть питомец — {esc(existing['name'])}. "
            f"Одновременно можно держать только одного.")
        return

    match = message.text.casefold().split()
    egg_key = match[1]
    title, price, rarity, pool = EGGS[egg_key]

    if not await repo.try_take_coins(user_id, price):
        balance = await repo.get_balance(user_id)
        await reply_rich(message,
            f"{e('coin')} {esc(title)} стоит <b>{price}</b> монет, у вас только <b>{balance}</b>. "
            f"Фармите командой «фарма».")
        return

    result = hatch_egg(egg_key)
    if result is None:
        await reply_rich(message,
            f"{e('poop')} {esc(title)} оказалось пустым — повезёт в другой раз! Монеты, увы, не вернуть.")
        return

    species, hatched_rarity = result
    lo, hi = RARITY_INCOME.get(hatched_rarity, (0, 0))
    income = random.randint(lo, hi) if hi else 0
    name = species.capitalize()
    await repo.create_pet(user_id, name, species, hatched_rarity, income)
    icon = _icon(species)
    r_icon = RARITY_ICON.get(hatched_rarity, "⚪️")
    income_text = f"будет приносить <b>{income}</b> монет в сутки" if income else "монет не приносит, зато миленький"
    await reply_rich(message,
        f"{e('gift')} {esc(title)} треснуло — вылупился {icon} <b>{species}</b> ({r_icon} {hatched_rarity})!\n"
        f"Он {income_text}.\n"
        f"Назовите его: «назвать питомца &lt;имя&gt;». Не забывайте кормить («покормить») — "
        f"иначе через {NO_INCOME_AFTER_DAYS} дня он перестанет приносить доход, а через {SLEEP_AFTER_DAYS} уснёт "
        f"и может пропасть.",
    )


@router.message(F.text.casefold().startswith("назвать питомца "))
async def rename(message: Message) -> None:
    pet = await repo.get_pet(message.from_user.id)
    if pet is None:
        await reply_rich(message, f"{e('warn')} У вас пока нет питомца — купите яйцо («яйца»).")
        return
    new_name = message.text.split(" ", 2)[2].strip()[:32]
    if not new_name:
        await reply_rich(message, f"{e('warn')} Укажите имя: «назвать питомца Рекс».")
        return
    await repo.rename_pet(message.from_user.id, new_name)
    await reply_rich(message, f"{e('check')} Теперь питомца зовут <b>{esc(new_name)}</b>.")


@router.message(F.text.casefold().in_({"питомец", "мой питомец", "питомцы"}))
async def status(message: Message) -> None:
    pet = await _ticked_pet(message.from_user.id)
    if pet is None:
        await reply_rich(message,
            f"{e('info')} У вас ещё нет питомца. Посмотрите доступные яйца: «яйца».")
        return
    await reply_rich(message, _status_line(pet))


@router.message(F.text.casefold().in_({"покормить", "кормить", "покормить питомца"}))
async def feed(message: Message) -> None:
    pet = await _ticked_pet(message.from_user.id)
    if pet is None:
        await reply_rich(message, f"{e('warn')} У вас пока нет питомца — купите яйцо («яйца»).")
        return
    was_asleep = bool(pet["is_asleep"])
    # был ли питомец в «безрезультатном» состоянии (3+ суток без еды / спал) — тогда простой не оплачиваем
    was_hungry = was_asleep or _hours_since(pet["last_fed_at"] or pet["created_at"]) >= NO_INCOME_AFTER_DAYS * 24
    left = 0.0 if was_asleep else _cooldown_left(pet["last_fed_at"], FEED_COOLDOWN_SEC)
    if left > 0:
        await reply_rich(message, f"{e('clock')} {esc(pet['name'])} ещё не проголодался: через {fmt_timedelta(left)}.")
        return
    pet = await repo.pet_action(message.from_user.id, {"hunger": 100}, xp_gain=5, stamp_field="last_fed_at")
    pet = await repo.feed_pet_reset(message.from_user.id, reset_income=was_hungry)
    extra = f"\n{e('check')} Он проснулся и спасён!" if was_asleep else ""
    await reply_rich(message, f"🍖 Вы покормили {esc(pet['name'])}!{extra}\n\n{_status_line(pet)}")


@router.message(F.text.casefold().in_({"играть", "играть с питомцем", "поиграть"}))
async def play(message: Message) -> None:
    pet = await _ticked_pet(message.from_user.id)
    if pet is None:
        await reply_rich(message, f"{e('warn')} У вас пока нет питомца — купите яйцо («яйца»).")
        return
    if pet["is_asleep"]:
        await reply_rich(message, f"{e('warn')} {esc(pet['name'])} спит от голода — сначала покормите его!")
        return
    left = _cooldown_left(pet["last_played_at"], PLAY_COOLDOWN_SEC)
    if left > 0:
        await reply_rich(message, f"{e('clock')} {esc(pet['name'])} устал играть: через {fmt_timedelta(left)}.")
        return
    if pet["energy"] < 10:
        await reply_rich(message, f"{e('warn')} {esc(pet['name'])} слишком без сил для игры — дайте ему отдохнуть.")
        return
    pet = await repo.pet_action(message.from_user.id, {"happiness": 25, "energy": -15},
                                xp_gain=8, stamp_field="last_played_at")
    await reply_rich(message, f"🎾 Вы поиграли с {esc(pet['name'])}!\n\n{_status_line(pet)}")


@router.message(F.text.casefold().in_({"гулять", "погулять", "гулять с питомцем", "выгулять питомца"}))
async def walk(message: Message) -> None:
    pet = await _ticked_pet(message.from_user.id)
    if pet is None:
        await reply_rich(message, f"{e('warn')} У вас пока нет питомца — купите яйцо («яйца»).")
        return
    if pet["is_asleep"]:
        await reply_rich(message, f"{e('warn')} {esc(pet['name'])} спит от голода — сначала покормите его!")
        return
    left = _cooldown_left(pet["last_walked_at"], WALK_COOLDOWN_SEC)
    if left > 0:
        await reply_rich(message, f"{e('clock')} {esc(pet['name'])} ещё не хочет гулять: через {fmt_timedelta(left)}.")
        return
    pet = await repo.pet_action(message.from_user.id, {"happiness": 15, "energy": 20},
                                xp_gain=10, stamp_field="last_walked_at")
    await reply_rich(message, f"🚶 Вы погуляли с {esc(pet['name'])}!\n\n{_status_line(pet)}")
