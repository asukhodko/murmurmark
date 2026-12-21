# Проверка Bounded Evidence Compute v1

Команды ниже предназначены для разработки на Mac с уже подготовленным локальным
корпусом. Для обычной записи ничего переключать не нужно.

```bash
source .venv/bin/activate
python scripts/check-micro-asr-cache.py
python scripts/check-bounded-evidence-compute.py
```

## Изолированное сравнение

До замеров зафиксировать [протокол](../project/2026-12-21-bounded-evidence-compute.md).
Приватный каталог `P` должен содержать `freeze.json` и независимые файловые копии
`inputs/<id>`, без ссылок. Схема: `processing` с профилем и лимитом потоков,
`inputs` с SHA-256 конфигурации, инструментов, модели, политик и протокола;
`sessions` с ключами A, B, D1, D2, C, каждый содержит `id` и `files`
(относительный путь → SHA-256). Для A/B/C нужны полные сессии с подготовленным
аудио, результатами обоих проходов, клипами и публикациями; D1/D2 достаточно
Whisper JSON и выбранной публикации. Для проверки хешей нужны и оригиналы.
Не перезаписывать манифест, входы или старые отчёты при расхождении.

```bash
P=sessions/_reports/bounded-evidence-compute-v1/private
Q=scripts/qualify-bounded-evidence-compute.py
umask 077
python "$Q" development --out "$P/runs/dev-new"
shasum -a 256 "$P/runs/dev-new/development.json"
```

Проверить все `checks`, сохранность слов, причины изменения реплик и версию
кандидата. Сохранить хеш **до** открытия C. Для новой серии с отдельной отложенной
записью запускать только после фиксации этого решения:

```bash
python "$Q" holdout --out "$P/runs/holdout-new" \
  --development "$P/runs/dev-new/development.json" \
  --development-sha256 "${DEV_SHA256:?set the frozen development digest}"
```

`primary` измеряет первую минуту каждой дорожки, `benchmark.runs` запускает
модель на фиксированных парах. `timeline` проверяет весь producer с сохранёнными
ответами. Нулевой код выхода не означает PROMOTE. Отдельно на временных копиях
сравнить выбранные JSON и Markdown, `--cat`, `--path-only`, speaker-метки, очередь,
оставшиеся проверки и блокировку экспорта. Не выполнять export или очистку.
Для ускорения всей встречи нужны сопоставимые полные запуски с настоящим ASR;
нельзя складывать секунды разных опытов. Приватные файлы в Git не добавлять.
