"""Настройки берутся из переменных окружения JUNTA_* (и флагов CLI)."""

import os
from dataclasses import dataclass, fields


def _bool(v):
    return str(v).lower() in ("1", "true", "yes", "on")


@dataclass
class Config:
    db: str = "junta.sqlite3"
    host: str = "127.0.0.1"
    port: int = 8095
    # доверять X-Real-IP от 127.0.0.1 (когда сзади nginx)
    behind_proxy: bool = False
    secure_cookie: bool = False
    public_url: str = ""
    # сид карты, применяется только при первом init
    seed: int = 1337
    # вид мира при первом init: earth (материки Земли) или random (случайная планета)
    world: str = "earth"
    # сколько примерно клеток меняет терраформирование за ход
    terraform_patches: int = 4
    # срок правления в днях (ходах)
    term_days: int = 3
    # сколько часов должно пройти с регистрации/получения гражданства до права голоса
    vote_min_age_hours: int = 24
    # анти-мультиакк: один аккаунт = один Telegram-аккаунт, плюс лимиты
    new_accounts_per_hour: int = 60
    code_attempts_per_ip_15min: int = 10
    login_per_ip_15min: int = 30
    actions_per_user_minute: int = 60
    # минимальное расстояние (в гексах) от чужой страны до новой столицы
    settle_distance: int = 3
    # сколько провинций можно освоить за ход
    settle_per_day: int = 2
    # страна без активных граждан столько ходов разваливается
    ruin_after_days: int = 7
    # длина сезона в ходах; в конце итоги, награды и новый мир
    season_days: int = 45
    # Telegram id модераторов через запятую: видят жалобы, скрывают тексты, банят
    admins: str = ""
    # telegram
    telegram_token_file: str = ""
    telegram_chat_id: str = ""
    telegram_bot_username: str = ""
    # вход без Telegram для локальной разработки и тестов. На сервере не включать!
    dev_login: bool = False

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        cfg = cls()
        for f in fields(cls):
            key = "JUNTA_" + f.name.upper()
            if key in env:
                raw = env[key]
                if f.type is int or f.type == "int":
                    val = int(raw)
                elif f.type is bool or f.type == "bool":
                    val = _bool(raw)
                else:
                    val = raw
                setattr(cfg, f.name, val)
        # systemd LoadCredential кладёт токен сюда
        cred_dir = env.get("CREDENTIALS_DIRECTORY")
        if not cfg.telegram_token_file and cred_dir:
            p = os.path.join(cred_dir, "telegram-token")
            if os.path.exists(p):
                cfg.telegram_token_file = p
        return cfg

    def admin_ids(self):
        out = set()
        for part in str(self.admins).replace(" ", "").split(","):
            if part.lstrip("-").isdigit():
                out.add(int(part))
        return out

    def telegram_token(self):
        if not self.telegram_token_file:
            return os.environ.get("JUNTA_TELEGRAM_TOKEN", "").strip()
        with open(self.telegram_token_file, encoding="utf-8") as fh:
            return fh.read().strip()
