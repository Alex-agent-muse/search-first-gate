#!/usr/bin/env python3
"""无 pytest 也可直接跑: python3 tests/test_search_first_gate.py"""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "search_first_gate.py")
PASS = FAIL = 0


def run(env, *argv):
    r = subprocess.run([sys.executable, SCRIPT, *argv],
                       capture_output=True, text=True, env=env)
    return r.returncode, r.stdout + r.stderr


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"ok {name}")
    else:
        FAIL += 1
        print(f"FAIL {name} {extra}")


def main():
    with tempfile.TemporaryDirectory() as td:
        env = dict(os.environ, SEARCH_FIRST_GATE_DIR=os.path.join(td, "log"))

        code, out = run(env, "ask", "绿色双联画谁画的", "--label", "art")
        check("ask 登记", code == 0 and "session=" in out, out)
        sid = out.split("session=")[1].split()[0]

        code, out = run(env, "check", sid)
        check("无搜索记录 check FAIL 拒绝放行", code == 1 and "拒绝放行" in out, out)

        code, out = run(env, "log", sid, "--query", "Cezanne et nous 赵无极",
                        "--source", "https://news.artnet.com/example",
                        "--excerpt", "Zao Wou-Ki luminous green 2005 Homage")
        check("log 记录搜索", code == 0, out)

        code, out = run(env, "log", sid, "--query", "Cezanne et nous 赵无极",
                        "--source", "https://news.artnet.com/example",
                        "--excerpt", "Zao Wou-Ki luminous green 2005 Homage")
        check("重复记录不重复计数", code == 0 and "duplicate" in out, out)

        code, out = run(env, "check", sid)
        check("有记录 check PASS", code == 0 and "PASS" in out, out)

        code, out = run(env, "log", sid, "--query", "q2", "--source", "s2",
                        "--excerpt", "足够长的摘录内容啊")
        data = json.load(open(os.path.join(td, "log", sid + ".json")))
        check("PASS 后新增记录状态回 open", data["status"] == "open", str(data))

        code, out = run(env, "log", sid, "--query", "", "--source", "s",
                        "--excerpt", "足够长的摘录内容啊")
        check("空 query 拒绝", code == 1, out)
        code, out = run(env, "log", sid, "--query", "q", "--source", "s",
                        "--excerpt", "ok")
        check("摘录太短拒绝", code == 1, out)

        code, out = run(env, "check", "../etc/passwd")
        check("路径穿越 session id 拒绝 exit3", code == 3, out)
        code, out = run(env, "check", "no-such-session")
        check("不存在 session exit3", code == 3, out)

        # 篡改: 手工把 searches 清空后 check 仍 FAIL
        data["searches"] = []
        json.dump(data, open(os.path.join(td, "log", sid + ".json"), "w"))
        code, out = run(env, "check", sid)
        check("篡改清空记录 check FAIL", code == 1, out)

        # 清单模式
        lst = os.path.join(td, "q.json")
        json.dump([{"question": "a", "searches": [
                        {"query": "q", "source": "s", "excerpt": "足够长的摘录内容啊"}]},
                   {"question": "b", "searches": []}], open(lst, "w"))
        code, out = run(env, "check-file", lst)
        check("清单有一条无搜索 FAIL", code == 1 and "FAIL [1]" in out, out)
        json.dump([], open(lst, "w"))
        code, out = run(env, "check-file", lst)
        check("空清单 FAIL", code == 1, out)

        code, out = run(env, "audit")
        check("audit 列出存档含 FAIL 计数", code == 0 and "FAIL" in out
              and "共" in out, out)

    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
