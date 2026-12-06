const $ = (id) => document.getElementById(id);
const dunelink = "https://dune.com/data/prediction-markets";
const sessionId = sessionStorage.getItem("monitor-session") || crypto.randomUUID();
sessionStorage.setItem("monitor-session", sessionId);
const state = {profile: "volume", mode: "demo", tab: "ask", config: null, basePreview: null, apiKey: "", llmKey: "", llmModel: "", llmFromEnvironment: false, busy: false};
const suggestions = {
  ask: ["AUC 下降 5 bp 要提醒吗？", "PSI 怎么比较？", "分箱正常范围？", "批次晚到怎么办？"],
  volume: ["每天 17:30 巡检，周成交量变化达到 30% 提醒运营组", "接收人改为运营组"],
  risk: ["每天 09:00 巡检，提醒模型负责人", "只看短期目标", "接收人改为风险运营"],
};
const rules = {
  weekly_volume_change: "周成交量变化",
  data_not_updated: "数据未更新",
  bin_share: "分箱占比越界",
  auc_floor: "AUC 低于下限",
  auc_drop: "AUC 降幅越线",
  psi_daily: "PSI 日变化越线",
  psi_history: "PSI 历史变化越线",
  late: "打分输出未产出",
};

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function api(action, body) {
  const response = await fetch("/api/" + action, {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "操作未完成");
  return result;
}

function notice(text) {
  $("notice").textContent = text;
  $("notice").hidden = !text;
}

function busy(value) {
  state.busy = value;
  document.querySelectorAll(".nav-button, .tabs button, #connection-form button, #demo, #snapshot, #send, #confirm, #new-conversation")
    .forEach((button) => { button.disabled = value; });
}

async function perform(work) {
  if (state.busy) return;
  busy(true);
  notice("");
  try {
    await work();
  } catch (error) {
    notice(error.message);
  } finally {
    busy(false);
  }
}

function message(text, role, source) {
  const node = el("div", text, "message " + role);
  if (source) node.append(el("small", "依据 · " + source));
  $("messages").append(node);
  $("messages").scrollTop = $("messages").scrollHeight;
}

function setTab(tab) {
  state.tab = tab;
  document.querySelectorAll(".tabs button").forEach((button) => {
    const active = button.dataset.tab === tab;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  $("messages").replaceChildren();
  message(tab === "ask" ? "可以追问风险规则，也可以输入「查看记忆」。" :
    "说一下想监控什么、什么时候巡检、提醒谁。我会保留上一轮的设置并更新预览。", "assistant");
  const options = suggestions[tab === "ask" ? "ask" : state.profile];
  $("suggestions").replaceChildren(...options.map((option) => {
    const button = el("button", option);
    button.addEventListener("click", () => {
      $("message").value = option;
      $("message").focus();
    });
    return button;
  }));
  $("message").placeholder = tab === "ask" ? "例如：AUC 下降 5 bp 要提醒吗？" : "输入巡检需求或补充接收人…";
}

function stat(label, value) {
  const node = el("div", undefined, "stat");
  node.append(el("span", label), el("strong", value));
  return node;
}

function dollars(value) {
  return "$" + new Intl.NumberFormat("en-US", {notation: "compact", maximumFractionDigits: 2}).format(value);
}

function percent(value) {
  return (value > 0 ? "+" : "") + Number(value.toFixed(2)) + "%";
}

function renderVolume(result) {
  const {rows, summary} = result;
  $("stats").replaceChildren(
    stat("最近完整周", summary.latest ? dollars(summary.latest.usd) : "—"),
    stat("周环比", summary.change === null ? "—" : percent(summary.change)),
    stat("告警阈值", String(result.config.threshold_pct) + "%"),
  );
  const display = rows.slice(-8);
  const max = Math.max(1, ...display.map((row) => Number(row.usd)));
  $("chart").replaceChildren(...display.map((row) => {
    const column = el("div", undefined, "column");
    const bar = el("span", undefined, row.complete ? "bar" : "bar partial");
    bar.style.height = Number(row.usd) / max * 81 + "%";
    column.title = row.id + " · " + dollars(row.usd) + (row.complete ? "" : " · 未结束");
    column.append(bar, el("small", row.id.slice(5)));
    return column;
  }));
  let analysis = "完整周数据不足，暂时无法比较。";
  if (summary.change !== null) {
    const {previous, latest, change} = summary;
    analysis = latest.id + " 当周为 " + dollars(latest.usd) + "，较 " + previous.id +
      " 当周 " + dollars(previous.usd) + " 变化 " + percent(change) + "。" +
      (Math.abs(change) >= result.config.threshold_pct ? "达到告警阈值。" : "处于配置的正常范围。");
  }
  if (summary.partial) analysis += " 斜纹表示未结束的周，环比已跳过这些数据。";
  $("analysis").textContent = analysis;
}

function renderRisk(result) {
  const ready = result.rows.filter((row) => row.ready);
  const latest = ready[ready.length - 1];
  const total = latest.bins.reduce((sum, count) => sum + count, 0);
  $("stats").replaceChildren(stat("最近已产出", latest.id), stat("最近有效 PSI", latest.psi),
    stat("分箱人数", total));
  $("chart").replaceChildren(...latest.bins.map((count, index) => {
    const column = el("div", undefined, "column");
    const bar = el("span", undefined, "bar");
    bar.style.height = count / Math.max(...latest.bins) * 81 + "%";
    column.title = "分箱 " + (index + 1) + " · " + (count / total * 100).toFixed(1) + "%";
    column.append(bar, el("small", String(index + 1)));
    return column;
  }));
  const batch = result.rows[result.rows.length - 1];
  $("analysis").textContent = batch.ready ? "最近批次已产出。下方列出历史规则触发及对应证据。" :
    batch.id + " 预期批次未产出。分箱图展示最近一次成功批次，当前批次指标暂缓判断。";
}

function alertDetail(alert) {
  switch (alert.rule) {
    case "weekly_volume_change": return "较 " + alert.baseline_period + " " + percent(alert.change_pct);
    case "bin_share": return "分箱 " + alert.bin + " · " + (Number(alert.share) * 100).toFixed(1) + "%";
    case "auc_drop": return alert.target + " · " + alert.baseline + " → " + alert.current;
    case "auc_floor": return alert.target + " · " + alert.current;
    case "psi_daily":
    case "psi_history": return alert.baseline + " → " + alert.current;
    default: return "";
  }
}

function render(result) {
  state.config = result.config;
  state.mode = result.mode;
  const modeLabels = {live: "Dune API 结果", snapshot: "Dune 公开历史数据", demo: "模拟回放"};
  $("mode").textContent = modeLabels[result.mode];
  $("alerts-meta").textContent = result.mode === "demo" ? "示例数据中的规则触发记录" : "按历史结果回放规则";
  const evidence = $("evidence");
  evidence.replaceChildren();
  if (result.source) {
    const link = el("a", "打开实际查询 ↗");
    link.href = result.source;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    const stamp = result.mode === "snapshot"
      ? "公开查询的历史摘录 · 记录于 " + result.captured_on + " · "
      : result.executed_at ? "Dune 执行完成于 " + result.executed_at + " · " : "";
    evidence.append(stamp, link);
  }
  if (state.profile === "volume") {
    $("chart-subtitle").textContent = result.mode === "live" ? "已授权查询 · USD" : "Polymarket · USD";
    renderVolume(result);
  }
  else renderRisk(result);
  $("alerts").replaceChildren(...(result.alerts.length ? result.alerts.slice(-8).reverse().map((alert) => {
    const row = el("div", undefined, "alert");
    row.append(el("strong", rules[alert.rule] || alert.rule), el("span", alert.period + "  " + alertDetail(alert)));
    return row;
  }) : [el("p", "本次回放没有触发规则。", "empty")]));
}

function showProfile(profile, result) {
  state.profile = profile;
  state.basePreview = result;
  const risk = profile === "risk";
  $("crumb").textContent = risk ? "风险模型" : "Dune 看板";
  $("title").textContent = risk ? "风险模型巡检" : "Prediction Markets";
  $("subtitle").textContent = risk ? "打分产出、分箱、AUC 与 PSI" : "周成交量与历史巡检";
  $("chart-title").textContent = risk ? "最新已产出批次分箱" : "周名义成交量";
  $("chart-subtitle").textContent = risk ? "按风险分划分 · 人数" : "Polymarket · USD";
  $("source").hidden = risk;
  $("connection").hidden = risk;
  if (!risk) $("query-id").value = result.config.dune_query_id || $("query-id").value;
  document.querySelectorAll(".nav-button").forEach((button) => {
    button.classList.toggle("active", button.dataset.profile === profile);
  });
  $("draft-card").hidden = true;
  render(result);
  setTab(state.tab);
}

function changeProfile(profile, mode = profile === "volume" ? "snapshot" : "demo") {
  return perform(async () => showProfile(profile, await api("preview", {profile, mode})));
}

$("open-settings").addEventListener("click", () => $("settings").showModal());
$("llm-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const key = $("llm-key").value.trim() || state.llmKey;
  if (!key && !state.llmFromEnvironment) {
    $("llm-result").textContent = "请填入 LLM API Key。";
    return;
  }
  state.llmKey = key;
  state.llmModel = $("llm-model").value.trim();
  $("llm-key").value = "";
  $("llm-result").textContent = "已应用到当前页面。发送一条 Dune 监控配置指令即可验证。";
});

$("connection-form").addEventListener("submit", (event) => {
  event.preventDefault();
  perform(async () => {
    const apiKey = $("dune-key").value.trim() || state.apiKey;
    $("dune-key").value = "";
    $("connection-result").textContent = "正在读取 Dune API…";
    try {
      const result = await api("preview", {profile: "volume", mode: "live", api_key: apiKey,
        config: state.profile === "volume" ? state.config : null, query_id: $("query-id").value});
      state.apiKey = apiKey;
      showProfile("volume", result);
      $("connection-state").textContent = "API 已连通";
      $("connection-result").textContent = "成功读取 " + result.rows.length + " 行。";
    } catch (error) {
      $("connection-result").textContent = error.message;
    }
  });
});

$("demo").addEventListener("click", () => changeProfile("volume", "demo"));
$("snapshot").addEventListener("click", () => changeProfile("volume", "snapshot"));
document.querySelectorAll(".nav-button").forEach((button) => {
  button.addEventListener("click", () => changeProfile(button.dataset.profile));
});
document.querySelectorAll(".tabs button").forEach((button) => {
  button.addEventListener("click", () => setTab(button.dataset.tab));
});

$("chat").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = $("message");
  const content = input.value.trim();
  if (!content) return;
  perform(async () => {
    message(content, "user");
    input.value = "";
    if (state.tab === "ask") {
      const result = await api("ask", {question: content, session_id: sessionId, profile: state.profile});
      const source = result.context_used === "recent" ? result.source + " · 接续上文" : result.source;
      message(result.answer, "assistant", source);
      return;
    }
    const result = await api("draft", {profile: state.profile, mode: state.mode, session_id: sessionId,
      config: state.config, api_key: state.mode === "live" ? state.apiKey : "",
      llm_key: state.profile === "volume" ? state.llmKey : "",
      llm_model: state.profile === "volume" ? state.llmModel : "", instruction: content});
    render(result);
    const config = result.config;
    const scope = {short: "短期目标", long: "长期目标", all: "全部目标"};
    const threshold = state.profile === "volume"
      ? "，周环比阈值 " + config.threshold_pct + "%"
      : "，AUC 检查范围为" + scope[config.target_scope || "all"];
    const evidence = "。预览中有 " + result.alerts.length + " 条触发记录。";
    const followup = result.missing.length ? "请告诉我接收人，例如「接收人是模型负责人」。" : "可以继续改规则，或确认保存。";
    message("每天 " + config.time + " 巡检" + threshold + evidence + followup, "assistant");
    $("draft-info").textContent = config.recipient ? "接收人 · " + config.recipient : "";
    $("draft-card").hidden = result.missing.length > 0;
  });
});

$("confirm").addEventListener("click", () => perform(async () => {
  const result = await api("confirm", {profile: state.profile, mode: state.mode, session_id: sessionId, config: state.config, api_key: state.mode === "live" ? state.apiKey : ""});
  state.basePreview = result;
  render(result);
  $("draft-card").hidden = true;
  message("配置已保存。启动定时任务后，系统会按此配置巡检。", "assistant");
  notice("配置已确认并保存");
}));

$("new-conversation").addEventListener("click", () => perform(async () => {
  await api("memory/reset", {session_id: sessionId, profile: state.profile});
  if (state.basePreview) render(state.basePreview);
  $("draft-card").hidden = true;
  $("message").value = "";
  setTab(state.tab);
}));

fetch("/api/status").then((response) => response.json()).then((status) => {
  $("connection-state").textContent = status.dune ? "已配置环境密钥" : "";
  state.llmFromEnvironment = status.llm;
  $("llm-model").value = status.llm_model;
});
changeProfile("volume");
