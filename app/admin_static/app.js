'use strict';
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const state = {view:'overview', csrf:'', page:1, sessionPage:1, q:'', session:'', config:null, status:null, seq:0};
let activation = new URLSearchParams(location.hash.slice(1)).get('activate');
if (activation) history.replaceState(null, '', location.pathname);
const views = {
  overview:['总览','OVERVIEW','学习助手，一目了然。','查看运行情况，继续上一次思考。'],
  history:['历史记录','HISTORY','让每一次思考，都有回响。','搜索和回看完整问答，历史不会因清空记忆而消失。'],
  sessions:['会话管理','CONVERSATIONS','给不同的思考，留出空间。','按主题组织对话，每个会话拥有独立的上下文。'],
  settings:['助手设置','PREFERENCES','按你的节奏，调整助手。','配置将在下一轮处理时生效，正在进行的任务会先完成。'],
  files:['备份与导出','YOUR DATA','你的记录，随时带走。','下载完整对话或数据库备份，保留自己的学习积累。']
};
function toast(message, bad=false) { const el=$('#toast'); el.textContent=message; el.classList.toggle('bad',bad);el.hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>el.hidden=true,5000); }
async function api(path, body) {
  const options={credentials:'same-origin', headers:{}};
  if (body !== undefined) { options.method='POST';options.headers={'Content-Type':'application/json','X-CSRF-Token':state.csrf};options.body=JSON.stringify(body); }
  const response=await fetch(path,options);
  const result=await response.json();
  if (!response.ok) { if(response.status===401 && !path.includes('/auth/'))showAuth();const error=new Error(result.error||'请求失败，请重试。');error.status=response.status;throw error; }
  return result;
}
function date(value) { if(!value)return '尚无记录'; const d=new Date(typeof value==='number'?value*1000:value);return Number.isNaN(d.getTime())?String(value):new Intl.DateTimeFormat('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(d); }
function bytes(n) { return n>1048576?(n/1048576).toFixed(1)+' MB':(n/1024).toFixed(1)+' KB'; }
function empty(title,sub) {return `<div class="empty"><b>${esc(title)}</b>${esc(sub||'')}</div>`;}
function phaseLabel(s) {
  const last=Date.parse(s.last_finished||s.last_started||'');
  if(!Number.isFinite(last)||Date.now()-last>Math.max(s.poll_seconds*2+180,300)*1000)return ['未收到近期心跳','warn'];
  if(!s.enabled)return ['已暂停处理','warn'];
  return ({processing:['正在处理',''],idle:['运行正常',''],error:['需要检查','bad'],paused:['等待恢复','warn']})[s.phase]||['等待检查','warn'];
}
function updateStatus(s) { state.status=s;const [label,kind]=phaseLabel(s);$('#global-status').textContent=label;$('#global-status').className='pill '+kind; }
function actions() {
  if(state.view==='overview')return `<button data-action="poll">↻ 立即检查</button><button class="primary" data-action="toggle-worker">${state.status?.enabled===false?'恢复处理':'暂停处理'}</button>`;
  if(state.view==='sessions')return '<button class="primary" data-action="new-session">＋ 新建会话</button>';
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
    ['历史问答',s.history_count,'长期保存，随时回看','▤'],['今日使用',s.daily_uses,`每日最多 ${s.daily_use_limit} 条，含指令`,'▱'],['今日请求',requests,`每日上限 ${s.request_limit} 次`,'↗'],['待完成任务',(s.jobs.pending||0)+(s.jobs.ready||0),'包含待生成与待回传','◷']
  ].map(([t,n,h,i])=>`<div class="card"><div class="stat-head"><span>${t}</span><span class="stat-icon">${i}</span></div><div class="stat-value">${n}</div><div class="stat-foot">${esc(h)}</div></div>`).join('')}</div>
  <div class="grid-main"><section class="card"><div class="card-header"><h2>使用趋势</h2><small>最近 14 天</small></div>${chart(s.daily_requests)}<div class="chart-label"><i></i>模型生成与搜索请求尝试次数，非费用金额</div></section><section class="card"><div class="card-header"><h2>助手状态</h2><span class="pill ${phaseLabel(s)[1]}">${phaseLabel(s)[0]}</span></div>${[['当前模型',s.model],['检查间隔',s.poll_seconds+' 秒'],['最近云端扫描',date(s.last_poll)],['当前会话',s.active_session.title]].map(([k,v])=>`<div class="info-row"><span>${esc(k)}</span><span>${esc(v)}</span></div>`).join('')}${s.last_error?`<p class="error">最近错误：${esc(s.last_error)}</p>`:''}</section></div>
  <section class="card records"><div class="card-header record"><h2>最近的思考</h2><a href="#history">全部记录 →</a></div>${recent.items.slice(0,3).map(record).join('')||empty('还没有问答记录','在云笔记「AI助手」文件夹中创建第一条提问。')}</section><div class="note">历史长期保留；模型只读取当前会话中有限长度的上下文。云机器暂停期间，助手无法处理新笔记。</div>`;
}
async function historyView() {
  const params=new URLSearchParams({q:state.q,page:state.page});if(state.session)params.set('session',state.session);
  const data=await api('/api/history?'+params);
  return `<div class="toolbar"><form id="history-search" class="search-form"><input name="q" aria-label="搜索历史" placeholder="搜索问题、回答中的关键词…" value="${esc(state.q)}"><button class="primary">搜索记录</button></form>${state.session?`<button data-action="clear-filter">会话 #${esc(state.session)} ×</button>`:''}<span class="muted">共 ${data.total} 轮问答</span></div><section class="card records">${data.items.map(record).join('')||empty('没有找到匹配的记录','换个关键词试试，或查看全部历史。')}</section>${pager(data.page,20,data.total,'history')}`;
}
function pager(page,size,total,kind){return `<div class="pagination"><span>第 ${page} 页 · 共 ${Math.max(1,Math.ceil(total/size))} 页</span><div class="actions"><button data-action="page" data-kind="${kind}" data-page="${page-1}" ${page<=1?'disabled':''}>← 上一页</button><button data-action="page" data-kind="${kind}" data-page="${page+1}" ${page*size>=total?'disabled':''}>下一页 →</button></div></div>`;}
async function sessionsView() {
  const data=await api('/api/sessions?page='+state.sessionPage);
  return `<div class="session-grid">${data.items.map(s=>`<section class="card session-card ${s.id===data.active_id?'current':''}"><div class="session-top"><span>会话 #${s.id}</span>${s.id===data.active_id?'<span class="pill">当前使用</span>':'<span>▱</span>'}</div><h2>${esc(s.title)}</h2><p class="hint">${s.turns} 轮问答 · 创建于 ${date(s.created)}</p><div class="actions"><button class="subtle" data-action="session-history" data-id="${s.id}">查看记录</button>${s.id!==data.active_id?`<button data-action="switch" data-id="${s.id}">切换到此会话</button>`:''}<button data-action="rename" data-id="${s.id}" data-title="${esc(s.title)}">重命名</button><button data-action="export" data-id="${s.id}">导出</button><button class="text-button" data-action="clear-context" data-id="${s.id}">清空模型记忆</button></div></section>`).join('')}</div>${pager(data.page,10,data.total,'sessions')}`;
}
const numericFields={poll_interval_seconds:['检查间隔（秒）',15,3600],max_jobs_per_poll:['每轮最多处理任务',1,20],max_attempts:['失败最多尝试次数',1,10],max_ai_requests_per_day:['每日模型请求上限',1,10000],daily_use_limit:['每日使用上限（条，含指令）',1,10000],max_tokens:['单次输出上限（token）',200,8192],request_timeout_seconds:['请求超时（秒）',10,300],history_turns:['带入模型的最近问答轮数',0,20],history_chars:['上下文字符上限',1000,30000],max_images:['每题最多图片数',1,3]};
function field(key, value) {if(numericFields[key]){const [name,min,max]=numericFields[key];return `<label>${name}<input type="number" name="${key}" min="${min}" max="${max}" required value="${value}"></label>`;}return '';}
async function settingsView() {
  const v=await api('/api/config');state.config=v;const c=v.config,cr=v.credentials;
  return `<form id="settings-form"><section class="card settings-section"><h2>模型与回答</h2><p>每日使用上限可在下方设置，含问题和指令，达到后静默跳过新消息。按设置时区在零点恢复额度。可在下方设置回答要求。</p><div class="form-grid"><label>模型名称<input name="model" required maxlength="100" value="${esc(c.model)}"></label><label>思考强度<select name="thinking">${[['off','关闭'],['low','低'],['high','标准'],['max','最高']].map(([k,n])=>`<option value="${k}" ${c.thinking===k?'selected':''}>${n}</option>`).join('')}</select></label>${field('max_tokens',c.max_tokens)}${field('max_images',c.max_images)}<label class="toggle full"><input name="web_search" type="checkbox" ${c.web_search?'checked':''}>启用 /搜索 指令</label><label class="full">回答风格与系统提示词（保存后对下一条问题生效）<textarea name="system_prompt" maxlength="12000" rows="4">${esc(c.system_prompt)}</textarea></label></div></section><section class="card settings-section"><h2>记忆与处理节奏</h2><p>上下文上限只影响发给模型的内容，不删除历史记录。</p><div class="form-grid">${['history_turns','history_chars','poll_interval_seconds','daily_use_limit','max_ai_requests_per_day'].map(k=>field(k,c[k])).join('')}</div><details class="details"><summary>高级配置：任务、笔记文件夹与渲染</summary><div class="form-grid">${['max_jobs_per_poll','max_attempts','request_timeout_seconds'].map(k=>field(k,c[k])).join('')}<label>时区<input name="timezone" required value="${esc(c.timezone)}"></label>${[['control_subdir','提问文件夹名称'],['control_dir','提问文件夹 ID'],['work_dir','父文件夹 ID'],['font_regular','正文字体路径（留空自动选择）'],['font_bold','粗体字体路径'],['font_symbols','符号字体路径']].map(([k,n])=>`<label>${n}<input name="${k}" value="${esc(c[k])}"></label>`).join('')}<label class="toggle"><input type="checkbox" name="create_folder" ${c.create_folder?'checked':''}>找不到文件夹时自动创建</label><label class="toggle"><input type="checkbox" name="ignore_existing_on_first_run" ${c.ignore_existing_on_first_run?'checked':''}>新文件夹首次扫描跳过已有笔记</label></div><p class="section-help">已绑定文件夹后，改名称不会改绑定；换文件夹时需要填写正确 ID，或清空 ID 后按名称查找。首次扫描选项不改变已登记任务。</p></details><div class="form-actions"><button class="primary" type="submit">保存助手设置</button></div></section></form>
  <form id="credentials-form" class="card settings-section"><h2>账号与密钥</h2><p>已保存的密码和密钥不会回显。留空表示保持原值。</p><div class="form-grid"><label>中育账号<input name="userName" readonly value="${esc(cr.userName)}"></label><label>中育 API 地址<input name="apiBase" readonly value="${esc(cr.apiBase)}"></label><label>更新中育密码<input name="password" type="password" autocomplete="new-password" placeholder="${cr.password_set?'已设置，留空不修改':'未设置'}"></label><label>更新 DeepSeek 密钥<input name="deepseek_key" type="password" autocomplete="new-password" placeholder="${cr.deepseek_key_set?'已设置，留空不修改':'未设置'}"></label><label class="full">模型 API 根地址<input type="url" name="deepseek_base_url" required value="${esc(c.deepseek_base_url)}"><small>更换地址需同时输入新密钥；地址不要追加 /v1。更新前可先暂停处理，等待当前任务完成。</small></label></div><div class="form-actions"><button type="submit">保存账号配置</button></div></form><section class="card settings-section"><h2>后台访问</h2><p>管理员密码独立于中育账号和模型密钥。</p><button data-action="password">修改管理员密码</button></section>`;
}
async function filesView(){const data=await api('/api/files');return `<div class="stack"><section class="card"><div class="card-header"><h2>会话导出</h2><small>Markdown · JSON</small></div>${data.exports.length?`<div class="table-scroll"><table class="file-table"><thead><tr><th>会话文件</th><th>导出时间</th><th>大小</th><th>下载</th></tr></thead><tbody>${data.exports.map(f=>`<tr><td>${esc(f.name.slice(0,48))}${f.name.length>48?'…':''}</td><td>${date(f.modified)}</td><td>${bytes(f.bytes)}</td><td><a href="/api/files/exports/${encodeURIComponent(f.name)}/conversation.md" download>Markdown ↗</a><a href="/api/files/exports/${encodeURIComponent(f.name)}/conversation.json" download>JSON ↗</a></td></tr>`).join('')}</tbody></table></div>`:empty('还没有导出文件','在「会话管理」中选择会话，点击导出。')}<p class="section-help">导出包含完整问答。图片保留原链接，尚未归档原图。</p></section><section class="card"><div class="card-header"><h2>数据库备份</h2><small>7 份日备份 · 4 份周备份</small></div>${data.backups.length?`<div class="table-scroll"><table class="file-table"><thead><tr><th>备份文件</th><th>生成时间</th><th>大小</th><th>下载</th></tr></thead><tbody>${data.backups.map(f=>`<tr><td>${esc(f.name)}</td><td>${date(f.modified)}</td><td>${bytes(f.bytes)}</td><td><a href="/api/files/backups/${encodeURIComponent(f.name)}" download>下载备份 ↗</a></td></tr>`).join('')}</tbody></table></div>`:empty('暂时没有备份','点击「立即备份」创建完整数据库快照。')}<p class="section-help">自动备份在服务运行时执行，手动备份不会自动删除。备份不包含外部账号配置文件。下载到其他设备，可避免备份与服务器一起丢失。</p></section></div>`;}
const renderers={overview,history:historyView,sessions:sessionsView,settings:settingsView,files:filesView};
async function load(view=state.view) {
  if(!views[view])view='overview';state.view=view;const seq=++state.seq;
  const [name,kicker,title,subtitle]=views[view];$('#breadcrumb').textContent=name;$('#page-kicker').textContent=kicker;$('#page-title').textContent=title;$('#page-subtitle').textContent=subtitle;
  document.querySelectorAll('[data-view]').forEach(el=>el.classList.toggle('active',el.dataset.view===view));$('#page-actions').innerHTML=actions();$('#content').innerHTML='<div class="loading">正在读取…</div>';
  try{const html=await renderers[view]();if(seq!==state.seq)return;$('#content').innerHTML=html;$('#page-actions').innerHTML=actions();}catch(e){if(seq===state.seq)$('#content').innerHTML=empty('暂时无法读取',e.message);toast(e.message,true);}
}
function showAuth(){state.csrf='';$('#app').hidden=true;$('#auth').hidden=false;$('#modal').close();if(!activation){$('#confirm-label').hidden=true;$('#login-form input[name=confirm]').required=false;$('#login-title').textContent='登录管理后台';$('#login-description').textContent='使用管理员密码，进入你的学习工作台。';$('#password-label').textContent='管理员密码';$('#login-submit').textContent='进入管理台 →';}}
async function enter(session){state.csrf=session.csrf;$('#auth').hidden=true;$('#app').hidden=false;const s=await api('/api/status');updateStatus(s);await load(views[location.hash.slice(1)]?location.hash.slice(1):'overview');}
function openModal(title,html){$('#modal-title').textContent=title;$('#modal-body').innerHTML=html;$('#modal').showModal();}
async function detail(id){const r=await api('/api/history/'+id);const sources=Array.isArray(r.metadata.sources)?r.metadata.sources:[];openModal('问答记录 #'+r.id,`<div class="record-meta">会话 #${r.session_id} · ${esc(r.day)} · ${esc(r.model||'旧版导入')}</div><div class="qa-block"><span>你的提问</span><pre>${esc(r.question)}</pre></div><div class="qa-block answer"><span>AI 回答</span><pre>${esc(r.answer||'尚未生成')}</pre></div>${sources.length?`<div class="sources">搜索来源：${sources.map(s=>{let u;try{u=new URL(s.url);}catch{return esc(s.title);}return ['http:','https:'].includes(u.protocol)?`<div><a href="${esc(u.href)}" target="_blank" rel="noopener noreferrer">${esc(s.title||s.url)} ↗</a></div>`:esc(s.title);}).join('')}</div>`:''}<p class="hint">${r.images.length?'此题包含 '+r.images.length+' 张图片，历史仅记录原链接。':''} ${r.metadata.usage?.total_tokens?'模型用量：'+Number(r.metadata.usage.total_tokens)+' token':''}</p><div class="form-actions"><button data-action="copy-answer" data-id="${r.id}">复制回答</button><button class="primary" data-action="export" data-id="${r.session_id}">导出此会话</button></div>`);}
function editDialog(action,id,title=''){
  const clear=action==='clear-context',password=action==='password';
  openModal(clear?'清空此会话的模型记忆':password?'修改管理员密码':action==='rename'?'重命名会话':'新建学习会话',`<form id="dialog-form" class="dialog-form" data-action="${action}" data-id="${id||''}">${clear?'<p>后续回答将从新的上下文起点开始。已经保存的问题和回答仍可查询、导出。</p>':password?'<label>当前密码<input name="current_password" type="password" required autocomplete="current-password"></label><label>新密码（至少 12 个字符）<input name="password" type="password" minlength="12" maxlength="256" required autocomplete="new-password"></label><label>确认新密码<input name="confirm" type="password" required autocomplete="new-password"></label>':`<label>会话名称<input name="title" maxlength="80" required value="${esc(title)}" placeholder="例如：数学错题、英语写作"></label><p class="hint">${action==='rename'?'修改名称不会影响历史。':'新建后将切换到此会话，后续云笔记提问会进入这里。'}</p>`}<div class="form-actions"><button type="button" data-action="close-modal">取消</button><button class="primary" type="submit">${clear?'确认清空记忆':'保存'}</button></div></form>`);
}
document.addEventListener('click',async e=>{
  const nav=e.target.closest('[data-view]');if(nav){location.hash=nav.dataset.view;return;}
  const button=e.target.closest('button[data-action]');if(!button)return;const {action,id,kind,page,title}=button.dataset;
  button.disabled=true;
  try{
    if(action==='detail')await detail(id);
    else if(['new-session','rename','clear-context','password'].includes(action))editDialog(action,id,title);
    else if(action==='close-modal')$('#modal').close();
    else if(action==='switch'){await api('/api/sessions',{action:'switch',id:Number(id)});toast('已切换会话。');await load();}
    else if(action==='session-history'){state.session=id;state.q='';state.page=1;location.hash='history';if(state.view==='history')await load();}
    else if(action==='clear-filter'){state.session='';state.page=1;await load();}
    else if(action==='export'){await api('/api/exports',{session_id:Number(id)});$('#modal').close();toast('导出完成，可直接下载。');if(state.view==='files')await load();else location.hash='files';}
    else if(action==='backup'){await api('/api/backups',{});toast('备份完成，已校验数据库完整性。');await load();}
    else if(action==='toggle-worker'){await api('/api/control',{action:state.status.enabled?'pause':'resume'});toast(state.status.enabled?'已请求暂停，当前任务会先完成。':'已恢复处理。');await load();}
    else if(action==='poll'){await api('/api/control',{action:'poll'});toast('已通知后台检查新任务；暂停状态下不会处理任务。');}
    else if(action==='page'){if(kind==='history')state.page=Number(page);else state.sessionPage=Number(page);await load();}
    else if(action==='copy-answer'){const r=await api('/api/history/'+id);await navigator.clipboard.writeText(r.answer||'');toast('回答已复制。');}
  }catch(error){toast(error.message,true);}finally{button.disabled=false;}
});
document.addEventListener('submit',async e=>{
  const form=e.target;if(form.id==='login-form')return;e.preventDefault();const submit=form.querySelector('[type="submit"]')||form.querySelector('button');if(submit)submit.disabled=true;
  try{
    const fields=Object.fromEntries(new FormData(form));
    if(form.id==='history-search'){state.q=fields.q;state.page=1;await load();}
    else if(form.id==='settings-form'){
      const changes={};for(const el of form.elements){if(!el.name)continue;changes[el.name]=el.type==='checkbox'?el.checked:el.type==='number'?Number(el.value):el.value;}
      state.config=await api('/api/config',{changes,revision:state.config.revision});toast('助手设置已保存。');await load();
    }else if(form.id==='credentials-form'){state.config=await api('/api/credentials',{...fields,revision:state.config.revision});form.reset();toast('账号配置已保存。');await load();}
    else if(form.id==='dialog-form'){
      const action=form.dataset.action,id=Number(form.dataset.id);
      if(action==='password'){if(fields.password!==fields.confirm)throw new Error('两次输入的新密码不一致。');const session=await api('/api/auth/password',fields);state.csrf=session.csrf;}
      else await api('/api/sessions',{action:action==='new-session'?'new':action==='clear-context'?'clear':action,id,title:fields.title});
      $('#modal').close();toast('操作已完成。');await load();
    }
  }catch(error){toast(error.message,true);}finally{if(submit)submit.disabled=false;}
});
$('#login-form').addEventListener('submit',async e=>{
  e.preventDefault();const form=e.target;const fields=Object.fromEntries(new FormData(form));const button=$('#login-submit');button.disabled=true;$('#auth-error').textContent='';
  try{if(activation&&fields.password!==fields.confirm)throw new Error('两次输入的密码不一致。');const session=await api(activation?'/api/auth/activate':'/api/auth/login',{password:fields.password,token:activation});activation=null;form.reset();await enter(session);}catch(error){$('#auth-error').textContent=error.message;}finally{button.disabled=false;}
});
$('#modal-close').onclick=()=>$('#modal').close();
$('#refresh').onclick=()=>load();
$('#logout').onclick=async()=>{try{await api('/api/auth/logout',{});showAuth();}catch(e){toast(e.message,true);}};
window.addEventListener('hashchange',()=>{if(state.csrf)load(location.hash.slice(1));});
if(activation){$('#login-title').textContent='设置你的管理员密码';$('#login-description').textContent='激活链接仅使用一次。设置密码后，就可以管理自己的 AI 助手。';$('#password-label').textContent='设置密码（至少 12 个字符）';$('#login-form input[name=password]').minLength=12;$('#login-form input[name=password]').autocomplete='new-password';$('#confirm-label').hidden=false;$('#login-form input[name=confirm]').required=true;$('#login-submit').textContent='激活并进入管理台';}
else api('/api/auth/me').then(enter).catch(()=>showAuth());
setInterval(async()=>{if(state.csrf&&document.visibilityState==='visible'){try{updateStatus(await api('/api/status'));if(state.view==='overview')$('#page-actions').innerHTML=actions();}catch{}}},30000);
