# ChessAI

[![Версия](https://img.shields.io/badge/version-0.9.6-black)](VERSION)
[![Проверки](https://github.com/Onmaynec/ChessAI/actions/workflows/lab-qa.yml/badge.svg)](https://github.com/Onmaynec/ChessAI/actions/workflows/lab-qa.yml)

Локальная исследовательская система: собственное шахматное ядро C++20, policy/value сеть PyTorch, PPO self-play, эксперименты тактического обучения и независимое сравнение моделей.

**Deep Search Engine 2.0 v0.9.6** — асинхронный UCI, управление временем, улучшенные TT, aspiration, LMR, SEE и позиционная оценка. Парные A/B-матчи между отдельными сборками C++ Core. Null move и многопоточность экспериментальны; прирост Elo требует подтверждения.

## Запуск Windows

1. Установите Python 3.11+, CMake и C++ Build Tools. Для CUDA используйте совместимый PyTorch и уже настроенную Python-среду; не переустанавливайте её при каждом обновлении.
2. Запустите `START_CHESSAI.bat` — единый менеджер. Все прежние START_*.bat и scripts/*.bat остаются доступными.
3. Chess AI Lab: `http://127.0.0.1:8765`. API локальный, не выставляйте его в интернет.
4. Выберите диагностику; если компоненты отсутствуют, выполните указанные в отчёте действия. Для первой установки START_CHESS_AI.bat может создать окружение и собрать ядро.

| Компонент | Назначение |
|---|---|
| Chess Core | Легальные ходы, C++ поиск, UCI и bridge |
| Chess AI Lab | Управление PPO, эксперименты, метрики, Evaluation и модели |
| Tactical Trainer | Тактическое обучение, Mastery, Optimization, Scaling |
| Multi-Engine Lab | Локальные партии ChessNet и внешних UCI-движков |
| Vision Bot / Bot Lab | Проверки в локальных и явно разрешённых компьютерных средах |
| Intelligence Benchmark | Независимое сравнение checkpoint |

## Обновление без потери прогресса

**[Инструкция v0.9.6](docs/RELEASE_0.9.6.md)**. Для существующей Git-установки предпочтителен git pull --ff-only после остановки процессов и проверки git status. Не удаляйте runs/, models/, tactical_experiments/, локальные настройки, контрольные выборки и CUDA-окружение.

Если идёт Tactical/Scaling эксперимент, старый бинарник C++ имеет зафиксированный SHA-256. Не пересобирайте и не заменяйте его до окончания эксперимента; сборка новой версии выполняется отдельно или позже.

## Deep Search Engine 2.0

Для отдельной сборки на Windows запустите `scripts/BUILD_SEARCH_096_WINDOWS.bat`. Она создаёт build-search-096, не затрагивая прежний build. Опции UCI, измерения, A/B CLI и ограничения — [руководство Deep Search](docs/guides/DEEP_SEARCH.md).

## Intelligence Evaluation 2.0

Lab → Evaluation или START_EVALUATION_2.bat. Выбирайте модели Policy/Hybrid, C++ Core и установленные Stockfish/Lc0. Начинайте с режима «Только позиции V5» (28 диагностических заданий, 8 категорий). Парные матчи учитывают смену цветов; нарушенные лимиты и незавершённые пары не входят в рейтинг. Веса не меняются. [Методика, CLI, аудит и финальный набор](docs/EVALUATION_V2.md).

## Диагностика и восстановление

Используйте выбранный в config/python_path.txt интерпретатор из корня проекта:

```powershell
python -m tools.doctor
python -m tools.doctor --cuda-probe
python -m tools.integrity audit --output model_integrity.json
python -m tools.integrity audit --compare model_integrity.json
python -m tools.integrity recover --run runs/<ID>
python -m tools.integrity recover --run runs/<ID> --apply
```

CUDA-проба и проверка моделей выполняются при остановленном обучении. Audit не изменяет веса. Recovery по умолчанию — просмотр; при --apply исходные байты журналов сохраняются в SHA-256-проверенных gzip-копиях. Невосстановимые данные не выдумываются. Повреждённый checkpoint не заменяется автоматически.

PPO, тактические тренеры и Evaluation используют общий OS-lock установки. Остановка процесса освобождает блокировку; файл блокировки удалять нельзя. Старые версии не используют этот протокол. Safe resume сохраняет Python, NumPy, Torch CPU и CUDA RNG; у старых checkpoint состояние RNG отсутствует, но веса и optimizer остаются совместимы.

## Разработка и качество

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
ctest --test-dir build -C Release --output-on-failure
python -m pytest -q tests external_core
```

CI проверяет Windows/Linux CPU, JavaScript и Playwright. Физическая Windows/CUDA требует отдельной проверки. Падение loss, заполнение VRAM и повышение validation accuracy не доказывают рост силы — используйте Holdout Evaluation.

[Архитектура](docs/ARCHITECTURE.md) · [Дорожная карта](docs/ROADMAP.md) · [История](CHANGELOG.md) · [Методика PPO](docs/SELFPLAY_METHOD.md) · [Neural Scaling](docs/guides/NEURAL_SCALING.md) · [Модели](external_core/MODEL_REGISTRY.md) · [Историческая версия README](docs/archive/README_PRE_0.9.4.md)

Проект предназначен для обучения и игры в разрешённых окружениях. Не используйте систему для скрытого управления человеческими аккаунтами на соревновательных шахматных сайтах.

**Автор:** Kufik (Onmaynec) · [@Onmaynec](https://github.com/Onmaynec)
