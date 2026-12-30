const knownNames={'1519':'華城','1802':'台玻','2049':'上銀','2308':'台達電','2317':'鴻海','2330':'台積電','2379':'瑞昱','2395':'研華','2454':'聯發科','2882':'國泰金','3008':'大立光','3131':'弘塑','3443':'創意','6139':'亞翔','6190':'萬泰科','6290':'良維','6446':'藥華藥','8054':'安國'};

const baseHistory=[{"date":"2026-10-19","marketValue":1729127,"cost":1556765},{"date":"2026-10-27","marketValue":1815340,"cost":1666301},{"date":"2026-10-30","marketValue":1943981,"cost":1827116},{"date":"2026-11-02","marketValue":1909259,"cost":1827116},{"date":"2026-11-03","marketValue":2008707,"cost":2018919},{"date":"2026-11-04","marketValue":2164267,"cost":2166711},{"date":"2026-11-05","marketValue":2077756,"cost":2194209},{"date":"2026-11-09","marketValue":3753460,"cost":3637974},{"date":"2026-11-20","marketValue":2960624,"cost":3332912},{"date":"2026-11-23","marketValue":3091946,"cost":3490720},{"date":"2026-11-26","marketValue":3484662,"cost":3585555},{"date":"2026-11-27","marketValue":3501703,"cost":3597281},{"date":"2026-12-07","marketValue":3624769,"cost":3672183},{"date":"2026-12-22","marketValue":4396265,"cost":4054570},{"date":"2026-12-23","marketValue":4162513,"cost":4065945},{"date":"2026-12-28","marketValue":4347626,"cost":4123582}];
const lastResultKey='todaygain:last-result:v1';
const historyKey='todaygain:history:v1';
const hiddenPageKey='todaygain:hidden-page:open';
const todayTaipei=()=>new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Taipei'});
let priceMeta={asOf:null,priorDate:null,savedAt:null};
function loadSavedHistory(){
  try{
    const saved=JSON.parse(localStorage.getItem(historyKey)||'[]');
    if(!Array.isArray(saved))return [];
    return saved.filter(d=>d&&/^\d{4}-\d{2}-\d{2}$/.test(d.date)&&Number(d.marketValue)>0&&Number(d.cost)>0).map(d=>({date:d.date,marketValue:Math.round(Number(d.marketValue)),cost:Math.round(Number(d.cost))}));
  }catch{return []}
}
let savedHistory=loadSavedHistory();
function recordHistoryPoint(date,marketValue,cost){
  if(!date||!/^\d{4}-\d{2}-\d{2}$/.test(date)||!(marketValue>0)||!(cost>0))return;
  const point={date,marketValue:Math.round(marketValue),cost:Math.round(cost)};
  const byDate=new Map(savedHistory.map(d=>[d.date,d]));
  byDate.set(date,point);
  savedHistory=[...byDate.values()].sort((a,b)=>a.date.localeCompare(b.date));
  try{localStorage.setItem(historyKey,JSON.stringify(savedHistory))}catch{}
}
function combinedHistory(){
  const byDate=new Map(baseHistory.map(d=>[d.date,d]));
  for(const d of savedHistory)byDate.set(d.date,d);
  if(rows.length){
    const totals=rows.reduce((a,r)=>({market:a.market+r.marketValue,cost:a.cost+r.cost}),{market:0,cost:0});
    const date=savedResultDate()||todayTaipei();
    if(totals.market>0&&totals.cost>0&&/^\d{4}-\d{2}-\d{2}$/.test(date)){
      byDate.set(date,{date,marketValue:Math.round(totals.market),cost:Math.round(totals.cost)});
    }
  }
  return [...byDate.values()].sort((a,b)=>a.date.localeCompare(b.date));
}
function loadLastResult(){
  try{
    const saved=JSON.parse(localStorage.getItem(lastResultKey)||'null');
    if(!saved||!Array.isArray(saved.rows))return [];
    priceMeta={asOf:typeof saved.asOf==='string'?saved.asOf:null,priorDate:typeof saved.priorDate==='string'?saved.priorDate:null,savedAt:typeof saved.savedAt==='string'?saved.savedAt:null};
    return saved.rows.filter(r=>r&&r.ticker&&Number(r.shares)>0).map(r=>({...r,ticker:String(r.ticker).trim().toUpperCase(),shares:Number(r.shares)||0,price:Number(r.price)||0,costPrice:Number(r.costPrice)||0,cost:Number(r.cost)||0,marketValue:Number(r.marketValue)||0,gain:Number(r.gain)||0,returnPct:Number(r.returnPct)||0,todayGain:Number(r.todayGain)||0,todayReturnPct:Number(r.todayReturnPct)||0,gain20d:Number(r.gain20d)||0}));
  }catch{return []}
}
function saveLastResult(){
  if(!rows.length)return;
  priceMeta.savedAt=new Date().toISOString();
  const totals=rows.reduce((a,r)=>({market:a.market+r.marketValue,cost:a.cost+r.cost}),{market:0,cost:0});
  recordHistoryPoint(savedResultDate()||todayTaipei(),totals.market,totals.cost);
  try{localStorage.setItem(lastResultKey,JSON.stringify({savedAt:priceMeta.savedAt,asOf:priceMeta.asOf,priorDate:priceMeta.priorDate,rows}))}catch{}
}
function savedResultDate(){
  if(priceMeta.asOf&&/^\d{4}-\d{2}-\d{2}/.test(priceMeta.asOf))return priceMeta.asOf.slice(0,10);
  if(priceMeta.savedAt){const d=new Date(priceMeta.savedAt);if(!Number.isNaN(d.getTime()))return d.toLocaleDateString('sv-SE',{timeZone:'Asia/Taipei'})}
  return null;
}
function formatQuoteLabel(date,quoteTime){
  if(date&&quoteTime&&quoteTime.startsWith(`${date}T`)&&quoteTime.length>=16)return `${date} ${quoteTime.slice(11,16)}`;
  return date||'';
}
let rows=loadLastResult();
let sortState={key:null,direction:'desc'};
const $=s=>document.querySelector(s), fmt=n=>Math.round(n).toLocaleString('zh-TW'), money=n=>`${n<0?'−':'+'}NT$${fmt(Math.abs(n))}`, cellMoney=n=>`${n<0?'−':'+'}<span class="cur">NT$</span>${fmt(Math.abs(n))}`, esc=s=>String(s).replace(/[&<>\"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

function render(){
  const totals=rows.reduce((a,r)=>({market:a.market+r.marketValue,cost:a.cost+r.cost,gain:a.gain+r.gain,today:a.today+r.todayGain}),{market:0,cost:0,gain:0,today:0});
  $('#metricMarket').textContent=`NT$${fmt(totals.market)}`; $('#metricCost').textContent=`NT$${fmt(totals.cost)}`; $('#metricGain').textContent=rows.length?money(totals.gain):'NT$0'; $('#metricToday').textContent=rows.length?money(totals.today):'NT$0';
  const returnPct=totals.cost?totals.gain/totals.cost*100:0;
  $('#metricGain').className=rows.length?(totals.gain>=0?'positive':'negative'):''; $('#metricToday').className=rows.length?(totals.today>=0?'positive':'negative'):''; $('#metricReturn').textContent=`${rows.length&&returnPct>=0?'+':''}${returnPct.toFixed(2)}%`; $('#metricHoldings').textContent=rows.length?`${rows.length} 檔持股`:'尚未上傳'; $('#rowStatus').textContent=rows.length?`最新 ${rows.length} 筆`:'尚未上傳';
  if(priceMeta.asOf)$('#asOf').textContent=priceMeta.asOf;
  const todayNote=$('#metricTodayNote');
  if(todayNote)todayNote.textContent=priceMeta.priorDate?`相對 ${priceMeta.priorDate} 收盤`:'相對昨日收盤';
  const displayRows=sortState.key?[...rows].sort((a,b)=>((Number(a[sortState.key])||0)-(Number(b[sortState.key])||0))*(sortState.direction==='asc'?1:-1)):rows;
  $('#resultBody').innerHTML=rows.length?displayRows.map(r=>`<tr><td><button type="button" class="stock-link" data-kline-ticker="${esc(r.ticker)}" aria-label="查看 ${esc(r.name)} (${esc(r.ticker)}) 日K線圖">${esc(r.name)}</button></td><td>${esc(r.ticker)}</td><td>${fmt(r.shares)}</td><td>${fmt(r.marketValue)}</td><td class="${r.todayGain>=0?'positive':'negative'}">${cellMoney(r.todayGain)}</td><td class="${(r.todayReturnPct||0)>=0?'positive':'negative'}">${(r.todayReturnPct||0)>=0?'+':''}${(r.todayReturnPct||0).toFixed(2)}%</td><td>${r.price.toLocaleString()}</td><td>${fmt(r.cost)}</td><td class="${r.gain>=0?'positive':'negative'}">${cellMoney(r.gain)}</td><td class="${r.returnPct>=0?'positive':'negative'}">${r.returnPct>=0?'+':''}${r.returnPct.toFixed(2)}%</td><td class="${r.gain20d>=0?'positive':'negative'}">${cellMoney(r.gain20d)}</td></tr>`).join(''):'<tr><td colspan="11" style="text-align:center;color:var(--muted);padding:36px">請先上傳證券庫存截圖</td></tr>';
  document.querySelectorAll('[data-sort-col]').forEach(th=>{const active=th.dataset.sortCol===sortState.key;th.setAttribute('aria-sort',active?(sortState.direction==='asc'?'ascending':'descending'):'none');th.querySelector('span').textContent=active?(sortState.direction==='asc'?'↑':'↓'):'↕'});
  drawPie(rows); drawHistory();
}

function setupCanvas(canvas){const dpr=devicePixelRatio||1,rect=canvas.getBoundingClientRect();canvas.width=rect.width*dpr;canvas.height=rect.height*dpr;const c=canvas.getContext('2d');c.scale(dpr,dpr);return {c,w:rect.width,h:rect.height}}
let historyRange='all',selectedHistoryIndex=null;
function visibleHistory(){const full=combinedHistory();if(historyRange==='all')return full;const end=new Date(`${full.at(-1).date}T00:00:00`),start=new Date(end);start.setDate(start.getDate()-Number(historyRange));return full.filter(d=>new Date(`${d.date}T00:00:00`)>=start)}
function drawHistory(){
  const series=visibleHistory(),canvas=$('#historyChart'),{c,w,h}=setupCanvas(canvas);if(!w||!h||!series.length)return;const pad={l:60,r:18,t:18,b:42},all=series.flatMap(d=>[d.marketValue,d.cost]),min=Math.min(...all)*.9,max=Math.max(...all)*1.06,x=i=>pad.l+(w-pad.l-pad.r)*i/Math.max(1,series.length-1),y=v=>pad.t+(h-pad.t-pad.b)*(max-v)/(max-min);
  c.clearRect(0,0,w,h);c.font='12px -apple-system';c.textAlign='right';c.textBaseline='middle';c.strokeStyle='rgba(145,165,156,.22)';c.fillStyle='#91a59c';
  for(let i=0;i<5;i++){const v=min+(max-min)*i/4,yy=y(v);c.beginPath();c.moveTo(pad.l,yy);c.lineTo(w-pad.r,yy);c.stroke();c.fillText(`NT$${(v/1e6).toFixed(1)}M`,pad.l-8,yy)}
  c.textAlign='center';[0,Math.floor((series.length-1)/2),series.length-1].forEach(i=>c.fillText(series[i].date.slice(5),x(i),h-16));
  const last=series.at(-1),topKey=last.marketValue>=last.cost?'marketValue':'cost';
  [["marketValue",'#35c9ad'],['cost','#ff835f']].forEach(([key,color])=>{c.strokeStyle=color;c.lineWidth=3;c.lineJoin='round';c.beginPath();series.forEach((d,i)=>i?c.lineTo(x(i),y(d[key])):c.moveTo(x(i),y(d[key])));c.stroke();series.forEach((d,i)=>{c.fillStyle=color;c.beginPath();c.arc(x(i),y(d[key]),3.2,0,Math.PI*2);c.fill()});c.fillStyle=color;c.font='600 11px -apple-system';c.textAlign='right';c.textBaseline='bottom';c.fillText(`NT$${fmt(last[key])}`,w-pad.r,y(last[key])+(key===topKey?-9:16))});
  if(selectedHistoryIndex!==null&&selectedHistoryIndex<series.length){const i=selectedHistoryIndex,d=series[i];c.strokeStyle='rgba(238,248,243,.55)';c.lineWidth=1;c.setLineDash([4,4]);c.beginPath();c.moveTo(x(i),pad.t);c.lineTo(x(i),h-pad.b);c.stroke();c.setLineDash([]);[['marketValue','#35c9ad'],['cost','#ff835f']].forEach(([key,color])=>{c.fillStyle='#07120f';c.strokeStyle=color;c.lineWidth=3;c.beginPath();c.arc(x(i),y(d[key]),6,0,Math.PI*2);c.fill();c.stroke()})}
  const select=e=>{const r=canvas.getBoundingClientRect(),mx=e.clientX-r.left;selectedHistoryIndex=Math.max(0,Math.min(series.length-1,Math.round((mx-pad.l)/(w-pad.l-pad.r)*(series.length-1))));const d=series[selectedHistoryIndex],gain=d.marketValue-d.cost;drawHistory();$('#chartTip').innerHTML=`<strong>${d.date}</strong><span>市值 NT$${fmt(d.marketValue)}</span><span>成本 NT$${fmt(d.cost)}</span><span class="${gain>=0?'positive':'negative'}">差額 ${money(gain)}</span>`};canvas.onpointermove=e=>{if(e.pointerType==='mouse'||e.buttons)select(e)};canvas.onpointerdown=e=>{canvas.setPointerCapture?.(e.pointerId);select(e)};canvas.onpointerleave=e=>{if(e.pointerType==='mouse'){selectedHistoryIndex=null;$('#chartTip').textContent='點選或滑過圖表，查看指定日期的數值';drawHistory()}};
}
let pieMode='market';
function drawPie(data){
  const metric=pieMode==='market'?'marketValue':'gain',source=pieMode==='market'?data:data.filter(r=>r.gain>0),total=source.reduce((s,r)=>s+r[metric],0),major=source.filter(r=>r[metric]/total>.07).sort((a,b)=>b[metric]-a[metric]),majorValue=major.reduce((s,r)=>s+r[metric],0),otherValue=total-majorValue,parts=[...major.map(r=>({name:r.name,value:r[metric]})),...(otherValue>0?[{name:'其他',value:otherValue}]:[])],colors=['#a9ef80','#35c9ad','#ff835f','#697aef','#ebc75d','#64766e'],canvas=$('#pieChart'),{c,w,h}=setupCanvas(canvas),cx=w/2,cy=h/2,r=Math.min(w,h)*.39,inner=r*.62;let start=-Math.PI/2;
  c.clearRect(0,0,w,h);if(!total){$('#pieTotal').textContent='—';$('#pieTotal').nextElementSibling.textContent='等待上傳';$('#pieLegend').innerHTML='<div class="pie-row"><span></span><span>上傳後顯示配置</span><strong></strong></div>';return}parts.forEach((p,i)=>{const angle=p.value/total*Math.PI*2,mid=start+angle/2;c.beginPath();c.arc(cx,cy,r,start,start+angle);c.arc(cx,cy,inner,start+angle,start,true);c.closePath();c.fillStyle=colors[i%colors.length];c.fill();const labelR=inner+(r-inner)*.54,lx=cx+Math.cos(mid)*labelR,ly=cy+Math.sin(mid)*labelR;c.fillStyle=i===0?'#102013':'#f5fff9';c.textAlign='center';c.textBaseline='middle';c.font='700 12px -apple-system, BlinkMacSystemFont, "PingFang TC", sans-serif';c.fillText(p.name,lx,ly-7);c.font='700 11px -apple-system, BlinkMacSystemFont, sans-serif';c.fillText(`${(p.value/total*100).toFixed(1)}%`,lx,ly+8);start+=angle});
  $('#pieTotal').textContent=total>=1e6?`${(total/1e6).toFixed(2)}M`:`${Math.round(total/1e3)}K`;$('#pieTotal').nextElementSibling.textContent=pieMode==='market'?'總市值':'正獲利合計';canvas.setAttribute('aria-label',pieMode==='market'?'主要持股市值配置圓餅圖':'主要持股未實現獲利配置圓餅圖');$('#pieLegend').innerHTML=parts.map((p,i)=>`<div class="pie-row"><i style="background:${colors[i%colors.length]}"></i><span>${esc(p.name)}</span><strong>${(p.value/total*100).toFixed(1)}%</strong></div>`).join('');
}

function openEditor(){
  $('#editBody').innerHTML=rows.map((r,i)=>`<tr data-i="${i}"><td><input data-k="name" value="${esc(r.name)}"></td><td><input data-k="ticker" value="${esc(r.ticker)}"></td><td><input data-k="shares" type="number" step="any" value="${r.shares}"></td><td><input data-k="price" type="number" step="any" value="${r.price}"></td><td><input data-k="costPrice" type="number" step="any" value="${r.costPrice}"></td></tr>`).join(''); $('#editDialog').showModal();
}
$('#editBtn').onclick=openEditor;
$('#applyBtn').onclick=async e=>{
  e.preventDefault();
  rows=[...$('#editBody').rows].map(tr=>{
    const o={};
    tr.querySelectorAll('input').forEach(x=>{
      const k=x.dataset.k;
      o[k]=k==='ticker'?x.value.trim().toUpperCase():k==='name'?x.value.trim():Number(x.value);
    });
    o.cost=Math.round(o.shares*o.costPrice);
    o.marketValue=Math.round(o.shares*o.price);
    o.gain=o.marketValue-o.cost;
    o.returnPct=o.cost?o.gain/o.cost*100:0;
    o.todayGain=0;o.todayReturnPct=0;o.gain20d=0;
    return o;
  }).filter(r=>r.ticker&&r.shares);
  $('#editDialog').close();
  render();
  if(rows.length){
    try{await enrichReturns(rows)}catch{}
    saveLastResult();
    render();
  }
};
$('#refreshPricesBtn').onclick=()=>refreshMarketPrices();
$('#remarkBtn').onclick=()=>{const panel=$('#remarkPanel'),button=$('#remarkBtn'),open=panel.hidden;panel.hidden=!open;button.setAttribute('aria-expanded',String(open));button.textContent=open?'收起':'提醒: 系統所採資訊或有時差'};
$('#uploadRemarkBtn').onclick=()=>{const panel=$('#uploadRemarkPanel'),button=$('#uploadRemarkBtn'),open=panel.hidden;panel.hidden=!open;button.setAttribute('aria-expanded',String(open));button.textContent=open?'收起':'提醒: 系統所採資訊或有時差'};
let lastBrandTap=0;
const hiddenDialog=$('#hiddenPage');
function setHiddenPageOpen(open){
  try{if(open)sessionStorage.setItem(hiddenPageKey,'1');else sessionStorage.removeItem(hiddenPageKey)}catch{}
}
function isHiddenPagePersisted(){
  try{return sessionStorage.getItem(hiddenPageKey)==='1'}catch{return false}
}
function openHiddenPage(){
  setHiddenPageOpen(true);
  if(!hiddenDialog.open)hiddenDialog.showModal();
  requestAnimationFrame(drawHistory);
}
$('#hiddenPageTrigger').onclick=()=>{const now=Date.now();if(now-lastBrandTap<450){lastBrandTap=0;openHiddenPage()}else lastBrandTap=now};
$('#hiddenPageTrigger').ondblclick=e=>{e.preventDefault();lastBrandTap=0;openHiddenPage()};
$('#hiddenPageClose').onclick=()=>hiddenDialog.close();
hiddenDialog.onclick=e=>{if(e.target===hiddenDialog)hiddenDialog.close()};
hiddenDialog.addEventListener('close',()=>setHiddenPageOpen(false));
let hiddenPullStartY=null,hiddenPullDelta=0,hiddenRefreshing=false;
const hiddenPullNote=$('#hiddenPullNote');
function setHiddenPullNote(text,show){
  if(!hiddenPullNote)return;
  hiddenPullNote.textContent=text;
  hiddenPullNote.hidden=!show;
}
hiddenDialog.addEventListener('touchstart',e=>{
  if(hiddenRefreshing||e.touches.length!==1||e.target.closest('canvas')||hiddenDialog.scrollTop>0){hiddenPullStartY=null;return}
  hiddenPullStartY=e.touches[0].clientY;hiddenPullDelta=0;
},{passive:true});
hiddenDialog.addEventListener('touchmove',e=>{
  if(hiddenPullStartY===null||e.touches.length!==1)return;
  if(hiddenDialog.scrollTop>0){hiddenPullStartY=null;setHiddenPullNote('',false);return}
  hiddenPullDelta=e.touches[0].clientY-hiddenPullStartY;
  if(hiddenPullDelta>28)setHiddenPullNote(hiddenPullDelta>72?'放開更新最新市價':'下拉更新最新市價',true);
},{passive:true});
hiddenDialog.addEventListener('touchend',async()=>{
  if(hiddenPullStartY===null)return;
  const shouldRefresh=hiddenPullDelta>72;
  hiddenPullStartY=null;hiddenPullDelta=0;
  if(!shouldRefresh){setHiddenPullNote('',false);return}
  hiddenRefreshing=true;
  setHiddenPullNote('正在更新最新市價…',true);
  try{
    if(rows.length){
      await refreshMarketPrices({auto:true});
      setHiddenPullNote(priceMeta.asOf?`已更新至 ${priceMeta.asOf}`:'已更新最新市價',true);
    }else{
      drawHistory();
      setHiddenPullNote('尚無持股資料可更新',true);
    }
  }finally{
    hiddenRefreshing=false;
    setTimeout(()=>{if(!hiddenRefreshing)setHiddenPullNote('',false)},1800);
  }
},{passive:true});
document.querySelectorAll('.range-controls button').forEach(button=>button.onclick=()=>{historyRange=button.dataset.range;selectedHistoryIndex=null;document.querySelectorAll('.range-controls button').forEach(b=>b.classList.toggle('active',b===button));$('#chartTip').textContent='點選或滑過圖表，查看指定日期的數值';drawHistory()});
document.querySelectorAll('.mix-controls button').forEach(button=>button.onclick=()=>{pieMode=button.dataset.mix;document.querySelectorAll('.mix-controls button').forEach(b=>b.classList.toggle('active',b===button));drawPie(rows)});
document.querySelectorAll('.sort-button').forEach(button=>button.onclick=()=>{const key=button.dataset.sort;sortState=sortState.key===key?{key,direction:sortState.direction==='desc'?'asc':'desc'}:{key,direction:'desc'};render()});

const drop=$('#dropZone'),fileInput=$('#fileInput');drop.onclick=e=>{if(!e.target.closest('button'))fileInput.click()};['dragenter','dragover'].forEach(n=>drop.addEventListener(n,e=>{e.preventDefault();drop.classList.add('dragging')}));['dragleave','drop'].forEach(n=>drop.addEventListener(n,e=>{e.preventDefault();drop.classList.remove('dragging')}));drop.addEventListener('drop',e=>handleFile(e.dataTransfer.files[0]));fileInput.onchange=()=>handleFile(fileInput.files[0]);
async function preserveUpload(file){const response=await fetch('/api/uploads',{method:'POST',headers:{'Content-Type':file.type,'X-Filename':encodeURIComponent(file.name||'portfolio-image')},body:file});if(!response.ok)throw new Error(`upload_${response.status}`);return response.json()}
async function ocrWithGemini(file){
  const response=await fetch('/api/ocr',{method:'POST',headers:{'Content-Type':file.type||'image/jpeg','X-Filename':encodeURIComponent(file.name||'portfolio-image')},body:file});
  if(!response.ok){
    let code=`ocr_${response.status}`;
    try{const err=await response.json();if(err?.error)code=err.error}catch{}
    throw new Error(code);
  }
  const payload=await response.json();
  if(!Array.isArray(payload.rows)||!payload.rows.length)throw new Error('no_holdings_found');
  return payload.rows.map(r=>({
    name:String(r.name||knownNames[r.ticker]||`台股 ${r.ticker}`).trim(),
    ticker:String(r.ticker||'').trim().toUpperCase(),
    shares:Number(r.shares)||0,
    price:Number(r.price)||0,
    costPrice:Number(r.costPrice)||0,
    cost:Number(r.cost)||0,
    marketValue:Number(r.marketValue)||0,
    gain:Number(r.gain)||0,
    returnPct:Number(r.returnPct)||0,
    todayGain:0,
    todayReturnPct:0,
    gain20d:0
  })).filter(r=>r.ticker&&r.shares>0);
}
async function handleFile(file){
  if(!file||!file.type.startsWith('image/'))return;rows=[];render();const url=URL.createObjectURL(file);$('#preview').src=url;$('#preview').style.display='block';$('#uploadIdle').style.display='none';drop.classList.add('scanning');const status=$('#ocrStatus');status.classList.add('show');status.textContent='正在保存原圖…';let uploadNote='';try{const saved=await preserveUpload(file);uploadNote=`；原圖已保存 #${saved.id}`}catch(err){uploadNote='；原圖保存失敗'}
  let worker,ocrLabel='Gemini Vision';
  try{
    status.textContent='正在使用 Gemini Vision 辨識截圖…';
    let parsedRows=null;
    try{
      parsedRows=await ocrWithGemini(file);
    }catch(geminiErr){
      ocrLabel='瀏覽器 OCR';
      status.textContent=geminiErr.message==='gemini_not_configured'?'Gemini Vision 尚未設定，改用瀏覽器 OCR…':'Gemini Vision 暫不可用，改用瀏覽器 OCR…';
      const {source,blue}=await prepareOCRImages(file);
      worker=await Tesseract.createWorker('eng');
      await worker.setParameters({tessedit_pageseg_mode:'6',tessedit_char_whitelist:'0123456789\n '});
      const tickerResult=await worker.recognize(blue);
      const rawTickers=parseTickers(tickerResult.data.text),knownTickers=rawTickers.filter(t=>knownNames[t]),tickers=knownTickers.length>=3&&knownTickers.length/rawTickers.length>=.7?knownTickers:rawTickers;
      if(tickers.length<3)throw new Error('ticker_rows_missing');
      status.textContent=`已找到 ${tickers.length} 列，正在逐欄辨識…`;
      parsedRows=await readGridRows(source,worker,tickers,p=>status.textContent=`正在逐欄辨識 ${p}%`);
    }
    rows=parsedRows;
    status.textContent='正在計算本日與 20 日盈虧…';
    await enrichReturns(rows);
    render();
    const incomplete=rows.filter(r=>!r.ticker||!r.shares||!r.price||!r.costPrice).length;
    if(!incomplete){saveLastResult();status.textContent=`已用 ${ocrLabel} 辨識 ${rows.length} 筆，結果已保存在此裝置。`}
    else{status.textContent=`已用 ${ocrLabel} 辨識 ${rows.length} 筆，其中 ${incomplete} 筆需要補正。`;openEditor()}
  }catch(err){
    rows=loadLastResult();render();status.textContent=rows.length?'OCR 暫時無法完成；已保留此裝置上次的有效結果。':'OCR 暫時無法完成，請重試或手動輸入。';if(!rows.length)openEditor()
  }finally{await worker?.terminate();status.textContent+=uploadNote;drop.classList.remove('scanning')}
}
async function prepareOCRImages(file){
  const image=await createImageBitmap(file),source=document.createElement('canvas');source.width=image.width;source.height=image.height;source.getContext('2d').drawImage(image,0,0);
  const cropWidth=Math.round(image.width*.085),start=tableRowStart(source),cropHeight=Math.min(image.height-start,Math.round(image.height*.69)),blue=document.createElement('canvas');blue.width=cropWidth*8;blue.height=cropHeight*8;const bc=blue.getContext('2d');bc.imageSmoothingEnabled=true;bc.imageSmoothingQuality='high';bc.filter='grayscale(1) contrast(1.35)';bc.drawImage(source,0,start,cropWidth,cropHeight,0,0,blue.width,blue.height);image.close?.();return {source,blue};
}
function editDistance(a,b){const d=Array.from({length:a.length+1},()=>Array(b.length+1).fill(0));for(let i=0;i<=a.length;i++)d[i][0]=i;for(let j=0;j<=b.length;j++)d[0][j]=j;for(let i=1;i<=a.length;i++)for(let j=1;j<=b.length;j++)d[i][j]=Math.min(d[i-1][j]+1,d[i][j-1]+1,d[i-1][j-1]+(a[i-1]===b[j-1]?0:1));return d[a.length][b.length]}
function parseTickers(text){const known=Object.keys(knownNames),used=new Set(),out=[];for(const token of text.match(/\d{4,5}/g)||[]){let ticker='';const ranked=known.filter(k=>!used.has(k)).map(k=>[k,editDistance(token,k)]).sort((a,b)=>a[1]-b[1]);if(ranked[0]?.[1]<=1)ticker=ranked[0][0];else if(token.length===4)ticker=token;if(ticker&&!used.has(ticker)){used.add(ticker);out.push(ticker)}}return out}
function tableRowStart(source){const c=source.getContext('2d',{willReadFrequently:true}),data=c.getImageData(0,0,source.width,source.height).data,from=Math.floor(source.height*.14),to=Math.floor(source.height*.35);let last=-1;for(let y=from;y<to;y++){let r=0,g=0,b=0,n=0;for(let x=0;x<source.width;x+=4){const i=(y*source.width+x)*4;r+=data[i];g+=data[i+1];b+=data[i+2];n++}if(b/n-r/n>25&&b/n-g/n>15)last=y}return last>0?last+5:Math.round(source.height*.22)}
function cellImage(source,x0,x1,y0,y1,scale=6){const out=document.createElement('canvas'),w=Math.max(1,Math.round((x1-x0)*source.width)),h=Math.max(1,Math.round(y1-y0));out.width=w*scale;out.height=h*scale;const c=out.getContext('2d');c.imageSmoothingEnabled=true;c.imageSmoothingQuality='high';c.filter='grayscale(1) contrast(1.35)';c.drawImage(source,Math.round(x0*source.width),Math.round(y0),w,h,0,0,out.width,out.height);return out}
function numberFromOCR(text){const m=String(text).replace(/\s/g,'').match(/[+−-]?\d[\d,]*(?:\.\d+)?/);return m?Number(m[0].replace(/,/g,'').replace('−','-')):NaN}
async function readGridRows(source,worker,tickers,onProgress){const start=tableRowStart(source),rowHeight=source.height*.03402,cols=[[.139,.21],[.311,.401],[.401,.499],[.499,.61],[.61,.714],[.714,.824]],result=[];await worker.setParameters({tessedit_pageseg_mode:'7',tessedit_char_whitelist:'0123456789.,-+'});for(let i=0;i<tickers.length;i++){const y=start+i*rowHeight,values=[];for(let j=0;j<cols.length;j++){const [x0,x1]=cols[j],cell=cellImage(source,x0+.004,x1-.004,y+4,y+rowHeight-5),ocr=await worker.recognize(cell);values.push(numberFromOCR(ocr.data.text));onProgress?.(Math.round(((i*cols.length+j+1)/(tickers.length*cols.length))*100))}let [shares,price,seenMarket,costPrice,seenCost,gain]=values;const marketShares=price&&seenMarket?Math.round(seenMarket/price):0,costShares=costPrice&&seenCost?Math.round(seenCost/costPrice):0,marketSharesValid=marketShares&&Math.abs(seenMarket-marketShares*price)/seenMarket<.02,costSharesValid=costShares&&Math.abs(seenCost-costShares*costPrice)/seenCost<.02;if(marketSharesValid&&costSharesValid&&marketShares===costShares)shares=marketShares;else if(!shares&&marketSharesValid)shares=marketShares;else if(!shares&&costSharesValid)shares=costShares;if(!price&&shares&&seenMarket)price=seenMarket/shares;if(!costPrice&&shares&&seenCost)costPrice=seenCost/shares;let marketValue=shares&&price?Math.round(shares*price):Math.round(seenMarket||0);if(seenMarket&&marketValue&&Math.abs(seenMarket-marketValue)/marketValue<.02)marketValue=Math.round(seenMarket);let cost=shares&&costPrice?Math.round(shares*costPrice):Math.round(seenCost||0);if(seenCost&&cost&&Math.abs(seenCost-cost)/cost<.02)cost=Math.round(seenCost);if(Number.isFinite(gain)&&marketValue&&cost)gain=Math.abs(gain)*(marketValue>=cost?1:-1);else gain=marketValue-cost;const ticker=tickers[i],name=knownNames[ticker]||`台股 ${ticker}`;result.push({name,ticker,shares:Number(shares)||0,price:Number(price)||0,costPrice:Number(costPrice)||0,cost,marketValue,gain:Math.round(gain),returnPct:cost?gain/cost*100:0,todayGain:0,todayReturnPct:0,gain20d:0})}return result}
async function enrichReturns(data){
  const asOf=todayTaipei();
  priceMeta.asOf=asOf;
  $('#asOf').textContent=asOf;
  const response=await fetch(`/api/prices?tickers=${encodeURIComponent(data.map(r=>r.ticker).join(','))}&as_of=${asOf}`);
  if(!response.ok)return;
  const payload=await response.json();
  let priorDate=null;
  for(const row of data){
    const p=payload.prices?.[row.ticker];
    const prevClose=p?.current_date===asOf?p.prior_close:(p?.previous_close??p?.prior_close);
    const prevDate=p?.current_date===asOf?p.prior_date:(p?.previous_close_date??p?.prior_date);
    if(prevDate&&(!priorDate||prevDate>priorDate))priorDate=prevDate;
    row.todayGain=prevClose?Math.round((row.price-prevClose)*row.shares):0;
    row.todayReturnPct=prevClose?(row.price-prevClose)/prevClose*100:0;
    row.gain20d=p?.baseline_close?Math.round((row.price-p.baseline_close)*row.shares):0;
  }
  priceMeta.priorDate=priorDate;
}
async function refreshMarketPrices({auto=false}={}){
  if(!rows.length){
    if(!auto){$('#ocrStatus').textContent='請先上傳或恢復持股資料';$('#ocrStatus').classList.add('show')}
    return;
  }
  const button=$('#refreshPricesBtn'),status=$('#ocrStatus');
  button.disabled=true;status.classList.add('show');status.textContent='正在抓取最新市價…';
  try{
    const asOf=todayTaipei();
    const response=await fetch(`/api/prices?tickers=${encodeURIComponent(rows.map(r=>r.ticker).join(','))}&as_of=${asOf}`);
    if(!response.ok)throw new Error('price_fetch_failed');
    const payload=await response.json();
    const prices=payload.prices||{};
    let latestDate='';
    for(const row of rows){
      const d=prices[row.ticker]?.current_date;
      if(d&&d>latestDate)latestDate=d;
    }
    if(!latestDate)throw new Error('no_prices');
    let latestQuoteTime='';
    let priorDate='';
    let updated=0;
    const missing=[];
    for(const row of rows){
      const p=prices[row.ticker];
      if(!p?.current_close){missing.push(row.ticker);continue}
      row.price=Number(p.current_close);
      if(!row.cost&&row.shares&&row.costPrice)row.cost=Math.round(row.shares*row.costPrice);
      row.marketValue=Math.round(row.price*row.shares);
      row.gain=row.marketValue-row.cost;
      row.returnPct=row.cost?row.gain/row.cost*100:0;
      if(p.current_date===latestDate){
        row.todayGain=p.prior_close?Math.round((row.price-p.prior_close)*row.shares):0;
        row.todayReturnPct=p.prior_close?(row.price-p.prior_close)/p.prior_close*100:0;
        if(p.quote_time&&p.quote_time>latestQuoteTime)latestQuoteTime=p.quote_time;
        if(p.prior_date&&p.prior_date>priorDate)priorDate=p.prior_date;
      }else{
        row.todayGain=0;
        row.todayReturnPct=0;
      }
      row.gain20d=p.baseline_close?Math.round((row.price-p.baseline_close)*row.shares):0;
      updated++;
    }
    if(!updated)throw new Error('no_prices');
    priceMeta.asOf=formatQuoteLabel(latestDate,latestQuoteTime);
    priceMeta.priorDate=priorDate||null;
    saveLastResult();render();
    const missingNote=missing.length?`（${missing.length} 檔無報價：${missing.join('、')}）`:'';
    status.textContent=`已用 ${updated} 檔最新市價重算（${priceMeta.asOf}），股數與持股不變。${missingNote}`;
  }catch(err){
    status.textContent='目前沒有可用的更新市價，持股資料未變更。';
  }finally{button.disabled=false}
}
function parseNumericRows(text,tickers){
  const found=[];
  for(const line of text.split(/\n+/)){const nums=(line.match(/[+−-]?\d[\d,]*(?:\.\d+)?/g)||[]).map(v=>Number(v.replace(/,/g,'').replace('−','-'))).filter(Number.isFinite);let best=null;
    for(let i=0;i<=nums.length-7;i++){const [shares,available,price,marketValue,costPrice,cost,gain]=nums.slice(i,i+7);if(shares<=0||available<=0||price<=0||marketValue<=0||costPrice<=0||cost<=0)continue;if(Math.abs(shares-available)>Math.max(2,shares*.02))continue;const marketError=Math.abs(marketValue-shares*price)/marketValue,costError=Math.abs(cost-shares*costPrice)/cost;if(marketError>.08||costError>.08)continue;const score=marketError+costError;if(!best||score<best.score)best={shares,price,marketValue:Math.round(marketValue),costPrice,cost:Math.round(cost),gain:Math.round(gain),score};}
    if(best)found.push(best);
  }
  const knownTickers=tickers.filter(t=>knownNames[t]),aligned=tickers.length>found.length&&knownTickers.length===found.length?knownTickers:tickers,out=found.map((r,i)=>{const ticker=aligned[i]||'',name=knownNames[ticker]||`台股 ${ticker||'待確認'}`,gain=Number.isFinite(r.gain)?r.gain:r.marketValue-r.cost;return {...r,name,ticker,gain,returnPct:r.cost?gain/r.cost*100:0,todayGain:0,todayReturnPct:0,gain20d:0}});return {rows:out,complete:out.length===aligned.length&&out.every(r=>r.ticker)};
}
const KLINE_AVERAGES=[[3,'#46d7f4'],[5,'#ffcb72'],[20,'#83bbff'],[60,'#c6abff'],[120,'#a9c7c6']];
const KLINE_COLORS={ink:'#eef8f3',muted:'#91a59c',grid:'#254038',up:'#63e7b8',down:'#ff879e',close:'#46d7f4'};
const klineCache=new Map();
const klineDialog=$('#klineDialog');
let klineState={ticker:null,detail:null,bars:[],days:60,selection:null,enabled:new Set([5,20,60,120]),reqId:0};

function calcKlineIndicators(raw){
  if(!raw||!raw.length)return [];
  const sum=[0];
  let ema12=raw[0].close,ema26=ema12,signal=0;
  return raw.map((bar,index)=>{
    ema12+=(bar.close-ema12)*2/13;
    ema26+=(bar.close-ema26)*2/27;
    const macd=ema12-ema26;
    signal+=(macd-signal)*2/10;
    const end=index+1;
    sum.push(sum[index]+bar.close);
    return {
      ...bar,macd,signal,histogram:macd-signal,
      averages:KLINE_AVERAGES.map(([w])=>end>=w?(sum[end]-sum[end-w])/w:null),
      hasCandle:[bar.open,bar.high,bar.low].every(Number.isFinite),
      hasVolume:Number.isFinite(bar.volume)
    };
  });
}
function klineVolLabel(v){
  if(v==null||!Number.isFinite(v))return '—';
  if(v>=1e9)return `${(v/1e9).toFixed(2)}B`;
  if(v>=1e6)return `${(v/1e6).toFixed(1)}M`;
  if(v>=1e3)return `${(v/1e3).toFixed(1)}K`;
  return String(v);
}
function klinePriceLabel(v){
  if(v==null||!Number.isFinite(v))return '—';
  return v.toLocaleString('zh-TW',{minimumFractionDigits:v<100?2:v<1000?1:0,maximumFractionDigits:2});
}
function klineChartLeft(view){
  return view.some(b=>b.close>=1000)?58:48;
}
function klineSessionAt(view,width,offset){
  const left=klineChartLeft(view);
  const idx=Math.floor((offset-left)*view.length/Math.max(1,width-9-left));
  return Math.max(0,Math.min(view.length-1,idx));
}
function renderKlineMaControls(){
  const host=$('#klineMaControls');
  if(!host)return;
  const total=klineState.bars.length;
  host.innerHTML=KLINE_AVERAGES.map(([w,color])=>{
    const disabled=total<w;
    const on=klineState.enabled.has(w)&&!disabled;
    return `<button type="button" class="kline-ma-btn" data-ma="${w}" aria-pressed="${on}"${disabled?' disabled':''} style="${on?`color:${color}`:''}"><i></i>MA${w}</button>`;
  }).join('');
  host.querySelectorAll('[data-ma]').forEach(btn=>btn.onclick=()=>{
    const w=Number(btn.dataset.ma);
    if(klineState.enabled.has(w))klineState.enabled.delete(w);
    else klineState.enabled.add(w);
    renderKlineMaControls();
    drawKlineChart();
  });
}
function drawKlineChart(){
  const canvas=$('#klineCanvas');
  if(!canvas||!klineDialog?.open)return;
  const view=klineState.bars.slice(-klineState.days);
  if(!view.length)return;
  const last=view.length-1;
  const active=Math.max(0,Math.min(klineState.selection??last,last));
  const bar=view[active];

  $('#klineRangeLabel').textContent=`${view[0].date} – ${view[last].date}`;
  const slider=$('#klineSlider');
  if(slider){slider.max=String(last);slider.value=String(active);slider.disabled=last===0}
  $('#klineDate').textContent=bar.date;
  $('#klineOhlc').innerHTML=[['開盤',bar.open],['最高',bar.high],['最低',bar.low],['收盤',bar.close]]
    .map(([label,val])=>`<div><span>${label}</span><strong>${klinePriceLabel(val)}</strong></div>`).join('');
  const maReadout=KLINE_AVERAGES.map(([w,color],idx)=>{
    if(!klineState.enabled.has(w)||bar.averages[idx]==null)return '';
    return `<span style="color:${color}">MA${w} ${klinePriceLabel(bar.averages[idx])}</span>`;
  }).filter(Boolean).join('');
  $('#klineIndReadout').innerHTML=`<span>量 ${klineVolLabel(bar.volume)}</span><span>MACD ${bar.macd.toFixed(2)}</span><span style="color:${KLINE_COLORS.down}">Signal ${bar.signal.toFixed(2)}</span>${maReadout}`;

  const rect=canvas.getBoundingClientRect();
  if(rect.width<80||rect.height<100)return;
  const dpr=devicePixelRatio||1,width=rect.width,height=rect.height;
  if(canvas.width!==Math.round(width*dpr))canvas.width=Math.round(width*dpr);
  if(canvas.height!==Math.round(height*dpr))canvas.height=Math.round(height*dpr);
  const ctx=canvas.getContext('2d');
  ctx.setTransform(dpr,0,0,dpr,0,0);
  ctx.clearRect(0,0,width,height);
  ctx.font='11px -apple-system, BlinkMacSystemFont, sans-serif';

  const line=(x1,y1,x2,y2,color)=>{ctx.strokeStyle=color;ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke()};
  const label=(text,xPos,yPos,align='left')=>{ctx.fillStyle=KLINE_COLORS.muted;ctx.textAlign=align;ctx.fillText(text,xPos,yPos)};
  const scale=(min,max,top,bottom)=>v=>bottom-(v-min)/(max-min||1)*(bottom-top);
  const left=klineChartLeft(view),right=width-9,step=(right-left)/view.length,x=i=>left+(i+.5)*step;
  const curve=(getVal,yFn,color)=>{
    ctx.strokeStyle=color;ctx.lineWidth=1.4;ctx.beginPath();let cont=false;
    view.forEach((b,i)=>{const v=getVal(b);if(v==null||!Number.isFinite(v)){cont=false;return}if(cont)ctx.lineTo(x(i),yFn(v));else ctx.moveTo(x(i),yFn(v));cont=true});
    ctx.stroke();ctx.lineWidth=1;
  };

  const priceTop=22,priceBottom=Math.round(height*.53);
  const volumeTop=priceBottom+26,volumeBottom=Math.round(height*.72);
  const macdTop=volumeBottom+26,macdBottom=height-20;

  const prices=view.flatMap(b=>[b.close,b.low,b.high,...b.averages.filter((_,i)=>klineState.enabled.has(KLINE_AVERAGES[i][0]))].filter(v=>v!=null&&Number.isFinite(v)));
  const low=Math.min(...prices),high=Math.max(...prices);
  const pad=Math.max((high-low)*.045,high*.002);
  const priceY=scale(low-pad,high+pad,priceTop,priceBottom);
  const volMax=Math.max(1,...view.map(b=>b.volume??0));
  const volumeY=scale(0,volMax,volumeTop,volumeBottom);
  const macdMax=Math.max(.01,...view.flatMap(b=>[Math.abs(b.macd),Math.abs(b.signal),Math.abs(b.histogram)]));
  const macdY=scale(-macdMax,macdMax,macdTop,macdBottom),zero=macdY(0);
  const hasCandles=view.some(b=>b.hasCandle),hasVol=view.some(b=>b.hasVolume);

  label(hasCandles?'日K · TWD':'收盤價 · TWD',left,13);
  label(hasVol?'成交量':'成交量無資料',left,volumeTop-7);
  label('MACD (12, 26, 9)',left,macdTop-7);

  for(let i=0;i<=4;i++){
    const v=low+(high-low)*i/4,yy=priceY(v);
    if(i&&low===high)break;
    line(left,yy,right,yy,KLINE_COLORS.grid);
    label(v.toFixed(high>=1000?0:high>=100?1:2),left-5,yy+4,'right');
  }
  line(left,volumeBottom,right,volumeBottom,KLINE_COLORS.grid);
  if(hasVol)label(klineVolLabel(volMax),left-5,volumeTop+4,'right');
  line(left,zero,right,zero,KLINE_COLORS.grid);
  label('0',left-5,zero+4,'right');

  const barW=Math.max(1,Math.min(12,step*.65));
  view.forEach((b,i)=>{
    const cx=x(i),ref=b.open??view[i-1]?.close??b.close,col=b.close>=ref?KLINE_COLORS.up:KLINE_COLORS.down;
    if(b.hasCandle){
      line(cx,priceY(b.high),cx,priceY(b.low),col);
      const top=Math.min(priceY(b.open),priceY(b.close)),h=Math.max(1,Math.abs(priceY(b.open)-priceY(b.close)));
      ctx.fillStyle=col;ctx.fillRect(cx-barW/2,top,barW,h);
    }
    ctx.globalAlpha=.65;
    if(b.hasVolume){ctx.fillStyle=col;ctx.fillRect(cx-barW/2,volumeY(b.volume),barW,volumeBottom-volumeY(b.volume))}
    ctx.fillStyle=b.histogram>=0?KLINE_COLORS.up:KLINE_COLORS.down;
    const hy=macdY(b.histogram);
    ctx.fillRect(cx-barW/2,Math.min(hy,zero),barW,Math.abs(hy-zero));
    ctx.globalAlpha=1;
  });

  if(!hasCandles)curve(b=>b.close,priceY,KLINE_COLORS.close);
  KLINE_AVERAGES.forEach(([w,color],idx)=>{if(klineState.enabled.has(w))curve(b=>b.averages[idx],priceY,color)});
  curve(b=>b.macd,macdY,KLINE_COLORS.ink);
  curve(b=>b.signal,macdY,KLINE_COLORS.down);

  ctx.setLineDash([3,4]);
  line(x(active),priceTop,x(active),macdBottom,KLINE_COLORS.muted);
  ctx.setLineDash([]);

  const ticks=Math.min(view.length,width<440?3:5);
  for(let i=0;i<ticks;i++){
    const ti=Math.round(i*(view.length-1)/Math.max(1,ticks-1));
    const align=i===0?'left':i===ticks-1?'right':'center';
    label(view[ti].date.slice(5),x(ti),height-5,align);
  }
}
async function openKlineModal(ticker){
  const row=rows.find(r=>r.ticker===ticker);
  const name=row?.name||knownNames[ticker]||`台股 ${ticker}`;
  const reqId=++klineState.reqId;
  klineState.ticker=ticker;klineState.detail=null;klineState.bars=[];klineState.selection=null;
  $('#klineTicker').textContent=`${ticker} · K-CURVE`;
  $('#klineTitle').textContent=`${name} ${ticker}`;
  $('#klineRangeLabel').textContent='載入中…';
  $('#klineDate').textContent='—';
  $('#klineOhlc').innerHTML='';
  $('#klineIndReadout').innerHTML='';
  $('#klineFootnote').textContent='';
  $('#klineExternalLink').href=`https://tw.stock.yahoo.com/quote/${encodeURIComponent(ticker)}.TW`;
  $('#klineSummary').innerHTML=row
    ?`<div><span>持股數</span><strong>${fmt(row.shares)} 股</strong></div><div><span>市價</span><strong>NT$${row.price.toLocaleString()}</strong></div><div><span>今日盈虧</span><strong class="${row.todayGain>=0?'positive':'negative'}">${money(row.todayGain)}</strong></div><div><span>未實現損益</span><strong class="${row.gain>=0?'positive':'negative'}">${money(row.gain)}</strong></div>`
    :'';
  const stateEl=$('#klineState');
  stateEl.textContent='正在載入日K線…';stateEl.hidden=false;
  renderKlineMaControls();
  if(!klineDialog.open)klineDialog.showModal();
  try{
    let detail=klineCache.get(ticker);
    if(!detail||Date.now()-detail.at>60000){
      const resp=await fetch(`/api/kline?ticker=${encodeURIComponent(ticker)}`);
      if(!resp.ok)throw new Error(`kline_${resp.status}`);
      const data=await resp.json();
      detail={at:Date.now(),data};
      klineCache.set(ticker,detail);
    }
    if(reqId!==klineState.reqId)return;
    klineState.detail=detail.data;
    klineState.bars=calcKlineIndicators(detail.data.bars||[]);
    if(!klineState.bars.length)throw new Error('empty_kline');
    stateEl.hidden=true;
    $('#klineExternalLink').href=`https://tw.stock.yahoo.com/quote/${encodeURIComponent(detail.data.symbol||`${ticker}.TW`)}`;
    const qLabel=formatQuoteLabel(detail.data.as_of,detail.data.quote_time);
    $('#klineFootnote').textContent=`資料截至 ${qLabel||detail.data.as_of}（${detail.data.symbol}）`;
    renderKlineMaControls();
    requestAnimationFrame(drawKlineChart);
  }catch(err){
    if(reqId!==klineState.reqId)return;
    stateEl.textContent='目前無法載入這檔股票的日K線資料，請稍後再試。';
    stateEl.hidden=false;
  }
}
$('#resultBody').addEventListener('click',e=>{
  const btn=e.target.closest('[data-kline-ticker]');
  if(btn)openKlineModal(btn.dataset.klineTicker);
});
$('#klineClose').onclick=()=>klineDialog.close();
klineDialog.onclick=e=>{if(e.target===klineDialog)klineDialog.close()};
document.querySelectorAll('[data-kdays]').forEach(btn=>btn.onclick=()=>{
  klineState.days=Number(btn.dataset.kdays);
  klineState.selection=null;
  document.querySelectorAll('[data-kdays]').forEach(b=>b.classList.toggle('active',b===btn));
  drawKlineChart();
});
const klineCanvasEl=$('#klineCanvas');
const inspectKline=e=>{
  const view=klineState.bars.slice(-klineState.days);
  if(!view.length)return;
  const rect=klineCanvasEl.getBoundingClientRect();
  klineState.selection=klineSessionAt(view,rect.width,e.clientX-rect.left);
  drawKlineChart();
};
klineCanvasEl.addEventListener('pointermove',e=>{if(e.pointerType==='mouse'||e.buttons===1)inspectKline(e)});
klineCanvasEl.addEventListener('click',inspectKline);
$('#klineSlider').addEventListener('input',e=>{klineState.selection=Number(e.currentTarget.value);drawKlineChart()});

addEventListener('resize',()=>{drawHistory();drawPie(rows);drawKlineChart()});
render();
const restoreHidden=isHiddenPagePersisted();
if(restoreHidden)openHiddenPage();
if(rows.length){const savedDate=savedResultDate();if(restoreHidden||!savedDate||savedDate<todayTaipei())refreshMarketPrices({auto:true})}
