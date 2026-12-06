"""Local GUI for configuring monitors and reviewing evidence."""
import argparse
import json
import os
import re
from datetime import datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit

from integrations import dune_result, interpret, proposal
from memory import ConversationMemory
from monitor import read_json, replay, write_json

ROOT = Path(__file__).resolve().parent
PROFILES = {
    "volume": ("volume", "polymarket-test-background.md"),
    "risk": ("risk", "risk-model-background.md"),
}
ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css")}


def background(profile):
    return (ROOT / PROFILES[profile][1]).read_text(encoding="utf-8")


TOPICS = {
    "AUC": r"auc|dft|目标|基点|\bbp\b|\d+(?:\.\d+)?\s*bp",
    "PSI": r"psi|漂移|稳定",
    "分箱": r"bin|分箱|分布|样本",
    "批次": r"巡检时间|什么时候|几点|晚到|产出|每日|多久|批次|频率",
    "通知": r"接收人|收件|单次|连续|几次|负责人|提醒给谁|通知谁",
}
DRAFT_FIELDS = ("time", "timezone", "recipient", "target_scope", "threshold_pct")


def question_topics(question):
    topics = [topic for topic, pattern in TOPICS.items() if re.search(pattern, question, re.IGNORECASE)]
    if "PSI" in topics and "分箱" in topics and not re.search(r"bin|分箱|样本", question, re.IGNORECASE):
        topics.remove("分箱")
    if not topics and re.search(r"0\.[5-9]\d*\s*(?:跌|降|变)?(?:到|至|→|->)\s*0\.\d+", question):
        return ["AUC"]
    return topics


def respond(question, memory=None, session=None, profile="risk"):
    """Answer the current question using topic context and explicitly saved notes."""
    question = question.strip()
    if session:
        save = re.fullmatch(r"记住\s*[:：]\s*([^=＝\n]{1,60})[=＝](.{1,500})", question)
        if save:
            name, value = (part.strip() for part in save.groups())
            if not name or not value:
                raise ValueError("请用「记住：名称=内容」填写长期记忆。")
            memory.remember(profile, name, value)
            return {"kind": "memory", "answer": f"已记住「{name}」。“查看记忆”可查看已保存内容。"}
        remove = re.fullmatch(r"忘记\s*[:：]\s*(.+)", question)
        if remove:
            name = remove[1].strip()
            removed = memory.forget(profile, name)
            return {"kind": "memory", "answer": f"已删除「{name}」。" if removed else f"没有找到「{name}」。"}
    topics = question_topics(question)
    if session and (question in {"查看记忆", "你记住了什么"} or not topics):
        notes = memory.notes(profile)
        listing = question in {"查看记忆", "你记住了什么"}
        matches = [f"{name}：{value}" for name, value in notes.items() if listing or name in question]
        if listing or matches:
            return {"kind": "memory", "answer": "\n".join(matches) or "这个工作区还没有长期记忆。",
                    "source": "你保存的长期记忆"}
    used = "current"
    follow_up = re.search(r"^(?:那|如果|比如|所以|刚才|这个|它|同样|再问)", question) or re.search(
        r"^(?:阈值|怎么比|要提醒|正常范围|为什么)", question
    )
    if not topics and follow_up:
        recent = memory.recent(session, profile, "topic") if session else None
        if not recent or len(recent) > 1:
            choices = "、".join(recent or ["AUC", "PSI", "分箱", "打分批次"])
            return {"kind": "clarification", "answer": f"你想继续看哪个指标？例如 {choices}。"}
        topics = recent
        used = "recent"
    if session and topics:
        memory.track(session, profile, "topic", topics)
    return {"kind": "answer", "answer": answer(question, topics),
            "source": PROFILES["risk"][1], "context_used": used}


