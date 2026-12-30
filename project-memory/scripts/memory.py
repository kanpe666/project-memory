"""Local Markdown project memory. Python 3.12+, no network or external packages."""
import argparse, datetime, hashlib, html, json, os, re, sqlite3, sys, tempfile, uuid
from contextlib import closing, contextmanager
from pathlib import Path

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)

def sha(b):
    return hashlib.sha256(b).hexdigest()

def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="microseconds")

def tokens(s):
    return (len(s)+len(s.encode("utf8"))+2)//3

def safe(rel):
    p = root / rel
    require(not Path(rel).is_absolute() and ".." not in Path(rel).parts, "非本库路径")
    for n in (p,*p.parents):
        if n == root.parent:
            break
        require(not n.is_symlink() and not n.is_junction(), "拒绝链接或联接目录")
    require(p.resolve().is_relative_to(root), "路径越界")
    return p

def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp,path)
        require(sha(path.read_bytes()) == sha(data), "写入校验失败")
    finally:
        tmp.unlink(missing_ok=True)

@contextmanager
def lock():
    with safe(".lock").open("a+b") as f:
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(),msvcrt.LK_LOCK,1)
        else:
            import fcntl
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield

def ident(key):
    require(isinstance(key,str) and re.fullmatch("[A-Z][A-Z0-9_-]{0,63}",key)
            and not re.fullmatch("CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]",key),"编号须为大写 ASCII 安全标识")
    return key

folders={"task":"tasks","note":"shared","idea":"confidential/innovations",
         "checkpoint":"checkpoints","milestone":"milestones","knowledge":"knowledge"}
def location(d):
    return folders[d["kind"]]+"/"+ident(d["id"])+".md"

def encode(d):
    meta={k:v for k,v in d.items() if k not in ("body","hash")}
    return ("<!--pm "+dump(meta)+" -->\n"+d["body"].strip()+"\n").encode()

def decode(b):
    h,body=b.decode("utf-8-sig").split("\n",1)
    require(h.startswith("<!--pm ") and h.rstrip().endswith(" -->"),"缺少元数据")
    d=json.loads(h.rstrip()[7:-4])
    d.update(body=body.strip(),hash=sha(b))
    return d

def scan():
    records,errors={},[]
    for folder in folders.values():
        for p in safe(folder).glob("*.md"):
            rel=p.relative_to(root).as_posix()
            try:
                d=decode(safe(rel).read_bytes())
                require(location(d)==rel and d["id"] not in records,"编号重复或错位")
                require(isinstance(d["deps"],dict) and d["v"]>=1 and d["class"] in range(4)
                        and all(isinstance(d[k],str) for k in ("title","parent","status","source","level","time")), "元数据异常")
                records[d["id"]]=d
            except Exception as e:
                errors.append(rel+" "+type(e).__name__)
    return records,errors

def check(records):
    stale={}
    for k,d in records.items():
        for key,h in d["deps"].items():
            if key not in records or records[key]["hash"]!=h:
                stale.setdefault(k,[]).append(key)
        seen={k}
        p=d["parent"]
        while p:
            require(p in records and p not in seen,"分支缺失或循环 "+k)
            seen.add(p)
            p=records[p]["parent"]
    while True:
        more={k:list(set(d["deps"]) & stale.keys()) for k,d in records.items()
              if k not in stale and stale.keys() & d["deps"].keys()}
        if not more:
            return stale
        stale.update(more)

def digest(p):
    return sha(p.read_bytes()) if p.exists() else "-"

# Pending transactions contain paths and hashes only. Never overwrite an unknown edit.
def recover():
    journal=safe(".pending")
    if not journal.exists():
        return
    items=json.loads(journal.read_bytes())
    for rel,old,new,backup in items:
        p=safe(rel)
        require(re.fullmatch(r"(tasks|shared|knowledge|checkpoints|milestones|confidential/innovations)/[A-Z][A-Z0-9_-]*\.md",rel),"损坏的日志")
        require(digest(p) in (old,new),"检测到外部修改，停止恢复 "+rel)
        if old!="-":
            require(backup.startswith("history/") and digest(safe(backup))==old,"备份不完整")
    for rel,old,new,backup in items:
        if old=="-":
            safe(rel).unlink(missing_ok=True)
        elif digest(safe(rel))!=old:
            atomic(safe(rel),safe(backup).read_bytes())
    journal.unlink()

