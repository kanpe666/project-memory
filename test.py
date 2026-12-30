import sys,json,subprocess,tempfile,os,time,hashlib,concurrent.futures
from pathlib import Path
cwd=Path(__file__).resolve().parent
m=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else cwd/"project-memory/scripts/memory.py"
base=Path(tempfile.mkdtemp(dir=cwd,prefix="验证-"))
root=base/".project-memory"
def run(*cmd,rows=None,fail=False,path=base):
    r=subprocess.run([sys.executable,"-X","utf8",m,*cmd,"--root",path],input=json.dumps(rows,ensure_ascii=False).encode(),capture_output=True)
    if fail:
        assert r.returncode and b"Traceback" not in r.stderr,(cmd,r)
        return r.stderr.decode()
    assert r.returncode==0,(cmd,r.stderr.decode())
    return json.loads(r.stdout)

def row(k,**kw):
    return dict(id=k,expect="-",title=k,body="模拟研究 "+k+r" $\nabla \times E$",source="测试",**kw)
def put(rows,*opt,**kw):
    return run("apply",*opt,rows=rows,**kw)
def get(k,*opt):
    return run("get",k,*opt)
def change(k,**kw):
    return {"id":k,"expect":get(k)["hash"],**kw}
assert not run("probe")["initialized"] and not root.exists()
run("init","--mode","research")
put([row("T001",kind="task"),row("D",deps=["T001"]),row("E",deps=["D"])])
assert run("init")["mode"]=="research" and "nabla" in get("T001")["body"]
assert run("search","模拟研究")["total"]==3
second=base/"第二项目";second.mkdir()
run("init",path=second)
assert run("list",path=second)["total"]==0
print("PASS initialization, isolation, UTF8, LaTeX, fresh-process retrieval")
def race(i):
    return subprocess.run([sys.executable,"-X","utf8",m,"apply","--root",base],input=json.dumps([{**patch,"body":str(i)}]).encode(),capture_output=True)
patch=change("T001")
with concurrent.futures.ThreadPoolExecutor(2) as pool:
    results=list(pool.map(race,[1,2]))
assert sorted(r.returncode for r in results)==[0,1] and any("版本冲突" in r.stderr.decode() for r in results)
assert set(run("stats")["review"])=={"D","E"}
print("PASS competing writers, transitive review")
user=root/"tasks/T001.md"
patch=change("T001",body="new")
user.write_bytes(user.read_bytes()+b"manual")
assert "冲突" in put([patch],fail=True)
assert get("T001")["body"].endswith("manual")
put([row("P",kind="task"),change("T001",parent="P")],fail=True)
assert not (root/"tasks/P.md").exists()
put([row("P",kind="task"),change("T001",parent="P")],"--authorized")
put([change("P",parent="T001")],"--authorized",fail=True)
assert get("T001")["parent"]=="P"
print("PASS external edit, batch authorization, branch move, cycle rejection")
before=user.read_bytes()
put([change("T001",body="edit")])
v=run("history","T001")[0]["version"]
run("restore","T001","--version",v,"--authorized","--expect",get("T001")["hash"])
assert get("T001")["body"].endswith("manual")
before=user.read_bytes()
sha=lambda b:hashlib.sha256(b).hexdigest()
backup="history/T001/test_"+sha(before)+".md"
(root/backup).write_bytes(before)
(root/".pending").write_text(json.dumps([["tasks/T001.md",sha(before),sha(b"interrupt"),backup]]))
user.write_bytes(b"interrupt")
assert get("T001")["body"].endswith("manual") and user.read_bytes()==before
print("PASS restore, simulated interruption recovery")
put([row("CP-T001",kind="checkpoint",parent="T001")])
for i in range(5):
    put([change("CP-T001",body=str(i))])
assert len(run("history","CP-T001"))==3 and get("CP-T001")["body"]=="4"
print("PASS rolling checkpoint")
put([{**row("INN-001",kind="idea"),"body":"PRIVATEDEMO","title":"PRIVATEDEMO"}])
assert not run("search","PRIVATEDEMO")["total"] and run("search","PRIVATEDEMO","--private")["total"]==1
assert b"PRIVATEDEMO" not in (root/".cache/index.db").read_bytes()
assert "PRIVATEDEMO" not in Path(run("report")).read_text(encoding="utf8")
put([{**row("CRED"),"body":"API_KEY=EXAMPLE"}],fail=True)
put([row("BAD",deps=["INN-001"])],fail=True)
print("PASS sensitive search, report, cache, credential example and confidentiality inheritance")
run("init","--library","--authorized")
public={**row("K",kind="knowledge"),"class":0}
put([public],"--library",fail=True)
put([public],"--library","--authorized")
assert run("list","--library")["total"]==1
print("PASS public library authorization")
db=root/".cache/index.db"
expected=run("list")
db.write_bytes(b"damage")
assert run("list")==expected
run("rebuild")
assert run("list")==expected
print("PASS SQLite corruption and rebuild")
batch=[row("B"+str(i)) for i in range(500)]
put(batch)
t=time.monotonic()
r=run("search","B499")
assert r["total"]==1
print("PASS 500 additional records, search seconds",round(time.monotonic()-t,3))
