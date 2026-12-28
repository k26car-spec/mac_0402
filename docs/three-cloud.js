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
function review(b,h,bars){validate(b);return settle(b,h,bars)}
function settle(b,h,bars){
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
function kd(a){
 let k=50,d=50,pk,pd;
 for(let i=8;i<a.length;i++){
 const p=a.slice(i-8,i+1),h=Math.max(...p.map(v=>v[0])),l=Math.min(...p.map(v=>v[1]));
 if(h===l)throw Error('區間無波動');
 pk=k;pd=d;k=(2*k+100*(a[i][2]-l)/(h-l))/3;d=(2*d+k)/3
 }
 return {k,d,pk,pd}
}
function watchPool(b){
 validate(b);
 if(b.version!==4)throw Error('需要兩市原始榜');
 return Object.entries(b.market.boards).flatMap(([board,t])=>t.rows.flatMap(x=>{
 const {id,name,prices:p,c}=x;
 if(x.exclude||!(/^[1-9]\d{3}$/.test(id))||!vec(p,6)||p[5]!==c||p.some(v=>v<=0))return [];
 const moves=p.slice(1).map((v,i)=>100*(v/p[i]-1)),r=moves[4],m5=avg(p.slice(1)),dev=100*(c/m5-1);
 if(r< -2.5||r>=4-1e-8||c>=p[2]*1.06-1e-8||c>=p[0]*1.09-1e-8||Math.abs(dev)>4||moves.some(v=>v>=6-1e-8||v< -10.1))return [];
 const vol=Math.sqrt(avg(moves.map(v=>(v-avg(moves))**2)));
 const entry=tick(Math.min(c,Math.max(m5,c*(1-Math.min(.012,vol*.0035))))),stop=tick(entry*(1-Math.max(.018,.0125*vol))),target=tick(entry+1.8*(entry-stop),true);
 return [{board,id,name,c,r,m5,dev,entry,stop,target,p}]
 }))
}
function dual(b,input){
 const {dates,data}=input;
 if(dates.length!==20||dates.some((v,i)=>!day(v)||(i&&v<=dates[i-1]))||dates.slice(-7).join()!==b.market.dates.join())throw Error('KD日期不符');
 let missing=[],noFlow=[],pool=[];
 for(const f of watchPool(b)){
 const {bars:a,links,flows,source}=data[f.id]||{};
 if(a?.length!==20||!links?.length||!links.every(url)||a.some(v=>!vec(v,4)||v[1]<=0||v[0]<v[2]||v[2]<v[1]||v[3]<=0)||a.slice(-6).map(v=>v[2]).join()!==f.p.join()){missing.push(f.id);continue}
 const {k,d,pk,pd}=kd(a),ratio=a[19][3]/avg(a.slice(14,19).map(v=>v[3]));
 const ok=flows?.length===3&&flows.every(v=>vec(v,3))&&url(source);
 if(!ok)noFlow.push(f.id);
 const today=ok?sum(flows[2]):null,prev=ok?sum(flows[1]):null;
 if(k>=80||ratio>3)continue;
 const cross=pk<=pd&&k>d,up=k>pk,turn=ok&&(today>0||today>prev);
 const group=k<=45&&!cross?'A':'B';
 const signal=group==='A'?k<=30&&up&&ratio<=1&&turn:cross&&up&&f.r>0&&f.dev>=0&&ratio>=1.1&&today>0;
 const score=100*Number(signal)+35*Number(up)+15*Number(turn)+10*Number(today>0)+(group==='A'?(45-k)/2+10*Number(ratio<=1):20*Number(cross)+10*Number(k>d)+10*Number(f.dev>=0)+10*Number(f.r>0)+10*Number(ratio>=1.1)-Math.min(10,Math.abs(k-d)));
 pool.push({...f,group,signal,score,k,d,pk,pd,ratio,today,prev,cross});
 }
 const items=['A','B'].flatMap(g=>pool.filter(f=>f.group===g).sort((a,b)=>b.score-a.score||a.id.localeCompare(b.id)).slice(0,5));
 return {date:b.date,version:'KD1',input,missing,noFlow,items}
}
function checkDual(b,z){
 const expected=dual(b,z.input);
 if(z.version!=='KD1'||z.date!==b.date||!z.created||z.items.length!==expected.items.length||expected.missing.join()!==z.missing.join()||expected.noFlow.join()!==z.noFlow.join())throw Error('KD批次不符');
 expected.items.forEach((f,i)=>{const x=z.items[i];if(Object.keys(f).some(k=>JSON.stringify(f[k])!==JSON.stringify(x[k]))||!x.risk||!x.reason)throw Error('KD入榜不符 '+f.id)});
 return z
}
function settleDual(b,z,h,bars){
 checkDual(b,z);
 const out=settle(z,h,bars);
 out.rows.forEach((r,i)=>{const x=z.items[i];r.group=x.group;r.signal=x.signal;delete r.approved});
 return out
}

if(typeof module!=='undefined'){module.exports={dual,checkDual,watchPool,settleDual,prepare,review,validate,stats};return}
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
 let z=null,err=false;
 if(index.dual?.[date])try{z=checkDual(b,await get('kd-'+date))}catch(e){err=true;console.error(e)}
 const heat=b.version===3?b:null;
 if(seq!==token)return;
 root.replaceChildren();
 const expected=String(market?.data_date||'').slice(0,10);
 const latest=date===dates[0],fresh=day(expected)&&expected===date;
 const complete=b.version===4&&['上市','上櫃'].every(board=>b.coverage[board].missing===0);
 const banner=el(root,'div',!latest?'歷史紀錄 · '+date:!day(expected)?'無法核對大盤日期 · 選股 '+date:!fresh?'日期未同步 · 大盤 '+expected+' ／ 選股 '+date+'，請勿當作當日名單':complete?'✓ 原始策略資料驗收通過 · '+date+' ／ 兩市各 40 檔已核對 · 排名已重算':'驗收未通過 · '+date+' 資料不完整','more');
 banner.style.cssText='background:'+(latest&&fresh&&complete?'#e5f7ec;color:#155438':'#fff1d5;color:#884000')+';margin:0 0 10px;font-weight:700';
function renderDual(z){
 const record=index.dual[date],result=record.review;
 const hero=el(root,'div','','hero');
 el(hero,'div',date+'　／　上市＋上櫃　·　'+(result?'已覆盤至 '+result.dates[2]:'待滿三個交易日'),'date');
 el(hero,'h2','KD 雙策略　'+z.items.length+' 檔候選');
 el(hero,'div','潛伏訊號 '+z.items.filter(x=>x.group==='A'&&x.signal).length+' 檔　／　起漲訊號 '+z.items.filter(x=>x.group==='B'&&x.signal).length+' 檔');
 el(hero,'div','已重算 '+(watchPool(b).length-z.missing.length)+' 檔 KD　·　行情缺 '+z.missing.length+'　·　籌碼缺 '+z.noFlow.length+'　｜　'+z.created,'date');
 el(root,'div','候選名單供模擬追蹤。「觀察」尚未觸發，點股票看三價與反證。','sub');
 for(const g of ['A','B']){
 const picks=z.items.filter(x=>x.group===g);
 el(root,'h3',(g==='A'?'A　潛伏股':'B　起漲股')+'　'+picks.length+' / 5','topline');
 el(root,'div',g==='A'?'等低檔 K 上彎、量縮、法人賣壓減輕或轉買。':'等今天新黃金交叉、價漲站上五日線、放量且法人買超。','sub');
 if(!picks.length){el(root,'div','無合適候選','more');continue}
 const list=el(root,'div','','list');
 function line(p,tag,vals,css=''){let r=el(p,tag,'','row '+css);return vals.map(v=>el(r,'span',v))}
 line(list,'div',['股票','K','D','量比',result?'淨報酬':'訊號'],'captions');
 for(const x of picks){
 const f=z.input.data[x.id],r=result?.rows.find(t=>t.id===x.id);
 const det=el(list,'details','','stock'),cells=line(det,'summary',[x.name,fmt(x.k),fmt(x.d),fmt(x.ratio)+'×',r?r.state==='結算'?pct(r.pct):r.state:x.signal?'觸發':'觀察']);
 el(cells[0],'small',x.board+' '+x.id);
 const body=el(det,'div','','body3');
 el(body,'b',(x.signal?'觸發':'觀察')+' ｜ '+x.reason);
 el(body,'p','風險　'+x.risk);
 el(body,'p','昨日 K / D　'+fmt(x.pk)+' / '+fmt(x.pd)+'　'+(x.cross?'今天黃金交叉':x.k>x.pk?'K 上彎，未新交叉':'未見 K 上彎'));
 el(body,'p','收盤 '+fmt(x.c)+'　五日線 '+fmt(x.m5)+'　法人淨買賣 '+fmt(x.today)+' 張');
 el(body,'p','外資、投信、自營商（張）　'+(f.flows?f.flows[2].map(fmt).join(' ／ '):'待核'));
 el(body,'p','模擬進場上限 '+fmt(x.entry)+'　停利 '+fmt(x.target)+'　停損 '+fmt(x.stop));
 if(r)el(body,'p',r.date+'　'+(r.reason?r.reason+'　'+fmt(r.buy)+' → '+fmt(r.sell)+'　'+pct(r.pct):r.state));
 const a=el(body,'div','','sources');f.links.forEach((l,i)=>link(a,'行情 '+(i+1),l));link(a,'法人',f.source);link(a,'產業消息',x.link)
 }
 }
 if(result)el(root,'div','本批覆盤　'+result.note,'more');
 const batches=Object.values(index.dual).map(v=>v.review).filter(Boolean);
 el(root,'h3','三日績效比較　已結算 '+batches.length+' 批','topline');
 const grid=el(root,'div','','list');
 function metric(label,rows){
 const t=stats(rows),r=el(grid,'div','','row');
 for(const v of [label,t.wins+'/'+t.n,t.n?pct(100*t.wins/t.n):'—',t.n?pct(t.avg):'—',t.miss+'/'+t.unknown])el(r,'span',v)
 }
 const cap=el(grid,'div','','row captions');for(let v of ['組別','勝／結算','勝率','平均淨報酬','未成／待核'])el(cap,'span',v);
 for(let g of ['A','B']){let rows=batches.flatMap(t=>t.rows).filter(r=>r.group===g);metric(g+' 全候選',rows);metric(g+' 僅觸發',rows.filter(x=>x.signal))}
 el(root,'div','— 表示尚無結算樣本。兩組各自等權，勝率分母只計已成交且結算的模擬交易。','sub');
 const rules=el(root,'details','','more');el(rules,'summary','雙策略怎麼選、怎麼算？');
 for(let v of ['沿用兩市各前 40 名，剔除非普通股與異常資料。當日漲跌須在 −2.5% 至未滿 4%，五日線乖離不超過 4%，沿用三日、五日及單日防追高上限。','採最近 20 個交易日高低收重算日 KD（9,3,3），初始值 50，可能與長歷史看盤軟體略有差異。K 達 80 或量比超過 3 倍排除。','A 取 K 不高於 45 且今日未新交叉者，K 不高於 30 且上彎、量比不高於 1、法人買超或賣壓改善才觸發。B 從其餘股票追蹤轉強，須昨天 K≤D、今天 K>D 且 K 上升，收紅站上五日線、量比至少 1.1、法人買超才觸發。','觸發優先，按動能、法人與量能排序。兩組不重複，各取最多五檔。量比用前五日均量。候選與觸發分開結算，不混入原始策略。','次日開盤高於停損且不超過上限才模擬成交。同日雙觸先算停損，向下跳空按開盤，第三日仍持有按收盤結算。買賣各估 0.1425% 手續費、賣出估 0.3% 稅，未計滑價和最低費。'])el(rules,'p',v,'sub')
}
 if(z)renderDual(z);
 else if(b.version===4)el(root,'div',err?'KD 雙策略驗收失敗，暫不顯示。':'KD 雙策略本日尚未發布','more');
 el(root,'h3','原始策略與歷史日期','topline');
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
 el(hero,'h2','原始策略　'+b.items.filter(f=>f.approved).length+' 檔通過');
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
 el(root,'h3','原始策略累計覆盤 · '+Object.keys(index.reviews).length+' 批已到期，'+dates.filter(d=>!index.reviews[d]).length+' 批待驗','topline');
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