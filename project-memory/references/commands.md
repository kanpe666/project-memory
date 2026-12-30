# 命令速查

Windows PowerShell，Python 3.12+ 标准库。$m 指向本技能 scripts/memory.py，$p 为确定的项目根。每次显式传 --root，检查退出码与 JSON。终端使用 UTF-8，勿把敏感正文写入临时文件或命令行参数。脚本无网络。示例仅供语法参考。

```powershell
$m="$HOME\.codex\skills\project-memory\scripts\memory.py"
$p=(Get-Location).Path
$OutputEncoding=[Text.UTF8Encoding]::new($false)
python -X utf8 $m probe --root $p
python -X utf8 $m init --mode research --root $p
python -X utf8 $m list --kind task --root $p
python -X utf8 $m search 时间步长 --root $p
python -X utf8 $m get T001 --root $p
```

list/search 返回库模式、异常、总数及行 [编号,父编号,标题,状态,版本,复核标志]，按更新时间降序。search 为本地文字子串，分词换关键词查。--start 从 0 开始，--limit 默认 12 条，get 默认 3000 字符。正文未读完看 length。敏感内容仅本项目按需加 --private。编号只用大写 ASCII 字母开头的字母数字、短横线和下划线，勿含秘密。

## 写入

apply 接受 stdin UTF-8 JSON 数组。PowerShell 示例
```powershell
$rows=@(@{id='T001';expect='-';title='时间离散';kind='task';source='用户当前指令';body='仅分析。下一步核对时间位置。';status='进行中';level='B';class=1})
ConvertTo-Json -InputObject $rows -Depth 8 -Compress | python -X utf8 $m apply --root $p
```
新增 expect 为 -。更新先 get 完整记录，expect 必须是读取时的 hash，保留用户修改。只传改变字段，body 为合并后的完整正文。标题、正文、来源必填。kind 固定为 task、note、checkpoint、milestone、idea 或公共库 knowledge。parent 为父任务编号，根为空字符串。deps 为同库直接依赖编号数组，按上游到下游顺序提交。只在确已核验新版依据后重传 deps，省略保持原依赖哈希。上游变更触发递归 review。class 0 公开、1 内部、2 敏感、3 核心；衍生内容继承最高等级。敏感记录用不透露含义的编号。勿把敏感信息写入普通记录。--authorized 仅在已有具体授权时使用，它是执行标记，不代替确认。写后检查 written、review、index_warning。版本冲突应重读比较，禁止盲重试。
