# Deep Search Engine 2.0 — v0.9.6

UCI и local interactive используют собственный C++20 поиск; legacy search_baseline остаётся для прежнего teacherdata. Bridge, encoding, PPO и checkpoint без изменений. Гибрид оценивает дочерние FEN через UCI, клиент ждёт bestmove перед отправкой следующей позиции. Независимые FEN начинают новый UCI game, что совместимо с v0.9.5 и замороженными экспериментами.

## Алгоритм и предохранители

- Iterative deepening 1..24, negamax alpha-beta/PVS, aspiration windows с расширением после fail-low/high.
- TT 0..256 MiB (16 по умолчанию), 4-way clusters с заменой по глубине и возрасту. Persistent на уровне UCI session; newgame, Clear Hash и смена параметров сбрасывают. Bounds используют доску, halfmove и обратимую историю; при несовпадении истории запись служит лишь подсказкой хода. Mate-distance normalization. Ограниченный searchmoves не записывает границы всего корня.
- SEE: цепочка легальных разменов с наименее ценной атакующей фигурой, en passant и превращениями; учитывает связки и безопасность короля. Это эвристика сортировки, не основание отсекать жертвы. TT move, хорошие взятия, killers, history gravity с malus и decay, проигрышные взятия.
- LMR только для поздних тихих ходов в не-PV узлах, не в шахе и вне опасности повторения/50 ходов; после превышения alpha — полный re-search. Это селективный, а не исчерпывающий поиск.
- Null move (эксперимент, выключен): запрещён в шахе, в низком материале, около повторов/50 ходов, PV и матовых окнах; синтетическая ветвь не пишет реальные TT/историю, cutoff перепроверяется реальным поиском. Не гарантирует отсутствия zugzwang.
- Quiescence: взятия и превращения, все легальные ответы на шах; лимиты цепочек с отменой незавершённой итерации, без stand-pat в шахе. При остановке последняя завершённая глубина; если она нулевая — легальный аварийный ход.
- Эвристическая статическая оценка: материал/мобильность, центр, развитие, пара слонов, пешечная структура и блокада проходных, вертикали ладей, безопасность короля и эндшпиль. Мат/пат проверяются до ничьей. История реальных ходов передаётся через position ... moves, FEN сам по себе её не восстанавливает.
- Experimental Threads=2..8: изолированные корневые partitions и разделённая TT, общий атомарный узловой лимит и deadline. Только полная общая итерация публикуется. Может быть медленнее одного потока; по умолчанию 1.
- Move generation: собственный король найден один раз на позицию, после каждого псевдолегального хода проверяются атаки. Порядок публичных legal_moves сохранён.

## UCI

Запустите chessai uci. Сначала uci и isready, затем position startpos или position fen ... [moves ...].

| Команда | Поведение |
|---|---|
| go depth 5 / go nodes 10000 / go movetime 500 | Ограничение глубины, узлов или миллисекунд |
| go wtime 60000 btime 60000 winc 1000 binc 1000 movestogo 30 | Мягкое завершение итерации; жёсткий бюджет с reserve Move Overhead |
| go infinite | Поток поиска, isready отвечает, bestmove только после stop |
| stop | Отмена и завершение ровно одного текущего запроса |
| go depth 4 searchmoves e2e4 d2d4 | Только указанные легальные корневые ходы |
| ucinewgame / setoption name Clear Hash | Сброс таблицы/history |

Не отправляйте следующую позицию или quit до bestmove, если нужен завершённый поиск. quit/EOF отменяют и ждут worker. Ponder и go mate не реализованы, ошибки объявляются через info string Error; отвергнутая position не использует прежнюю доску. Depth cap 24 и safety cap сохраняются даже при infinite. Wall-clock budget не real-time гарантия ОС. `score cp` сохраняет прежний матовый sentinel +/- (30000 - полуходы). Телеметрия: depth, nodes, time, nps, qnodes, tthits, ttcutoffs, hashfull (‰ заполнения), aspiration, lmr, lmrresearch, nullprobes, nullcutoffs, seecalls, pv, stopreason. PV только легальных ходов; TT cutoff может сократить PV. При нулевой глубине score — статическая оценка, не завершённое доказательство.

