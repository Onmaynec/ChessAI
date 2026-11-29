# Архитектура Chess AI

## Границы компонентов

| Слой | Файлы и ответственность |
| --- | --- |
| Правила | src/chess.* — позиция и легальные ходы; src/search.* — встроенный поиск; src/main.cpp — CLI/UCI/bridge |
| Модель | neural/encoding.py, model.py, checkpoint.py — входы, policy/value, проверка совместимости |
| Обучение | neural/train.py, selfplay.py, league.py, quality.py — supervised и PPO, замороженные соперники и контроль качества |
| Оценка | neural/evaluation.py, tournament.py, model_guard.py — сравнения и отбор best |
| Инференс | neural/agent.py, search.py, intelligence.py, mcts.py — выбор легального хода и поиск |
| Специализации | neural/skill_boost*.py, agent_profiles.py, agent_specialization.py, phantom_opening.py, phantom_trainer.py |
| Хранилище | neural/storage.py и tools/ — локальные журналы, миграции, контроль checkpoint |
| UI | dashboard/server.py и dashboard/ui/ — управление процессами, просмотр метрик; botlab/ и visionbot/ — отдельные игровые интерфейсы |

```mermaid
flowchart TD
    UI[Training Studio] --> PPO[Self-play PPO]
    PPO --> Model[ChessNet]
    PPO --> Core[C++ Chess Core / bridge]
    PPO --> Runs[Local runs]
    Eval[Evaluation / league] --> Runs
    Eval --> Core
    Lab[Bot Lab / Vision Bot] --> Agent[Inference and search]
    Agent --> Core
    Agent --> Model
    Runs --> Agent
```

C++ — единственный источник легальности. Обучение получает партии из собственного симулятора, а интерфейсы игры не являются скрытым источником тренировочных данных.

## Контракт совместимости

- `planes19_actions73_v1`: 19×8×8 входных признаков, 4672 policy logits, один value.
- Размер сети восстанавливается из метаданных checkpoint. Историческая базовая конфигурация — 32 канала и 2 residual-блока.
- Полный PPO checkpoint содержит модель, optimizer, config, feature_version и iteration. Специализированные веса не заменяют его автоматически.
- `runs/<ID>/checkpoints/latest.pt` — resume, `best.pt` — отбор, `iteration_*.pt` — история.
- JSONL и gzip-архивы сохраняют опыт и партии. Метрики не заменяют checkpoint.

## Инварианты разработки

Не менять кодировщик, протокол bridge или схему сохранений без явной версии и миграции. Сохранять существующие имена Python-пакетов и CLI, пока не подготовлены совместимые переходы. Проверять легальность, восстановление optimizer, архивы и независимые матчи. Не выставлять локальный API без авторизации в сеть.

Детали: [PPO](SELFPLAY_METHOD.md), [Training Studio](TRAINING_STUDIO.md), [локальные данные](LOCAL_UPDATE.md).


## Foundation & Reliability 0.9.4

- VERSION — единственный номер **сборки**; CMake передаёт его в CLI/UCI, Lab получает через /api/health. Исторические trainer_version, версии датасетов и схем не переписываются.
- neural/workload.py — эксклюзивный OS-lock одной установки. PPO, supervised, tactical/scaling, специализации, Evaluation и обслуживание используют общую блокировку; вложенные задачи того же потока совместимы. Ранее запущенные сборки и другие установки не защищены.
- neural/random_state.py — безопасно сериализует RNG Python, NumPy и Torch CPU/CUDA в новый PPO checkpoint. Старые веса загружаются без миграции. Детерминированность при смене GPU/параметров/планировщика не гарантируется.
- neural/journal_recovery.py — проверяет строки и границу committed iteration, архивирует точные оригинальные байты и карантин, атомарно публикует восстановленный журнал. Метрики новее checkpoint требуют ручного анализа.
- tools/doctor.py и tools/integrity.py — диагностика и аудит без изменения весов.
- tools/build_release.py — исходники и обновление только из Git-объектов, проверка сохранности тестовых локальных файлов, SHA-256. Пакет обновления не копирует build/ и не трогает локальные датасеты.
- Vision Qt ветка независима. Изменённая версия исходников не означает автоматически новую проверенную модель.

[Обновление v0.9.4](RELEASE_0.9.4.md)

## Intelligence Evaluation 2.0 (0.9.5)

