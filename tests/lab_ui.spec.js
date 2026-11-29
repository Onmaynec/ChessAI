// Optional UI smoke tests, run against a local dashboard with npx playwright test tests/lab_ui.spec.js.
// All API calls are intercepted; no production training action is executed.
const {test,expect}=require('@playwright/test');
const root=process.env.LAB_URL||'http://127.0.0.1:8765';
test.beforeEach(async({page})=>{
 await page.route('**/api/**',async route=>{
  const p=new URL(route.request().url()).pathname;
  if(route.request().method()!=='GET')return route.fulfill({status:409,json:{detail:'Fixture: writes disabled'}});
  if(p==='/api/health')return route.fulfill({json:{engine_ready:true}});
  if(p==='/api/overview')return route.fulfill({json:{runs:[],selected:null,process:{active:false},state:null,metadata:null,metrics:[],games:[],log:[],file_warnings:[]}});
  return route.fulfill({json:{}});
 });
});
test('empty state, navigation, command dialog, no fabricated metric',async({page})=>{
 await page.goto(root);
 await expect(page.locator('#m-games')).toHaveText('—');
 await page.locator('[data-screen=evaluation]').click();
 await expect(page.locator('#screen-evaluation')).toBeVisible();
 await page.keyboard.press('Control+k');
 await expect(page.locator('#command-dialog')).toBeVisible();
 await page.locator('#command-search').fill('Модели');
 await page.locator('#command-results button').click();
 await expect(page.locator('#screen-models')).toBeVisible();
});
test('mobile layout and advanced config',async({page})=>{
 await page.setViewportSize({width:390,height:844});
 await page.goto(root);
 await page.locator('#open-config').click();
 await expect(page.locator('#config-overlay')).toBeVisible();
 await page.locator('.advanced-config summary').click();
 await expect(page.locator('#c-workers')).toBeVisible();
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});

test('disconnect is distinguished from training state',async({page})=>{
 await page.route('**/api/overview',route=>route.abort());
 await page.goto(root);
 await expect(page.locator('#sync-label')).toContainText('Нет связи');
 await expect(page.locator('#open-config')).toBeDisabled();
});

// Visual Excellence regression matrix against the actual application, using isolated synthetic GET responses.
test('responsive populated overview and evaluation layout',async({page})=>{
 const errors=[];page.on('pageerror',e=>errors.push(String(e)));
 const fixture={runs:[{id:'fixture_visual_001',name:'fixture_visual_001'}],selected:'fixture_visual_001',process:{active:true,run:'fixture_visual_001'},state:{status:'running',phase:'selfplay',iteration:64,target_iteration:100,device:'cuda',counters:{games:1024,finished:896,unfinished:128,white_wins:384,black_wins:352,draws:160,plies:184320,samples:161280}},metadata:{parameters:1482720,config:{iterations:100}},metrics:Array.from({length:64},(_,i)=>({iteration:i+1,train:{value_mse:.94-i*.003,policy_loss:.02,entropy:1.1},games_per_s:.83,plies_per_s:148.9})),games:[],log:[],file_warnings:[]};
 await page.route('**/api/overview*',route=>route.fulfill({json:fixture}));
 await page.goto(root);await expect(page.locator('#run-title')).toHaveText('fixture_visual_001');
 await expect(page.locator('#main-chart svg')).toBeVisible();
 for(const [width,height] of [[1920,1080],[1366,768],[1280,720],[1024,768],[768,1024],[390,844],[320,720]]){
   await page.setViewportSize({width,height});
   await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBe(width);
   await page.screenshot({path:'test-results/lab-overview-'+width+'.png',fullPage:true});
 }
 await page.setViewportSize({width:1440,height:1000});
 await page.locator('[data-screen=evaluation]').click();await expect(page.locator('#screen-evaluation .research-grid')).toBeVisible();
 await page.screenshot({path:'test-results/lab-evaluation.png',fullPage:true});
 expect(errors).toEqual([]);
});

test('chart range and raw CSV, report detail',async({page})=>{
 const fixture={runs:[{id:'r1',name:'r1'}],selected:'r1',process:{active:false},state:{status:'completed',iteration:40},metadata:{},metrics:Array.from({length:40},(_,i)=>({iteration:i+1,train:{value_mse:i===12?null:i/40}})),games:[],log:[],file_warnings:[]};
 await page.route('**/api/overview*',r=>r.fulfill({json:fixture}));
 await page.route('**/api/analysis*',r=>r.fulfill({json:{series:[],evaluations:[{filename:'eval_fixture.json',candidate:'latest.pt',reference:'best.pt',suite:'holdout',statistics:{wins:2,draws:2,losses:1,unfinished:3}}]}}));
 await page.goto(root);await expect(page.locator('#main-chart svg')).toBeVisible();
 await page.locator('#chart-range').selectOption('25');await expect(page.locator('#chart-window')).toContainText('#16–40');
 await page.locator('#chart-smooth').check();await expect(page.locator('#main-chart svg path')).toHaveCount(2);
 const [download]=await Promise.all([page.waitForEvent('download'),page.locator('#chart-download').click()]);expect(download.suggestedFilename()).toContain('window.csv');
 await page.locator('[data-screen=evaluation]').click();await expect(page.locator('#evaluation-detail .eval-score strong')).toHaveText('60%');await expect(page.locator('#evaluation-detail')).toContainText('best.pt');
});

