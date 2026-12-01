
const app=document.querySelector('#app'), msg=document.querySelector('#message'), exit=document.querySelector('#exit');
let data, tab='Объявления', mode='', editing=null;
const escape=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money=v=>Number(v).toLocaleString('ru-RU')+' ₽';
function opts(values,current){return values.map(v=>'<option '+(v===current?'selected':'')+'>'+escape(v)+'</option>').join('')}
const hints={
 name:'Например, Focus III до 700 000 ₽', cap:'0 снимает ограничение по цене',
 target:'За сколько планируешь продать', costs:'Ремонт, доставка и другие расходы',
 minimum:'Сколько должно остаться после расходов', brand:'Например, Ford', model:'Например, Focus',
 gen:'Например, III или W203', price:'Укажи цену за одну деталь', source:'Вставь HTTPS-ссылку на запчасть',
 url:'Вставь ссылку на результаты поиска. Пустое поле использует общую выдачу площадки.',
 code:'Код из ответа бота на /web'
};
const groupDigits=digits=>digits.replace(/\B(?=(\d{3})+(?!\d))/g,' ');
function field(key,label,value='',type='text',required=false){
 const hint=hints[key];
 const currency=type==='currency';
 const inputType=currency?'text':type;
 const displayed=currency?groupDigits(String(value??'')):value;
 return '<label>'+label+'<input name="'+key+'" type="'+inputType+'" value="'+escape(displayed)+'" '+(required?'required':'')+(currency?' data-currency inputmode="numeric" autocomplete="off"':'')+(hint?' aria-describedby="hint-'+key+'"':'')+'>'+(hint?'<small id="hint-'+key+'">'+escape(hint)+'</small>':'')+'</label>';
}

function formatCurrency(input){
 const original=input.value;
 const digits=original.replace(/[\s₽]/g,'');
 const signed=input.hasAttribute('data-signed-currency');
 const pattern=signed?/^-?[\d\s]*₽?\s*$/:/^[\d\s]*₽?\s*$/;
 if(!pattern.test(original)||Math.abs(Number(digits))>1e12||digits==='-'){
   input.setCustomValidity(signed?'Укажи целую сумму до 1 000 000 000 000 ₽ по модулю.':'Введи целую сумму от 0 до 1 000 000 000 000 ₽.');
   return;
 }
 input.setCustomValidity('');
 const formatted=groupDigits(digits);
 if(original===formatted)return;
 const left=original.slice(0,input.selectionStart).replace(/\D/g,'').length;
 const caret=left?[...formatted.matchAll(/\d/g)][left-1].index+1:0;
 input.value=formatted;
 input.setSelectionRange(caret,caret);
}

