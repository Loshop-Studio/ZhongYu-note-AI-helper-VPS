"""Synthetic data only. Local browser acceptance server; never used in production."""
import datetime as dt
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from vps.state import Store
from vps.settings import DEFAULTS, atomic_json
from vps.admin import AdminApp
from waitress import serve

data = Path(sys.argv[1]).resolve()
data.mkdir(parents=True, exist_ok=True)
if (data / 'worker.sqlite3').exists():
    raise SystemExit('Use a fresh preview directory')
atomic_json(data / 'ai_config.json', DEFAULTS)
atomic_json(data / 'zy_credentials.json', {'apiBase':'https://school.example.invalid','userName':'preview-student','password':'offline-preview-only'})
(data / 'deepseek_key.txt').write_text('offline-preview-key-never-used')
s = Store(data / 'worker.sqlite3')
with s.db:
    s.db.execute('UPDATE sessions SET title=? WHERE id=1', ('数学错题',))
examples = [('为什么二次函数的对称轴是 x = −b / 2a？','把二次函数配方为 y = a(x + b/2a)² + c − b²/4a。平方项关于 x = −b/2a 对称，因此这条直线就是对称轴。'),
            ('帮我梳理一下牛顿第二定律的适用条件','牛顿第二定律描述物体的合外力与加速度之间的关系：F = ma。\n\n分析题目时，先确定研究对象，再画受力图，并选择惯性参考系。'),
            ('这篇英语作文如何把开头写得更自然？','可以从一个具体的小场景开始，再引出主题。简短而具体的观察，通常比宽泛的判断更能吸引读者。')]
for i in range(24):
    if i in (8,16):
        s.session_action('new', '物理学习' if i == 8 else '英语写作')
    q,a = examples[i%3]
    note={'fileId':str(i),'fileName':q,'updateTime':str(i)}
    s.discover('preview',[note],False)
    job=s.pending('preview',1)[0]
    s.begin_exchange(job, dt.date.today().isoformat(), 'deepseek-flash')
    s.ready(job,[[a]],dt.date.today().isoformat(),a)
    s.sent(job['id'],1)
s.session_action('switch',1)
now=dt.datetime.now(dt.timezone.utc).isoformat()
for key,value in {'worker_phase':'idle','cycle_finished':now,'last_poll':now}.items():s.set_meta(key,value)
with s.db:
    for i,n in enumerate([3,9,5,12,8,16,6,11,19,8,12,7,10,6]):
        day=(dt.date.today()-dt.timedelta(days=13-i)).isoformat()
        s.db.execute('INSERT OR REPLACE INTO budget VALUES (?,?)',(day,n))
s.daily_backup(data,dt.date.today().isoformat())
s.export_session(1,data)
s.close()
app=AdminApp(data,'http://127.0.0.1:18080')
(data / 'setup-link.txt').write_text(app.setup_link())
print('Preview: http://127.0.0.1:18080',flush=True)
serve(app,host='0.0.0.0',port=18080,threads=4)
