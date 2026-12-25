'use strict';
const $ = (s) => document.querySelector(s);
if(location.pathname!=='/')for(const parent of [document.querySelector('#login-form'),document.querySelector('.sidebar-bottom')]){
  const link=document.createElement('a');link.href='/';link.textContent='中育账号登录 / 切换账号';
  parent.prepend(link);
}
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const state = {view:'overview', csrf:'', page:1, sessionPage:1, q:'', session:'', config:null, status:null, seq:0};
let activation = new URLSearchParams(location.hash.slice(1)).get('activate');
if (activation) history.replaceState(null, '', location.pathname);
const views = {
  overview:['总览','OVERVIEW','助手总览','查看运行情况，继续上一次思考。'],
  history:['历史记录','HISTORY','历史记录','搜索和回看完整问答，历史不会因清空记忆而消失。'],
  sessions:['会话管理','CONVERSATIONS','学习会话','当前会话是最新建的笔记。打开原笔记，新增一页即可追问。'],
  settings:['助手设置','PREFERENCES','助手设置','配置将在下一轮处理时生效，正在进行的任务会先完成。'],
  files:['备份与导出','YOUR DATA','备份与导出','下载完整对话或数据库备份，保留自己的学习积累。']
};
function toast(message, bad=false) { const el=$('#toast'); el.textContent=message; el.classList.toggle('bad',bad);el.hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>el.hidden=true,5000); }
async function api(path, body) {
  const options={credentials:'same-origin', headers:{}};
  if (body !== undefined) { options.method='POST';options.headers={'Content-Type':'application/json','X-CSRF-Token':state.csrf};options.body=JSON.stringify(body); }
  if(state.workspace)options.headers['X-ZY-Workspace']=state.workspace;
  const response=await fetch(prefix+path,options);
  const workspace=response.headers.get('X-ZY-Workspace');
  if(workspace&&state.workspace&&workspace!==state.workspace){location.reload();throw Error('正在切换账号');}
  if(workspace)state.workspace=workspace;
  const result=await response.json();
  if (!response.ok) { if(response.status===401 && !path.includes('/auth/'))showAuth();const error=new Error(result.error||'请求失败，请重试。');error.status=response.status;throw error; }
  return result;
}
function date(value) { if(!value)return '尚无记录'; const d=new Date(typeof value==='number'?value*1000:value);return Number.isNaN(d.getTime())?String(value):new Intl.DateTimeFormat('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(d); }
function bytes(n) { return n>1048576?(n/1048576).toFixed(1)+' MB':(n/1024).toFixed(1)+' KB'; }
function empty(title,sub) {return `<div class="empty"><b>${esc(title)}</b>${esc(sub||'')}</div>`;}
function phaseLabel(s) {
  if(s.account_policy?.banned)return ['账号已封禁','bad'];
  if(s.hub)return ['本机管理',''];
  if(!s.needs_setup&&s.registration_pending)return ['请保存连接并等待联网','warn'];
  if(s.needs_setup)return ['待连接账号','warn'];
  const last=Date.parse(s.last_finished||s.last_started||'');
  if(!Number.isFinite(last)||Date.now()-last>Math.max(s.poll_seconds*2+180,300)*1000)return ['未收到近期心跳','warn'];
  if(!s.enabled)return ['已暂停处理','warn'];
  return ({processing:['正在处理',''],idle:['运行正常',''],error:['需要检查','bad'],paused:['等待恢复','warn']})[s.phase]||['等待检查','warn'];
}
function updateStatus(s) { state.status=s;const [label,kind]=phaseLabel(s);$('#global-status').textContent=label;$('#global-status').className='pill '+kind; }
function actions() {
  if(['accounts'].includes(state.view))return '<button data-action="hub-update">检查更新</button><button data-action="refresh-users">刷新</button>';
  if(state.view==='overview')return `<button data-action="poll">↻ 立即检查</button><button class="primary" data-action="toggle-worker">${state.status?.enabled===false?'恢复处理':'暂停处理'}</button>`;
  if(state.view==='files')return '<button class="primary" data-action="backup">＋ 立即备份</button>';
  return '';
}
function record(r) {return `<button class="record" data-action="detail" data-id="${r.id}"><span class="record-chevron">↗</span><div class="record-meta"><span>${esc(r.title||'会话 '+r.session_id)}</span><span>记录 #${r.id}</span><span>${esc(r.day)}</span>${r.outcome!=='success'?`<span class="pill warn">${r.outcome==='failed'?'处理失败':'处理中'}</span>`:''}</div><h3>${esc(r.question)}</h3><p>${esc((r.answer||'等待回答…').slice(0,160))}${r.answer?.length>160?'…':''}</p></button>`;}
function chart(rows) {
  const map=new Map(rows.map(r=>[r.day,r.requests]));let entries=[];
  for(let i=13;i>=0;i--){const d=new Date(Date.now()-i*86400000);const key=new Intl.DateTimeFormat('en-CA',{timeZone:state.status.timezone,year:'numeric',month:'2-digit',day:'2-digit'}).format(d);entries.push([key,map.get(key)||0]);}
  const max=Math.max(1,...entries.map(e=>e[1]));
  return `<svg class="chart" viewBox="0 0 560 160" role="img" aria-label="最近十四天的模型和搜索请求数"><path d="M20 125H550M20 75H550M20 25H550" stroke="#edf0e8" fill="none"/>${entries.map(([day,n],i)=>`<rect x="${22+i*38}" y="${125-Math.max(2,n/max*94)}" width="19" height="${Math.max(2,n/max*94)}" rx="4" fill="${i===13?'#296e51':'#bcd1b6'}"><title>${day}：${n} 次</title></rect>${i%3===0||i===13?`<text x="${31+i*38}" y="148" text-anchor="middle">${esc(day.slice(5))}</text>`:''}`).join('')}</svg>`;
}
async function overview() {
  const [s,recent]=await Promise.all([api('/api/status'),api('/api/history')]);updateStatus(s);
  const today=new Intl.DateTimeFormat('en-CA',{timeZone:s.timezone,year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
  const requests=s.daily_requests.find(r=>r.day===today)?.requests||0;
  return `<div class="stats">${[
    ['历史问答',s.history_count,'长期保存，随时回看','▤'],[s.shared_usage?'账号今日使用':'今日使用',s.daily_uses,`每日最多 ${s.daily_use_limit} 条，含指令`,'▱'],['今日请求',requests,`每日上限 ${s.request_limit} 次`,'↗'],['待完成任务',(s.jobs.pending||0)+(s.jobs.ready||0),'包含待生成与待回传','◷']
  ].map(([t,n,h,i])=>`<div class="card"><div class="stat-head"><span>${t}</span><span class="stat-icon">${i}</span></div><div class="stat-value">${n}</div><div class="stat-foot">${esc(h)}</div></div>`).join('')}</div>
  <div class="grid-main"><section class="card"><div class="card-header"><h2>使用趋势</h2><small>最近 14 天</small></div>${chart(s.daily_requests)}<div class="chart-label"><i></i>模型生成与搜索请求尝试次数，非费用金额</div></section><section class="card"><div class="card-header"><h2>助手状态</h2><span class="pill ${phaseLabel(s)[1]}">${phaseLabel(s)[0]}</span></div>${[['当前模型',s.model],['检查间隔',s.poll_seconds+' 秒'],['最近云端扫描',date(s.last_poll)],['当前会话',s.active_session.title]].map(([k,v])=>`<div class="info-row"><span>${esc(k)}</span><span>${esc(v)}</span></div>`).join('')}${s.last_error?`<p class="error">最近错误：${esc(s.last_error)}</p>`:''}</section></div>
  <section class="card records"><div class="card-header record"><h2>最近的思考</h2><a href="#history">全部记录 →</a></div>${recent.items.slice(0,3).map(record).join('')||empty('还没有问答记录','在助手目录新建笔记，把问题写在第一页并同步。')}</section><div class="note">历史长期保留；模型只读取提问所在会话中有限长度的上下文。云机器暂停期间，助手无法处理新笔记。</div>`;
}
async function historyView() {
  const params=new URLSearchParams({q:state.q,page:state.page});if(state.session)params.set('session',state.session);
  const data=await api('/api/history?'+params);
  return `<div class="toolbar"><form id="history-search" class="search-form"><input name="q" aria-label="搜索历史" placeholder="搜索问题、回答中的关键词…" value="${esc(state.q)}"><button class="primary">搜索记录</button></form>${state.session?`<button data-action="clear-filter">会话 #${esc(state.session)} ×</button>`:''}<span class="muted">共 ${data.total} 轮问答</span></div><section class="card records">${data.items.map(record).join('')||empty('没有找到匹配的记录','换个关键词试试，或查看全部历史。')}</section>${pager(data.page,20,data.total,'history')}`;
}
function pager(page,size,total,kind){return `<div class="pagination"><span>第 ${page} 页 · 共 ${Math.max(1,Math.ceil(total/size))} 页</span><div class="actions"><button data-action="page" data-kind="${kind}" data-page="${page-1}" ${page<=1?'disabled':''}>← 上一页</button><button data-action="page" data-kind="${kind}" data-page="${page+1}" ${page*size>=total?'disabled':''}>下一页 →</button></div></div>`;}
const selectedSessions=new Set();
async function sessionsView() {
  const data=await api('/api/sessions?page='+state.sessionPage);
  if(!data.total)return empty('还没有会话','在平板的助手目录中新建一本笔记即可开始。');
  return `<div class="toolbar"><button data-action="export-selected">导出所选会话</button><button data-action="select-page">全选本页</button><span id="selected-count">已选 ${selectedSessions.size} 个</span></div><div class="session-grid">${data.items.map(s=>`<section class="card session-card ${s.id===data.active_id?'current':''}"><div class="session-top"><label><input type="checkbox" data-session="${s.id}" ${selectedSessions.has(s.id)?"checked":""}> 会话 #${s.id}</label>${s.id===data.active_id?'<span class="pill">当前会话</span>':'<span>▱</span>'}</div><h2>${esc(s.title)}</h2><p class="hint">${s.turns} 轮问答 · 创建于 ${date(s.created)}</p><div class="actions"><button class="subtle" data-action="session-history" data-id="${s.id}">查看记录</button><button data-action="rename" data-id="${s.id}" data-title="${esc(s.title)}">重命名</button><button data-action="export" data-id="${s.id}">导出</button><button class="text-button" data-action="clear-context" data-id="${s.id}">清空模型记忆</button><button class="delete-session" data-action="delete-session" data-id="${s.id}" data-title="${esc(s.title)}">删除会话</button></div></section>`).join('')}</div>${pager(data.page,10,data.total,'sessions')}`;
}
const numericFields={poll_interval_seconds:['检查间隔（秒）',15,3600],max_jobs_per_poll:['每轮最多处理任务',1,20],max_attempts:['失败最多尝试次数',1,10],max_ai_requests_per_day:['每日模型请求上限',1,10000],daily_use_limit:['每日使用上限（条，含指令）',1,10000],max_tokens:['单次输出上限（token）',200,8192],request_timeout_seconds:['请求超时（秒）',10,300],history_turns:['带入模型的最近问答轮数',0,20],history_chars:['上下文字符上限',1000,30000],max_images:['每题最多图片数',1,3]};
function field(key, value) {if(numericFields[key]){const [name,min,max]=numericFields[key];return `<label>${name}<input type="number" name="${key}" min="${min}" max="${max}" required value="${value}"></label>`;}return '';}
let presets={};
const protocolName={chat:'Chat Completions',responses:'Responses',messages:'Claude Messages',generateContent:'Gemini generateContent'};
async function getModels(){
  const f=$('#credentials-form').elements, choices=$('#model-list');
  const provider=f.provider.value, base=f.deepseek_base_url.value, key=f.deepseek_key.value;
  choices.hidden=true;
  const {models}=await api('/api/models',{provider,base,key});
  if(f.provider.value!==provider||f.deepseek_base_url.value!==base||f.deepseek_key.value!==key)return;
  if(!models.length)return toast('厂商未返回模型，请手动填写 ID。');
  choices.replaceChildren(new Option('从 '+models.length+' 个模型中选择',''), ...models.map(id=>new Option(id,id)));
  choices.hidden=false;
  choices.onchange=()=>{if(choices.value)f.model.value=choices.value;};
  choices.focus();
}
function appearance(color){
  if(!/^#[a-f0-9]{6}$/i.test(color))color='#7144bd';
  document.documentElement.style.setProperty('--accent',color);
  localStorage.themeColor=color;
}
appearance(localStorage.themeColor);
document.addEventListener('change',e=>{
  if(['deepseek_base_url','deepseek_key'].includes(e.target.name))$('#model-list').hidden=true;
  if(e.target.id==='accent')appearance(e.target.value);
  if(e.target.name==='provider'){
    const f=e.target.form.elements, [,base,model]=presets[e.target.value];
    const kind=e.target.value,c=state.config.config,current=kind===c.provider;
    f.deepseek_base_url.value=current?c.deepseek_base_url:base;
    f.model.value=current?c.model:model;f.deepseek_key.value='';
    f.deepseek_key.required=(!current||!state.config.credentials.deepseek_key_set)&&!(state.config.personal_sync&&!state.config.credentials.password_set);
    f.page_vision.checked=current?c.page_vision:presets[kind][4];
    $('#wire').textContent=protocolName[presets[kind][3]];
    $('#minimax-help').hidden=kind!=='minimax';
    $('#model-list').hidden=true;
  }
});
function connections(v){
  const c=v.config,cr=v.credentials;presets=v.providers;
  return `<section class="card settings-section"><details ${!cr.password_set?'open':''}><summary>首次使用 · 从连接到提问</summary>
  <ol><li>填入学校的中育 API、账号和密码，选择模型并保存密钥。首次保存会启动助手。</li>
  <li>等总览显示“运行正常”，在平板同步云笔记，打开 ${esc(c.control_subdir)}。</li>
  <li>直接新建笔记，在第一页键入或手写问题，保存并同步。再次同步后，翻到笔记末尾查看回答。追问请新增一页，换话题请另建笔记。可以试问“画出 y=x² 和 y=2x，解释它们的变化趋势”。</li></ol></details></section>
  <form id="credentials-form" class="card settings-section"><h2>连接中育与模型</h2>${registration(v)}
  <p>${cr.bound?'历史已绑定学校和账号。密码或密钥留空即保留。':'首次成功连接后，历史将绑定此学校和账号。'}</p>
  <div class="form-grid">
  <label>中育 API 地址<input type="url" name="apiBase" required ${cr.bound?'readonly':''} value="${esc(cr.apiBase)}" placeholder="填写学校提供的完整地址"></label>
  <label>中育账号<input name="userName" required ${cr.bound?'readonly':''} value="${esc(cr.userName)}"></label>
  <label>中育密码<input name="password" type="password" autocomplete="new-password" ${cr.password_set?'':'required'}></label>
  <label>模型厂商<select name="provider">${Object.entries(presets).map(([k,p])=>`<option value="${k}" ${k===c.provider?'selected':''}>${p[0]}</option>`).join('')}</select></label>
  <label>模型 API 地址<input name="deepseek_base_url" type="url" required value="${esc(c.deepseek_base_url)}"><small><span id="wire">${protocolName[presets[c.provider][3]]}</span> · 更换厂商或地址须填写新密钥。</small></label>
  <label>模型密钥<input type="password" name="deepseek_key" autocomplete="new-password" ${cr.deepseek_key_set||v.personal_sync?'':'required'}>${v.personal_sync?'<small>首次连接时留空可下载学生中心的模型和密钥。填写新密钥将加密同步到此账号的其他设备。</small>':''}</label>
  <p class="full" id="minimax-help" ${c.provider==='minimax'?'':'hidden'}>MiniMax H3 用于视频生成。问答请填对话模型 ID，例如 MiniMax-M4。国内站 https://api.minimax.cn/v1，国际站 https://api.minimax.io/v1，请使用对应平台的密钥。</p>
  <div class="full model-field"><label>模型 ID<input required name="model" value="${esc(c.model)}" placeholder="填写厂商提供的模型或接入点 ID"></label>
  <button type="button" data-action="models">获取模型列表</button>
  <select id="model-list" aria-label="选择模型 ID" hidden></select>
  <small>使用厂商的 API 密钥。获取列表不会切换模型，保存后才生效。</small></div>
  <label class="toggle full"><input type="checkbox" name="page_vision" ${c.page_vision?'checked':''}>页面识别 · 按笔记对话需要开启，并使用支持图片的模型。关闭后不会处理新页。</label>
  </div><div class="form-actions"><button class="primary" type="submit">${v.personal_sync?'保存并同步到我的中育账号':cr.password_set?'保存连接':'保存并启动'}</button></div>${personalSyncStatus(v.personal_sync)}</form>
  <section class="card settings-section"><h2>${v.tester?'永久测试版 · 开发功能已解锁':v.developer?'开发版':'分发版 · 高中知识点答疑'}</h2>
  <p>${v.developer?'可自定义提示词和次数。':'每天 10 次，北京时间零点重置。提示词固定。'} 问题与指令共用额度，超限静默跳过。</p>
  <div class="actions">${v.developer?'':'<button data-action="edition">申请开发版</button>'}${prefix?'':'<button data-action="upgrade">检查更新</button>'}
  <button data-action="purple">紫色</button><button data-action="white">白色</button><label>自定义主题色 <input type="color" id="accent" value="${esc(localStorage.themeColor)}"></label></div><small>深浅模式跟随系统。</small></section>`;
}
async function extras(action){
  if(action==='edition'){
    const r=await api('/api/edition',{});
    openModal('申请开发版',`<form id="edition-form" class="dialog-form"><label>将申请码交给分发者<input readonly value="${esc(r.code)}"></label>
    <label>粘贴收到的解锁码<input name="signature" required maxlength="128"></label><button type="submit">解锁</button></form>`);
  }else if(action==='upgrade'){
    const r=await api('/api/upgrade',{});
    if(r.status==='active'||r.status==='activating')return toast('正在升级，稍后重新检查。');
    if(r.current===r.latest)return toast('已是最新版本 '+r.current.slice(0,8));
    if(confirm((r.status==='failed'?'上次升级失败。':'')+'从 '+r.current.slice(0,8)+' 升级到 '+r.latest.slice(0,8)+(r.status==='windows'?'？下载验证后请在本机完成安装。':'？将备份数据并短暂重启。'))){
      await api('/api/upgrade',{target:r.latest});toast('已开始升级。稍后刷新并检查版本。');
    }
  }else{appearance(action==='white'?'#ffffff':'#7144bd');$('#accent').value=localStorage.themeColor;}
}
async function settingsView() {
  if(studentMode){location.assign('/');return '';}
  const v=await api('/api/config');state.config=v;const c=v.config,cr=v.credentials;
  return connections(v)+`<form id="folder-name" class="card settings-section"><h2>平板助手文件夹</h2><label>文件夹名称<input name="name" required maxlength="64" value="${esc(v.folder_name_request||c.control_subdir)}"></label><p>${v.folder_name_request?'等待助手同步改名':'改名后，文件夹中的会话和笔记会保留。'}</p><button>保存文件夹名称</button></form><form id="settings-form"><section class="card settings-section"><h2>回答与配图</h2><div class="form-grid"><label class="toggle full"><input type="checkbox" name="auto_images" ${c.auto_images?'checked':''}>AI 自动搜图 · 向维基共享资源发送简短主题词，每条最多配 1 张</label><label class="toggle"><input type="checkbox" name="reply_images" ${c.reply_images?'checked':''}>允许加载指定网站的图片直链</label><label>可信图片域名（空格分隔）<input name="image_hosts" value="${esc(c.image_hosts)}"></label><label>思考强度<select name="thinking">${[['off','关闭'],['low','低'],['high','标准'],['max','最高']].map(([k,n])=>`<option value="${k}" ${c.thinking===k?'selected':''}>${n}</option>`).join('')}</select></label>${field('max_tokens',c.max_tokens)}${field('max_images',c.max_images)}<label class="toggle full"><input name="web_search" type="checkbox" ${c.web_search?'checked':''}>键入问题自动联网搜索 · 先识别当前页，再向已选模型服务请求搜索。支持 DeepSeek、OpenAI、Gemini 和通义的兼容模型，可能产生额外费用。</label><label class="full">回答风格与系统提示词（保存后对下一条问题生效）<textarea name="system_prompt" maxlength="12000" rows="4">${esc(c.system_prompt)}</textarea></label></div></section><section class="card settings-section"><h2>记忆与处理节奏</h2><p>上下文上限只影响发给模型的内容，不删除历史记录。</p><div class="form-grid">${['history_turns','history_chars','poll_interval_seconds','daily_use_limit','max_ai_requests_per_day'].map(k=>field(k,c[k])).join('')}</div><details class="details"><summary>高级配置：任务、笔记文件夹与渲染</summary><div class="form-grid"><label class="toggle full"><input type="checkbox" name="notebook_mode" ${c.notebook_mode?'checked':''}>每本笔记独立对话，回复追加到末尾。关闭后沿用旧版文件夹会话，处理文件夹中的笔记标题。</label>${['max_jobs_per_poll','max_attempts','request_timeout_seconds'].map(k=>field(k,c[k])).join('')}<label>时区<input name="timezone" required value="${esc(c.timezone)}"></label>${[['control_dir','提问文件夹 ID'],['work_dir','父文件夹 ID'],['font_regular','正文字体路径（留空自动选择）'],['font_bold','粗体字体路径'],['font_symbols','符号字体路径']].map(([k,n])=>`<label>${n}<input name="${k}" value="${esc(c[k])}"></label>`).join('')}<label class="toggle"><input type="checkbox" name="create_folder" ${c.create_folder?'checked':''}>找不到文件夹时自动创建</label><label class="toggle"><input type="checkbox" name="ignore_existing_on_first_run" ${c.ignore_existing_on_first_run?'checked':''}>首次连接跳过已有页面</label></div><p class="section-help">绑定目录改名请使用上面的文件夹名称设置。首次扫描选项不改变已登记任务。</p></details><div class="form-actions"><button class="primary" type="submit">保存助手设置</button></div></section></form>
<section class="card settings-section"><h2>后台访问</h2><p>管理员密码独立于中育账号和模型密钥。</p><button data-action="password">修改管理员密码</button></section>`;
}
async function filesView(){const [data,archives]=await Promise.all([api('/api/files'),api('/api/archives',{})]);return `<div class="stack">${archivePanel(archives,false)}<section class="card"><div class="card-header"><h2>用户端会话历史</h2><small>会话包 · Markdown · JSON</small></div><form id="import-pack" class="actions"><label>会话包或旧版 conversation.json<input required type="file" name="file" accept=".zip,.json"></label><button type="submit">仅导入用户端历史</button></form>${data.exports.length?`<div class="table-scroll"><table class="file-table"><thead><tr><th>会话文件</th><th>导出时间</th><th>大小</th><th>下载</th></tr></thead><tbody>${data.exports.map(f=>`<tr><td>${esc(f.name.slice(0,48))}${f.name.length>48?'…':''}</td><td>${date(f.modified)}</td><td>${bytes(f.bytes)}</td><td>${f.kind==="bundle"?`<a href="${prefix}/api/files/exports/${encodeURIComponent(f.name)}" download>下载会话包</a>`:`<a href="${prefix}/api/files/exports/${encodeURIComponent(f.name)}/conversation.md" download>Markdown ↗</a><a href="${prefix}/api/files/exports/${encodeURIComponent(f.name)}/conversation.json" download>JSON ↗</a>`}</td></tr>`).join('')}</tbody></table></div>`:empty('还没有导出文件','在「会话管理」中选择会话，点击导出。')}<p class="section-help">会话包保存问答和已缓存的配图。需要备份手写页、附件和原始排版时，请使用本页的完整备份。</p></section><section class="card"><div class="card-header"><h2>数据库备份</h2><small>7 份日备份 · 4 份周备份</small></div>${data.backups.length?`<div class="table-scroll"><table class="file-table"><thead><tr><th>备份文件</th><th>生成时间</th><th>大小</th><th>下载</th></tr></thead><tbody>${data.backups.map(f=>`<tr><td>${esc(f.name)}</td><td>${date(f.modified)}</td><td>${bytes(f.bytes)}</td><td><a href="${prefix}/api/files/backups/${encodeURIComponent(f.name)}" download>下载备份 ↗</a></td></tr>`).join('')}</tbody></table></div>`:empty('暂时没有备份','点击「立即备份」创建完整数据库快照。')}<p class="section-help">自动备份在服务运行时执行，手动备份不会自动删除。备份不包含外部账号配置文件。下载到其他设备，可避免备份与服务器一起丢失。</p></section></div>`;}
const studentMode=location.pathname==='/me/console';
const prefix = studentMode?'/me':location.pathname.match(/^\/u\/[0-9a-f]{32}/)?.[0]||'';
function navigation(s){
  const nav=$('aside nav');
  if(s.hub){
    views.accounts=['本机账号','一体机','账号管理','教室一体机 '+s.version+' · '+s.platform+' · 已同步账号跨设备共享额度。'];
    nav.innerHTML='<button class="nav" data-view="accounts">本机账号</button><button class="nav" data-action="password">管理员密码</button>';
  }
  if(s.account && !$('#account-name')){
    const a=document.createElement('a');a.id='account-name';a.href='/';a.textContent='← 全部账号 · '+s.account;
    $('#page-title').before(a);
  }
}
const versionName=dev=>dev?"开发版":"分发版";
function archivePanel(archives,multi){
  const restoreAction=multi?'restore-all':'rebuild';
  const restoreLabel=multi?'一键恢复此包':'导入并在平板新建';
  return `<section class="card settings-section"><h2>${multi?'所有账号的笔记备份与恢复':'平板笔记与会话备份'}</h2>
  <p>${multi?'备份各账号的助手会话和原始笔记，恢复到独立文件夹。':'完整备份保存助手目录、原始笔记页和用户端历史。需要删除旧目录时，请在平板自行操作。'}</p>
  <button data-action="capture-all" ${archives.busy?'disabled':''}>${multi?'一键备份所有账号':'备份当前账号'}</button> <button data-action="refresh-users">刷新进度</button>
  <p role="status">${esc(archives.message)}</p>
  ${archives.files.map(name=>`<p class="actions"><a download href="${prefix}/api/files/archives/${encodeURIComponent(name)}">${esc(name)}</a><button data-action="${restoreAction}" data-title="${esc(name)}" ${archives.busy?'disabled':''}>${restoreLabel}</button></p>`).join('')}
  <form id="restore-hub" data-mode="${multi?'restore':'rebuild'}" class="actions"><label>${multi?'整机备份 ZIP':'完整备份 ZIP、会话 ZIP 或 conversation.json'}<input type="file" name="file" required accept="${multi?'.zip':'.zip,.json'}"></label><button ${archives.busy?'disabled':''}>${restoreLabel}</button></form>
  ${multi?'':'<p class="section-help">完整备份按原名重建目录和原始笔记。普通会话包按问答文字重新排页。平板同步后可见，普通会话包恢复后可在对应笔记中新增一页追问。</p>'}</section>`;
}
async function hubUpdate(button){
  const initial=button.textContent;
  try{
    button.textContent='正在检查…';
    const info=await api('/api/upgrade',{});
    if(info.latest===info.current)return toast('一体机 '+info.current+' 已是最新版。');
    if(!confirm('一体机 '+info.platform+' · '+info.current+' → '+info.latest+'\\n下载并验证安装包？请在本机打开安装包，确认 Windows 管理员提示。覆盖安装保留所有账号与历史，安装时会短暂暂停助手。'))return;
    button.textContent='正在下载并验证…';
    const result=await api('/api/upgrade',{target:info.latest});
    if(!state.status?.hub)return;
    openModal('一体机更新已验证', '<p>版本 '+esc(result.latest)+' · '+esc(result.platform)+'</p><p>请在浏览器下载列表打开安装包，按 Windows 提示完成覆盖安装。安装完成后刷新本页确认版本。</p><p><a id="hub-installer" class="primary" download href="'+esc(result.download)+'">重新下载安装包</a></p><p class="serial">SHA-256 '+esc(result.sha256)+'</p>');
    $('#hub-installer').click();
  }finally{button.textContent=initial;}
}
async function accounts(){
  const [{rows},archives]=await Promise.all([api('/api/accounts',{}),api('/api/archives',{})]);
  return `<section class="stack"><form id="add-account" class="card settings-section"><h2>添加中育账号</h2><div class="actions"><label>昵称 <input name="name" required maxlength="32" placeholder="请使用代号"></label><button class="primary">添加账号</button></div></form>
  ${archivePanel(archives,true)}
  ${rows.map(r=>{
    const btn=(action,label)=>`<button data-action="account" data-id="${r.id}" data-kind="${action}" data-title="${esc(r.name)}">${label}</button>`;
    const s=r.status;
    return `<article class="card settings-section"><h2>${esc(r.name)} · ${r.archived?'已归档':r.error?'数据异常':phaseLabel(s)[0]}</h2>
      ${s?`<p>${esc(s.model)} · ${versionName(r.dev)} · 今日 ${s.daily_uses} / ${s.daily_use_limit} · 历史 ${s.history_count} 条</p>`:''}
      ${r.device?`<p class="serial">联网编号 ${r.device}</p>`:''}
      <div class="actions">${r.archived?btn('restore','恢复账号'):`<a href="/u/${r.id}/">进入管理 →</a>${s&&!s.needs_setup?(s.enabled?btn('pause','暂停'):btn('resume','恢复运行')):''}${btn('rename','改名')+btn('archive','归档')}`}</div></article>`;
  }).join('')}</section>`;
}
function registration(v){

  const r=v.registration;
  return `<label>联网昵称<input name="nickname" maxlength="32" value="${esc(state.status?.account||r.name)}" ${prefix?'readonly':''} placeholder="留空自动生成"></label>
  <p class="serial">保存连接即向 zyadmin.spacy.top 登记中育账号、学校 API 地址、昵称、安装编号、客户端类型、软件版本、授权状态及用量。${v.personal_sync?'学生中心验证中育账号后，加密保存本机填写的模型密钥，供同一账号在其他设备登录时使用。锡中账号通过学校 HTTP 接口验证。':'问答记录保存在本机。'}</p>
  <p class="serial">${r.device?'编号 '+r.device+' · '+(r.synced?'最近同步 '+date(r.synced):'等待联网，失败自动重试'):'首次联网成功后即可使用。可把编号发给管理员切换版本。'}</p>`;
}
const renderers={accounts,overview,history:historyView,sessions:sessionsView,settings:settingsView,files:filesView};
async function load(view=state.view) {
  if(state.status?.hub)view='accounts';else if(!views[view])view='overview';state.view=view;const seq=++state.seq;
  const [name,kicker,title,subtitle]=views[view];$('#breadcrumb').textContent=name;$('#page-kicker').textContent=kicker;$('#page-title').textContent=title;$('#page-subtitle').textContent=subtitle;
  document.querySelectorAll('[data-view]').forEach(el=>el.classList.toggle('active',el.dataset.view===view));$('#page-actions').innerHTML=actions();$('#content').innerHTML='<div class="loading">正在读取…</div>';
  try{const html=await renderers[view]();if(seq!==state.seq)return;$('#content').innerHTML=html;
    if(view==='settings'){
      const settingsForm=$('#settings-form');
      const fields=settingsForm.elements;
      fields.system_prompt.closest('label').insertAdjacentHTML('afterend',
        '<label class="toggle full"><input name="share_custom_prompt" type="checkbox">将自定义提示词同步到我的中育账号（新账号默认开启，其他登录设备和管理员可查看全文）</label><small class="full">管理员可查看模型、密钥配置状态、最近一次调用状态和预设提示词。关闭共享后，下次同步会移除该设备上报的自定义提示词。</small>');
      fields.share_custom_prompt.checked=state.config.config.share_custom_prompt;
      const policy=state.status?.account_policy||{};
      if(state.status?.shared_usage){
        fields.daily_use_limit.value=state.status.daily_use_limit;
        fields.daily_use_limit.disabled=true;
        fields.daily_use_limit.insertAdjacentHTML('afterend','<small>全端共享，在<a href="https://zyai.spacy.top/" target="_blank" rel="noopener">学生中心</a>调整</small>');
      }else if(policy.quota!=null)fields.daily_use_limit.disabled=true;
      if(policy.prompt!=null)fields.system_prompt.disabled=true;
      if(!state.config.developer)for(const key of ['daily_use_limit','system_prompt','timezone'])fields[key].disabled=true;
      if(state.config.config.provider!=='deepseek')fields.thinking.disabled=true;
    }$('#page-actions').innerHTML=actions();}catch(e){if(seq===state.seq)$('#content').innerHTML=empty('暂时无法读取',e.message);toast(e.message,true);}
}
function personalSyncStatus(sync){
  if(!sync || !sync.state)return '';
  const status={local:'已保存到本机',synced:'已同步到学生中心 · '+date(sync.synced),failed:'同步失败，可重新保存连接',pending:'本机已保存，等待同步到学生中心'}[sync.state]||'';
  return '<p class="serial" role="status">'+esc(status)+(sync.message?' · '+esc(sync.message):'')+'</p>';
}
function showAuth(){if(studentMode){location.replace('/');return;}state.csrf='';$('#app').hidden=true;$('#auth').hidden=false;$('#modal').close();if(!activation){$('#confirm-label').hidden=true;$('#login-form input[name=confirm]').required=false;$('#login-title').textContent='登录管理后台';$('#login-description').textContent='使用管理员密码，进入你的学习工作台。';$('#password-label').textContent='管理员密码';$('#login-submit').textContent='进入管理台 →';}}
async function enter(session){state.csrf=session.csrf;$('#auth').hidden=true;$('#app').hidden=false;const s=await api('/api/status');updateStatus(s);navigation(s);await load((!studentMode&&(s.needs_setup||s.registration_pending))?'settings':views[location.hash.slice(1)]?location.hash.slice(1):'overview');}
function openModal(title,html){$('#modal-title').textContent=title;$('#modal-body').innerHTML=html;$('#modal').showModal();}
async function detail(id){const r=await api('/api/history/'+id);const sources=Array.isArray(r.metadata.sources)?r.metadata.sources:[];openModal('问答记录 #'+r.id,`<div class="record-meta">会话 #${r.session_id} · ${esc(r.day)} · ${esc(r.model||'旧版导入')}</div><div class="qa-block"><span>你的提问</span><pre>${esc(r.question)}</pre></div><div class="qa-block answer"><span>AI 回答</span><pre>${esc(r.answer||'尚未生成')}</pre></div>${sources.length?`<div class="sources">搜索来源：${sources.map(s=>{let u;try{u=new URL(s.url);}catch{return esc(s.title);}return ['http:','https:'].includes(u.protocol)?`<div><a href="${esc(u.href)}" target="_blank" rel="noopener noreferrer">${esc(s.title||s.url)} ↗</a></div>`:esc(s.title);}).join('')}</div>`:''}<p class="hint">${r.images.length?'此题包含 '+r.images.length+' 张图片，历史仅记录原链接。':''} ${r.metadata.usage?.total_tokens?'模型用量：'+Number(r.metadata.usage.total_tokens)+' token':''}</p><div class="form-actions"><button data-action="copy-answer" data-id="${r.id}">复制回答</button><button class="primary" data-action="export" data-id="${r.session_id}">导出此会话</button></div>`);
  const target=$('.answer pre');
  try {
    const rows=await api('/api/preview/'+id);
    target.replaceChildren();
    for(const row of rows.flat()){
      for(const [style,value] of (row.runs||[['normal',row]])){
        const node=document.createElement(style==='png'?'img':style==='accent'?'b':'span');
        if(style==='png'){
          node.className=row.photo?'reply-photo':'formula'; node.alt='公式或图像';
          node.onload=()=>node.width=Math.max(1,Math.round(node.naturalWidth*0.24));
          node.src='data:image/png;base64,'+value;
        }else node.textContent=value;
        target.append(node);
      }
      target.append(document.createElement('br'));
    }
  }catch{/* Keep the stored text available if preview fails. */}
}

function editDialog(action,id,title=''){
  const clear=action==='clear-context',password=action==='password';
  openModal(clear?'清空此会话的模型记忆':password?'修改管理员密码':'修改后台名称',`<form id="dialog-form" class="dialog-form" data-action="${action}" data-id="${id||''}">${clear?'<p>后续回答将从新的上下文起点开始。已经保存的问题和回答仍可查询、导出。</p>':password?'<label>当前密码<input name="current_password" type="password" required autocomplete="current-password"></label><label>新密码（至少 12 个字符）<input name="password" type="password" minlength="12" maxlength="256" required autocomplete="new-password"></label><label>确认新密码<input name="confirm" type="password" required autocomplete="new-password"></label>':`<label>会话名称<input name="title" maxlength="80" required value="${esc(title)}" placeholder="例如：数学错题、英语写作"></label><p class="hint">仅修改后台显示的名称。</p>`}<div class="form-actions"><button type="button" data-action="close-modal">取消</button><button class="primary" type="submit">${clear?'确认清空记忆':'保存'}</button></div></form>`);
}
document.addEventListener('click',async e=>{
  const nav=e.target.closest('[data-view]');if(nav){location.hash=nav.dataset.view;return;}
  const button=e.target.closest('button[data-action]');if(!button)return;const {action,id,kind,page,title}=button.dataset;
  button.disabled=true;
  try{
    if(action==='hub-update')await hubUpdate(button);
    else if(action==='models')await getModels();
    else if(['edition','upgrade','purple','white'].includes(action))await extras(action);
    else if(action==='detail')await detail(id);
    else if(['rename','clear-context','password'].includes(action))editDialog(action,id,title);
    else if(action==='delete-session'){
      openModal('删除会话 #'+id,`<form class="dialog-form" id="delete-session" data-id="${id}">
        <b>${esc(title)}</b><p>删除后台问答和记忆，取消待处理任务，无法在管理台撤销。已有备份和导出保留。</p>
        <p>平板笔记保留，助手停止处理这个会话。要继续提问，请另建笔记。</p>
        <div class="form-actions"><button type="button" data-action="close-modal" autofocus>取消</button>
        <button class="delete-session" type="submit">确认删除</button></div></form>`);
    }
    else if(action==='close-modal')$('#modal').close();
    else if(action==='session-history'){state.session=id;state.q='';state.page=1;location.hash='history';if(state.view==='history')await load();}
    else if(action==='clear-filter'){state.session='';state.page=1;await load();}
    else if(action==='select-page'){for(const box of document.querySelectorAll('[data-session]')){box.checked=true;selectedSessions.add(+box.dataset.session);}$('#selected-count').textContent='已选 '+selectedSessions.size+' 个';}
    else if(action==='export-selected'){
      if(!selectedSessions.size)throw Error('请先选择会话');
      const r=await api('/api/exports',{session_ids:[...selectedSessions]});
      const a=document.createElement('a');a.href=prefix+'/api/files/exports/'+encodeURIComponent(r.name);a.download=r.name;a.click();
      selectedSessions.clear();await load();toast('会话包已生成');
    }
    else if(action==='export'){await api('/api/exports',{session_id:Number(id)});$('#modal').close();toast('导出完成，可直接下载。');if(state.view==='files')await load();else location.hash='files';}
    else if(action==='backup'){await api('/api/backups',{});toast('备份完成，已校验数据库完整性。');await load();}
    else if(action==='toggle-worker'){await api('/api/control',{action:state.status.enabled?'pause':'resume'});toast(state.status.enabled?'已请求暂停，当前任务会先完成。':'已恢复处理。');await load();}
    else if(action==='capture-all'||action==='restore-all'||action==='rebuild'){
      if(action==='rebuild'&&!confirm(rebuildNotice))return;
      if(action==='restore-all'&&!confirm('将创建独立的云端恢复副本，并导入本地会话。继续？'))return;
      await api('/api/archives',{action:action==='capture-all'?'capture':action==='rebuild'?'rebuild':'restore',name:title});await load();
    }
    else if(action==='refresh-users')await load();
    else if(action==='account'){
      const name=kind==='rename'?prompt('新昵称',title):'';
      if(name===null||kind==='archive'&&!confirm('暂停并归档 '+title+'？账号和历史会保留，可随时恢复。'))return;
      await api('/api/accounts',{action:kind,id,name});await load();
    }
    else if(action==='poll'){await api('/api/control',{action:'poll'});toast('已通知后台检查新任务；暂停状态下不会处理任务。');}
    else if(action==='page'){if(kind==='history')state.page=Number(page);else state.sessionPage=Number(page);await load();}
    else if(action==='copy-answer'){const r=await api('/api/history/'+id);await navigator.clipboard.writeText(r.answer||'');toast('回答已复制。');}
  }catch(error){toast(error.message,true);}finally{button.disabled=false;}
});
document.addEventListener('change',e=>{if(e.target.matches('[data-session]')){
 const id=+e.target.dataset.session;if(e.target.checked)selectedSessions.add(id);else selectedSessions.delete(id);
 $('#selected-count').textContent='已选 '+selectedSessions.size+' 个';
}});
const rebuildNotice='将用新编号创建助手目录和笔记，并将用户端绑定到恢复的目录。原有目录和笔记由你自行处理。继续？';
async function importPack(file){
  if(!file||!file.size||file.size>64*1024*1024)throw Error('请选择 64 MiB 以内的会话包');
  const {upload}=await api('/api/imports',{action:'begin'});
  try{
    for(let offset=0;offset<file.size;offset+=42000){
      const bytes=new Uint8Array(await file.slice(offset,offset+42000).arrayBuffer());
      await api('/api/imports',{action:'chunk',upload,offset,data:btoa(String.fromCharCode(...bytes))});
    }
    const r=await api('/api/imports',{action:'finish',upload});
    toast('已导入 '+r.imported+' 个会话、'+r.turns+' 条记录，跳过 '+r.skipped+' 个重复会话');
    location.hash='sessions';
  }catch(e){await api('/api/imports',{action:'cancel',upload}).catch(()=>{});throw e;}
}
document.addEventListener('submit',async e=>{
  const form=e.target;if(form.id==='login-form')return;e.preventDefault();const submit=form.querySelector('[type="submit"]')||form.querySelector('button');if(submit)submit.disabled=true;
  try{
    const fields=Object.fromEntries(new FormData(form));
    if(form.id==='folder-name'){const r=await api('/api/folder-name',{name:fields.name,revision:state.config.revision});toast(r.message);await load();}
    else if(form.id==='restore-hub'){
      const mode=form.dataset.mode;
      if(!confirm(mode==='rebuild'?rebuildNotice:'将按中育账号恢复包中的会话和云笔记副本，继续？'))return;
      const file=form.elements.file.files[0];
      const {key}=await api('/api/archive-upload',{action:'begin'});
      try{
        for(let offset=0;offset<file.size;offset+=42000){
          const bytes=new Uint8Array(await file.slice(offset,offset+42000).arrayBuffer());
          await api('/api/archive-upload',{action:'chunk',key,offset,data:btoa(String.fromCharCode(...bytes))});
        }
        const r=await api('/api/archive-upload',{action:'finish',key,purpose:mode});
        await api('/api/archives',{action:mode,name:r.name});await load();
      }catch(e){await api('/api/archive-upload',{action:'cancel',key}).catch(()=>{});throw e;}
    }
    else if(form.id==='import-pack')await importPack(form.elements.file.files[0]);
    else if(form.id==='add-account'){const r=await api('/api/accounts',{...fields,action:'add'});location.href='/u/'+r.id+'/#settings';}
    else if(form.id==='history-search'){state.q=fields.q;state.page=1;await load();}
    else if(form.id==='settings-form'){
      const changes={};for(const el of form.elements){if(!el.name||el.disabled)continue;changes[el.name]=el.type==='checkbox'?el.checked:el.type==='number'?Number(el.value):el.value;}
      state.config=await api('/api/config',{changes,revision:state.config.revision});toast('助手设置已保存。');await load();
    }else if(form.id==='edition-form'){await api('/api/edition',{signature:fields.signature.trim()});$('#modal').close();await load();}
    else if(form.id==='credentials-form'){fields.page_vision=form.elements.page_vision.checked;state.config=await api('/api/credentials',{...fields,sync_personal:!!state.config.personal_sync,revision:state.config.revision});form.reset();toast(state.config.personal_sync?.state==='synced'?'已下载账号模型和密钥。':state.config.personal_sync?'本机已保存，配置已进入同步队列。':'已保存，请在总览检查连接状态。');updateStatus(await api('/api/status'));await load();}
    else if(form.id==='delete-session'){
      const id=Number(form.dataset.id);
      await api('/api/sessions',{action:'delete',id,confirm:true});
      if(Number(state.session)===id){state.session='';state.page=1;}
      state.sessionPage=1;$('#modal').close();toast('会话已删除。');
      updateStatus(await api('/api/status'));await load();
    }
    else if(form.id==='dialog-form'){
      const action=form.dataset.action,id=Number(form.dataset.id);
      if(action==='password'){if(fields.password!==fields.confirm)throw new Error('两次输入的新密码不一致。');const session=await api('/api/auth/password',fields);state.csrf=session.csrf;}
      else await api('/api/sessions',{action:action==='clear-context'?'clear':action,id,title:fields.title});
      $('#modal').close();toast('操作已完成。');await load();
    }
  }catch(error){toast(error.message,true);}finally{if(submit)submit.disabled=false;}
});
$('#login-form').addEventListener('submit',async e=>{
  e.preventDefault();const form=e.target;const fields=Object.fromEntries(new FormData(form));const button=$('#login-submit');button.disabled=true;$('#auth-error').textContent='';
  try{if(activation&&fields.password!==fields.confirm)throw new Error('两次输入的密码不一致。');const session=await api(activation?'/api/auth/activate':'/api/auth/login',{password:fields.password,token:activation});activation=null;form.reset();await enter(session);}catch(error){if(activation&&error.status===401){activation=null;form.reset();showAuth();}$('#auth-error').textContent=error.message;}finally{button.disabled=false;}
});
$('#modal-close').onclick=()=>$('#modal').close();
$('#refresh').onclick=()=>load();
$('#logout').onclick=async()=>{if(studentMode){const form=document.createElement('form');form.action='/me/logout';form.method='post';const input=document.createElement('input');input.name='csrf';input.value=state.csrf;form.append(input);document.body.append(form);form.submit();return;}try{await api('/api/auth/logout',{});showAuth();}catch(e){toast(e.message,true);}};
window.addEventListener('hashchange',()=>{if(state.csrf)load(location.hash.slice(1));});
if(activation){$('#login-title').textContent='设置你的管理员密码';$('#login-description').textContent='激活链接仅使用一次。设置密码后，就可以管理自己的 AI 助手。';$('#password-label').textContent='设置密码（至少 12 个字符）';$('#login-form input[name=password]').minLength=12;$('#login-form input[name=password]').autocomplete='new-password';$('#confirm-label').hidden=false;$('#login-form input[name=confirm]').required=true;$('#login-submit').textContent='激活并进入管理台';}
else api('/api/auth/me').then(enter).catch(()=>showAuth());
setInterval(async()=>{if(state.csrf&&document.visibilityState==='visible'){try{
  const previous=state.status?.active_session;
  updateStatus(await api('/api/status'));
  const latest=state.status.active_session;
  if(['overview','sessions'].includes(state.view)&&!$('#modal').open&&
     (previous?.id!==latest.id||previous?.title!==latest.title)){
    state.sessionPage=1;await load();return;
  }
  if(state.view==='overview')$('#page-actions').innerHTML=actions();}catch{}}},30000);