app.addEventListener('input',event=>{
 if(event.target.matches('[data-currency]'))formatCurrency(event.target);
});
async function api(url,payload){const r=await fetch(url,payload?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}:{});const res=await r.json();if(!r.ok){if(r.status===401)login();throw Error(res.error||'Ошибка запроса')}return res}
const navigation=document.querySelector('#navigation');
function login(){
 document.title='Вход · ResellerRadar';
 data=null;editing=null;exit.hidden=true;
 navigation.replaceChildren();
 document.body.classList.add('signed-out');
 document.querySelector('#identity').textContent='';
 app.innerHTML='<section id="login"><div class="login-photo" aria-hidden="true"></div><div class="login-form"><h1>Вход в радар</h1><p>Отправь боту <code>/web</code> и введи одноразовый код из Telegram.</p><form novalidate data-action="/login"><label>Код входа<input name="code" required autocomplete="one-time-code" autocapitalize="none" spellcheck="false" placeholder="Вставь код из Telegram"></label><button class="primary">Войти в кабинет →</button></form></div></section>';
}
async function refresh(){data=await api('/data');draw()}
function groupReports(items){
 const groups=new Map();
 for(const item of items){
   const key=item.vehicle||item.url;
   if(!groups.has(key))groups.set(key,new Map());
   const offers=groups.get(key);
   if(!offers.has(item.url))offers.set(item.url,item);
 }
 return [...groups.values()].map(offers=>[...offers.values()].sort((a,b)=>
   (a.price||Infinity)-(b.price||Infinity)));
}
function offerLink(item){
 return '<a target="_blank" rel="noreferrer" href="'+escape(item.url)+'">'+escape(new URL(item.url).hostname)+'</a>';
}
function priceHistory(item){
 if(!item.history.length)return '';
 return '<details><summary>История цены · '+offerLink(item)+'</summary><ul>'+item.history.map(([price,observed])=>
 '<li>'+escape(new Date(observed*1000).toLocaleString('ru-RU'))+' · '+money(price)+'</li>').join('')+'</ul></details>';
}
function reportCard(group){
 const item=group[0];
 const lines=item.card.split('\n');
 const prefix=item.name+' · ';
 const title=lines[0].startsWith(prefix)?lines[0].slice(prefix.length):item.name;
 const others=group.slice(1).map(offer=>'<li>'+offerLink(offer)+' · '+(offer.price?money(offer.price):'Цена неизвестна')+'</li>').join('');
 const profit=lines.find(line=>line.startsWith('Теоретическая прибыль:')&&line.includes('₽'));
 return '<article class="offer"><div class="row"><small>'+escape(item.mode)+' / '+escape(item.name)+'</small><span class="badge ok">Подходит</span></div><div class="offer-heading"><h2>'+escape(title)+'</h2><b>'+ (item.price?money(item.price):'Цена неизвестна')+'</b></div>'+
 (profit?'<p class="profit">'+escape(profit.split(' · ')[0])+'</p>':'')+
 '<div class="offer-actions">'+offerLink(item)+'</div><details><summary>Разбор объявления</summary><pre>'+escape(item.card)+'</pre></details>'+
 (others?'<details><summary>Другие объявления этой машины</summary><ul>'+others+'</ul></details>':'')+group.map(priceHistory).join('')+'</article>';
}
function report(){
 const items=data.items.filter(item=>!mode||item.mode===mode);
 const filters='<div class="tools"><select aria-label="Режим" id="mode"><option value="">Все режимы</option>'+opts(['интерес','перепродажа'],mode)+'</select><button data-click="refresh">Обновить</button></div>';
 let body=groupReports(items).map(reportCard).join('');
 if(!body){
   const hasFilters=Boolean(mode);
   const heading=hasFilters?'Совпадений пока нет':data.subs.length?'Ожидаем объявления':'Создай первую подборку';
   const description=hasFilters?'Попробуй другой режим.':data.subs.length?'В подборках можно посмотреть результат последней проверки.':'Выбери площадку, автомобили и бюджет. Найденные объявления появятся здесь.';
   body='<section class="empty"><div><h2>'+heading+'</h2><p>'+description+'</p><button class="primary" '+(hasFilters?'data-click="reset"':'data-tab="Подборки"')+'>'+(hasFilters?'Сбросить фильтры':'Открыть подборки')+'</button></div><div class="empty-photo" aria-hidden="true"></div></section>';
 }
 return '<div class="feed-head"><h2>Отчёты по подходящим объявлениям</h2>'+filters+'</div>'+body;
}
let listingFilters={}, listingPage=1, listingRequest=0;
function listingsView(){
 const fields=[
   ['platform','Все площадки',Object.entries(data.platforms).map(([domain,[label]])=>[domain,label])],
   ['sub','Все подборки',data.subs.map(sub=>[String(sub.id),sub.name])]
 ];
 const selects=fields.map(([name,placeholder,values])=>
   '<select name="'+name+'" aria-label="'+placeholder+'"><option value="">'+placeholder+'</option>'+
   values.map(([key,label])=>'<option value="'+escape(key)+'" '+(listingFilters[name]===key?'selected':'')+'>'+escape(label)+'</option>').join('')+'</select>').join('');
 return '<form class="listing-filters" data-action="listings"><input type="search" name="q" aria-label="Поиск по названию" placeholder="Поиск по названию" maxlength="120" value="'+escape(listingFilters.q)+'">'+selects+
   '<button class="primary">Найти</button><button type="button" data-click="reset-listings">Сбросить</button></form><div id="listing-results" aria-live="polite"></div>';
}
function listingGallery(photos){
 if(!photos?.length)return '<p class="muted photo-note">Фото ещё не получены.</p>';
 function picture(src,caption){
   const url=escape(src);
   return '<a href="'+url+'" target="_blank" rel="noopener noreferrer" aria-label="'+caption+'">'+
     '<img src="'+url+'" alt="'+caption+'" loading="lazy" decoding="async" referrerpolicy="no-referrer"><span class="photo-fallback" hidden>Снимок недоступен. Открыть ссылку ↗</span></a>';
 }
 const rest=photos.slice(1).map((src,index)=>picture(src,'Фото '+(index+2))).join('');
 return '<div class="listing-gallery">'+picture(photos[0],'Фото 1')+
   (rest?'<details><summary>Ещё фото ('+(photos.length-1)+')</summary><div class="gallery-grid">'+rest+'</div></details>':'')+'</div>';
}
app.addEventListener('error',event=>{
 const photo=event.target;
 if(photo.matches?.('.listing-gallery img')){photo.hidden=true;photo.nextElementSibling.hidden=false}
},true);
function listingCard(item){
 const fallback=item.card.split('\n')[0];
 const prefix=item.name+' · ';
 const title=item.title||(fallback.startsWith(prefix)?fallback.slice(prefix.length):'Объявление');
 const platform=data.platforms[item.platform]?.[0]||new URL(item.url).hostname;
 const stamp=item.checked?new Date(item.checked*1000).toLocaleString('ru-RU'):'';
 return '<article class="offer"><div class="row"><small>'+escape(platform)+' · '+escape(item.name)+'</small><span class="badge ok">Подходит</span></div>'+
   '<div class="offer-heading"><h2>'+escape(title)+'</h2><b>'+(item.price?money(item.price):'Цена не прочитана')+'</b></div>'+
   (item.year?'<small>Год выпуска '+escape(item.year)+'</small> ':'')+
   (stamp?'<small>Проверено '+escape(stamp)+'</small>':'')+'<div class="offer-actions">'+
   '<a href="'+escape(item.url)+'" target="_blank" rel="noopener noreferrer">Открыть на площадке ↗</a> '+(item.item_id?'<button type="button" data-recheck="'+item.item_id+'" '+(item.recheck?'disabled':'')+'>'+(item.recheck?'В очереди':'Перепроверить')+'</button>':'')+'</div>'+
   listingGallery(item.photos)+'<details><summary>Описание продавца</summary><pre>'+escape(item.description||'Описание появится после успешной проверки карточки.')+'</pre></details>'+
   (item.card?'<details><summary>Результат проверки</summary><pre>'+escape(item.card)+'</pre></details>':'')+priceHistory(item)+'</article>';
}
async function loadListings(page=1){
 const sequence=++listingRequest;
 const results=document.querySelector('#listing-results');
 if(!results)return;
 results.setAttribute('aria-busy','true');
 results.innerHTML='<p class="muted">Загружаем объявления…</p>';
 try{
   const query=new URLSearchParams({...listingFilters,page});
   const result=await api('/listings?'+query);
   if(sequence!==listingRequest||!results.isConnected)return;
   listingPage=result.page;
   if(!result.total){
     const filtered=Object.values(listingFilters).some(Boolean);
     const heading=filtered?'По этим фильтрам ничего не найдено':data.subs.length?'Ожидаем объявления':'Создай первую подборку';
     const action=filtered?'<button data-click="reset-listings">Сбросить фильтры</button>':
       '<button class="primary" data-tab="Подборки">Открыть подборки</button>';
     results.innerHTML='<section><h2>'+heading+'</h2><div class="offer-actions"></div>'+action+'</section>';
     return;
   }
   const pagination=result.pages>1?'<div class="tools pagination"><button data-listing-page="'+(result.page-1)+'" '+(result.page===1?'disabled':'')+'>← Назад</button><span>Страница '+result.page+' из '+result.pages+'</span><button data-listing-page="'+(result.page+1)+'" '+(result.page===result.pages?'disabled':'')+'>Далее →</button></div>':'';
   results.innerHTML='<p class="muted listing-count">Найдено: '+result.total+'</p>'+result.listings.map(listingCard).join('')+pagination;
 }catch(error){
   if(sequence===listingRequest&&results.isConnected)results.textContent=error.message;
 }finally{
   results.removeAttribute('aria-busy');
 }
}

