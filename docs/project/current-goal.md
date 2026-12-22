# Current Goal

Updated: 2026-12-22

This document expands the single executable goal from `docs/roadmap/murmurmark-cli-roadmap.plan.yaml`.
`scripts/check-planning-consistency.py` keeps the README, roadmap and OpsKarta wording aligned.

## Durable Attributed Transcript & Archive Recovery v1

OpsKarta nearest goal: Durable Attributed Transcript & Archive Recovery v1: сохранить доступ к проверенной атрибутированной публикации после обновления и очистки. Восстановить чтение архивов без повторного ASR, изменения сессий или ослабления review и экспорта.

[План и критерии](2026-12-22-durable-attributed-transcript.md). В 73 из 128 встреч,
первоначально опубликованных с номерами голосов, обычный CLI перестал их показывать.
Приоритет: сохранить проверяемую версию для чтения. Обновление доказательств, изменения
пользователя и допуск к экспорту проверяются независимо.

## Критерии завершения

1. Зафиксировать исходный CLI и неизменяемые входы. Повторить проверку обычного чтения на 135 завершённых разговорах октября–декабря: 73 потери атрибуции, 55 контролей с ней и 7 без неё. Любое расхождение объяснить.
2. Обеспечить долговечность уже опубликованного текста. Текущая проверенная версия и новые ручные решения имеют приоритет. Если подтверждена только прежняя публикация, показывать её явно как историческую с предупреждением. Без догадок о голосах, переписывания сессий или повторного ASR. Проверять принадлежность сессии, профиль, поколение, хеши и пути.
3. Для всех 73 случаев показать проверенный результат или конкретное доказательство, почему чтение небезопасно. Восстановить все совместимые публикации, включая старые форматы. Сверить слова, роли, время, порядок и метки, не потерять имеющуюся атрибуцию и не назначать голоса в отрицательных контролях. Проверить согласованность обычного вывода, --cat и --path-only.
4. История не меняет текущие доказательства, решения review, экспорт, обработку, pins и окно 48 ч. Проверить отрицательные сценарии, повторяемость и неизменность реальных входов. Изменять и удалять данные только в тестовых копиях.
5. Сохранить приватное сравнение и обезличенный итог. Провести регрессии, Swift build, self-test, scripts/check.sh, проверку открытой поставки, планов и официального валидатора OpsKarta. Обновить контракт, инструкции и следующий этап, отделить свои изменения от чужих. Коммиты только своей части, публикация в origin/main при действующем разрешении.

## Следующие этапы

**Modern Remote Diarization v1** начинается с независимого эталона. Разделить разработку и
контроль по встречам, заморозить SHA-256, модели, ресурсы, пороги и сопоставление голосов.
Сравнить с Coverage v3 при одинаковых словах и аудио, не используя имён и текста для
назначений. Проверять смешение, дробление, редкие реплики, ошибочные назначения вместо
unknown и наложения. DER/JER только при сплошной разметке. При недостатке эталона или
регрессии качества, скорости либо публикации сохранить Coverage v3.

**Local ASR Engine Comparison v1**: сравнить локальные движки на одинаковом входе.
[Аудит Human-Reviewed Lexical Seed](../research/2026-12-22-lexical-seed-lineage-v1.md)
завершён отдельно: 24/24 цепочки прослежены, слепая разметка остаётся на 8/28.
[Стыки окон Whisper](../research/2026-12-22-overlap-aware-asr-chunk-reconciliation-v1.md):
`DO_NOT_PROMOTE`, 0 правок на 592 контрольных стыках. Сравнивать движки на одинаковых
границах. Отдельно проверить возможные пропуски на обеих дорожках, прежде чем
пробовать восстановление слов. Черновики и проверка с подсказками не заменяют прямой эталон.
[Совместимость архива](2026-12-21-archive-compatibility.md) и
[защита публикации и хранения](2026-12-21-publication-storage.md) остаются обязательными.

## Предыдущие проверки

