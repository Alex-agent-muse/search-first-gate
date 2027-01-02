#!/usr/bin/env python3
"""search-first-gate: 先自己查，再答题/汇报。

登记问题 -> 记录至少一次搜索/查源动作 (query + source + excerpt)
-> check 无记录 FAIL 拒绝放行，有记录 PASS 并存档审计日志。

诚实边界: 本工具无法强制 agent 调用它，也无法证明搜索真的发生过；
它保证的是「没有搜索记录就过不了 check」，且每次 check 都留痕可审计。
摘录是否真的支持结论，请配合 verify-gate 核实。
"""
import argparse
import hashlib
import json
import os
import fcntl
import re
import secrets
import sys
import tempfile
import unicodedata
from datetime import datetime

MIN_EXCERPT = 8          # 归一化后摘录最少字符，防 "ok" 凑数
SESSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
LABEL_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
CHANNEL_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
# 点名平台 -> 规范渠道名。用户说「小红书看看」时，网页搜索不算数，
# 必须有一条 channel=xiaohongshu 的 log 记录才放行。
CHANNEL_ALIASES = {
    "xiaohongshu": ("小红书", "xiaohongshu", "rednote"),
    "wechat": ("微信", "wechat"),
    "email": ("邮箱", "邮件", "email", "gmail", "outlook"),
    "web": ("网页搜索", "web search", "websearch"),
}
_ALIAS_TO_CHANNEL = {a.lower(): c for c, aliases in CHANNEL_ALIASES.items()
                     for a in aliases}


def normalize_channel(raw):
    """渠道名归一化：别名/中文名 -> 规范名；未知但合法的名字原样小写保留。"""
    if not isinstance(raw, str):
        return None
    s = norm(raw).lower()
    if not s:
        return None
    if s in _ALIAS_TO_CHANNEL:
        return _ALIAS_TO_CHANNEL[s]
    return s if CHANNEL_RE.fullmatch(s) else None


def detect_channels(question):
    """从问题文本识别点名平台，返回规范渠道名列表（去重保序）。"""
    q = norm(question).lower()
    out = []
    for channel, aliases in CHANNEL_ALIASES.items():
        if channel == "web":
            continue  # 网页搜索是默认渠道，不因提及而强制
        if any(a.lower() in q for a in aliases) and channel not in out:
            out.append(channel)
    return out


def parse_channels(values):
    """--channel 可重复、可逗号分隔；非法渠道名报错。"""
    out = []
    for v in values or []:
        for part in str(v).split(","):
            if not norm(part):
                continue
            c = normalize_channel(part)
            if c is None:
                raise GateError(f"非法 channel: {esc(part)}")
            if c not in out:
                out.append(c)
    return out


def state_dir():
    d = os.environ.get("SEARCH_FIRST_GATE_DIR") or os.path.expanduser(
        "~/workspace/search-first-gate-log")
    return d


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def norm(s):
    if not isinstance(s, str):
        return ""
    s = "".join(c for c in unicodedata.normalize("NFKC", s)
                if unicodedata.category(c) not in ("Cf", "Cc"))
    return " ".join(s.split())


def esc(s):
    return repr(s)


class GateError(Exception):
    """输入/环境错误 -> 退出码 3。"""


def ensure_dir(d):
    try:
        os.makedirs(d, exist_ok=True)
    except OSError as e:
        raise GateError(f"状态目录建不了: {d} ({e})")


def session_path(sid):
    if not SESSION_RE.fullmatch(sid or "") or ".." in sid:
        raise GateError(f"非法 session id: {esc(sid)}")
    return os.path.join(state_dir(), sid + ".json")


def atomic_write(path, text):
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise GateError(f"写入失败: {path} ({e})")


def load_session(sid):
    p = session_path(sid)
    if not os.path.isfile(p):
        raise GateError(f"session 不存在: {esc(sid)}（先 ask 登记问题）")
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise GateError(f"session 文件损坏: {p} ({e})")
    if not isinstance(data, dict) or not isinstance(data.get("question"), str) \
            or not isinstance(data.get("searches"), list):
        raise GateError(f"session 结构错误: {p}")
    if data.get("id") != sid:
        raise GateError(f"session 文件内 id 与文件名不一致: {p}")
    return data


