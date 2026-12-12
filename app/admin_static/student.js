'use strict';
const form=document.querySelector('#signin'), f=form.elements, custom=document.querySelector('#custom');
const notice=document.querySelector('#notice'), submit=form.querySelector('button');
let catalog={}, device='';
function defaults(){const item=catalog[f.provider.value];if(item){f.base.value=item[1];f.model.value=item[2];f.key.value='';}}
async function request(path,options){
  const response=await fetch('/api/student/'+path,Object.assign({cache:'no-store',credentials:'same-origin'},options));
  const data=await response.json();if(!response.ok)throw Error(data.error||'请求失败，请重试。');return data;
}
request('options').then(data=>{
  catalog=data.providers;device=data.device;f.device.value=device;
  for(const id of Object.keys(catalog))f.provider.add(new Option(catalog[id][0],id));
  defaults();submit.disabled=false;
  if(data.multi)document.querySelector('#intro').textContent='用中育账号载入个人模型。不同学生的助手可以在这台一体机同时运行。';
}).catch(error=>notice.textContent=error.message);
f.provider.onchange=defaults;
form.onsubmit=async event=>{
  event.preventDefault();notice.textContent='';const school=f.school.value.trim();
  const allowHttp=school.toLowerCase().startsWith('http:');
  if(allowHttp&&!confirm('按学校地址登录？锡中登录时，学生中心到学校之间通过明文 HTTP 提交本次中育账号和密码。'))return;
  const body={school,username:f.username.value.trim(),password:f.password.value,device:f.device.value.trim(),allow_http:allowHttp};
  if(custom.open)body.settings={provider:f.provider.value,base:f.base.value.trim(),model:f.model.value.trim(),key:f.key.value.trim()};
  submit.disabled=true;notice.textContent='正在验证账号并同步配置…';
  try{
    const data=await request('connect',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    document.querySelector('#summary').textContent=data.username+' · '+data.device+' · '+data.model+'。助手已收到启动请求，可在学生中心查看运行状态。';
    form.reset();f.device.value=device;defaults();custom.open=false;form.hidden=true;
    document.querySelector('#done').hidden=false;notice.textContent='';
  }catch(error){notice.textContent=error.message;}finally{submit.disabled=false;}
};
document.querySelector('#switch').onclick=()=>{form.hidden=false;document.querySelector('#done').hidden=true;f.username.focus();};
