"""Server-rendered student workspace, including browsers without fetch or Web Crypto."""
import html
import logging
import secrets
from http import HTTPStatus
from urllib.parse import parse_qs, urlencode

from . import edition, student_client as cloud, student_device as device, student_sessions as sessions
from .admin import AdminApp, HTTPError, digest
from .catalog import PROVIDERS
from .settings import config_revision, load_config, student_link, update_config


def esc(value):
    return html.escape(str(value),quote=True)


def hidden(name,value):
    return '<input type="hidden" name="%s" value="%s">'%(esc(name),esc(value))


def field(label,name,value="",kind="text",extra=""):
    return '<label>%s<input type="%s" name="%s" value="%s" %s></label>'%(esc(label),kind,name,esc(value),extra)


def form(action,csrf,content,button):
    return ('<form method="post" action="'+("/" if action=="login" else "/me/"+action)+'">'+hidden("csrf",csrf)+content+
            '<button type="submit">'+esc(button)+'</button></form>')


def page(title,body):
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta http-equiv="X-UA-Compatible" content="IE=edge">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><title>'+esc(title)+' · 中育助手</title>'
            '<link rel="stylesheet" href="/workspace.css"><script defer src="/workspace.js"></script></head>'
            '<body><header><strong>中育学习助手</strong></header><main><h1>'+
            esc(title)+'</h1>'+body+'</main></body></html>')


def signin(app,env,headers):
    challenge=secrets.token_hex(32)
    headers.append(sessions.cookie(app,"challenge",challenge,1800))
    fields=(field("中育账号","username",extra='required maxlength="256" autocomplete="username"')+
            field("中育密码","password",kind="password",extra='required maxlength="256" autocomplete="current-password"')+
            field("学校 API 地址","school",cloud.SXZ,extra='required')+
            field("设备名称","device",device.device_name(app),extra='maxlength="64"')+
            '<p>锡中使用 HTTP 验证中育账号和密码，点击登录即同意本次向学校提交。</p>'
            '<label class="check"><input type="checkbox" name="import_legacy" value="1">云端尚无模型时，将本机此账号已有的模型和密钥加密同步到学生中心</label>')
    return page("中育账号登录",form("login",challenge,fields,"登录我的助手"))


def model_form(folder,ctx,csrf,query):
    conf=load_config(folder)
    link=student_link(folder)
    current=link["model"]["provider"] if link else ctx.get("provider") or conf["provider"]
    kind=query.get("provider",current)
    if kind not in PROVIDERS:
        raise ValueError("请选择有效的模型厂商。")
    options=''.join('<option value="%s"%s>%s</option>'%(k,' selected' if k==kind else '',esc(v[0])) for k,v in PROVIDERS.items())
    choose=('<form method="get" action="/"><label>模型厂商<select name="provider">'+options+
            '</select></label><button type="submit">选择厂商</button></form>')
    preset=PROVIDERS[kind]
    base,model=(conf["deepseek_base_url"],conf["model"]) if kind==conf["provider"] else preset[1:3]
    fields=(hidden("provider",kind)+hidden("revision",link["revision"] if link and not ctx.get("problem") else ctx["revision"])+
            field("模型 API 地址","base",base,extra='required')+field("模型 ID","model",model,extra='required maxlength="256"')+
            field("API Key","key",kind="password",extra='maxlength="1024" autocomplete="off"')+
            '<p>同一厂商和地址可留空沿用已保存的密钥。更新后将加密同步到此账号的其他设备。</p>')
    if kind == "minimax":
        from .catalog import MINIMAX_HINT
        fields += "<p>"+esc(MINIMAX_HINT)+"</p>"
    return '<h2>模型设置</h2>'+choose+form("model",csrf,fields,"保存到我的账号并运行")


