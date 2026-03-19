import asyncio
import logging

from maxapi import Dispatcher

from bot.config import validate_config
from bot.database import init_db
from bot.handlers import bot, router

logger = logging.getLogger(__name__)


async def _main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    validate_config()
    init_db()

    dp = Dispatcher()
    dp.include_routers(router)

    logger.info("Бот запущен. Ожидаю сообщения...")
    await dp.start_polling(bot)


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
