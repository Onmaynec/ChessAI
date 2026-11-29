# ChessAI v0.9.8 — Neural Search Revolution

Экспериментальный MCTS/PUCT над текущими checkpoint ChessNet, batched CPU/CUDA inference, история и повторное использование дерева, отдельный launcher, новый участник Evaluation 2.0 и Benchmark V5. [Запуск и ограничения](NEURAL_MCTS.md).

## Безопасное обновление с 0.9.7

1. Остановите вычислительные процессы. Сохраните независимую копию runs/, models/, tactical_experiments/, data_factory/, config/, закрытых наборов, отчётов и бинарников.
2. Для чистой Git-установки: `git status --short`, затем `git pull --ff-only origin main`. Не применяйте git clean/reset --hard.
3. ZIP update применяется к v0.9.7 (d2e028e). Распакуйте архив вне установки, проверьте SHA256SUMS и запустите dry-run:

        py -3 apply_update.py --target "D:\Path\ChessAI"

   При успешном preview повторите с --apply. Изменённые локальные исходники не перезаписываются; исходники копируются в backup.
4. Не пересобирайте текущий frozen engine. Для MCTS создайте отдельный build-search-098 через scripts/BUILD_CURRENT_CORE_WINDOWS.bat. Старый engine работает в режиме replay. Data Factory launcher сохраняет предпочтение 0.9.7/0.9.6; для resume всегда выбирайте прежний teacher SHA.
5. START_CHESSAI.bat → C; либо Evaluation → Neural MCTS. Проверка read-only, CUDA-среду не переустанавливайте.

CI проверяет CPU на Windows и Linux, Python/C++/JS/Playwright, совместимость обновления. Это экспериментальная версия, не гарантия прироста Elo. PPO, Data Factory, frozen Scaling и Qt остаются без изменения.
