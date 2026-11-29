#include "chess.hpp"
#include "search.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <memory>
#include <optional>
#include <cstdint>
#include <exception>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <mutex>
#include <unordered_map>
#include <unordered_set>
#include <random>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#ifndef CHESSAI_VERSION
#define CHESSAI_VERSION "development"
#endif

using namespace chess;
namespace {
using Clock=std::chrono::steady_clock;
std::string join(const std::vector<std::string>& a,size_t start) {
    std::string s;
    for(size_t i=start;i<a.size();++i){if(!s.empty())s+=' ';s+=a[i];}
    return s;
}
int integer(const std::string& s,int min,int max,const std::string& label) {
    size_t used=0;int n=0;
    try{n=std::stoi(s,&used);}catch(...){throw std::invalid_argument("Bad " + label);}
    if(used!=s.size()||n<min||n>max)throw std::invalid_argument("Bad "+label);
    return n;
}
void help(){
    std::cout << "Chess AI Core v" CHESSAI_VERSION " (Deep Search; neural training in Python)\n\n"
              << "  chessai inspect [FEN]                 Board and legal moves\n"
              << "  chessai perft DEPTH [FEN]            Verify legal move generator\n"
              << "  chessai divide DEPTH [FEN]           Per-root-move perft counts\n"
              << "  chessai bench                       Reference perft + performance\n"
              << "  chessai search-bench DEPTH [FEN]    Baseline vs Deep Search at equal nominal depth\n"
              << "  chessai selfplay GAMES THREADS FILE [MAX_PLIES] [SEED]\n"
              << "                                      Generate JSONL game records\n"
              << "  chessai teacherdata SAMPLES DEPTH FILE [SEED]\n"
              << "                                      Export supervised positions\n"
              << "  chessai legal-json [FEN]            FEN and legal UCI actions as JSON\n"
              << "  chessai apply MOVE [FEN]            Apply a legal UCI move; print FEN\n"
              << "  chessai play [DEPTH]                Human vs deep search\n"
              << "  chessai uci                         Asynchronous Deep Search 2.0 UCI chess engine\n"
              << "  chessai bridge                      Persistent JSONL multi-game training interface\n";
}
void benchmark() {
    struct Case {const char* name;const char* fen;int depth;uint64_t expected;};
    const Case cases[]={
        {"startpos",START_FEN.data(),4,197281},
        {"kiwipete","r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",3,97862},
        {"position3","8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1",4,43238},
        {"position5","rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8",3,62379},
    };
    uint64_t total=0;double seconds=0;
    for(const auto& c:cases){
        auto p=parse_fen(c.fen);
        auto start=Clock::now();
        uint64_t nodes=perft(p,c.depth);
        double s=std::chrono::duration<double>(Clock::now()-start).count();
        total+=nodes;seconds+=s;
        std::cout<<c.name<<" depth="<<c.depth<<" nodes="<<nodes<<" expected="<<c.expected
                 <<" "<<(nodes==c.expected?"PASS":"FAIL")<<" time="<<std::fixed<<std::setprecision(3)<<s<<"s\n";
        if(nodes!=c.expected)throw std::runtime_error("Perft benchmark FAILED");
    }
    std::cout<<"Total nodes: "<<total<<" | total time: "<<std::fixed<<std::setprecision(3)<<seconds
             <<" s | measured nodes/sec: "<<uint64_t(total/std::max(seconds,1e-9))<<"\n";
}
struct Game {
    int id=0;unsigned long long seed=0;
    std::vector<std::string> moves;
    std::string end_fen,result="*",reason="max_plies";
};
Game selfplay(int id,uint64_t base_seed,int max_plies) {
    Game game;game.id=id;
    game.seed=base_seed+uint64_t(id)*0x9e3779b97f4a7c15ULL;
    std::mt19937_64 rng(game.seed);
    Position p=parse_fen(std::string(START_FEN));
    std::vector<std::string> keys;
    keys.push_back(repetition_key(p));
    for(int ply=0;ply<=max_plies;++ply) {
        Outcome end=outcome(p,keys);
        if(end.finished){game.result=end.result;game.reason=end.reason;break;}
        if(ply==max_plies)break;
        auto moves=legal_moves(p);
        std::uniform_int_distribution<size_t> choose(0,moves.size()-1);
        const Move m=moves[choose(rng)];
        game.moves.push_back(uci(m));
        p=make_move(p,m);
        keys.push_back(repetition_key(p));
    }
    game.end_fen=to_fen(p);
    return game;
}
std::string game_json(const Game& g) {
    std::ostringstream o;
    o<<"{\"game_id\":"<<g.id<<",\"seed\":"<<g.seed
      <<",\"start_fen\":\""<<START_FEN<<"\",\"policy\":\"random\""
      <<",\"result\":\""<<g.result<<"\",\"reason\":\""<<g.reason
      <<"\",\"plies\":"<<g.moves.size()<<",\"moves\":[";
    for(size_t i=0;i<g.moves.size();++i){if(i)o<<',';o<<'"'<<g.moves[i]<<'"';}
    o<<"],\"final_fen\":\""<<g.end_fen<<"\"}";
    return o.str();
}
void generate(int games,int threads,const std::string& path,int max_plies,uint64_t seed) {
    std::ofstream file(path,std::ios::out|std::ios::trunc);
    if(!file)throw std::runtime_error("Cannot open output file: "+path);
    auto start=Clock::now();
    std::mutex output_mutex;
    std::atomic<int> next{0},done{0};
    std::atomic<uint64_t> plies{0};
    std::vector<std::thread> workers;
    for(int t=0;t<std::min(games,threads);++t)workers.emplace_back([&]{
        while(true){int id=next.fetch_add(1);if(id>=games)break;
            auto game=selfplay(id,seed,max_plies);
            plies+=game.moves.size();
            auto line=game_json(game);
            {std::lock_guard<std::mutex> lock(output_mutex);file<<line<<'\n';}
            ++done;
        }
    });
    for(auto& w:workers)w.join();
    file.flush();
    if(!file)throw std::runtime_error("Write error: "+path);
    double seconds=std::chrono::duration<double>(Clock::now()-start).count();
    std::cout<<"Games: "<<done<<" | plies: "<<plies<<" | seconds: "<<std::fixed<<std::setprecision(3)
             <<seconds<<" | games/sec: "<<std::setprecision(2)<<games/std::max(seconds,1e-9)
             <<" | plies/sec: "<<plies/std::max(seconds,1e-9)<<"\nSaved: "<<path<<"\n";
    std::cout<<"NOTE: random policy, not a trained neural network; games reaching max_plies are UNFINISHED.\n";
}
void export_teacher(int count,int depth,const std::string& path,uint64_t seed) {
    std::ofstream file(path,std::ios::trunc);
    if(!file)throw std::runtime_error("Cannot open teacher dataset: "+path);
    std::mt19937_64 rng(seed);
    const auto base=parse_fen(std::string(START_FEN));
    int written=0,attempts=0;
    auto started=Clock::now();
    while(written<count && attempts<count*30){
        ++attempts;
        Position p=base;
        const int opening_plies=4+int(rng()%37);
        for(int j=0;j<opening_plies;++j){
            auto moves=legal_moves(p);
            if(moves.empty()||insufficient_material(p)||p.halfmove>=100)break;
            // Sample plausible positions as well as deliberately diverse ones.
            // A shallow baseline move is not a strong grandmaster teacher.
            if(j>3 && (rng()%4)!=0){
                const auto candidate=search_baseline(p,1);
                if(!candidate.best)break;
                p=make_move(p,*candidate.best);
            }else{
                p=make_move(p,moves[size_t(rng()%moves.size())]);
            }
        }
        if(legal_moves(p).empty() || insufficient_material(p) || p.halfmove>=100)continue;
        const auto prediction=search_baseline(p,depth);
        if(!prediction.best)continue;
        file<<"{\"fen\":\""<<to_fen(p)<<"\",\"best_move\":\""<<uci(*prediction.best)
            <<"\",\"score_cp\":"<<prediction.score_cp
            <<",\"teacher\":\"chessai_baseline_d"<<depth<<"\",\"sample_id\":"<<written
            <<",\"legal_moves\":[";
        auto legal=legal_moves(p);
        for(size_t k=0;k<legal.size();++k){if(k)file<<',';file<<'"'<<uci(legal[k])<<'"';}
        file<<"]}\n";
        ++written;
    }
    file.flush();
    if(!file)throw std::runtime_error("Teacher dataset write failure");
    if(written!=count)throw std::runtime_error("Could not generate enough valid positions");
    auto seconds=std::chrono::duration<double>(Clock::now()-started).count();
    std::cout<<"Teacher rows: "<<written<<" | depth: "<<depth<<" | seconds: "
             <<std::fixed<<std::setprecision(2)<<seconds<<" | saved: "<<path<<"\n"
             <<"WARNING: targets come from the WEAK built-in baseline, not Stockfish.\n";
}

// Persistent multi-game interface for batched neural self-play. A single C++
// process owns all boards; Python never needs to emulate chess rules.
struct BridgeGame {
    Position p=parse_fen(std::string(START_FEN));
    std::vector<std::string> keys{repetition_key(p)};
    int plies=0;
};
void emit_bridge(int id, const BridgeGame& g) {
    const Outcome end=outcome(g.p,g.keys);
    std::cout<<"{\"game_id\":"<<id<<",\"fen\":\""<<to_fen(g.p)
             <<"\",\"result\":\""<<end.result<<"\",\"reason\":\""<<end.reason
             <<"\",\"finished\":"<<(end.finished?"true":"false")
             <<",\"plies\":"<<g.plies<<",\"legal_moves\":[";
    if(!end.finished){
        auto legal=legal_moves(g.p);
        for(size_t i=0;i<legal.size();++i){if(i)std::cout<<',';std::cout<<'"'<<uci(legal[i])<<'"';}
    }
    std::cout<<"]}"<<std::endl;
}
void bridge() {
    std::unordered_map<int,BridgeGame> games;
    std::string command;
    while(std::getline(std::cin,command)) {
        try {
            std::istringstream in(command);
            std::string operation;int id=-1;
            if(!(in>>operation))continue;
            if(operation=="quit")break;
            if(!(in>>id) || id<0 || id>1000000)throw std::invalid_argument("invalid game_id");
            if(operation=="capabilities") {
                std::string extra;
                if(id!=0 || (in>>extra))throw std::invalid_argument("invalid capabilities request");
                std::cout<<"{\"game_id\":0,\"fork\":true,\"retain\":true}"<<std::endl;
            } else if(operation=="fork") {
                int source=-1;
                std::string move,extra;
                if(!(in>>source>>move) || (in>>extra) || games.count(id))
                    throw std::invalid_argument("invalid fork request");
                auto it=games.find(source);
                if(it==games.end() || outcome(it->second.p,it->second.keys).finished)
                    throw std::invalid_argument("invalid fork source");
                BridgeGame child=it->second;
                if(!apply_uci(child.p,move))throw std::invalid_argument("illegal fork move");
                child.keys.push_back(repetition_key(child.p));
                ++child.plies;
                games.emplace(id,std::move(child));
                emit_bridge(id,games.at(id));
            } else if(operation=="retain") {
                if(id!=0)throw std::invalid_argument("invalid retain control id");
                std::unordered_set<int> keep;
                std::string token;
                while(in>>token) {
                    int key=integer(token,0,1000000,"retain id");
                    if(!games.count(key))throw std::invalid_argument("unknown retained id");
                    keep.insert(key);
                }
                for(auto it=games.begin();it!=games.end();) {
                    if(!keep.count(it->first))it=games.erase(it);
                    else ++it;
                }
                std::cout<<"{\"game_id\":0,\"retained\":"<<games.size()<<"}"<<std::endl;
            } else if(operation=="new") {
                std::string rest;std::getline(in,rest);
                BridgeGame g;
                if(rest.find_first_not_of(" \t")!=std::string::npos){
                    g.p=parse_fen(rest.substr(rest.find_first_not_of(" \t")));
                    g.keys={repetition_key(g.p)};
                }
                games[id]=std::move(g);
                emit_bridge(id,games.at(id));
            } else if(operation=="step") {
                auto it=games.find(id);
                if(it==games.end())throw std::invalid_argument("unknown game_id");
                if(outcome(it->second.p,it->second.keys).finished)throw std::invalid_argument("game already over");
                std::string move,extra;
                if(!(in>>move) || (in>>extra))throw std::invalid_argument("expected one UCI move");
                if(!apply_uci(it->second.p,move))throw std::invalid_argument("illegal move");
                it->second.keys.push_back(repetition_key(it->second.p));
                ++it->second.plies;
                emit_bridge(id,it->second);
            } else if(operation=="state") {
                auto it=games.find(id);
                if(it==games.end())throw std::invalid_argument("unknown game_id");
                emit_bridge(id,it->second);
            } else if(operation=="drop") {
                games.erase(id);
                std::cout<<"{\"game_id\":"<<id<<",\"dropped\":true}"<<std::endl;
            } else throw std::invalid_argument("unknown bridge command");
        } catch(const std::exception& e) {
            // Errors are deliberately generic; no unescaped arbitrary strings in JSON.
            std::cerr<<"Bridge command error: "<<e.what()<<'\n';
            std::cout<<"{\"error\":\"invalid bridge command\"}"<<std::endl;
        }
    }
}

void interactive(int depth){
    Position p=parse_fen(std::string(START_FEN));std::string input;
    std::vector<std::string> keys{repetition_key(p)};
    std::cout<<"You are White. Enter UCI moves like e2e4, e7e8q, or 'quit'.\n";
    while(true){
        std::cout<<'\n'<<board_ascii(p);
        auto end=outcome(p,keys);
        if(end.finished){std::cout<<"Game over: "<<end.result<<" ("<<end.reason<<")\n";break;}
        if(p.turn==1){
            std::cout<<"Your move > "<<std::flush;
            if(!std::getline(std::cin,input)||input=="quit")break;
            if(input=="fen"){std::cout<<to_fen(p)<<'\n';continue;}
            if(input=="moves"){
                for(auto m:legal_moves(p))std::cout<<uci(m)<<' ';
                std::cout<<'\n';continue;
            }
            if(!apply_uci(p,input)){std::cout<<"Illegal move; use UCI coordinate notation.\n";continue;}
        }else{
            SearchLimits limits;limits.depth=depth;
            auto result=search_deep(p,limits);
            if(!result.best)break;
            std::cout<<"Baseline engine plays "<<uci(*result.best)<<" (score cp "<<result.score_cp<<")\n";
            p=make_move(p,*result.best);
        }
        keys.push_back(repetition_key(p));
    }
}
// One command reader and one search coordinator. Workers never access mutable
// session position/options; commands which mutate them first join the old job.
class UciSession {
    Position position=parse_fen(std::string(START_FEN));
    std::vector<std::string> prior;
    SearchLimits options;
    SearchSession cache;
    unsigned overhead=20;
    bool position_valid=true;
    std::thread worker;
    std::atomic_bool stop_requested{false};
    std::mutex output_mutex,wait_mutex;
    std::condition_variable wake;
    void out(const std::string& s){
        std::lock_guard<std::mutex> lock(output_mutex);
        std::cout<<s<<std::flush;
    }
    void info(const SearchResult& result){
        std::ostringstream o;
        // Keep the cp sentinel and field order consumed by historical Python
        // clients; mate scores remain +/- (30000 - plies).
        o<<"info depth "<<result.completed_depth<<" score cp "<<result.score_cp
         <<" nodes "<<result.nodes<<" time "<<result.elapsed_ms
         <<" nps "<<(result.nodes*1000/std::max<uint64_t>(1,result.elapsed_ms))
         <<" hashfull "<<result.hashfull<<" qnodes "<<result.qnodes<<" tthits "<<result.tt_hits
         <<" ttcutoffs "<<result.tt_cutoffs<<" aspiration "<<result.aspiration_researches
         <<" lmr "<<result.lmr_reductions<<" lmrresearch "<<result.lmr_researches
         <<" nullprobes "<<result.null_probes<<" nullcutoffs "<<result.null_cutoffs
         <<" seecalls "<<result.see_calls;
        if(!result.pv.empty()){
            o<<" pv";for(const auto& move:result.pv)o<<' '<<uci(move);
        }
        o<<'\n';out(o.str());
    }
    void stop(){
        stop_requested.store(true,std::memory_order_relaxed);
        // Synchronize notification with the waiter entering its predicate wait.
        {std::lock_guard<std::mutex> lock(wait_mutex);}
        wake.notify_all();
        if(worker.joinable())worker.join();
    }
    void set_option(std::istringstream& in){
        std::string token,name,value;
        if(!(in>>token)||token!="name")return;
        while(in>>token&&token!="value"){if(!name.empty())name+=' ';name+=token;}
        if(token=="value")std::getline(in>>std::ws,value);
        stop();
        try{
            auto next=options;
            if(name=="Hash")next.hash_mb=static_cast<unsigned>(integer(value,0,256,"Hash"));
            else if(name=="Threads")next.threads=static_cast<unsigned>(integer(value,1,8,"Threads"));
            else if(name=="Move Overhead"){overhead=static_cast<unsigned>(integer(value,0,500,"Move Overhead"));return;}
            else if(name=="Clear Hash"){cache.clear();return;}
            else if(name=="Use LMR"||name=="Use SEE"||name=="Use Aspiration"||
                    name=="Use Null Move"||name=="Positional Eval"){
                if(value!="true"&&value!="false")throw std::invalid_argument("Expected true/false");
                const bool on=value=="true";
                if(name=="Use LMR")next.lmr=on;
                else if(name=="Use SEE")next.see=on;
                else if(name=="Use Aspiration")next.aspiration=on;
                else if(name=="Use Null Move")next.null_move=on;
                else next.positional=on;
            }else return; // optional external UCI clients may send unknown options
            cache.prepare(next);options=next;
        }catch(const std::exception& ex){out(std::string("info string Error: ")+ex.what()+"\n");}
    }
    void set_position(std::istringstream& in){
        stop();
        position_valid=false;
        try{
            std::string first;
            if(!(in>>first))throw std::invalid_argument("Missing position");
            Position next;
            if(first=="startpos")next=parse_fen(std::string(START_FEN));
            else if(first=="fen"){
                std::string fen,part;
                for(int i=0;i<6;++i){if(!(in>>part))throw std::invalid_argument("Invalid position FEN");if(i)fen+=' ';fen+=part;}
                next=parse_fen(fen);
            }else throw std::invalid_argument("Expected startpos or fen");
            std::vector<std::string> keys;
            std::string marker;
            if(in>>marker){
                if(marker!="moves")throw std::invalid_argument("Expected moves");
                std::string m;
                while(in>>m){
                    auto previous=repetition_key(next);
                    if(!apply_uci(next,m))throw std::invalid_argument("Illegal move in position: "+m);
                    if(next.halfmove==0)keys.clear();else keys.push_back(previous);
                }
            }
            position=next;prior=std::move(keys);position_valid=true;
        }catch(const std::exception& ex){out(std::string("info string Error: ")+ex.what()+"\n");}
    }
    void go(std::istringstream& in){
        stop();
        if(!position_valid){out("info string Error: position rejected\nbestmove 0000\n");return;}
        SearchLimits limits=options;
        bool infinite=false,explicit_depth=false,clock=false;
        uint64_t wtime=0,btime=0,winc=0,binc=0,mtg=30;
        bool seen_wtime=false,seen_btime=false;
        std::vector<std::string> tokens;
        std::string token;
        while(in>>token)tokens.push_back(token);
        const auto legal=legal_moves(position);
        const auto keyword=[](const std::string& x){
            return x=="depth"||x=="nodes"||x=="movetime"||x=="wtime"||x=="btime"||
                   x=="winc"||x=="binc"||x=="movestogo"||x=="searchmoves"||x=="infinite"||x=="ponder"||x=="mate";
        };
        try{
            for(size_t i=0;i<tokens.size();++i){
                const auto& key=tokens[i];
                if(key=="infinite"){infinite=true;continue;}
                if(key=="searchmoves"){
                    size_t begin=i+1;
                    while(i+1<tokens.size()&&!keyword(tokens[i+1])){
                        const std::string& raw=tokens[++i];
                        auto move=std::find_if(legal.begin(),legal.end(),[&](const Move& m){return uci(m)==raw;});
                        if(move==legal.end())throw std::invalid_argument("Illegal searchmove: "+raw);
                        if(std::find(limits.root_moves.begin(),limits.root_moves.end(),*move)==limits.root_moves.end())
                            limits.root_moves.push_back(*move);
                    }
                    if(i<begin)throw std::invalid_argument("Empty searchmoves");
                    continue;
                }
                if(!keyword(key)||key=="ponder"||key=="mate")throw std::invalid_argument("Unsupported go option: "+key);
                if(i+1>=tokens.size())throw std::invalid_argument("Missing go value");
                const auto& raw=tokens[++i];
                if(raw.empty()||raw.find_first_not_of("0123456789")!=std::string::npos)
                    throw std::invalid_argument("Invalid go value");
                uint64_t n=std::stoull(raw);
                if(key=="depth"){limits.depth=static_cast<int>(std::clamp<uint64_t>(n,1,24));explicit_depth=true;}
                else if(key=="nodes")limits.nodes=std::max<uint64_t>(1,n);
                else if(key=="movetime")limits.movetime_ms=std::clamp<uint64_t>(n,1,3600000);
                else if(key=="wtime"){wtime=n;seen_wtime=true;clock=true;}
                else if(key=="btime"){btime=n;seen_btime=true;clock=true;}
                else if(key=="winc")winc=n;
                else if(key=="binc")binc=n;
                else if(key=="movestogo")mtg=std::clamp<uint64_t>(n,1,100);
            }
            if(infinite&&(explicit_depth||limits.nodes||limits.movetime_ms||clock))
                throw std::invalid_argument("Infinite search cannot combine finite limits");
            if(clock&&!limits.movetime_ms){
                if((position.turn==1&&!seen_wtime)||(position.turn==-1&&!seen_btime))
                    throw std::invalid_argument("Clock missing for side to move");
                auto b=allocate_time(position.turn==1?wtime:btime,position.turn==1?winc:binc,
                                     static_cast<unsigned>(mtg),overhead);
                limits.softtime_ms=b.soft_ms;limits.movetime_ms=b.hard_ms;
            }
            if(!explicit_depth&&(infinite||limits.nodes||limits.movetime_ms))limits.depth=24;
        }catch(const std::exception& ex){out(std::string("info string Error: ")+ex.what()+"\nbestmove 0000\n");return;}
        stop_requested.store(false,std::memory_order_relaxed);
        const auto root=position;const auto keys=prior;
        worker=std::thread([this,root,keys,limits,infinite]{
            SearchResult result;
            try{
                result=cache.search(root,limits,keys,&stop_requested,[this](const SearchResult& partial){info(partial);});
                if(infinite){
                    // If the depth/safety cap or a proven mate is reached,
                    // retain the result but never emit bestmove before stop.
                    std::unique_lock<std::mutex> lock(wait_mutex);
                    wake.wait(lock,[this]{return stop_requested.load(std::memory_order_relaxed);});
                    result.stopped=true;result.stop_reason="stop";
                }
                info(result);
                out("info string stopreason "+result.stop_reason+"\n");
                out("bestmove "+(result.best?uci(*result.best):"0000")+"\n");
            }catch(const std::exception& ex){
                out(std::string("info string Error: ")+ex.what()+"\nbestmove 0000\n");
            }catch(...){out("info string Error: search failed\nbestmove 0000\n");}
        });
    }
public:
    UciSession(){cache.prepare(options);}
    ~UciSession(){stop();}
    void run(){
        std::cin.tie(nullptr);
        std::string line;
        while(std::getline(std::cin,line)){
            std::istringstream in(line);
            std::string cmd;in>>cmd;
            if(cmd=="quit"){stop();break;}
            if(cmd=="uci")out("id name ChessAI-Core-" CHESSAI_VERSION "-DeepSearch2\nid author Local Chess AI Project\n"
                "option name Hash type spin default 16 min 0 max 256\n"
                "option name Threads type spin default 1 min 1 max 8\n"
                "option name Move Overhead type spin default 20 min 0 max 500\n"
                "option name Use LMR type check default true\n"
                "option name Use SEE type check default true\n"
                "option name Use Aspiration type check default true\n"
                "option name Use Null Move type check default false\n"
                "option name Positional Eval type check default true\n"
                "option name Clear Hash type button\nuciok\n");
            else if(cmd=="isready")out("readyok\n");
            else if(cmd=="stop")stop();
            else if(cmd=="ucinewgame"){
                stop();cache.clear();position=parse_fen(std::string(START_FEN));prior.clear();position_valid=true;
            }else if(cmd=="setoption")set_option(in);
            else if(cmd=="position")set_position(in);
            else if(cmd=="go")go(in);
        }
        stop(); // EOF must not orphan a worker.
    }
};
void uci_session(){UciSession session;session.run();}
}

