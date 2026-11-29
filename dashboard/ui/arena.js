'use strict';
/* Lab Evaluation 2.0. All report text is inserted as textContent. */
(() => {
const categories=['Tactics','Calculation','Defense','Strategy','Opening','Endgame','Consistency','Repetition'];
const names={policy:'ChessNet Policy',hybrid:'ChessNet Hybrid',mcts:'Neural MCTS (эксп.)',core:'C++ Core',stockfish:'Stockfish',lc0:'Lc0'};
let options={models:[],external:[]},ready=false,busy=true,loading=false,starting=false,optionsLoading=false,initialized=false,lastReportKey=null,activeId=null;
const el=id=>document.getElementById(id);
const element=(tag,value,cls)=>{const e=document.createElement(tag);if(value!=null)e.textContent=value;if(cls)e.className=cls;return e};
const val=n=>n==null?'—':num(n,2);
const pct=n=>n==null?'—':num(100*n,1)+'%';
const ci=(r,format=val)=>Array.isArray(r)?r.map(format).join(' — '):'—';
const label=(r,n)=>{const a=r.agents?.[n];return names[a?.kind] ? n+' · '+names[a.kind] : n};
function table(parent,headers,rows){
 const wrap=element('div',null,'table-scroll');wrap.tabIndex=0;
 const t=element('table'),head=element('thead'),tr=element('tr');
 for(const h of headers)tr.append(element('th',h));head.append(tr);t.append(head);
 const body=element('tbody');
 for(const row of rows){const line=element('tr');for(const cell of row){const td=element('td');if(cell instanceof Node)td.append(cell);else td.textContent=cell??'—';line.append(td)}body.append(line)}
 t.append(body);wrap.append(t);parent.append(wrap);
}
function selectors(){
 const rows=[...el('arena-agents').children];
 rows.forEach(row=>{
  const kind=row.querySelector('.arena-kind'),model=row.querySelector('.arena-model'),k=kind.value,previous=model.value;
  const choices=['policy','hybrid','mcts','core',...options.external];
  kind.replaceChildren(...choices.map(x=>new Option(names[x],x)));
  if(choices.includes(k))kind.value=k;
  model.replaceChildren(new Option('Выберите модель',''),...options.models.map(m=>new Option(m.label+' · '+m.id,m.id)));
  if(options.models.some(m=>m.id===previous))model.value=previous;
  if(!model.value&&options.models.length)model.value=options.models[0].id;
  model.hidden=!['policy','hybrid','mcts'].includes(kind.value);model.disabled=model.hidden;
 });
 el('arena-teacher').options[1].disabled=!options.external.includes('stockfish');
 if(el('arena-teacher').options[el('arena-teacher').selectedIndex]?.disabled)el('arena-teacher').value='none';
 plan();
}
function add(kind='core',modelId=''){
 if(el('arena-agents').children.length>=8)return;
 const row=element('div',null,'arena-agent'),kindNode=element('select',null,'arena-kind'),model=element('select',null,'arena-model'),remove=element('button','×','button subtle');
 kindNode.setAttribute('aria-label','Тип участника');model.setAttribute('aria-label','Checkpoint участника');remove.type='button';remove.setAttribute('aria-label','Удалить участника');
 kindNode.append(new Option(names[kind],kind));model.append(new Option(modelId,modelId));row.append(kindNode,model,remove);el('arena-agents').append(row);
 kindNode.onchange=()=>{model.hidden=!['policy','hybrid','mcts'].includes(kindNode.value);model.disabled=model.hidden;plan()};model.onchange=plan;remove.onclick=()=>{row.remove();plan()};
 selectors();
}
function agents(){return [...el('arena-agents').children].map(row=>{const kind=row.querySelector('.arena-kind').value;return {kind,model_id:['policy','hybrid','mcts'].includes(kind)?row.querySelector('.arena-model').value:null}})}
function plan(){
 const a=agents(),only=el('arena-positions').checked,pairs=+el('arena-pairs').value,games=only?0:a.length*(a.length-1)*pairs;
 el('arena-mcts-settings').hidden=!a.some(x=>x.kind==='mcts');
 for(const input of el('arena-mcts-settings').querySelectorAll('input'))input.disabled=el('arena-mcts-settings').hidden;
 const invalid=a.some(x=>['policy','hybrid','mcts'].includes(x.kind)&&!x.model_id)||new Set(a.map(x=>x.kind+':'+x.model_id)).size!==a.length;
 el('arena-add').disabled=a.length>=8;
 el('arena-teacher').disabled=only;
 el('arena-plan').textContent=games+' партий · '+(a.length*28)+' заданий V5. '+(games?'Лимит времени мягкий: превышения исключают пару; длительность зависит от устройств.':'Без рейтинга матчей.')+(invalid?' Выберите различные доступные модели / движки.':'');
 el('arena-start').disabled=!ready||busy||starting||invalid||a.length<(only?1:2)||[...document.querySelectorAll('.arena-form input')].some(e=>!e.disabled&&(!e.value||!e.checkValidity()));
}
async function loadOptions(){
 if(optionsLoading)return;optionsLoading=true;
 try{const x=await api('/api/arena/options');options={models:x.models||[],external:x.external||[]};el('arena-options-state').textContent=options.models.length+' моделей · '+options.external.length+' внешних движков (проверка при старте)';
 if(!initialized){initialized=true;if(options.models.length){add('policy',options.models[0].id);add('hybrid',options.models[0].id)}else{add('core');el('arena-positions').checked=true}}
 selectors();
 }catch(e){el('arena-options-state').textContent='Каталог: '+e.message;ready=false;plan()}finally{optionsLoading=false}
}
function render(r){
 const out=el('arena-detail');out.replaceChildren();
 if(!r){out.textContent='Выберите отчёт.';return}
 const status=r.status==='complete'?'Завершён':r.status==='running'?'Выполняется':r.status||'Неизвестно';
 out.append(element('h3',status+' · '+(r.phase||'')+' · '+(r.suite?.partition||'V5')));
 const s=r.settings||{},audit=r.audit||{};
 out.append(element('p','Версия '+(r.project?.version||'—')+' · seed '+val(s.seed)+' · '+val(s.move_ms)+' мс + '+val(s.grace_ms)+' мс допуск · depth '+val(s.hybrid_depth)+' · '+(s.device||'—')));
 out.append(element('p','Аудит: '+(audit.status||'ожидание')+' · '+val(audit.records_checked)+' FEN · пересечений '+val(audit.overlapping_ids?.length)+'; не доказательство отсутствия утечек.','analysis-help'));
 if(r.error)out.append(element('p',r.error,'arena-caution'));
 const links=element('div',null,'arena-links');for(const [k,title] of [['report','JSON отчёт'],['games','JSONL партий']]){if(k==='games'&&!r.games_recorded)continue;const a=element('a',title);a.href='/api/arena/reports/'+encodeURIComponent(el('arena-report').value)+'/download/'+k;links.append(a)}out.append(links);
 const details=element('details');details.append(element('summary','Точные идентификаторы и настройки'));
 for(const [n,a] of Object.entries(r.agents||{}))details.append(element('p',label(r,n)+' · '+(a.checkpoint?.path||a.uci_name||'')+' · SHA-256 '+(a.checkpoint?.sha256||a.exe_sha256||a.executable?.sha256||'—')+' · '+JSON.stringify(a.mcts||a.options||a.model_config||{})));
 details.append(element('p','Suite SHA-256: '+(r.suite?.sha256||'—')+' · Core SHA-256: '+(r.core?.sha256||'—')));
 out.append(details);
 if(r.status!=='complete'){out.append(element('p','Незавершённый / ошибочный отчёт не используется для финальных сравнений.','arena-caution'));return}
 const p=r.positions||{};
 if(Object.keys(p).length){out.append(element('h3','Benchmark V5 · профиль навыков'));
 table(out,['Категория',...Object.keys(p).map(n=>label(r,n))],categories.map(c=>[c,...Object.values(p).map(agent=>{const x=agent.categories?.[c]||{},box=element('div',x.scored?val(x.correct)+'/'+val(x.scored)+' · '+pct(x.accuracy):'—');if(x.scored){const bar=element('span',null,'arena-mini'),fill=element('i');fill.style.width=Math.max(0,Math.min(100,x.accuracy*100))+'%';bar.append(fill);box.append(bar)}if(x.excluded)box.append(element('small','Исключено: '+x.excluded));return box})]));
 }
 const arena=r.arena;if(!arena)return;
 out.append(element('h3','Результаты всех партий (до исключения нарушений)'));
 table(out,['Участник','П/Н/Пор','Не заверш.','Score','Повторы','p95, мс','Нарушения','CP loss','Грубые ошибки','Маты упущ./допущ.'],Object.entries(arena.agents||{}).map(([n,a])=>[label(r,n),[a.wins,a.draws,a.losses].map(val).join('/'),val(a.unfinished),pct(a.score),val(a.repetitions),val(a.timing?.p95_ms),val(Object.values(a.faults||{}).reduce((x,y)=>x+y,0)),val(a.assessment?.mean_loss_cp),val(a.assessment?.blunders),[a.assessment?.missed_mates,a.assessment?.allowed_mates].map(val).join('/')]));
 out.append(element('p','Валидных пар: '+val(arena.complete_valid_pairs)+' · исключено пар с нарушениями: '+val(arena.excluded_fault_pairs)+'. Без Stockfish оценки CP и матовых ошибок отсутствуют.','analysis-help'));
 for(const [group,title] of [['policy','ChessNet Policy — внутренний индекс'],['hybrid','ChessNet Hybrid — внутренний индекс'],['mcts','Neural MCTS — внутренний индекс'],['mixed','Смешанная арена — исследовательский индекс']]){
  const rating=arena.ratings?.[group];if(!rating)continue;out.append(element('h3',title));
  table(out,['Участник','Индекс (не Elo)','95% ДИ','Пар'],Object.entries(rating.agents||{}).map(([n,a])=>[label(r,n),val(a.rating),ci(a.ci95),val(a.completed_pairs)]))
 }
 out.append(element('h3','Парные сравнения (95% ДИ при ≥5 дебютах)'));
 table(out,['A','B','Пар','Score A','95% ДИ'],(arena.head_to_head||[]).map(a=>[label(r,a.a),label(r,a.b),val(a.complete_pairs),pct(a.score_a),ci(a.ci95,pct)]));
 out.append(element('p','Индексы нормированы внутри состава участников и условий запуска. Это не публичный Elo. Незавершённые пары, повторяющиеся партии и выбор набора могут искажать оценки.','analysis-help'));
}
function compare(a,b){
 const out=el('arena-comparison');out.replaceChildren();
 if(!a||!b)return;
 if(a.status!=='complete'||b.status!=='complete'){out.textContent='Для сравнения нужны два завершённых отчёта.';return}
 const same=(x,y)=>JSON.stringify(x)===JSON.stringify(y);
 const compatible=(!a.teacher&&!b.teacher||same(a.teacher,b.teacher))&&a.suite?.sha256===b.suite?.sha256&&a.core?.sha256===b.core?.sha256&&same(a.settings,b.settings)&&same(a.environment,b.environment)&&same(a.project?.source_sha256,b.project?.source_sha256)&&same(a.audit?.overlapping_ids,b.audit?.overlapping_ids)&&a.audit?.status===b.audit?.status;
 const box=element('div',null,'arena-compare-note');box.append(element('h3','Сравнение отчётов V5'));
 if(!compatible){box.append(element('p','Условия отличаются. Дельты не вычисляются: сравните набор, настройки, устройство, ядро и аудит.','arena-caution'));out.append(box);return}
 const rows=[];
 for(const n of Object.keys(a.positions||{})){
  if(!b.positions?.[n]||a.agents?.[n]?.kind!==b.agents?.[n]?.kind||!same(a.agents?.[n]?.options,b.agents?.[n]?.options))continue;
  const aa=a.agents[n],bb=b.agents[n];
  if(!aa.checkpoint&&!bb.checkpoint&&!same(aa,bb))continue;
  box.append(element('p',label(a,n)+' · текущая ревизия '+(aa.checkpoint?.sha256?.slice(0,12)||aa.exe_sha256?.slice(0,12)||'—')+' / другая '+(bb.checkpoint?.sha256?.slice(0,12)||bb.exe_sha256?.slice(0,12)||'—'),'analysis-help'));
  for(const c of categories){const x=a.positions[n].categories[c],y=b.positions[n].categories[c];const eligible=x?.scored&&x.scored===y?.scored&&x.total===y.total&&same((a.positions[n].cases||[]).filter(k=>k.category===c&&k.status==='scored').map(k=>k.id),(b.positions[n].cases||[]).filter(k=>k.category===c&&k.status==='scored').map(k=>k.id));rows.push([n,c,pct(x?.accuracy),pct(y?.accuracy),eligible?num(100*(x.accuracy-y.accuracy),1)+' п.п.':'—'])}
 }
 if(rows.length)table(box,['Участник / режим','Категория','Текущий','Другой','Δ'],rows);else box.append(element('p','Нет совпадающих идентификаторов и режимов участников.'));
 box.append(element('p','Рейтинги разных арен не вычитаются: они зависят от состава соперников. Диагностические дельты не являются доказательством роста силы.','analysis-help'));out.append(box)
}
async function loadDetail(){
 const name=el('arena-report').value,other=el('arena-compare').value;
 if(!name){lastReportKey=null;render(null);compare(null,null);return}
 try{const [a,b]=await Promise.all([api('/api/arena/reports/'+encodeURIComponent(name)),other&&other!==name?api('/api/arena/reports/'+encodeURIComponent(other)):null]);if(el('arena-report').value===name&&el('arena-compare').value===other){const key=JSON.stringify([name,other,a,b]);if(key!==lastReportKey){lastReportKey=key;render(a);compare(a,b)}}}catch(e){el('arena-detail').textContent='Отчёт: '+e.message}
}
async function refresh(){
 if(loading)return;loading=true;
 try{const d=await api('/api/arena');ready=!!d.engine_ready;busy=!!d.busy;const reports=d.reports||[],proc=d.process||{};
 activeId=proc.active&&proc.run==='arena_v2'?proc.output:null;
 el('arena-stop').disabled=!activeId||!reports.some(r=>r.id===activeId);
 el('arena-log').textContent=(d.log||[]).join('\n')||'Нет данных';
 el('arena-progress').textContent=proc.active&&proc.run==='arena_v2'?'Evaluation выполняется · '+(proc.output||''):busy?'Другой вычислительный процесс активен':ready?'Готово':'Требуется C++ ядро';
 for(const id of ['arena-report','arena-compare']){const select=el(id),old=select.value,signature=JSON.stringify(reports.map(r=>[r.id,r.status]));if(select.dataset.signature!==signature){select.replaceChildren(new Option(id==='arena-report'?'Выберите отчёт':'Нет',''),...reports.map(r=>new Option((r.created_at||r.id)+' · '+r.status+' · '+(r.agents||[]).join(', '),r.id)));if(reports.some(r=>r.id===old))select.value=old;else if(id==='arena-report'&&reports.length)select.value=reports[0].id;select.dataset.signature=signature}}
 await loadDetail();
 }catch(e){ready=false;el('arena-progress').textContent='Нет связи: '+e.message}finally{loading=false;plan()}
}
el('arena-add').onclick=()=>add(options.models.length?'policy':'core');
el('arena-refresh').onclick=()=>{loadOptions();refresh()};
el('arena-report').onchange=loadDetail;el('arena-compare').onchange=loadDetail;
for(const input of document.querySelectorAll('.arena-form input,.arena-form select,.arena-check input'))input.addEventListener('input',plan);
el('arena-stop').onclick=async()=>{
 if(!activeId||el('arena-stop').disabled)return;
 el('arena-stop').disabled=true;
 try{await api('/api/arena/stop/'+encodeURIComponent(activeId),{method:'POST'});toast('Остановка после текущего шага')}
 catch(e){toast('Остановка: '+e.message)}
 refresh();
};
el('arena-start').onclick=async()=>{
 if(el('arena-start').disabled)return;starting=true;plan();
 const payload={agents:agents(),pairs:+el('arena-pairs').value,max_plies:+el('arena-plies').value,move_ms:+el('arena-ms').value,depth:+el('arena-depth').value,threads:+el('arena-threads').value,mcts_simulations:el('arena-mcts-settings').hidden?256:+el('arena-mcts-simulations').value,mcts_batch:el('arena-mcts-settings').hidden?16:+el('arena-mcts-batch').value,mcts_max_nodes:el('arena-mcts-settings').hidden?4096:+el('arena-mcts-nodes').value,seed:+el('arena-seed').value,device:el('arena-device').value,teacher:el('arena-positions').checked?'none':el('arena-teacher').value,positions_only:el('arena-positions').checked,skip_audit:el('arena-skip-audit').checked};
 try{await api('/api/arena',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});busy=true;toast('Evaluation 2.0 запущена');refresh()}
 catch(e){toast('Evaluation 2.0: '+e.message)}finally{starting=false;plan()}
};
let wasVisible=false;
function watch(){const visible=!document.hidden&&!el('screen-evaluation').classList.contains('hidden');if(visible){if(!wasVisible)loadOptions();refresh()}wasVisible=visible}
document.addEventListener('click',e=>{if(e.target.closest('[data-screen=evaluation]'))watch()});
setInterval(watch,4000);watch();
})();