const searchText=value=>String(value).toLocaleLowerCase('ru').replaceAll('ё','е').trim();
const catalogueSort=(a,b)=>a.localeCompare(b,'ru',{numeric:true});

function picker(input, choices, select, {multiple=false, cards=false}={}){
 const root=document.createElement('div');
 const toggle=document.createElement('button');
 const panel=document.createElement('div');
 const list=document.createElement('div');
 root.className='picker';
 toggle.type='button';toggle.className='picker-toggle';toggle.tabIndex=-1;
 toggle.setAttribute('aria-label','Открыть список');
 panel.className='picker-panel'+(cards?' generation-panel':'');panel.hidden=true;
 list.className='picker-list';list.id=input.id+'-list';list.setAttribute('role','listbox');
 if(multiple)list.setAttribute('aria-multiselectable','true');
 input.setAttribute('role','combobox');input.setAttribute('aria-controls',list.id);
 input.setAttribute('aria-autocomplete','list');input.setAttribute('aria-expanded','false');
 input.before(root);root.append(input,toggle,panel);panel.append(list);
 let shown=[], highlighted=-1;

 function close(){
   panel.hidden=true;
   input.setAttribute('aria-expanded','false');
   input.removeAttribute('aria-activedescendant');
 }
 function highlight(index){
   highlighted=index;
   [...list.children].forEach((option,i)=>option.classList.toggle('highlighted',i===index));
   const option=list.children[index];
   if(option){
     input.setAttribute('aria-activedescendant',option.id);
     option.scrollIntoView({block:'nearest'});
   }
 }
 function render(query=''){
   if(input.disabled){close();return}
   const words=searchText(query).split(/\s+/).filter(Boolean);
   shown=choices().filter(option=>{
     const label=searchText(option.label+' '+(option.detail||''));
     return words.every(word=>label.includes(word));
   });
   list.replaceChildren();
   input.removeAttribute('aria-activedescendant');highlighted=-1;
   shown.forEach((entry,i)=>{
     const option=document.createElement('div');
     option.className='picker-option';
     option.id=list.id+'-'+i;option.dataset.option=i;option.setAttribute('role','option');
     option.setAttribute('aria-selected',String(Boolean(entry.selected)));
     if(entry.photo){
       const img=document.createElement('img');
       img.src='/generation-photos/'+entry.photo+'.webp';img.alt='';
       img.loading='lazy';img.decoding='async';
       img.addEventListener('error',()=>img.remove(),{once:true});
       option.append(img);
     }
     const text=document.createElement('span');text.textContent=entry.label;option.append(text);
     if(entry.detail){const detail=document.createElement('small');detail.textContent=entry.detail;option.append(detail)}
     list.append(option);
   });
   if(!shown.length){const empty=document.createElement('p');empty.className='picker-empty';empty.textContent='Совпадений нет';list.append(empty)}
   panel.hidden=false;
   const room=cards&&shown.some(entry=>entry.photo)?275:185;
   const bounds=input.getBoundingClientRect();
   root.classList.toggle('opens-up',innerHeight-bounds.bottom<room&&bounds.top>room);
   input.setAttribute('aria-expanded','true');
   list.scrollTop=0;
 }
 function choose(entry){
   if(!entry)return;
   select(entry.value);
   if(multiple&&!input.disabled){input.focus({preventScroll:true});render(input.value)}
   else close();
 }
 input.addEventListener('focus',()=>render());
 input.addEventListener('click',()=>{if(panel.hidden)render()});
 input.addEventListener('input',()=>render(input.value));
 input.addEventListener('keydown',event=>{
   if(event.key==='Escape'){close();return}
   if(event.key==='ArrowDown'||event.key==='ArrowUp'){
     event.preventDefault();
     if(panel.hidden)render(input.value);
     if(shown.length)highlight(highlighted<0?(event.key==='ArrowDown'?0:shown.length-1):
       (highlighted+(event.key==='ArrowDown'?1:-1)+shown.length)%shown.length);
   }
   if(event.key==='Enter'&&!panel.hidden&&highlighted>=0){
     event.preventDefault();choose(shown[highlighted]);
   }
 });
 root.addEventListener('focusout',event=>{if(!root.contains(event.relatedTarget))close()});
 panel.addEventListener('mousedown',event=>{if(event.target.closest('[data-option]'))event.preventDefault()});
 panel.addEventListener('click',event=>{const option=event.target.closest('[data-option]');if(option)choose(shown[Number(option.dataset.option)])});
 toggle.addEventListener('mousedown',event=>event.preventDefault());
 toggle.addEventListener('click',()=>{
   if(input.disabled)return;
   if(panel.hidden){input.focus({preventScroll:true});render()}
   else close();
 });
 return {close, toggle};
}

