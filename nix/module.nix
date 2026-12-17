self: {
  config,
  lib,
  pkgs,
  ...
}: let
  cfg = config.services.junta;
  inherit (lib) mkEnableOption mkOption mkIf types optionalAttrs;

  env =
    {
      JUNTA_DB = "${cfg.dataDir}/junta.sqlite3";
      JUNTA_HOST = cfg.host;
      JUNTA_PORT = toString cfg.port;
      JUNTA_BEHIND_PROXY = lib.boolToString (cfg.domain != null);
      JUNTA_SECURE_COOKIE = lib.boolToString (cfg.domain != null);
      JUNTA_PUBLIC_URL = cfg.publicUrl;
      JUNTA_SEED = toString cfg.seed;
      JUNTA_WORLD = cfg.world;
      JUNTA_TERRAFORM_PATCHES = toString cfg.terraformPatches;
      JUNTA_TERM_DAYS = toString cfg.termDays;
      JUNTA_VOTE_MIN_AGE_HOURS = toString cfg.voteMinAgeHours;
      JUNTA_NEW_ACCOUNTS_PER_HOUR = toString cfg.newAccountsPerHour;
      JUNTA_SETTLE_DISTANCE = toString cfg.settleDistance;
      JUNTA_RUIN_AFTER_DAYS = toString cfg.ruinAfterDays;
      JUNTA_SEASON_DAYS = toString cfg.seasonDays;
      JUNTA_ADMINS = lib.concatMapStringsSep "," toString cfg.admins;
    }
    // optionalAttrs (cfg.telegram.chatId != null) {
      JUNTA_TELEGRAM_CHAT_ID = cfg.telegram.chatId;
    }
    // optionalAttrs (cfg.telegram.botUsername != null) {
      JUNTA_TELEGRAM_BOT_USERNAME = cfg.telegram.botUsername;
    };

  credentials = optionalAttrs (cfg.telegram.tokenFile != null) {
    LoadCredential = "telegram-token:${cfg.telegram.tokenFile}";
  };

  hardening = {
    User = "junta";
    Group = "junta";
    StateDirectory = "junta";
    StateDirectoryMode = "0750";
    WorkingDirectory = cfg.dataDir;
    NoNewPrivileges = true;
    PrivateTmp = true;
    PrivateDevices = true;
    ProtectSystem = "strict";
    ProtectHome = true;
    ProtectKernelTunables = true;
    ProtectKernelModules = true;
    ProtectControlGroups = true;
    RestrictSUIDSGID = true;
    RestrictNamespaces = true;
    LockPersonality = true;
    MemoryDenyWriteExecute = true;
    RestrictAddressFamilies = ["AF_INET" "AF_INET6" "AF_UNIX"];
    SystemCallArchitectures = "native";
    CapabilityBoundingSet = "";
    ReadWritePaths = [cfg.dataDir];
  };
