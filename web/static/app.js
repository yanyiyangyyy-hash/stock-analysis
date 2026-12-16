/* 投研分析台 v2.0 · 阶段7本地研究界面
 * 定位：只做展示和交互；分析、指标、因子、regime、回测全部调用后端既有核心模块。
 * 约束：浏览器不向站外发请求；不调用 run/ledger；分析链可能按数据层策略刷新缓存；外部输入全部转义。
 */
(function () {
  "use strict";

  const $ = (selector, root) => (root || document).querySelector(selector);
  const $$ = (selector, root) => Array.from((root || document).querySelectorAll(selector));

  const TYPE_LABEL = { etf: "ETF", stock: "股票", idx: "指数", market: "市场", portfolio: "持仓" };
  const DEPTH_LABEL = { quick: "quick（缓存）", standard: "standard（联网）", deep: "deep（联网）" };
  const FACTOR_ORDER = ["trend", "momentum", "volume", "fund", "risk"];
  const SOURCE_LABEL = { watchlist: "自选", local: "本地缓存", direct: "直接输入", index: "指数表" };
  const VIEW_FORM = {
    analysis: "analysis-form",
    indicators: "indicator-form",
    factors: "factor-form",
    regime: "regime-form",
  };

  const state = {
    view: "overview",
    overview: null,
    analyses: new Map(),
    indicatorSeries: new Map(),
    lastIndicator: null,
    lastBacktest: null,
    watchlist: null,
    portfolio: null,
    reports: null,
    health: null,
    searchQuery: "",
  };

  // ------------------------------------------------------------------
  // 基础工具
  // ------------------------------------------------------------------

  function esc(value) {
    return String(value === null || value === undefined ? "" : value).replace(
      /[&<>"']/g,
      (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch])
    );
  }

  function isNum(value) {
    return value !== null && value !== undefined && value !== "" && Number.isFinite(Number(value));
  }

  function num(value, digits) {
    const d = digits === undefined ? 2 : digits;
    if (!isNum(value)) return "—";
    return Number(value).toLocaleString("zh-CN", {
      minimumFractionDigits: d,
      maximumFractionDigits: d,
    });
  }

  function signed(value, digits) {
    if (!isNum(value)) return "—";
    const n = Number(value);
    return (n > 0 ? "+" : "") + num(n, digits === undefined ? 2 : digits);
  }

  function pct(value, digits) {
    if (!isNum(value)) return "—";
    return num(value, digits === undefined ? 2 : digits) + "%";
  }

  function signedPct(value, digits) {
    if (!isNum(value)) return "—";
    return signed(value, digits === undefined ? 2 : digits) + "%";
  }

  function ratioPct(value, digits) {
    if (!isNum(value)) return "—";
    const d = digits === undefined ? 2 : digits;
    return num(Number(value) * 100, d) + "%";
  }

  function signedRatioPct(value, digits) {
    if (!isNum(value)) return "—";
    const d = digits === undefined ? 2 : digits;
    const n = Number(value) * 100;
    return (n > 0 ? "+" : "") + num(n, d) + "%";
  }

  function money(value) {
    if (!isNum(value)) return "—";
    return "¥" + num(value, 2);
  }

  function sizeText(value) {
    if (!isNum(value)) return "—";
    const n = Number(value);
    if (n >= 1024 * 1024) return num(n / 1024 / 1024, 1) + " MB";
    if (n >= 1024) return num(n / 1024, 1) + " KB";
    return num(n, 0) + " B";
  }

  function changeCls(value) {
    if (!isNum(value)) return "flat";
    const n = Number(value);
    return n > 0 ? "up" : n < 0 ? "down" : "flat";
  }

  function regimeCls(label) {
    if (label === "上升趋势") return "up";
    if (label === "下降趋势") return "down";
    if (label === "高波动市场") return "vol";
    return "";
  }

  function asList(value) {
    if (Array.isArray(value)) return value;
    if (value === null || value === undefined || value === "") return [];
    return [value];
  }

  function displayValue(value) {
    if (value === null || value === undefined) return "—";
    if (typeof value === "object") return JSON.stringify(value);
    return String(value);
  }

  function listHtml(items, emptyText, cls) {
    const list = asList(items).filter((x) => x !== null && x !== undefined && x !== "");
    if (!list.length) return '<span class="muted">' + esc(emptyText || "—") + "</span>";
    return (
      '<ul' + (cls ? ' class="' + esc(cls) + '"' : "") + ">" +
      list.map((x) => "<li>" + esc(displayValue(x)) + "</li>").join("") +
      "</ul>"
    );
  }

  function loadingBox(text) {
    return '<div class="empty">' + esc(text || "加载中…") + "</div>";
  }

  function infoBox(text) {
    return '<div class="info-box">' + esc(text || "") + "</div>";
  }

  function errorBox(message) {
    return (
      '<div class="error-box"><b>请求失败</b><div>' + esc(message || "未知错误") + "</div></div>"
    );
  }

  function metricCard(item) {
    const hint = item.hint ? '<div class="hint">' + esc(item.hint) + "</div>" : "";
    return (
      '<div class="metric"><div class="k">' + esc(item.label || "") +
      '</div><div class="v ' + esc(item.cls || "") + '">' + esc(item.value === undefined || item.value === null ? "—" : item.value) +
      "</div>" + hint + "</div>"
    );
  }

  function metricsGrid(items) {
    return '<div class="metrics">' + items.map(metricCard).join("") + "</div>";
  }

  function tableHtml(headers, rows, minWidth) {
    const head = headers.map((h) => "<th>" + esc(h) + "</th>").join("");
    const body = typeof rows === "string"
      ? rows
      : rows
          .map((row) => "<tr>" + row.map((cell) => "<td>" + cell + "</td>").join("") + "</tr>")
          .join("");
    const style = minWidth ? ' style="min-width:' + Number(minWidth) + 'px"' : "";
    return (
      '<div class="table-wrap"><table' + style + "><thead><tr>" + head +
      "</tr></thead><tbody>" + body + "</tbody></table></div>"
    );
  }

  function targetSpec(meta) {
    if (!meta) return "";
    if (meta.typ === "market") return "market";
    if (meta.typ === "portfolio") return "portfolio";
    if (meta.typ && meta.code) return meta.typ + ":" + meta.code;
    return "";
  }

  function field(form, name) {
    return form && form.elements ? form.elements.namedItem(name) : null;
  }

  function setField(form, name, value) {
    const el = field(form, name);
    if (el) el.value = value === null || value === undefined ? "" : value;
  }

  function numberOrNull(value) {
    const text = String(value === null || value === undefined ? "" : value).trim();
    if (!text) return null;
    const n = Number(text);
    return Number.isFinite(n) ? n : null;
  }

  // ------------------------------------------------------------------
  // API
  // ------------------------------------------------------------------

  async function apiRequest(path, options) {
    const res = await fetch(path, Object.assign({ headers: { Accept: "application/json" } }, options || {}));
    let payload = null;
    try {
      payload = await res.json();
    } catch (err) {
      payload = null;
    }
    if (!res.ok || !payload || payload.ok !== true) {
      const message = payload && payload.error ? payload.error : "HTTP " + res.status;
      throw new Error(message);
    }
    return payload.data;
  }

  function queryString(params) {
    const qs = new URLSearchParams();
    Object.keys(params || {}).forEach((key) => {
      const value = params[key];
      if (value !== undefined && value !== null && value !== "") qs.set(key, String(value));
    });
    const text = qs.toString();
    return text ? "?" + text : "";
  }

  function apiGet(path, params) {
    return apiRequest(path + queryString(params), { method: "GET" });
  }

  function apiPost(path, body) {
    return apiRequest(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(body || {}),
    });
  }

  async function withBusy(button, task) {
    if (!button) return task();
    if (button.dataset.busy === "1") return undefined;
    const original = button.textContent;
    button.dataset.busy = "1";
    button.disabled = true;
    button.textContent = "处理中…";
    try {
      return await task();
    } finally {
      delete button.dataset.busy;
      button.disabled = false;
      button.textContent = original;
    }
  }

  let toastTimer = null;
  function toast(message, kind) {
    const el = $("#toast");
    if (!el) return;
    el.textContent = message;
    el.className = "toast" + (kind ? " " + kind : "");
    el.hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      el.hidden = true;
    }, 4200);
  }

  // ------------------------------------------------------------------
  // 数据获取与缓存
  // ------------------------------------------------------------------

  function analysisKey(target, depth, horizon) {
    return [target, depth, horizon === null || horizon === undefined ? "" : horizon].join("|");
  }

  async function getAnalysis(target, depth, horizon) {
    const key = analysisKey(target, depth, horizon);
    if (state.analyses.has(key)) return state.analyses.get(key);
    const data = await apiGet("/api/analysis", { target: target, depth: depth, horizon: horizon });
    state.analyses.set(key, data);
    return data;
  }

  async function getIndicatorSeries(target, depth) {
    const key = target + "|" + depth;
    if (state.indicatorSeries.has(key)) return state.indicatorSeries.get(key);
    const data = await apiGet("/api/indicators", { target: target, depth: depth });
    state.indicatorSeries.set(key, data);
    return data;
  }

  function invalidateAnalysisCache() {
    state.analyses.clear();
    state.indicatorSeries.clear();
  }

  // ------------------------------------------------------------------
  // 数据质量 / 结论
  // ------------------------------------------------------------------

  function qualityCard(dq, errors, title) {
    const data = dq || {};
    const reports = Array.isArray(data.reports) ? data.reports : [];
    const warnings = Array.isArray(data.warnings) ? data.warnings : [];
    const fetches = Array.isArray(data.fetches) ? data.fetches : [];
    const errs = asList(errors);
    const bits = [];
    if (data.n_reports !== undefined && data.n_reports !== null) bits.push("质量报告 " + data.n_reports + " 份");
    if (data.min_score !== undefined && data.min_score !== null) bits.push("最低质量分 " + data.min_score);
    if (fetches.length) bits.push("抓取记录 " + fetches.length + " 条");
    if (warnings.length) bits.push("警告 " + warnings.length + " 条");
    if (errs.length) bits.push("错误 " + errs.length + " 条");

    const chips = bits
      .map((text, index) => '<span class="chip ' + (index === bits.length - 1 && errs.length ? "chip-bad" : "chip-info") + '">' + esc(text) + "</span>")
      .join("");

    let html =
      '<div class="card card-tight"><div class="card-head"><div><h3>' + esc(title || "数据质量与降级记录") +
      '</h3><p class="sub">缺失不打 0；抓取失败、降级与历史数据问题在这里显式暴露。</p></div>' +
      '<div class="chips">' + chips + "</div></div>";

    if (reports.length) {
      const reportChips = reports.slice(0, 4).map((rep) => {
        const scope = rep.scope || rep.label || rep.target || "质量报告";
        const pieces = [scope];
        if (rep.grade) pieces.push("等级 " + rep.grade);
        if (isNum(rep.score)) pieces.push("分 " + num(rep.score, 0));
        return '<span class="chip chip-info">' + esc(pieces.join(" · ")) + "</span>";
      }).join("");
      html += '<div class="chips" style="margin-bottom:8px">' + reportChips + "</div>";
    }

    if (warnings.length && errs.length === 0) {
      html += '<div class="warn-box"><b>警告</b>' + listHtml(warnings, "", "error-list") + "</div>";
    }
    if (warnings.length && errs.length) {
      html += '<div class="warn-box" style="margin-bottom:8px"><b>警告</b>' + listHtml(warnings, "", "error-list") + "</div>";
    }
    if (errs.length) {
      html += '<div class="error-box"><b>错误 / 降级</b>' + listHtml(errs, "", "error-list") + "</div>";
    }
    if (!reports.length && !warnings.length && !errs.length) {
      html += '<div class="info-box">未记录质量报告、警告或错误。</div>';
    }
    html += "</div>";
    return html;
  }

  function conclusionCard(facts) {
    const c = facts.conclusion || {};
    const j = facts.judge || {};
    const judgement = c.judgement || (j.lean ? j.lean + "（规则评分 " + (j.score === undefined ? "—" : j.score) + "）" : "暂无判断");
    const support = asList(c.support && c.support.length ? c.support : (j.basis || j.conditions));
    const risks = asList(c.risks && c.risks.length ? c.risks : j.risks);
    const conditions = asList(c.conditions && c.conditions.length ? c.conditions : j.valid_conditions);
    const refutes = asList(c.refutes && c.refutes.length ? c.refutes : j.refutes);
    let dataQuality = asList(c.data_quality);
    if (!dataQuality.length && j.data_quality_note) dataQuality = [j.data_quality_note];
    const note =
      c.note ||
      j.note ||
      "本判断来自确定性规则、统一指标与因子；评分不是未来收益概率，未经统计校准不输出成功概率。";

    return (
      '<div class="conclusion">' +
      "<h3>当前判断</h3>" +
      '<div class="judgement">' + esc(judgement) + "</div>" +
      '<p class="sub">规则引擎输出，用于研究核对，不是买卖指令，也不是未来收益预测。</p>' +
      '<div class="conclusion-grid">' +
      '<div class="conclusion-block"><h4>支持依据</h4>' + listHtml(support, "未给出支持依据") + "</div>" +
      '<div class="conclusion-block"><h4>风险因素</h4>' + listHtml(risks, "未识别到额外风险因素（不代表无风险）") + "</div>" +
      '<div class="conclusion-block"><h4>成立条件</h4>' + listHtml(conditions, "未给出成立条件") + "</div>" +
      '<div class="conclusion-block"><h4>可能推翻判断的反证</h4>' + listHtml(refutes, "未给出反证条件") + "</div>" +
      '<div class="conclusion-block wide"><h4>数据质量提示</h4>' + listHtml(dataQuality, "无数据质量提示") + "</div>" +
      "</div>" +
      '<div class="note-line">口径：' + esc(note) + "</div>" +
      "</div>"
    );
  }

  // ------------------------------------------------------------------
  // 页面片段
  // ------------------------------------------------------------------

  function renderQuoteBlock(facts) {
    const meta = facts.meta || {};
    const typ = meta.typ || "";
    const target = facts.target || {};
    const q = target.quote || {};
    const kline = target.kline || [];
    const last = kline.length ? kline[kline.length - 1] : {};
    const ind = target.indicators || {};
    const name = meta.title || meta.name || q.name || meta.code || "—";
    const spec = targetSpec(meta);
    const typeLabel = TYPE_LABEL[typ] || typ || "对象";
    const code = meta.code || "";
    const price = q.price !== undefined && q.price !== null ? q.price : (ind.last !== undefined && ind.last !== null ? ind.last : last.close);
    const change = q.pct !== undefined && q.pct !== null ? q.pct : last.pct;
    const klineMeta = target.kline_meta || {};
    const stamp = facts.stamp || {};

    let quoteHtml = "";
    if (typ === "portfolio") {
      const portfolio = facts.portfolio || {};
      quoteHtml = '<p class="sub">持仓组合：' + (portfolio.rows ? portfolio.rows.length : 0) +
        ' 只 ETF；组合级结论与逐只持仓分析分开查看。请以逐只统一分析结果为主，不据此编造组合评分。</p>';
    } else if (typ === "market") {
      quoteHtml = '<p class="sub">市场总览对象：这里展示统一规则引擎对大盘的判断；指数与市场温度明细请见左侧“市场总览”。</p>';
    } else if (isNum(price)) {
      quoteHtml =
        '<div class="price"><span class="big">' + esc(num(price, 3)) + "</span>" +
        '<span class="pct ' + changeCls(change) + '">' +
        (isNum(change) ? signedPct(change, 2) : "—") + "</span>" +
        (isNum(target.premium) ? '<span class="chip chip-warn">ETF 溢价 ' + esc(num(target.premium, 2)) + "%</span>" : "") +
        "</div>";
    } else {
      quoteHtml = '<div class="info-box">未获取到当前价格；K 线可能不足或缓存缺失。</div>';
    }

    const chips = [];
    if (code) chips.push('<span class="chip">' + esc(code) + "</span>");
    if (typeLabel) chips.push('<span class="chip chip-info">' + esc(typeLabel) + "</span>");
    if (meta.depth) chips.push('<span class="chip">' + esc(DEPTH_LABEL[meta.depth] || meta.depth) + "</span>");
    if (meta.horizon) chips.push('<span class="chip">持有期 ' + esc(meta.horizon) + " 日</span>");
    if (kline.length) chips.push('<span class="chip">K线 ' + kline.length + " 根</span>");
    if (klineMeta.adjustment) chips.push('<span class="chip">复权 ' + esc(klineMeta.adjustment) + "</span>");
    if (klineMeta.source) chips.push('<span class="chip">源 ' + esc(klineMeta.source) + "</span>");
    if (stamp.asof) chips.push('<span class="chip">截至 ' + esc(stamp.asof) + "</span>");

    const actions = [];
    if (spec && (typ === "etf" || typ === "stock" || typ === "idx")) {
      actions.push('<button type="button" class="btn btn-ghost btn-small" data-action="open-indicators" data-target="' + esc(spec) + '" data-depth="' + esc(meta.depth || "quick") + '">技术指标图</button>');
      actions.push('<button type="button" class="btn btn-ghost btn-small" data-action="open-factors" data-target="' + esc(spec) + '" data-depth="' + esc(meta.depth || "quick") + '">多因子详情</button>');
      actions.push('<button type="button" class="btn btn-ghost btn-small" data-action="open-regime" data-target="' + esc(spec) + '" data-depth="' + esc(meta.depth || "quick") + '">市场环境详情</button>');
    }

    return (
      '<div class="card card-tight">' +
      '<div class="card-head"><div><h3>' + esc(name) +
      ' <span class="muted">' + esc(spec || typeLabel) + "</span></h3>" +
      '<p class="sub">统一分析链：compose.collect → judge / factors / regime；缺失不补 0，结论不是未来收益概率。</p></div>' +
      '<div class="chips">' + chips.join("") + "</div></div>" +
      quoteHtml +
      (actions.length ? '<div class="toolbar" style="margin-bottom:0">' + actions.join("") + "</div>" : "") +
      "</div>"
    );
  }

  function marketTempSummary(market) {
    const temp = market && market.temperature;
    if (!temp) {
      return '<div class="info-box">暂无市场温度快照（snapshot 表为空）。可先用 CLI `desk.py archive` 归档；本页不提供归档操作。</div>';
    }
    const label = market.label || temp.label || "—";
    const cards = [
      { label: "温度分", value: num(temp.score, 1) + " / 100", hint: "情绪分：涨跌比+涨跌停+成交额+主力" },
      { label: "上涨占比", value: pct(temp.up_ratio, 1), hint: "上涨家数 / 有效样本" },
      { label: "涨跌家数", value: num(temp.up, 0) + " / " + num(temp.down, 0), hint: "平盘 " + num(temp.flat, 0) + " 家" },
      { label: "涨停 / 跌停", value: num(temp.limit_up, 0) + " / " + num(temp.limit_down, 0), hint: "快照口径" },
      { label: "成交额", value: isNum(temp.total_amount) ? num(temp.total_amount, 0) + " 亿" : "—", hint: "库内口径" },
      { label: "主力净流入", value: isNum(temp.main_inflow) ? signed(temp.main_inflow, 1) + " 亿" : "—", hint: "库内口径" },
      { label: "涨幅样本缺失", value: num(temp.missing && temp.missing.pct, 0), hint: "不补 0" },
      { label: "成交额缺失", value: num(temp.missing && temp.missing.amount, 0), hint: "不补 0" },
    ];
    const missing = temp.missing || {};
    const missingBits = [];
    Object.keys(missing).forEach((key) => {
      if (Number(missing[key]) > 0) missingBits.push(key + "=" + missing[key]);
    });
    return (
      '<div class="card card-tight">' +
      '<div class="card-head"><div><h3>市场温度 <span class="chip chip-info">' + esc(label) + "</span></h3>" +
      '<p class="sub">历史快照统计，不是未来收益概率；日期 ' + esc(temp.date || "—") + "</p></div>" +
      '<div class="chips">' + (market.amount_est !== undefined && market.amount_est !== null
        ? '<span class="chip chip-warn">盘中折算全天成交额 ' + esc(num(market.amount_est, 1)) + " 亿</span>" : "") + "</div></div>" +
      metricsGrid(cards) +
      (missingBits.length ? '<div class="footnote">缺失维度：' + esc(missingBits.join("，")) + "（不填 0）</div>" : "") +
      "</div>"
    );
  }

  function factorsMini(factors, spec) {
    const f = factors || {};
    const cov = f.coverage || {};
    const bits = FACTOR_ORDER.map((key) => {
      const item = (f.factors || {})[key] || {};
      const name = item.name || key;
      if (!item.available) {
        return '<span class="chip chip-warn">' + esc(name) + " 缺失</span>";
      }
      return '<span class="chip ' + (Number(item.z) >= 0 ? "chip-ok" : "chip-bad") + '">' +
        esc(name) + " Z " + esc(num(item.z, 2)) + "</span>";
    }).join("");
    const missing = Array.isArray(cov.missing) ? cov.missing : [];
    const missingText = missing.slice(0, 4).map((m) => (m.name || m.factor) + "：" + (m.reason || "缺失")).join("；");
    const action = spec
      ? '<button type="button" class="btn btn-ghost btn-small" data-action="open-factors" data-target="' + esc(spec) + '">查看因子详情</button>'
      : "";
    return (
      '<div class="card card-tight">' +
      '<div class="card-head"><div><h3>五维因子</h3><p class="sub">S=Σw·Z；缺失因子不补 0，权重在可用因子间均分</p></div>' +
      '<div class="chips"><span class="chip chip-info">综合 S ' +
      (isNum(f.score) ? esc(num(f.score, 3)) : "—") + "</span>" +
      (cov.available !== undefined ? '<span class="chip">覆盖 ' + esc(cov.available) + "/" + esc(cov.total) + "</span>" : "") +
      "</div></div>" +
      '<div class="chips">' + bits + "</div>" +
      (missingText ? '<div class="footnote">缺失：' + esc(missingText) + "</div>" : "") +
      (action ? '<div class="toolbar" style="margin-bottom:0">' + action + "</div>" : "") +
      "</div>"
    );
  }

  function regimeMini(regime, spec) {
    const r = regime || {};
    const label = r.label || "—";
    const action = spec
      ? '<button type="button" class="btn btn-ghost btn-small" data-action="open-regime" data-target="' + esc(spec) + '">查看市场环境详情</button>'
      : "";
    return (
      '<div class="card card-tight">' +
      '<div class="card-head"><div><h3>市场环境 <span class="regime-badge ' + esc(regimeCls(label)) + '">' + esc(label) +
      "</span></h3><p class=\"sub\">" + esc(r.rule || "按 MA20/MA60、ADX、HV20/ATR% 的可解释规则识别。") + "</p></div>" +
      '<div class="chips">' + (r.label_name ? '<span class="chip">判定对象 ' + esc(r.label_name) + "</span>" : "") + "</div></div>" +
      listHtml(r.evidence, "", "evidence") +
      (action ? '<div class="toolbar" style="margin-bottom:0">' + action + "</div>" : "") +
      "</div>"
    );
  }

  function portfolioTable(portfolio) {
    const rows = Array.isArray(portfolio && portfolio.rows) ? portfolio.rows : [];
    if (!rows.length) return '<div class="info-box">当前分析没有可展示的持仓行。</div>';
    const body = rows.map((r) =>
      "<tr><td>" + esc(r.name || r.code) + "</td><td>" + esc(r.code) + "</td><td>" + esc(money(r.cost)) +
      "</td><td>" + esc(num(r.shares, 0)) + "</td><td>" + esc(money(r.price)) + "</td><td>" +
      esc(money(r.mv)) + "</td><td>" + esc(signedRatioPct(r.pnl_pct, 2)) + "</td></tr>"
    );
    return '<div class="card card-tight"><div class="card-head"><div><h3>持仓行</h3><p class="sub">成本、市值与浮盈来自统一 compose 输出；缺失保持 —。</p></div></div>' +
      tableHtml(["名称", "代码", "成本价", "股数", "现价", "市值", "盈亏"], body) + "</div>";
  }

  function indicatorsCard(ind) {
    const i = ind || {};
    if (!i || !Object.keys(i).length) {
      return '<div class="info-box">K 线不足，暂无技术指标摘要。</div>';
    }
    const cards = [
      { label: "最新收盘", value: num(i.last, 3) },
      { label: "日涨跌", value: signedPct(i.pct_1d, 2), cls: changeCls(i.pct_1d) },
      { label: "5日涨跌", value: signedPct(i.pct_5d, 2), cls: changeCls(i.pct_5d) },
      { label: "RSI14", value: num(i.rsi14, 1) },
      { label: "ADX14", value: num(i.adx, 1) },
      { label: "趋势", value: i.trend || "—" },
      { label: "趋势评分", value: signed(i.trend_score, 1) },
      { label: "ATR%", value: pct(i.atr_pct, 2) },
      { label: "HV20（年化）", value: pct(i.hv20, 2) },
      { label: "60日最大回撤", value: pct(i.mdd60, 2) },
      { label: "ROC20", value: signedPct(i.roc20, 2) },
      { label: "量比（5日）", value: num(i.vol_ratio, 2) },
    ];
    return (
      '<div class="card card-tight"><div class="card-head"><div><h3>技术指标摘要</h3>' +
      '<p class="sub">来自 core.indicators.summarize；缺失保持 —，不补 0。</p></div></div>' +
      metricsGrid(cards) + "</div>"
    );
  }

  function marketSnapshotCard(market) {
    return marketTempSummary(market || {});
  }

  function analysisHtml(facts) {
    const meta = facts.meta || {};
    const typ = meta.typ || "";
    const spec = targetSpec(meta);
    const parts = [];
    parts.push(renderQuoteBlock(facts));
    parts.push(conclusionCard(facts));
    if (typ === "portfolio") parts.push(portfolioTable(facts.portfolio || {}));
    if (typ === "market") parts.push(marketSnapshotCard(facts.market || {}));
    if (facts.target && facts.target.indicators && (facts.target.kline || []).length) {
      parts.push(indicatorsCard(facts.target.indicators));
    }
    if (facts.factors) parts.push(factorsMini(facts.factors, spec));
    if (facts.regime) parts.push(regimeMini(facts.regime, spec));
    parts.push(qualityCard(facts.data_quality, facts.errors));
    parts.push('<div class="footnote">快速模式只使用本地缓存与既有分析链；standard/deep 模式会读取/刷新外部数据。本页面不登记历史账本；分析链可能按数据层策略更新本地缓存。</div>');
    return parts.join("");
  }

  function factorsPageHtml(facts) {
    const meta = facts.meta || {};
    const f = facts.factors || {};
    const name = meta.name || meta.code || "—";
    const cov = f.coverage || {};
    const missing = Array.isArray(cov.missing) ? cov.missing : [];
    const scoreText = isNum(f.score) ? num(f.score, 3) : "—";
    const cards = [
      { label: "综合分 S", value: scoreText, hint: "S=Σw·Z（当前等权）" },
      { label: "可用因子", value: (cov.available === undefined ? "—" : cov.available) + " / " + (cov.total === undefined ? "—" : cov.total), hint: "缺失不补 0" },
      { label: "有效 K 线", value: num(f.n_rows, 0), hint: f.asof ? "截至 " + f.asof : "" },
      { label: "动态权重", value: "未启用", hint: "等权是默认，未经历史验证不调整" },
    ];
    const factorCards = FACTOR_ORDER.map((key) => {
      const item = (f.factors || {})[key] || {};
      const available = !!item.available;
      const z = available && isNum(item.z) ? Number(item.z) : null;
      const width = z === null ? 0 : Math.max(2, Math.min(100, Math.abs(z) / 3 * 100));
      const weight = isNum(item.weight) ? num(item.weight, 3) : "—";
      const contribution = isNum(item.contribution) ? signed(item.contribution, 3) : "—";
      const sample = item.sample || {};
      const reason = !available ? (sample.reason || "缺失") : "";
      const formula = item.formula || "";
      const direction = item.direction || "";
      const raw = isNum(item.raw) ? num(item.raw, 3) : "—";
      return (
        '<div class="factor-card' + (available ? "" : " unavailable") + '">' +
        '<div class="top"><b>' + esc(item.name || key) + "</b>" +
        '<span class="chip ' + (available ? "chip-ok" : "chip-warn") + '">' + (available ? "可用" : "缺失") + "</span></div>" +
        '<div class="z ' + (available ? (z !== null && z >= 0 ? "up" : "down") : "muted") + '">' +
        (available ? esc(signed(z, 2)) : "—") + "</div>" +
        '<div class="raw">原始值 ' + esc(raw) + " · 权重 " + esc(weight) + " · 贡献 " + esc(contribution) + "</div>" +
        '<div class="bar"><i style="width:' + num(width, 0) + '%"></i></div>' +
        '<div class="footnote" style="margin-top:8px">' + esc(formula) +
        (direction ? "；" + esc(direction) : "") + "</div>" +
        (reason ? '<div class="warn-box" style="margin-top:8px;padding:8px 10px">' + esc(reason) + "</div>" : "") +
        "</div>"
      );
    }).join("");

    const missingHtml = missing.length
      ? '<div class="warn-box"><b>缺失原因</b>' + listHtml(missing.map((m) => (m.name || m.factor) + "：" + (m.reason || "缺失")), "", "error-list") + "</div>"
      : "";

    const corr = Array.isArray(f.corr) ? f.corr : [];
    const corrRows = corr.map((c) =>
      "<tr><td>" + esc(((f.factors || {})[c.a] || {}).name || c.a) + " ↔ " +
      esc(((f.factors || {})[c.b] || {}).name || c.b) + "</td><td>" + esc(num(c.r, 3)) + "</td></tr>"
    ).join("");
    const corrHtml = corr.length
      ? tableHtml(["因子对", "Pearson r"], corrRows) +
        (Array.isArray(f.high_corr) && f.high_corr.length
          ? '<div class="warn-box" style="margin-top:8px"><b>高相关提示</b><div class="small">' +
            esc(f.high_corr.map((c) => c.a + "↔" + c.b + " r=" + c.r).join("；")) +
            "。阈值 0.8 仅是工程提示，不自动删除因子。</div></div>"
          : "")
      : '<div class="info-box">有效样本不足，暂无法计算相关性。</div>';

    return (
      '<div class="card card-tight"><div class="card-head"><div><h3>' + esc(name) +
      ' · 五维因子</h3><p class="sub">时序 Z 分、缺失因子不参与、权重在可用因子间均分；公式和缺失原因直接来自 core.factors。</p></div>' +
      '<div class="chips"><span class="chip chip-info">' + esc(f.label || "") + "</span></div></div>" +
      metricsGrid(cards) + "</div>" +
      missingHtml +
      '<div class="factor-grid">' + factorCards + "</div>" +
      '<div class="card card-tight"><div class="card-head"><div><h3>相关性与口径</h3><p class="sub">' +
      esc(f.method || "等权综合分") + "</p></div></div>" + corrHtml +
      '<div class="footnote">权重仅在没有历史校准依据时保持等权；本页面没有读取或修改动态权重。因子表保留缺失原因，不能把缺失当作 0。本页不提供未来收益概率。</div></div>' +
      qualityCard(facts.data_quality, facts.errors)
    );
  }

  function regimePageHtml(facts) {
    const meta = facts.meta || {};
    const r = facts.regime || {};
    const label = r.label || "—";
    const metrics = r.metrics || {};
    const cards = [
      { label: "收盘", value: num(metrics.close, 3) },
      { label: "MA20", value: num(metrics.ma20, 3) },
      { label: "MA60", value: num(metrics.ma60, 3) },
      { label: "ADX14", value: num(metrics.adx, 1) },
      { label: "+DI", value: num(metrics.di_plus, 1) },
      { label: "-DI", value: num(metrics.di_minus, 1) },
      { label: "HV20（年化）", value: pct(metrics.hv20, 2) },
      { label: "ATR%", value: pct(metrics.atr_pct, 2) },
    ];
    const evidence = listHtml(r.evidence, "无规则证据", "evidence");
    const name = meta.name || meta.code || "—";
    return (
      '<div class="card card-tight"><div class="card-head"><div><h3>' + esc(name) +
      ' · 市场状态</h3><p class="sub">仅用 MA/ADX/波动率可解释规则，不使用机器学习。</p></div>' +
      '<div class="chips">' + (r.label_name ? '<span class="chip">判定对象 ' + esc(r.label_name) + "</span>" : "") + "</div></div>" +
      '<div class="regime-hero"><span class="regime-badge ' + esc(regimeCls(label)) + '" style="font-size:20px;padding:9px 18px">' + esc(label) + "</span>" +
      '<div class="sub">market 的目标名称和状态标签分别来自 label_name 与 label；此处不会把它们混用。</div></div>' +
      '<div class="rule-box" style="margin-top:12px"><b>规则</b> ' + esc(r.rule || "—") + "</div>" +
      (r.evidence && r.evidence.length ? evidence : '<div class="info-box" style="margin-top:10px">无更多证据。</div>') +
      '<div style="margin-top:12px">' + metricsGrid(cards) + "</div></div>" +
      qualityCard(facts.data_quality, facts.errors)
    );
  }

  function indicatorPageHtml(data) {
    const summary = data.summary || {};
    const cards = [
      { label: "最新收盘", value: num(summary.last, 3) },
      { label: "日涨跌", value: signedPct(summary.pct_1d, 2), cls: changeCls(summary.pct_1d) },
      { label: "RSI14", value: num(summary.rsi14, 1) },
      { label: "ADX14", value: num(summary.adx, 1) },
      { label: "趋势", value: summary.trend || "—" },
      { label: "ATR%", value: pct(summary.atr_pct, 2) },
      { label: "HV20（年化）", value: pct(summary.hv20, 2) },
      { label: "60日最大回撤", value: pct(summary.mdd60, 2) },
    ];
    return (
      '<div class="card card-tight"><div class="card-head"><div><h3>' + esc(data.name || data.target || "技术指标") +
      ' · 指标序列</h3><p class="sub">MA / RSI / MACD / BOLL 全部由 core.indicators 计算；图只绘制返回值，缺失断线。</p></div>' +
      '<div class="chips"><span class="chip">' + esc(data.target || "") + "</span>" +
      '<span class="chip">K线 ' + esc(num(data.n_bars, 0)) + " 根</span>" +
      (data.kline_meta && data.kline_meta.adjustment ? '<span class="chip">复权 ' + esc(data.kline_meta.adjustment) + "</span>" : "") +
      "</div></div>" + metricsGrid(cards) + "</div>" +
      (data.errors && data.errors.length ? errorBox(asList(data.errors).join("；")) : "") +
      '<div class="card chart-card"><h3>价格、成交量与均线</h3>' +
      '<div class="legend"><span><i style="background:#d64545"></i>阳线</span><span><i style="background:#1b8a5a"></i>阴线</span>' +
      '<span><i style="background:#f2a03d"></i>MA5</span><span><i style="background:#3b82f6"></i>MA20</span>' +
      '<span><i style="background:#8b5cf6"></i>MA60</span></div>' +
      '<canvas id="tech-price"></canvas><div class="chart-meta">最近 120 根；成交量使用源成交量口径（数据库为手转股后的值）。</div></div>' +
      '<div class="card chart-card"><h3>RSI14</h3>' +
      '<div class="legend"><span><i style="background:#8b5cf6"></i>RSI14</span><span class="muted">30/70 为常用超卖/超买参考线</span></div>' +
      '<canvas id="tech-rsi" class="small-chart"></canvas></div>' +
      '<div class="card chart-card"><h3>MACD（DIF / DEA / 柱）</h3>' +
      '<div class="legend"><span><i style="background:#3b82f6"></i>DIF</span><span><i style="background:#f2a03d"></i>DEA</span>' +
      '<span><i style="background:#d64545"></i>正柱</span><span><i style="background:#1b8a5a"></i>负柱</span></div>' +
      '<canvas id="tech-macd" class="small-chart"></canvas></div>'
    );
  }

  function backtestValidationHtml(v) {
    if (!v) {
      return '<div class="info-box">未启用样本外验证（validation=none）。当前结果只包含全区间回测。</div>';
    }
    if (v.method === "time_series") {
      const segments = Array.isArray(v.segments) ? v.segments : [];
      const rows = segments.map((seg) => {
        const m = seg.metrics || {};
        const label = seg.name === "train" ? "训练" : seg.name === "validation" ? "验证" : seg.name === "test" ? "测试" : seg.name;
        return "<tr><td>" + esc(label) + "</td><td>" + esc((seg.start || "—") + " ~ " + (seg.end || "—")) +
          "</td><td>" + esc(num(seg.n_bars, 0)) + "</td><td>" + esc(signedRatioPct(m.total_return, 2)) +
          "</td><td>" + esc(signedRatioPct(m.max_drawdown, 2)) + "</td><td>" + esc(num(m.sharpe, 3)) +
          "</td><td>" + esc(num(m.trade_count, 0)) + "</td></tr>";
      }).join("");
      const ratios = v.ratios || {};
      return '<div class="card card-tight"><div class="card-head"><div><h3>时间序列样本外验证</h3>' +
        '<p class="sub">训练 / 验证 / 测试按时间顺序切分；测试集不参与参数选择。</p></div>' +
        '<div class="chips"><span class="chip">train ' + esc(num(ratios.train, 2)) + '</span><span class="chip">val ' +
        esc(num(ratios.validation, 2)) + '</span><span class="chip">test ' + esc(num(ratios.test, 2)) + "</span></div></div>" +
        tableHtml(["分段", "区间", "K线", "收益", "最大回撤", "夏普", "交易"], rows) + "</div>";
    }
    if (v.method === "walk_forward") {
      const folds = Array.isArray(v.folds) ? v.folds : [];
      const config = v.config || {};
      const agg = v.aggregate || {};
      const usingGrid = folds.some((f) => f.params && Object.keys(f.params).length > 0);
      const rows = folds.map((f) => {
        const rg = f.ranges || {};
        const tr = rg.train || {};
        const va = rg.validation || {};
        const te = rg.test || {};
        const m = f.metrics || {};
        const params = f.params || {};
        const selection = f.selection || {};
        return "<tr><td>" + esc(num(f.fold, 0)) + '</td><td class="nowrap">' +
          esc((tr.start || "—") + " ~ " + (tr.end || "—")) + '</td><td class="nowrap">' +
          esc((va.start || "—") + " ~ " + (va.end || "—")) + '</td><td class="nowrap">' +
          esc((te.start || "—") + " ~ " + (te.end || "—")) + "</td><td>" +
          esc(usingGrid
            ? "fast=" + (params.fast === undefined ? "—" : params.fast) + " slow=" + (params.slow === undefined ? "—" : params.slow)
            : "固定参数") +
          "</td><td>" + esc(usingGrid ? num(selection.best_score, 3) : "—") + "</td><td>" + esc(signedRatioPct(m.total_return, 2)) +
          "</td><td>" + esc(signedRatioPct(m.max_drawdown, 2)) + "</td><td>" + esc(num(m.trade_count, 0)) + "</td></tr>";
      }).join("");
      return '<div class="card card-tight"><div class="card-head"><div><h3>Walk-forward 样本外验证</h3>' +
        '<p class="sub">' + (usingGrid
          ? "每折只在训练+验证区间选参；测试折不参与参数优化。"
          : "未填写参数网格，各折沿用表单固定参数；测试折不参与参数优化。") +
        '不是未来收益保证。</p></div>' +
        '<div class="chips"><span class="chip">train ' + esc(num(config.train_size, 0)) + "</span>" +
        '<span class="chip">val ' + esc(num(config.validation_size, 0)) + "</span>" +
        '<span class="chip">test ' + esc(num(config.test_size, 0)) + "</span>" +
        '<span class="chip">step ' + esc(num(config.step_size, 0)) + "</span>" +
        (config.expanding ? '<span class="chip chip-info">expanding</span>' : "") + "</div></div>" +
        '<div class="metrics" style="margin-bottom:12px">' +
        metricCard({ label: "样本外折数", value: num(agg.folds, 0) }) +
        metricCard({ label: "正收益折", value: num(agg.positive_folds, 0) }) +
        metricCard({ label: "测试收益复利", value: signedRatioPct(agg.aggregate_test_return, 2) }) +
        "</div>" +
        tableHtml(["折", "训练区间", "验证区间", "测试区间", "选参", "选参分", "测试收益", "测试回撤", "测试交易"], rows, 1120) +
        '<div class="footnote">仅展示历史样本外统计；参数变化属于研究结果，不是未来收益预测。</div></div>';
    }
    return '<div class="info-box">未知验证方式。</div>';
  }

  function backtestHtml(data) {
    const result = data.result || {};
    const m = result.metrics || {};
    const metrics = [
      { label: "总收益率", value: signedRatioPct(m.total_return, 2), cls: changeCls(m.total_return), hint: "期末/期初 − 1" },
      { label: "年化收益率", value: signedRatioPct(m.annualized_return, 2), cls: changeCls(m.annualized_return), hint: "交易日年化" },
      { label: "最大回撤", value: signedRatioPct(m.max_drawdown, 2), cls: "down", hint: (m.peak_date || "—") + " → " + (m.trough_date || "—") },
      { label: "夏普比率", value: num(m.sharpe, 3), hint: "无风险利率 " + esc(num(m.risk_free_rate, 2)) + "，年化 " + esc(num(m.annual_days, 0)) + " 日" },
      { label: "年化波动率", value: ratioPct(m.annualized_volatility, 2) },
      { label: "卡玛比率", value: num(m.calmar, 3) },
      { label: "交易次数", value: num(m.trade_count, 0), hint: "闭合交易；成交笔数 " + num(m.fill_count, 0) },
      { label: "胜率", value: ratioPct(m.win_rate, 2), hint: "盈利闭合 / 闭合交易" },
      { label: "平均盈利", value: money(m.average_win) },
      { label: "平均亏损", value: money(m.average_loss) },
      { label: "盈亏比", value: num(m.profit_loss_ratio, 2) },
      { label: "换手率", value: num(m.turnover, 2), hint: "成交额 / 平均权益" },
      { label: "基准收益率", value: signedRatioPct(m.benchmark_return, 2), cls: changeCls(m.benchmark_return) },
      { label: "基准超额收益", value: signedRatioPct(m.excess_return, 2), cls: changeCls(m.excess_return) },
    ];
    const range = (result.start_date || "—") + " ~ " + (result.end_date || "—");
    const reportLink = data.report
      ? '<a class="btn btn-ghost btn-small" href="/api/reports/download?name=' + encodeURIComponent(data.report) + '" download>下载回测报告</a>'
      : "";
    const notes = [];
    if (data.note) notes.push(data.note);
    if (result.assumptions) notes.push("假设/约束：使用统一回测引擎的费用表、T+1、涨跌停、整手、成交量参与率和滑点设置；详情见回测报告或 backtest/ 文档。");

    return (
      '<div class="card card-tight"><div class="card-head"><div><h3>' + esc(data.target_name || data.target) +
      ' · 回测结果</h3><p class="sub">' + esc(data.strategy) + " · " + esc(range) + " · " + esc(data.benchmark_symbol || "无基准") + "</p></div>" +
      '<div class="chips"><span class="chip">初始资金 ' + esc(money(m.initial_cash)) + "</span>" +
      (data.report ? '<span class="chip chip-ok">已生成报告</span>' : "") + "</div></div>" +
      '<div class="chips" style="margin-bottom:12px">' +
      '<span class="chip">策略参数 ' + esc(JSON.stringify(data.params || {})) + "</span>" +
      '<span class="chip">K线 ' + esc(num(result.n_rows, 0)) + " 根</span>" +
      '<span class="chip">数据 ' + esc((result.data_start || "—") + " ~ " + (result.data_end || "—")) + "</span>" +
      "</div>" +
      metricsGrid(metrics) +
      (reportLink || notes.length ? '<div class="toolbar" style="margin-bottom:0">' + reportLink + "</div>" : "") +
      (notes.length ? '<div class="footnote">' + esc(notes.join(" ")) + "</div>" : "") +
      "</div>" +
      '<div class="card chart-card"><h3>收益曲线</h3>' +
      '<div class="legend"><span><i style="background:#2c6bff"></i>策略净值</span><span><i style="background:#9aa8bd"></i>基准</span></div>' +
      '<canvas id="bt-equity"></canvas><div class="chart-meta">初始资金标准化；历史模拟，不代表未来收益。</div></div>' +
      '<div class="card chart-card"><h3>回撤曲线</h3>' +
      '<div class="legend"><span><i style="background:#d64545"></i>回撤</span></div>' +
      '<canvas id="bt-drawdown" class="small-chart"></canvas></div>' +
      backtestValidationHtml(data.validation) +
      (Array.isArray(result.limitations) && result.limitations.length
        ? '<div class="card card-tight"><div class="card-head"><div><h3>回测局限</h3><p class="sub">必须与收益指标一起阅读。</p></div></div>' +
          listHtml(result.limitations_file || result.limitations, "", "error-list") + "</div>"
        : "")
    );
  }

  // ------------------------------------------------------------------
  // 画布：只绘制后端已算好的序列
  // ------------------------------------------------------------------

  function setupCanvas(canvas, height, minWidth) {
    if (!canvas) return null;
    const parent = canvas.parentElement;
    const width = Math.max(minWidth || 320, Math.floor((parent && parent.clientWidth) || 900));
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    canvas.style.width = "100%";
    canvas.style.height = height + "px";
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    ctx.font = "11px -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif";
    ctx.textBaseline = "middle";
    return { ctx: ctx, width: width, height: height };
  }

  function drawText(ctx, text, x, y, color, align) {
    ctx.fillStyle = color || "#8796aa";
    ctx.textAlign = align || "left";
    ctx.fillText(text, x, y);
  }

  function drawSpark(canvas, values) {
    const fit = setupCanvas(canvas, 44, 120);
    if (!fit) return;
    const ctx = fit.ctx;
    const w = fit.width;
    const h = fit.height;
    const pts = values.filter(isNum).map(Number);
    if (pts.length < 2) {
      drawText(ctx, "—", w / 2, h / 2, "#99a7b8", "center");
      return;
    }
    const min = Math.min.apply(null, pts);
    const max = Math.max.apply(null, pts);
    const span = max - min || 1;
    const color = pts[pts.length - 1] >= pts[0] ? "#d64545" : "#1b8a5a";
    const left = 2;
    const right = w - 2;
    const top = 5;
    const bottom = h - 6;
    ctx.beginPath();
    pts.forEach((v, i) => {
      const x = left + (right - left) * i / (pts.length - 1);
      const y = bottom - (bottom - top) * (v - min) / span;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.4;
    ctx.stroke();
    ctx.lineTo(right, h);
    ctx.lineTo(left, h);
    ctx.closePath();
    ctx.fillStyle = color + "12";
    ctx.fill();
  }

  function drawLine(ctx, values, xFor, yFor, color, width) {
    ctx.beginPath();
    let started = false;
    values.forEach((value, i) => {
      if (!isNum(value)) {
        started = false;
        return;
      }
      const x = xFor(i);
      const y = yFor(Number(value));
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    });
    ctx.strokeStyle = color;
    ctx.lineWidth = width || 1.5;
    ctx.stroke();
  }

  function drawYGrid(ctx, x0, x1, yFor, ticks, formatter) {
    ticks.forEach((tick) => {
      const y = yFor(tick);
      ctx.beginPath();
      ctx.moveTo(x0, y);
      ctx.lineTo(x1, y);
      ctx.strokeStyle = "#edf2f9";
      ctx.lineWidth = 1;
      ctx.stroke();
      drawText(ctx, formatter(tick), x0 - 6, y, "#8a99ad", "right");
    });
  }

  function drawXLabels(ctx, bars, xFor, y, maxLabels) {
    const count = maxLabels || 6;
    const step = Math.max(1, Math.ceil(bars.length / count));
    for (let i = 0; i < bars.length; i += step) {
      const date = bars[i] && bars[i].date ? String(bars[i].date) : "";
      drawText(ctx, date.slice(2), xFor(i), y, "#8a99ad", "center");
    }
  }

  function drawPriceChart(canvas, data) {
    const fit = setupCanvas(canvas, 340);
    if (!fit) return;
    const ctx = fit.ctx;
    const w = fit.width;
    const h = fit.height;
    const all = Array.isArray(data.kline) ? data.kline : [];
    const n = Math.min(120, all.length);
    const bars = all.slice(-n);
    const ma5 = (data.ma5 || []).slice(-n);
    const ma20 = (data.ma20 || []).slice(-n);
    const ma60 = (data.ma60 || []).slice(-n);
    if (!bars.length) {
      drawText(ctx, "无可用 K 线", w / 2, h / 2, "#8796aa", "center");
      return;
    }
    const left = 58;
    const right = w - 18;
    const top = 16;
    const bottom = h - 30;
    const volHeight = Math.min(72, Math.floor(h * 0.24));
    const priceBottom = bottom - volHeight - 12;
    const plotW = Math.max(10, right - left);
    const values = [];
    bars.forEach((b) => {
      if (isNum(b.high)) values.push(Number(b.high));
      if (isNum(b.low)) values.push(Number(b.low));
    });
    [ma5, ma20, ma60].forEach((series) => series.forEach((v) => { if (isNum(v)) values.push(Number(v)); }));
    if (!values.length) {
      drawText(ctx, "价格数据缺失", w / 2, h / 2, "#8796aa", "center");
      return;
    }
    let min = Math.min.apply(null, values);
    let max = Math.max.apply(null, values);
    const pad = (max - min) * 0.06 || Math.abs(max || 1) * 0.02;
    min -= pad;
    max += pad;
    const yFor = (v) => priceBottom - (v - min) / (max - min) * (priceBottom - top);
    const xFor = (i) => left + (i + 0.5) * plotW / bars.length;
    const ticks = [];
    for (let i = 0; i <= 4; i++) ticks.push(min + (max - min) * i / 4);
    drawYGrid(ctx, left, right, yFor, ticks, (v) => num(v, 2));

    ctx.beginPath();
    ctx.moveTo(left, priceBottom);
    ctx.lineTo(right, priceBottom);
    ctx.strokeStyle = "#dce6f4";
    ctx.lineWidth = 1;
    ctx.stroke();

    const bodyW = Math.max(2, Math.min(8, plotW / bars.length * 0.6));
    bars.forEach((b, i) => {
      if (![b.open, b.high, b.low, b.close].every(isNum)) return;
      const open = Number(b.open);
      const close = Number(b.close);
      const high = Number(b.high);
      const low = Number(b.low);
      const up = close >= open;
      const color = up ? "#d64545" : "#1b8a5a";
      const x = xFor(i);
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, yFor(high));
      ctx.lineTo(x, yFor(low));
      ctx.stroke();
      const y1 = yFor(Math.max(open, close));
      const y2 = yFor(Math.min(open, close));
      const bodyTop = Math.min(y1, y2);
      const bodyH = Math.max(1, Math.abs(y2 - y1));
      ctx.fillStyle = up ? "#d64545" : "#1b8a5a";
      ctx.fillRect(x - bodyW / 2, bodyTop, bodyW, bodyH);
    });

    drawLine(ctx, ma5, xFor, yFor, "#f2a03d", 1.3);
    drawLine(ctx, ma20, xFor, yFor, "#3b82f6", 1.4);
    drawLine(ctx, ma60, xFor, yFor, "#8b5cf6", 1.4);

    const vols = bars.map((b) => (isNum(b.vol) ? Math.max(0, Number(b.vol)) : null));
    const maxVol = Math.max.apply(null, vols.filter(isNum));
    if (maxVol > 0) {
      const volTop = priceBottom + 8;
      const volBottom = h - 26;
      bars.forEach((b, i) => {
        if (!isNum(b.vol)) return;
        const v = Math.max(0, Number(b.vol));
        const hh = (v / maxVol) * (volBottom - volTop);
        const x = xFor(i);
        ctx.fillStyle = Number(b.close) >= Number(b.open) ? "rgba(214,69,69,.33)" : "rgba(27,138,90,.33)";
        ctx.fillRect(x - bodyW / 2, volBottom - hh, bodyW, hh);
      });
    }
    drawXLabels(ctx, bars, xFor, h - 9, 6);
  }

  function drawRsiChart(canvas, data) {
    const fit = setupCanvas(canvas, 170);
    if (!fit) return;
    const ctx = fit.ctx;
    const w = fit.width;
    const h = fit.height;
    const all = Array.isArray(data.kline) ? data.kline : [];
    const n = Math.min(120, all.length);
    const bars = all.slice(-n);
    const series = (data.rsi14 || []).slice(-n);
    if (!bars.length) return;
    const left = 58;
    const right = w - 18;
    const top = 16;
    const bottom = h - 28;
    const xFor = (i) => left + (i + 0.5) * (right - left) / bars.length;
    const yFor = (v) => bottom - (v / 100) * (bottom - top);
    drawYGrid(ctx, left, right, yFor, [0, 30, 50, 70, 100], (v) => String(v));
    ctx.setLineDash([4, 4]);
    [30, 70].forEach((v) => {
      ctx.beginPath();
      ctx.moveTo(left, yFor(v));
      ctx.lineTo(right, yFor(v));
      ctx.strokeStyle = "#d8e2f0";
      ctx.lineWidth = 1;
      ctx.stroke();
    });
    ctx.setLineDash([]);
    drawLine(ctx, series, xFor, yFor, "#8b5cf6", 1.6);
    drawXLabels(ctx, bars, xFor, h - 9, 6);
  }

  function drawMacdChart(canvas, data) {
    const fit = setupCanvas(canvas, 170);
    if (!fit) return;
    const ctx = fit.ctx;
    const w = fit.width;
    const h = fit.height;
    const all = Array.isArray(data.kline) ? data.kline : [];
    const n = Math.min(120, all.length);
    const bars = all.slice(-n);
    const macd = data.macd || {};
    const dif = (macd.dif || []).slice(-n);
    const dea = (macd.dea || []).slice(-n);
    const hist = (macd.hist || []).slice(-n);
    if (!bars.length) return;
    const values = dif.concat(dea, hist).filter(isNum).map(Number);
    if (!values.length) return;
    let min = Math.min.apply(null, values);
    let max = Math.max.apply(null, values);
    const pad = (max - min) * 0.08 || 1;
    min -= pad;
    max += pad;
    const left = 58;
    const right = w - 18;
    const top = 14;
    const bottom = h - 28;
    const xFor = (i) => left + (i + 0.5) * (right - left) / bars.length;
    const yFor = (v) => bottom - (v - min) / (max - min) * (bottom - top);
    const ticks = [];
    for (let i = 0; i <= 3; i++) ticks.push(min + (max - min) * i / 3);
    drawYGrid(ctx, left, right, yFor, ticks, (v) => num(v, 2));
    const yZero = yFor(0);
    const barW = Math.max(2, Math.min(7, (right - left) / bars.length * 0.55));
    hist.forEach((v, i) => {
      if (!isNum(v)) return;
      const val = Number(v);
      const x = xFor(i);
      const y = yFor(val);
      ctx.fillStyle = val >= 0 ? "#d64545" : "#1b8a5a";
      ctx.fillRect(x - barW / 2, Math.min(y, yZero), barW, Math.max(1, Math.abs(y - yZero)));
    });
    ctx.beginPath();
    ctx.moveTo(left, yZero);
    ctx.lineTo(right, yZero);
    ctx.strokeStyle = "#dce6f4";
    ctx.lineWidth = 1;
    ctx.stroke();
    drawLine(ctx, dif, xFor, yFor, "#3b82f6", 1.4);
    drawLine(ctx, dea, xFor, yFor, "#f2a03d", 1.4);
    drawXLabels(ctx, bars, xFor, h - 9, 6);
  }

  function drawIndicators(data) {
    drawPriceChart($("#tech-price"), data);
    drawRsiChart($("#tech-rsi"), data);
    drawMacdChart($("#tech-macd"), data);
  }

  function drawEquityChart(canvas, result) {
    const fit = setupCanvas(canvas, 300);
    if (!fit) return;
    const ctx = fit.ctx;
    const w = fit.width;
    const h = fit.height;
    const eq = Array.isArray(result.equity_curve) ? result.equity_curve : [];
    const bench = Array.isArray(result.benchmark_curve) ? result.benchmark_curve : [];
    if (!eq.length) {
      drawText(ctx, "无净值曲线", w / 2, h / 2, "#8796aa", "center");
      return;
    }
    const values = eq.map((p) => Number(p.equity)).filter(isNum);
    bench.forEach((p) => { if (isNum(p.equity)) values.push(Number(p.equity)); });
    let min = Math.min.apply(null, values);
    let max = Math.max.apply(null, values);
    const pad = (max - min) * 0.08 || Math.abs(max || 1) * 0.02;
    min -= pad;
    max += pad;
    const left = 68;
    const right = w - 18;
    const top = 14;
    const bottom = h - 28;
    const xFor = (i) => left + (eq.length <= 1 ? 0 : i * (right - left) / (eq.length - 1));
    const yFor = (v) => bottom - (v - min) / (max - min) * (bottom - top);
    const ticks = [];
    for (let i = 0; i <= 4; i++) ticks.push(min + (max - min) * i / 4);
    drawYGrid(ctx, left, right, yFor, ticks, (v) => sizeNumber(v));
    drawLine(ctx, eq.map((p) => p.equity), xFor, yFor, "#2c6bff", 1.8);
    if (bench.length) {
      drawLine(ctx, bench.map((p) => p.equity), xFor, yFor, "#9aa8bd", 1.2);
    }
    ctx.beginPath();
    ctx.moveTo(left, bottom);
    ctx.lineTo(right, bottom);
    ctx.strokeStyle = "#dce6f4";
    ctx.lineWidth = 1;
    ctx.stroke();
    drawXLabels(ctx, eq, xFor, h - 9, 6);
  }

  function sizeNumber(v) {
    if (!isNum(v)) return "—";
    const n = Number(v);
    if (Math.abs(n) >= 100000000) return num(n / 100000000, 2) + "亿";
    if (Math.abs(n) >= 10000) return num(n / 10000, 2) + "万";
    return num(n, 0);
  }

  function drawDrawdownChart(canvas, result) {
    const fit = setupCanvas(canvas, 170);
    if (!fit) return;
    const ctx = fit.ctx;
    const w = fit.width;
    const h = fit.height;
    const pts = Array.isArray(result.drawdown_curve) ? result.drawdown_curve : [];
    if (!pts.length) return;
    const values = pts.map((p) => Number(p.drawdown) * 100).filter(isNum);
    const min = Math.min.apply(null, values.concat([0]));
    const max = 0;
    const left = 58;
    const right = w - 18;
    const top = 14;
    const bottom = h - 28;
    const xFor = (i) => left + (pts.length <= 1 ? 0 : i * (right - left) / (pts.length - 1));
    const yFor = (v) => bottom - (v - min) / ((max - min) || 1) * (bottom - top);
    const ticks = [min, min / 2, 0];
    drawYGrid(ctx, left, right, yFor, ticks, (v) => num(v, 1) + "%");
    ctx.beginPath();
    pts.forEach((p, i) => {
      const v = Number(p.drawdown) * 100;
      if (i === 0) ctx.moveTo(xFor(i), yFor(0));
      ctx.lineTo(xFor(i), yFor(isNum(v) ? v : 0));
    });
    ctx.lineTo(xFor(pts.length - 1), yFor(0));
    ctx.closePath();
    ctx.fillStyle = "rgba(214,69,69,.14)";
    ctx.fill();
    ctx.beginPath();
    let started = false;
    pts.forEach((p, i) => {
      const v = Number(p.drawdown) * 100;
      if (!isNum(v)) { started = false; return; }
      if (!started) { ctx.moveTo(xFor(i), yFor(v)); started = true; }
      else ctx.lineTo(xFor(i), yFor(v));
    });
    ctx.strokeStyle = "#d64545";
    ctx.lineWidth = 1.5;
    ctx.stroke();
    drawXLabels(ctx, pts, xFor, h - 9, 6);
  }

  function drawBacktest(_result) {
    const data = state.lastBacktest;
    if (!data) return;
    drawEquityChart($("#bt-equity"), data.result || {});
    drawDrawdownChart($("#bt-drawdown"), data.result || {});
  }

  // ------------------------------------------------------------------
  // 视图渲染
  // ------------------------------------------------------------------

  function renderOverview(data) {
    const out = $("#overview-output");
    const market = data.market || {};
    const temp = market.temperature || null;
    const indices = Array.isArray(market.indices) ? market.indices : [];
    const parts = [];

    parts.push(marketTempSummary(market));
    if (temp) {
      // marketTempSummary 内部已用当前 market 的 temperature 与 label 生成完整卡。
    }

    let indexHtml = '<div class="card card-tight"><div class="card-head"><div><h3>宽基指数</h3>' +
      '<p class="sub">指数来自统一市场编排；卡内走势只绘制缓存收盘价。</p></div>' +
      '<div class="chips"><span class="chip">' + esc(DEPTH_LABEL["quick"] || "quick") + "</span></div></div>";
    if (!indices.length) {
      indexHtml += '<div class="info-box">本次没有返回指数行；可能未配置或缓存不足。</div>';
    } else {
      indexHtml += '<div class="index-grid">';
      indices.forEach((row) => {
        const code = row.code || "";
        const name = row.name || (row.quote && row.quote.name) || code || "—";
        const q = row.quote || {};
        const kline = Array.isArray(row.kline) ? row.kline : [];
        const last = kline.length ? kline[kline.length - 1] : {};
        const ind = row.indicators || {};
        const price = isNum(q.price) ? q.price : (isNum(ind.last) ? ind.last : last.close);
        const change = isNum(q.pct) ? q.pct : last.pct;
        const spec = code ? "idx:" + code : "";
        indexHtml +=
          '<div class="index-card"><div class="name"><b>' + esc(name) + '</b><span class="code">' + esc(code) + "</span></div>" +
          '<div class="last"><strong>' + esc(num(price, 2)) + '</strong><span class="' + changeCls(change) + '">' +
          (isNum(change) ? signedPct(change, 2) : "—") + "</span></div>" +
          '<canvas data-spark="' + esc(code) + '"></canvas>' +
          '<div class="foot"><span>RSI ' + esc(num(ind.rsi14, 1)) + ' · ADX ' + esc(num(ind.adx, 1)) + "</span>" +
          '<span>' + esc(ind.trend || "指标不足") + "</span></div>" +
          '<div class="toolbar" style="margin:8px 0 0">' +
          (spec ? '<button type="button" class="btn btn-ghost btn-small" data-action="open-analysis" data-target="' + esc(spec) + '" data-depth="quick">分析</button>' +
            '<button type="button" class="btn btn-ghost btn-small" data-action="open-indicators" data-target="' + esc(spec) + '" data-depth="quick">技术图</button>' : "") +
          "</div></div>";
      });
      indexHtml += "</div>";
    }
    indexHtml += "</div>";
    parts.push(indexHtml);

    if (data.factors) parts.push(factorsMini(data.factors, "market"));
    if (data.regime) parts.push(regimeMini(data.regime, "market"));
    parts.push(qualityCard(data.data_quality, data.errors));
    parts.push('<div class="footnote">市场总览来自快速缓存口径；指数与市场温度缺失会明确显示。请勿将条件评分当作未来收益概率。快捷操作请使用左侧“自选股”“持仓分析”“策略回测”。</div>');

    out.innerHTML = parts.join("");
    drawOverviewSparks();
  }

  function drawOverviewSparks() {
    const data = state.overview;
    if (!data) return;
    const indices = (data.market || {}).indices || [];
    $$("#overview-output canvas[data-spark]").forEach((canvas) => {
      const code = canvas.dataset.spark;
      const row = indices.find((r) => r.code === code);
      const closes = row ? (row.kline || []).map((b) => b.close) : [];
      drawSpark(canvas, closes);
    });
  }

  function renderSearch(data) {
    const out = $("#search-results");
    const items = Array.isArray(data.items) ? data.items : [];
    const query = data.query || state.searchQuery || "";
    if (!items.length) {
      out.innerHTML = '<div class="empty">没有匹配“' + esc(query) + '”的本地条目。输入 6 位代码可直接分析；本页不会因为搜索而联网。</div>';
      return;
    }
    const html = items.map((item) => {
      const target = item.target || "";
      const name = item.name || item.code || "—";
      const typeLabel = TYPE_LABEL[item.typ] || item.typ || "";
      const known = item.known !== false;
      const chips = [];
      chips.push('<span class="chip chip-info">' + esc(typeLabel) + "</span>");
      if (item.code) chips.push('<span class="chip">' + esc(item.code) + "</span>");
      if (item.source) chips.push('<span class="chip">' + esc(SOURCE_LABEL[item.source] || item.source) + "</span>");
      if (item.theme) chips.push('<span class="chip">' + esc(item.theme) + "</span>");
      if (!known) chips.push('<span class="chip chip-warn">本地未收录</span>');
      const add = (item.typ === "etf" || item.typ === "stock") && item.code && target
        ? '<button type="button" class="btn btn-ghost btn-small" data-action="add-watch" data-typ="' + esc(item.typ) + '" data-code="' + esc(item.code) + '" data-name="' + esc(known ? name : "") + '">加入自选</button>'
        : "";
      return (
        '<div class="card card-tight"><div class="card-head"><div><h3>' + esc(name) + '</h3><p class="sub">' +
        esc(target || "") + '</p></div><div class="chips">' + chips.join("") + "</div></div>" +
        '<div class="toolbar" style="margin-bottom:0">' +
        (target ? '<button type="button" class="btn btn-primary btn-small" data-action="open-analysis" data-target="' + esc(target) + '" data-depth="quick">分析</button>' : "") +
        (target && item.typ !== "market" && item.typ !== "portfolio"
          ? '<button type="button" class="btn btn-ghost btn-small" data-action="open-indicators" data-target="' + esc(target) + '" data-depth="quick">技术图</button>' : "") +
        add + "</div></div>"
      );
    }).join("");
    out.innerHTML = '<div class="chips" style="margin-bottom:2px"><span class="chip">' + items.length + " 条结果</span><span class=\"chip\">" + esc(query) + "</span></div>" + html;
  }

  function renderWatchlist(data) {
    const out = $("#watchlist-output");
    const d = data || state.watchlist || { etf: [], stock: [], source: "—" };
    const makeColumn = (type, title) => {
      const items = Array.isArray(d[type]) ? d[type] : [];
      const body = items.length
        ? items.map((item) => {
            const spec = item.target || (type + ":" + item.code);
            return '<div class="item"><div class="who"><b>' + esc(item.name || item.code) + "</b><small>" +
              esc(item.code) + (item.theme ? " · " + esc(item.theme) : "") + "</small></div>" +
              '<div class="report-actions">' +
              '<button type="button" class="btn btn-ghost btn-small" data-action="open-analysis" data-target="' + esc(spec) + '" data-depth="quick">分析</button>' +
              '<button type="button" class="btn btn-ghost btn-small" data-action="open-indicators" data-target="' + esc(spec) + '" data-depth="quick">技术图</button>' +
              '<button type="button" class="btn btn-danger btn-small" data-action="remove-watch" data-typ="' + esc(type) + '" data-code="' + esc(item.code) + '">移除</button>' +
              "</div></div>";
          }).join("")
        : '<div class="empty">暂无' + esc(title) + "自选。</div>";
      return '<div class="watch-card"><h3>' + esc(title) + "（" + items.length + "）</h3>" + body + "</div>";
    };
    const compare = d.compare && typeof d.compare === "object" ? Object.keys(d.compare) : [];
    out.innerHTML =
      '<div class="card card-tight"><div class="card-head"><div><h3>自选配置</h3>' +
      '<p class="sub">来源 ' + esc(d.source || "—") + "；修改保存到 config.json，不写行情数据库。</p></div>" +
      '<div class="chips"><span class="chip chip-info">可编辑</span>' +
      (compare.length ? '<span class="chip">对比配置 ' + compare.length + " 组</span>" : "") + "</div></div>" +
      '<div class="watch-columns">' + makeColumn("etf", "ETF") + makeColumn("stock", "股票") + "</div></div>";
  }

  function renderPortfolio(data) {
    const out = $("#portfolio-output");
    const d = data || state.portfolio || { positions: [], source: "—", n: 0 };
    const positions = Array.isArray(d.positions) ? d.positions : [];
    if (!positions.length) {
      out.innerHTML =
        '<div class="card card-tight"><div class="card-head"><div><h3>持仓配置</h3>' +
        '<p class="sub">来源 ' + esc(d.source || "—") + "；当前未配置持仓。</p></div></div>" +
        '<div class="info-box">暂无持仓。可在下方添加 ETF 成本价与股数；只保存到 config.json，不创建账本记录。</div></div>';
      return;
    }
    const totalCost = positions.reduce((sum, p) => sum + (isNum(p.cost) && isNum(p.shares) ? Number(p.cost) * Number(p.shares) : 0), 0);
    const rows = positions.map((p) =>
      '<div class="position"><div class="main"><b>' + esc(p.name || p.code) + "</b> " +
      '<span class="chip">' + esc(p.code) + "</span>" +
      "<small>目标 " + esc(p.target || "") + " · 成本 " + esc(money(p.cost)) + " × " + esc(num(p.shares, 0)) + " 股</small></div>" +
      '<div class="numbers"><span>成本市值 ' + esc(money(isNum(p.cost) && isNum(p.shares) ? Number(p.cost) * Number(p.shares) : null)) + "</span><br>" +
      '<button type="button" class="btn btn-danger btn-small" data-action="remove-portfolio" data-code="' + esc(p.code) + '">移除</button></div></div>'
    ).join("");
    out.innerHTML =
      '<div class="card card-tight"><div class="card-head"><div><h3>持仓配置</h3>' +
      '<p class="sub">来源 ' + esc(d.source || "—") + " · 阶段3 ETF 持仓口径；没有实时盈亏时显示成本市值。</p></div>" +
      '<div class="chips"><span class="chip">' + positions.length + ' 只</span><span class="chip">合计成本市值 ' +
      esc(money(totalCost)) + "</span></div></div>" + rows + "</div>";
  }

  function renderReports() {
    const out = $("#reports-list");
    const list = Array.isArray(state.reports) ? state.reports : [];
    if (!list.length) {
      out.innerHTML = '<div class="empty">reports/ 目录暂无报告。可在回测时勾选“生成 docx 报告”，或从 CLI 生成后刷新。</div>';
      return;
    }
    out.innerHTML = list.map((item) => {
      const name = item.name || "";
      const url = "/api/reports/download?name=" + encodeURIComponent(name);
      return '<div class="report-item"><div class="who"><b>' + esc(name) + "</b><small>" +
        esc(item.ext || "") + " · " + esc(sizeText(item.size)) + " · " + esc(item.mtime || "") +
        '</small></div><div class="report-actions">' +
        '<button type="button" class="btn btn-ghost btn-small" data-action="preview-report" data-name="' + esc(name) + '">预览</button>' +
        '<a class="btn btn-ghost btn-small" href="' + url + '" download>下载</a>' +
        "</div></div>";
    }).join("");
  }

  // ------------------------------------------------------------------
  // 视图加载
  // ------------------------------------------------------------------

  async function loadOverview(force) {
    const out = $("#overview-output");
    if (state.overview && !force) {
      renderOverview(state.overview);
      return;
    }
    out.innerHTML = loadingBox("正在汇总市场宽基、温度与因子…");
    try {
      const data = await apiGet("/api/overview", { depth: "quick" });
      state.overview = data;
      renderOverview(data);
    } catch (err) {
      out.innerHTML = errorBox(err.message);
      toast(err.message, "bad");
    }
  }

  async function loadHealth() {
    const el = $("#health");
    try {
      const data = await apiGet("/api/health");
      state.health = data;
      el.textContent = "已连接 · 阶段 " + (data.stage || 7) + " · 报告 " + (data.reports || 0);
      el.className = "pill pill-ok";
      el.title = "配置来源 " + (data.config_source || "—") + "，服务时间 " + (data.time || "—");
    } catch (err) {
      el.textContent = "服务未连接";
      el.className = "pill pill-bad";
      el.title = err.message;
    }
  }

  async function loadWatchlist(force) {
    const out = $("#watchlist-output");
    if (state.watchlist && !force) {
      renderWatchlist(state.watchlist);
      return;
    }
    out.innerHTML = loadingBox("读取自选…");
    try {
      state.watchlist = await apiGet("/api/watchlist");
      renderWatchlist(state.watchlist);
    } catch (err) {
      out.innerHTML = errorBox(err.message);
      toast(err.message, "bad");
    }
  }

  async function loadPortfolio(force) {
    const out = $("#portfolio-output");
    if (state.portfolio && !force) {
      renderPortfolio(state.portfolio);
      return;
    }
    out.innerHTML = loadingBox("读取持仓…");
    try {
      state.portfolio = await apiGet("/api/portfolio");
      renderPortfolio(state.portfolio);
    } catch (err) {
      out.innerHTML = errorBox(err.message);
      toast(err.message, "bad");
    }
  }

  async function loadReports(force) {
    const out = $("#reports-list");
    if (state.reports && !force) {
      renderReports();
      return;
    }
    out.innerHTML = loadingBox("读取 reports/…");
    try {
      const data = await apiGet("/api/reports");
      state.reports = Array.isArray(data.items) ? data.items : [];
      renderReports();
      const preview = $("#report-preview");
      if (preview) preview.textContent = "点击左侧“预览”。";
      const meta = $("#report-preview-meta");
      if (meta) meta.textContent = "";
      const title = $("#report-preview-title");
      if (title) title.textContent = "报告预览";
    } catch (err) {
      out.innerHTML = errorBox(err.message);
      toast(err.message, "bad");
    }
  }

  // ------------------------------------------------------------------
  // 视图切换与表单操作
  // ------------------------------------------------------------------

  const LAZY_LOADERS = {
    overview: () => loadOverview(false),
    watchlist: () => loadWatchlist(false),
    portfolio: () => loadPortfolio(false),
    reports: () => loadReports(false),
  };

  function showView(name) {
    if (!LAZY_LOADERS[name] && !Object.values(VIEW_FORM).some((id) => id === (VIEW_FORM[name] || ""))) {
      if (["search", "analysis", "indicators", "factors", "regime", "backtest"].indexOf(name) === -1) return;
    }
    state.view = name;
    $$("#nav [data-view]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === name);
    });
    $$("section.view").forEach((section) => {
      section.hidden = section.dataset.view !== name;
    });
    if (LAZY_LOADERS[name]) LAZY_LOADERS[name]();
  }

  function openTargetView(view, target, depth) {
    const formId = VIEW_FORM[view];
    if (!formId) return;
    const form = document.getElementById(formId);
    if (!form) return;
    setField(form, "target", target);
    setField(form, "depth", depth || "quick");
    if (view === "analysis") setField(form, "horizon", "5");
    showView(view);
    form.requestSubmit();
  }

  function renderAnalysisInto(out, facts) {
    try {
      out.innerHTML = analysisHtml(facts);
    } catch (err) {
      out.innerHTML = errorBox("渲染分析结果失败：" + err.message);
      toast("渲染分析结果失败", "bad");
    }
  }

  async function submitAnalysis(form, button) {
    const target = field(form, "target") ? String(field(form, "target").value || "").trim() : "";
    const depth = field(form, "depth") ? String(field(form, "depth").value || "quick") : "quick";
    const horizon = field(form, "horizon") ? String(field(form, "horizon").value || "") : "";
    if (!target) {
      toast("请输入标的", "bad");
      return;
    }
    const out = $("#analysis-output");
    await withBusy(button, async () => {
      out.innerHTML = loadingBox("正在调用统一分析链：" + target + "…");
      try {
        const facts = await getAnalysis(target, depth, horizon);
        renderAnalysisInto(out, facts);
      } catch (err) {
        out.innerHTML = errorBox(err.message);
        toast(err.message, "bad");
      }
    });
  }

  async function submitIndicator(form, button) {
    const target = field(form, "target") ? String(field(form, "target").value || "").trim() : "";
    const depth = field(form, "depth") ? String(field(form, "depth").value || "quick") : "quick";
    if (!target) {
      toast("请输入标的", "bad");
      return;
    }
    const out = $("#indicator-output");
    await withBusy(button, async () => {
      out.innerHTML = loadingBox("正在读取技术指标序列：" + target + "…");
      try {
        const data = await getIndicatorSeries(target, depth);
        state.lastIndicator = data;
        out.innerHTML = indicatorPageHtml(data);
        drawIndicators(data);
      } catch (err) {
        out.innerHTML = errorBox(err.message);
        toast(err.message, "bad");
      }
    });
  }

  async function submitFactor(form, button) {
    const target = field(form, "target") ? String(field(form, "target").value || "").trim() : "";
    const depth = field(form, "depth") ? String(field(form, "depth").value || "quick") : "quick";
    if (!target) {
      toast("请输入标的", "bad");
      return;
    }
    const out = $("#factor-output");
    await withBusy(button, async () => {
      out.innerHTML = loadingBox("正在计算五维因子：" + target + "…");
      try {
        const facts = await getAnalysis(target, depth, "");
        out.innerHTML = factorsPageHtml(facts);
      } catch (err) {
        out.innerHTML = errorBox(err.message);
        toast(err.message, "bad");
      }
    });
  }

  async function submitRegime(form, button) {
    const target = field(form, "target") ? String(field(form, "target").value || "").trim() : "";
    const depth = field(form, "depth") ? String(field(form, "depth").value || "quick") : "quick";
    if (!target) {
      toast("请输入标的", "bad");
      return;
    }
    const out = $("#regime-output");
    await withBusy(button, async () => {
      out.innerHTML = loadingBox("正在识别市场状态：" + target + "…");
      try {
        const facts = await getAnalysis(target, depth, "");
        out.innerHTML = regimePageHtml(facts);
      } catch (err) {
        out.innerHTML = errorBox(err.message);
        toast(err.message, "bad");
      }
    });
  }

  async function submitSearch(form, button) {
    const input = $("#search-q");
    const query = input ? input.value.trim() : "";
    if (!query) {
      toast("请输入关键词或代码", "bad");
      return;
    }
    const out = $("#search-results");
    state.searchQuery = query;
    await withBusy(button, async () => {
      out.innerHTML = loadingBox("搜索本地自选与缓存…");
      try {
        const data = await apiGet("/api/search", { q: query, limit: 24 });
        renderSearch(data);
      } catch (err) {
        out.innerHTML = errorBox(err.message);
        toast(err.message, "bad");
      }
    });
  }

  async function addWatch(typ, code, name, button) {
    await withBusy(button, async () => {
      try {
        const data = await apiPost("/api/watchlist", { action: "add", typ: typ, code: code, name: name || "" });
        state.watchlist = data;
        invalidateAnalysisCache();
        if (state.view === "watchlist") renderWatchlist(state.watchlist);
        toast("已加入自选", "ok");
      } catch (err) {
        toast(err.message, "bad");
      }
    });
  }

  async function removeWatch(typ, code, button) {
    await withBusy(button, async () => {
      try {
        const data = await apiPost("/api/watchlist", { action: "remove", typ: typ, code: code });
        state.watchlist = data;
        invalidateAnalysisCache();
        renderWatchlist(state.watchlist);
        toast("已从自选移除", "ok");
      } catch (err) {
        toast(err.message, "bad");
      }
    });
  }

  async function submitWatchForm(form, button) {
    const typ = field(form, "typ") ? String(field(form, "typ").value || "etf") : "etf";
    const code = field(form, "code") ? String(field(form, "code").value || "").trim() : "";
    const name = field(form, "name") ? String(field(form, "name").value || "").trim() : "";
    if (!/^\d{6}$/.test(code)) {
      toast("请输入 6 位 ETF / 股票代码", "bad");
      return;
    }
    await withBusy(button, async () => {
      try {
        const data = await apiPost("/api/watchlist", { action: "add", typ: typ, code: code, name: name || "" });
        state.watchlist = data;
        invalidateAnalysisCache();
        renderWatchlist(state.watchlist);
        if (field(form, "code")) setField(form, "code", "");
        if (field(form, "name")) setField(form, "name", "");
        toast("自选已保存", "ok");
      } catch (err) {
        toast(err.message, "bad");
      }
    });
  }

  async function submitPortfolioForm(form, button) {
    const code = field(form, "code") ? String(field(form, "code").value || "").trim() : "";
    const cost = numberOrNull(field(form, "cost") ? field(form, "cost").value : "");
    const shares = numberOrNull(field(form, "shares") ? field(form, "shares").value : "");
    const name = field(form, "name") ? String(field(form, "name").value || "").trim() : "";
    if (!/^\d{6}$/.test(code)) {
      toast("请输入 6 位 ETF 代码", "bad");
      return;
    }
    if (cost === null || shares === null) {
      toast("请输入成本价与持有股数", "bad");
      return;
    }
    await withBusy(button, async () => {
      try {
        const data = await apiPost("/api/portfolio", { action: "add", code: code, cost: cost, shares: shares, name: name || "" });
        state.portfolio = data;
        invalidateAnalysisCache();
        renderPortfolio(state.portfolio);
        const analysis = $("#portfolio-analysis");
        if (analysis) analysis.innerHTML = "";
        if (field(form, "code")) setField(form, "code", "");
        if (field(form, "cost")) setField(form, "cost", "");
        if (field(form, "shares")) setField(form, "shares", "");
        if (field(form, "name")) setField(form, "name", "");
        toast("持仓已保存", "ok");
      } catch (err) {
        toast(err.message, "bad");
      }
    });
  }

  async function removePortfolio(code, button) {
    await withBusy(button, async () => {
      try {
        const data = await apiPost("/api/portfolio", { action: "remove", code: code });
        state.portfolio = data;
        invalidateAnalysisCache();
        renderPortfolio(state.portfolio);
        const analysis = $("#portfolio-analysis");
        if (analysis) analysis.innerHTML = "";
        toast("持仓已移除", "ok");
      } catch (err) {
        toast(err.message, "bad");
      }
    });
  }

  async function analyzePortfolio(button) {
    const data = state.portfolio || (await loadPortfolio(false));
    const positions = data && Array.isArray(data.positions) ? data.positions : [];
    const out = $("#portfolio-analysis");
    if (!positions.length) {
      out.innerHTML = infoBox("暂无持仓，先在上方添加 ETF，或通过 config.json 配置组合。");
      return;
    }
    await withBusy(button, async () => {
      out.innerHTML = loadingBox("逐只调用统一分析链（compose.collect），共 " + positions.length + " 只…");
      const cards = [];
      for (const position of positions) {
        try {
          const facts = await getAnalysis(position.target, "quick", "5");
          cards.push(analysisHtml(facts));
        } catch (err) {
          cards.push('<div class="error-box"><b>' + esc(position.name || position.code) + "</b><div>" + esc(err.message) + "</div></div>");
        }
      }
      out.innerHTML = infoBox("以下为逐只持仓的统一分析结果；组合级评分不在 Web 层自造，历史账本仍以 CLI 的 review/calibrate 为准。") + cards.join("");
    });
  }

  async function submitBacktest(form, button) {
    const payload = {
      target: field(form, "target") ? String(field(form, "target").value || "").trim() : "",
      strategy: field(form, "strategy") ? String(field(form, "strategy").value || "ma_cross") : "ma_cross",
      fast: numberOrNull(field(form, "fast") ? field(form, "fast").value : ""),
      slow: numberOrNull(field(form, "slow") ? field(form, "slow").value : ""),
      n: numberOrNull(field(form, "n") ? field(form, "n").value : ""),
      initial_cash: numberOrNull(field(form, "initial_cash") ? field(form, "initial_cash").value : ""),
      slippage_bps: numberOrNull(field(form, "slippage_bps") ? field(form, "slippage_bps").value : ""),
      benchmark: field(form, "benchmark") ? String(field(form, "benchmark").value || "").trim() : "idx:sh000300",
      validation: field(form, "validation") ? String(field(form, "validation").value || "none") : "none",
      optimize: field(form, "optimize") ? !!field(form, "optimize").checked : false,
      train_ratio: numberOrNull(field(form, "train_ratio") ? field(form, "train_ratio").value : ""),
      val_ratio: numberOrNull(field(form, "val_ratio") ? field(form, "val_ratio").value : ""),
      train_size: numberOrNull(field(form, "train_size") ? field(form, "train_size").value : ""),
      test_size: numberOrNull(field(form, "test_size") ? field(form, "test_size").value : ""),
      validation_size: numberOrNull(field(form, "validation_size") ? field(form, "validation_size").value : ""),
      step_size: numberOrNull(field(form, "step_size") ? field(form, "step_size").value : ""),
      expanding: field(form, "expanding") ? !!field(form, "expanding").checked : false,
      metric: field(form, "metric") ? String(field(form, "metric").value || "sharpe") : "sharpe",
      fast_grid: field(form, "fast_grid") ? String(field(form, "fast_grid").value || "") : "",
      slow_grid: field(form, "slow_grid") ? String(field(form, "slow_grid").value || "") : "",
      start: field(form, "start") ? String(field(form, "start").value || "") : "",
      end: field(form, "end") ? String(field(form, "end").value || "") : "",
      name: field(form, "name") ? String(field(form, "name").value || "") : "",
      save_report: field(form, "save_report") ? !!field(form, "save_report").checked : false,
    };
    if (!payload.target) {
      toast("请输入回测标的", "bad");
      return;
    }
    const out = $("#backtest-output");
    await withBusy(button, async () => {
      out.innerHTML = loadingBox("正在运行统一回测引擎，读取本地 K 线并计算样本外结果…");
      try {
        const data = await apiPost("/api/backtest", payload);
        state.lastBacktest = data;
        if (payload.save_report) {
          state.reports = null;
          loadHealth();
        }
        out.innerHTML = backtestHtml(data);
        drawBacktest(data.result);
      } catch (err) {
        out.innerHTML = errorBox(err.message);
        toast(err.message, "bad");
      }
    });
  }

  async function previewReport(name, button) {
    const pre = $("#report-preview");
    const title = $("#report-preview-title");
    const meta = $("#report-preview-meta");
    await withBusy(button, async () => {
      if (pre) pre.textContent = "加载中…";
      try {
        const data = await apiGet("/api/reports/preview", { name: name });
        if (title) title.textContent = data.name || name;
        if (meta) {
          const item = (state.reports || []).find((r) => r.name === name);
          meta.textContent = (data.kind || "") + (item ? " · " + item.mtime : "");
        }
        if (pre) pre.textContent = (data.preview || "（空预览）") + (data.truncated ? "\n\n…（预览已截断，下载文件查看完整内容）" : "");
      } catch (err) {
        if (pre) pre.textContent = "预览失败：" + err.message;
        toast(err.message, "bad");
      }
    });
  }

  // ------------------------------------------------------------------
  // 事件
  // ------------------------------------------------------------------

  async function handleAction(event) {
    const el = event.target.closest("[data-action]");
    if (!el) return;
    const action = el.dataset.action;
    try {
      if (action === "open-analysis" || action === "open-indicators" || action === "open-factors" || action === "open-regime") {
        const view = action === "open-analysis" ? "analysis" : action === "open-indicators" ? "indicators" : action === "open-factors" ? "factors" : "regime";
        openTargetView(view, el.dataset.target || "", el.dataset.depth || "quick");
        return;
      }
      if (action === "add-watch") {
        await addWatch(el.dataset.typ || "", el.dataset.code || "", el.dataset.name || "", el);
        return;
      }
      if (action === "remove-watch") {
        await removeWatch(el.dataset.typ || "", el.dataset.code || "", el);
        return;
      }
      if (action === "remove-portfolio") {
        await removePortfolio(el.dataset.code || "", el);
        return;
      }
      if (action === "preview-report") {
        await previewReport(el.dataset.name || "", el);
        return;
      }
    } catch (err) {
      toast(err.message || "操作失败", "bad");
    }
  }

  function bindEvents() {
    $("#nav").addEventListener("click", (event) => {
      const btn = event.target.closest("[data-view]");
      if (btn) showView(btn.dataset.view);
    });

    $("#overview-refresh").addEventListener("click", (event) => {
      withBusy(event.currentTarget, () => loadOverview(true));
    });
    $("#reports-refresh").addEventListener("click", (event) => {
      withBusy(event.currentTarget, () => loadReports(true));
    });
    $("#portfolio-analyze").addEventListener("click", (event) => {
      analyzePortfolio(event.currentTarget);
    });

    const forms = [
      ["search-form", (form, button) => submitSearch(form, button)],
      ["analysis-form", (form, button) => submitAnalysis(form, button)],
      ["indicator-form", (form, button) => submitIndicator(form, button)],
      ["factor-form", (form, button) => submitFactor(form, button)],
      ["regime-form", (form, button) => submitRegime(form, button)],
      ["watch-form", (form, button) => submitWatchForm(form, button)],
      ["portfolio-form", (form, button) => submitPortfolioForm(form, button)],
      ["backtest-form", (form, button) => submitBacktest(form, button)],
    ];
    forms.forEach(([id, handler]) => {
      const form = document.getElementById(id);
      if (!form) return;
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        const button = event.submitter || form.querySelector('button[type="submit"]');
        handler(form, button);
      });
    });

    document.addEventListener("click", (event) => {
      void handleAction(event);
    });

    let resizeTimer = null;
    window.addEventListener("resize", () => {
      window.clearTimeout(resizeTimer);
      resizeTimer = window.setTimeout(() => {
        if (state.view === "indicators" && state.lastIndicator) drawIndicators(state.lastIndicator);
        if (state.view === "backtest" && state.lastBacktest) drawBacktest(state.lastBacktest.result);
        if (state.view === "overview" && state.overview) drawOverviewSparks();
      }, 180);
    });

    // 搜索框回车直接走表单提交；其余交给原生表单。
  }

  function init() {
    bindEvents();
    loadHealth();
    showView("overview");
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