function vehicleRow(rules=[['','','','']]){
 const block=document.createElement('div');
 block.className='vehicle';
 const picked=[0,1,2,3].map(index=>[...new Set(rules.map(rule=>rule[index]).filter(Boolean))]);
 const allBrands=Object.assign(Object.create(null),...Object.values(data.catalog));
 const id='v'+(++rowId);
 const levels=['Страна марки','Марка','Модель','Поколение'];
 const placeholders=['Любая страна','Любая марка','Любая модель','Любое поколение'];
 block.innerHTML=levels.map((label,i)=>'<div class="vehicle-field"><label for="'+id+i+'">'+label+'</label><input id="'+id+i+'" maxlength="64" autocomplete="off"><div class="chosen-values"></div></div>').join('')+
   '<div class="vehicle-actions"><button type="button" class="compact" data-popular-toggle>Все марки</button><button type="button" class="compact" aria-label="Удалить условие">Убрать условие</button></div>';
 const inputs=[...block.querySelectorAll('input')];
 const chips=[...block.querySelectorAll('.chosen-values')];
 const brandToggle=block.querySelector('[data-popular-toggle]');
 let allMakes=false;

 function available(index){
   const [countries,makes,models]=picked;
   const brands=Object.hasOwn(data.catalog,countries[0])?data.catalog[countries[0]]:allBrands;
   const options=Object.hasOwn(brands,makes[0])?brands[makes[0]]:{};
   if(index===3){
     const series=Object.hasOwn(options,models[0])?options[models[0]].split(' ').filter(Boolean):[];
     const generations=data.generations?.[makes[0]]?.[models[0]]||[];
     const photos=data.generation_photos?.[makes[0]]?.[models[0]]||{};
     const entries=generations.map(([value,label,start,end])=>({
       value,label,detail:start+(end===start?'':'–'+(end||'н. в.')),selected:picked[index].includes(value),photo:photos[value]
     }));
     return [...entries,...series.filter(value=>!entries.some(entry=>entry.value===value||entry.label===value))
       .map(value=>({value,label:value,selected:picked[index].includes(value)}))];
   }
   const names=[Object.keys(data.catalog),Object.keys(brands),Object.keys(options)][index];
   if(index===1&&!allMakes&&!inputs[index].value){
     const popular=data.popular.filter(name=>Object.hasOwn(brands,name));
     if(popular.length)return popular.map(value=>({value,label:value,selected:picked[index].includes(value)}));
   }
   return names.sort(catalogueSort).map(value=>({value,label:value,selected:picked[index].includes(value)}));
 }
 function update(){
   inputs.forEach((input,index)=>{
     const descendants=picked.slice(index+1).some(values=>values.length);
     const blocked=(index>0&&picked.slice(0,index).some(values=>values.length>1))||
       (index>=2&&!picked[index-1].length)||descendants;
     input.disabled=controls[index].toggle.disabled=blocked;
     if(blocked)controls[index].close();
     input.placeholder=blocked
       ? descendants?'Задано в условии':index===1?'Выбери одну страну':index===2?'Выбери одну марку':'Выбери одну модель'
       : picked[index].length?'Добавить ещё':placeholders[index];
     const names=new Map(available(index).map(option=>[option.value,option]));
     chips[index].replaceChildren();
     for(const value of picked[index]){
       const chip=document.createElement('button');
       const entry=names.get(value);
       const caption=entry?[entry.label,entry.detail].filter(Boolean).join(' · '):value;
       chip.type='button';chip.className='choice-chip';chip.textContent=caption+' ×';
       chip.setAttribute('aria-label','Убрать '+caption);
       chip.onclick=()=>change(index,value);
       chips[index].append(chip);
     }
   });
   brandToggle.disabled=inputs[1].disabled;
 }
 function change(index,value){
   if(picked[index].includes(value)){
     picked[index]=picked[index].filter(entry=>entry!==value);
     if(!picked[index].length)picked.slice(index+1).forEach(values=>values.splice(0));
   }else{
     picked[index].push(value);
   }
   inputs[index].value='';
   update();
 }
 const controls=inputs.map((input,index)=>picker(input,()=>available(index),value=>change(index,value),{multiple:true,cards:index===3}));

 function commitText(index){
   const input=inputs[index], value=input.value.trim();
   if(!value||input.disabled)return;
   const exact=available(index).find(option=>searchText(option.label)===searchText(value));
   if(index===0&&!exact)return;
   const chosen=exact?.value||value;
   if(!picked[index].includes(chosen))change(index,chosen);
   input.value='';
 }
 inputs.forEach((input,index)=>{
   input.addEventListener('keydown',event=>{
     if(event.key!=='Enter'||event.defaultPrevented||!input.value.trim())return;
     event.preventDefault();commitText(index);controls[index].close();
   });
   input.addEventListener('change',()=>commitText(index));
 });
 brandToggle.onclick=()=>{
   allMakes=!allMakes;
   brandToggle.textContent=allMakes?'Популярные марки':'Все марки';
   inputs[1].focus();
 };
 block.querySelector('[aria-label="Удалить условие"]').onclick=()=>block.remove();
 block.rules=()=>{
   inputs.forEach((_,index)=>commitText(index));
   if(inputs[0].value.trim())throw Error('Выбери страну из списка.');
   let rows=[[]];
   for(const values of picked)rows=rows.flatMap(row=>(values.length?values:['']).map(value=>[...row,value]));
   return rows.filter(rule=>rule.some(Boolean));
 };
 update();
 return block;
}