- `benchmark/arena.py` — read-only runner под OS-lock, загрузка frozen checkpoint, native UCI и внешних проверенных пакетов; paired round robin с replay истории, JSONL партий, отказ от рейтинга при нарушении целевого бюджета/fallback.
- `benchmark/eval_v5.py` + suite_v5.json — валидация public diagnostic набора, точное доказательство мата и история повторов; отдельно пользовательский private_final. `benchmark/stats.py` — существующие paired Bradley–Terry и opening-block CI.
- `dashboard/arena_api.py` и UI arena.js — whitelisted model IDs, общий процесс evaluation, отчёты в benchmark_reports/evaluation_v2, визуальное сравнение категорий.
- Не изменены neural encoding, checkpoint schema, optimizer, legacy отчёты и наборы. Внешние движки не требуют импорта новых весов в ChessNet. [Подробная методика](EVALUATION_V2.md).

## Deep Search Engine 2.0 (0.9.6)

- `src/main.cpp`: UCI command loop + один управляемый search thread, атомарная остановка и join перед изменением позиции/опций; изоляция от CLI/bridge. `isready` не блокируется завершением поиска. Для `go infinite` выдача bestmove ждёт stop даже при достижении глубины/мата.
- `src/deep_search.cpp`: SearchSession сохраняет TT/history между go; clear/newgame и смена опций сбрасывают состояние. Ключ контекста учитывает halfmove и доступную обратимую историю; несовпадение допускает только move ordering. Рабочие потоки изолированы, имеют общий atomic node budget и deadline; результат публикуется только после общей завершённой глубины.
- `neural/intelligence.py` и `external_core/uci.py`: последовательные запросы и ограниченный timeout; старые UCI поддерживаются. Bridge и teacher baseline сохранены. Новые веса не требуются.
- `benchmark/search_ab.py` фиксирует идентичность сборок, FEN и лимиты; arena CLI поддерживает core:EXECUTABLE. Отчёты read-only и независимы от тренировок. Веб-интерфейс не принимает произвольные пути к исполняемым файлам.
- Отдельная сборка build-search-096 сохраняет прежние exe и frozen manifest. [Подробности](guides/DEEP_SEARCH.md).

## Neural Data Factory (0.9.7)

- `neural/data_factory.py`: детерминированный генератор с упорядоченным commit в SQLite, worker-local bridge и UCI, контроль SHA-256 исходников, бинарника и входных исключений. Все legal scores получены из независимых дочерних FEN; terminal мат/ничья вычисляются ядром.
- `data_factory/<ID>/`: immutable initial config, generation.sqlite3 (cursor, accepted records, exclusions, held families), progress.json (снимок для UI), dataset.jsonl и dataset_meta.json (публикация только после выполнения квот и независимой native проверки). При аварии повторяется только незакоммиченный batch. POSIX/Windows OS-lock из Foundation.
- Позиционный ключ консервативно игнорирует clocks, rights и EP; семья учитывает normalized material, pawn skeleton и coarse king zones. Запрещено разделять одно семейство между split; holdout family block, опыт JSONL/GZ exclusion по позиции. Это определённая эвристика, не доказательство исторической независимости.
- `neural/tactical_train.py` принимает завершённый factory export tactical_data_v3 после повторного аудита; replay/scaling с factory запрещены до отдельного аудита. Legacy training config/checkpoint/seed и прежние frozen suite manifest не меняются.
- `dashboard/data_factory_api.py` и data_factory.js показывают только безопасную сводку; raw FEN, пути исключений, произвольные exe и запись через Web API недоступны. CLI/wizard и OS-lock обеспечивают независимый запуск.
- [Методика и эксплуатация](DATA_FACTORY.md).


## Neural Search Revolution (0.9.8)

`neural/mcts.py` — отдельный read-only Session для frozen ChessNet. C++ bridge `fork NEW SOURCE MOVE` копирует позицию и историю повторений; `retain 0 IDs...` освобождает остальные состояния. Старые bridge поддерживают полный history replay. Никакого слияния по FEN. Пакетная оценка distinct leaves использует существующий policy/value контракт; terminal proof вычисляется только из C++ исходов. При смене истории дерево сбрасывается, при продвижении по известному пути сохраняется поддерево. Arena создаёт независимый Session на участника. Лимиты, backend и SHA фиксируются отдельно; training core и Data Factory teacher остаются неизменными. См. [NEURAL_MCTS.md](NEURAL_MCTS.md).
