"""Read native page resources and reconstruct a separate cloud copy, never alter the source."""
import datetime
import hashlib
import json
import mimetypes
from pathlib import Path
import re
import uuid
import zipfile
from urllib.parse import unquote,urlsplit,quote
from urllib.request import build_opener,Request
import zy_upload
from .provider import NoRedirect

MAX_OBJECT=256*1024*1024


def account_id(credentials):
    return hashlib.sha256(json.dumps([credentials["apiBase"].rstrip("/"),credentials["userName"]],ensure_ascii=False).encode()).hexdigest()


def live(n):
    return not any(n.get(k) for k in ("wasDeleted","isDeleted","isRecycleBin"))


def tree(channel,root):
    result=[]
    todo=[root]
    seen=set()
    while todo:
        n=todo.pop()
        key=str(n["fileId"])
        if key in seen or n.get("shared"):raise ValueError("助手目录中存在重复引用或共享笔记")
        seen.add(key)
        result.append({k:n.get(k) for k in ("fileId","fileName","fileUrl","parentId","type","version","updateTime","createTime")})
        if str(n["type"])=="0":
            todo.extend(sorted((x for x in channel.children(key) if live(x)),key=lambda x:x["fileId"],reverse=True))
        elif str(n["type"])!="12":raise ValueError("发现尚不支持的笔记类型 "+str(n["type"]))
    return result


def index(rows):
    return {r["id"]:(r["md5"].lower(),r["pageName"],int(r["pageIndex"]),str(r["resourceType"]),r["ossImageUrl"])
            for r in rows if live(r)}


def read_blob(url, expected):
    parsed=urlsplit(url)
    if (parsed.scheme not in ("http","https") or not parsed.hostname or not parsed.hostname.endswith(".aliyuncs.com")
            or parsed.port not in (None,443,80) or parsed.username or parsed.password):
        raise ValueError("资源地址不在中育 OSS 范围")
    request=Request(parsed._replace(scheme="https",netloc=parsed.hostname).geturl(),headers={"User-Agent":"ZhongYuNoteAI/2.6"})
    with build_opener(NoRedirect()).open(request,timeout=45) as response:
        blob=response.read(MAX_OBJECT+1)
    if len(blob)>MAX_OBJECT or hashlib.md5(blob).hexdigest()!=expected.lower():raise ValueError("资源过大或云端 MD5 不匹配")
    return blob


def relative(value):
    if not isinstance(value,str) or not value or len(value)>2048 or any(c in value for c in ("\\","?","#","\x00")) or any(p in ("",".","..") for p in value.split("/")):
        raise ValueError("笔记资源内部路径无效")
    return value


def capture(channel,root,owner,target,report=None):
    nodes=tree(channel,root)
    stored=set()
    with zipfile.ZipFile(target,"w",zipfile.ZIP_DEFLATED,allowZip64=True) as z:
        notes=[n for n in nodes if str(n["type"])!="0"]
        for number,n in enumerate(notes,1):
            if report:report(f"读取第 {number}/{len(notes)} 篇笔记的资源清单…")
            fid=n["fileId"]
            rows=index(channel.cli.get_resources(fid))
            n["resources"]=[]
            for i,(local,(md5,page,num,typ,url)) in enumerate(sorted(rows.items()),1):
                if report:report(f"正在备份第 {number}/{len(notes)} 篇笔记，读取资源 {i}/{len(rows)}。")
                marker="/note/"+fid+"/"
                if marker not in page or not local.startswith(page+"/"):raise ValueError("笔记资源清单不完整")
                pagekey=relative(page.split(marker,1)[1])
                srcpath=unquote(urlsplit(url).path)
                base=unquote(urlsplit(n["fileUrl"]).path).rstrip("/")+"/"
                if not srcpath.startswith(base):raise ValueError("发现未纳入笔记目录的资源")
                remote=relative(srcpath[len(base):])
                content=read_blob(url,md5)
                sha=hashlib.sha256(content).hexdigest()
                if sha not in stored:
                    z.writestr("blobs/"+sha,content)
                    stored.add(sha)
                n["resources"].append(dict(remote=remote,local=relative(local[len(page)+1:]),page=pagekey,
                    index=num,type=int(typ),md5=md5,sha=sha))
            if not rows and n["fileUrl"]:raise ValueError("笔记已有资源目录但未读到编辑清单")
            if rows!=index(channel.cli.get_resources(fid)):raise ValueError("备份过程中笔记已修改，请重新备份")
        if [{k:v for k,v in n.items() if k!="resources"} for n in nodes]!=tree(channel,root):
            raise ValueError("备份过程中云目录发生变化，请重试")
        manifest=dict(format="zhongyu-native-v1",owner=owner,pack=uuid.uuid4().hex,
                      created=datetime.datetime.now(datetime.timezone.utc).isoformat(),nodes=nodes)
        z.writestr("native.json",json.dumps(manifest,ensure_ascii=False))
    return len(nodes)