function groupRules(rules){
 const groups=new Map();
 for(const rule of rules){
   const depth=rule.findLastIndex(Boolean);
   const key=JSON.stringify([depth,...rule.slice(0,depth)]);
   if(!groups.has(key))groups.set(key,[]);
   groups.get(key).push(rule);
 }
 return groups.size?[...groups.values()]:[undefined];
}
let rowId=0;
function subscriptionSources(subscription){
 const sources=JSON.parse(subscription.source_urls||'{}');
 if(Object.keys(sources).length)return sources;
 const host=subscription.url?new URL(subscription.url).hostname:'avito.ru';
 const primary=Object.keys(data.platforms).find(domain=>host===domain||host.endsWith('.'+domain))||'avito.ru';
 return {[primary]:subscription.url||''};
}
function sourceFields(subscription){
 const sources=subscriptionSources(subscription);
 const platforms=Object.entries(data.platforms);
 const choices=platforms.map(([domain,[name]])=>
   '<label class="platform-choice"><input type="checkbox" data-source="'+escape(domain)+'" '+(Object.hasOwn(sources,domain)?'checked':'')+'><span>'+escape(name)+'</span></label>').join('');
 const links=platforms.map(([domain,[name,defaultUrl]])=>{
   const selected=Object.hasOwn(sources,domain);
   const value=sources[domain]===defaultUrl?'':sources[domain];
   return '<label data-source-link="'+escape(domain)+'" '+(selected?'':'hidden')+'>Ссылка на '+escape(name)+
     '<input type="url" maxlength="2048" placeholder="'+escape(defaultUrl)+'" value="'+escape(value)+'" '+(selected?'':'disabled')+'></label>';
 }).join('');
 return '<fieldset class="wide" data-required-sources><legend>Площадки</legend><div class="platform-choices">'+choices+'</div><div class="platform-links">'+links+'</div><small>Пустая ссылка использует общую выдачу. Укажи свою ссылку, если нужен конкретный регион или раздел.</small></fieldset>';
}

const rangeLabels={year:'Год выпуска',buy:'Цена покупки, ₽',sale:'Цена продажи, ₽',
 cost:'Дополнительные затраты, ₽',profit:'Прибыль, ₽'};
