
const app=document.querySelector('#app'), msg=document.querySelector('#message'), exit=document.querySelector('#exit');
let data, tab='Отчёты', filter='', mode='', editing=null;
const escape=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money=v=>Number(v).toLocaleString('ru-RU')+' ₽';
const statuses={ok:'Подходит',review:'Нужна проверка',risk:'Стоп-признак'};
function opts(values,current){return values.map(v=>'<option '+(v===current?'selected':'')+'>'+escape(v)+'</option>').join('')}
function field(k,label,value='',type='text',required=false){return '<label>'+label+'<input name="'+k+'" type="'+type+'" value="'+escape(value)+'" '+(required?'required':'')+(type==='number'?' min="0" max="1000000000000"':'')+'></label>'}
async function api(url,payload){const r=await fetch(url,payload?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}:{});const res=await r.json();if(!r.ok){if(r.status===401)login();throw Error(res.error||'Ошибка запроса')}return res}
function login(){data=null;exit.hidden=true;document.querySelector('#identity').textContent='';app.innerHTML='<section id="login"><h1>Личный кабинет</h1><p>Отправь боту команду <b>/web</b> и введи полученный одноразовый код.</p><form data-action="/login">'+field('code','Код из Telegram','','text',true)+'<button class="primary">Войти</button></form></section>'}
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
   Number(b.state==='ok')-Number(a.state==='ok')||(a.price||Infinity)-(b.price||Infinity)));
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
 const i=group[0];
 const other=group.slice(1).map(offer=>'<li>'+offerLink(offer)+' · '+(offer.price?money(offer.price):'Цена неизвестна')+'</li>').join('');
 return '<article><div class="row"><h3>'+escape(i.name)+'</h3><span class="badge '+(i.state==='review'?'warn':i.state)+'">'+statuses[i.state]+'</span></div><pre>'+escape(i.card)+'</pre>'+offerLink(i)+(other?'<details><summary>Другие объявления этой машины</summary><ul>'+other+'</ul></details>':'')+group.map(priceHistory).join('')+'</article>';
}
function report(){let items=data.items.filter(i=>(!filter||i.state===filter)&&(!mode||i.mode===mode));return '<div class="stats">'+[['Подходят','ok'],['На проверке','review'],['Стоп-признаки','risk']].map(([n,s])=>'<div class="stat">'+n+'<strong>'+data.items.filter(x=>x.state===s).length+'</strong></div>').join('')+'</div><div class="tools"><select aria-label="Статус" id="filter"><option value="">Все статусы</option>'+Object.entries(statuses).map(([k,v])=>'<option value="'+k+'" '+(k===filter?'selected':'')+'>'+v+'</option>').join('')+'</select><select aria-label="Режим" id="mode"><option value="">Все режимы</option>'+opts(['интерес','перепродажа'],mode)+'</select><button data-click="refresh">Обновить</button></div>'+ (groupReports(items).map(reportCard).join('')||'<section>Здесь появятся отчёты по объявлениям. Источники и состояние опроса доступны в подборках.</section>')}
function vehicleRow(rule=['','','','']){
 const levels=['Страна марки','Марка','Модель','Поколение'];
 const block=document.createElement('div');
 block.className='vehicle';
 const names=rule.slice();
 const id='v'+(++rowId);
 function choices(i){
   const country=data.catalog[names[0]]||Object.assign({},...Object.values(data.catalog));
   const models=country[names[1]]||{};
   return [Object.keys(data.catalog),Object.keys(country),Object.keys(models),(models[names[2]]||'').split(' ').filter(Boolean)][i];
 }
 block.innerHTML=levels.map((label,i)=>'<label>'+label+'<input data-level="'+i+'" list="'+id+i+'" maxlength="64" placeholder="'+['Любая','Любая','Любая','Любое'][i]+'"><datalist id="'+id+i+'"></datalist></label>').join('')+'<button type="button" aria-label="Удалить условие">Убрать</button>';
 const inputs=[...block.querySelectorAll('input')];
 function update(){
   inputs.forEach((el,i)=>{
     el.disabled=i>=2&&!names[i-1];
     el.value=names[i];
     block.querySelectorAll('datalist')[i].innerHTML=choices(i).sort((a,b)=>a.localeCompare(b,'ru')).map(v=>'<option value="'+escape(v)+'"></option>').join('');
   });
 }
 inputs.forEach((el,i)=>el.oninput=()=>{
   names[i]=el.value;
   for(let j=i+1;j<names.length;j++)names[j]='';
   update();
 });
 block.querySelector('button').onclick=()=>block.remove();
 update();return block;
}
let rowId=0;
function subscriptions(){
 const x=editing||{};
 const host=x.url?new URL(x.url).hostname:'www.avito.ru';
 const platform=Object.keys(data.platforms).find(p=>host===p||host.endsWith('.'+p))||'avito.ru';
 return '<section><h2>'+(x.id?'Изменить подборку':'Новая подборка')+'</h2><form data-action="/sub"><input type="hidden" name="id" value="'+(x.id||'')+'">'+field('name','Название',x.name,'text',true)+'<label>Режим<select name="mode">'+opts(['интерес','перепродажа'],x.mode)+'</select></label><label>Площадка<select name="platform">'+Object.entries(data.platforms).map(([p,[name]])=>'<option value="'+escape(p)+'" '+(p===platform?'selected':'')+'>'+escape(name)+'</option>').join('')+'</select></label><label>Проверять каждые, мин<input type="number" name="minutes" min="10" max="1440" step="1" required value="'+escape(x.minutes||45)+'"></label><div class="wide">'+field('url','Ссылка на региональную или сохранённую выдачу (по желанию)',x.url||'','url')+'</div><fieldset class="wide"><legend>Какие автомобили искать</legend><div id="vehicleRows"></div><button type="button" data-click="addVehicle">Добавить условие</button><small>Достаточно совпадения с одной строкой. Пустой список включает все марки.</small></fieldset><fieldset class="wide"><legend>Радиус поиска</legend><button type="button" data-click="locate">Моё местоположение</button><div class="geo"><label>Центр поиска<select id="city"><option value="">Свои координаты</option>'+opts(Object.keys(data.cities))+'</select></label><label>Широта<input name="lat" type="number" step="any" min="-90" max="90" value="'+escape(x.lat)+'"></label><label>Долгота<input name="lon" type="number" step="any" min="-180" max="180" value="'+escape(x.lon)+'"></label><label>Радиус, км<input name="radius" type="number" min="0" max="20040" step="any" value="'+escape(x.radius||0)+'"></label></div><small>0 — вся выдача. При заданном радиусе нужны координаты в карточке объявления.</small></fieldset>'+[['cap','Потолок цены, ₽'],['target','Цена перепродажи, ₽'],['costs','Работы и прочие расходы, ₽'],['minimum','Минимальная прибыль, ₽']].map(([k,n])=>field(k,n,x[k]||0,'number')).join('')+'<button class="primary">Сохранить подборку</button></form></section>'+data.subs.map(s=>'<article><div class="row"><h3>'+escape(s.name)+'</h3><span class="badge">'+(s.active?'Активна':'На паузе')+'</span></div><p>'+escape(s.mode)+' · '+escape(new URL(s.url).hostname)+' · каждые '+escape(s.minutes)+' мин'+(s.radius?' · '+escape(s.radius)+' км':'')+'</p><p class="muted">'+escape(s.status)+'</p><button data-edit="'+s.id+'">Изменить</button> <button data-toggle="'+s.id+'">'+(s.active?'Пауза':'Возобновить')+'</button></article>').join('');
}
function initVehicles(){
 const rows=document.querySelector('#vehicleRows');
 if(!rows)return;
 const rules=JSON.parse(editing?.rules||'[]');
 for(const rule of rules.length?rules:[['','','','']])rows.append(vehicleRow(rule));
 const form=rows.closest('form');
 form.elements.platform.onchange=()=>{form.elements.url.value=''};
 document.querySelector('#city').onchange=e=>{
   const coords=data.cities[e.target.value];
   if(coords){form.elements.lat.value=coords[0];form.elements.lon.value=coords[1]}
 };
 for(const k of ['lat','lon'])form.elements[k].oninput=()=>{document.querySelector('#city').value=''};
}
function quotes(){return '<section><h2>Добавить цену запчасти</h2><form data-action="/quote">'+[['brand','Марка'],['model','Модель'],['gen','Поколение']].map(([k,n])=>field(k,n,'','text',true)).join('')+'<label>Деталь<select name="part">'+opts(data.parts)+'</select></label><label>Расположение<select name="qual"><option value="">Без уточнения</option>'+opts(['передний','задний','левый','правый','передний левый','передний правый','задний левый','задний правый'])+'</select></label>'+field('price','Цена за штуку, ₽','','number',true)+field('source','Ссылка на предложение','','url',true)+'<button class="primary">Добавить цену</button></form></section>'+data.quotes.map(q=>'<article><div class="row"><strong>'+escape([q.brand,q.model,q.gen,q.part].join(' · '))+'</strong><b>'+money(q.price)+'</b></div><div class="row"><a href="'+escape(q.source)+'" target="_blank" rel="noreferrer">Источник цены ↗</a><button data-del="'+q.id+'">Удалить цену</button></div></article>').join('')}
function access(){return '<section><h2>Пользователи Telegram</h2><button class="primary" data-click="invite">Создать приглашение</button><p id="invite"></p>'+data.members.map(u=>'<p class="row"><span>'+escape(u)+(u===data.uid?' · владелец':'')+'</span>'+(u===data.uid?'':'<button data-revoke="'+escape(u)+'">Отозвать доступ</button>')+'</p>').join('')+'</section>'}
function draw(){exit.hidden=false;document.querySelector('#identity').textContent='Telegram · '+data.uid;const tabs=['Отчёты','Подборки','Цены деталей',...(data.admin?['Управление']:[])];app.innerHTML='<h1>'+tab+'</h1><nav>'+tabs.map(t=>'<button aria-current="'+(tab===t)+'" data-tab="'+t+'">'+t+'</button>').join('')+'</nav>'+({'Отчёты':report,'Подборки':subscriptions,'Цены деталей':quotes,'Управление':access}[tab])();initVehicles()}
function fail(e){msg.textContent=e.message}
app.onsubmit=async e=>{e.preventDefault();let f=e.target;try{const payload=Object.fromEntries(new FormData(f));
if(f.dataset.action==='/sub'){
 payload.rules=[...f.querySelectorAll('.vehicle')].map(row=>[...row.querySelectorAll('input')].map(el=>el.value.trim())).filter(rule=>rule.some(Boolean));
 if(editing){for(const k of ['brand','model','gen'])payload[k]=editing[k]||''}
 if(Number(payload.radius)>0&&(payload.lat===''||payload.lon===''))throw Error('Выбери центр поиска или введи координаты.');
}
await api(f.dataset.action,payload);editing=null;msg.textContent=f.dataset.action==='/login'?'':'Сохранено';await refresh()}catch(e){fail(e)}};
app.onchange=e=>{if(e.target.id==='filter'){filter=e.target.value;draw()}if(e.target.id==='mode'){mode=e.target.value;draw()}};
app.onclick=async e=>{let d=e.target.dataset;try{if(d.click==="locate"){
 const form=e.target.closest('form');
 if(!navigator.geolocation)throw Error('Геолокация недоступна. Введи координаты.');
 navigator.geolocation.getCurrentPosition(pos=>{form.elements.lat.value=pos.coords.latitude.toFixed(5);form.elements.lon.value=pos.coords.longitude.toFixed(5);form.querySelector('#city').value=''},()=>fail(Error('Координаты недоступны. Выбери город или введи точку вручную.')),{timeout:10000});
}else if(d.click==="addVehicle"){document.querySelector("#vehicleRows").append(vehicleRow())}else if(d.tab){tab=d.tab;editing=null;msg.textContent='';draw()}else if(d.edit){editing=data.subs.find(s=>s.id==d.edit);draw();window.scrollTo(0,0)}else if(d.toggle){await api('/toggle',{id:d.toggle});await refresh()}else if(d.del&&confirm('Удалить цену?')){await api('/delquote',{id:d.del});await refresh()}else if(d.revoke&&confirm('Отозвать доступ и отключить подборки пользователя?')){await api('/revoke',{member:d.revoke});await refresh()}else if(d.click==='invite'){document.querySelector('#invite').textContent='Команда для нового пользователя: '+(await api('/invite',{})).invite}else if(d.click==='refresh')await refresh()}catch(e){fail(e)}};
exit.onclick=async()=>{try{await api('/logout',{});tab='Отчёты';editing=null;msg.textContent='';login()}catch(e){fail(e)}};
refresh().catch(e=>{if(data||e.message!=='Требуется вход')fail(e)});
