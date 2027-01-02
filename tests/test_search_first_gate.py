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


        # must-fix 2: 同秒同题 ask 两次 id 不同
        _, o1 = run(env, "ask", "same q")
        _, o2 = run(env, "ask", "same q")
        s1 = o1.split("session=")[1].split()[0]
        s2 = o2.split("session=")[1].split()[0]
        check("同秒同题 session id 不冲突", s1 != s2, f"{s1} {s2}")

        # must-fix 1: 并发 log 不丢记录
        procs = [subprocess.Popen(
            [sys.executable, SCRIPT, "log", s1, "--query", f"query number {i}",
             "--source", f"source{i}", "--excerpt", f"excerpt content number {i} here"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
            for i in range(20)]
        codes = [p.wait() for p in procs]
        data = json.load(open(os.path.join(td, "log", s1 + ".json")))
        check("并发 20 log 不丢记录", codes == [0]*20 and len(data["searches"]) == 20,
              f"codes={codes} n={len(data['searches'])}")

        # must-fix 3: 文件内 id 与文件名不一致 exit3, 不覆盖他文件
        p2 = os.path.join(td, "log", s2 + ".json")
        d2 = json.load(open(p2)); d2["id"] = s1
        json.dump(d2, open(p2, "w"))
        before = open(os.path.join(td, "log", s1 + ".json")).read()
        code, out = run(env, "check", s2)
        after = open(os.path.join(td, "log", s1 + ".json")).read()
        check("id 不一致 exit3 且不覆盖他文件", code == 3 and before == after, out)

        # 建议5: 零宽字符/纯标点凑数拒绝
        code, out = run(env, "log", s1, "--query", "q", "--source", "s",
                        "--excerpt", "\u200b"*8)
        check("零宽字符摘录拒绝", code == 1, out)
        code, out = run(env, "log", s1, "--query", "q", "--source", "s",
                        "--excerpt", "........")
        check("纯标点摘录拒绝", code == 1, out)
        code, out = run(env, "log", s1, "--query", "aaaaaaaa", "--source", "none",
                        "--excerpt", "aaaaaaaa")
        check("excerpt=query 拒绝", code == 1, out)

        # 建议6: check-file 重复记录去重计数
        rec = {"query": "qq", "source": "ss", "excerpt": "足够长的摘录内容啊"}
        json.dump([{"question": "a", "searches": [rec, dict(rec)]}], open(lst, "w"))
        code, out = run(env, "check-file", lst)
        check("check-file 重复记录计 1 条", code == 0 and "记录 1 条" in out, out)

        # 建议8: question 非字符串正常 FAIL
        json.dump([{"question": 123, "searches": [rec]}], open(lst, "w"))
        code, out = run(env, "check-file", lst)
        check("question 非字符串 FAIL 非崩溃", code == 1 and "不是字符串" in out, out)

        # must-fix 4: audit 非对象行 BADLINE 后继续
        with open(os.path.join(td, "log", "audit.jsonl"), "a") as f:
            f.write("5\n[]\n\"x\"\n")
        code, out = run(env, "audit")
        check("audit 坏行 BADLINE 不崩", code == 0 and out.count("BADLINE") >= 3
              and "共" in out, out)

        # 渠道规则: 声明小红书但只 log 网页搜索 -> FAIL
        code, out = run(env, "ask", "埃及电话卡", "--channel", "xiaohongshu")
        csid = out.split("session=")[1].split()[0]
        check("ask 声明渠道", code == 0 and "required_channels=xiaohongshu" in out, out)
        run(env, "log", csid, "--query", "埃及电话卡", "--source", "web search",
            "--excerpt", "网页搜索结果摘录内容啊", "--channel", "web")
        code, out = run(env, "check", csid)
        check("只查网页代替小红书 FAIL", code == 1 and "点名渠道未查" in out, out)
        run(env, "log", csid, "--query", "埃及电话卡", "--source", "小红书帖子",
            "--excerpt", "小红书帖子摘录内容啊", "--channel", "小红书")
        code, out = run(env, "check", csid)
        check("log 小红书渠道 PASS", code == 0 and "PASS" in out, out)

        # 问题文本点名平台自动识别
        code, out = run(env, "ask", "小红书看看埃及电话卡")
        asid = out.split("session=")[1].split()[0]
        check("问题点名小红书自动识别", "required_channels=xiaohongshu" in out, out)
        run(env, "log", asid, "--query", "q", "--source", "s",
            "--excerpt", "足够长的摘录内容啊")
        code, out = run(env, "check", asid)
        check("自动识别未带渠道 log FAIL", code == 1, out)

        # 无声明无点名: 原行为不变
        code, out = run(env, "ask", "普通问题查一下")
        nsid = out.split("session=")[1].split()[0]
        run(env, "log", nsid, "--query", "q", "--source", "s",
            "--excerpt", "足够长的摘录内容啊")
        code, out = run(env, "check", nsid)
        check("无渠道声明原行为 PASS", code == 0, out)

        # check-file 渠道
        json.dump([{"question": "小红书看看", "searches": [
            {"query": "q", "source": "s", "excerpt": "足够长的摘录内容啊",
             "channel": "web"}]}], open(lst, "w"))
        code, out = run(env, "check-file", lst)
        check("check-file 点名渠道未覆盖 FAIL", code == 1, out)

    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