def versions(key):
    return sorted(safe("history/"+ident(key)).glob("*.md"), reverse=True)

def commit(changes):
    items=[]
    tx=now().replace(":","")+uuid.uuid4().hex[:8]
    for rel,(old,data) in changes.items():
        p=safe(rel)
        require(digest(p)==old,"写入前版本已变 "+rel)
        backup="history/"+p.stem+"/"+tx+"_"+old+".md"
        if old!="-":
            b=p.read_bytes()
            require(sha(b)==old,"备份期间文件已变")
            atomic(safe(backup),b)
        items.append((rel,old,sha(data),backup))
    atomic(safe(".pending"),dump(items).encode())
    try:
        for rel,old,_,_ in items:
            require(digest(safe(rel))==old,"写入冲突 "+rel)
            atomic(safe(rel),changes[rel][1])
        safe(".pending").unlink()
    except BaseException:
        recover()
        raise
    for rel in changes:
        if rel.startswith("checkpoints/"):
            for p in versions(Path(rel).stem)[3:]:
                if re.fullmatch(r"\d{4}-\d\d-\d\dT\d{6}\.\d{6}\+0000[a-f0-9]{8}_[a-f0-9]{64}\.md",p.name) and digest(safe(p.relative_to(root)))==p.stem.split("_")[-1]:
                    p.unlink()

def index(records):
    db=safe(".cache/index.db")
    db.parent.mkdir(exist_ok=True)
    sig=sha(dump({k:d["hash"] for k,d in records.items()}).encode())
    try:
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro&immutable=1",uri=True)) as c:
            if args.action!="rebuild" and c.execute("pragma quick_check").fetchone()==("ok",) and c.execute("select s from signature").fetchone()==(sig,):
                return db
    except sqlite3.Error:
        pass
    tmp=db.with_name(uuid.uuid4().hex+".db")
    with closing(sqlite3.connect(tmp)) as c:
        c.execute("create table signature(s)")
        c.execute("insert into signature values(?)",(sig,))
        c.execute("create table docs(id primary key, text, parent, deps, version, size, time)")
        c.executemany("insert into docs values(?,?,?,?,?,?,?)",[
            (k,(k+" "+d["title"]+" "+d["body"]).casefold() if d["class"]<2 else k,
             d["parent"],dump(d["deps"]),d["v"],tokens(d["body"]),d["time"]) for k,d in records.items()])
        c.commit()
    os.replace(tmp,db)
    return db

secret=re.compile(r"(?i)-----BEGIN [^\n]*PRIVATE KEY|(?:password|密码|token|api[_ -]?key|cookie|secret|authorization|口令|密钥)\s*[:=：]\s*\S|sk-[\w-]{15,}|bearer\s+\S{8,}|gh[pousr]_\w{15,}")
def update(records,rows):
    changes={}
    require(isinstance(rows,list) and rows,"需要非空数组")
    for row in rows:
        r=dict(row)
        k=ident(r.pop("id"))
        old=records.get(k,{})
        expect=r.pop("expect")
        require(expect==old.get("hash","-"),"版本冲突 "+k)
        require(not set(r)-set("title kind body deps parent source status class level".split()),"未知属性")
        d={**{"parent":"","kind":"note","level":"B","class":1,"status":"进行中","deps":{}},**old,**r,"id":k}
        require(d["kind"] in folders and d["kind"]==old.get("kind",d["kind"]),"类型不可变")
        require(all(isinstance(d.get(x),str) and d[x].strip() for x in ("title","source","body","status")),"缺少标题、来源、正文或状态")
        require(d["level"] in ["S","A","B"] and d["class"] in range(4),"分级错误")
        require(not secret.search(dump(d).replace('"','')) and not secret.search(d["body"]),"拒绝可能的凭证")
        if d["kind"]=="idea":
            require(config["mode"]=="research","仅科研模式启用创新档案")
            d["class"]=3
        if args.library:
            require(d["kind"]=="knowledge" and d["class"]==0 and args.authorized,"公共知识写入须明确授权且为公开内容")
        else:
            require(d["kind"]!="knowledge","公共知识需指定公共库")
        if old and (old["level"]=="S" or old["parent"]!=d["parent"] or old["class"]>d["class"] or
                    d["status"] in ["归档","已归档","已取消","已合并"] or "milestone"==d["kind"]):
            require(args.authorized,"结构或核心内容变更需授权")
        if old:
            require(d["class"]>=old["class"],"请另建脱敏记录，避免暴露旧版")
        if "deps" in r:
            require(isinstance(r["deps"],list),"deps 应为编号数组")
            d["deps"]={key:records[key]["hash"] for key in r["deps"]}
        require(k not in d["deps"],"不能依赖自身")
        if d["parent"]:
            ident(d["parent"])
        if old and encode(d)==encode(old):
            continue
        d.update(v=old.get("v",0)+1,time=now())
        rel=location(d)
        require(rel not in changes,"批次编号重复")
        b=encode(d)
        changes[rel]=(expect,b)
        records[k]=decode(b)
    stale=check(records)
    for d in records.values():
        for key in [d["parent"],*d["deps"]]:
            if key in records:
                require(d["class"]>=records[key]["class"],"关联内容须继承保密等级")
    if changes:
        commit(changes)
    return {"written":list(changes),"review":list(stale)}

