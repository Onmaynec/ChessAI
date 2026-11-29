#include "search.hpp"
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <vector>
#include <atomic>
#include <exception>
#include <memory>
#include <thread>
#include <utility>

namespace chess {
namespace {
constexpr int MATE=30000, INF=32000, MATE_BOUND=29000, MAX_PLY=96;
constexpr int QUIET_Q_LIMIT=8, CHECK_Q_LIMIT=24;
constexpr std::array<int,7> V{{0,100,320,335,500,900,0}};
constexpr int knight_steps[8][2]={{1,2},{2,1},{-1,2},{-2,1},{1,-2},{2,-1},{-1,-2},{-2,-1}};
constexpr int rays[8][2]={{1,0},{-1,0},{0,1},{0,-1},{1,1},{-1,1},{1,-1},{-1,-1}};
bool inside(int f,int r){return f>=0&&f<8&&r>=0&&r<8;}
int center(int f,int r){return 14-std::abs(2*f-7)-std::abs(2*r-7);}
bool tactical(const Position& p,const Move& m){return p.board[m.to]!=EMPTY || (m.flags&EN_PASSANT) || m.promotion!=EMPTY;}

uint64_t mix(uint64_t x){
    x+=0x9e3779b97f4a7c15ULL;
    x=(x^(x>>30))*0xbf58476d1ce4e5b9ULL;
    x=(x^(x>>27))*0x94d049bb133111ebULL;
    return x^(x>>31);
}
// Zobrist XOR of fixed pseudo-random piece/square and rights keys.
// repetition_key canonicalizes uncapturable en-passant rights.
uint64_t zobrist(const std::string& key){
    static const auto keys=[] {
        std::array<std::array<uint64_t,256>,67> values{};
        for(size_t i=0;i<values.size();++i)
            for(size_t j=0;j<values[i].size();++j)
                values[i][j]=mix(0x43484553534149ULL+i*256+j);
        return values;
    }();
    if(key.size()!=keys.size())throw std::invalid_argument("Invalid repetition key size");
    uint64_t h=0;
    for(size_t i=0;i<key.size();++i)h^=keys[i][static_cast<unsigned char>(key[i])];
    return h;
}

int pseudo_mobility(const Position& p,int sq,int color,int kind){
    int count=0,f=sq%8,r=sq/8;
    if(kind==KNIGHT){
        for(const auto& d:knight_steps){
            int x=f+d[0],y=r+d[1];
            if(inside(x,y)&&p.board[y*8+x]*color<=0)++count;
        }
    }else if(kind==BISHOP||kind==ROOK||kind==QUEEN){
        for(int i=0;i<8;++i){
            if((kind==BISHOP&&i<4)||(kind==ROOK&&i>=4))continue;
            int x=f+rays[i][0],y=r+rays[i][1];
            while(inside(x,y)){
                int target=p.board[y*8+x]*color;
                if(target>0)break;
                ++count;
                if(target<0)break;
                x+=rays[i][0];y+=rays[i][1];
            }
        }
    }
    return count;
}

int evaluate_position(const Position& p,bool positional){
    int material[2]{}, bishops[2]{}, kings[2]{-1,-1}, pawn_files[2][8]{};
    int phase=0;
    for(int s=0;s<64;++s){
        int pc=p.board[s];if(!pc)continue;
        int c=pc>0?0:1,k=std::abs(pc);
        material[c]+=V[k];
        if(k==PAWN)++pawn_files[c][s%8];
        if(k==BISHOP)++bishops[c];
        if(k==KING)kings[c]=s;
        phase+=(k==QUEEN?4:k==ROOK?2:k==BISHOP||k==KNIGHT?1:0);
    }
    phase=std::min(24,phase);
    int score[2]{material[0],material[1]};
    for(int c=0;c<2;++c){
        if(bishops[c]>=2)score[c]+=25;
        for(int f=0;f<8;++f){
            int n=pawn_files[c][f];
            if(n>1)score[c]-=12*(n-1);
            if(n && !(f>0&&pawn_files[c][f-1]) && !(f<7&&pawn_files[c][f+1]))score[c]-=10*n;
        }
    }
    for(int s=0;s<64;++s){
        const int pc=p.board[s];if(!pc)continue;
        int c=pc>0?0:1,color=pc>0?1:-1,k=std::abs(pc),f=s%8,r=s/8,advance=color==1?r:7-r;
        int cent=center(f,r);
        if(k==PAWN){
            score[c]+=advance*3+cent;
            bool passed=true;
            for(int x=std::max(0,f-1);x<=std::min(7,f+1);++x)
                for(int y=r+color;y>=0&&y<8;y+=color)
                    if(p.board[y*8+x]==-color*PAWN)passed=false;
            if(passed){
                int bonus=advance*advance*(48-phase)/24;
                if(positional&&inside(f,r+color)&&p.board[s+color*8]!=EMPTY)bonus/=2;
                score[c]+=bonus;
            }
            if(positional&&(f==3||f==4)&&advance>=3)score[c]+=8;
            for(int x:{f-1,f+1})if(inside(x,r-color)&&p.board[(r-color)*8+x]==color*PAWN)score[c]+=6;
        }else if(k==KNIGHT||k==BISHOP||k==ROOK||k==QUEEN){
            if(k==KNIGHT)score[c]+=3*cent;
            if(k==BISHOP)score[c]+=2*cent;
            if(positional&&phase>=16&&advance==0&&
               ((k==KNIGHT&&(f==1||f==6))||(k==BISHOP&&(f==2||f==5))))score[c]-=10;
            score[c]+=pseudo_mobility(p,s,color,k)*(k==QUEEN?1:2);
            if(k==ROOK){
                if(!pawn_files[c][f])score[c]+=pawn_files[1-c][f]?10:18;
                if(advance==6)score[c]+=12;
                if(positional&&!pawn_files[c][f]&&!pawn_files[1-c][f])score[c]+=4;
            }
        }else if(k==KING){
            int shield=0;
            for(int x=std::max(0,f-1);x<=std::min(7,f+1);++x){
                if(inside(x,r+color)&&p.board[(r+color)*8+x]==color*PAWN)shield+=10;
                if(inside(x,r+2*color)&&p.board[(r+2*color)*8+x]==color*PAWN)shield+=4;
            }
            int danger=0;
            if(phase>=8){
                for(const auto& d:rays){
                    int x=f+d[0],y=r+d[1];
                    if(inside(x,y)&&is_square_attacked(p,y*8+x,-color))danger+=6;
                }
                if(in_check(p,color))danger+=12;
            }
            score[c]+=((shield-danger-cent)*phase + 4*cent*(24-phase))/24;
        }
    }
    // Reward driving the weaker king to the edge in clearly winning low-material endings.
    if(phase<=4 && kings[0]>=0 && kings[1]>=0){
        int diff=material[0]-material[1];
        if(std::abs(diff)>=450){
            int strong=diff>0?0:1,weak=1-strong;
            int s=kings[strong],w=kings[weak];
            int distance=std::max(std::abs(s%8-w%8),std::abs(s/8-w/8));
            score[strong]+=3*(14-center(w%8,w/8))+5*(7-distance);
        }
    }
    return std::clamp(p.turn*(score[0]-score[1])+8,-MATE_BOUND+1,MATE_BOUND-1);
}

// Direct legal recapture estimate; scanning the target's attack geometry avoids
// generating and sorting every legal move during exchange ordering.
bool attacks_target(const Position& p,int from,int target){
    int k=std::abs(p.board[from]),dx=target%8-from%8,dy=target/8-from/8;
    if(k==PAWN)return std::abs(dx)==1&&dy==p.turn;
    if(k==KNIGHT)return std::abs(dx)*std::abs(dy)==2;
    if(k==KING)return std::max(std::abs(dx),std::abs(dy))==1;
    bool diagonal=std::abs(dx)==std::abs(dy)&&dx;
    bool straight=(dx==0)!=(dy==0);
    if(!((diagonal&&(k==BISHOP||k==QUEEN))||(straight&&(k==ROOK||k==QUEEN))))return false;
    int df=(dx>0)-(dx<0),dr=(dy>0)-(dy<0);
    for(int f=from%8+df,r=from/8+dr;f!=target%8||r!=target/8;f+=df,r+=dr)
        if(p.board[r*8+f]!=EMPTY)return false;
    return true;
}
int exchange_value(const Position& p,int target,int remaining){
    if(!remaining||!p.board[target]||std::abs(p.board[target])==KING||
       !is_square_attacked(p,target,p.turn))return 0;
    std::optional<Move> least;
    int best_value=INF;
    for(int s=0;s<64;++s){
        int pc=p.board[s];
        if(pc*p.turn<=0||!attacks_target(p,s,target))continue;
        int k=std::abs(pc),value=k==KING?MATE:V[k];
        if(value>=best_value)continue;
        Move m{s,target,static_cast<int8_t>(k==PAWN&&(target/8==0||target/8==7)?QUEEN:EMPTY),NORMAL};
        if(in_check(make_move(p,m),p.turn))continue; // pins and illegal king recaptures
        least=m;best_value=value;
    }
    if(!least)return 0;
    const Move m=*least;
    int gain=V[std::abs(p.board[target])]+(m.promotion?V[m.promotion]-V[PAWN]:0);
    return std::max(0,gain-exchange_value(make_move(p,m),target,remaining-1));
}
int see_value(const Position& p,const Move& m){
    int gain=(m.flags&EN_PASSANT?V[PAWN]:V[std::abs(p.board[m.to])])+
             (m.promotion?V[m.promotion]-V[PAWN]:0);
    return gain-exchange_value(make_move(p,m),m.to,32);
}

struct AbortSearch {};
enum Bound : uint8_t { EXACT, LOWER, UPPER };
struct Entry {
    uint64_t board=0, context=0;
    Move move{};
    int score=0, depth=-1;
    Bound bound=EXACT;
    uint16_t generation=0;
};
constexpr size_t WAYS=4;
using Cluster=std::array<Entry,WAYS>;
int pack_mate(int score,int ply){
    return score>=MATE_BOUND?score+ply:score<=-MATE_BOUND?score-ply:score;
}
int unpack_mate(int score,int ply){
    return score>=MATE_BOUND?score-ply:score<=-MATE_BOUND?score+ply:score;
}
struct WorkerState {
    std::vector<Cluster> table;
    uint16_t generation=0;
    int history_score[2][64][64]{};
    void next_search(){
        if(++generation==0){
            for(auto& c:table)for(auto& e:c)e=Entry{};
            generation=1;
        }
        for(auto& side:history_score)for(auto& from:side)for(auto& x:from)x/=2;
    }
    void clear(){
        for(auto& c:table)for(auto& e:c)e=Entry{};
        for(auto& side:history_score)for(auto& from:side)for(auto& x:from)x=0;
        generation=0;
    }
    Cluster* cluster(uint64_t key){return table.empty()?nullptr:&table[key%table.size()];}
    void store(uint64_t key,uint64_t ctx,Move move,int score,int depth,Bound bound){
        auto* c=cluster(key);
        if(!c)return;
        Entry* target=&(*c)[0];
        auto replacement=[&](const Entry& e){
            if(e.depth<0)return -100000;
            const int age=static_cast<uint16_t>(generation-e.generation);
            return e.depth+ (e.bound==EXACT?3:0)-std::min(100,age)*4;
        };
        for(auto& e:*c){
            if(e.depth>=0&&e.board==key&&e.context==ctx){
                e.generation=generation;
                if(e.depth<=depth||(bound==EXACT&&e.bound!=EXACT&&e.depth<=depth+2))
                    e=Entry{key,ctx,move,score,depth,bound,generation};
                return;
            }
            if(replacement(e)<replacement(*target))target=&e;
        }
        *target=Entry{key,ctx,move,score,depth,bound,generation};
    }
    unsigned hashfull() const {
        size_t seen=0,used=0;
        for(size_t i=0;i<std::min<size_t>(table.size(),250);++i)
            for(const auto& e:table[i]){++seen;if(e.depth>=0)++used;}
        return seen?static_cast<unsigned>(used*1000/seen):0;
    }
};
struct SharedBudget {
    const SearchLimits& limits;
    const std::atomic_bool* external_stop;
    std::chrono::steady_clock::time_point start=std::chrono::steady_clock::now();
    std::atomic<uint64_t> nodes{0};
    std::atomic_bool aborted{false};
    SharedBudget(const SearchLimits& l,const std::atomic_bool* s):limits(l),external_stop(s){}
    uint64_t elapsed() const {
        return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::milliseconds>(
                   std::chrono::steady_clock::now()-start).count());
    }
    bool cancelled()const{return external_stop&&external_stop->load(std::memory_order_relaxed);}
    void tick(){
        if(aborted.load(std::memory_order_relaxed)||cancelled()||
           (limits.movetime_ms&&elapsed()>=limits.movetime_ms))throw AbortSearch{};
        if(limits.nodes){
            uint64_t n=nodes.load(std::memory_order_relaxed);
            for(;;){
                if(n>=limits.nodes)throw AbortSearch{};
                if(nodes.compare_exchange_weak(n,n+1,std::memory_order_relaxed))break;
            }
        }else nodes.fetch_add(1,std::memory_order_relaxed);
    }
    std::string reason()const{
        if(cancelled())return "stop";
        if(limits.nodes&&nodes.load(std::memory_order_relaxed)>=limits.nodes)return "nodes";
        if(limits.movetime_ms&&elapsed()>=limits.movetime_ms)return "time";
        return "safety";
    }
};
bool near_history_draw(const Position& p,const std::vector<uint64_t>& history,uint64_t key){
    if(p.halfmove>=80)return true;
    int count=0;
    for(auto h:history)if(h==key&&++count>=2)return true;
    return false;
}
bool null_material(const Position& p){
    // Avoid pawn/minor-only and low-material zugzwang positions. Both sides
    // must have substantial non-pawn material.
    int material[2]{};
    for(int pc:p.board)if(std::abs(pc)>=KNIGHT&&std::abs(pc)<=QUEEN)
        material[pc>0?0:1]+=V[std::abs(pc)];
    return std::min(material[0],material[1])>=700;
}

struct Searcher {
    const SearchLimits& limits;
    SharedBudget& budget;
    WorkerState& state;
    SearchResult stats;
    std::vector<uint64_t> history;
    std::vector<Move> root_moves;
    bool restricted=false;
    std::array<std::array<std::optional<Move>,2>,MAX_PLY> killers{};
    std::array<std::vector<Move>,MAX_PLY> pv{};
    Searcher(const SearchLimits& o,SharedBudget& b,WorkerState& s,
             const std::vector<std::string>& prior,std::vector<Move> root,bool r):
             limits(o),budget(b),state(s),root_moves(std::move(root)),restricted(r){
        history.reserve(prior.size()+MAX_PLY);
        for(const auto& k:prior)history.push_back(zobrist(k));
    }
    void tick(bool q){
        budget.tick();
        ++stats.nodes;if(q)++stats.qnodes;
    }
    size_t history_begin(const Position& p) const {
        size_t keep=static_cast<size_t>(p.halfmove)+1;
        return history.size()>keep?history.size()-keep:0;
    }
    bool draw(const Position& p,uint64_t key,bool synthetic) const{
        if(insufficient_material(p))return true;
        if(synthetic)return false; // null is not a legal historical move
        if(p.halfmove>=100)return true;
        int repeats=0;
        for(size_t i=history_begin(p);i<history.size();++i)
            if(history[i]==key&&++repeats>=3)return true;
        return false;
    }
    uint64_t context(const Position& p) const{
        // Exact halfmove and multiplicity of each available reversible position
        // are part of the key. A board match alone is only a move-ordering hint.
        uint64_t h=mix(static_cast<uint64_t>(p.halfmove)+0x9176ULL);
        for(size_t i=history_begin(p);i<history.size();++i)h+=mix(history[i]);
        return h;
    }
    struct Scope {
        std::vector<uint64_t>& path;
        bool active;
        Scope(std::vector<uint64_t>& p,uint64_t key,bool a):path(p),active(a){if(active)path.push_back(key);}
        ~Scope(){if(active)path.pop_back();}
    };
    bool killer(const Move& m,int ply) const {
        return (killers[ply][0]&&m==*killers[ply][0])||(killers[ply][1]&&m==*killers[ply][1]);
    }
    int priority(const Position& p,const Move& m,const std::optional<Move>& tt,int ply){
        if(tt&&m==*tt)return 1000000;
        if(tactical(p,m)){
            int victim=(m.flags&EN_PASSANT)?V[PAWN]:V[std::abs(p.board[m.to])];
            int mvv=16*victim-V[std::abs(p.board[m.from])]+V[m.promotion];
            if(limits.see){
                ++stats.see_calls;
                int exchange=see_value(p,m);
                // Losing captures still searched; do not prune sacrifices.
                return (exchange>=0?160000:-120000)+4*exchange+mvv;
            }
            return 160000+mvv;
        }
        if(killers[ply][0]&&m==*killers[ply][0])return 130000;
        if(killers[ply][1]&&m==*killers[ply][1])return 120000;
        return state.history_score[p.turn==1?0:1][m.from][m.to];
    }
    void order(const Position& p,std::vector<Move>& moves,const std::optional<Move>& tt,int ply){
        std::vector<std::pair<int,Move>> ranked;
        ranked.reserve(moves.size());
        for(const auto& m:moves)ranked.emplace_back(priority(p,m,tt,ply),m);
        std::stable_sort(ranked.begin(),ranked.end(),[](const auto& a,const auto& b){return a.first>b.first;});
        for(size_t i=0;i<moves.size();++i)moves[i]=ranked[i].second;
    }
    void update_pv(int ply,const Move& m){
        pv[ply].clear();pv[ply].push_back(m);
        pv[ply].insert(pv[ply].end(),pv[ply+1].begin(),pv[ply+1].end());
    }
    void update_history(const Position& p,const Move& m,int bonus){
        auto& h=state.history_score[p.turn==1?0:1][m.from][m.to];
        constexpr int HMAX=16384;
        bonus=std::clamp(bonus,-HMAX,HMAX);
        h+=bonus-h*std::abs(bonus)/HMAX;
    }
    int qsearch(const Position& p,int alpha,int beta,int ply,int qdepth,bool synthetic){
        if(ply>=MAX_PLY-1)throw AbortSearch{};
        tick(true);pv[ply].clear();
        uint64_t key=synthetic?0:zobrist(repetition_key(p));Scope scope(history,key,!synthetic);
        auto moves=legal_moves(p);
        bool checked=in_check(p,p.turn);
        if(moves.empty())return checked?-MATE+ply:0;
        if(draw(p,key,synthetic))return 0;
        if(!limits.quiescence)return evaluate_position(p,limits.positional);
        int best=-INF;
        if(!checked){
            best=evaluate_position(p,limits.positional);
            if(best>=beta)return best;
            alpha=std::max(alpha,best);
            if(qdepth>=QUIET_Q_LIMIT)return best;
            moves.erase(std::remove_if(moves.begin(),moves.end(),[&](const Move& m){return !tactical(p,m);}),moves.end());
        }else if(qdepth>=CHECK_Q_LIMIT){
            // Never use a stand-pat estimate while in check.
            throw AbortSearch{};
        }
        order(p,moves,std::nullopt,ply);
        for(const Move& m:moves){
            int value=-qsearch(make_move(p,m),-beta,-alpha,ply+1,qdepth+1,synthetic);
            if(value>best){best=value;update_pv(ply,m);}
            alpha=std::max(alpha,value);
            if(alpha>=beta)break;
        }
        return best;
    }
    int negamax(const Position& p,int depth,int alpha,int beta,int ply,bool synthetic=false,bool verification=false){
        if(depth<=0)return qsearch(p,alpha,beta,ply,0,synthetic);
        if(ply>=MAX_PLY-1)throw AbortSearch{};
        tick(false);pv[ply].clear();
        uint64_t key=synthetic?0:zobrist(repetition_key(p));Scope scope(history,key,!synthetic);
        auto moves=ply==0?root_moves:legal_moves(p);
        const bool checked=in_check(p,p.turn);
        if(moves.empty())return checked?-MATE+ply:0;
        if(draw(p,key,synthetic))return 0;
        const int original_alpha=alpha;
        const bool pv_node=beta-alpha>1;
        const bool use_tt=!synthetic&&!verification && !(ply==0&&restricted);
        const uint64_t ctx=use_tt?context(p):0;
        std::optional<Move> ttmove;
        if(!synthetic&&!verification){
            if(auto* cluster=state.cluster(key)){
                int hint_depth=-1;
                for(auto& e:*cluster){
                    if(e.depth<0||e.board!=key)continue;
                    if(e.depth>hint_depth){hint_depth=e.depth;ttmove=e.move;}
                    if(use_tt&&e.context==ctx){
                        ttmove=e.move;hint_depth=1000;++stats.tt_hits;e.generation=state.generation;
                        if(!pv_node&&e.depth>=depth){
                            int v=unpack_mate(e.score,ply);
                            if(e.bound==EXACT||(e.bound==LOWER&&v>=beta)||(e.bound==UPPER&&v<=alpha)){
                                ++stats.tt_cutoffs;return v;
                            }
                        }
                    }
                }
            }
        }
        // Experimental verified null-move pruning. No null in check, PV,
        // mate windows, low material, near draw or synthetic/verification trees.
        if(limits.null_move&&!synthetic&&!verification&&ply>0&&!pv_node&&depth>=4&&!checked&&
           std::abs(beta)<MATE_BOUND-100&&!near_history_draw(p,history,key)&&null_material(p)&&
           evaluate_position(p,limits.positional)>=beta){
            ++stats.null_probes;
            Position pass=p;pass.turn=static_cast<int8_t>(-p.turn);pass.en_passant=-1;
            int probe=-negamax(pass,depth-3,-beta,-beta+1,ply+1,true,true);
            if(probe>=beta&&std::abs(probe)<MATE_BOUND){
                // Restore exactly the previous real history before checking
                // real moves at a reduced depth with all selective pruning off.
                history.pop_back();
                int confirmed;
                try{confirmed=negamax(p,depth-1,beta-1,beta,ply,false,true);}
                catch(...){history.push_back(key);throw;}
                history.push_back(key);
                pv[ply].clear();
                if(confirmed>=beta&&std::abs(confirmed)<MATE_BOUND){++stats.null_cutoffs;return beta;}
            }
        }
        order(p,moves,ttmove,ply);
        int best=-INF;Move best_move=moves.front();size_t searched=0;
        std::vector<Move> tried_quiet;
        for(const Move& m:moves){
            Position child=make_move(p,m);
            bool quiet=!tactical(p,m)&&!(m.flags&CASTLE);
            int value;
            if(searched==0)value=-negamax(child,depth-1,-beta,-alpha,ply+1,synthetic,verification);
            else{
                // Conservative LMR: only late quiet, non-checking moves at
                // non-PV nodes. Every promising reduced result is verified.
                bool reduce=limits.lmr&&!synthetic&&!verification&&ply>0&&!pv_node&&depth>=3&&
                    searched>=4&&quiet&&!checked&&!in_check(child,child.turn)&&!killer(m,ply)&&
                    (!ttmove||!(m==*ttmove))&&std::abs(alpha)<MATE_BOUND-100&&
                    !near_history_draw(p,history,key);
                if(reduce){
                    ++stats.lmr_reductions;
                    int reduction=(depth>=6&&searched>=10)?2:1;
                    value=-negamax(child,depth-1-reduction,-alpha-1,-alpha,ply+1,synthetic,verification);
                    if(value>alpha){
                        ++stats.lmr_researches;
                        value=-negamax(child,depth-1,-alpha-1,-alpha,ply+1,synthetic,verification);
                    }
                }else value=-negamax(child,depth-1,-alpha-1,-alpha,ply+1,synthetic,verification);
                if(value>alpha&&value<beta)value=-negamax(child,depth-1,-beta,-alpha,ply+1,synthetic,verification);
            }
            ++searched;
            if(value>best){best=value;best_move=m;update_pv(ply,m);}
            alpha=std::max(alpha,value);
            if(alpha>=beta){
                if(quiet&&!synthetic&&!verification){
                    if(!killers[ply][0]||!(m==*killers[ply][0])){
                        killers[ply][1]=killers[ply][0];killers[ply][0]=m;
                    }
                    int bonus=std::min(2048,32*depth*depth);
                    update_history(p,m,bonus);
                    for(const Move& failed:tried_quiet)update_history(p,failed,-bonus/2);
                }
                break;
            }
            if(quiet)tried_quiet.push_back(m);
        }
        if(use_tt)state.store(key,ctx,best_move,pack_mate(best,ply),depth,
                        best<=original_alpha?UPPER:best>=beta?LOWER:EXACT);
        return best;
    }
    int iteration(const Position& root,int d,std::optional<int> previous){
        int window=35,alpha=-INF,beta=INF;
        if(limits.aspiration&&d>=3&&previous&&std::abs(*previous)<MATE_BOUND-100){
            alpha=std::max(-INF,*previous-window);beta=std::min(INF,*previous+window);
        }
        for(;;){
            int value=negamax(root,d,alpha,beta,0);
            if(value>alpha&&value<beta)return value;
            // Failed windows never become published exact depth results.
            ++stats.aspiration_researches;
            window*=2;
            if(window>=1024||!previous){alpha=-INF;beta=INF;}
            else {alpha=std::max(-INF,*previous-window);beta=std::min(INF,*previous+window);}
        }
    }
};
unsigned options_key(const SearchLimits& l){
    return unsigned(l.quiescence)|unsigned(l.lmr)<<1|unsigned(l.null_move)<<2|
           unsigned(l.positional)<<3|unsigned(l.see)<<4|unsigned(l.aspiration)<<5;
}
} // namespace