function rangeFields(subscription){
 const legacy={
   buy:[null,subscription.cap||null],sale:[subscription.target||null,subscription.target||null],
   cost:subscription.costs?[subscription.costs,subscription.costs]:[],
   profit:subscription.mode==='перепродажа'?[subscription.minimum??0,null]:[]
 };
 const ranges=subscription.ranges==null?legacy:JSON.parse(subscription.ranges);
 const groups=Object.entries(rangeLabels).map(([key,label])=>{
   const bounds=ranges[key]||[];
   return '<fieldset class="range-pair" data-range="'+key+'"><legend>'+label+'</legend><div class="range-inputs">'+
     ['От','До'].map((bound,index)=>{
       const value=bounds[index]??'';
       const attrs=key==='year'?'type="number" min="1885" max="2100" step="1"':
         'type="text" inputmode="numeric" data-currency '+(key==='profit'?'data-signed-currency':'');
       return '<label>'+bound+'<input '+attrs+' aria-label="'+label+' '+bound.toLowerCase()+
         '" value="'+escape(key==='year'?value:groupDigits(String(value)))+'"></label>';
     }).join('')+'</div></fieldset>';
 });
 return '<fieldset class="wide range-settings"><legend>Годы и бюджет</legend><div class="range-grid">'+groups.join('')+
   '</div><small>Пустые границы года, покупки и прибыли не ограничивают поиск. Для продажи и затрат одна заполненная граница считается фиксированной суммой. Затраты указываются без запчастей, которые радар рассчитывает отдельно.</small></fieldset>';
}
function subscriptions(){
 const x=editing||{};
 const formOpen=Boolean(editing)||data.subs.length===0;
 return '<details class="editor" '+(formOpen?'open':'')+'><summary>'+(x.id?'Изменить подборку':'Новая подборка')+'</summary><form novalidate data-action="/sub"><input type="hidden" name="id" value="'+(x.id||'')+'">'+field('name','Название',x.name,'text',true)+'<label>Режим<select name="mode">'+opts(['интерес','перепродажа'],x.mode)+'</select></label><label>Проверять каждые, мин<input type="number" name="minutes" min="10" max="1440" step="1" title="От 10 минут до суток" required value="'+escape(x.minutes||45)+'"><small>От 10 минут до суток</small></label>' + sourceFields(x) + '<fieldset class="wide"><legend>Какие автомобили искать</legend><div id="vehicleRows"></div><button type="button" data-click="addVehicle">Добавить условие</button><small>Можно выбрать несколько значений. Для другой марки со своими моделями добавь условие. <a href="/generation-photo-credits" target="_blank" rel="noopener">Авторы фото ↗</a></small></fieldset><fieldset class="wide" data-required-location><legend>Радиус поиска</legend><button type="button" data-locate>Моё местоположение</button> <small data-location-status role="status"></small><div class="geo"><div><label for="city">Город</label><input id="city" autocomplete="off" placeholder="Название или регион"></div><input name="lat" type="hidden" value="'+escape(x.lat)+'"><input name="lon" type="hidden" value="'+escape(x.lon)+'"><label>Радиус, км<input name="radius" type="number" min="0" max="20040" step="any" value="'+escape(x.radius||0)+'"></label></div><small>При выборе города радиус по умолчанию — 50 км. 0 — вся выдача. При заданном радиусе нужны координаты в карточке объявления.</small></fieldset>'+rangeFields(x)+'<button class="primary">Сохранить подборку</button></form></details>'+data.subs.map(s=>'<article><div class="row"><h3>'+escape(s.name)+'</h3><span class="badge">'+(s.active?'Активна':'На паузе')+'</span></div><p>'+escape(s.mode)+' · '+escape(Object.keys(subscriptionSources(s)).map(domain=>data.platforms[domain]?.[0]||domain).join(', '))+' · каждые '+escape(s.minutes)+' мин'+(s.radius?' · '+escape(s.radius)+' км':'')+'</p><p class="muted scan-status">'+escape(s.status)+'</p><button data-edit="'+s.id+'">Изменить</button> <button data-toggle="'+s.id+'">'+(s.active?'Пауза':'Возобновить')+'</button></article>').join('');
}
function initVehicles(){
 const rows=document.querySelector('#vehicleRows');
 if(!rows)return;
 const rules=JSON.parse(editing?.rules||'[]');
 for(const group of groupRules(rules))rows.append(vehicleRow(group));
 const form=rows.closest('form');
 const sourceLinks=new Map([...form.querySelectorAll('[data-source-link]')].map(label=>[label.dataset.sourceLink,label]));
 for(const checkbox of form.querySelectorAll('[data-source]')){
   checkbox.addEventListener('change',()=>{
     const label=sourceLinks.get(checkbox.dataset.source);
     label.hidden=!checkbox.checked;
     label.querySelector('input').disabled=!checkbox.checked;
   });
 }
 const city=document.querySelector('#city');
 const cities=Object.keys(data.cities);
 const {lat,lon,radius}=form.elements;
 const locationStatus=form.querySelector('[data-location-status]');
 const locate=form.querySelector('[data-locate]');
 city.value=cities.find(name=>data.cities[name][0]===Number(lat.value)&&data.cities[name][1]===Number(lon.value))||'';
 if(!city.value&&lat.value&&lon.value)locationStatus.textContent='Местоположение сохранено';
 let chosenCity=city.value;
 const chooseCity=name=>{
   chosenCity=city.value=name;
   locationStatus.textContent='';
   [lat.value,lon.value]=data.cities[name];
   if(Number(radius.value)===0)radius.value=50;
   if(form.dataset.validated)validateForm(form);
 };
 picker(city,()=>cities.map(name=>({value:name,label:name})),chooseCity);
 city.oninput=()=>{
   if(!chosenCity)return;
   chosenCity='';
   lat.value=lon.value='';
 };
 city.onchange=()=>{
   const exact=cities.find(name=>searchText(name)===searchText(city.value));
   if(exact)chooseCity(exact);
 };
 locate.onclick=()=>{
   if(!navigator.geolocation){fail(Error('Местоположение недоступно. Выбери город.'));return}
   locate.disabled=true;
   navigator.geolocation.getCurrentPosition(({coords})=>{
     chosenCity=city.value='';
     lat.value=coords.latitude;lon.value=coords.longitude;
     if(Number(radius.value)===0)radius.value=50;
     locationStatus.textContent='Местоположение выбрано';
     if(form.dataset.validated)validateForm(form);
     locate.disabled=false;
   },()=>{
     fail(Error('Местоположение недоступно. Выбери город.'));
     locate.disabled=false;
   },{timeout:10000});
 };
}
function partCards(quotes){
 return quotes.map(q=>{
   const analogs=q.analogs?JSON.parse(q.analogs):[];
   return '<article><div class="row"><strong>'+escape([q.brand,q.model,q.gen,q.part].join(' · '))+'</strong><b>'+money(q.price)+'</b></div>'+
     (q.article?'<p>Артикул '+escape(q.article)+'</p>':'')+
     (analogs.length?'<p>Аналоги: '+analogs.map(escape).join(', ')+'</p>':'')+
     (q.description?'<p>'+escape(q.description)+'</p>':'')+
     '<div class="row"><a href="'+escape(q.source)+'" target="_blank" rel="noopener noreferrer">Источник цены ↗</a><button type="button" data-del="'+q.id+'">Удалить цену</button></div></article>';
 }).join('')||'<p class="muted">Детали не найдены.</p>';
}
function catalogSearch(){
 const links='<p><a href="https://www.elcats.ru/" target="_blank" rel="noopener noreferrer">Elcats ↗</a> · '+
   '<a href="https://www.japancats.ru/" target="_blank" rel="noopener noreferrer">JapanCats ↗</a></p>';
 const search=data.laximo?'<form novalidate data-action="/catalog-search">'+
   '<label>Название детали или артикул<input name="q" minlength="2" maxlength="120" type="search" required></label>'+
   '<label>VIN автомобиля<input name="vin" maxlength="17" autocomplete="off" spellcheck="false"><small>Для поиска по применимости к автомобилю.</small></label>'+
   '<label class="wide catalog-consent"><input name="consent" type="checkbox"> Разрешаю отправить введённый VIN в Laximo</label>'+
   '<button class="primary">Искать в Laximo</button></form><div id="catalog-results" aria-live="polite"></div>'+
   '<p class="muted">Laximo принимает VIN, уже проиндексированные в каталоге. В Elcats и JapanCats VIN можно ввести на сайте каталога.</p>':
   '<p class="muted">Поиск из радара доступен после настройки Laximo.Search.</p>';
 return '<details class="editor"><summary>Внешние каталоги запчастей</summary>'+links+search+'</details>';
}
function catalogCards(result){
 const vehicle=result.vin_matched
   ? '<p>Поиск с учётом VIN'+(result.vehicle?' · '+escape(result.vehicle):'')+'</p>'
   : '<p class="muted">Поиск по каталогу без привязки к автомобилю.</p>';
 const cards=result.parts.map(part=>'<article><h3>'+escape(part.name||part.article)+'</h3><p>'+
   escape([part.brand,part.article,part.original?'Оригинал':''].filter(Boolean).join(' · '))+'</p>'+
   (part.crosses.length?'<p>Связанные артикулы и замены · '+escape(part.crosses.join(', '))+'</p>':'')+'<button type="button" data-catalog-article="'+escape(part.article)+'" data-crosses="'+escape(JSON.stringify(part.crosses.slice(0,15)))+'">Добавить цену по артикулу</button></article>').join('');
 return vehicle+(cards||'<p class="muted">Детали не найдены.</p>');
}
function quotes(){
 const car=[['brand','Марка'],['model','Модель'],['gen','Поколение']].map(([key,label])=>field(key,label,'','text',true)).join('');
 const vin='<label>VIN автомобиля<input name="vin" maxlength="17" autocomplete="off" spellcheck="false"></label>';
 return '<section><h2>Поиск в моих запчастях</h2><form novalidate data-action="/parts-search">'+
   '<label>Описание или артикул<input name="q" maxlength="120" type="search"></label>'+vin+
   '<button class="primary">Найти</button></form></section>'+catalogSearch()+
   '<details class="editor"><summary>Импорт каталога из CSV</summary><form novalidate data-action="/parts-import">'+
   '<label>Файл CSV<input type="file" name="catalog" accept=".csv,text/csv" required><small>UTF-8, до 500 записей и 128 КБ.</small></label>'+
   '<button class="primary">Импортировать</button>'+
   '<div class="wide"><a download="parts-template.csv" href="data:text/csv;charset=utf-8,brand%3Bmodel%3Bgen%3Bpart%3Bprice%3Bsource%3Bqual%3Barticle%3Banalogs%3Bdescription%3Bvin%0AFord%3BFocus%3B3%3B%D1%84%D0%B0%D1%80%D0%B0%3B23000%3Bhttps%3A%2F%2Fexample.com%2Fpart%3B%3BXY-202%3BBB-335%2CZZ-892%3B%3B%0A">Скачать шаблон</a> · Существующие записи с той же ссылкой и деталью сохраняются.</div></form></details>'+
   '<details class="editor"><summary>Добавить цену запчасти</summary><form novalidate data-action="/quote">'+car+
   '<label>Деталь<select name="part">'+opts(data.parts)+'</select></label>'+
   '<label>Расположение<select name="qual"><option value="">Без уточнения</option>'+opts(['передний','задний','левый','правый','передний левый','передний правый','задний левый','задний правый'])+'</select></label>'+
   field('price','Цена за штуку, ₽','','currency',true)+field('source','Ссылка на предложение','','url',true)+
   field('article','Артикул')+field('analogs','Артикулы аналогов через запятую')+vin+
   '<label class="wide">Описание<textarea name="description" rows="3" maxlength="1000"></textarea></label>'+
   '<button class="primary">Сохранить</button></form></details><div id="parts-results">'+partCards(data.quotes)+'</div>';
}
function access(){return '<section><h2>Пользователи Telegram</h2><button class="primary" data-click="invite">Создать приглашение</button><p id="invite"></p>'+data.members.map(u=>'<p class="row"><span>'+escape(u)+(u===data.uid?' · владелец':'')+'</span>'+(u===data.uid?'':'<button data-revoke="'+escape(u)+'">Отозвать доступ</button>')+'</p>').join('')+'</section>'}
function selectTab(next){
 tab=next;editing=null;msg.textContent='';draw();
 window.scrollTo(0,0);
}
navigation.onclick=e=>{const button=e.target.closest('[data-tab]');if(button)selectTab(button.dataset.tab)};
function draw(){
 document.body.classList.remove('signed-out');
 exit.hidden=false;
 document.querySelector('#identity').textContent='Telegram · '+data.uid;
 const tabs=['Объявления','Отчёты','Подборки','Цены деталей',...(data.admin?['Управление']:[])];
 if(!tabs.includes(tab))tab=tabs[0];
 navigation.innerHTML=tabs.map((name,index)=>'<button aria-current="'+(tab===name?'page':'false')+'" data-tab="'+name+'"><span aria-hidden="true" class="nav-icon n'+index+'"></span>'+name+'</button>').join('');
 app.innerHTML='<div class="page-head"><h1>'+tab+'</h1></div>'+({'Объявления':listingsView,'Отчёты':report,'Подборки':subscriptions,'Цены деталей':quotes,'Управление':access}[tab])();
 initVehicles();
 if(tab==='Объявления')loadListings(listingPage);
 document.title=tab+' · ResellerRadar';
}
let validationId=0;
function validateForm(form){
 for(const invalid of form.querySelectorAll('[data-form-invalid]')){
   invalid.removeAttribute('aria-invalid');
   invalid.removeAttribute('aria-errormessage');
   delete invalid.dataset.formInvalid;
 }
 for(const note of form.querySelectorAll('.field-error'))note.remove();

 let firstInvalid=null;
 function mark(control,message,focus=control){
   const note=document.createElement('span');
   note.className='field-error';
   note.id='field-error-'+(++validationId);
   note.textContent=message;
   control.dataset.formInvalid='';
   control.setAttribute('aria-invalid','true');
   control.setAttribute('aria-errormessage',note.id);
   if(control.tagName==='FIELDSET')control.append(note);
   else control.insertAdjacentElement('afterend',note);
   firstInvalid??=focus;
 }

 for(const control of form.querySelectorAll('input,select')){
   if(!control.willValidate)continue;
   if(control.required&&!control.value.trim()){
     mark(control,control.tagName==='SELECT'?'Выбери значение.':'Заполни поле.');
   }else if(!control.validity.valid){
     const message=control.validity.customError?control.validationMessage:
       control.type==='url'?'Проверь формат ссылки.':
       control.name==='minutes'?'Укажи интервал от 10 до 1 440 минут.':'Проверь значение.';
     mark(control,message);
   }else if(control.required&&control.matches('[data-currency]')&&Number(control.value.replace(/\s/g,''))<=0){
     mark(control,'Укажи сумму больше нуля.');
   }
 }
 const groups=[...form.querySelectorAll('[data-range]')];
 const rangeValues=Object.fromEntries(groups.map(group=>[group.dataset.range,
   [...group.querySelectorAll('input')].map(input=>input.value.replace(/\s/g,''))]));
 for(const group of groups){
   const key=group.dataset.range;
   const [lo,hi]=rangeValues[key];
   const [lower,upper]=group.querySelectorAll('input');
   if(['buy','sale'].includes(key)){
     if(lo!==''&&Number(lo)<=0)mark(lower,'Укажи сумму больше нуля.');
     if(hi!==''&&Number(hi)<=0)mark(upper,'Укажи сумму больше нуля.');
   }
   if(lo!==''&&hi!==''&&Number(lo)>Number(hi)&&!upper.dataset.formInvalid){
     mark(upper,'Значение «до» должно быть не меньше «от».');
   }
 }
 const sale=rangeValues.sale;
 if(sale&&!sale.some(Boolean)&&(form.elements.mode.value==='перепродажа'||rangeValues.profit.some(Boolean))){
   mark(form.querySelector('[data-range="sale"] input'),'Укажи хотя бы одну границу цены продажи.');
 }
 const sources=form.querySelector('[data-required-sources]');
 if(sources&&!sources.querySelector('[data-source]:checked')){
   mark(sources,'Выбери хотя бы одну площадку.',sources.querySelector('[data-source]'));
 }
 const location=form.querySelector('[data-required-location]');
 if(location&&Number(form.elements.radius.value)>0&&(!form.elements.lat.value||!form.elements.lon.value)){
   mark(location,'Выбери город или нажми «Моё местоположение».',location.querySelector('#city'));
 }
 return firstInvalid;
}

