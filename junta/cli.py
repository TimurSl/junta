import argparse
import sys

from . import game, telegram
from .config import Config
from .db import connect, init


def main(argv=None):
    ap = argparse.ArgumentParser(prog="junta", description="Хунта: общая стратегия в браузере и Telegram")
    ap.add_argument("--db", help="путь к базе (или JUNTA_DB)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="запустить веб-сервер")
    s.add_argument("--host")
    s.add_argument("--port", type=int)

    sub.add_parser("init", help="создать мир, если его нет")

    t = sub.add_parser("tick", help="завершить день: экономика, войны, выборы, новости")
    t.add_argument("--force", action="store_true", help="даже если ход был меньше 20 часов назад")
    t.add_argument("--no-telegram", action="store_true")

    sub.add_parser("news", help="напечатать новости последнего дня")
    sub.add_parser("telegram-test", help="отправить пробное сообщение в Telegram")

    args = ap.parse_args(argv)
    cfg = Config.from_env()
    if args.db:
        cfg.db = args.db

    if args.cmd == "serve":
        if args.host:
            cfg.host = args.host
        if args.port:
            cfg.port = args.port
        from .server import serve
        serve(cfg)
        return 0

    conn = connect(cfg.db)
    init(conn, cfg)

    if args.cmd == "init":
        print("Мир готов, день", game.current_day(conn))
        return 0

    if args.cmd == "tick":
        day, items = game.tick(conn, cfg, force=args.force)
        if day is None:
            print("Ход уже был меньше 20 часов назад. Используй --force.")
            return 0
        print(f"День {day} завершён:")
        for t_ in items:
            print(" -", t_)
        if not args.no_telegram:
            _broadcast(cfg, conn, day, game.news_for_day(conn, day))
        return 0

    if args.cmd == "news":
        day = game.current_day(conn) - 1
        for t_ in game.news_for_day(conn, max(day, 1)):
            print(t_)
        return 0

    if args.cmd == "telegram-test":
        token = cfg.telegram_token()
        if not token or not cfg.telegram_chat_id:
            print("Нужны токен и JUNTA_TELEGRAM_CHAT_ID")
            return 1
        try:
            telegram.Bot(token).send(cfg.telegram_chat_id, "🕯 Проверка связи. Летописец на месте и уже мрачен.")
        except telegram.TelegramError as e:
            print(f"Не получилось: {e}", file=sys.stderr)
            return 1
        print("Отправлено.")
        return 0
    return 1


def _broadcast(cfg, conn, day, items):
    token = cfg.telegram_token()
    if not token:
        print("Telegram не настроен (нет токена), пропускаю рассылку.")
        return 0
    from .bot import broadcast
    try:
        n = broadcast(conn, cfg, telegram.Bot(token), day, items)
    except Exception as e:  # сеть или неверный токен не должны ронять ход
        print(f"Рассылка в Telegram сломалась: {e}", file=sys.stderr)
        return 0
    print(f"Отправлено сообщений в Telegram: {n}")
    return n


if __name__ == "__main__":
    sys.exit(main())
