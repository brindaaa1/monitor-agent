"""HTTP integrations and daily scheduling for the monitor."""
import json
import os
from datetime import date, time, timedelta
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


def request_json(url, headers, payload=None):
    body = None if payload is None else json.dumps(payload).encode()
    with urlopen(Request(url, data=body, headers=headers), timeout=30) as response:
        return response.read()


class DuneError(ValueError):
    pass


DUNE_ERRORS = {
    401: "Dune API 返回 401：API Key 无效。请检查是否填入有效的 Read API Key。",
    402: "Dune API 返回 402：当前账号的用量或套餐无法完成此请求。",
    403: "Dune API 返回 403：当前凭据无权读取该结果。请核对密钥权限和查询访问权限。",
    404: "Dune API 返回 404：找不到可读结果。请核对查询 ID、可见性和最近一次执行。",
    429: "Dune API 返回 429：请求过于频繁，请稍后再试。",
}


def normalize_dune(rows, today):
    normalized = []
    for row in rows:
        try:
            week = date.fromisoformat(str(row.get("week_start") or row["week"])[:10])
            value = row["volume_usd"] if "volume_usd" in row else row["usd"]
        except (KeyError, ValueError) as exc:
            raise DuneError("查询结果需要周起始日期（week_start 或 week）和美元金额（volume_usd 或 usd）。") from exc
        normalized.append({"id": week.isoformat(), "usd": str(value),
                           "complete": week + timedelta(days=7) <= today})
    return sorted(normalized, key=lambda row: row["id"])


def dune_result(query_id, today, api_key=None):
    key = api_key or os.environ.get("DUNE_API_KEY")
    if not key:
        raise DuneError("缺少 Dune Read API Key。可在本机工作台输入，或设置 DUNE_API_KEY。")
    query_id = int(query_id)
    endpoint = f"https://api.dune.com/api/v1/query/{query_id}/results"
    url = endpoint
    headers = {"X-Dune-API-Key": key}
    rows = []
    executed_at = None
    while url:
        try:
            result = json.loads(request_json(url, headers))
        except HTTPError as exc:
            raise DuneError(DUNE_ERRORS.get(exc.code, f"Dune API 返回 HTTP {exc.code}。")) from exc
        except (URLError, TimeoutError) as exc:
            raise DuneError("无法连接 api.dune.com，请检查本机网络后重试。") from exc
        if not result.get("result") or result.get("state") not in {None, "QUERY_STATE_COMPLETED"}:
            raise DuneError("Dune 查询还没有可用的成功结果。请在查询页面确认执行状态。")
        executed_at = executed_at or result.get("execution_ended_at")
        rows.extend(result["result"]["rows"])
        next_offset = result.get("next_offset")
        url = f"{endpoint}?offset={int(next_offset)}" if next_offset is not None else None
    cutoff = min(today, date.fromisoformat(executed_at[:10])) if executed_at else today
    return {"rows": normalize_dune(rows, cutoff), "executed_at": executed_at,
            "source": f"https://dune.com/queries/{query_id}"}


def dune_rows(query_id, today):
    return dune_result(query_id, today)["rows"]


def proposal(config, changes):
    draft = {key: value for key, value in config.items() if key != "confirmed"}
    if "time" in changes:
        draft["time"] = time.fromisoformat(changes["time"]).strftime("%H:%M")
    if "recipient" in changes:
        draft["recipient"] = str(changes["recipient"])
    if config["profile"] == "risk" and "target_scope" in changes:
        draft["target_scope"] = changes["target_scope"]
    if "threshold_pct" in changes and config["profile"] == "volume":
        threshold = float(changes["threshold_pct"])
        if not 0 < threshold < float("inf"):
            raise ValueError("threshold_pct must be positive and finite")
        draft["threshold_pct"] = threshold
    return draft


def interpret(config, instruction, background, *, api_key=None, model=None):
    endpoint = os.environ.get("MONITOR_LLM_BASE_URL", "https://api.openai.com/v1")
    key = api_key or os.environ.get("MONITOR_LLM_API_KEY")
    model = model or os.environ.get("MONITOR_LLM_MODEL")
    if not key or not model:
        raise ValueError("LLM 需要 API Key 和模型 ID，请核对连接设置。")
    headers = {"Authorization": "Bearer " + key,
               "Content-Type": "application/json"}
    payload = {
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": "Extract explicitly requested config changes as JSON. "
             "Allowed keys: time (HH:MM), recipient (label), threshold_pct (positive number, "
             "volume profile only). Omit unspecified changes. Never invent credentials or URLs."},
            {"role": "user", "content": json.dumps({"config": config, "background": background,
                                                     "request": instruction}, ensure_ascii=False)},
        ],
    }
    result = json.loads(request_json(endpoint.rstrip("/") + "/chat/completions", headers, payload))
    return proposal(config, json.loads(result["choices"][0]["message"]["content"]))


def due_day(config, now):
    local = now.astimezone(ZoneInfo(config.get("timezone", "Asia/Shanghai")))
    if local.time() >= time.fromisoformat(config.get("time", "09:00")):
        return local.date().isoformat()
    return None


def notify(config, alerts):
    request_json(os.environ["MONITOR_WEBHOOK_URL"], {"Content-Type": "application/json"},
                 {"recipient": config.get("recipient"), "source": config["source"], "alerts": alerts})