def report(records,stale,errors):
    esc=lambda s: html.escape(str(s))
    rows=[]
    def walk(parent,depth):
        for k,d in records.items():
            if d["parent"]!=parent or d["class"]>=2:
                continue
            state="待复核" if k in stale else d["status"]
            rows.append(f'<tr><td style="padding-left:{14+18*depth}px">{esc(k)} · {esc(d["title"])}</td>'
                        f'<td>{esc(state)}</td><td>V{d["v"]}</td><td>{tokens(d["body"]):,}</td>'
                        f'<td>{esc(", ".join(d["deps"]) or "—")}</td></tr>')
            walk(k,depth+1)
    walk("",0)
    path=safe("reports/"+uuid.uuid4().hex+".html")
    content=f"""<!doctype html><html lang="zh"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>项目记忆概览</title><style>body{{background:#f2f5f6;color:#112f41;font:16px/1.6 'Microsoft YaHei',sans-serif;margin:6% auto;width:90%;max-width:1080px}}
header{{border-top:6px solid #087767}}small{{color:#087767}}table{{width:100%;background:white;border-collapse:collapse}}
td,th{{text-align:left;padding:14px;border-bottom:1px solid #d9e4e5}}th{{background:#173847;color:white}}tr:hover{{background:#e7f4f0}}</style>
<header><h1>项目记忆概览</h1><small>{now()[:10]} UTC　·　普通记录 {len(rows)} 条　·　待复核 {len(stale)} 条　·　异常文件 {len(errors)} 个</small></header>
<p>敏感记录已隐藏。版本为当前序号，Token 按正文字符与字节估算。待复核与异常数包含全库。</p>
<table><thead><tr><th>任务与记录</th><th>状态</th><th>版本</th><th>估算 Token</th><th>依赖</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></html>"""
    atomic(path,content.encode())
    return str(path)

