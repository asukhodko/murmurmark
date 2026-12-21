# Word Ownership And Recovery Repair

Updated: 2026-10-14

Ремонт после двух встреч 13 октября продолжает Bounded Evidence Compute v1. Он не меняет
capture, frozen ASR producer, Echo policy, строгий speaker selector или основной текст записей.
Автоматическое восстановление слов и production micro-ASR cache требуют отдельной квалификации.
Облачное сравнение использовано как повод проверить интервал, не как источник истины.

## Реализовано

| Пакет | Поведение | Граница доказательства |
| --- | --- | --- |
| Нулевое время | Непустой point interval получает warning и приблизительный locator; некорректный child не меняет порядок слов | Не придумывает длительность; исходный point попадает в text review |
| Пропущенный локальный фрагмент | Текущий вопрос без utterance получает отдельный audio marker и ссылку на независимое решение | Marker не становится репликой и не получает чужого говорящего |
| Смешанный Me | Точные token spans совпадения с перекрывающимся remote и наличие несовпадающих локальных слов | Это triage, не доказательство эха; whole-turn auto-drop запрещён |
| Reused v3 | Отдельный bounded voice-window audit проверяет существующие метки; конфликт добавляет warning | Метки и strict gates не переписываются; слабые образцы не дают нового назначения |
| Бюджет | Preview не стартует с остатком менее 10s после apply reserve | Deferred с возможностью resume, а не успешное закрытие review |
| Notes | Границы слов, фильтр исторических/отвергнутых action-кандидатов и прямое согласие | Текущее негативное решение сохраняется; mixed historical/current turn не получает уверенного действия |

Согласие ищется в начале ответа, а не внутри пересказа чужого разговора. Это ограниченный
ремонт правил, не новый semantic summarizer. Связывание обязательств через длинные отступления
остаётся вне этого пакета; главный приоритет остаётся за транскрибацией.

Неотвеченный ownership-вопрос блокирует автоматический `drop_me` той же реплики из другой
review-очереди. Область защиты ограничена session/profile/utterance; ответ пользователя не
создаётся автоматически, а одинаковые ID в разных сессиях не смешиваются.

## Recovery Candidate

`scripts/transcript_recovery_evidence.py` читает существующие локальные faster-whisper judge caches
для decoder repetitions. Dialogue, candidate fingerprint, аудиофайл и SHA, путь/хеш judge проверяются
и сохраняются. Relative word timestamps переводятся в глобальное время один раз. Слова,
пересекающие границу целевой реплики, не присваиваются ей; zero/invalid target words не
превращаются в уверенный текст. Повторный запуск детерминирован и не вызывает модель.

Результат остаётся отдельным `needs_review`, `automatic_edit_allowed=false`, `DO_NOT_PROMOTE`.
Он не подменяет `transcript_integrity_v1`, не меняет selected profile, labels, notes, export или
ответы пользователя. Старый judge cache не содержит SHA модели: эта граница происхождения
evidence явно отмечена, а не заменена вымышленным подтверждением.

```bash
.venv/bin/python scripts/transcript_recovery_evidence.py "$SESSION" \
  --dialogue "$SESSION/derived/transcript-simple/whisper-cpp/resolved/clean_dialogue.reviewed_v1.json" \
  --out "$SESSION/derived/experiments/text-recovery-v1/report.json"
```

Input profile выбирается явно: `reviewed_v1` в примере не гарантирован для каждой встречи.
Для promotion нужны независимо проверенные слова целевого интервала, speaker-bounded ownership,
негативные примеры, короткие реальные ответы и корпусное сохранение содержания.

## Вычисления

Candidate exact-PCM cache сохраняет per-consumer `decode_callback_invocations`, lock wait и decode
wall time. Hit сообщает ноль новых вызовов; callback count не выдаётся за число запусков модели,
которое может включать retry/fallback. Если backend не сообщает точное число, остаётся null.
Frozen production producer не подключён к helper: это не обещание ускорения обычной встречи.