27 октября: [пересмотр закреплений](../contracts/retention-policy.md#explicit-session-compaction)
оставил 27 источников. Приватный отчёт: `sessions/_reports/private-pins/review-2026-10-27/report.json`.
Закрепление материала не означает квалификацию корпуса.

Записи за 7, 12 и 13 октября описывают локальную рабочую копию на те даты.
В декабрьский выпуск вошли проверка подготовленного review, учёт запусков судьи
и изолированное испытание кэша. Извлечение поручений не входит в эту поставку.

Checkpoint 13 октября: [word ownership и recovery](2026-10-13-word-ownership-and-recovery.md)
добавляет zero-duration review, отдельные audio anchors, word-span triage mixed Me, bounded audit
для reused-v3 labels и минимальный бюджет preview. Recovery из cached word timestamps остаётся
отдельным DO_NOT_PROMOTE-кандидатом без замены текста; candidate cache различает callback calls
и неизвестное число model invocations. Frozen producer и strict selector неизменны. Этот ремонт
не закрывает qualification goal и не доказывает ускорение production.

Checkpoint 12 октября: [ограниченный оконный анализ](2026-10-12-bounded-voice-and-compute-repair.md)
проверяет длинные remote-реплики для provisional read view, сохраняет unknown при конфликте и
не меняет строгие cluster gates. Shared PCM не считается двумя независимыми micro-ASR голосами.
Добавлен replay переноса слов/интервалов каждого потребителя exact-PCM cache. Frozen producer,
его hashes и production cache не изменены; full-producer qualification остаётся открытой.

Checkpoint 7 октября: [review safety и budget](2026-10-07-review-safety-and-budget.md) закрывают
необоснованный auto-keep короткого Me при shared remote decode, отделяют preview от actual writes
и используют подготовленный fingerprint-bound apply без повторной подготовки/нового judge inference.
Резерв времени оставляет возможность применить решения; per-run ledger сохраняет реальные вызовы
stronger-audio judge даже после cached-only refresh. На 49 сохранённых решениях трёх сессий изменилось
только одно keep -> needs_review, raw/ASR/текст не изменены. Это не primary-ASR instrumentation,
не доказательство слов/голосов и не завершение квалификации producer.

Вечерний checkpoint 6 октября: [selected read-view repair](2026-10-06-selected-read-view-repair.md)
доставляет полную текущую review-очередь и проверенные display times в default output, включая strict
selection, без изменения frozen publisher. Добавлен внешний наблюдатель primary/current/shadow
activity. Это не точные decode timings, не ускорение и не включение candidate cache.

Checkpoint 6 октября: общий interval ownership check добавлен для обычных Me/remote кандидатов,
в том числе с пустым `repair`. Подозрительная плотность после сужения попадает в publication и
полную очередь; обычное VAD-уточнение само по себе не создаёт обязательное ревью. Исходные,
recognition и выбранные границы сохраняются раздельно. Финализация использует только кэш
speaker evidence и review-метаданные, не режет WAV и не переписывает ответы. Shared listening
сохраняет независимые решения. Три cached reconciliation прошли за 11.00/9.77/6.94s в пределах
30s; это не измерение полного lifecycle. На трёх доступных сессиях выполнены шесть cold/warm
canaries (один decode на пару, одинаковый relative output). Изменение producer, новый word
selector и ослабление cluster gates не продвинуты: остаются отдельные qualification gates.
[Работы и точный остаток](2026-10-06-transcript-evidence-repair.md).

Checkpoint 5 октября: устранены два ограничения полноты review (40 строк и 80 групп), preview
отделён от полной очереди и шаблона. Проверены сохранение v3 labels при изменении review-метаданных
и отказ от reuse при изменении вложенных word timestamps/неизвестных входных полей. На контрольной
85-минутной сессии cached reconciliation сохранил raw/текст, пять меток и покрытие 96.0157%; остаток
теперь честно содержит 226 вопросов / 632.42s уникального аудио. Это не рост числа ошибок.

В 735 подготовленных micro clips найдены 324 уникальных PCM; все 207 групп повторов имеют одинаковые
сохранённые decode outputs. Это потенциал reuse, не измеренное ускорение production. Добавлен
`scripts/check-micro-asr-cache-replay.py`: read-only inventory и отдельные bounded cold/warm canaries.
Два реальных canary прошли: один decode на пару, тот же relative output; cold 3.009/2.023s,
warm 0.014/0.006s при прежних profile/nice/трёх потоках. Это не full-session benchmark.
Candidate cache проверяет config fingerprint после ожидания lock и не переиспользует CPU fallback
как результат GPU-конфигурации. Producer/policy hashes не изменены; corpus qualification остаётся
обязательным условием включения. [Проверки и границы](../testing/2026-10-05-review-accounting-and-cache.md).

Промежуточный ремонт публикации 1 октября отделён от изменения producer. Provisional view
показывает локальные review-причины, проверяет вложенные времена и не ставит remote-текст раньше
доказанного конца цифровой тишины. Это приблизительный display bound, не word alignment и не
пересчёт overlaps/Me repair. Micro-ASR context ownership теперь проверяется в review; remote
needs_review больше не теряется из-за Me-only фильтра. Слова и frozen evidence не переписываются.
Состояние и следующий допуск: [repair checkpoint](2026-10-01-acoustic-publication-repair.md);
корпус и границы проверки: [отчёт](../testing/2026-10-01-acoustic-publication-repair.md).

Helper прошёл synthetic checks: шесть concurrent requests дают один fake decode; current/shadow
могут разделять session-local cache. Это не production benchmark. Primary transcriber и strict
selector пока не изменены. Интеграция и квалификационный корпус остаются открытой работой.

## Completed Checkpoint: Review-Safe Attributed Handoff v1

R1-R4/R6 реализованы: compatible publication, scoped review/provenance, bounded cancellation и
fingerprint-bound очередь. Три cached replay дали coverage 84.97%, 91.67%, 49.54% без нового ASR
и изменения raw/основного текста. Coverage не является accuracy; quality/export gates сохранены.
Выпускные проверки и ограничения: [отчёт](../testing/2026-09-30-review-safe-handoff.md).

## Completed Checkpoint: Word-Level Chronology Localization v1

Этап `45f1785` закрыл 9/14 строк и 52,83 с. Пять строк / 37,14 с остались открытыми.
[Результаты](../testing/2026-08-21-word-level-chronology-localization-v1.md) и
[команды проверки](../runbooks/word-level-chronology-localization-v1.md).
