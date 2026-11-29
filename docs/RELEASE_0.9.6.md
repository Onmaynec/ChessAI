# ChessAI v0.9.6 — Deep Search Engine 2.0

Асинхронный UCI, управление временем, SEE, aspiration windows, LMR, persistent TT и history, дополнительные позиционные признаки, ускорение native legal generation. Экспериментальные `Use Null Move=false` и `Threads=1` по умолчанию. A/B двух отдельно собранных C++ Core. [Методика и ограничения](guides/DEEP_SEARCH.md).

## Обновление с 0.9.5

1. Остановите вычислительные процессы, сделайте независимые резервные копии runs/, models/, tactical_experiments/, config/, benchmark/suite_v4.json, закрытых наборов, benchmark_reports/ и бинарников. Не удаляйте CUDA-окружение.
2. В чистой Git-установке проверьте git status --short, затем git pull --ff-only origin main. Не выполняйте git clean/reset --hard.
3. Для ZIP-установки с 0.9.5 (main a1fa14e) распакуйте update.zip вне установки и выполните dry-run:

        py -3 apply_update.py --target "D:\Path\ChessAI"

   Затем добавьте --apply, если проверка проходит. Пакет не заменяет локальные данные и сборки, проверяет SHA-256 и защищает изменённые исходники.
4. **Если Scaling/Tactical использует замороженный старый exe, не запускайте пересборку прежнего build/.** Запустите scripts/BUILD_SEARCH_096_WINDOWS.bat после остановки обучения. Новый exe находится в build-search-096/Release/chessai.exe (при single-config генераторе — build-search-096/chessai.exe). Старый build/Release/chessai.exe остаётся доступным для resume и A/B.
5. Сравните отдельные ядра через benchmark.search_ab и benchmark.arena. После окончания замороженных экспериментов разрешается обычная пересборка ядра для Lab. Прежние START_*.bat и API сохранены.
6. Проверьте tools.doctor и tools.integrity audit, убедитесь, что итерация/checkpoint/optimizer прежние. Не копируйте новый exe поверх замороженного.

Никаких изменений схем PPO, checkpoint, кодировки ChessNet, frozen datasets и Qt-ветки. Активация новой сборки может изменить игровые решения Hybrid; прежняя сборка для воспроизводимости обязательна. Доказанного прироста Elo пока нет: A/B диагностический, требуется большой парный матч. Комплекты исходников и обновления публикуются только после Windows/Linux CI; пререлиз до физической CUDA/Stockfish/Lc0 проверки.