Опции: Hash (0–256), Threads (1–8), Move Overhead (0–500 ms), Use LMR, Use SEE, Use Aspiration, Positional Eval (true), Use Null Move (false), Clear Hash.

## Воспроизводимое A/B

Не трогайте зафиксированный SHA-256 старого build/chessai.exe. Соберите отдельно через scripts/BUILD_SEARCH_096_WINDOWS.bat или CMake -S . -B build-search-096 -DCMAKE_BUILD_TYPE=Release; cmake --build build-search-096 --config Release.

Для примеров ниже пути Windows с Visual Studio; Linux — отдельные build/chessai и build-search-096/chessai.

```powershell
python -m benchmark.search_ab --baseline build/Release/chessai.exe --candidate build-search-096/Release/chessai.exe --depth 4 --nodes 10000 --repeats 3 --output benchmark_reports/search_ab_096.json
python -m benchmark.arena --engine build-search-096/Release/chessai.exe --agent old=core:build/Release/chessai.exe --agent new=core:build-search-096/Release/chessai.exe --pairs 10 --move-ms 500 --max-plies 240 --device cpu --skip-audit --output benchmark_reports/evaluation_v2/arena_ab_096
```

A/B сохраняет обе SHA-256, UCI options, FEN, лимиты и легальность PV; последовательный запуск с чередованием порядка и newgame перед сравнением. На fixed depth сравнивайте время/узлы, на fixed nodes — достигнутую глубину; различная оценка и селективность усложняют содержательное сравнение узлов. Арена сохраняет пары, цвета, seed, результаты, нарушения лимита; незавершённые/нечистые пары исключаются. --core-threads изменяет экспериментальный параметр; результаты с разными budget/thread/hash несопоставимы. Арена не запускает произвольные пути через Web API. CLI core:PATH предназначен только для доверенных локальных exe.

Это проверка эффективности, не доказательство Elo. Для силы требуются достаточное число полных пар, фиксированный hardware/binary/options, независимые дебюты и доверительный интервал. Отдельно проверьте физическую Windows, CUDA (для Hybrid), Stockfish/Lc0 и выключенные по умолчанию эксперименты.

## Локальная проверка кандидата 0.9.6

CPU Linux, release-сборки 0.9.5 (a1fa14e) и 0.9.6, Hash 64 MiB, один поток, null move выключен, 6 FEN × 3 повтора × 2 режима × 2 ядра (72 поиска). Все возвращённые PV проверены C++ bridge; мат в два найден обеими версиями.

| Режим | 0.9.5 | 0.9.6 |
|---|---:|---:|
| Depth 4: суммарные узлы (18 поисков на ядро) | 287943 | 227619 |
| Depth 4: медианное внешнее время | 29,77 мс | 7,465 мс |
| Nodes 10000: средняя завершённая глубина | 3,50 | 3,83 |
| Nodes 10000: медианное внешнее время | 45,69 мс | 26,46 мс |

Старт 3.83 по средней глубине fixed depth связан с ранним доказанным матом. Время зависит от железа, сборки и нагрузки; это измерение, не универсальное ускорение. На узловом лимите мат завершает поиск раньше. В 6 партиях (3 парных дебюта, 100 мс/ход, max 100 полуходов, seed 9102026) 0.9.6: 3 победы, 0 поражений, 3 незавершённые, без нарушений бюджета/fallback. Полных пар нет — paired score и CI отсутствуют, вывод о рейтинге недопустим. Публичный V5 выполнен для обоих ядер. CI повторяет краткий fixed-depth/node A/B с отдельной авторитетной Git-сборкой v0.9.5.