Reused-v3 voice audit использует отдельный предел 30s внутри общего deadline и неизменные пороги
0.82/0.08. Если ни один набор образцов не прошёл проверку однородности, target inference не
запускается. Отсутствующий rival, неполный проход и неизвестный голос не дают положительного
вывода. Cached-only и финализация не запускают модель.

## Проверка На Сохранённых Данных

Приватные отчёты: `sessions/_reports/2026-10-13-repair/`. Baseline хранит SHA raw, manifest,
ASR JSON, resolved profiles и прежних публикаций. Shadow speaker view размещён отдельно
в `derived/diagnostics/2026-10-13-repair/`, selected output не заменяется.

Conservation replay двух сессий прошёл: текст, роли, исходные времена, raw и прежние профили
не изменены. Все 9 + 3 нулевых display-интервала получают warning. Найдены 3 + 3 Me-context
совпадения; они не объявляются шестью доказанными ошибками. Mixed Me сохраняются целиком.
Дополнительные две сессии 12 октября прошли conservation replay. SHA прежних immutable
публикаций проверены отдельно; diagnostic shadow второй сессии сохраняет слова, роли, времена,
вложенные speaker turns и покрытие 0.870013. Cached-only повтор и verify проходят.
Recovery cache даёт три word-bounded альтернативы для второй сессии без нового ASR. Одна
содержит потерянный вопрос, исключая ответ за границей; это кандидат для прослушивания,
не автоматически исправленная транскрибация.

У второй сессии четыре образца каждого из двух v3-кластеров дали минимальные pair similarities
около 0.731/0.736, ниже 0.82. Кластеры не признаны однородными, labels/coverage сохранены,
target inference при таком результате пропускается. Это не доказательство того, что в каждом
кластере точно смешаны разные люди: нужны независимые голосовые эталоны.

Тесты покрывают word boundaries, point/child timestamps, unplaced questions, сохранение локального
продолжения, запрет automatic drop, stale/missing recovery evidence, cached-only voice audit,
impure seeds, budget defer/resume и cache-call accounting.

## Проверки 14 Октября

После прерывания работа продолжена с оставшихся проверок, без повторного ASR реальных встреч:

- Основная часть `scripts/check.sh` прошла 13 октября: Swift build/lint и 17 Swift tests,
  Python checks, planning consistency, статические capture/sidecar и resume regressions.
  Итоговый exit status того запуска утрачен при прерывании на acceptance; единый непрерывный
  успешный прогон всего скрипта не заявляется.
- Debug CLI acceptance и acceptance упакованной release-сборки прошли 14 октября, оба `status=ok`.
  Debug acceptance включает install wrapper, doctor, self-test, meeting lifecycle и local config;
  release acceptance дополнительно проверяет целостность собранного пакета.
- Повторные conservation replay для обеих встреч 13 октября и двух контрольных встреч 12 октября
  прошли: raw, исходные слова/роли/времена, resolved profiles и прежние публикации сохранены.
- Повторные focused checks для cross-lane materialization guard и cached recovery прошли.
- Завершающий `scripts/smoke-fixture.sh` прошёл (`smoke fixture ok`). После обновления
  checkpoint повторно прошла planning consistency с официальной проверкой OpsKarta.

Машиночитаемые результаты лежат в приватном `sessions/_reports/2026-10-13-repair/`:
`debug-acceptance-2026-10-14.json`, `release-acceptance-2026-10-14.json`,
`final-replay-2026-10-14.json`, `final-control-replay-2026-10-14.json`.
Живой capture и full-session cold/warm ASR не запускались. Проверки публикации не доказывают
точность слов и голосов; прослушивание спорных фрагментов остаётся необходимым для их исправления.

## Следующий Допуск

1. Новый воспроизводимый producer corpus с прежними Echo negative/fallback controls.
2. Полный cold/warm producer replay при одинаковом resource profile, затем cache integration.
3. Независимые lexical/voice references для word recovery и разделения смешанных реплик.
4. Только после этих gates менять frozen producer/selector или автоматически заменять слова.

Raw прежнего Echo qualification отсутствует для 11/12 сессий. Политики и hashes не обновляются
по доверию; недостаток evidence остаётся явным `DO_NOT_PROMOTE`.