test('configuration draft survives closing and reloading, default KL is valid',async({page})=>{
 await page.goto(root);await expect(page.locator('#open-config')).toBeEnabled();await page.locator('#open-config').click();
 await page.locator('#c-iterations').fill('123');await page.keyboard.press('Escape');
 await page.reload();await expect(page.locator('#open-config')).toBeEnabled();await page.locator('#open-config').click();
 await expect(page.locator('#c-iterations')).toHaveValue('123');
 expect(await page.locator('#c-kl').evaluate(el=>el.checkValidity())).toBeTruthy();
 await page.locator('#draft-reset').click();await expect(page.locator('#c-iterations')).toHaveValue('10');
});
test('command palette supports keyboard selection and native Escape',async({page})=>{
 await page.goto(root);await page.keyboard.press('Control+k');await page.locator('#command-search').fill('модели');await page.keyboard.press('Enter');await expect(page.locator('#screen-models')).toBeVisible();
 await page.keyboard.press('Control+k');await page.keyboard.press('Escape');await expect(page.locator('#command-dialog')).not.toBeVisible();
});
test('replay uses saved FEN, rotates coordinates and plays without backend writes',async({page})=>{
 const fen='rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1';
 const after='rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1';
 await page.route('**/api/overview*',r=>r.fulfill({json:{runs:[{id:'r1',name:'r1'}],selected:'r1',process:{active:false},state:{},metrics:[],games:[{game_id:1,iteration:1,result:'*',plies:1}],log:[],file_warnings:[]}}));
 await page.route('**/api/game/1?*',r=>r.fulfill({json:{game_id:1,iteration:1,result:'*',plies:1,moves:['e2e4'],fens:[fen,after]}}));
 await page.goto(root);await page.locator('#recent-games .view-game').click();
 await expect(page.locator('#replay-board .square').first()).toHaveAttribute('title','a8');
 await page.locator('#replay-flip').click();await expect(page.locator('#replay-board .square').first()).toHaveAttribute('title','h1');
 await page.locator('#replay-play').click();await expect(page.locator('#replay-step')).toHaveText('1 / 1');
 await expect(page.locator('#replay-board .last')).toHaveCount(2);await page.keyboard.press('Escape');await expect(page.locator('#game-overlay')).not.toBeVisible();
});

test('automatic reconnect without reloading',async({page})=>{
 let calls=0;await page.route('**/api/overview*',r=>++calls===1?r.abort():r.fulfill({json:{runs:[],selected:null,process:{active:false},state:null,metadata:null,metrics:[],games:[],log:[],file_warnings:[]}}));
 await page.goto(root);await expect(page.locator('#sync-label')).toContainText('Нет связи');await expect(page.locator('#open-config')).toBeDisabled();
 await expect(page.locator('#sync-label')).toContainText('Локальные данные',{timeout:15000});await expect(page.locator('#open-config')).toBeEnabled();
});

test('unchanged polling retains recent row',async({page})=>{
 const fixture={runs:[{id:'r1',name:'r1'}],selected:'r1',process:{active:true,run:'r1'},state:{status:'running'},metrics:[],games:[{game_id:1,iteration:1,result:'*',plies:1}],log:[],file_warnings:[]};
 await page.route('**/api/overview*',r=>r.fulfill({json:fixture}));await page.goto(root);
 const button=page.locator('#recent-games .view-game');await expect(button).toBeVisible();await button.evaluate(el=>el.dataset.identityProbe='keep');
 const response=page.waitForResponse(r=>r.url().includes('/api/overview'));await page.locator('#reload').click();await response;
 await expect(button).toHaveAttribute('data-identity-probe','keep');
});