function refreshValidation(event){
 const form=event.target.closest('form');
 if(!form)return;
 if(form.dataset.validated)validateForm(form);
}
app.addEventListener('input',refreshValidation);
app.addEventListener('change',refreshValidation);

function fail(e){msg.textContent=e.message}
app.onsubmit=async e=>{
 e.preventDefault();
 const f=e.target;
 if(f.dataset.action==='listings'){
   listingFilters=Object.fromEntries(new FormData(f));
   await loadListings();
   return;
 }
 f.dataset.validated='true';
 msg.textContent='';
 const invalid=validateForm(f);
 if(invalid){invalid.focus();return}
 try{const payload=Object.fromEntries(new FormData(f));
for(const input of f.querySelectorAll('[data-currency]'))if(input.name)payload[input.name]=input.value.replace(/\s/g,'');
if(f.dataset.action==='/sub'){
 const activeLinks=[...f.querySelectorAll('[data-source-link]:not([hidden])')];
 payload.ranges=Object.fromEntries([...f.querySelectorAll('[data-range]')].map(group=>[group.dataset.range,
   [...group.querySelectorAll('input')].map(input=>input.value.replace(/\s/g,''))]));
 payload.sources=Object.fromEntries(activeLinks.map(label=>[label.dataset.sourceLink,label.querySelector('input').value.trim()]));
 payload.rules=[...f.querySelectorAll('.vehicle')].flatMap(row=>row.rules());
 if(payload.rules.length>40)throw Error('В одной подборке можно сохранить до 40 условий.');
 if(editing){for(const k of ['brand','model','gen'])payload[k]=editing[k]||''}
}
if(f.dataset.action==='/parts-import'){
 const file=f.elements.catalog.files[0];
 if(!file?.size||file.size>131072)throw Error('Выбери CSV размером до 128 КБ.');
 const csv=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());
 const result=await api('/parts-import',{csv});
 msg.textContent='Добавлено: '+result.added+'. Дубликатов пропущено: '+result.duplicates+'.';
 await refresh();
 return;
}
if(f.dataset.action==='/catalog-search'){
 const results=f.parentElement.querySelector('#catalog-results');
 const button=f.querySelector('button');
 results.textContent='Ищем в каталоге…';
 button.disabled=true;
 try{
   const result=await api(f.dataset.action,payload);
   if(results.isConnected)results.innerHTML=catalogCards(result);
 }catch(e){
   if(results.isConnected)results.textContent=e.message;
 }finally{button.disabled=false}
 return;
}
if(f.dataset.action==='/parts-search'){
 const results=document.querySelector('#parts-results');
 const result=await api(f.dataset.action,payload);
 if(results?.isConnected)results.innerHTML=partCards(result.quotes);
 return;
}
await api(f.dataset.action,payload);editing=null;msg.textContent=f.dataset.action==='/login'?'':'Сохранено';await refresh()}catch(e){fail(e)}};
app.onchange=e=>{if(e.target.id==='mode'){mode=e.target.value;draw()}};
app.onclick=async e=>{let d=(e.target.closest("button")||e.target).dataset;try{
if(d.catalogArticle){
 const form=app.querySelector('form[data-action="/quote"]');
 const crosses=JSON.parse(d.crosses).filter(article=>!/[;,\n]/.test(article));
 while(crosses.join(', ').length>800)crosses.pop();
 form.elements.article.value=d.catalogArticle;
 form.elements.analogs.value=crosses.join(', ');
 form.closest('details').open=true;
 form.scrollIntoView({block:'nearest'});
 form.elements.brand.focus({preventScroll:true});
 return;
}
if(d.recheck){
 const button=e.target.closest('button');
 await api('/recheck',{item_id:d.recheck});
 button.disabled=true;button.textContent='В очереди';
 return;
}if(d.listingPage){await loadListings(Number(d.listingPage));document.querySelector('.listing-filters')?.scrollIntoView();return}if(d.click==='reset-listings'){listingFilters={};listingPage=1;draw();return}if(d.click==="reset"){mode="";draw();return}if(d.click==="addVehicle"){document.querySelector("#vehicleRows").append(vehicleRow())}else if(d.tab){tab=d.tab;editing=null;msg.textContent='';draw()}else if(d.edit){editing=data.subs.find(s=>s.id==d.edit);draw();window.scrollTo(0,0)}else if(d.toggle){await api('/toggle',{id:d.toggle});await refresh()}else if(d.del&&confirm('Удалить цену?')){await api('/delquote',{id:d.del});await refresh()}else if(d.revoke&&confirm('Отозвать доступ и отключить подборки пользователя?')){await api('/revoke',{member:d.revoke});await refresh()}else if(d.click==='invite'){document.querySelector('#invite').textContent='Команда для нового пользователя: '+(await api('/invite',{})).invite}else if(d.click==='refresh')await refresh()}catch(e){fail(e)}};
exit.onclick=async()=>{try{await api('/logout',{});tab='Объявления';listingFilters={};listingPage=1;editing=null;msg.textContent='';login()}catch(e){fail(e)}};
refresh().catch(e=>{if(data||e.message!=='Требуется вход')fail(e)});