def validate(z,owner):
    if z.getinfo("native.json").file_size>32*1024*1024:raise ValueError("笔记清单过大")
    m=json.loads(z.read("native.json"))
    if m["format"]!="zhongyu-native-v1" or m["owner"]!=owner or not re.fullmatch("[a-f0-9]{32}",m["pack"]):
        raise ValueError("原生笔记包格式或账号不匹配")
    nodes=m["nodes"]
    if not nodes or str(nodes[0]["type"])!="0":raise ValueError("缺少根文件夹")
    folders=set()
    ids=set()
    checked=set()
    for pos,n in enumerate(nodes):
        folder=str(n["type"])=="0"
        if n["fileId"] in ids or pos and n["parentId"] not in folders or not isinstance(n["fileName"],str):
            raise ValueError("目录树无效")
        ids.add(n["fileId"])
        if folder:folders.add(n["fileId"])
        elif str(n["type"])!="12":raise ValueError("未知笔记类型")
        seen_remote={}
        for r in n.get("resources",[]):
            for k in ("remote","local","page"):relative(r[k])
            if r["remote"] in seen_remote and seen_remote[r["remote"]]!=r["sha"]:raise ValueError("资源引用冲突")
            seen_remote[r["remote"]]=r["sha"]
            if not re.fullmatch("[a-f0-9]{64}",r["sha"]) or not re.fullmatch("[a-f0-9]{32}",r["md5"]):raise ValueError("无效资源摘要")
            pair=(r["sha"],r["md5"])
            if pair not in checked:
                info=z.getinfo("blobs/"+r["sha"])
                if info.file_size>MAX_OBJECT:raise ValueError("资源过大")
                blob=z.read(info)
                if hashlib.sha256(blob).hexdigest()!=pair[0] or hashlib.md5(blob).hexdigest()!=pair[1]:raise ValueError("编辑资源校验失败")
                checked.add(pair)
    return m


