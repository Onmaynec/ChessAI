#include "chess.hpp"
#include "search.hpp"
#include <algorithm>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>
using namespace chess;
namespace {
int assertions=0;
void check(bool c,const std::string& what){++assertions;if(!c)throw std::runtime_error("FAIL: "+what);}
void perft_case(const std::string& fen,std::vector<uint64_t> counts) {
    auto p=parse_fen(fen);
    for(size_t i=0;i<counts.size();++i){auto n=perft(p,int(i+1));check(n==counts[i],"perft depth="+std::to_string(i+1)+" FEN="+fen+" expected="+std::to_string(counts[i])+" got="+std::to_string(n));}
}
bool has(const Position& p,const std::string& move){for(const Move& m:legal_moves(p))if(uci(m)==move)return true;return false;}
void invalid(const std::string& fen){bool threw=false;try{parse_fen(fen);}catch(const std::exception&){threw=true;}check(threw,"invalid FEN must throw: "+fen);}
}
int main(){
    try {
        perft_case(std::string(START_FEN),{20,400,8902,197281,4865609});
        perft_case("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",{48,2039,97862});
        perft_case("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1",{14,191,2812,43238});
        perft_case("rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8",{44,1486,62379});
        auto p=parse_fen(std::string(START_FEN));
        check(to_fen(p)==START_FEN,"starting FEN round-trip");
        check(!apply_uci(p,"e2e5"),"illegal move rejected");
        check(apply_uci(p,"e2e4"),"e2e4 legal");
        check(p.en_passant==text_to_square("e3"),"double pawn creates en-passant target");
        check(p.halfmove==0 && p.turn==-1,"pawn clock/turn");
        check(to_fen(parse_fen(to_fen(p)))==to_fen(p),"FEN after move round-trip");
        check(apply_uci(p,"e7e5"),"e7e5 legal");
        check(p.fullmove==2,"fullmove advances after black");
        auto ep=parse_fen("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1");
        check(has(ep,"e5d6"),"en passant legal");
        check(apply_uci(ep,"e5d6"),"en passant executed");
        check(ep.board[text_to_square("d5")]==EMPTY && ep.board[text_to_square("d6")]==PAWN,"en passant pawn removed");
        auto pin=parse_fen("4r1k1/8/8/3pP3/8/8/8/4K3 w - d6 0 1");
        check(!has(pin,"e5d6"),"pinned en passant is illegal");
        auto castle=parse_fen("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1");
        check(has(castle,"e1g1") && has(castle,"e1c1"),"both castlings legal");
        check(apply_uci(castle,"e1g1"),"castle executed");
        check(castle.board[6]==KING && castle.board[5]==ROOK && castle.board[7]==EMPTY,"castling rook moves");
        check((castle.castle & 3)==0,"castling rights cleared");
        auto danger=parse_fen("4kr2/8/8/8/8/8/8/4K2R w K - 0 1");
        check(!has(danger,"e1g1"),"cannot castle through check");
        auto promo=parse_fen("4k3/P7/8/8/8/8/8/4K3 w - - 0 1");
        for(const auto& s:{"a7a8q","a7a8r","a7a8b","a7a8n"})check(has(promo,s),std::string("promotion ")+s);
        check(apply_uci(promo,"a7a8n") && promo.board[text_to_square("a8")]==KNIGHT,"knight underpromotion");
        auto mate=parse_fen("7k/6Q1/6K1/8/8/8/8/8 b - - 0 1");
        check(outcome(mate,{}).reason=="checkmate" && outcome(mate,{}).result=="1-0","checkmate status");
        auto stale=parse_fen("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1");
        check(outcome(stale,{}).reason=="stalemate","stalemate status");
        check(insufficient_material(parse_fen("4k3/8/8/8/8/8/8/4K3 w - - 0 1")),"K vs K is dead");
        check(!insufficient_material(parse_fen("4k3/8/8/8/8/8/8/3QK3 w - - 0 1")),"KQ vs K is not dead");
        Position repeat=parse_fen(std::string(START_FEN));
        std::vector<std::string> keys{repetition_key(repeat)};
        for(int i=0;i<2;++i)for(const auto& s:{"g1f3","g8f6","f3g1","f6g8"}){
            check(apply_uci(repeat,s),std::string("repeat sequence move ")+s);
            keys.push_back(repetition_key(repeat));
        }
        check(outcome(repeat,keys).reason=="threefold_repetition_claimed","threefold claim policy");
        invalid("xnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1");
        invalid("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0");
        invalid("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR z KQkq - 0 1");
        invalid("4k3/8/8/4P3/8/8/8/4K3 w - d6 0 1");
        invalid("4k3/8/8/8/8/8/4R3/4K3 w - - 0 1");
        auto capture_rook=parse_fen("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1");
        check(apply_uci(capture_rook,"a1a8"),"corner rook capture legal");
        check((capture_rook.castle&10)==0,"corner capture clears both rook castling rights");
        auto fifty=parse_fen("r3k3/8/8/8/8/8/8/R3K3 w - - 100 1");
        check(outcome(fifty,{}).reason=="50_move_rule_claimed","50-move claim policy");
        auto seventyfive=parse_fen("r3k3/8/8/8/8/8/8/R3K3 w - - 150 1");
        check(outcome(seventyfive,{}).reason=="75_move_rule","75-move auto draw");
        auto best=search_baseline(parse_fen(std::string(START_FEN)),2);
        check(best.best.has_value(),"baseline search returns a move");
        check(has(parse_fen(std::string(START_FEN)),uci(*best.best)),"baseline chooses legal move");
        SearchLimits limits;limits.depth=2;limits.hash_mb=1;
        const auto root=parse_fen(std::string(START_FEN));
        const auto deep=search_deep(root,limits);
        check(deep.best.has_value()&&has(root,uci(*deep.best)),"deep search returns legal move");
        check(deep.completed_depth==2&&deep.nodes>=deep.qnodes&&deep.qnodes>0,"completed depth and qnodes");
        check(!deep.pv.empty()&&deep.pv.front()==*deep.best,"PV starts with chosen move");
        auto replay=root;
        for(const auto& move:deep.pv)check(apply_uci(replay,uci(move)),"PV move legal");
        check(to_fen(root)==START_FEN,"search does not mutate input");
        auto terminal=search_deep(mate,limits);
        check(!terminal.best&&terminal.score_cp==-30000,"mate terminal score");
        check(!search_deep(stale,limits).best&&search_deep(stale,limits).score_cp==0,"stalemate terminal");
        auto mate_one=parse_fen("7k/8/5KQ1/8/8/8/8/8 w - - 0 1");
        auto forced=search_deep(mate_one,limits);
        check(forced.best.has_value()&&forced.score_cp==29999,"mate in one score");
        auto mpos=make_move(mate_one,*forced.best);
        check(outcome(mpos,{}).reason=="checkmate","mate in one found");
        auto mate_two=parse_fen("k7/8/8/K7/8/8/8/3Q4 w - - 0 1");
        auto mate_limits=limits;mate_limits.depth=3;
        auto forced_two=search_deep(mate_two,mate_limits);
        check(forced_two.best.has_value()&&forced_two.score_cp==29997,"mate in two score");
        auto poisoned=parse_fen("3r2k1/8/8/3p4/8/8/8/3Q2K1 w - - 0 1");
        auto one_ply=limits;one_ply.depth=1;
        auto safe=search_deep(poisoned,one_ply);
        check(safe.best.has_value()&&uci(*safe.best)!="d1d5","quiescence avoids poisoned pawn");
        auto budget=limits;budget.depth=8;budget.nodes=1;
        auto stopped=search_deep(root,budget);
        check(stopped.stopped&&stopped.nodes<=1&&stopped.completed_depth==0&&stopped.best.has_value(),"legal emergency move at node limit");
        budget.nodes=100;
        stopped=search_deep(root,budget);
        check(stopped.nodes<=100&&stopped.stopped&&stopped.completed_depth>=1,"node budget preserves completed result");
        auto nohash=limits;nohash.hash_mb=0;
        check(search_deep(root,nohash).score_cp==deep.score_cp,"hash on/off fixed-depth score");
        check(!search_deep(fifty,limits).best,"fifty move claim at root");
        std::vector<std::string> before(keys.begin(),keys.end()-1);
        check(!search_deep(repeat,limits,before).best,"threefold repetition at root");
        auto black_eval=parse_fen("7k/8/8/8/8/8/4q3/K7 b - - 0 1");
        check(evaluate_deep(black_eval)>500,"evaluation side to move");
        perft_case("r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1",{6,264,9467});
        const auto move_named=[](const Position& pos,const std::string& name){
            for(const auto& move:legal_moves(pos))if(uci(move)==name)return move;
            throw std::runtime_error("Missing SEE fixture move: "+name);
        };
        check(static_exchange(poisoned,move_named(poisoned,"d1d5"))<0,"SEE poisoned queen capture");
        auto freequeen=parse_fen("4k3/8/8/3q4/8/8/8/3R2K1 w - - 0 1");
        check(static_exchange(freequeen,move_named(freequeen,"d1d5"))>=900,"SEE free queen");
        auto epsee=parse_fen("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1");
        check(static_exchange(epsee,move_named(epsee,"e5d6"))==100,"SEE en passant");
        auto promo_see=parse_fen("4k3/P7/8/8/8/8/8/4K3 w - - 0 1");
        check(static_exchange(promo_see,move_named(promo_see,"a7a8q"))>0,"SEE promotion gain");
        const auto shortclock=allocate_time(8,1000,30,20), normalclock=allocate_time(60000,1000,30,20);
        check(shortclock.soft_ms==1&&shortclock.hard_ms==1,"clock under overhead bounded");
        check(normalclock.soft_ms>0&&normalclock.soft_ms<=normalclock.hard_ms&&normalclock.hard_ms<=59980,"clock reserve");
        SearchSession session;
        SearchLimits full=limits;full.depth=4;full.lmr=false;full.aspiration=false;
        const auto first=session.search(root,full);
        const auto reused=session.search(root,full);
        check(reused.tt_hits>0&&reused.best.has_value(),"persistent search table reuse");
        session.clear();
        full.aspiration=true;
        const auto aspirated=session.search(root,full);
        check(first.score_cp==aspirated.score_cp,"aspiration agrees with full window");
        full.root_moves={move_named(root,"a2a3")};
        auto restricted=session.search(root,full);
        check(restricted.best&&uci(*restricted.best)=="a2a3","root move restriction");
        full.root_moves.clear();
        auto unrestricted=session.search(root,full);
        check(unrestricted.best&&unrestricted.score_cp==first.score_cp,"root restriction cannot poison full search");
        full.threads=3; full.nodes=600;full.depth=12;
        auto parallel=session.search(root,full);
        check(parallel.best&&parallel.nodes<=600&&parallel.completed_depth>=1,"parallel shared node budget");
        replay=root;for(const auto& m:parallel.pv)check(apply_uci(replay,uci(m)),"parallel PV legal");
        std::atomic_bool cancel{true};
        auto cancelled=session.search(root,full,{},&cancel);
        check(cancelled.best&&cancelled.stopped&&cancelled.stop_reason=="stop"&&cancelled.nodes==0,"pre-cancel returns legal emergency move");
        SearchLimits selective=limits;selective.depth=5;selective.null_move=true;
        const auto reduced=search_deep(root,selective);
        check(reduced.best&&reduced.lmr_reductions>0,"late move reduction exercised");
        auto ending=parse_fen("8/8/8/2k5/8/3K4/2P5/8 w - - 0 1");
        check(search_deep(ending,selective).null_probes==0,"null move guarded in pawn ending");
        selective.depth=4;
        check(search_deep(parse_fen("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 94 1"),selective).null_probes==0,"null move guarded near draw");
        std::cout<<"PASS: "<<assertions<<" assertions across perft, move legality, FEN, draws, baseline.\n";
        return 0;
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
