# Neural Search Revolution — 0.9.8 (experimental)

## Запуск

Остановите обучение. Windows: `START_CHESSAI.bat → C` либо `START_NEURAL_MCTS.bat`. Выберите путь к существующему checkpoint, simulations, batch и FEN. Для современного native fork рекомендуется отдельная сборка `scripts/BUILD_CURRENT_CORE_WINDOWS.bat` (build-search-098); текущие frozen exe не пересобираются. Старый bridge распознаётся автоматически, использует полный replay.

CLI (Linux, замените пути на свои):

```bash
python -m neural.mcts analyze --engine build/chessai --checkpoint models/neural_best.pt --device auto --simulations 256 --batch-size 16 --max-nodes 4096
python -m neural.mcts analyze --engine build/chessai --checkpoint models/neural_best.pt --moves e2e4 e7e5 --simulations 128 --movetime 1000
python -m neural.mcts uci --engine build/chessai --checkpoint models/neural_best.pt --device auto
```

UCI предназначен для экспериментального анализа: `uci`, `isready`, `position startpos|fen … [moves …]`, `setoption name Simulations value N`, `go nodes N` (N = симуляции), `go movetime N`, `go infinite`, `stop`, `ucinewgame`, `quit`. Clock/depth/searchmoves пока не поддержаны. `go infinite` ждёт stop даже при достижении safety cap/доказательства. Neural value не переводится в CP или mate distance.

## Как устроено

- Policy logits маскируются легальными действиями, нормализуются; небольшой равномерный floor не позволяет полностью исключить легальный ход. Value всегда от стороны хода.
- PUCT: Q + cpuct × P × sqrt(Nparent)/(1+Nchild). Для нового ребёнка FPU = value родителя − 0.2 с ограничением −1; pending reservations уменьшают повторный выбор того же листа. Несколько различных листьев обрабатываются одним forward; знак value меняется при каждом подъёме.
- Все дети корня создаются до основного поиска: гарантированно обнаруживается доступный мат в один. Доказательство win/draw/loss распространяется только по нативным terminal outcomes, не по предсказанию. При отсутствии визитов выбирается легальный ход по prior, если нет доказательства.
- Дерево не объединяет позиции с различной историей. Re-root сохраняет только подтверждённое поддерево; новая партия, другая исходная FEN/префикс или неизвестный путь сбрасывают дерево. Max nodes ограничивает число состояний, max depth — относительную глубину; это не лимит всех байтов памяти.
- Бюджет времени мягкий: восстановление истории, полный обзор корня и завершение текущего batch не прерываются. Stop не уничтожает частично вычисленный batch. Ошибка инференса сбрасывает session. Веса не меняются, checkpoint SHA проверяется.

## A/B в Lab

Evaluation → выбрать, например, Policy, Hybrid, Neural MCTS с **одним checkpoint**, и C++ Core. Neural MCTS требует зарегистрированный model ID, задаются simulations/batch/tree nodes. Evaluation предпочитает отдельную текущую сборку, если существует; иначе использует прежнюю build. Это не меняет пути тренировки. CLI:

```bash
python -m benchmark.arena --engine build/chessai --agent policy=policy:models/neural_best.pt --agent hybrid=hybrid:models/neural_best.pt --agent neural=mcts:models/neural_best.pt --agent core=core --pairs 6 --move-ms 1000 --mcts-simulations 256 --mcts-batch 16 --output benchmark_reports/evaluation_v2/arena_mcts
```

Отчёт содержит точные SHA, настройки и результаты V5; в каждой MCTS записи — фактические симуляции, посещения, nodes, reuse, batches, inference/elapsed ms, max batch, PV, priors, visits, proof, backend и stop reason. Мягкий бюджет общий, за превышение допуска исключается цветовая пара. Смешанный индекс не является Elo; незавершённые партии не превращаются в ничьи. Повторный запуск с фиксированными simulations на CPU лучше подходит для воспроизводимого сравнения batch size; различная группировка листьев меняет порядок дерева и выбор ходов, поэтому throughput не равен росту силы.

Сеть, encoding, PPO optimizer, checkpoints и журнал обучения не меняются. Физический CUDA-прогон и статистически достаточное сравнение на обученных checkpoint остаются условиями дальнейшего экспериментального подтверждения. Search-guided обучение относится к 0.9.9.


## Воспроизводимая диагностика пакетного поиска

```bash
python -m benchmark.mcts_ab --engine build/chessai --checkpoint models/neural_best.pt --output benchmark_reports/mcts_ab --simulations 128 --arena
```

Без --checkpoint создаётся отдельная **необученная** fixture (seed 98). Три начальные истории, batch sizes 1/8/16, фиксированное число симуляций, замер forward calls/leaf evals/median ms и повторное использование дерева. С --arena дополнительно запускаются V5 и 12 коротких партий четырёх режимов, один дебют с обменом цветов. Это smoke test, не статистическая оценка силы; незавершённые партии исключаются из рейтинга. CI сохраняет JSON-отчёты, не веса.

Локальная CPU-диагностика разработки (необученная ChessNet 8 channels/1 block, 3 истории, 64 simulations, 2 CPU threads): 195 оценок листьев на каждом batch size; forward calls 195 / 27 / 15, медианы 27.27 / 14.56 / 11.78 мс для batch 1 / 8 / 16. V5: Policy 9/28, Hybrid 23/28, MCTS 8/28, Core 26/28. Все 12 коротких партий остались unfinished, 1 цветовая пара исключена за over_budget Hybrid; рейтинга нет. Случайные веса и этот малый smoke test не подтверждают прирост силы.