def answer(question, topics=None):
    rules = [line for line in background("risk").splitlines() if line.startswith("| ")][1:]
    topic = question.lower()
    matches = []
    topics = question_topics(question) if topics is None else topics
    if "AUC" in topics:
        matches.extend(row for row in rules if "| AUC" in row)
        matches.append("先看各 dft target 的整体 AUC，再按 as month/date 比较同一目标。短期包括 1m7、1m14、1m21，长期包括 3m15 及以上。")
        pair = re.search(r"(0\.\d+)\s*(?:跌|降|变)?(?:到|至|→|->)\s*(0\.\d+)", topic)
        if pair:
            prior, current = map(Decimal, pair.groups())
            drop = (prior - current) * 10000
            reasons = []
            if current < Decimal("0.60"):
                reasons.append("低于 0.60")
            if drop >= 5:
                reasons.append("达到 5 bp 降幅")
            decision = "应提醒（" + "、".join(reasons) + "）" if reasons else "未触发这两条规则"
            change = "下降" if drop >= 0 else "上升"
            matches.insert(0, f"若为同一目标的相邻同口径周期，AUC {change} {abs(drop):f} bp，{decision}。")
        else:
            current_value = re.search(r"(?:跌到|降到|到|低于|等于|为)\s*(0\.\d+)", topic)
            drop_only = re.search(r"(?:跌|降|下滑)\s*(?:了|了大约|低了)?\s*(\d+(?:\.\d+)?)\s*(?:bp|基点)", topic)
            if current_value:
                current = Decimal(current_value[1])
                verdict = "低于 0.60，触发硬下限提醒" if current < Decimal("0.60") else "未低于 0.60"
                matches.insert(0, f"当前 AUC 为 {current}，{verdict}。环比提醒还要看上一同口径周期的 AUC。")
            elif drop_only:
                drop = Decimal(drop_only[1])
                verdict = "达到 5 bp，触发环比提醒" if drop >= 5 else "未达到 5 bp 的环比阈值"
                matches.insert(0, f"AUC 下降 {drop} bp，{verdict}。另需核对当前 AUC 是否低于 0.60。")
    if "PSI" in topics:
        matches.extend(row for row in rules if "| PSI" in row)
        matches.append("PSI 变化提示评分分布可能漂移，可以先核查客群和分箱。模型区分能力结合对应窗口的 AUC 评估。")
    if "分箱" in topics:
        matches.extend(row for row in rules if "| 风险分分箱" in row)
    if "批次" in topics:
        matches.append("默认每天北京时间 09:00 检查输出层。预期批次未产出就提醒，该批次指标暂缓判断。实际业务日期和完成标记待和平台核对。")
    if "通知" in topics:
        matches.append("任一规则单次越线即提醒。接收人由启用配置时确认。")
    if not matches and re.search(r"规则|监控|巡检|指标|哪些", topic):
        matches.extend(rules)
    lines = []
    for item in matches:
        if item.startswith("| "):
            name, rule, _ = item.strip("|").split("|")
            lines.append(f"{name.strip()}｜{rule.strip()}")
        else:
            lines.append(item)
    return "\n".join(lines) or "背景文档暂未覆盖这个问题。可以问我 AUC、PSI、分箱、批次产出或提醒规则。"


def draft(config, instruction):
    changes = {}
    clock = re.search(r"(?:(上午|下午|晚上)\s*)?(\d{1,2})[:：点](\d{2})?(?:分)?", instruction)
    if clock:
        hour = int(clock[2])
        if clock[1] in {"下午", "晚上"} and hour < 12:
            hour += 12
        changes["time"] = f"{hour:02d}:{int(clock[3] or 0):02d}"
    if config["profile"] == "risk":
        scope = re.search(r"(?:只看|只监控|仅看|仅监控)\s*(短期|长期)|((?:全量|所有)目标)", instruction)
        if scope:
            changes["target_scope"] = {"短期": "short", "长期": "long", None: "all"}[scope[1]]
    percent = re.search(r"(\d+(?:\.\d+)?)\s*[%％]", instruction)
    if percent and config["profile"] == "volume":
        changes["threshold_pct"] = float(percent[1])
    recipient = re.search(
        r"(?:接收人\s*(?:设为|改为|是|为|[:：])\s*|(?:提醒|通知)(?:给)?\s*)([^，。；,;\n]+)",
        instruction,
    )
    if recipient and recipient[1].strip() not in {"我", "谁", "一下", "时"}:
        changes["recipient"] = recipient[1].strip()
    config = proposal(config, changes)
    config.setdefault("time", "09:00")
    config.setdefault("timezone", "Asia/Shanghai")
    if config["profile"] == "volume":
        config.setdefault("threshold_pct", 25)
    return config, ([] if config.get("recipient") else ["接收人"])


def summarize(rows):
    complete = [row for row in rows if row["complete"]]
    latest = complete[-1] if complete else None
    previous = complete[-2] if len(complete) > 1 else None
    change = None
    if previous and Decimal(previous["usd"]):
        start = datetime.fromisoformat(previous["id"])
        end = datetime.fromisoformat(latest["id"])
        if (end - start).days == 7:
            baseline = Decimal(previous["usd"])
            change = float((Decimal(latest["usd"]) - baseline) / baseline * 100)
    return {"latest": latest, "previous": previous, "change": change,
            "partial": sum(not row["complete"] for row in rows)}


def config_path(profile):
    return ROOT / ".monitor" / f"{profile}.json"


def base_config(profile):
    path = config_path(profile)
    return read_json(path if path.exists() else ROOT / "examples" / f"{profile}-config.json")


