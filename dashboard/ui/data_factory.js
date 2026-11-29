'use strict';
(() => {
  const host=document.getElementById('factory-list');
  const button=document.getElementById('factory-reload');
  if(!host||!button)return;
  const names={opening:'Дебют',middlegame:'Миттельшпиль',endgame:'Эндшпиль',mate1:'Мат в 1',
    mate2_plus:'Мат 2+',capture:'Взятия',check_evasion:'Защита от шаха',promotion:'Превращение',fork:'Вилка'};
  const statuses={running:'Записан прогресс',incomplete:'Нужно продолжить',interrupted:'Прерван',failed:'Ошибка',
    complete:'Набор опубликован',unknown:'Требует проверки'};
  const profiles={balanced:'Сбалансированный',positional:'Позиционный',tactical:'Тактический'};
  let busy=false,last=0,snapshot=null;
  function add(parent,tag,text,cls){
    const el=document.createElement(tag);el.textContent=text;if(cls)el.className=cls;parent.append(el);return el;
  }
  function render(payload){
    const rows=payload?.datasets;
    if(!Array.isArray(rows))throw Error('Некорректный ответ');
    const next=JSON.stringify(payload);
    if(next===snapshot)return;
    const open=new Set(Array.from(host.querySelectorAll('details[open]'),el=>el.dataset.factoryId));
    const fragment=document.createDocumentFragment();
    if(!rows.length){
      add(fragment,'div','Нет созданных наборов. Запустите START_DATA_FACTORY.bat.','diagnostic-item');
    }
    for(const row of rows){
      const card=add(fragment,'div','','diagnostic-item');
      add(card,'strong',String(row.id||'Набор')+' · '+(statuses[row.status]||statuses.unknown));
      add(card,'p',(profiles[row.profile]||'—')+' · глубина '+fmt(row.depth)+' · попытка '+fmt(row.attempt));
      add(card,'p',fmt(row.accepted)+' / '+fmt(row.count)+' позиций · исключено '+fmt(row.excluded_positions)+' позиций / '+fmt(row.held_families)+' семейств');
      if(Number.isInteger(row.count)&&row.count>0&&Number.isInteger(row.accepted)){
        const bar=document.createElement('progress');bar.max=row.count;bar.value=Math.min(row.count,Math.max(0,row.accepted));bar.className='factory-progress';
        bar.setAttribute('aria-label','Прогресс '+String(row.id));card.append(bar);
      }
      const cats=Object.keys(row.targets?.train||{}).filter(k=>k in names);
      if(cats.length){
        const details=document.createElement('details');details.dataset.factoryId=String(row.id);details.open=open.has(details.dataset.factoryId);
        add(details,'summary','Квоты train / validation');
        for(const k of cats){
          add(details,'p',names[k]+' · '+fmt(row.category_splits?.train?.[k])+'/'+fmt(row.targets?.train?.[k])+
            ' · '+fmt(row.category_splits?.validation?.[k])+'/'+fmt(row.targets?.validation?.[k]));
        }
        card.append(details);
      }
      if(row.published&&row.dataset_sha256)add(card,'p','SHA-256 '+row.dataset_sha256.slice(0,16)+'…');
    }
    if(payload.busy)add(fragment,'p','В установке занят вычислительный ресурс; это не обязательно Data Factory.');
    host.replaceChildren(fragment);snapshot=next;
  }
  async function load(force=false){
    if(busy||(!force&&Date.now()-last<15000))return;
    busy=true;button.disabled=true;
    try{render(await api('/api/data-factory'));}catch(error){snapshot=null;host.textContent='Каталог недоступен: '+error.message;}
    finally{last=Date.now();busy=false;button.disabled=false;}
  }
  button.addEventListener('click',()=>load(true));
  globalThis.FactoryPanel={load};
  if(!document.getElementById('screen-system')?.classList.contains('hidden'))load(true);
})();