def save_session(data, sid=None):
    atomic_write(session_path(sid or data["id"]),
                 json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def validate_record(rec):
    """返回错误原因或 None。check 时对存量记录重验，防篡改凑数。"""
    if not isinstance(rec, dict):
        return "记录不是对象"
    for k in ("query", "source", "excerpt"):
        if not isinstance(rec.get(k), str) or not norm(rec[k]):
            return f"{k} 为空"
    ex = norm(rec["excerpt"])
    if len(ex) < MIN_EXCERPT:
        return f"excerpt 归一化后不足 {MIN_EXCERPT} 字符"
    if sum(c.isalnum() for c in ex) < 4:
        return "excerpt 字母数字/汉字不足 4 个（疑似凑数）"
    if ex == norm(rec["query"]):
        return "excerpt 与 query 相同（疑似凑数）"
    if "channel" in rec and rec["channel"] is not None \
            and normalize_channel(rec["channel"]) is None:
        return "channel 非法"
    return None


def valid_records(searches):
    seen, out = set(), []
    for r in searches:
        if validate_record(r) is not None:
            continue
        key = (norm(r["query"]), norm(r["source"]), norm(r["excerpt"]),
               normalize_channel(r.get("channel")))
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


class SessionLock:
    """load->save 全程 flock，防并发 log 丢更新。"""
    def __init__(self, sid):
        ensure_dir(state_dir())
        self.path = os.path.join(state_dir(), "." + sid + ".lock")
        self.f = None
    def __enter__(self):
        self.f = open(self.path, "a+")
        fcntl.flock(self.f, fcntl.LOCK_EX)
        return self
    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def audit_append(entry):
    d = state_dir()
    ensure_dir(d)
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    try:
        with open(os.path.join(d, "audit.jsonl"), "a", encoding="utf-8") as f:
            f.write(line)
    except OSError as e:
        raise GateError(f"审计日志写入失败: {e}")


def cmd_ask(args):
    q = norm(args.question)
    if not q:
        print("FAIL 问题为空，不登记", file=sys.stderr)
        return 1
    label = args.label or "q"
    if not LABEL_RE.fullmatch(label):
        raise GateError(f"label 只允许 [A-Za-z0-9._-]: {esc(label)}")
    required = parse_channels(getattr(args, "channel", None))
    for c in detect_channels(args.question):
        if c not in required:
            required.append(c)
    ensure_dir(state_dir())
    ts = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    for _ in range(10):  # 随机后缀 + O_EXCL，防同秒同题覆盖
        sid = f"{ts}-{label}-{secrets.token_hex(4)}"
        data = {"id": sid, "question": args.question, "label": label,
                "required_channels": required,
                "created_at": now_iso(), "status": "open", "searches": []}
        try:
            fd = os.open(session_path(sid), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            continue
        except OSError as e:
            raise GateError(f"session 创建失败: {e}")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        break
    else:
        raise GateError("session id 反复冲突，创建失败")
    print(f"session={sid}")
    print(f"question={esc(args.question)}")
    if required:
        print(f"required_channels={','.join(required)}"
              "（log 必须带 --channel 覆盖这些渠道，网页搜索代替不了）")
    print("下一步: 先自己搜索/查源，再 log 记录，最后 check 放行。")
    return 0


def cmd_log(args):
    channel = normalize_channel(getattr(args, "channel", None))
    if getattr(args, "channel", None) and channel is None:
        print(f"FAIL channel 非法: {esc(args.channel)}，未登记", file=sys.stderr)
        return 1
    rec = {"query": args.query, "source": args.source,
           "excerpt": args.excerpt, "channel": channel,
           "logged_at": now_iso()}
    err = validate_record(rec)
    if err:
        print(f"FAIL 记录不合规: {err}，未登记", file=sys.stderr)
        return 1
    session_path(args.session)  # 先校验 id 合法再建锁文件
    with SessionLock(args.session):
        data = load_session(args.session)
        key = (norm(rec["query"]), norm(rec["source"]), norm(rec["excerpt"]),
               rec["channel"])
        for old in data["searches"]:
            if isinstance(old, dict) and (norm(old.get("query", "")),
                                          norm(old.get("source", "")),
                                          norm(old.get("excerpt", "")),
                                          normalize_channel(old.get("channel"))) == key:
                print(f"duplicate 已有相同记录，不重复计数 (共 {len(valid_records(data['searches']))} 条)")
                return 0
        data["searches"].append(rec)
        data["status"] = "open"   # 新增记录后旧 PASS 作废，须重新 check
        save_session(data, args.session)
        print(f"logged 共 {len(valid_records(data['searches']))} 条有效搜索记录")
        return 0


def run_check(question, searches, required_channels=None):
    """返回 (passed, valid_count, reasons)。"""
    valid = valid_records(searches)
    reasons = []
    if not norm(question):
        reasons.append("问题为空")
    if not searches:
        reasons.append("没有任何搜索/查源记录：先自己查，不许把工作推回给用户")
    elif not valid:
        reasons.append("有记录但全部不合规: " +
                       "; ".join(validate_record(r) for r in searches))
    required = []
    for c in required_channels or []:
        nc = normalize_channel(c)
        if nc and nc not in required:
            required.append(nc)
    if required:
        covered = {normalize_channel(r.get("channel")) for r in valid}
        missing = [c for c in required if c not in covered]
        if missing:
            reasons.append(
                "点名渠道未查: " + ",".join(missing) +
                "（log 须带 --channel 记录该渠道实际查询，"
                "其他渠道/网页搜索代替不了）")
    return (not reasons), len(valid), reasons


def cmd_check(args):
    session_path(args.session)
    with SessionLock(args.session):
        return _cmd_check_locked(args)


def _cmd_check_locked(args):
    data = load_session(args.session)
    required = data.get("required_channels")
    if not isinstance(required, list):
        required = detect_channels(data["question"])
    passed, n, reasons = run_check(data["question"], data["searches"], required)
    audit_append({"ts": now_iso(), "session": args.session,
                  "question_sha256": hashlib.sha256(
                      data["question"].encode()).hexdigest(),
                  "required_channels": required,
                  "valid_searches": n,
                  "result": "PASS" if passed else "FAIL",
                  "reasons": reasons})
    data["status"] = "checked_pass" if passed else "checked_fail"
    data["checked_at"] = now_iso()
    save_session(data, args.session)
    if passed:
        print(f"PASS session={args.session} 有效搜索记录 {n} 条，可答题/汇报")
        for r in valid_records(data["searches"]):
            print(f"  query={esc(r['query'])} source={esc(r['source'])}")
        return 0
    print(f"FAIL session={args.session} 拒绝放行: " + "; ".join(reasons),
          file=sys.stderr)
    return 1


def cmd_check_file(args):
    """无状态模式: JSON 清单 [{question, searches:[{query,source,excerpt}]}]"""
    try:
        with open(args.file, encoding="utf-8") as f:
            items = json.load(f)
    except OSError as e:
        raise GateError(f"清单读不了: {args.file} ({e})")
    except ValueError as e:
        raise GateError(f"清单不是合法 JSON: {e}")
    if not isinstance(items, list) or not items:
        print("FAIL 清单为空或不是数组", file=sys.stderr)
        return 1
    all_pass = True
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            print(f"FAIL [{i}] 不是对象", file=sys.stderr)
            all_pass = False
            continue
        searches = it.get("searches")
        if not isinstance(searches, list):
            searches = []
        question = it.get("question", "")
        if not isinstance(question, str):
            question = ""
            passed, n, reasons = False, len(valid_records(searches)), ["question 不是字符串"]
        else:
            req = it.get("required_channels") or it.get("channel") or []
            if isinstance(req, str):
                req = [req]
            if not isinstance(req, list):
                req = []
            for c in detect_channels(question):
                if c not in req:
                    req.append(c)
            passed, n, reasons = run_check(question, searches, req)
        tag = "PASS" if passed else "FAIL"
        print(f"{tag} [{i}] question={esc(question)} "
              f"有效搜索记录 {n} 条" +
              ("" if passed else ": " + "; ".join(reasons)))
        all_pass = all_pass and passed
        audit_append({"ts": now_iso(), "session": f"file:{os.path.basename(args.file)}[{i}]",
                      "question_sha256": hashlib.sha256(
                          question.encode()).hexdigest(),
                      "valid_searches": n, "result": tag, "reasons": reasons})
    return 0 if all_pass else 1


def cmd_audit(args):
    d = state_dir()
    path = os.path.join(d, "audit.jsonl")
    if not os.path.isfile(path):
        print(f"无审计记录 ({path} 不存在)")
        return 0
    n = fails = 0
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    print(f"BADLINE {esc(line[:120])}")
                    continue
                if not isinstance(e, dict):
                    print(f"BADLINE {esc(line[:120])}")
                    continue
                n += 1
                if e.get("result") != "PASS":
                    fails += 1
                print(f"{e.get('ts')} {e.get('result')} "
                      f"searches={e.get('valid_searches')} "
                      f"session={esc(str(e.get('session')))}")
    except OSError as e:
        raise GateError(f"审计日志读不了: {e}")
    print(f"共 {n} 次 check，其中 FAIL {fails} 次。存档是留痕，不是防篡改。")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="search-first-gate",
        description="先自己查再答: 无搜索记录 check FAIL 拒绝放行。")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask", help="登记问题，开 session")
    a.add_argument("question")
    a.add_argument("--label", default="q")
    a.add_argument("--channel", action="append", default=[],
                   help="声明必须查的渠道，可重复/逗号分隔，如 xiaohongshu；"
                        "问题文本点名小红书/微信/邮箱时自动识别")
    a.set_defaults(fn=cmd_ask)
    lg = sub.add_parser("log", help="记录一次搜索/查源动作")
    lg.add_argument("session")
    lg.add_argument("--query", required=True)
    lg.add_argument("--source", required=True)
    lg.add_argument("--excerpt", required=True)
    lg.add_argument("--channel", default=None,
                    help="实际查询渠道，如 xiaohongshu/wechat/email/web")
    lg.set_defaults(fn=cmd_log)
    c = sub.add_parser("check", help="放行检查并存档审计")
    c.add_argument("session")
    c.set_defaults(fn=cmd_check)
    cf = sub.add_parser("check-file", help="清单模式检查")
    cf.add_argument("file")
    cf.set_defaults(fn=cmd_check_file)
    au = sub.add_parser("audit", help="列出全部 check 存档")
    au.set_defaults(fn=cmd_audit)
    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except GateError as e:
        print(f"ERROR {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:
        sys.exit(3)
    except Exception as e:  # 最外层兜底，不打印 traceback
        print(f"ERROR 未预期异常: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(3)