def dashboard(app,folder,ctx,csrf,query):
    conf=load_config(folder)
    link=student_link(folder)
    status=esc(ctx["problem"]) if ctx.get("problem") else ('当前模型：'+esc(conf["model"]) if link else '可以先查看会话，再填写模型和 API Key。')
    body='<p>'+status+'</p><nav><a href="/me/sessions">我的会话</a> · <a href="/me/history">问答历史</a> · <a href="/me/console#files">备份与导出</a></nav>'
    if not ctx.get("provider") and not link and device.matches(folder,ctx["school"],ctx["name"]):
        body+='<p>已找到本机旧版配置和历史。</p>'+form("migrate",csrf,"","将本机此账号的模型和密钥加密同步到学生中心")
    from . import account_usage
    usage=account_usage.cached(folder)
    if usage:
        body+='<p>账号今日已用 %d / %d 次，全部设备共享，北京时间零点重置。</p>'%(usage["used"],usage["limit"])
    if conf["notebook_mode"]:
        body+='<p>在助手目录直接新建笔记，写好第一页后同步。回答会追加到笔记末尾，追问请新增一页。换话题时另建笔记。</p>'
    body+=model_form(folder,ctx,csrf,query)
    settings=hidden("revision",config_revision(conf))+field("检查间隔（秒）","poll",conf["poll_interval_seconds"],"number",'min="15" max="3600" required')
    if edition.developer(folder):
        if usage:
            settings+='<p>账号每日上限由<a href="https://zyai.spacy.top/">学生中心</a>统一管理。</p>'
        else:
            settings+=field("每日使用上限","limit",conf["daily_use_limit"],"number",'min="1" max="10000" required')
        settings+='<label>回答风格与系统提示词<textarea name="prompt" rows="5" maxlength="12000">'+esc(conf["system_prompt"])+'</textarea></label>'
    else:
        settings+='<p>每日使用上限：'+esc(conf["daily_use_limit"])+' 次</p>'
    for name,label in (("reply_images","允许回复插图"),("auto_images","允许自动搜图"),("page_vision","识别笔记页面（按笔记对话需要视觉模型）"),("web_search","键入问题自动联网搜索（支持的模型可能另计费）")):
        settings+='<label class="check"><input type="checkbox" name="'+name+'" value="1"'+(' checked' if conf[name] else '')+'>'+label+'</label>'
    settings+='<p>管理员可查看模型、密钥配置状态、最近一次调用状态和预设提示词。</p>'
    settings+='<label class="check"><input type="checkbox" name="share_custom_prompt" value="1"'+(' checked' if conf['share_custom_prompt'] else '')+'>将自定义提示词同步到我的中育账号（新账号默认开启，其他登录设备和管理员可查看全文）</label>'
    body+='<h2>本机助手设置</h2>'+form("settings",csrf,settings,"保存助手设置")
    if link:
        action="pause" if conf["worker_enabled"] else "resume"
        body+=form("control",csrf,hidden("action",action),"暂停本人的助手" if action=="pause" else "恢复本人的助手")
    body+='<p><a href="https://zyid.spacy.top/">查看跨设备同步状态</a></p>'
    return page(ctx["name"]+' 的助手',body+form("logout",csrf,"","退出 / 切换账号"))


def pager(path,query,num,total,size):
    links=[]
    for n,label in ((num-1,"上一页"),(num+1,"下一页")):
        if n>=1 and (n-1)*size<total:
            links.append('<a href="%s?%s">%s</a>'%(path,esc(urlencode(dict(query,page=n))),label))
    return ' · '.join(links)


