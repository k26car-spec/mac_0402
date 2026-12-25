(function(){
'use strict';
const pass=f=>f.wins>30&&f.median>0&&f.c>f.m20;
function shortlist(history,depth) {
 const {dates,closes}=history, asof=dates.at(-1);
 if(!asof||asof!==depth.date||!/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(asof)||dates.some((v,i)=>i&&v<=dates[i-1]))throw Error('資料尚未同步');
 if(!url(depth.source)||depth.top.length!==40||new Set(depth.top.map(x=>x[0])).size!==40||depth.top.some(([id,name,v,c,r,a],i)=>!name||!Number.isFinite(a)||!(v>0&&c>0&&a>0)||r!==i+1||(i&&a>depth.top[i-1][5])))throw Error('成交額榜不完整');
 const stocks=depth.top.filter(([id,name,,p])=>/^[1-9]\d{3}$/.test(id)&&name&&closes[id]?.length===dates.length&&p===closes[id].at(-1));
 if(stocks.length<15||stocks.length!==depth.top.filter(x=>/^[1-9]\d{3}$/.test(x[0])).length)throw Error('行情或股號不符');
 const avg=a=>a.reduce((s,x)=>s+x,0)/a.length;
 const frame=(prices,i)=>{
   const a=prices.slice(i-19,i+1);
   if(a.length!==20||a.some(x=>!(Number.isFinite(x)&&x>0)))return;
   const c=a[19],ret=n=>100*(c/a[19-n]-1),ma=n=>avg(a.slice(-n));
   const daily=a.slice(1).map((x,k)=>100*(x/a[k]-1));
   if(daily.some(v=>Math.abs(v)>10.15))return;
   const vol=Math.sqrt(avg(daily.map(x=>(x-avg(daily))**2)));
   const m5=ma(5),m20=ma(20),hi=Math.max(...a),lo=Math.min(...a.slice(-5)),r5=ret(5),r1=ret(1);
   return {c,r1,r5,m5,m20,hi,lo,vol,features:[r1/3,ret(3)/5,r5/6,(c/m20-1)*12,(c/m5-1)*22,vol/2]};
 };
 const pool=[],live=[];
 for(const [id,name,volume,,turnRank,amount] of stocks){
   const p=closes[id];
   for(let i=Math.max(19,dates.length-70);i<=dates.length-4;i++){
     const f=frame(p,i);
     const path=p.slice(i,i+4);
     if(!f||path.some((v,k)=>!(Number.isFinite(v)&&v>0)||(k&&Math.abs(v/path[k-1]-1)>.1015)))continue;
     pool.push({i,v:f.features,y:net(path[1],path[3])});
   }
   const f=frame(p,dates.length-1);
   if(!f)continue;
   const r3=100*(f.c/p.at(-4)-1);
   live.push({id,name,volume,turnRank,amount,r3,...f});
 }
 const rank=[];
 for(const f of live){
   const ordered=pool.map(p=>({...p,d:p.v.reduce((s,v,j)=>s+(v-f.features[j])**2,0)})).sort((a,b)=>a.d-b.d);
   const counts={},near=[];
   for(const r of ordered){
     if((counts[r.i]||0)>=3)continue;
     counts[r.i]=(counts[r.i]||0)+1;near.push(r.y);
     if(near.length===60)break;
   }
   if(near.length<60)continue;
   near.sort((a,b)=>a-b);
   const median=(near[29]+near[30])/2,wins=near.filter(y=>y>0).length;
   const strength=live.filter(x=>x.r3<f.r3).length/Math.max(1,live.length-1);
   const score=60*(40-f.turnRank)/39+40*strength;
   rank.push({...f,wins,median,score,q20:near[12]});
 }
 return {asof,n:stocks.length,candidates:rank.sort((a,b)=>b.score-a.score||a.id.localeCompare(b.id))};
}
function net(entry,exit){return 100*(exit*(1-.001425-.003)/(entry*(1+.001425))-1)}

function tick(x,up=false){
 const t=x<10?.01:x<50?.05:x<100?.1:x<500?.5:x<1000?1:5;
 return +((up?Math.ceil(x/t-1e-8):Math.floor(x/t+1e-8))*t).toFixed(2)
}
function prepare(h,d){
 const {asof,n,candidates}=shortlist(h,d);
 return {date:asof,n,version:3,market:d,items:candidates.slice(0,10).map(({features,...f})=>{
 const entry=tick(Math.min(f.c,Math.max(f.m5,f.c*(1-Math.min(.012,f.vol*.0035)))));
 const stop=tick(entry*(1-Math.max(.018,.0125*f.vol)));
 const target=tick(entry+1.8*(entry-stop),true);
 return {...f,entry,stop,target,eligible:pass(f)&&f.c>=f.m5&&f.r3>0&&f.r1<7&&f.r5<15,approved:false}
 })}
}
const day=s=>/^\d{4}-\d\d-\d\d$/.test(s);
const url=s=>/^https:\/\//.test(s);
function validate(b){
 if(!day(b.date)||!b.created||!b.summary||![2,3].includes(b.version)||b.items.length>10||new Set(b.items.map(f=>f.id)).size!==b.items.length)throw Error('批次錯誤');
 if(b.version===3&&(b.market?.date!==b.date||!url(b.market.source)||b.market.top.length!==40))throw Error('缺當日成交榜');
 for(const f of b.items){
 if(b.version===3){
 const q=b.market.top[f.turnRank-1];
 if(q?.[0]!==f.id||q[3]!==f.c||q[5]!==f.amount||!Number.isFinite(f.r3)||f.approved&&(!(f.mv5>0&&f.volume>=f.mv5&&f.r3>0&&f.c>=f.m5&&f.r1<7&&f.r5<15)||!url(f.volLink)))throw Error('熱度資料不符 '+f.id)
 }
 if(!/^\d{4}$/.test(f.id)||!(f.stop>0&&f.stop<f.entry&&f.entry<=f.c&&f.entry<f.target)||!f.analysis||!f.risk||typeof f.approved!=='boolean')throw Error(f.id);
 const data=f.volume>0&&url(f.source)&&url(f.link)&&f.news&&day(f.newsDate)&&f.newsDate<=b.date&&[f.flow,f.flow3].every(a=>a?.length===3&&a.every(Number.isFinite));
 if(!data&&!f.missing||f.approved&&(!data||f.missing||!pass(f)||!f.eligible||f.flow3.reduce((a,x)=>a+x,0)<=0))throw Error('未通過風控 '+f.id);
 }
 return b
}
function review(b,h,bars){
 validate(b);
 const i=h.dates.indexOf(b.date),dates=h.dates.slice(i+1,i+4);
 if(i<0||dates.length!==3||dates.some((v,k)=>!day(v)||v<=(dates[k-1]||b.date)))throw Error('未到期或交易日不完整');
 const rows=b.items.map(({id,approved,entry,stop,target})=>{
 const row={id,approved};let buy;
 for(const date of dates){
 const bar=bars[id]?.[date],{o,h:high,l,c,source,flag}=bar||{};
 if(flag||!url(source)||![o,high,l,c].every(v=>Number.isFinite(v)&&v>0)||high<Math.max(o,c)||l>Math.min(o,c)||high===l||h.closes[id]?.[h.dates.indexOf(date)]!==c)return {...row,state:'待核',date};
 if(!buy){
 if(o>entry||o<=stop)return {...row,state:'未成交',date};
 buy=o;
 }
 let sell,reason;
 if(o<=stop){sell=o;reason='跳空停損'}
 else if(o>=target){sell=target;reason='跳空停利'}
 else if(l<=stop){sell=stop;reason=high>=target?'同日雙觸，先停損':'停損'}
 else if(high>=target){sell=target;reason='停利'}
 else if(date===dates[2]){sell=c;reason='到期'}
 if(sell)return {...row,state:'結算',date,buy,sell,reason,pct:net(buy,sell)};
 }
 });
 return {date:b.date,dates,bars,rows}
}
function stats(rows){
 const settled=rows.filter(r=>r.state==='結算'),wins=settled.filter(r=>r.pct>0).length,n=settled.length;
 return {n,wins,avg:n?settled.reduce((s,r)=>s+r.pct,0)/n:null,miss:rows.filter(r=>r.state==='未成交').length,unknown:rows.filter(r=>r.state==='待核').length}
}
if(typeof module!=='undefined'){module.exports={prepare,review,validate,stats};return}
const fmt=x=>Number.isFinite(x)?x.toLocaleString('zh-TW',{maximumFractionDigits:2}):'—',pct=x=>Number.isFinite(x)?x.toFixed(2)+'%':'尚無樣本';
async function get(file){const r=await fetch('picks/'+file+'.json',{cache:'no-store'});if(!r.ok)throw Error(file);return r.json()}
async function show(box){
 const root=document.createElement('div');box.replaceChildren(root);root.textContent='讀取雲端研究紀錄…';
 const index=await get('index'),dates=index.dates.filter(day).sort().reverse();
 const all=Object.values(index.reviews).flatMap(x=>x.rows);
 function el(p,tag,t='',css=''){let e=document.createElement(tag);e.className=css;e.textContent=t;p.append(e);return e}
 function link(p,t,href){if(url(href)){let a=el(p,'a',t);a.href=href;a.target='_blank';a.rel='noopener noreferrer'}}
 let seq=0;
 async function draw(date){
 const token=++seq,b=validate(await get(date)),result=index.reviews[date];if(seq!==token||date!==b.date)return;
 const heat=b.version===3?b:date===dates[0]&&b.version===2?await get('heat-preview').catch(()=>null):null;
 if(seq!==token)return;
 root.replaceChildren();
 if(heat?.date===date){
 const panel=el(root,'details','','more');panel.open=b.version===2;
 el(panel,'summary',date+'　上市熱門股前 10 名　／　'+(b.version===2?'新規則試算':'入榜原因'));
 el(panel,'div','從當日成交金額前 40 名排除 ETF，再按成交排名 60% 和近 3 日漲幅排名 40% 排序。熱度不代表獲利機率。'+(b.version===2?' 試算不計入績效，原始紀錄保留在下方。':''),'sub');
 const grid=el(panel,'div','','list');
 for(const [i,f] of [null,...heat.items].entries()){
 const rr=el(grid,'div','','row '+(i?'stock':'captions'));
 const a=i?[f.name,'#'+f.turnRank,fmt(f.amount),pct(f.r3),f.r3>=10?'急漲':f.r3<0?'近跌':f.r1<0?'回落':f.r1>=7?'急彈':'觀察']:['股票','成交排名','金額／億','近 3 日','走勢'];
 a.forEach((x,j)=>{let cell=el(rr,'span',x,i&&j===3?f.r3>0?'pos':'neg':'');if(i&&!j)el(cell,'small',f.id)})
 }
 link(panel,'查閱成交金額榜',heat.market.source);
 if(b.version===2)el(root,'h3','原始選股紀錄 · 舊版','topline')
 }
 let hero=el(root,'div','','hero');
 el(hero,'div',date+'　／　雲端研究紀錄　·　'+(result?'已覆盤至 '+result.dates[2]:'待滿 3 個交易日'),'date');
 el(hero,'h2','AI 3 日選股　'+b.items.filter(f=>f.approved).length+' 檔通過');
 el(hero,'div',b.summary);el(hero,'div','建檔 '+b.created+'　｜　模擬研究，未下單','date');
 let top=el(root,'div','','topline');el(top,'b','盤後名單 · '+b.items.length+' 檔');
 let sel=el(top,'select');sel.setAttribute('aria-label','選擇研究日期');for(let d of dates)el(sel,'option',d).value=d;sel.value=date;
 sel.onchange=()=>draw(sel.value).catch(()=>{sel.value=date;alert('該日紀錄尚未同步')});
 el(root,'div','次日只看開盤，須高於停損且不超過進場上限。點股票看依據與覆盤。','sub');
 let list=el(root,'div','','list');
 function row(p,tag,vals,cls){const r=el(p,tag,'','row '+cls);return vals.map(v=>el(r,'span',v))}
 row(list,'div',['股票','進場上限','停利','停損',result?'淨報酬':'判斷'],'captions');
 for(let f of b.items){
 const det=el(list,'details','','stock'),r=result?.rows.find(x=>x.id===f.id);
 let cells=row(det,'summary',[f.name,fmt(f.entry),fmt(f.target),fmt(f.stop),r?r.state==='結算'?pct(r.pct):r.state:f.approved?'通過':'觀察'],'');
 el(cells[0],'small',f.id);cells[2].className='pos';cells[3].className='neg';
 const body=el(det,'div','','body3');
 if(b.version===3){
 el(body,'p','上市成交額第 '+f.turnRank+' 名　'+fmt(f.amount)+' 億元　／　3 日 '+pct(f.r3)+'　／　熱度 '+fmt(f.score)+' 分');
 el(body,'p','5 日量比 '+(f.mv5>0?fmt(f.volume/f.mv5)+' 倍':'待核')+'　日 K / D　'+fmt(f.k)+' / '+fmt(f.d));
 link(body,'量能資料',f.volLink);link(body,'日 KD 來源',f.kdLink)
 }
 el(body,'b',(f.approved?'通過':'觀察')+' ｜ '+f.analysis);
 if(r)el(body,'p',r.state==='結算'?r.date+' '+r.reason+'　開盤買入 '+fmt(r.buy)+' → 賣出 '+fmt(r.sell)+'　扣費後 '+pct(r.pct):r.date+' '+r.state);
 el(body,'p','反方觀點　'+f.risk);
 el(body,'p','量價　收 '+fmt(f.c)+'（'+pct(f.r1)+'）／ 5 日漲跌 '+pct(f.r5)+' ／ '+fmt(f.volume)+' 張');
 el(body,'p','技術　5 日線 '+fmt(f.m5)+' ／ 20 日線 '+fmt(f.m20)+' ／ 近 20 日收盤高點 '+fmt(f.hi));
 el(body,'p','法人買賣超（張）　外資、投信、自營商');
 el(body,'p','當日　'+(f.flow||[]).map(fmt).join(' ／ ')+'　｜　近三日　'+(f.flow3||[]).map(fmt).join(' ／ '));
 el(body,'p','產業　'+(f.newsDate||'')+' '+(f.news||'資料不足'));
 if(f.missing)el(body,'p','資料不足　'+f.missing);
 el(body,'p','歷史相似走勢 60 筆，淨利為正 '+f.wins+' 筆，中位數 '+pct(f.median)+'。僅供篩選。','sub');
 let a=el(body,'div','','sources');link(a,'量價與籌碼',f.source);link(a,'消息來源',f.link);link(a,'成交依據',result?.bars?.[f.id]?.[r?.date]?.source)
 }
 if(result)el(root,'div','本批檢討　'+result.note,'more');
 el(root,'h3','累計覆盤 · '+Object.keys(index.reviews).length+' 批已到期，'+dates.filter(d=>!index.reviews[d]).length+' 批待驗','topline');
 for(const [label,rows] of [['AI 通過風控',all.filter(r=>r.approved)],['全名單模擬（含觀察）',all]]){
 const s=stats(rows);el(root,'b',label+'　'+s.wins+' 勝 / '+s.n+' 筆結算');
 let grid=el(root,'div','','stats');
 for(let [key,val] of [['成交勝率',pct(s.n?s.wins*100/s.n:null)],['平均淨報酬',pct(s.avg)],['未成交',s.miss+' 筆'],['待核',s.unknown+' 筆']]){
 let cell=el(grid,'div');el(cell,'small',key);el(cell,'b',val)}
 }
 let rules=el(root,'details','','more');el(rules,'summary','選股、價格與勝率怎麼算？');
 for(let t of [b.version===3?'每日重選上市成交額前 40 名中的普通股，排除歷史不足及價格異常者。成交排名第 1 名得 60 分、第 40 名得 0 分，近三日漲幅依相對排名另加 0 至 40 分。量低於 5 日均量或漲幅過熱僅觀察。相似樣本採次日至第 3 日收盤。':'當批比對 '+b.n+' 檔大型股，取站上或持平 5 日線、近 5 日上漲未滿 15% 等條件的前 10 檔。相似樣本採次日收盤至第 3 日收盤，可能重疊，並非實際勝率。','通過需高於月線、相似樣本過半獲利且中位數為正、三日法人合計買超、資料完整及研究風控同意。','進場取 5 日線與收盤回落 0.35 倍日波動較高者，回落最多 1.2%。停損距離取 1.8% 與 1.25 倍波動較大者，停利抓 1.8 倍價差，按跳動單位取整。','第 1 日以符合條件的開盤價模擬買入。跳空跌破停損按開盤，跳空越過停利按目標，同日雙觸先計停損。第 3 日仍持有按收盤結算。異常行情待核。','買賣各估 0.1425% 手續費、賣出估 0.3% 稅，不含最低費、滑價及成交限制。勝率為淨利正數筆數除以結算筆數。每筆等權，非帳戶報酬，不保證獲利。'])el(rules,'p',t,'sub');
 }
 await draw(dates[0])
}
window.ThreeCloud={show};
})();