// Actual application HTML/CSS/JS served by FastAPI, synthetic responses only.
test('all nine sections: desktop and mobile, empty and populated',async({page})=>{
 const errors=[];page.on('pageerror',e=>errors.push(String(e)));
 const sections=['overview','runs','games','analysis','evaluation','models','agents','system','guide'];
 let populated=false;
 const metrics=Array.from({length:32},(_,i)=>({iteration:i+1,train:{value_mse:.8-i*.01,policy_loss:-.03,entropy:1.2},games_per_s:1.2,plies_per_s:120}));
 await page.route('**/api/overview*',r=>r.fulfill({json:{runs:populated?[{id:'fixture_qa',name:'fixture_qa'}]:[],selected:populated?'fixture_qa':null,process:{active:false},state:populated?{status:'completed',iteration:32,counters:{games:128,finished:96,unfinished:32,white_wins:40,black_wins:36,draws:20}}:null,metadata:{},metrics:populated?metrics:[],games:[],log:populated?['[fixture] iteration complete']:[],file_warnings:[]}}));
 await page.route('**/api/games?*',r=>r.fulfill({json:{games:[]}}));
 await page.route('**/api/analysis?*',r=>r.fulfill({json:{series:metrics.map(m=>({iteration:m.iteration,value_mse:m.train.value_mse,finish_rate:75,approx_kl:.02,clip_fraction:.1,performance:{total_iteration_s:12,average_inference_batch:8}})),series_total:32,totals:{games:128,finished:96,samples:2000},arena:{},evaluations:[],checkpoint:{exists:true,size_bytes:1000000},warnings:[]}}));
 for(const state of ['empty','populated']){
  populated=state==='populated';await page.goto(root);await expect(page.locator('#sync-label')).toContainText('Локальные данные');
  for(const width of [1440,390]){
   await page.setViewportSize({width,height:900});
   for(const screen of sections){
    await page.locator('[data-screen='+screen+']').click();await expect(page.locator('#screen-'+screen)).toBeVisible();
    await expect(page.locator('#heading-'+screen)).toBeVisible();await expect(page.locator('[data-screen='+screen+']')).toHaveAttribute('aria-current','page');
    await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBe(width);
    await page.screenshot({path:'test-results/final/'+state+'-'+width+'-'+screen+'.png',fullPage:true,animations:'disabled'});
   }
  }
 }
 expect(errors).toEqual([]);
});

test('model registry preserves main features and filters archive',async({page})=>{
 let calls=0;await page.route('**/api/models',r=>{calls++;return r.fulfill({json:{schema:'model_catalog_v1',models:[{name:'ChessNet Core',label:'ChessNet Core · r-1234567890',status:'active',selectable:true,role:'PPO',architecture:'64×6 CNN',revision:'r-1234567890',sha256:'1234567890',id:'runs/test/checkpoints/latest.pt',path:'runs/test/checkpoints/latest.pt'},{name:'ChessNet Historical',status:'archive',selectable:false,revision:'r-9876543210',id:'runs/test/checkpoints/old.pt'}]}})});
 await page.goto(root);await page.locator('[data-screen=models]').click();await expect(page.locator('#models-list .catalog-card')).toHaveCount(1);
 await expect(page.locator('#best-status')).toBeVisible();await expect(page.locator('#models-list')).toContainText('r-1234567890');
 await page.locator('#models-archive').check();await expect(page.locator('#models-list .catalog-card')).toHaveCount(2);
 await page.locator('#models-search').fill('Historical');await expect(page.locator('#models-list .catalog-card')).toHaveCount(1);
 await expect(page.locator('#models-list')).toContainText('ChessNet Historical');await page.locator('#models-refresh').click();await expect.poll(()=>calls).toBe(2);
 await page.setViewportSize({width:390,height:844});await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBe(390);
 await page.screenshot({path:'test-results/final/models-registry-mobile.png',fullPage:true});
});