def records(target,path,query,csrf):
    back='<nav><a href="/">我的助手</a> · <a href="/me/sessions">我的会话</a></nav>'
    if path=="/me/sessions":
        num=target.integer(query.get("page"))
        with target.store() as store:
            rows=store.sessions(num)
            total=store.db.execute("SELECT count(*) FROM sessions").fetchone()[0]
        parts=[]
        for row in rows:
            sid=row["id"]
            link='<a href="/me/history?session=%d">%s</a>（%d 轮）'%(sid,esc(row["title"]),row["turns"])
            manage='<a href="/me/session?id=%d">管理</a>'%sid
            parts.append('<li>'+link+' · '+manage+'</li>')
        return page("我的会话",back+('<ul>'+''.join(parts)+'</ul>' if parts else '<p>本机还没有此账号的会话。</p>')+pager(path,query,num,total,10))
    if path=="/me/session":
        sid=target.integer(query.get("id"),0)
        with target.store() as store:
            title=store.session(sid)["title"]
        common=hidden("id",sid)
        body=form("session",csrf,common+hidden("action","rename")+field("会话名称","title",title,extra='maxlength="80" required'),"保存名称")
        body+=form("session",csrf,common+hidden("action","clear"),"清空此会话的模型记忆")
        body+=form("session",csrf,common+hidden("action","delete")+'<label class="check"><input type="checkbox" name="confirm" value="1" required>确认删除本机会话记录并停用对应会话。平板保留原笔记。</label>',"删除会话")
        return page(title,back+body)
    if path=="/me/exchange":
        with target.store() as store:
            row=store.get_exchange(target.integer(query.get("id"),0))
            return page("问答详情",back+'<h2>提问</h2><pre>'+esc(row["question"])+'</pre><h2>回复</h2><pre>'+esc(row["answer"] or "")+'</pre>')
    result=target.history_list(query)
    if query.get("session"):
        with target.store() as store:
            store.session(target.integer(query["session"]))
    body='<form method="get" action="/me/history">'+(hidden("session",query["session"]) if query.get("session") else "")
    body+=field("搜索历史","q",query.get("q",""),extra='maxlength="200"')+'<button>搜索</button></form>'
    body+='<ul>'+''.join('<li><a href="/me/exchange?id=%d">%s</a></li>'%(r["id"],esc(r["question"])) for r in result["items"])+'</ul>'
    return page("问答历史",back+body+'<p>共 %d 轮</p>'%result["total"]+pager(path,query,result["page"],result["total"],20))


def parse_form(env):
    if env.get("CONTENT_TYPE","").split(";")[0]!="application/x-www-form-urlencoded":
        raise HTTPError(415,"请使用登录页面上的表单。")
    size=int(env.get("CONTENT_LENGTH") or 0)
    if not 0<size<=65536:
        raise HTTPError(400,"表单大小无效。")
    return {k:v[-1] for k,v in parse_qs(env["wsgi.input"].read(size).decode(),keep_blank_values=True,max_num_fields=32).items()}


class AccountConsole(AdminApp):
    """Reuse history and transfer handlers after the host verifies the student's workspace."""
    def authenticate(self,env):
        return env["zhongyu.student_session"]

    def mutate(self,path,body,session):
        if path not in ("/api/sessions","/api/exports","/api/backups","/api/imports","/api/archives",
                        "/api/archive-upload","/api/control"):
            raise HTTPError(403,"请在本人助手首页修改设置。")
        return super().mutate(path,body,session)


def console_api(app,env,start,path,session):
    if not session:
        start("401 Unauthorized",[("Content-Type","application/json"),("Cache-Control","no-store")])
        return [b'{"error":"Sign in at /"}']
    folder,ctx,csrf=session
    with app.student_lock:
        if not hasattr(app,"student_consoles"):
            app.student_consoles={}
        if folder not in app.student_consoles:
            app.student_consoles[folder]=AccountConsole(folder,app.origin)
        target=app.student_consoles[folder]
    method=env["REQUEST_METHOD"]
    sub=path[len("/me"):]
    if method=="GET" and (sub in ("/api/auth/me","/api/status","/api/sessions","/api/history","/api/files") or
                           sub.startswith(("/api/history/","/api/preview/","/api/files/"))):
        pass
    elif method=="POST" and sub in ("/api/sessions","/api/exports","/api/backups","/api/imports","/api/archives",
                                      "/api/archive-upload","/api/control"):
        pass
    else:
        raise HTTPError(403,"此操作不属于个人工作区。")
    child=dict(env,PATH_INFO=sub)
    child["zhongyu.student_session"]={"csrf":csrf,"token":digest(sessions.read_cookie(app,env,"session"))}
    return target(child,start)


