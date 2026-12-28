(function(){
'use strict';
const pass=f=>f.wins>30&&f.median>0&&f.c>f.m20;
function net(entry,exit){return 100*(exit*(1-.001425-.003)/(entry*(1+.001425))-1)}

function tick(x,up=false){
 const t=x<10?.01:x<50?.05:x<100?.1:x<500?.5:x<1000?1:5;
 return +((up?Math.ceil(x/t-1e-8):Math.floor(x/t+1e-8))*t).toFixed(2)
}
const sum=a=>a.reduce((s,x)=>s+x,0), avg=a=>sum(a)/a.length;
const vec=(a,n)=>Array.isArray(a)&&a.length===n&&a.every(Number.isFinite);
function screen(m){
 const {dates,boards}=m;
 if(dates.length!==7||dates.some((d,i)=>!day(d)||(i&&dates[i-1]>=d)))throw Error('交易日錯誤');
 const pool=[],seen=new Set(),coverage={};
 for(const board of ['上市','上櫃']){
  const {source,date,rows}=boards[board]||{};
  if(date!==dates.at(-1)||!url(source)||rows?.length!==40)throw Error(board+'榜單不完整');
  let checked=0,excluded=0;
  for(const [i,x] of rows.entries()){
   const {id,name,amount,c,prices,volumes,flows,volLink,chipLink}=x;
   if(!id||!name||seen.has(id)||!Number.isFinite(amount)||amount<=0||!Number.isFinite(c)||c<=0||i&&amount>rows[i-1].amount)throw Error('榜單不符 '+id);
   seen.add(id);
   if(!/^[1-9]\d{3}$/.test(id)||x.exclude){excluded++;continue}
   if(!vec(prices,6)||prices.at(-1)!==c||prices.some(p=>p<=0)||!url(volLink))continue;
   const ret=n=>100*(c/prices[5-n]-1),r1=ret(1),r3=ret(3),r5=ret(5),m5=avg(prices.slice(1));
   const moves=prices.slice(1).map((p,k)=>100*(p/prices[k]-1));
   if(r1<=0||r1>=4-1e-8||r3>=6-1e-8||r5>=9-1e-8||c<m5||c>m5*1.04||moves.some(a=>a>=6-1e-8||a< -10.1)){checked++;continue}
   if(!vec(volumes,7)||volumes.some(v=>v<=0)||flows?.length!==3||!flows.every(a=>vec(a,3))||!url(chipLink))continue;
   checked++;
   const volume=volumes[6],ratio=volume/avg(volumes.slice(1,6)),prevRatio=volumes[5]/avg(volumes.slice(0,5));
   const flow=flows[2],flow3=flow.map((_,k)=>sum(flows.map(v=>v[k]))),today=sum(flow),before=sum(flow3)-today;
   const flip=before<=0;
   if(ratio<1.1||ratio>3||today<=0||flow[0]+flow[1]<=0||(!flip&&today<=before/2)||!(prevRatio<1.1||flip))continue;
   const score=35*Math.min(today/volume/.15,1)+25*Math.min((ratio-1)/.8,1)+15*Number(flip)+15*Number(prevRatio<1.1)+10*(1-r1/4);
   const vol=Math.sqrt(avg(moves.map(a=>(a-avg(moves))**2)));
   const entry=tick(Math.max(m5,c*(1-Math.min(.012,vol*.0035)))),stop=tick(entry*(1-Math.max(.018,.0125*vol))),target=tick(entry+1.8*(entry-stop),true);
   if(!(stop>0&&entry>stop&&target>entry))continue;
   pool.push({id,name,board,turnRank:i+1,c,r1,r3,r5,m5,volume,ratio,prevRatio,flow,flow3,flip,score,entry,stop,target,amount,volLink,source:chipLink,eligible:sum(flow3)>0});
  }
  if(!checked)throw Error(board+'缺少可核對資料');
  coverage[board]={checked,excluded,missing:40-checked-excluded}
 }
 return {coverage,items:pool.sort((a,b)=>b.score-a.score||a.turnRank-b.turnRank||a.id.localeCompare(b.id)).slice(0,10)}
}
function prepare(h,m){
 if(h.dates.slice(-7).join()!==m.dates.join())throw Error('日期未同步');
 for(const x of m.boards['上市'].rows)if(x.prices&&h.closes[x.id]&&x.prices.join()!==h.closes[x.id].slice(-6).join())throw Error('收盤不符 '+x.id);
 const {coverage,items}=screen(m);
 return {date:m.dates.at(-1),version:4,market:m,coverage,items:items.map(f=>({...f,approved:false}))}
}
function verifyEarly(b){
 const {items,coverage}=screen(b.market);
 if(b.market.dates.at(-1)!==b.date||items.length!==b.items.length||JSON.stringify(b.coverage)!==JSON.stringify(coverage))throw Error('篩選不符');
 items.forEach((f,i)=>{
 const x=b.items[i];
 if(Object.keys(f).some(k=>JSON.stringify(x[k])!==JSON.stringify(f[k])))throw Error('原始訊號不符 '+f.id);
 if(x.approved&&(!x.eligible||!(x.m20>0&&x.c>x.m20)||!vec([x.k,x.d,x.prevK,x.prevD],4)||x.k<x.d||x.k>=80||!url(x.kdLink)||!x.catalyst))throw Error('風控不足 '+f.id)
 })
}
const day=s=>/^\d{4}-\d\d-\d\d$/.test(s);
const url=s=>/^https:\/\//.test(s);
function validate(b){
 if(!day(b.date)||!b.created||!b.summary||![2,3,4].includes(b.version)||b.items.length>10||new Set(b.items.map(f=>f.id)).size!==b.items.length)throw Error('批次錯誤');
 if(b.version===4)verifyEarly(b);
 if(b.version===3&&(b.market?.date!==b.date||!url(b.market.source)||b.market.top.length!==40))throw Error('缺當日成交榜');
 for(const f of b.items){
 if(b.version===3){
 const q=b.market.top[f.turnRank-1];
 if(q?.[0]!==f.id||q[3]!==f.c||q[5]!==f.amount||!Number.isFinite(f.r3)||f.approved&&(!(f.mv5>0&&f.volume>=f.mv5&&f.r3>0&&f.c>=f.m5&&f.r1<7&&f.r5<15)||!url(f.volLink)))throw Error('熱度資料不符 '+f.id)
 }
 if(!/^\d{4}$/.test(f.id)||!(f.stop>0&&f.stop<f.entry&&f.entry<=f.c&&f.entry<f.target)||!f.analysis||!f.risk||typeof f.approved!=='boolean')throw Error(f.id);
 const data=f.volume>0&&url(f.source)&&url(f.link)&&f.news&&day(f.newsDate)&&f.newsDate<=b.date&&[f.flow,f.flow3].every(a=>a?.length===3&&a.every(Number.isFinite));
 if(!data&&!f.missing||f.approved&&(!data||f.missing||(b.version!==4&&!pass(f))||!f.eligible||f.flow3.reduce((a,x)=>a+x,0)<=0))throw Error('未通過風控 '+f.id);
 }
 return b
}
function review(b,h,bars){
 validate(b);
 const i=h.dates.indexOf(b.date),dates=h.dates.slice(i+1,i+4);
 if(i<0||dates.length!==3||dates.some((v,k)=>!day(v)||v<=(dates[k-1]||b.date)))throw Error('未到期或交易日不完整');
 const rows=b.items.map(({id,approved,entry,stop,target,board})=>{
 const row={id,approved,board:board||'上市'};let buy;
 for(const date of dates){
 const bar=bars[id]?.[date],{o,h:high,l,c,source,flag}=bar||{};
 if(flag||!url(source)||![o,high,l,c].every(v=>Number.isFinite(v)&&v>0)||high<Math.max(o,c)||l>Math.min(o,c)||high===l||(board==="上櫃"?(!url(bar.checkSource)||bar.checkSource===source||bar.checkClose!==c||bar.checkDate!==date||bar.checkId!==id):h.closes[id]?.[h.dates.indexOf(date)]!==c))return {...row,state:'待核',date};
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
async function get(file){const r=await fetch('picks/'+file+'.json?ts='+Date.now(),{cache:'no-store'});if(!r.ok)throw Error(file);return r.json()}
async function show(box){
 const root=document.createElement('div');box.replaceChildren(root);root.textContent='讀取雲端研究紀錄…';
 const [index,market]=await Promise.all([get('index'),fetch('market-analysis.json?ts='+Date.now(),{cache:'no-store'}).then(r=>r.json()).catch(()=>null)]),dates=index.dates.filter(day).sort().reverse();
 const all=Object.values(index.reviews).flatMap(x=>x.rows);
 function el(p,tag,t='',css=''){let e=document.createElement(tag);e.className=css;e.textContent=t;p.append(e);return e}
 function link(p,t,href){if(url(href)){let a=el(p,'a',t);a.href=href;a.target='_blank';a.rel='noopener noreferrer'}}
 let seq=0;
 async function draw(date){
 const token=++seq,b=validate(await get(date)),result=index.reviews[date];if(seq!==token||date!==b.date)return;
 const heat=b.version===3?b:null;
 if(seq!==token)return;
 root.replaceChildren();
 const expected=String(market?.data_date||'').slice(0,10);
 const latest=date===dates[0],fresh=day(expected)&&expected===date;
 const complete=b.version===4&&['上市','上櫃'].every(board=>b.coverage[board].missing===0);
 const banner=el(root,'div',!latest?'歷史紀錄 · '+date:!day(expected)?'無法核對大盤日期 · 選股 '+date:!fresh?'日期未同步 · 大盤 '+expected+' ／ 選股 '+date+'，請勿當作當日名單':complete?'✓ 選股資料驗收通過 · '+date+' ／ 兩市各 40 檔已核對 · 排名已重算':'驗收未通過 · '+date+' 資料不完整','more');
 banner.style.cssText='background:'+(latest&&fresh&&complete?'#e5f7ec;color:#155438':'#fff1d5;color:#884000')+';margin:0 0 10px;font-weight:700';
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
 if(b.version===4){
 const panel=el(root,'div','','more');
 el(panel,'b','上市＋上櫃｜資金動向篩選');
 for(const board of ['上市','上櫃']){
 const t=b.coverage[board];el(panel,'p',board+' 40 檔　已檢查 '+t.checked+'　排除 '+t.excluded+'　缺資料 '+t.missing+'　入選 '+b.items.filter(x=>x.board===board).length);
 link(panel,board+'成交額榜',b.market.boards[board].source)
 }
 }else el(root,'div','新版將從上市、上櫃成交額各前 40 名找出量能或法人買盤剛轉強的股票。下方為舊版存檔，不重新排名。','more');
 let hero=el(root,'div','','hero');
 el(hero,'div',date+'　／　雲端研究紀錄　·　'+(result?'已覆盤至 '+result.dates[2]:'待滿 3 個交易日'),'date');
 el(hero,'h2','AI 3 日選股　'+b.items.filter(f=>f.approved).length+' 檔通過');
 el(hero,'div',b.summary);el(hero,'div','建檔 '+b.created+'　｜　模擬研究，未下單','date');
 let top=el(root,'div','','topline');el(top,'b','盤後名單 · '+b.items.length+' 檔');
 let sel=el(top,'select');sel.setAttribute('aria-label','選擇研究日期');for(let d of dates)el(sel,'option',d).value=d;sel.value=date;
 sel.onchange=()=>draw(sel.value).catch(()=>{sel.value=date;alert('該日紀錄尚未同步')});
 if(!b.items.length)el(root,'div','本批無入選股票，沒有進場、停利或停損價。','sub');
 else el(root,'div','次日只看開盤，須高於停損且不超過進場上限。點股票看依據與覆盤。','sub');
 let list=el(root,'div','','list');
 function row(p,tag,vals,cls){const r=el(p,tag,'','row '+cls);return vals.map(v=>el(r,'span',v))}
 if(b.items.length)row(list,'div',['股票','進場上限','停利','停損',result?'淨報酬':'判斷'],'captions');
 for(let f of b.items){
 const det=el(list,'details','','stock'),r=result?.rows.find(x=>x.id===f.id);
 let cells=row(det,'summary',[f.name,fmt(f.entry),fmt(f.target),fmt(f.stop),r?r.state==='結算'?pct(r.pct):r.state:f.approved?'通過':'觀察'],'');
 el(cells[0],'small',(f.board||'')+' '+f.id);cells[2].className='pos';cells[3].className='neg';
 const body=el(det,'div','','body3');
 if(b.version===4){
 el(body,'b',f.board+'成交額第 '+f.turnRank+' 名　'+fmt(f.amount)+' 億元　／　3 日 '+pct(f.r3));
 el(body,'p','量比 '+fmt(f.prevRatio)+' → '+fmt(f.ratio)+' 倍　法人'+(f.flip?'由賣或持平轉買':'買超擴大')+'　今日淨買 '+fmt(sum(f.flow))+' 張');
 el(body,'p','日 K / D　'+fmt(f.k)+' / '+fmt(f.d)+'　'+(f.catalyst||''));
 link(body,'成交量依據',f.volLink);link(body,'日 KD 來源',f.kdLink);
 }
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
 if(b.version!==4)el(body,'p','歷史相似走勢 60 筆，淨利為正 '+f.wins+' 筆，中位數 '+pct(f.median)+'。僅供篩選。','sub');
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
 for(let t of [b.version===4?'兩市各取成交額前 40 名，排除 ETF 等非普通股。當日漲幅須介於 0% 與 4% 之間，近 3 日低於 6%、5 日低於 9%，近五日任一天漲達 6% 亦排除。收盤須站穩 5 日線且乖離不超過 4%。':b.version===3?'每日重選上市成交額前 40 名中的普通股，排除歷史不足及價格異常者。成交排名第 1 名得 60 分、第 40 名得 0 分，近三日漲幅依相對排名另加 0 至 40 分。量低於 5 日均量或漲幅過熱僅觀察。相似樣本採次日至第 3 日收盤。':'當批比對 '+b.n+' 檔大型股，取站上或持平 5 日線、近 5 日上漲未滿 15% 等條件的前 10 檔。相似樣本採次日收盤至第 3 日收盤，可能重疊，並非實際勝率。',b.version===4?'成交量須為前五日均量的 1.1 至 3 倍，法人淨買且外資加投信淨買。與前兩日均值相比買超增加，並要求首次放量或法人轉買。依買超占量、量比、轉買、首日放量及低漲幅排序。通過還需三日淨買、站上月線、KD 與產業消息支持。價格波動取最近五日，僅供模擬。':'通過需高於月線、相似樣本過半獲利且中位數為正、三日法人合計買超、資料完整及研究風控同意。','進場取 5 日線與收盤回落 0.35 倍日波動較高者，回落最多 1.2%。停損距離取 1.8% 與 1.25 倍波動較大者，停利抓 1.8 倍價差，按跳動單位取整。','第 1 日以符合條件的開盤價模擬買入。跳空跌破停損按開盤，跳空越過停利按目標，同日雙觸先計停損。第 3 日仍持有按收盤結算。異常行情待核。','買賣各估 0.1425% 手續費、賣出估 0.3% 稅，不含最低費、滑價及成交限制。勝率為淨利正數筆數除以結算筆數。每筆等權，非帳戶報酬，不保證獲利。'])el(rules,'p',t,'sub');
 }
 await draw(dates[0])
}
window.ThreeCloud={show};
})();