# Проверка стыков по сохранённым чанкам

[Решение v1](../research/2026-12-22-overlap-aware-asr-chunk-reconciliation-v1.md):
`DO_NOT_PROMOTE`. Запускать локально из корня репозитория в том же окружении
Python, без изменения исходных сессий. Для обычной встречи эти команды не нужны.

## Повтор существующего прогона

```bash
P="sessions/_reports/overlap-aware-asr-chunk-reconciliation-v1/private"
nice -n 19 .venv/bin/python -B scripts/check-asr-chunk-reconciliation.py
nice -n 19 .venv/bin/python -B scripts/audit-asr-chunk-reconciliation.py replay
```

Синтетическая проверка не требует реальных сессий. Для `replay` нужны
`$P/freeze.json`, исходный архив и ранее полученные результаты. Повторно
проверяются входы и код, все `$P/{D,H}*.*.json` и Markdown дорожек, а также
`$P/../summary.json`. Время из `$P/join_seconds.json` не входит в сравнение.
Путь опубликованного текста взят из заморозки, новая версия CLI его не выбирает.
Успех: код выхода 0 и `report_sha256` как в отчёте. Код 2: остановиться,
проверить причину `blocked`. Не затирать старые результаты и не восстанавливать
пропавшие WAV повторным ASR. После очистки или изменения архива может потребоваться
исходный снимок. Исследование не ставит новые закрепления и не отменяет retention.

## Проверить конкретное место

Всё в `private`, включая метки встреч, пути и варианты текста, остаётся локальным.
Для D1 на границе 55:00:

```bash
jq '.events[] | select(.boundary_ms == 3300000)' "$P/D1.remote.json"
SESSION="$(jq -er '.cases.D1.name' "$P/freeze.json")"
ffplay -nodisp -autoexit -loglevel error -ss 3288 -t 24 "sessions/$SESSION/audio/remote/000001.caf"
```

Сравни обе исходные строки, `alternative` и `reader` в `D1.remote.md`
или JSON. `preview_only` показывает возможную замену в одной реплике, не
выбранную транскрибацию. У `possible_omission` проверь также вторую дорожку
в то же время и соседние реплики. Для исходного исследования отдельно сохранены
`private/listening.md` и `private/diagnostic/`. Эти наблюдения не генерируются
автоматически и не подменяют независимые ответы.

При необходимости повтори **только** дополнительную диагностику D1 в новом
приватном каталоге. Времена результата отсчитываются от 3288 с. Для D1 22:00
начало 1308 с, для D5 71:00 поменяй также встречу и начни с 4248 с.
Не добавляй полученный текст в эталон или результаты склейки.

```bash
(
  set -euo pipefail
  umask 077
  OUT="$(mktemp -d "$P/diagnostic-repeat.XXXXXX")"
  MODEL="$HOME/.local/share/murmurmark/models/whisper.cpp/ggml-large-v3-q5_0.bin"
  shasum -a 256 "$(command -v whisper-cli)" "$MODEL"
  nice -n 19 ffmpeg -v error -nostdin -threads 1 -filter_threads 1 -ss 3288 -t 24 \
    -i "sessions/$SESSION/audio/remote/000001.caf" -ac 1 -ar 16000 -acodec pcm_s16le -f wav pipe:1 |
    nice -n 19 whisper-cli -m "$MODEL" --language ru --threads 3 --max-context 0 \
      --temperature 0 --temperature-inc 0 --no-fallback --output-json-full --output-file "$OUT/check" -f -
)
```

При первом разборе SHA-256 `whisper-cli` равен
`e25f8bab12a19e4df44d8889f35944a89816d7dfb01c0f8e5de4727fb0939924`,
модели `d75795ecff3f83b5faa89d1900604ad8c780abd5739fae406de19f23ecd98ad1`.
Совпадение диагностических выводов не является условием `replay`.

## Новый корпус

Используй отдельный корень без результатов этого эксперимента. В метаданных
должны быть действительные пути внутри каждой сессии, в том числе абсолютные:
простая копия файлов с прежними ссылками не подходит. До оценки зафиксируй
[протокол](../project/2026-12-22-asr-chunk-reconciliation.md), версии и выборки.
При изменении гипотезы нельзя считать уже просмотренные встречи новым контролем.

```bash
swift build -j 3
ROOT="/path/to/separate/sessions"
AUDIT="scripts/audit-asr-chunk-reconciliation.py"
nice -n 19 .venv/bin/python -B "$AUDIT" freeze --sessions-root "$ROOT" \
  --development dev1 dev2 --control hold1 hold2 hold3 hold4 hold5 hold6
```

Замени имена примеров именами каталогов, не путями. Убедись, что есть
`.build/debug/murmurmark`, обе дорожки каждой встречи и минимум 300 контрольных
стыков суммарно. После успешного `freeze` сохрани выданный хеш отдельно и
не меняй протокол, код, Python или исходники. Затем:

```bash
nice -n 19 .venv/bin/python -B "$AUDIT" evaluate --sessions-root "$ROOT"
nice -n 19 .venv/bin/python -B "$AUDIT" replay --sessions-root "$ROOT"
```

При обрыве до появления сводки можно повторить `evaluate` на том же снимке:
существующие результаты должны совпасть. После появления сводки допустим
только `replay`. Ни одна из команд не включает кандидата в production.
[Входы, отказы и ограничения](../contracts/overlap-aware-asr-chunk-reconciliation-v1.md).