def serve(app,env,start):
    headers=[("Cache-Control","no-store"),("Referrer-Policy","same-origin"),("X-Frame-Options","DENY"),
             ("X-Content-Type-Options","nosniff"),("Content-Security-Policy","default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")]
    if app.secure:
        headers.append(("Strict-Transport-Security","max-age=31536000"))
    status=200
    body=""
    redirect="/"
    path=env.get("PATH_INFO","/")
    try:
        if env.get("HTTP_HOST","").lower()!=app.host:
            raise HTTPError(421,"访问地址不正确。")
        method=env["REQUEST_METHOD"]
        query={k:v[-1] for k,v in parse_qs(env.get("QUERY_STRING",""),max_num_fields=20).items()}
        try:
            session=None if method=="POST" and path=="/" else sessions.current(app,env)
        except HTTPError:
            if path!="/" or method!="GET":
                raise
            headers.append(sessions.logout(app,env))
            session=None
        if path.startswith("/me/api/"):
            return console_api(app,env,start,path,session)
        if method=="GET":
            if not session:
                if path=="/":
                    body=signin(app,env,headers)
                else:
                    headers.append(("Location","/"))
                    status=303
            else:
                folder,ctx,csrf=session
                if path=="/":
                    body=dashboard(app,folder,ctx,csrf,query)
                elif path=="/me/console":
                    body=(app.static/"index.html").read_text("utf8").replace('<div id="auth"','<div hidden id="auth"')
                elif path in ("/me/sessions","/me/history","/me/session","/me/exchange"):
                    body=records(AdminApp(folder,app.origin),path,query,csrf)
                else:
                    raise HTTPError(404,"页面不存在。")
        elif method=="POST":
            if env.get("HTTP_ORIGIN") and env["HTTP_ORIGIN"]!=app.origin:
                raise HTTPError(403,"请求来源无效。")
            data=parse_form(env)
            expected=sessions.read_cookie(app,env,"challenge") if path=="/" else session[2] if session else ""
            if not expected or not secrets.compare_digest(expected,data.get("csrf","")):
                raise HTTPError(403,"登录已变化或表单已过期，请重新打开我的助手。")
            if path=="/":
                data.update(allow_http=True,import_legacy=data.get("import_legacy")=="1")
                _,extra=device.connect(app,env,data)
                headers.extend(extra)
            elif path=="/me/logout":
                headers.append(sessions.logout(app,env))
            else:
                folder,ctx,csrf=session
                if path=="/me/model":
                    headers.extend(device.save_student_model(app,env,folder,ctx,data))
                elif path=="/me/migrate":
                    _,extra=device.connect(app,env,dict(username=ctx["name"],school=ctx["school"],password=ctx["password"],
                        device=ctx["label"],allow_http=ctx["allow_http"],import_legacy=True))
                    headers.extend(extra)
                elif path=="/me/settings":
                    changes=dict(poll_interval_seconds=int(data["poll"]),share_custom_prompt=data.get("share_custom_prompt")=="1")
                    changes.update({k:data.get(k)=="1" for k in ("reply_images","auto_images","page_vision","web_search")})
                    if "limit" in data:changes["daily_use_limit"]=int(data["limit"])
                    if "prompt" in data:changes["system_prompt"]=data["prompt"]
                    update_config(folder,changes,data["revision"])
                elif path=="/me/session":
                    if data.get("action") not in ("rename","clear","delete"):
                        raise ValueError("无效的会话操作。")
                    AdminApp(folder,app.origin).mutate("/api/sessions",dict(data,confirm=data.get("confirm")=="1"),{})
                    redirect="/me/sessions"
                elif path=="/me/control" and data.get("action") in ("pause","resume"):
                    AdminApp(folder,app.origin).mutate("/api/control",{"action":data["action"]},{})
                else:
                    raise HTTPError(404,"操作不存在。")
            headers.append(("Location",redirect))
            status=303
        else:
            raise HTTPError(405,"请求方法无效。")
    except BlockingIOError:
        status=409
        body=page("账号正在同步",'<p>后台正在处理此账号，请稍后重试。无需删除已保存的账号。</p><a href="/">返回我的助手</a>')
    except (ValueError,HTTPError,KeyError) as exc:
        status=exc.status if isinstance(exc,HTTPError) else 400
        message=exc.message if isinstance(exc,HTTPError) else str(exc) if isinstance(exc,ValueError) else "表单缺少必要字段。"
        body=page("操作未完成",'<p>'+esc(message)+'</p><a href="/">返回我的助手</a> ')
    except Exception as exc:
        logging.error("student_view_failed %s",type(exc).__name__)
        status=500
        body=page("操作未完成",'<a href="/">返回我的助手重试</a>')
    raw=body.encode("utf8")
    start("%d %s"%(status,HTTPStatus(status).phrase),headers+[("Content-Type","text/html; charset=utf-8"),("Content-Length",str(len(raw)))])
    return [raw]
