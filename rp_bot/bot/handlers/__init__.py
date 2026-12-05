from aiogram import Router

from . import (
    anonban, comments, farm, fun, ids, joins, modcmds, pets, profile, relationships, reports, richmode, rpfree,
    rules, whois,
)
from .games import games_router

root_router = Router(name="root")

# Порядок важен: точные команды раньше, «широкие» фильтры (команды отношений и
# свободные RP-команды из админ-панели) — в самом конце.
root_router.include_router(comments.router)
root_router.include_router(joins.router)
root_router.include_router(ids.router)
root_router.include_router(profile.router)
root_router.include_router(rules.router)
root_router.include_router(farm.router)
root_router.include_router(pets.router)
root_router.include_router(games_router)
root_router.include_router(modcmds.router)
root_router.include_router(whois.router)
root_router.include_router(anonban.router)
root_router.include_router(reports.router)
root_router.include_router(richmode.router)
root_router.include_router(fun.router)
root_router.include_router(relationships.router)
root_router.include_router(rpfree.router)