def execute():
    action=args.action
    if action=="probe":
        return {"root":str(root),"initialized":safe("INDEX.md").is_file()}
    if action=="init" and not root.exists():
        require(not args.library or args.authorized,"公共库初始化须授权")
        stage=Path(tempfile.mkdtemp(dir=root.parent))
        mode="library" if args.library else args.mode
        atomic(stage/"INDEX.md",encode({"schema":1,"mode":mode,"body":"# 项目记忆\n使用 list 查看动态索引，使用 search 定位任务，使用 get 按需读取。"}))
        atomic(stage/".gitignore",b"*\n")
        os.rename(stage,root)
        return {"created":str(root),"mode":mode}
    require(safe("INDEX.md").is_file(),"未初始化或不完整，请先核对根目录")
    global config
    config=decode(safe("INDEX.md").read_bytes())
    require(config["schema"]==1 and config["mode"] in ["research","general","library"] and
            (config["mode"]=="library")==args.library,"库类型或版本不匹配")
    if action=="init":
        return {"existing":str(root),"mode":config["mode"]}
    with lock():
        recover()
        records,errors=scan()
        stale=check(records)
        if action in ("apply","restore"):
            require(not errors,"异常文件需先核实 "+str(errors))
            if action=="apply":
                rows=json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
            else:
                require(args.authorized and args.version,"回滚须授权并选择备份")
                old=historical(records)
                rows=[{**{k:v for k,v in old.items() if k not in ("hash","v","time","deps")},"expect":args.expect}]
                require(old["deps"]==records[args.key]["deps"],"依赖已变化，请手动复核再用 apply 恢复")
            result=update(records,rows)
            try:
                index(records)
            except (sqlite3.Error,OSError) as e:
                result["index_warning"]=str(e)
            return result
        if action=="get":
            d=historical(records) if args.version else records[args.key]
            if d["class"]>=2:
                require(args.private,"敏感读取需 --private")
            body=d["body"]
            return {**d,"body":body[args.start:args.start+args.limit],"length":len(body),"review":stale.get(args.key,[])}
        if action=="history":
            return [{"version":p.name,"valid":digest(safe("history/"+ident(args.key)+"/"+p.name))==p.stem.split("_")[-1]} for p in versions(args.key)][:args.limit]
        if action=="report":
            return report(records,stale,errors)
        if action=="stats":
            groups={}
            for k,d in records.items():
                groups.setdefault(sha(d["body"].encode()),[]).append(k)
            return {"mode":config["mode"],"count":len(records),"errors":errors,"review":stale,
                    "same_body":[g for g in groups.values() if len(g)>1],
                    "bytes":sum(safe(location(d)).stat().st_size for d in records.values()),
                    "estimated_body_tokens":sum(tokens(d["body"]) for d in records.values()),
                    "largest":sorted([(tokens(d["body"]),k) for k,d in records.items()],reverse=True)[:10]}
        db=index(records)
        if action=="rebuild":
            return {"indexed":len(records),"errors":errors}
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro&immutable=1",uri=True)) as c:
            keys=[r[0] for r in c.execute("select id from docs where instr(text,?)>0 order by time desc",(args.key.casefold(),))]
        if args.private:
            keys.extend(k for k,d in records.items() if d["class"]>=2 and k not in keys and args.key.casefold() in (d["title"]+" "+d["body"]).casefold())
        def summary(d):
            return [d["id"],d["parent"],d["title"][:64],d["status"],d["v"],"待复核" if d["id"] in stale else ""]
        matches=[summary(records[k]) for k in keys if (args.private or records[k]["class"]<2)
                 and (not args.kind or records[k]["kind"]==args.kind)]
        return {"mode":config["mode"],"errors":errors,"total":len(matches),"rows":matches[args.start:args.start+args.limit]}

def historical(records):
    key=ident(args.key)
    p=safe("history/"+key+"/"+Path(args.version).name)
    require(p in versions(key) and digest(p)==p.stem.split("_")[-1],"备份校验失败")
    d=decode(p.read_bytes())
    require(d["id"]==key and (args.private or max(d["class"],records[key]["class"])<2),"校验编号或敏感权限")
    return d

def main():
    global root,args
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices="probe init apply get list search stats history restore report rebuild".split())
    parser.add_argument("key",nargs="?",default="")
    parser.add_argument("--root",type=Path,default=Path.cwd())
    parser.add_argument("--mode",choices=["general","research"],default="general")
    parser.add_argument("--kind",choices=folders)
    parser.add_argument("--start",type=int,default=0)
    parser.add_argument("--limit",type=int)
    for flag in ("private","authorized","library"):
        parser.add_argument("--"+flag,action="store_true")
    parser.add_argument("--version")
    parser.add_argument("--expect")
    args=parser.parse_args()
    if args.limit is None:
        args.limit=3000 if args.action=="get" else 12
    require(args.start>=0 and args.limit>0,"分页无效")
    base=args.root.expanduser().resolve()
    require(base.is_dir(),"项目目录不存在")
    root=base/(".project-knowledge" if args.library else ".project-memory")
    require(not root.is_symlink() and not root.is_junction(),"拒绝链接根目录")
    print(dump(execute()))

if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except Exception as e:
        sys.exit(type(e).__name__+": "+str(e))