in {
  options.services.junta = {
    enable = mkEnableOption "Хунта, общая стратегия с выборами и войнами, вход через Telegram";

    package = mkOption {
      type = types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      defaultText = lib.literalExpression "junta.packages.\${system}.default";
    };

    host = mkOption {
      type = types.str;
      default = "127.0.0.1";
    };

    port = mkOption {
      type = types.port;
      default = 8095;
    };

    dataDir = mkOption {
      type = types.path;
      default = "/var/lib/junta";
      readOnly = true;
      description = "Где лежит база SQLite (StateDirectory).";
    };

    domain = mkOption {
      type = types.nullOr types.str;
      default = null;
      example = "junta.example.com";
      description = "Если задано, поднимается nginx-vhost с ACME и игра доверяет X-Real-IP от nginx.";
    };

    publicUrl = mkOption {
      type = types.str;
      default =
        if cfg.domain != null
        then "https://${cfg.domain}"
        else "";
      defaultText = lib.literalExpression ''"https://''${domain}"'';
      description = "Ссылка на игру в конце ежедневного вестника.";
    };

    seed = mkOption {
      type = types.int;
      default = 1337;
      description = "Сид карты. Действует только при первом запуске.";
    };

    world = mkOption {
      type = types.enum ["earth" "random"];
      default = "earth";
      description = "Вид мира при первом запуске: материки Земли или случайная планета.";
    };

    terraformPatches = mkOption {
      type = types.ints.unsigned;
      default = 4;
      description = "Сколько пятен рельефа и влажности меняется за ход. 0 выключает дрейф берегов.";
    };

    termDays = mkOption {
      type = types.ints.positive;
      default = 3;
      description = "Срок правления в ходах (днях).";
    };

    voteMinAgeHours = mkOption {
      type = types.ints.unsigned;
      default = 24;
      description = "Через сколько часов после регистрации или переезда можно голосовать.";
    };

    newAccountsPerHour = mkOption {
      type = types.ints.positive;
      default = 60;
      description = "Сколько новых игроков (Telegram-аккаунтов) пускать в час на всю игру.";
    };

    settleDistance = mkOption {
      type = types.ints.positive;
      default = 3;
      description = "Не ближе скольких клеток от чужой страны можно основать новую.";
    };

    ruinAfterDays = mkOption {
      type = types.ints.positive;
      default = 7;
      description = "Через сколько ходов без активности страна разваливается.";
    };

    seasonDays = mkOption {
      type = types.ints.positive;
      default = 45;
      description = "Длина сезона в ходах. В конце сезона Зал славы и новый мир.";
    };

    admins = mkOption {
      type = types.listOf types.int;
      default = [];
      example = [123456789];
      description = "Telegram id модераторов: видят жалобы, скрывают текст и банят.";
    };

    tickAt = mkOption {
      type = types.str;
      default = "*-*-* 20:00:00 Europe/Kyiv";
      description = "Когда проходит ежедневный ход (systemd OnCalendar).";
    };

    telegram = {
      tokenFile = mkOption {
        type = types.nullOr types.path;
        default = null;
        description = ''
          Файл с токеном бота от BotFather (например, путь из agenix). В store не попадает.
          С токеном включаются вход через Telegram, бот и рассылки.
        '';
      };
      botUsername = mkOption {
        type = types.nullOr types.str;
        default = null;
        example = "junta_game_bot";
        description = "Имя бота без @. Если не задано, игра спросит его у Telegram сама.";
      };
      chatId = mkOption {
        type = types.nullOr types.str;
        default = null;
        example = "@junta_news";
        description = "Канал или чат, куда бот постит новости дня. Бот должен быть там админом.";
      };
    };
  };

  config = mkIf cfg.enable {
    users.users.junta = {
      isSystemUser = true;
      group = "junta";
      home = cfg.dataDir;
    };
    users.groups.junta = {};

    systemd.services.junta = {
      description = "Хунта: веб-сервер и Telegram-бот";
      wantedBy = ["multi-user.target"];
      after = ["network.target"];
      environment = env;
      serviceConfig =
        hardening
        // {
          ExecStartPre = "${lib.getExe cfg.package} init";
          ExecStart = "${lib.getExe cfg.package} serve";
          Restart = "on-failure";
          RestartSec = 5;
        }
        // credentials;
    };

    systemd.services.junta-tick = {
      description = "Хунта: ежедневный ход и вестник в Telegram";
      after = ["junta.service" "network-online.target"];
      wants = ["network-online.target"];
      environment = env;
      serviceConfig =
        hardening
        // {
          Type = "oneshot";
          ExecStart = "${lib.getExe cfg.package} tick";
        }
        // credentials;
    };

    systemd.timers.junta-tick = {
      wantedBy = ["timers.target"];
      timerConfig = {
        OnCalendar = cfg.tickAt;
        Persistent = true;
      };
    };

    services.nginx = mkIf (cfg.domain != null) {
      enable = true;
      virtualHosts.${cfg.domain} = {
        forceSSL = true;
        enableACME = true;
        locations."/" = {
          proxyPass = "http://${cfg.host}:${toString cfg.port}";
          extraConfig = ''
            proxy_set_header Host $host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;
            client_max_body_size 16k;
          '';
        };
      };
    };
  };
}