def restore(channel,source,owner,parent="0",original_ids=None,report=None):
    cli=channel.cli
    user=zy_upload.get_user_id(cli)
    if not user:raise ValueError("无法确认当前登录账号")
    with zipfile.ZipFile(source) as z:
        m=validate(z,owner)
        namespace=uuid.UUID(m["pack"])
        make_id=lambda key:uuid.uuid5(namespace,key).hex
        dest=make_id("recovery-root")
        title="助手备份恢复 "+m["created"][:19].replace("T"," ").replace(":","-")+" "+m["pack"][:5]
        records={r["fileId"]:r for r in cli.get_all_notes()}
        def folder(fid,name,pid):
            payload=dict(fileId=fid,fileName=name,parentId=pid,type="0",fileUrl="")
            if fid not in records:zy_upload._write_index(cli,payload)
            zy_upload._check_index(channel.children(pid),payload)
        original = original_ids is not None
        if original:
            # Removed IDs can remain reserved on the server. The caller persists
            # this map before writes so a retry resolves to the same cloud nodes.
            nodes=[dict(n,fileId=original_ids[n["fileId"]],
                        parentId=original_ids.get(n["parentId"],n["parentId"])) for n in m["nodes"]]
            m=dict(m,nodes=nodes)
            root=nodes[0]
            dest=root["parentId"]
            title=root["fileName"]
            if str(dest)!="0" and (dest not in records or not live(records[dest]) or str(records[dest]["type"])!="0"):
                raise ValueError("原上级文件夹已移动到回收站或不存在")
            if any(live(row) and row["fileName"]==title and row["fileId"]!=root["fileId"] for row in channel.children(dest)):
                raise ValueError("原位置已有其他同名文件夹或笔记，请先处理冲突")
            existing=records.get(root["fileId"])
            if existing and existing["fileName"]=="新建文件夹" and title!="新建文件夹":
                expected=dict(fileId=root["fileId"],fileName="新建文件夹",fileUrl=root["fileUrl"] or "",parentId=dest,type="0")
                zy_upload._check_index(channel.children(dest),expected)
                zy_upload._write_index(cli,dict(expected,fileName=title))
        else:
            folder(dest,title,parent)
        date=datetime.datetime.fromisoformat(m["created"]).strftime("%Y%m%d")
        restored=0
        for pos,n in enumerate(m["nodes"]):
            if report:report(f"正在恢复目录和笔记，第 {pos+1}/{len(m['nodes'])} 项。")
            fid=n["fileId"] if original else make_id("note:"+n["fileId"])
            pid=n["parentId"] if original else (dest if not pos else make_id("note:"+n["parentId"]))
            if str(n["type"])=="0":
                folder(fid,n["fileName"],pid)
                continue
            rows=n["resources"]
            prefix="note_v2/res/%s/%s/%s/"%(user,date,fid)
            existing=records.get(fid)
            if existing:
                expected=dict(fileId=fid,fileName=n["fileName"],parentId=pid,type="12",fileUrl=existing["fileUrl"])
                zy_upload._check_index([existing],expected)
            else:
                sts,_=zy_upload.generate_sts_token(cli,user,"note_v2",nonce=fid)
                endpoint=sts.get("endpoint") or "https://%s.%s.aliyuncs.com"%(sts["bucket"],sts.get("region") or "oss-cn-hangzhou")
                base=endpoint.replace("https://","http://",1).rstrip("/")+"/"+prefix
                listing=[]
                for i,r in enumerate(rows,1):
                    if report:report(f"正在恢复第 {pos+1}/{len(m['nodes'])} 项，上传资源 {i}/{len(rows)}。")
                    remote=quote(r["remote"],safe="/-._~")
                    zy_upload.oss_put(sts,prefix+remote,z.read("blobs/"+r["sha"]),content_type=mimetypes.guess_type(remote)[0] or "application/octet-stream")
                    page="/storage/emulated/0/Android/data/com.friday.cloudsnote/userNote/%s/note/%s/%s"%(user,fid,r["page"])
                    stamp=datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    listing.append(dict(id=page+"/"+r["local"],fileId=fid,pageName=page,pageIndex=r["index"],
                        md5=r["md5"].upper(),resourceType=r["type"],ossImageUrl=base+remote,
                        createTimeStamp=stamp,updateTimeStamp=stamp,toBeUploaded=False,wasDeleted=False))
                if listing:zy_upload.save_resource_list(cli,listing)
                expected=dict(fileId=fid,fileName=n["fileName"],fileUrl=base if rows else "",parentId=pid,type="12")
                zy_upload._write_index(cli,expected)
            if rows and any(r["type"]==2 for r in rows) and not (original and existing and int(existing.get("version") or 0)>0):zy_upload._publish_note(cli,expected)
            else:zy_upload._check_index(channel.children(pid),expected)
            actual=index(cli.get_resources(fid))
            def key(local,md5,page,num,typ):
                return (page.split("/note/"+fid+"/",1)[1],local[len(page)+1:],num,int(typ),md5)
            got={key(local,md5,page,num,typ) for local,(md5,page,num,typ,url) in actual.items()}
            want={(r["page"],r["local"],r["index"],r["type"],r["md5"]) for r in rows}
            if got!=want:raise ValueError("恢复副本的资源清单不同，请核查；原件保留")
            for i,(md5,page,num,typ,url) in enumerate(actual.values(),1):
                if report:report(f"正在校验第 {pos+1}/{len(m['nodes'])} 项，回读资源 {i}/{len(actual)}。")
                read_blob(url,md5)
            restored+=1
        return dict(folder=title,folders=len(m["nodes"])-restored+int(not original),notes=restored)
