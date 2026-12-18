/* 趋势模型页面渲染 */
(function () {
  var DATA = window.TREND_MODEL_DATA;
  var container = document.getElementById('data-status');
  if (!DATA || !DATA.indices) {
    container.innerHTML = '<div class="error">数据未加载。请先运行 <code>python 趋势模型/fetch_trend.py</code> 生成数据文件。</div>';
    return;
  }

  var ORDER = ['上证50', '沪深300', '中证500', '中证1000', '中证全指'];
  var COLORS = {
    t: '#d32f2f',
    delta: '#1565c0',
    rankTrend: '#5c6bc0',
    rankRot: '#ef9a9a',
    close: '#78909c',
    ma3: '#ffb300',
    ma12: '#8d6e63'
  };
  var REGIME_COLORS = {
    '主升期': '#e53935',
    '分歧期': '#fb8c00',
    '蓄势期': '#1e88e5',
    '下行期': '#43a047'
  };
  var REGIME_AREA = {
    '主升期': 'rgba(229,57,53,0.07)',
    '分歧期': 'rgba(251,140,0,0.08)',
    '蓄势期': 'rgba(30,136,229,0.07)',
    '下行期': 'rgba(67,160,71,0.07)'
  };

  function isNum(v) {
    return v !== null && v !== undefined && !isNaN(v);
  }

  function fmt(v, d) {
    return isNum(v) ? Number(v).toFixed(d) : '—';
  }

  function pct(v, d) {
    return isNum(v) ? (v * 100).toFixed(d) + '%' : '—';
  }

  function signClass(v) {
    if (!isNum(v)) return 'flat';
    if (v > 0) return 'pos';
    if (v < 0) return 'neg';
    return 'flat';
  }

  function regimeOf(t, d) {
    if (!isNum(t) || !isNum(d)) return null;
    if (t > 0 && d > 0) return '主升期';
    if (t > 0 && d <= 0) return '分歧期';
    if (t <= 0 && d > 0) return '蓄势期';
    return '下行期';
  }

  function regimePill(regime) {
    if (!regime) return '<span class="regime-pill none">数据不足</span>';
    return '<span class="regime-pill ' + regime + '">' + regime + '</span>';
  }

  function blockByName(name) {
    if (name === '中证全指') return DATA.market;
    return DATA.indices ? DATA.indices[name] : null;
  }

  /* ---------------- 顶部状态 ---------------- */
  function renderStatus() {
    var latestMonth = DATA.latest_month || '—';
    var curMonth = DATA.current_month || '—';
    var html = '<div class="model-banner" style="border-left-color:#2e7d32;">' +
      '<div class="banner-row">' +
      '<span><b>数据更新至：</b>' + (DATA.latest_date || '—') + '</span>' +
      '<span><b>官方月度信号：</b>' + latestMonth + '（已完成月份）</span>' +
      '<span><b>当月估算：</b>' + curMonth + '（截至最新交易日）</span>' +
      '<span><b>生成时间：</b>' + (DATA.generated_at || '—') + '</span>' +
      '</div></div>';
    container.innerHTML = html;
  }

  /* ---------------- 四张指数卡片 ---------------- */
  function renderSummary() {
    var html = '';
    ORDER.forEach(function (name, i) {
      var b = blockByName(name);
      if (!b) return;
      var lat = b.latest || {};
      var est = b.estimate;
      var reg = lat.regime || regimeOf(lat.T, lat.Delta);
      var rtWidth = isNum(lat.rank_trend) ? Math.max(0, Math.min(100, lat.rank_trend * 100)) : 0;
      var rrWidth = isNum(lat.rank_rotation) ? Math.max(0, Math.min(100, lat.rank_rotation * 100)) : 0;
      html += '<div class="summary-card" data-regime="' + (reg || '') + '" data-target="chart-' + i + '" style="cursor:pointer;">' +
        '<div class="summary-head">' +
        '<div><span class="name">' + name + '</span><span class="code">' + (b.code || '') + '</span></div>' +
        regimePill(reg) +
        '</div>' +
        '<div class="metric-row">' +
        '<div class="metric-box"><div class="label">T（趋势强弱）</div>' +
        '<div class="value ' + signClass(lat.T) + '">' + fmt(lat.T, 3) + '</div></div>' +
        '<div class="metric-box"><div class="label">Delta（边际变化）</div>' +
        '<div class="value ' + signClass(lat.Delta) + '">' + fmt(lat.Delta, 3) + '</div></div>' +
        '</div>' +
        '<div class="summary-meta">' +
        '截至 <b>' + (lat.month || '—') + '</b> · 收盘 <b>' + fmt(lat.close, 2) + '</b><br>' +
        '3M/12M 均线偏离 <b>' + pct(lat.dev, 2) + '</b>' +
        '</div>' +
        '<div class="rank-bars">' +
        '<div class="rank-bar-row"><span class="bar-label">趋势分位</span>' +
        '<span class="rank-bar-track"><span class="rank-bar-fill trend" style="width:' + rtWidth + '%;display:block;"></span></span>' +
        '<span class="bar-val">' + fmt(lat.rank_trend, 3) + '</span></div>' +
        '<div class="rank-bar-row"><span class="bar-label">轮动分位</span>' +
        '<span class="rank-bar-track"><span class="rank-bar-fill rotation" style="width:' + rrWidth + '%;display:block;"></span></span>' +
        '<span class="bar-val">' + fmt(lat.rank_rotation, 3) + '</span></div>' +
        '</div>';
      if (est) {
        html += '<div class="estimate-line"><b>' + est.month.slice(5) + '月估算</b>（含当月行业轮动估算）：' +
          'T ' + fmt(est.T, 3) + ' · Delta ' + fmt(est.Delta, 3) + ' · ' + (est.regime || '—') + '</div>';
      }
      html += '</div>';
    });
    var grid = document.getElementById('summary-grid');
    grid.innerHTML = html;
    Array.prototype.forEach.call(grid.querySelectorAll('.summary-card'), function (card) {
      card.addEventListener('click', function () {
        var el = document.getElementById(card.getAttribute('data-target'));
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    });
  }

  /* ---------------- 最新月度表 ---------------- */
  function renderTable() {
    var rows = '';
    ORDER.forEach(function (name) {
      var b = blockByName(name);
      if (!b) return;
      var lat = b.latest || {};
      var est = b.estimate;
      var reg = lat.regime || regimeOf(lat.T, lat.Delta);
      rows += '<tr>' +
        '<td class="left">' + name + '</td>' +
        '<td>' + (lat.month || '—') + '</td>' +
        '<td class="num">' + fmt(lat.close, 2) + '</td>' +
        '<td class="num">' + pct(lat.dev, 2) + '</td>' +
        '<td class="num">' + fmt(lat.rank_trend, 3) + '</td>' +
        '<td class="num">' + fmt(lat.rank_rotation, 3) + '</td>' +
        '<td class="num ' + signClass(lat.T) + '">' + fmt(lat.T, 3) + '</td>' +
        '<td class="num ' + signClass(lat.Delta) + '">' + fmt(lat.Delta, 3) + '</td>' +
        '<td>' + regimePill(reg) + '</td>' +
        '<td class="num">' + (est ? fmt(est.T, 3) + ' / ' + fmt(est.Delta, 3) + ' · ' + (est.regime || '—') : '—') + '</td>' +
        '</tr>';
    });
    document.getElementById('summary-table').innerHTML =
      '<table class="data-table">' +
      '<tr><th>指数</th><th>月份</th><th>收盘</th><th>3M/12M偏离</th><th>rank_trend</th><th>rank_rotation</th>' +
      '<th>T</th><th>Delta</th><th>阶段</th><th>当月估算 T / Delta</th></tr>' + rows + '</table>';
    document.getElementById('table-month').textContent = '（截至 ' + (DATA.latest_month || '—') + '）';
  }

  /* ---------------- 指数图表 ---------------- */
  function sliceFromFirstValid(block, key) {
    var start = 0;
    for (var i = 0; i < block[key].length; i++) {
      if (isNum(block[key][i])) { start = i; break; }
    }
    return start;
  }

  function buildRegimeAreas(dates, T, Delta) {
    var areas = [];
    var runs = [];
    var cur = null;
    for (var i = 0; i < dates.length; i++) {
      var reg = regimeOf(T[i], Delta[i]);
      if (reg === null) {
        if (cur) { cur.end = i - 1; runs.push(cur); cur = null; }
        continue;
      }
      if (cur && cur.regime === reg) {
        cur.end = i;
      } else {
        if (cur) runs.push(cur);
        cur = { regime: reg, start: i, end: i };
      }
    }
    if (cur) runs.push(cur);
    runs.forEach(function (r) {
      areas.push([
        { xAxis: dates[r.start], itemStyle: { color: REGIME_AREA[r.regime] || 'rgba(0,0,0,0.04)' } },
        { xAxis: dates[r.end] }
      ]);
    });
    return areas;
  }

  function renderIndexChart(name, idx, block) {
    var wrap = document.createElement('div');
    wrap.className = 'chart-card';
    wrap.innerHTML = '<h3>' + name + ' <span style="font-size:0.78rem;color:#999;font-weight:400;" id="range-' + idx + '"></span></h3>' +
      '<div id="chart-' + idx + '" class="chart-container trend-chart"></div>' +
      '<div class="sub-note" id="note-' + idx + '"></div>';
    document.getElementById('charts').appendChild(wrap);

    // 从指数最早可得月份开始展示(价格/均线尽量覆盖更长历史), T/Delta 在数据满足后自然出现
    var start = 0;
    var dates = block.dates.slice(start);
    var close = block.close.slice(start);
    var ma3 = block.ma3.slice(start);
    var ma12 = block.ma12.slice(start);
    var dev = block.dev.slice(start);
    var rankTrend = block.rank_trend.slice(start);
    var rankRot = block.rank_rotation.slice(start);
    var T = block.T.slice(start);
    var Delta = block.Delta.slice(start);

    var lat = block.latest || {};
    document.getElementById('range-' + idx).textContent =
      dates.length ? '（' + dates[0] + ' ~ ' + dates[dates.length - 1] + '）' : '';
    var note = '最新 ' + (lat.month || '—') + '：T=' + fmt(lat.T, 3) + '，Delta=' + fmt(lat.Delta, 3) +
      '，' + (lat.regime || '—') + '；背景底色表示所处周期阶段（主升/分歧/蓄势/下行）。T/Delta 自数据满足滚动窗口要求后开始显示。';
    if (block.estimate) {
      note += ' 当月估算（' + block.estimate.month + '）：T=' + fmt(block.estimate.T, 3) +
        '，Delta=' + fmt(block.estimate.Delta, 3) + '。';
    }
    document.getElementById('note-' + idx).textContent = note;

    var chart = echarts.init(document.getElementById('chart-' + idx));
    var legendData = ['T', 'Delta', '趋势分位 rank_trend', '轮动分位 rank_rotation', '收盘价', 'MA3', 'MA12'];
    var option = {
      animation: false,
      legend: {
        data: legendData,
        top: 4,
        type: 'scroll',
        textStyle: { fontSize: 11 },
        itemWidth: 16,
        itemHeight: 9
      },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross' },
        formatter: function (params) {
          var i = params[0].dataIndex;
          var reg = regimeOf(T[i], Delta[i]);
          var s = '<b>' + dates[i] + '</b>' + (reg ? ' <span style="color:' + REGIME_COLORS[reg] + ';font-weight:600;">' + reg + '</span>' : '') + '<br>';
          s += '收盘 ' + fmt(close[i], 2) + ' · MA3 ' + fmt(ma3[i], 2) + ' · MA12 ' + fmt(ma12[i], 2) + '<br>';
          s += '3M/12M 偏离 ' + pct(dev[i], 2) + '<br>';
          s += 'T <b>' + fmt(T[i], 4) + '</b> · Delta <b>' + fmt(Delta[i], 4) + '</b><br>';
          s += 'rank_trend ' + fmt(rankTrend[i], 4) + ' · rank_rotation ' + fmt(rankRot[i], 4);
          return s;
        }
      },
      axisPointer: { link: [{ xAxisIndex: 'all' }] },
      grid: [
        { left: 62, right: 56, top: 46, height: '35%' },
        { left: 62, right: 56, top: '50%', height: '15%' },
        { left: 62, right: 56, top: '70%', height: '19%' }
      ],
      dataZoom: [
        { type: 'inside', xAxisIndex: [0, 1, 2], start: 0, end: 100 },
        { type: 'slider', xAxisIndex: [0, 1, 2], height: 16, bottom: 6 }
      ],
      xAxis: [
        {
          type: 'category', gridIndex: 0, data: dates, boundaryGap: false,
          axisLabel: { show: false }, axisTick: { show: false }, axisLine: { lineStyle: { color: '#ccc' } }
        },
        {
          type: 'category', gridIndex: 1, data: dates, boundaryGap: false,
          axisLabel: { show: false }, axisTick: { show: false }, axisLine: { lineStyle: { color: '#ccc' } }
        },
        {
          type: 'category', gridIndex: 2, data: dates, boundaryGap: false,
          axisLabel: { fontSize: 10, hideOverlap: true, formatter: function (v) { return v; } },
          axisTick: { alignWithLabel: true }
        }
      ],
      yAxis: [
        {
          type: 'value', gridIndex: 0, name: 'T / Delta', nameTextStyle: { fontSize: 11 },
          axisLabel: { fontSize: 10 }, splitLine: { lineStyle: { color: '#eef0f5' } }, scale: true
        },
        {
          type: 'value', gridIndex: 1, name: '分位', nameTextStyle: { fontSize: 10 },
          min: 0, max: 1, interval: 0.5, axisLabel: { fontSize: 10 },
          splitLine: { lineStyle: { color: '#eef0f5' } }
        },
        {
          type: 'value', gridIndex: 2, name: '点位', nameTextStyle: { fontSize: 11 },
          axisLabel: { fontSize: 10, formatter: function (v) { return v.toFixed(0); } },
          splitLine: { lineStyle: { color: '#eef0f5' } }, scale: true
        }
      ],
      series: [
        {
          name: 'T', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: T,
          lineStyle: { color: COLORS.t, width: 2 }, itemStyle: { color: COLORS.t }, showSymbol: false,
          markLine: {
            silent: true, symbol: 'none',
            lineStyle: { color: '#9e9e9e', type: 'dashed', width: 1 },
            label: { show: false },
            data: [{ yAxis: 0 }]
          },
          markArea: {
            silent: true,
            data: buildRegimeAreas(dates, T, Delta)
          }
        },
        {
          name: 'Delta', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: Delta,
          lineStyle: { color: COLORS.delta, width: 2 }, itemStyle: { color: COLORS.delta }, showSymbol: false
        },
        {
          name: '趋势分位 rank_trend', type: 'line', xAxisIndex: 1, yAxisIndex: 1, data: rankTrend,
          lineStyle: { color: COLORS.rankTrend, width: 1.5 }, itemStyle: { color: COLORS.rankTrend }, showSymbol: false,
          markLine: {
            silent: true, symbol: 'none',
            lineStyle: { color: '#9e9e9e', type: 'dashed', width: 1 },
            label: { show: false },
            data: [{ yAxis: 0.5 }]
          }
        },
        {
          name: '轮动分位 rank_rotation', type: 'line', xAxisIndex: 1, yAxisIndex: 1, data: rankRot,
          lineStyle: { color: COLORS.rankRot, width: 1.5 }, itemStyle: { color: COLORS.rankRot }, showSymbol: false
        },
        {
          name: '收盘价', type: 'line', xAxisIndex: 2, yAxisIndex: 2, data: close,
          lineStyle: { color: COLORS.close, width: 1.5 }, itemStyle: { color: COLORS.close }, showSymbol: false
        },
        {
          name: 'MA3', type: 'line', xAxisIndex: 2, yAxisIndex: 2, data: ma3,
          lineStyle: { color: COLORS.ma3, width: 1.3 }, itemStyle: { color: COLORS.ma3 }, showSymbol: false
        },
        {
          name: 'MA12', type: 'line', xAxisIndex: 2, yAxisIndex: 2, data: ma12,
          lineStyle: { color: COLORS.ma12, width: 1.3, type: 'dashed' }, itemStyle: { color: COLORS.ma12 }, showSymbol: false
        }
      ]
    };
    chart.setOption(option);
    window.addEventListener('resize', function () { chart.resize(); });
  }

  /* ---------------- 行业轮动图 ---------------- */
  function renderRotationChart() {
    var r = DATA.rotation;
    if (!r || !r.dates) return;
    // 从 36 月轮动速度有效起点前保留原始月度柱，便于观察
    var start = 0;
    for (var i = 0; i < r.dates.length; i++) {
      if (isNum(r.speed[i]) || isNum(r.rank_rotation[i])) { start = Math.max(0, i - 36); break; }
    }
    var dates = r.dates.slice(start);
    var raw = r.raw ? r.raw.slice(start) : [];
    var speed = r.speed.slice(start);
    var rankRot = r.rank_rotation.slice(start);

    var chart = echarts.init(document.getElementById('rotation-chart'));
    var option = {
      animation: false,
      legend: {
        data: ['月度排名变化之和', '36个月滚动均值', 'rank_rotation'],
        top: 4, textStyle: { fontSize: 11 }, itemWidth: 16, itemHeight: 9
      },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross' },
        formatter: function (params) {
          var i = params[0].dataIndex;
          return '<b>' + dates[i] + '</b><br>' +
            '月度排名变化之和 ' + fmt(raw[i], 0) + '<br>' +
            '36个月滚动均值 ' + fmt(speed[i], 1) + '<br>' +
            'rank_rotation <b>' + fmt(rankRot[i], 4) + '</b>';
        }
      },
      grid: { left: 58, right: 58, top: 46, bottom: 58 },
      dataZoom: [
        { type: 'inside', start: 0, end: 100 },
        { type: 'slider', height: 16, bottom: 8 }
      ],
      xAxis: {
        type: 'category', data: dates,
        axisLabel: { fontSize: 10, hideOverlap: true },
        axisTick: { alignWithLabel: true }
      },
      yAxis: [
        {
          type: 'value', name: '排名变化 / 36月均值', nameTextStyle: { fontSize: 10 },
          axisLabel: { fontSize: 10 }, splitLine: { lineStyle: { color: '#eef0f5' } }
        },
        {
          type: 'value', name: 'rank_rotation', nameTextStyle: { fontSize: 10 },
          min: 0, max: 1, interval: 0.25, axisLabel: { fontSize: 10 },
          splitLine: { show: false }
        }
      ],
      series: [
        {
          name: '月度排名变化之和', type: 'bar', data: raw,
          itemStyle: { color: 'rgba(239,154,154,0.45)' }, barMaxWidth: 8
        },
        {
          name: '36个月滚动均值', type: 'line', data: speed,
          lineStyle: { color: '#e53935', width: 2 }, itemStyle: { color: '#e53935' }, showSymbol: false
        },
        {
          name: 'rank_rotation', type: 'line', yAxisIndex: 1, data: rankRot,
          lineStyle: { color: '#3949ab', width: 2 }, itemStyle: { color: '#3949ab' }, showSymbol: false
        }
      ]
    };
    chart.setOption(option);
    window.addEventListener('resize', function () { chart.resize(); });
  }

  /* ---------------- 校验表 ---------------- */
  function renderVerifyTable() {
    var v = DATA.verification || {};
    var keys = Object.keys(v).sort();
    if (!keys.length) return;
    var rows = '';
    keys.forEach(function (k) {
      var x = v[k];
      rows += '<tr><td>' + k + '</td><td class="num ' + signClass(x.T) + '">' + fmt(x.T, 4) + '</td>' +
        '<td class="num ' + signClass(x.Delta) + '">' + fmt(x.Delta, 4) + '</td>' +
        '<td>' + regimePill(x.regime) + '</td></tr>';
    });
    document.getElementById('verify-table').innerHTML =
      '<table class="data-table">' +
      '<tr><th>中证全指月份</th><th>T</th><th>Delta</th><th>阶段</th></tr>' + rows + '</table>';
  }

  /* ---------------- 四象限后收益统计 ---------------- */
  var STATS = window.QUADRANT_STATS;
  var STATS_HORIZON = 3;

  function fmtStatPct(v, signed) {
    if (!isNum(v)) return '—';
    var s = Number(v).toFixed(2) + '%';
    if (signed && v > 0) s = '+' + s;
    return s;
  }

  function renderQuadrantStats(horizon) {
    var wrap = document.getElementById('quadrant-stats-table');
    if (!wrap) return;
    if (!STATS || !STATS.rows || !STATS.rows.length) {
      wrap.innerHTML = '<div class="sub-note">统计数据未生成，请运行 <code>python 趋势模型/analyze_trend.py</code>。</div>';
      return;
    }
    STATS_HORIZON = horizon || STATS_HORIZON;
    var tabs = document.querySelectorAll('#horizon-tabs button');
    Array.prototype.forEach.call(tabs, function (btn) {
      btn.classList.toggle('active', Number(btn.getAttribute('data-horizon')) === STATS_HORIZON);
    });
    var map = {};
    STATS.rows.forEach(function (r) {
      if (r.pos && r.pos !== '全部') return;
      if (r.horizon === STATS_HORIZON) map[r.name + '|' + r.regime] = r;
    });
    var html = '<table class="data-table stats-table">' +
      '<thead><tr><th>指数</th><th>阶段</th><th>样本数</th><th>平均收益</th><th>中位数</th>' +
      '<th>胜率</th><th>负收益时平均跌幅</th><th>10%分位</th><th>平均最大回撤</th><th>最差最大回撤</th></tr></thead><tbody>';
    STATS.indices.forEach(function (name) {
      var present = STATS.order.filter(function (reg) { return !!map[name + '|' + reg]; });
      present.forEach(function (reg, j) {
        var r = map[name + '|' + reg];
        html += '<tr' + (j === 0 ? ' class="group-start"' : '') + '>';
        if (j === 0) {
          html += '<td class="left" rowspan="' + present.length + '">' + name + '</td>';
        }
        html += '<td>' + regimePill(reg) + '</td>' +
          '<td class="num" title="样本区间 ' + (r.range || '—') + '">' + r.n + '</td>' +
          '<td class="num ' + signClass(r.mean) + '">' + fmtStatPct(r.mean, true) + '</td>' +
          '<td class="num ' + signClass(r.median) + '">' + fmtStatPct(r.median, true) + '</td>' +
          '<td class="num">' + (isNum(r.win) ? Number(r.win).toFixed(1) + '%' : '—') + '</td>' +
          '<td class="num ' + signClass(r.neg_mean) + '">' + fmtStatPct(r.neg_mean, true) + '</td>' +
          '<td class="num ' + signClass(r.p10) + '">' + fmtStatPct(r.p10, true) + '</td>' +
          '<td class="num ' + signClass(r.avg_mdd) + '">' + fmtStatPct(r.avg_mdd, true) + '</td>' +
          '<td class="num ' + signClass(r.worst_mdd) + '">' + fmtStatPct(r.worst_mdd, true) + '</td>' +
          '</tr>';
      });
    });
    html += '</tbody></table>';
    wrap.innerHTML = html;
  }

  /* ---------------- 顶底位置 × 四象限统计 ---------------- */
  var TB_INDEX = '上证50';
  var TB_HORIZON = 3;

  function setActiveTab(containerId, attr, value) {
    var box = document.getElementById(containerId);
    if (!box) return;
    Array.prototype.forEach.call(box.querySelectorAll('button'), function (btn) {
      btn.classList.toggle('active', String(btn.getAttribute(attr)) === String(value));
    });
  }

  function renderTopBottomStats(indexName, horizon) {
    var wrap = document.getElementById('topbot-stats-table');
    if (!wrap) return;
    if (!STATS || !STATS.rows || !STATS.rows.length) {
      wrap.innerHTML = '<div class="sub-note">统计数据未生成，请运行 <code>python 趋势模型/analyze_trend.py</code>。</div>';
      return;
    }
    TB_INDEX = indexName || TB_INDEX;
    TB_HORIZON = horizon || TB_HORIZON;
    setActiveTab('topbot-index-tabs', 'data-index', TB_INDEX);
    setActiveTab('topbot-horizon-tabs', 'data-horizon', TB_HORIZON);

    var map = {};
    STATS.rows.forEach(function (r) {
      if (r.pos === '全部' || !r.pos) return;
      if (r.name === TB_INDEX && r.horizon === TB_HORIZON) map[r.pos + '|' + r.regime] = r;
    });
    var positions = (STATS.pos_order || ['全部', '顶部', '中部', '底部']).filter(function (p) { return p !== '全部'; });

    var html = '<table class="data-table stats-table">' +
      '<thead><tr><th>位置</th><th>阶段</th><th>样本数</th><th>平均收益</th><th>中位数</th>' +
      '<th>胜率</th><th>负收益时平均跌幅</th><th>10%分位</th><th>平均最大回撤</th><th>最差最大回撤</th></tr></thead><tbody>';
    positions.forEach(function (pos) {
      STATS.order.forEach(function (reg, j) {
        var r = map[pos + '|' + reg];
        var n = r ? r.n : 0;
        var low = !r || n < 10;
        var classes = [];
        if (j === 0) classes.push('group-start');
        if (low) classes.push('low-sample');
        html += '<tr' + (classes.length ? ' class="' + classes.join(' ') + '"' : '') + '>';
        if (j === 0) {
          html += '<td class="pos-cell" rowspan="' + STATS.order.length + '">' + pos + '</td>';
        }
        html += '<td>' + regimePill(reg) + '</td>';
        if (!r) {
          html += '<td class="num">0</td>' + '<td class="num">—</td>'.repeat(7);
        } else {
          html += '<td class="num" title="样本区间 ' + (r.range || '—') + (low ? '；样本数 < 10，仅供参考' : '') + '">' + r.n + '</td>' +
            '<td class="num ' + signClass(r.mean) + '">' + fmtStatPct(r.mean, true) + '</td>' +
            '<td class="num ' + signClass(r.median) + '">' + fmtStatPct(r.median, true) + '</td>' +
            '<td class="num">' + (isNum(r.win) ? Number(r.win).toFixed(1) + '%' : '—') + '</td>' +
            '<td class="num ' + signClass(r.neg_mean) + '">' + fmtStatPct(r.neg_mean, true) + '</td>' +
            '<td class="num ' + signClass(r.p10) + '">' + fmtStatPct(r.p10, true) + '</td>' +
            '<td class="num ' + signClass(r.avg_mdd) + '">' + fmtStatPct(r.avg_mdd, true) + '</td>' +
            '<td class="num ' + signClass(r.worst_mdd) + '">' + fmtStatPct(r.worst_mdd, true) + '</td>';
        }
        html += '</tr>';
      });
    });
    html += '</tbody></table>';
    wrap.innerHTML = html;
  }

  /* ---------------- 数据来源 ---------------- */
  function renderSource() {
    var p = DATA.params || {};
    var notes = DATA.method_notes || {};
    document.getElementById('data-source').innerHTML =
      '模型: ' + (notes.T || '') + '；' + (notes.Delta || '') +
      ' | 参数: 均线 ' + p.ma_short + '/' + p.ma_long + ' 月, 分位窗口 ' + p.pct_window +
      ' 月(最少 ' + p.pct_min_periods + ' 月), 轮动平滑 ' + p.rotation_smooth +
      ' 月, Delta ' + p.delta_short + '/' + p.delta_long + ' 月' +
      ' | 行业口径: ' + (notes.industry_proxy || '') +
      ' | 数据更新: ' + (DATA.generated_at || '');
  }

  renderStatus();
  renderSummary();
  renderTable();
  ORDER.forEach(function (name, i) {
    var b = blockByName(name);
    if (b) renderIndexChart(name, i, b);
  });
  renderRotationChart();
  renderQuadrantStats(3);
  var tabBox = document.getElementById('horizon-tabs');
  if (tabBox) {
    tabBox.addEventListener('click', function (e) {
      var btn = e.target && e.target.closest ? e.target.closest('button[data-horizon]') : null;
      if (!btn) return;
      renderQuadrantStats(Number(btn.getAttribute('data-horizon')));
    });
  }
  renderTopBottomStats('上证50', 3);
  var tbIndexBox = document.getElementById('topbot-index-tabs');
  if (tbIndexBox) {
    tbIndexBox.addEventListener('click', function (e) {
      var btn = e.target && e.target.closest ? e.target.closest('button[data-index]') : null;
      if (!btn) return;
      renderTopBottomStats(btn.getAttribute('data-index'), TB_HORIZON);
    });
  }
  var tbHorizonBox = document.getElementById('topbot-horizon-tabs');
  if (tbHorizonBox) {
    tbHorizonBox.addEventListener('click', function (e) {
      var btn = e.target && e.target.closest ? e.target.closest('button[data-horizon]') : null;
      if (!btn) return;
      renderTopBottomStats(TB_INDEX, Number(btn.getAttribute('data-horizon')));
    });
  }
  renderVerifyTable();
  renderSource();
})();