int main(int argc,char** argv){
    try{
        std::vector<std::string> a(argv+1,argv+argc);
        if(a.empty()||a[0]=="--help"||a[0]=="help"){help();return 0;}
        if(a[0]=="--version"||a[0]=="version"){std::cout<<CHESSAI_VERSION<<'\n';return 0;}
        if(a[0]=="bench"){benchmark();return 0;}
        if(a[0]=="search-bench"){
            int depth=a.size()>1?integer(a[1],1,6,"depth"):3;
            Position p=parse_fen(a.size()>2?join(a,2):std::string(START_FEN));
            SearchLimits limits;limits.depth=depth;
            auto begin=Clock::now();
            auto baseline=search_baseline(p,depth);
            auto baseline_ms=std::chrono::duration<double,std::milli>(Clock::now()-begin).count();
            auto improved=search_deep(p,limits);
            std::cout<<"FEN: "<<to_fen(p)<<"\n"
                     <<"Baseline depth "<<depth<<" best "<<(baseline.best?uci(*baseline.best):"0000")
                     <<" cp "<<baseline.score_cp<<" nodes "<<baseline.nodes<<" ms "<<baseline_ms<<"\n"
                     <<"Deep completed depth "<<improved.completed_depth<<" best "<<(improved.best?uci(*improved.best):"0000")
                     <<" cp "<<improved.score_cp<<" nodes "<<improved.nodes<<" ms "<<improved.elapsed_ms
                     <<" qnodes "<<improved.qnodes<<" tthits "<<improved.tt_hits<<"\nPV:";
            for(const auto& move:improved.pv)std::cout<<' '<<uci(move);
            std::cout<<"\nDifferent evaluation and quiescence: node counts and cp are not equal-work or strength guarantees.\n";
            return 0;
        }
        if(a[0]=="uci"){uci_session();return 0;}
        if(a[0]=="bridge"){bridge();return 0;}
        if(a[0]=="teacherdata") {
            if(a.size()<4)throw std::invalid_argument("Usage: teacherdata SAMPLES DEPTH FILE [SEED]");
            const int n=integer(a[1],1,5000000,"samples");
            const int depth=integer(a[2],1,4,"depth");
            const uint64_t seed=a.size()>4?std::stoull(a[4]):42ULL;
            export_teacher(n,depth,a[3],seed);return 0;
        }
        if(a[0]=="apply"){
            if(a.size()<2)throw std::invalid_argument("Usage: apply MOVE [FEN]");
            Position p=parse_fen(a.size()>2?join(a,2):std::string(START_FEN));
            if(!apply_uci(p,a[1]))throw std::invalid_argument("Illegal move: "+a[1]);
            std::cout<<to_fen(p)<<'\n';return 0;
        }
        if(a[0]=="legal-json"){
            Position p=parse_fen(a.size()>1?join(a,1):std::string(START_FEN));
            std::cout<<"{\"fen\":\""<<to_fen(p)<<"\",\"moves\":[";
            auto moves=legal_moves(p);
            for(size_t i=0;i<moves.size();++i){if(i)std::cout<<',';std::cout<<'"'<<uci(moves[i])<<'"';}
            std::cout<<"]}\n";return 0;
        }
        if(a[0]=="inspect"){
            Position p=parse_fen(a.size()>1?join(a,1):std::string(START_FEN));
            std::cout<<board_ascii(p)<<"FEN: "<<to_fen(p)<<"\nLegal moves: ";
            for(const auto& m:legal_moves(p))std::cout<<uci(m)<<' ';
            std::cout<<'\n';return 0;
        }
        if(a[0]=="perft" || a[0]=="divide"){
            if(a.size()<2)throw std::invalid_argument("Missing depth");
            int depth=integer(a[1],0,8,"depth");
            Position p=parse_fen(a.size()>2?join(a,2):std::string(START_FEN));
            auto start=Clock::now();uint64_t sum=0;
            if(a[0]=="divide" && depth>0){
                auto moves=legal_moves(p);
                std::sort(moves.begin(),moves.end(),[](const Move& x,const Move& y){return uci(x)<uci(y);});
                for(const Move& m:moves){uint64_t n=perft(make_move(p,m),depth-1);
                    std::cout<<uci(m)<<": "<<n<<'\n';sum+=n;}
            }else sum=perft(p,depth);
            double sec=std::chrono::duration<double>(Clock::now()-start).count();
            std::cout<<"Nodes: "<<sum<<" | seconds: "<<std::fixed<<std::setprecision(3)<<sec
                <<" | nodes/sec: "<<uint64_t(sum/std::max(sec,1e-9))<<'\n';
            return 0;
        }
        if(a[0]=="selfplay"){
            if(a.size()<4)throw std::invalid_argument("Usage: selfplay GAMES THREADS FILE [MAX_PLIES] [SEED]");
            int games=integer(a[1],1,10000000,"games"),threads=integer(a[2],1,256,"threads");
            int max_plies=a.size()>4?integer(a[4],1,10000,"max_plies"):300;
            uint64_t seed=a.size()>5?std::stoull(a[5]):20261123ULL;
            generate(games,threads,a[3],max_plies,seed);return 0;
        }
        if(a[0]=="play"){
            interactive(a.size()>1?integer(a[1],1,6,"depth"):3);return 0;
        }
        help();return 1;
    }catch(const std::exception& ex){std::cerr<<"Error: "<<ex.what()<<'\n';return 2;}
}