struct SearchSession::Impl {
    unsigned hash_mb=0,threads=0,key=0;
    std::vector<std::unique_ptr<WorkerState>> workers;
};

SearchSession::SearchSession():impl(std::make_unique<Impl>()){}
SearchSession::~SearchSession()=default;
void SearchSession::prepare(const SearchLimits& l){
    unsigned mb=std::min(256u,l.hash_mb),threads=std::clamp(l.threads,1u,8u),key=options_key(l);
    if(impl->hash_mb==mb&&impl->threads==threads&&impl->key==key)return;
    // Allocate before committing state, so an allocation failure leaves the
    // previous configuration intact; the total TT cap is divided by thread count.
    std::vector<std::unique_ptr<WorkerState>> next;
    const size_t clusters=static_cast<size_t>(mb)*1024*1024/sizeof(Cluster)/threads;
    for(unsigned i=0;i<threads;++i){
        auto w=std::make_unique<WorkerState>();w->table.resize(clusters);next.push_back(std::move(w));
    }
    impl->workers=std::move(next);impl->hash_mb=mb;impl->threads=threads;impl->key=key;
}
void SearchSession::clear(){for(auto& w:impl->workers)w->clear();}

SearchResult SearchSession::search(const Position& root,const SearchLimits& l,
                                  const std::vector<std::string>& prior,
                                  const std::atomic_bool* stop,SearchProgress progress){
    SharedBudget budget(l,stop);
    prepare(l);
    SearchResult result;
    auto legal=legal_moves(root);
    if(legal.empty()){result.score_cp=in_check(root,root.turn)?-MATE:0;result.stop_reason="terminal";return result;}
    auto history=prior;history.push_back(repetition_key(root));
    if(outcome(root,history).finished){result.stop_reason="terminal";return result;}
    if(!l.root_moves.empty()){
        for(const auto& m:l.root_moves)if(std::find(legal.begin(),legal.end(),m)==legal.end())
            throw std::invalid_argument("Illegal root searchmove");
        legal.erase(std::remove_if(legal.begin(),legal.end(),[&](const Move& m){
            return std::find(l.root_moves.begin(),l.root_moves.end(),m)==l.root_moves.end();
        }),legal.end());
    }
    if(legal.empty())throw std::invalid_argument("Empty root searchmoves");
    result.best=legal.front();result.pv={legal.front()};
    result.score_cp=evaluate_position(root,l.positional);
    const unsigned count=std::min<unsigned>(impl->threads,static_cast<unsigned>(legal.size()));
    std::vector<std::vector<Move>> partitions(count);
    for(size_t i=0;i<legal.size();++i)partitions[i%count].push_back(legal[i]);
    std::vector<std::unique_ptr<Searcher>> workers;
    for(unsigned i=0;i<count;++i){
        auto& w=*impl->workers[i];w.next_search();
        workers.push_back(std::make_unique<Searcher>(l,budget,w,prior,std::move(partitions[i]),count>1||!l.root_moves.empty()));
    }
    auto gather=[&]{
        result.nodes=budget.nodes.load(std::memory_order_relaxed);result.elapsed_ms=budget.elapsed();
        result.qnodes=result.tt_hits=result.tt_cutoffs=result.aspiration_researches=result.lmr_reductions=
            result.lmr_researches=result.null_probes=result.null_cutoffs=result.see_calls=0;result.hashfull=0;
        for(unsigned i=0;i<count;++i){
            const auto& s=workers[i]->stats;
            result.qnodes+=s.qnodes;result.tt_hits+=s.tt_hits;result.tt_cutoffs+=s.tt_cutoffs;
            result.aspiration_researches+=s.aspiration_researches;result.lmr_reductions+=s.lmr_reductions;
            result.lmr_researches+=s.lmr_researches;result.null_probes+=s.null_probes;
            result.null_cutoffs+=s.null_cutoffs;result.see_calls+=s.see_calls;
            result.hashfull+=impl->workers[i]->hashfull();
        }
        result.hashfull/=count;
    };
    std::vector<std::optional<int>> previous(count);
    for(int d=1;d<=std::clamp(l.depth,1,24);++d){
        std::vector<int> scores(count);
        std::vector<std::exception_ptr> errors(count);
        auto task=[&](unsigned i){
            try{scores[i]=workers[i]->iteration(root,d,previous[i]);}
            catch(const AbortSearch&){budget.aborted.store(true,std::memory_order_relaxed);}
            catch(...){errors[i]=std::current_exception();budget.aborted.store(true,std::memory_order_relaxed);}
        };
        // Experimental isolated root splitting: all partitions must complete
        // the same depth before publishing. jthread joins on construction failure.
        {
            std::vector<std::jthread> pool;
            for(unsigned i=1;i<count;++i)pool.emplace_back(task,i);
            task(0);
        }
        for(auto& error:errors)if(error)std::rethrow_exception(error);
        if(budget.aborted.load(std::memory_order_relaxed)){result.stopped=true;result.stop_reason=budget.reason();break;}
        unsigned best=0;
        for(unsigned i=0;i<count;++i){
            previous[i]=scores[i];
            if(scores[i]>scores[best])best=i;
        }
        auto& pv=workers[best]->pv[0];
        if(pv.empty())throw std::logic_error("Search produced no root move");
        result.best=pv.front();result.pv=pv;result.score_cp=scores[best];result.completed_depth=d;
        gather();
        if(progress)progress(result);
        if(std::abs(result.score_cp)>=MATE_BOUND){result.stop_reason="mate";break;}
        if(budget.cancelled()){result.stopped=true;result.stop_reason="stop";break;}
        if(l.nodes&&result.nodes>=l.nodes){result.stopped=true;result.stop_reason="nodes";break;}
        if(l.movetime_ms&&budget.elapsed()>=l.movetime_ms){result.stopped=true;result.stop_reason="time";break;}
        if(l.softtime_ms&&budget.elapsed()>=l.softtime_ms){result.stopped=true;result.stop_reason="softtime";break;}
    }
    gather();
    if(result.stop_reason.empty())result.stop_reason="depth";
    return result;
}

TimeBudget allocate_time(uint64_t remain,uint64_t increment,unsigned mtg,unsigned overhead){
    remain=std::min<uint64_t>(remain,86400000);
    increment=std::min<uint64_t>(increment,3600000);
    const uint64_t available=remain>overhead?remain-overhead:1;
    const uint64_t target=std::max<uint64_t>(1,available/std::clamp(mtg,1u,100u)+increment*3/4);
    const uint64_t soft=std::min(available,target);
    const uint64_t hard=std::min(available,std::max(soft,std::min(available/3,soft*3)));
    return {soft,hard};
}
int static_exchange(const Position& p,const Move& move){
    auto legal=legal_moves(p);
    auto it=std::find(legal.begin(),legal.end(),move);
    if(it==legal.end())throw std::invalid_argument("SEE requires a legal move");
    return see_value(p,*it);
}
int evaluate_deep(const Position& position){return evaluate_position(position,true);}
SearchResult search_deep(const Position& position,const SearchLimits& limits,
                         const std::vector<std::string>& prior_keys,const std::atomic_bool* stop,
                         SearchProgress progress){
    SearchSession session;
    return session.search(position,limits,prior_keys,stop,std::move(progress));
}
} // namespace chess
