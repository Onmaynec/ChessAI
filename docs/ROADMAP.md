# Дорожная карта ChessAI

Текущая версия: **0.9.6 — Deep Search Engine 2.0**. Реализованы асинхронный UCI, time management, TT/history, aspiration, LMR, SEE и A/B для двух бинарников. Null move и root split экспериментальны. Физическая Windows/CUDA и внешние движки проверяются отдельно. Следующие версии — план, не реализованные возможности.

| Версия | Цель |
|---|---|
| 0.9.7 | Neural Data Factory: воспроизводимые наборы, параллельная подготовка, проверка утечек |
| 0.9.8 | Neural Search Revolution: экспериментальный MCTS/PUCT, пакетная оценка листьев |
| 0.9.9 | Self-Play Evolution: search-guided trainer, отдельный совместимый PPO |
| 0.10.0 | Vision Bot Reborn: Qt Quick только после функционального паритета |
| 0.11.0 | Compute & Performance: измеряемый CPU/CUDA throughput |
| 0.12.0 | ChessNet Evolution: сравнение архитектур, отдельные версии кодировщика |
| 0.13.0 | Strategic Intelligence: дебюты, стратегия, эндшпили |
| 0.14.0 | Autonomous Research: планирование экспериментов и проверка кандидатов |
| 1.0.0 | Стабильный релиз с документированными проверками |

Инварианты: checkpoint и optimizer не теряются, evaluation независима от обучения, внешние движки не подменяют измерение силы ChessNet. Ни одна версия не принимается только по loss или загрузке GPU.
