# Current Goal

Updated: 2026-12-21

This document expands the single executable goal from `docs/roadmap/murmurmark-cli-roadmap.plan.yaml`.
`scripts/check-planning-consistency.py` keeps the README, roadmap and OpsKarta wording aligned.

## Adaptive Reference Alignment v1

OpsKarta nearest goal: Adaptive Reference Alignment v1: проверить на изолированных записях, снижает ли локальная оценка задержки перед FIR остаток remote в mic без потери коротких Me и одновременной речи. Сравнить с фиксированной задержкой и сохранить прежнюю обработку при недостатке доказательств.

## Основание

[Archive Publication Compatibility v1](2026-12-21-archive-compatibility.md) проверена:
19 из 20 прежних публикаций воспроизводятся, изменение решений review блокирует оставшуюся.
Это проверка сохранности, а не правильности слов или говорящих.

[Publication & Storage Reliability v1](2026-12-21-publication-storage.md) завершил проверку
публикации и хранения. Отдельная проблема остаётся до ASR: на одном фрагменте смена
сдвига с 85,5 до 89,8 мс повысила корреляцию с 0,170 до 0,701. Это основание измерить
дрейф, а не доказательство утечки или отсутствия локального голоса.

## Порядок и критерии завершения

1. Зафиксировать версии, SHA-256 исходных дорожек и параметры действующей схемы.
   Декабрьские записи 10-го, 16-го и обе записи 21-го использовать только на копиях. Взять раздельные
   train/dev/hard-контроли из закреплённой лаборатории, включая тишину, remote-only,
   чистый Me, короткие ответы и double-talk. Проверить доступность до запуска.
2. Сравнить постоянную задержку с локальной до FIR на одинаковом PCM. Заранее определить
   пороги доверия, допустимые скачки, метрики, бюджет времени и критерии отказа.
   При тишине, неоднозначности или слабой опоре оставлять действующий вариант.
3. На отложенных данных измерить остаток remote, искажения Me, потерю коротких ответов,
   одновременную речь, стабильность задержки и стоимость. Разделить эффект на сигнале и
   качество слов. Нельзя автоматически удалять слова по корреляции или совпадению текста.
   Проверить ложный `local_only` при тихом remote. Отдельно измерять потери после ASR:
   сверять начала фраз, отрицания, условия, ограничения и продолжения после смены роли.
   Сравнивать версии только на одних и тех же записях. Не смешивать оценку покрытия
   с полнотой редких голосов или пригодностью для персональных обязательств.
4. Выпустить воспроизводимый отчёт с решением PROMOTE только при независимом подтверждении
   выигрыша и сохранности локальной речи. Иначе DO_NOT_PROMOTE с измеренным пределом.
   До решения основной путь не менять. Сохранить capture, ASR, модели, публикацию,
   профили ресурсов, live, review и закрепления. Не запрашивать новые записи без основания.
5. Регрессии, scripts/check.sh, чистая копия, сверка документации и официальная валидация
   OpsKarta. Отделить приватные артефакты и несвязанные изменения. Проверить удалённый SHA.

## Следующие этапы

**Bounded Evidence Compute v1**: новый воспроизводимый корпус (нет raw у 11/12 старых
Echo v2.17), повторная квалификация producer, один успешный decode на точный ключ PCM, модели,
исполняемого файла, prompt/VAD и runtime без force. Проверить независимость current/shadow,
перенос timestamps, конкуренцию, отмену, повреждения, атомарность, cold/warm время до
атрибутированного текста и полный lifecycle при прежнем профиле. До этого кэш остаётся кандидатом.
[Условия R5](2026-09-30-transcript-reliability-repair-plan.md) сохраняются, при нехватке
доказательств результатом будет `DO_NOT_PROMOTE`.

## Предыдущие проверки

27 октября: [пересмотр закреплений](../contracts/retention-policy.md#explicit-session-compaction)
оставил 27 источников. Приватный отчёт: `sessions/_reports/private-pins/review-2026-10-27/report.json`.
Закрепление материала не означает квалификацию корпуса.

Записи за 7, 12 и 13 октября описывают локальную рабочую копию на те даты. Изменения
preview/apply, аудиосудьи, кэшей и извлечения поручений не входят в декабрьскую поставку.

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