def observations(config, mode, api_key=None):
    profile = config["profile"]
    if mode == "live":
        if profile != "volume":
            raise ValueError("内部平台接入后才能读取真实风险指标。")
        if not config.get("dune_query_id"):
            raise ValueError("请填写一个已运行且有权读取的 Dune 查询 ID。")
        return dune_result(config["dune_query_id"], datetime.utcnow().date(), api_key)
    if mode == "snapshot" and profile == "volume":
        return read_json(ROOT / "examples" / "dune-public-snapshot.json")
    return {"rows": read_json(ROOT / "examples" / f"{profile}-data.json")}


def preview(profile, mode="demo", config=None, api_key=None):
    config = dict(config or base_config(profile))
    evidence = observations(config, mode, api_key)
    rows = evidence["rows"]
    if evidence.get("source"):
        config["source"] = evidence["source"]
    return {**evidence, "mode": mode, "config": config, "alerts": replay(config, rows),
            "summary": summarize(rows) if profile == "volume" else None}


class WorkspaceHandler(BaseHTTPRequestHandler):
    def send_body(self, data, kind, status=200):
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, data, status=200):
        self.send_body(json.dumps(data, ensure_ascii=False).encode(), "application/json", status)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ASSETS:
            name, kind = ASSETS[path]
            self.send_body((ROOT / "web" / name).read_bytes(), kind)
        elif self.path == "/api/status":
            self.send_json({
                "dune": bool(os.environ.get("DUNE_API_KEY")),
                "llm": bool(os.environ.get("MONITOR_LLM_API_KEY")),
                "llm_model": os.environ.get("MONITOR_LLM_MODEL", ""),
            })
        else:
            self.send_error(404)

    def do_POST(self):
        if self.headers.get("Host") not in {
            f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"
        }:
            self.send_json({"error": "请使用本地工作台地址。"}, 403)
            return
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{self.headers.get('Host')}":
            self.send_json({"error": "请从巡检工作台发送请求。"}, 403)
            return
        if self.headers.get_content_type() != "application/json":
            self.send_error(415)
            return
        try:
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_json(self.action(data))
        except (ValueError, KeyError) as exc:
            self.send_json({"error": str(exc)}, 400)
        except URLError as exc:
            self.send_json({"error": f"数据服务请求失败（{getattr(exc, 'code', '网络错误')}）。"
                                     "请检查网络、查询权限及凭据。"}, 502)

    def action(self, data):
        session = data.get("session_id")
        if session and (not isinstance(session, str) or len(session) > 100):
            raise ValueError("无效的会话 ID。")
        memory = ConversationMemory(ROOT / ".monitor" / "memory.sqlite3") if session else None
        profile = data.get("profile", "risk")
        if profile not in PROFILES:
            raise ValueError("未知工作区。")
        if self.path == "/api/ask":
            return respond(data["question"], memory, session, profile)
        if self.path == "/api/memory/reset":
            if memory:
                memory.clear(session, profile)
            return {"cleared": True}
        mode = data.get("mode", "demo")
        config = data.get("config") or base_config(profile)
        api_key = data.get("api_key")
        if mode == "demo" and profile == "volume":
            config = {**config, "source": "https://dune.com/data/prediction-markets"}
        if profile == "volume" and data.get("query_id"):
            config = {**config, "dune_query_id": int(data["query_id"])}
            config.pop("confirmed", None)
        if self.path == "/api/preview":
            return preview(profile, mode, config, api_key)
        if self.path == "/api/draft":
            instruction = data["instruction"]
            scope = [mode, config.get("dune_query_id")]
            recent = memory.recent(session, profile, "draft") if memory else None
            if recent and recent["scope"] == scope:
                config = {**config, **recent["fields"]}
            llm_key = data.get("llm_key")
            if config["profile"] == "volume" and (llm_key or os.environ.get("MONITOR_LLM_API_KEY")):
                config = interpret(config, instruction, background(profile),
                                   api_key=llm_key, model=data.get("llm_model"))
                config.setdefault("time", "09:00")
                config.setdefault("timezone", "Asia/Shanghai")
                config.setdefault("threshold_pct", 25)
                missing = [] if config.get("recipient") else ["接收人"]
            else:
                config, missing = draft(config, instruction)
            result = preview(profile, mode, config, api_key)
            if memory:
                fields = {key: config[key] for key in DRAFT_FIELDS if key in config}
                memory.track(session, profile, "draft", {"scope": scope, "fields": fields})
            return {**result, "missing": missing}
        if self.path == "/api/confirm":
            if not config.get("recipient"):
                raise ValueError("确认前请指定接收人。")
            result = preview(profile, mode, config, api_key)
            config = result["config"]
            config["confirmed"] = True
            config["mode"] = mode
            path = config_path(profile)
            path.parent.mkdir(exist_ok=True)
            write_json(path, config)
            if memory:
                memory.clear(session, profile, "draft")
            return result
        raise ValueError("未知操作。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), WorkspaceHandler) as server:
        print(f"巡检工作台 · http://127.0.0.1:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
