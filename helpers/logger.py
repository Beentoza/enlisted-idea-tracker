import sys
from loguru import logger
from loki_logger_handler.loki_logger_handler import LokiLoggerHandler

LOG_LEVEL = "INFO"

# diagnose=False НА ВСЕХ СИНКАХ — защита от утечки ключа, а не косметика.
#
# У loguru значение по умолчанию diagnose=True: в трейсбек он подставляет
# ЗНАЧЕНИЯ локальных переменных того кадра, где рвануло. В LLM_requests есть
# logger.exception(), а в кадре запроса лежит словарь заголовков вместе с
# x-goog-api-key. Так ключ и попал в combined.log — 93 строки вида
#     s={'Content-Type': 'application/json', 'x-goog-api-key': 'AQ.…
# в коммитах dbf6c14 и c7bec95. Многоточие в конце — обрезка самого diagnose,
# поэтому утекли префиксы в 48 и 49 символов от 53, а не ключ целиком.
#
# backtrace оставлен включённым: он разворачивает СТЕК, а не значения, и сам по
# себе ничего не раскрывает. Гасить надо именно diagnose.
#
# Прогон идёт пять суток и пишет лог непрерывно: без этого каждая ошибка
# запроса снова кладёт ключ на диск арендованной машины.
DIAGNOSE = False

_FORMAT = ("<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | "
           "<cyan>{file}</cyan> | <cyan>{function}</cyan>  | <level>{message}</level>")


def setup_logging():
    logger.remove()

    # making a log into console
    logger.add(
        sink=sys.stderr,
        level=LOG_LEVEL,
        format=_FORMAT,
        colorize=True,
        diagnose=DIAGNOSE,
    )

    # saving log into file
    logger.add(
        sink="combined.log",
        level=LOG_LEVEL,
        format=_FORMAT,
        rotation="10 MB",
        compression="zip",
        colorize=True,
        diagnose=DIAGNOSE,
    )

    # sending logs to Loki
    loki_handler = LokiLoggerHandler(
        url="http://localhost:3100/loki/api/v1/push",
        labels={"app": "kaiji-bot"},
    )
    logger.add(
        sink=loki_handler,
        level=LOG_LEVEL,
        diagnose=DIAGNOSE,
    )

    return logger


internal_logger = setup_logging()