test('Evaluation 2.0 config, report, comparison and guarded launch',async({page})=>{
 const errors=[];page.on('pageerror',e=>errors.push(String(e)));
 const model={id:'runs/demo/checkpoints/latest.pt',label:'ChessNet fixture · r-123',revision:'r-123'};
 const categories=Object.fromEntries(['Tactics','Calculation','Defense','Strategy','Opening','Endgame','Consistency','Repetition'].map(c=>[c,{scored:2,total:2,correct:1,accuracy:.5}]));
 const makeReport=(accuracy)=>({schema:'intelligence_evaluation_v2',status:'complete',phase:'complete',project:{version:'0.9.5',source_sha256:{a:'a'}},core:{sha256:'core'},suite:{sha256:'suite',partition:'diagnostic'},settings:{seed:123,move_ms:1000,grace_ms:100,hybrid_depth:2,device:'cpu'},environment:{platform:'fixture'},audit:{status:'scanned',records_checked:100,overlapping_ids:[]},agents:{policy_1:{kind:'policy',checkpoint:{path:model.id,sha256:'hash'}}},positions:{policy_1:{categories:{...categories,Tactics:{...categories.Tactics,correct:accuracy*2,accuracy}},cases:[{id:'t1',category:'Tactics',status:'scored'},{id:'t2',category:'Tactics',status:'scored'}]}},arena:{agents:{policy_1:{wins:2,draws:2,losses:1,unfinished:1,repetitions:1,score:.6,timing:{p95_ms:13},faults:{},assessment:{mean_loss_cp:null}}},complete_valid_pairs:2,excluded_fault_pairs:1,ratings:{policy:{agents:{policy_1:{rating:1500,ci95:[1400,1600],completed_pairs:2}}}},head_to_head:[]}});
 let body;
 await page.route('**/api/arena/options',r=>r.fulfill({json:{models:[model],external:['stockfish','lc0']}}));
 await page.route('**/api/arena/reports/arena_a',r=>r.fulfill({json:makeReport(1)}));
 await page.route('**/api/arena/reports/arena_b',r=>r.fulfill({json:makeReport(.5)}));
 await page.route('**/api/arena',r=>{if(r.request().method()==='POST'){body=r.request().postDataJSON();return r.fulfill({json:{ok:true,id:'arena_new'}})}return r.fulfill({json:{reports:[{id:'arena_a',status:'complete'},{id:'arena_b',status:'complete'}],process:{active:false},busy:false,engine_ready:true}})});
 await page.goto(root);
 await page.locator('[data-screen=evaluation]').click();
 await expect(page.locator('#arena-heading')).toBeVisible();
 await expect(page.locator('#arena-agents .arena-agent')).toHaveCount(2);
 await expect(page.locator('#arena-start')).toBeEnabled();
 await expect(page.locator('#arena-detail')).toContainText('Benchmark V5');
 await expect(page.locator('#arena-detail')).toContainText('100%');
 await expect(page.locator('#arena-detail')).toContainText('не Elo');
 await page.locator('#arena-compare').selectOption('arena_b');
 await expect(page.locator('#arena-comparison')).toContainText('50 п.п.');
 await page.locator('#arena-add').click();
 const kind=page.locator('.arena-kind').last();
 await kind.selectOption('mcts');
 await expect(page.locator('#arena-mcts-settings')).toBeVisible();
 await expect(page.locator('.arena-model').last()).toBeVisible();
 await page.locator('#arena-mcts-batch').fill('65');
 await expect(page.locator('#arena-start')).toBeDisabled();
 await page.locator('#arena-mcts-batch').fill('8');
 await page.locator('#arena-mcts-simulations').fill('64');
 await expect(page.locator('#arena-start')).toBeEnabled();
 await kind.selectOption('core');
 await expect(page.locator('#arena-mcts-settings')).toBeHidden();
 await expect(page.locator('#arena-plan')).toContainText('12 партий');
 await page.locator('#arena-positions').check();
 await expect(page.locator('#arena-plan')).toContainText('0 партий');
 await page.setViewportSize({width:390,height:844});
 await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBe(390);
 await page.screenshot({path:'test-results/evaluation-v2-mobile.png',fullPage:true});
 await page.setViewportSize({width:1440,height:1000});
 await page.screenshot({path:'test-results/evaluation-v2-desktop.png',fullPage:true});
 await kind.selectOption('mcts');
 await page.locator('#arena-start').click();
 await expect.poll(()=>body?.agents.length).toBe(3);
 expect(body.positions_only).toBe(true);
 expect(body.agents[2]).toEqual({kind:'mcts',model_id:model.id});
 expect(body.mcts_batch).toBe(8);
 expect(body.mcts_simulations).toBe(64);
 expect(errors).toEqual([]);
});

test('Data Factory catalog is read-only, shows quotas without a selected run',async({page})=>{
 const errors=[];page.on('pageerror',e=>errors.push(String(e)));
 let requests=0;
 await page.route('**/api/data-factory',route=>{
   requests++;
   return route.fulfill({json:{busy:false,datasets:[{id:'pilot_097',status:'complete',profile:'balanced',count:24,accepted:24,attempt:1996,depth:2,
     targets:{train:{opening:2},validation:{opening:1}},category_splits:{train:{opening:2},validation:{opening:1}},
     excluded_positions:43,held_families:36,published:true,dataset_sha256:'a'.repeat(64)}]}});
 });
 await page.goto(root);
 await page.locator('[data-screen=system]').click();
 await expect(page.locator('#factory-list')).toContainText('pilot_097');
 await expect(page.locator('#factory-list')).toContainText('24 / 24');
 await expect(page.locator('#factory-list')).toContainText('Набор опубликован');
 await page.locator('#factory-list summary').click();
 await expect(page.locator('#factory-list')).toContainText('Дебют · 2/2 · 1/1');
 await page.locator('#factory-reload').click();
 await expect.poll(()=>requests).toBeGreaterThanOrEqual(2);
 await page.setViewportSize({width:390,height:844});
 await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBe(390);
 expect(errors).toEqual([]);
});
