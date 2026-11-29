#pragma once
#include "chess.hpp"
#include <atomic>
#include <cstdint>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <vector>

namespace chess {
struct SearchResult {
    std::optional<Move> best;
    int score_cp=0;
    uint64_t nodes=0;
    int completed_depth=0;
    uint64_t qnodes=0, tt_hits=0;
    uint64_t elapsed_ms=0;
    bool stopped=false;
    std::vector<Move> pv;
    uint64_t tt_cutoffs=0, aspiration_researches=0, lmr_reductions=0,
             lmr_researches=0, null_probes=0, null_cutoffs=0, see_calls=0;
    unsigned hashfull=0;       // occupancy sample per mille, not hit rate
    std::string stop_reason;
};
// Deterministic, hand-crafted alpha-beta BASELINE. No neural network in v0.1.0.
SearchResult search_baseline(const Position& position, int depth);

struct SearchLimits {
    int depth=3;             // maximum completed depth, 1..24
    uint64_t nodes=0;        // 0 = no node limit (shared across workers)
    uint64_t movetime_ms=0;  // hard search deadline; 0 = no wall-clock limit
    unsigned hash_mb=16;     // total bounded table memory across workers
    bool quiescence=true;
    uint64_t softtime_ms=0;  // stop after a completed iteration
    unsigned threads=1;     // opt-in isolated root split, 1..8
    bool aspiration=true, see=true, lmr=true, null_move=false, positional=true;
    std::vector<Move> root_moves; // empty = all legal root moves
};
struct TimeBudget { uint64_t soft_ms=0, hard_ms=0; };
TimeBudget allocate_time(uint64_t remaining_ms,uint64_t increment_ms,
                         unsigned moves_to_go=30,unsigned overhead_ms=20);

// The exchange estimate uses legal recaptures with least-valued attackers.
// For ordering only: not a proof that a sacrifice is unsound.
int static_exchange(const Position& position,const Move& move);

using SearchProgress = std::function<void(const SearchResult&)>;

// Persistent, non-concurrent session. Tables are invalidated when search options
// change, and reset on new game. Separate workers never share mutable TT entries.
class SearchSession {
    struct Impl;
    std::unique_ptr<Impl> impl;
public:
    SearchSession();
    ~SearchSession();
    SearchSession(const SearchSession&)=delete;
    SearchSession& operator=(const SearchSession&)=delete;
    void prepare(const SearchLimits& limits);
    void clear();
    SearchResult search(const Position& position,const SearchLimits& limits={},
                        const std::vector<std::string>& prior_keys={},
                        const std::atomic_bool* stop=nullptr,SearchProgress progress={});
};

// prior_keys excludes current position; use chess::repetition_key strings.
SearchResult search_deep(const Position& position, const SearchLimits& limits={},
                         const std::vector<std::string>& prior_keys={},
                         const std::atomic_bool* stop=nullptr,SearchProgress progress={});
int evaluate_deep(const Position& position);
}
