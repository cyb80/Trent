/* 价差查看：输入两个标的，计算并展示 A - B 的价差走势 */
(function () {
  'use strict';

  var INTERVAL_LABEL = {
    day: '日线',
    '1m': '1分钟线',
    '5m': '5分钟线',
    '10m': '10分钟线',
    '30m': '30分钟线',
    '60m': '60分钟线'
  };

  var KIND_LABEL = {
    stock: '股票',
    etf: 'ETF/基金',
    index: '指数',
    futures: '期货'
  };

  // 东方财富 K 线参数：10 分钟线由 5 分钟线合并；1 分钟线走多数据源（见 fetchMin1m）
  var KLINE_SPEC = {
    day: { klt: '101', lmt: 500 },
    '5m': { klt: '5', lmt: 5000 },
    '10m': { klt: '5', lmt: 5000 },
    '30m': { klt: '30', lmt: 5000 },
    '60m': { klt: '60', lmt: 5000 }
  };

  var FUT_PRODUCTS = [
    { code: 'IF', name: '沪深300股指期货' },
    { code: 'IH', name: '上证50股指期货' },
    { code: 'IC', name: '中证500股指期货' },
    { code: 'IM', name: '中证1000股指期货' }
  ];

  var state = {
    symA: null,
    symB: null,
    interval: 'day',
    loading: false,
    seq: 0,
    result: null
  };

  var charts = { spread: null, price: null };
  var el = {};
  var chartLibError = null;
  var resizeBound = false;
  var echartsLoading = null;

  // 本地 ../js/echarts.min.js 加载失败时的备用 CDN
  var ECHARTS_CDN = [
    'https://cdn.jsdelivr.net/npm/echarts@5.5.1/dist/echarts.min.js',
    'https://unpkg.com/echarts@5.5.1/dist/echarts.min.js',
    'https://cdnjs.cloudflare.com/ajax/libs/echarts/5.5.1/echarts.min.js'
  ];

  /* ---------------- 基础工具 ---------------- */

  function pad2(n) {
    return n < 10 ? '0' + n : '' + n;
  }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function contractYM(y, m) {
    return pad2(y % 100) + pad2(m);
  }

  /* ---------------- 标的解析与代码联想 ---------------- */

  function symbolFromPrefix(prefix, code) {
    var kind = 'stock';
    var marketLabel = prefix === 'sh' ? '沪A' : prefix === 'sz' ? '深A' : '京A';
    if ((prefix === 'sz' && /^399/.test(code)) ||
        (prefix === 'sh' && /^(000|950)/.test(code)) ||
        (prefix === 'bj' && /^899/.test(code))) {
      kind = 'index';
      marketLabel = '指数';
    } else if ((prefix === 'sh' && /^5/.test(code)) || (prefix === 'sz' && /^(15|16)/.test(code))) {
      kind = 'etf';
      marketLabel = prefix === 'sh' ? '沪市ETF' : '深市ETF';
    }
    return {
      code: code,
      name: '',
      secid: (prefix === 'sh' ? '1.' : '0.') + code,
      kind: kind,
      marketLabel: marketLabel,
      fqt: kind === 'index' ? 0 : 1
    };
  }

  function mapSmartboxItem(fields) {
    var market = String(fields[0] || '').toLowerCase();
    var code = String(fields[1] || '');
    var name = String(fields[2] || '');
    var type = String(fields[4] || '');
    if ((market !== 'sh' && market !== 'sz' && market !== 'bj') || !/^\d{6}$/.test(code)) return null;
    var kind, marketLabel;
    if (type === 'ZS') {
      kind = 'index';
      marketLabel = market === 'sh' ? '沪指' : market === 'sz' ? '深指' : '北指';
    } else if (type === 'ETF') {
      kind = 'etf';
      marketLabel = market === 'sh' ? '沪市ETF' : market === 'sz' ? '深市ETF' : 'ETF';
    } else if (type === 'LOF') {
      kind = 'etf';
      marketLabel = market === 'sh' ? '沪市LOF' : market === 'sz' ? '深市LOF' : 'LOF';
    } else if (type === 'GP-A') {
      kind = 'stock';
      marketLabel = market === 'sh' ? '沪A' : market === 'sz' ? '深A' : '京A';
    } else {
      return null;
    }
    return {
      code: code,
      name: name,
      secid: (market === 'sh' ? '1.' : '0.') + code,
      kind: kind,
      marketLabel: marketLabel,
      fqt: kind === 'index' ? 0 : 1
    };
  }

  function parseSmartbox(raw) {
    if (!raw || raw === 'N') return [];
    var out = [];
    String(raw).split('^').forEach(function (part) {
      var fields = part.split('~');
      if (fields.length < 5) return;
      var item = mapSmartboxItem(fields);
      if (item) out.push(item);
    });
    return out;
  }

  // 腾讯 smartbox 返回 JS 变量 v_hint="..."，用 <script> 跨域加载；串行队列避免全局变量覆盖
  var sbChain = Promise.resolve();
  var sbSeq = 0;

  function searchSmartbox(query) {
    var run = function () {
      return new Promise(function (resolve) {
        var seq = ++sbSeq;
        var sc = document.createElement('script');
        var finished = false;
        var timer = setTimeout(function () {
          finish([]);
        }, 5000);

        function finish(result) {
          if (finished) return;
          finished = true;
          clearTimeout(timer);
          if (sc.parentNode) sc.parentNode.removeChild(sc);
          if (seq === sbSeq) window.v_hint = null;
          resolve(result);
        }

        window.v_hint = null;
        sc.onload = function () {
          var raw = window.v_hint;
          finish(parseSmartbox(raw));
        };
        sc.onerror = function () {
          finish([]);
        };
        sc.src = 'https://smartbox.gtimg.cn/s3/?v=2&q=' + encodeURIComponent(query) + '&t=all&_=' + Date.now();
        document.head.appendChild(sc);
      });
    };
    var p = sbChain.then(run, run);
    sbChain = p.then(function () {}, function () {});
    return p;
  }

  // 中金所股指期货第三个周五到期
  function thirdFriday(year, month) {
    var firstDow = new Date(year, month - 1, 1).getDay();
    var offset = (5 - firstDow + 7) % 7;
    var day = 1 + offset + 14;
    return new Date(year, month - 1, day, 15, 0, 0);
  }

  function nextMonth(y, m) {
    m += 1;
    if (m > 12) {
      m = 1;
      y += 1;
    }
    return [y, m];
  }

  // 返回当前在挂的四个合约月份：[当月, 下月, 下季, 隔季]
  function cffexContractMonths(now) {
    now = now || new Date();
    var y = now.getFullYear();
    var m = now.getMonth() + 1;
    if (now.getTime() > thirdFriday(y, m).getTime()) {
      var nm0 = nextMonth(y, m);
      y = nm0[0];
      m = nm0[1];
    }
    var list = [[y, m]];
    var second = nextMonth(y, m);
    list.push(second);
    var cur = second.slice();
    var added = 0;
    while (added < 2) {
      cur = nextMonth(cur[0], cur[1]);
      if ([3, 6, 9, 12].indexOf(cur[1]) >= 0) {
        list.push(cur.slice());
        added += 1;
      }
    }
    return list;
  }

  function makeFuturesSymbol(prod, y, m) {
    var code = prod.code + contractYM(y, m);
    return {
      code: code,
      name: prod.name + contractYM(y, m),
      secid: '220.' + code,
      kind: 'futures',
      marketLabel: '中金所',
      fqt: 0
    };
  }

  function localFuturesSuggest(query) {
    var q = String(query || '').toUpperCase().replace(/\s+/g, '');
    if (!/^[A-Z]{1,2}\d{0,4}$/.test(q)) return [];
    var out = [];
    var months = cffexContractMonths();
    FUT_PRODUCTS.forEach(function (prod) {
      if (prod.code.indexOf(q.slice(0, Math.min(q.length, 2))) !== 0) return;
      months.forEach(function (ym) {
        var sym = makeFuturesSymbol(prod, ym[0], ym[1]);
        if (sym.code.indexOf(q) === 0) out.push(sym);
      });
    });
    return out;
  }

  // 解析用户直接输入的代码（不带联想选择）
  function resolveLocal(raw) {
    var s = String(raw || '').trim();
    if (!s) return null;
    var m = s.match(/^(sh|sz|bj)(\d{6})$/i);
    if (m) return symbolFromPrefix(m[1].toLowerCase(), m[2]);
    m = s.match(/^(\d{6})\.(sh|sz|bj)$/i);
    if (m) return symbolFromPrefix(m[2].toLowerCase(), m[1]);
    m = s.match(/^(IF|IH|IC|IM)(\d{3,4})$/i);
    if (m) {
      var fcode = m[1].toUpperCase() + m[2];
      return {
        code: fcode,
        name: '',
        secid: '220.' + fcode,
        kind: 'futures',
        marketLabel: '中金所',
        fqt: 0
      };
    }
    if (/^\d{6}$/.test(s)) {
      var prefix;
      if (/^(43|83|87|92)/.test(s)) prefix = 'bj';
      else if (/^[569]/.test(s)) prefix = 'sh';
      else prefix = 'sz';
      return symbolFromPrefix(prefix, s);
    }
    return null;
  }

  function symLabel(sym) {
    if (!sym) return '';
    return sym.name ? sym.name + '(' + sym.code + ')' : sym.code;
  }

  /* ---------------- 行情获取 ---------------- */

  function fetchJSON(url, timeout) {
    function once() {
      var ctl = new AbortController();
      var timer = setTimeout(function () { ctl.abort(); }, timeout);
      return fetch(url, { signal: ctl.signal, cache: 'no-store' }).then(function (r) {
        clearTimeout(timer);
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }, function (err) {
        clearTimeout(timer);
        if (err && err.name === 'AbortError') throw new Error('请求超时');
        throw err;
      });
    }
    // 行情接口偶发抖动，网络错误 / 5xx 时重试一次；超时与 4xx 直接失败以便尽快切换备用源
    return once().catch(function (err) {
      var msg = err && err.message ? err.message : '';
      if (msg === '请求超时' || /^HTTP 4\d\d/.test(msg)) throw err;
      return new Promise(function (resolve) { setTimeout(resolve, 500); }).then(once);
    });
  }

  function parseBar(line) {
    var p = String(line).split(',');
    if (p.length < 6) return null;
    var c = parseFloat(p[2]);
    if (!isFinite(c)) return null;
    return {
      t: p[0],
      o: parseFloat(p[1]),
      c: c,
      h: parseFloat(p[3]),
      l: parseFloat(p[4]),
      v: parseFloat(p[5]) || 0,
      a: parseFloat(p[6]) || 0
    };
  }

  function slotEndOf(hm) {
    var parts = hm.split(':');
    var mins = parseInt(parts[0], 10) * 60 + parseInt(parts[1], 10);
    var base, limit;
    if (mins <= 11 * 60 + 30) {
      base = 9 * 60 + 30;
      limit = 11 * 60 + 30;
    } else {
      base = 13 * 60;
      limit = 15 * 60;
    }
    var rel = mins - base;
    if (rel <= 0) return hm;
    var end = base + Math.ceil(rel / 10) * 10;
    if (end > limit) end = limit;
    return pad2(Math.floor(end / 60)) + ':' + pad2(end % 60);
  }

  // 5 分钟线合并为 10 分钟线（按上午/下午交易时段对齐）
  function aggregate10m(bars) {
    var src = bars.slice().sort(function (x, y) {
      return x.t < y.t ? -1 : x.t > y.t ? 1 : 0;
    });
    var out = [];
    var i = 0;
    while (i < src.length) {
      var first = src[i];
      var date = first.t.slice(0, 10);
      var hm = first.t.slice(11, 16);
      var slotEnd = slotEndOf(hm);
      var group = [first];
      var j = i + 1;
      while (j < src.length) {
        var b = src[j];
        if (b.t.slice(0, 10) !== date) break;
        if (slotEndOf(b.t.slice(11, 16)) !== slotEnd) break;
        group.push(b);
        j += 1;
      }
      var label = group.length >= 2 ? (date + ' ' + slotEnd) : first.t;
      var o = group[0].o;
      var c = group[group.length - 1].c;
      var h = group[0].h;
      var l = group[0].l;
      var v = 0;
      var a = 0;
      for (var k = 0; k < group.length; k++) {
        if (group[k].h > h) h = group[k].h;
        if (group[k].l < l) l = group[k].l;
        v += group[k].v || 0;
        a += group[k].a || 0;
      }
      out.push({ t: label, o: o, h: h, l: l, c: c, v: v, a: a });
      i = j;
    }
    return out;
  }

  function fetchText(url, timeout) {
    var ctl = new AbortController();
    var timer = setTimeout(function () { ctl.abort(); }, timeout);
    return fetch(url, { signal: ctl.signal, cache: 'no-store' }).then(function (r) {
      clearTimeout(timer);
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.text();
    }, function (err) {
      clearTimeout(timer);
      if (err && err.name === 'AbortError') throw new Error('请求超时');
      throw err;
    });
  }

  /* ---------------- 1 分钟线：多数据源拼接 ---------------- */

  // 同花顺 1 分钟线代码：股票 / ETF 用 hs_，指数按代码映射
  var THS_INDEX_MAP = {
    '1.000001': 'zs_1A0001', // 上证指数
    '0.399001': 'zs_399001', // 深证成指
    '0.399006': 'zs_399006', // 创业板指
    '1.000300': 'zs_399300', // 沪深300
    '1.000905': 'zs_399905', // 中证500
    '1.000852': 'zs_399852', // 中证1000
    '1.000016': 'zs_1B0016', // 上证50
    '1.000688': 'zs_1B0688'  // 科创50
  };

  function thsSymbolOf(sym) {
    if (!sym || sym.kind === 'futures') return null;
    if (sym.kind === 'index') return THS_INDEX_MAP[sym.secid] || null;
    return 'hs_' + sym.code;
  }

  // 连续竞价时段：09:30-11:30、13:00-15:00
  function isTradingMinute(hm) {
    var m = parseInt(hm.slice(0, 2), 10) * 60 + parseInt(hm.slice(3, 5), 10);
    return (m >= 570 && m <= 690) || (m >= 780 && m <= 900);
  }

  function parseThsMin1m(raw) {
    if (typeof raw !== 'string') throw new Error('同花顺返回格式异常');
    var l = raw.indexOf('(');
    var r = raw.lastIndexOf(')');
    if (l < 0 || r <= l) throw new Error('同花顺返回格式异常');
    var j;
    try {
      j = JSON.parse(raw.slice(l + 1, r));
    } catch (e) {
      throw new Error('同花顺数据解析失败');
    }
    if (!j || !j.dates || !j.price) throw new Error('同花顺无 1 分钟数据');
    var dates = String(j.dates).split(',');
    var prices = String(j.price).split(',');
    var vols = j.volumn ? String(j.volumn).split(',') : [];
    var F = parseFloat(j.priceFactor);
    if (!isFinite(F) || F <= 0) F = 100;
    var dec = Math.max(0, Math.min(6, Math.round(Math.log(F) / Math.LN10)));
    var factor = Math.pow(10, dec);
    var start = String(j.start || '');
    var year = start.length >= 8 ? parseInt(start.slice(0, 4), 10) : new Date().getFullYear();
    var prevMonth = start.length >= 8 ? parseInt(start.slice(4, 6), 10) : 1;
    var bars = [];
    var n = Math.min(dates.length, Math.floor(prices.length / 4));
    for (var i = 0; i < n; i++) {
      var d = dates[i];
      var month, day, hh, mm;
      if (d.length >= 12) {
        year = parseInt(d.slice(0, 4), 10);
        month = parseInt(d.slice(4, 6), 10);
        day = parseInt(d.slice(6, 8), 10);
        hh = d.slice(8, 10);
        mm = d.slice(10, 12);
      } else if (d.length >= 8) {
        month = parseInt(d.slice(0, 2), 10);
        day = parseInt(d.slice(2, 4), 10);
        hh = d.slice(4, 6);
        mm = d.slice(6, 8);
      } else {
        continue;
      }
      if (month < prevMonth) year += 1;
      prevMonth = month;
      var hm = hh + ':' + mm;
      if (!isTradingMinute(hm)) continue;
      // 同花顺 4 个整数：g0=最低价，g1=开盘-最低，g2=最高-最低，g3=收盘-最低（均按 priceFactor 缩放）
      var g0 = parseFloat(prices[i * 4]);
      var g1 = parseFloat(prices[i * 4 + 1]);
      var g2 = parseFloat(prices[i * 4 + 2]);
      var g3 = parseFloat(prices[i * 4 + 3]);
      if (!isFinite(g0) || g0 <= 0) continue;
      var close = (g0 + g3) / factor;
      if (!(close > 0)) continue;
      bars.push({
        t: year + '-' + pad2(month) + '-' + pad2(day) + ' ' + hm,
        o: +((g0 + g1) / factor).toFixed(dec),
        h: +((g0 + g2) / factor).toFixed(dec),
        l: +(g0 / factor).toFixed(dec),
        c: +close.toFixed(dec),
        v: parseFloat(vols[i]) || 0,
        a: 0
      });
    }
    if (!bars.length) throw new Error('同花顺无可用 1 分钟数据');
    bars.sort(function (x, y) { return x.t < y.t ? -1 : x.t > y.t ? 1 : 0; });
    return {
      bars: bars,
      name: j.name || '',
      decimal: dec,
      source: '同花顺'
    };
  }

  function fetchThsMin1m(thsPath) {
    var url = 'https://d.10jqka.com.cn/v6/line/' + thsPath + '/60/all.js?_=' + Date.now();
    function attempt(retryLeft) {
      return fetchText(url, 15000).then(parseThsMin1m).catch(function (err) {
        if (retryLeft > 0) {
          return new Promise(function (resolve) { setTimeout(resolve, 400); })
            .then(function () { return attempt(retryLeft - 1); });
        }
        throw err;
      });
    }
    return attempt(2);
  }

  function parseEmTrendsMin1m(j, sym) {
    if (!j || !j.data || !j.data.trends || !j.data.trends.length) {
      throw new Error('东方财富无 1 分钟数据');
    }
    var bars = [];
    for (var i = 0; i < j.data.trends.length; i++) {
      var p = String(j.data.trends[i]).split(',');
      if (p.length < 7) continue;
      var t = p[0];
      if (t.length < 16) continue;
      if (!isTradingMinute(t.slice(11, 16))) continue;
      var c = parseFloat(p[2]);
      if (!isFinite(c) || c <= 0) continue;
      var o = parseFloat(p[1]);
      var h = parseFloat(p[3]);
      var l = parseFloat(p[4]);
      bars.push({
        t: t.slice(0, 16),
        o: (isFinite(o) && o > 0) ? o : c,
        c: c,
        h: (isFinite(h) && h > 0) ? h : c,
        l: (isFinite(l) && l > 0) ? l : c,
        v: parseFloat(p[5]) || 0,
        a: parseFloat(p[6]) || 0
      });
    }
    bars.sort(function (x, y) { return x.t < y.t ? -1 : x.t > y.t ? 1 : 0; });
    if (!bars.length) throw new Error('东方财富无可用 1 分钟数据');
    var dec = parseFloat(j.data.decimal);
    return {
      bars: bars,
      name: j.data.name || sym.name || sym.code,
      decimal: isFinite(dec) ? Math.max(0, Math.min(6, dec)) : null,
      source: '东方财富'
    };
  }

  function fetchEmTrendsMin1m(sym) {
    var url = 'https://push2his.eastmoney.com/api/qt/stock/trends2/get' +
      '?secid=' + encodeURIComponent(sym.secid) +
      '&ndays=5&iscr=0' +
      '&fields1=f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13' +
      '&fields2=f51,f52,f53,f54,f55,f56,f57,f58';
    return fetchJSON(url, 15000).then(function (j) { return parseEmTrendsMin1m(j, sym); });
  }

  /* ---------------- 备用行情源：新浪 JSONP / 腾讯日线 ---------------- */

  var jsonpSeq = 0;
  function fetchSinaJsonp(buildUrl, timeout) {
    return new Promise(function (resolve, reject) {
      var varName = '_sinaJp' + (++jsonpSeq) + '_' + Date.now();
      var url = buildUrl(varName);
      var sc = document.createElement('script');
      var done = false;
      var timer = setTimeout(function () { finish(null); }, timeout || 10000);
      function finish(arr) {
        if (done) return;
        done = true;
        clearTimeout(timer);
        try { delete window[varName]; } catch (e) { window[varName] = undefined; }
        if (sc.parentNode) sc.parentNode.removeChild(sc);
        if (!arr || !arr.length) {
          reject(new Error('新浪无数据'));
          return;
        }
        resolve(arr);
      }
      window[varName] = undefined;
      sc.onload = function () { finish(window[varName]); };
      sc.onerror = function () { finish(null); };
      sc.src = url;
      document.head.appendChild(sc);
    });
  }

  function sinaPrefix(sym) {
    if (!sym) return '';
    if (sym.secid.slice(0, 2) === '1.') return 'sh';
    if (sym.secid.slice(0, 2) === '0.') return 'sz';
    return '';
  }

  function sortBars(bars) {
    bars.sort(function (x, y) { return x.t < y.t ? -1 : x.t > y.t ? 1 : 0; });
    return bars;
  }

  // 新浪股票 / ETF / 指数：scale=1/5/30/60 为分钟线，240 为日线
  function fetchSinaStockBars(sym, scale) {
    return new Promise(function (resolve, reject) {
      var pre = sinaPrefix(sym);
      if (!pre || sym.kind === 'futures') {
        reject(new Error('新浪不支持该标的'));
        return;
      }
      fetchSinaJsonp(function (varName) {
        return 'https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20' + varName +
          '=/CN_MarketDataService.getKLineData?symbol=' + pre + sym.code +
          '&scale=' + scale + '&ma=no&datalen=1970&_=' + Date.now();
      }, 10000).then(function (arr) {
        var bars = [];
        for (var i = 0; i < arr.length; i++) {
          var it = arr[i];
          var raw = String(it.day || '');
          var t = scale >= 240 ? raw.slice(0, 10) : raw.slice(0, 16);
          if (scale >= 240) {
            if (t.length < 10) continue;
          } else if (t.length < 16 || !isTradingMinute(t.slice(11, 16))) {
            continue;
          }
          var c = parseFloat(it.close);
          if (!isFinite(c) || c <= 0) continue;
          var o = parseFloat(it.open);
          var h = parseFloat(it.high);
          var l = parseFloat(it.low);
          bars.push({
            t: t,
            o: (isFinite(o) && o > 0) ? o : c,
            c: c,
            h: (isFinite(h) && h > 0) ? h : c,
            l: (isFinite(l) && l > 0) ? l : c,
            v: parseFloat(it.volume) || 0,
            a: parseFloat(it.amount) || 0
          });
        }
        sortBars(bars);
        if (!bars.length) {
          reject(new Error(symLabel(sym) + ' 暂无可用行情数据'));
          return;
        }
        resolve({
          bars: bars,
          name: sym.name || sym.code,
          decimal: defaultDecimal(sym),
          source: '新浪'
        });
      }, reject);
    });
  }

  // 新浪期货：type=1/5/30/60 分钟
  function fetchSinaFuturesMin(sym, type) {
    return fetchSinaJsonp(function (varName) {
      return 'https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20' + varName +
        '=/InnerFuturesNewService.getFewMinLine?symbol=' + sym.code +
        '&type=' + type + '&_=' + Date.now();
    }, 10000).then(function (arr) {
      var bars = [];
      for (var i = 0; i < arr.length; i++) {
        var it = arr[i];
        var t = String(it.d || '').slice(0, 16);
        if (t.length < 16 || !isTradingMinute(t.slice(11, 16))) continue;
        var c = parseFloat(it.c);
        if (!isFinite(c) || c <= 0) continue;
        var o = parseFloat(it.o);
        var h = parseFloat(it.h);
        var l = parseFloat(it.l);
        bars.push({
          t: t,
          o: (isFinite(o) && o > 0) ? o : c,
          c: c,
          h: (isFinite(h) && h > 0) ? h : c,
          l: (isFinite(l) && l > 0) ? l : c,
          v: parseFloat(it.v) || 0,
          a: 0
        });
      }
      sortBars(bars);
      if (!bars.length) throw new Error(symLabel(sym) + ' 暂无可用分钟数据');
      return {
        bars: bars,
        name: sym.name || sym.code,
        decimal: defaultDecimal(sym),
        source: '新浪'
      };
    });
  }

  // 新浪期货：日线
  function fetchSinaFuturesDay(sym) {
    return fetchSinaJsonp(function (varName) {
      return 'https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20' + varName +
        '=/InnerFuturesNewService.getDailyKLine?symbol=' + sym.code + '&_=' + Date.now();
    }, 10000).then(function (arr) {
      var bars = [];
      for (var i = 0; i < arr.length; i++) {
        var it = arr[i];
        var t = String(it.d || '').slice(0, 10);
        if (t.length < 10) continue;
        var c = parseFloat(it.c);
        if (!isFinite(c) || c <= 0) continue;
        var o = parseFloat(it.o);
        var h = parseFloat(it.h);
        var l = parseFloat(it.l);
        bars.push({
          t: t,
          o: (isFinite(o) && o > 0) ? o : c,
          c: c,
          h: (isFinite(h) && h > 0) ? h : c,
          l: (isFinite(l) && l > 0) ? l : c,
          v: parseFloat(it.v) || 0,
          a: 0
        });
      }
      sortBars(bars);
      if (!bars.length) throw new Error(symLabel(sym) + ' 暂无可用日线数据');
      return {
        bars: bars,
        name: sym.name || sym.code,
        decimal: defaultDecimal(sym),
        source: '新浪'
      };
    });
  }

  // 腾讯日线（股票 / ETF 前复权，指数为原始价格）
  function fetchTencentDay(sym) {
    var pre = sinaPrefix(sym);
    if (!pre || sym.kind === 'futures') return Promise.reject(new Error('腾讯不支持该标的'));
    var tcode = pre + sym.code;
    var adj = sym.kind === 'index' ? '' : 'qfq';
    var url = 'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=' +
      tcode + ',day,,,500,' + adj;
    return fetchJSON(url, 12000).then(function (j) {
      var d = j && j.data && j.data[tcode];
      if (!d) throw new Error(symLabel(sym) + ' 暂无可用日线数据');
      var arr = d.qfqday || d.day || d.bfqday;
      if (!arr || !arr.length) throw new Error(symLabel(sym) + ' 暂无可用日线数据');
      var bars = [];
      for (var i = 0; i < arr.length; i++) {
        var p = arr[i];
        if (!p || p.length < 6) continue;
        var c = parseFloat(p[2]);
        if (!isFinite(c) || c <= 0) continue;
        var o = parseFloat(p[1]);
        var h = parseFloat(p[3]);
        var l = parseFloat(p[4]);
        bars.push({
          t: String(p[0]).slice(0, 10),
          o: (isFinite(o) && o > 0) ? o : c,
          c: c,
          h: (isFinite(h) && h > 0) ? h : c,
          l: (isFinite(l) && l > 0) ? l : c,
          v: parseFloat(p[5]) || 0,
          a: 0
        });
      }
      sortBars(bars);
      if (!bars.length) throw new Error(symLabel(sym) + ' 暂无可用日线数据');
      var nm = (d.qt && d.qt[tcode] && d.qt[tcode][1]) || sym.name || sym.code;
      return {
        bars: bars,
        name: nm,
        decimal: defaultDecimal(sym),
        source: '腾讯'
      };
    });
  }

  // 腾讯分钟线（备用）：m30 / m60 约 40~80 个交易日，m5 约 6 个交易日
  function fetchTencentMin(sym, interval) {
    var pre = sinaPrefix(sym);
    if (!pre || sym.kind === 'futures') return Promise.reject(new Error('腾讯不支持该标的'));
    var tcode = pre + sym.code;
    var m = interval === '30m' ? 'm30' : interval === '60m' ? 'm60' : 'm5';
    var url = 'https://ifzq.gtimg.cn/appstock/app/kline/mkline?param=' + tcode + ',' + m + ',,5000';
    return fetchJSON(url, 12000).then(function (j) {
      var d = j && j.data && j.data[tcode];
      var arr = d && (d[m] || Object.keys(d).map(function (k) { return d[k]; })
        .filter(function (v) { return Object.prototype.toString.call(v) === '[object Array]'; })[0]);
      if (!arr || !arr.length) throw new Error(symLabel(sym) + ' 暂无可用分钟数据');
      var bars = [];
      for (var i = 0; i < arr.length; i++) {
        var p = arr[i];
        if (!p || p.length < 6) continue;
        var raw = String(p[0]);
        if (raw.length < 12) continue;
        var t = raw.slice(0, 4) + '-' + raw.slice(4, 6) + '-' + raw.slice(6, 8) +
          ' ' + raw.slice(8, 10) + ':' + raw.slice(10, 12);
        if (!isTradingMinute(t.slice(11, 16))) continue;
        var c = parseFloat(p[2]);
        if (!isFinite(c) || c <= 0) continue;
        var o = parseFloat(p[1]);
        var h = parseFloat(p[3]);
        var l = parseFloat(p[4]);
        bars.push({
          t: t,
          o: (isFinite(o) && o > 0) ? o : c,
          c: c,
          h: (isFinite(h) && h > 0) ? h : c,
          l: (isFinite(l) && l > 0) ? l : c,
          v: parseFloat(p[5]) || 0,
          a: 0
        });
      }
      sortBars(bars);
      if (interval === '10m') bars = aggregate10m(bars);
      if (!bars.length) throw new Error(symLabel(sym) + ' 暂无可用分钟数据');
      var nm = (d.qt && d.qt[tcode] && d.qt[tcode][1]) || sym.name || sym.code;
      return {
        bars: bars,
        name: nm,
        decimal: defaultDecimal(sym),
        source: '腾讯'
      };
    });
  }

  function mergeBars(baseBars, overlayBars) {
    var map = {};
    var i;
    for (i = 0; i < baseBars.length; i++) map[baseBars[i].t] = baseBars[i];
    for (i = 0; i < overlayBars.length; i++) map[overlayBars[i].t] = overlayBars[i];
    var keys = Object.keys(map);
    keys.sort();
    var out = [];
    for (i = 0; i < keys.length; i++) out.push(map[keys[i]]);
    return out;
  }

  function defaultDecimal(sym) {
    if (sym.kind === 'etf') return 3;
    if (sym.kind === 'futures') return 1;
    return 2;
  }

  // 1 分钟线：同花顺历史（约 2 个月）+ 东方财富最新 5 日；无同花顺时回退新浪 / 东方财富
  function fetchMin1m(sym) {
    var thsPath = thsSymbolOf(sym);

    function withEm(primary) {
      return fetchEmTrendsMin1m(sym).then(function (em) {
        var bars = mergeBars(primary ? primary.bars : [], em.bars);
        return {
          bars: bars,
          name: em.name || (primary && primary.name) || sym.name || sym.code,
          decimal: (em.decimal !== null && em.decimal !== undefined) ? em.decimal
            : (primary ? primary.decimal : defaultDecimal(sym)),
          source: primary ? primary.source + ' + 东方财富' : '东方财富'
        };
      }, function (emErr) {
        if (!primary) {
          throw new Error(symLabel(sym) + ' 1 分钟线获取失败（东方财富：' +
            (emErr && emErr.message ? emErr.message : '网络异常') + '）');
        }
        return primary;
      });
    }

    if (sym.kind === 'futures') {
      return withEm(null).catch(function (e1) {
        return fetchSinaFuturesMin(sym, 1).catch(function (e2) {
          throw new Error('1 分钟线获取失败（东方财富：' + (e1 && e1.message ? e1.message : '网络异常') +
            '；新浪：' + (e2 && e2.message ? e2.message : '网络异常') + '）');
        });
      });
    }
    if (thsPath) {
      return fetchThsMin1m(thsPath).then(function (ths) {
        return withEm(ths);
      }, function () {
        return fetchSinaStockBars(sym, 1).then(function (sn) {
          return withEm(sn);
        }, function () {
          return withEm(null);
        });
      });
    }
    return fetchSinaStockBars(sym, 1).then(function (sn) {
      return withEm(sn);
    }, function () {
      return withEm(null);
    });
  }

  function fetchEastmoneyKline(sym, interval) {
    var spec = KLINE_SPEC[interval];
    var url = 'https://push2his.eastmoney.com/api/qt/stock/kline/get' +
      '?secid=' + encodeURIComponent(sym.secid) +
      '&klt=' + spec.klt +
      '&fqt=' + sym.fqt +
      '&end=20500101&lmt=' + spec.lmt +
      '&fields1=f1,f2,f3,f4,f5,f6' +
      '&fields2=f51,f52,f53,f54,f55,f56,f57';
    return fetchJSON(url, 10000).then(function (j) {
      if (!j || !j.data || !j.data.klines || !j.data.klines.length) {
        throw new Error(symLabel(sym) + ' 暂无行情数据，请检查代码是否正确或该周期是否有数据');
      }
      var bars = j.data.klines.map(parseBar).filter(Boolean);
      if (interval === '10m') bars = aggregate10m(bars);
      if (!bars.length) throw new Error(symLabel(sym) + ' 暂无可用 K 线');
      return {
        bars: bars,
        name: j.data.name || sym.name || sym.code,
        decimal: (j.data.decimal !== undefined && j.data.decimal !== null && isFinite(+j.data.decimal))
          ? Math.max(0, Math.min(6, +j.data.decimal)) : defaultDecimal(sym),
        source: '东方财富'
      };
    });
  }

  // 东方财富不可用时的备用源：股票 / ETF / 指数用新浪（分钟）与腾讯（日线），期货用新浪
  function fetchFallbackKline(sym, interval) {
    var scaleMap = { '5m': 5, '10m': 5, '30m': 30, '60m': 60 };
    if (sym.kind === 'futures') {
      if (interval === 'day') return fetchSinaFuturesDay(sym);
      return fetchSinaFuturesMin(sym, scaleMap[interval]).then(function (r) {
        if (interval === '10m') r.bars = aggregate10m(r.bars);
        if (!r.bars.length) throw new Error(symLabel(sym) + ' 暂无可用 K 线');
        return r;
      });
    }
    if (interval === 'day') return fetchTencentDay(sym);
    return fetchSinaStockBars(sym, scaleMap[interval]).then(function (r) {
      if (interval === '10m') r.bars = aggregate10m(r.bars);
      if (!r.bars.length) throw new Error(symLabel(sym) + ' 暂无可用 K 线');
      return r;
    }, function (sinaErr) {
      return fetchTencentMin(sym, interval).catch(function (txErr) {
        throw new Error('新浪：' + (sinaErr && sinaErr.message ? sinaErr.message : '获取失败') +
          '；腾讯：' + (txErr && txErr.message ? txErr.message : '获取失败'));
      });
    });
  }

  function fetchKline(sym, interval) {
    if (interval === '1m') return fetchMin1m(sym);
    return fetchEastmoneyKline(sym, interval).catch(function (err) {
      return fetchFallbackKline(sym, interval).catch(function (err2) {
        throw new Error('东方财富：' + (err && err.message ? err.message : '网络异常') +
          '；备用源：' + (err2 && err2.message ? err2.message : '获取失败'));
      });
    });
  }

  function alignSpread(aBars, bBars) {
    var mapB = {};
    for (var i = 0; i < bBars.length; i++) mapB[bBars[i].t] = bBars[i];
    var out = [];
    for (var j = 0; j < aBars.length; j++) {
      var ab = aBars[j];
      var bb = mapB[ab.t];
      if (!bb) continue;
      out.push({ t: ab.t, a: ab.c, b: bb.c, spread: ab.c - bb.c });
    }
    return out;
  }

  /* ---------------- 界面状态 ---------------- */

  function updateTag(which) {
    var sym = state[which];
    var tagEl = which === 'symA' ? el.tagA : el.tagB;
    if (!tagEl) return;
    if (!sym) {
      tagEl.textContent = '未选择';
      tagEl.className = 'symbol-tag';
      return;
    }
    tagEl.className = 'symbol-tag ok';
    var parts = [];
    parts.push(sym.name || sym.code);
    if (sym.kind) parts.push(KIND_LABEL[sym.kind] || sym.kind);
    if (sym.marketLabel) parts.push(sym.marketLabel);
    parts.push(sym.code);
    tagEl.textContent = '已选：' + parts.join(' · ');
  }

  function setStatus(text, cls) {
    if (!el.statusBar) return;
    el.statusBar.textContent = text;
    el.statusBar.className = 'status-bar' + (cls ? ' ' + cls : '');
  }

  function setLoading(on) {
    state.loading = on;
    if (el.calcBtn) {
      el.calcBtn.disabled = on;
      el.calcBtn.textContent = on ? '加载中…' : '计算价差';
    }
    if (el.refreshBtn) el.refreshBtn.disabled = on;
  }

  function getSym(which) {
    if (state[which]) return state[which];
    var inputEl = which === 'symA' ? el.inputA : el.inputB;
    var sym = resolveLocal(inputEl.value);
    if (sym) {
      state[which] = sym;
      inputEl.value = sym.code;
      updateTag(which);
    }
    return sym;
  }

  function clearView() {
    el.statGrid.innerHTML = '';
    el.spreadSub.textContent = '';
    el.priceSub.textContent = '';
    if (charts.spread) charts.spread.clear();
    if (charts.price) charts.price.clear();
  }

  /* ---------------- 绑定输入框联想 ---------------- */

  function bindSymbolInput(cfg) {
    var inputEl = cfg.input;
    var listEl = cfg.list;
    var which = cfg.which;
    var timer = null;
    var reqId = 0;
    var items = [];
    var activeIdx = -1;

    function close() {
      listEl.classList.remove('show');
      activeIdx = -1;
    }

    function setActive(i) {
      if (!items.length) return;
      activeIdx = (i + items.length) % items.length;
      var nodes = listEl.querySelectorAll('.suggest-item');
      for (var k = 0; k < nodes.length; k++) {
        nodes[k].classList.toggle('active', k === activeIdx);
      }
      if (nodes[activeIdx] && nodes[activeIdx].scrollIntoView) {
        nodes[activeIdx].scrollIntoView({ block: 'nearest' });
      }
    }

    function render(list, emptyMsg) {
      items = list || [];
      activeIdx = items.length ? 0 : -1;
      if (!items.length) {
        if (emptyMsg) {
          listEl.innerHTML = '<div class="suggest-empty">' + esc(emptyMsg) + '</div>';
          listEl.classList.add('show');
        } else {
          close();
        }
        return;
      }
      listEl.innerHTML = items.map(function (it, i) {
        return '<div class="suggest-item' + (i === 0 ? ' active' : '') + '" data-idx="' + i + '">' +
          '<span class="s-code">' + esc(it.code) + '</span>' +
          '<span class="s-name">' + esc(it.name || it.code) + '</span>' +
          '<span class="s-meta"><span class="s-kind k-' + esc(it.kind) + '">' +
          esc(KIND_LABEL[it.kind] || '标的') + '</span>' + esc(it.marketLabel || '') + '</span>' +
          '</div>';
      }).join('');
      listEl.classList.add('show');
      listEl.scrollTop = 0;
    }

    function choose(sym) {
      state[which] = sym;
      if (inputEl.value !== sym.code) inputEl.value = sym.code;
      reqId += 1;
      clearTimeout(timer);
      close();
      updateTag(which);
      maybeCompute();
    }

    function uniqueAdd(arr, item) {
      for (var i = 0; i < arr.length; i++) {
        if (arr[i].secid === item.secid) return;
      }
      arr.push(item);
    }

    function runSearch(q, id) {
      var local = localFuturesSuggest(q);
      var direct = resolveLocal(q);
      searchSmartbox(q).then(function (remote) {
        if (id !== reqId) return;
        var merged = [];
        local.forEach(function (it) { uniqueAdd(merged, it); });
        remote.forEach(function (it) { uniqueAdd(merged, it); });
        if (direct) uniqueAdd(merged, direct);
        render(merged.slice(0, 15), merged.length ? null : '未找到匹配标的，请输入完整代码（如 600519、510300、IC2612）');
      });
    }

    function handleInput() {
      var selStart = inputEl.selectionStart;
      var selEnd = inputEl.selectionEnd;
      var curValue = inputEl.value;
      state[which] = null;
      updateTag(which);
      var q = curValue.trim();
      clearTimeout(timer);
      var id = ++reqId;
      if (!q) {
        items = [];
        close();
      } else {
        var localNow = localFuturesSuggest(q);
        if (localNow.length) {
          render(localNow, null);
        }
        timer = setTimeout(function () {
          runSearch(q, id);
        }, 180);
      }
      // 输入法组词或联想列表重绘后，部分浏览器会把光标移回开头，这里保持原光标位置
      if (selStart === null || selStart === undefined || selEnd === null || selEnd === undefined) return;
      function keepCaret() {
        if (document.activeElement !== inputEl) return;
        if (inputEl.value !== curValue) return;
        if (inputEl.selectionStart === 0 && inputEl.selectionEnd === 0 && (selStart > 0 || selEnd > 0)) {
          try { inputEl.setSelectionRange(selStart, selEnd); } catch (e) { /* ignore */ }
        }
      }
      keepCaret();
      setTimeout(keepCaret, 0);
    }

    var composing = false;
    inputEl.addEventListener('compositionstart', function () {
      composing = true;
      clearTimeout(timer);
    });
    inputEl.addEventListener('compositionend', function () {
      composing = false;
      handleInput();
    });
    inputEl.addEventListener('input', function (e) {
      if (composing || (e && e.isComposing)) return;
      handleInput();
    });

    inputEl.addEventListener('focus', function () {
      if (items.length) listEl.classList.add('show');
    });

    inputEl.addEventListener('blur', function () {
      setTimeout(close, 160);
    });

    inputEl.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        if (!listEl.classList.contains('show')) {
          if (items.length) listEl.classList.add('show');
        } else {
          setActive(activeIdx + 1);
        }
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setActive(activeIdx - 1);
      } else if (e.key === 'Escape') {
        close();
      } else if (e.key === 'Enter') {
        e.preventDefault();
        clearTimeout(timer);
        if (listEl.classList.contains('show') && activeIdx >= 0 && items[activeIdx]) {
          choose(items[activeIdx]);
          return;
        }
        var direct = resolveLocal(inputEl.value);
        if (direct) {
          choose(direct);
          return;
        }
        compute();
      }
    });

    listEl.addEventListener('mousedown', function (e) {
      var node = e.target.closest ? e.target.closest('.suggest-item') : null;
      if (!node) return;
      e.preventDefault();
      var idx = parseInt(node.getAttribute('data-idx'), 10);
      if (items[idx]) choose(items[idx]);
    });

    listEl.addEventListener('mousemove', function (e) {
      var node = e.target.closest ? e.target.closest('.suggest-item') : null;
      if (!node) return;
      var idx = parseInt(node.getAttribute('data-idx'), 10);
      if (idx !== activeIdx) setActive(idx);
    });
  }

  /* ---------------- 计算与渲染 ---------------- */

  function maybeCompute() {
    if (!state.symA || !state.symB) {
      // 若输入框可直接解析，也视为已选
      if (!getSym('symA') || !getSym('symB')) return;
    }
    compute();
  }

  function compute() {
    var a = getSym('symA');
    var b = getSym('symB');
    if (!a || !b) {
      setStatus('请先输入或从下拉列表中选择两个标的', 'error');
      clearView();
      state.result = null;
      return;
    }
    el.inputA.value = a.code;
    el.inputB.value = b.code;
    updateTag('symA');
    updateTag('symB');

    var seq = ++state.seq;
    var interval = state.interval;
    setLoading(true);
    setStatus('正在加载 ' + symLabel(a) + ' 与 ' + symLabel(b) + ' 的' + INTERVAL_LABEL[interval] + '数据…', 'loading');

    Promise.all([fetchKline(a, interval), fetchKline(b, interval)]).then(function (res) {
      if (seq !== state.seq) return;
      var ka = res[0];
      var kb = res[1];
      a.name = ka.name || a.name;
      b.name = kb.name || b.name;
      updateTag('symA');
      updateTag('symB');
      var merged = alignSpread(ka.bars, kb.bars);
      if (!merged.length) {
        clearView();
        state.result = null;
        setLoading(false);
        setStatus('两个标的没有重合的交易时间（' + symLabel(a) + ' 与 ' + symLabel(b) +
          '，' + INTERVAL_LABEL[interval] + '），无法计算价差', 'error');
        return;
      }
      state.result = {
        a: a,
        b: b,
        interval: interval,
        decA: ka.decimal,
        decB: kb.decimal,
        merged: merged
      };
      renderResult(state.result);
      setLoading(false);
      var srcList = [];
      if (ka.source && srcList.indexOf(ka.source) < 0) srcList.push(ka.source);
      if (kb.source && srcList.indexOf(kb.source) < 0) srcList.push(kb.source);
      var srcText = srcList.join(' / ') || '东方财富';
      var firstT = merged[0].t;
      var lastT = merged[merged.length - 1].t;
      var daySet = {};
      for (var di = 0; di < merged.length; di++) daySet[merged[di].t.slice(0, 10)] = 1;
      var dayCount = Object.keys(daySet).length;
      setStatus('已加载 ' + symLabel(a) + ' 与 ' + symLabel(b) + ' · ' + INTERVAL_LABEL[interval] +
        ' · 对齐 ' + merged.length + ' 根 K 线 · 覆盖 ' + dayCount + ' 个交易日（' + firstT + ' ~ ' + lastT + '）' +
        ' · 数据来源：' + srcText, '');
      var note;
      if (interval === 'day') {
        note = '日线最近约 500 个交易日（东方财富优先，备用腾讯 / 新浪）';
      } else if (interval === '1m') {
        note = '1 分钟线：股票 / ETF / 指数为同花顺约 2 个月历史并合并东方财富最新数据（备用新浪）；期货为东方财富 / 新浪近 5 个交易日';
      } else {
        note = '5 / 10 / 30 / 60 分钟线约 20~40 个交易日（东方财富优先，备用新浪；10 分钟线由 5 分钟线合并生成）';
      }
      el.dataSource.textContent = '数据来源：' + srcText + ' | ' + note +
        ' | 股票、ETF 为前复权，指数、期货为原始价格 | 代码联想：腾讯行情 + 本地期货合约规则 | 更新于 ' +
        new Date().toLocaleString('zh-CN', { hour12: false });
    }).catch(function (err) {
      if (seq !== state.seq) return;
      clearView();
      state.result = null;
      setLoading(false);
      setStatus('加载失败：' + (err && err.message ? err.message : String(err)), 'error');
    });
  }

  function shortTime(t) {
    if (t.length <= 10) return t.slice(5);
    return t.slice(5, 16);
  }

  function fmtAxis(v) {
    var av = Math.abs(v);
    if (av >= 10000) return (v / 10000).toFixed(1) + '万';
    if (av >= 1) return String(+v.toFixed(2));
    return String(+v.toFixed(3));
  }

  function statCard(key, value, sub, cls) {
    return '<div class="stat"><div class="k">' + esc(key) + '</div>' +
      '<div class="v' + (cls ? ' ' + cls : '') + '">' + esc(value) + '</div>' +
      '<div class="s">' + esc(sub || '') + '</div></div>';
  }

  function renderStats(r) {
    var m = r.merged;
    var last = m[m.length - 1];
    var prev = m.length > 1 ? m[m.length - 2] : null;
    var maxItem = m[0];
    var minItem = m[0];
    var sum = 0;
    for (var i = 0; i < m.length; i++) {
      if (m[i].spread > maxItem.spread) maxItem = m[i];
      if (m[i].spread < minItem.spread) minItem = m[i];
      sum += m[i].spread;
    }
    var mean = sum / m.length;
    var decSpread = Math.max(r.decA, r.decB);
    var delta = prev ? last.spread - prev.spread : null;
    var deltaCls = delta === null ? '' : (delta > 0 ? 'up' : delta < 0 ? 'down' : '');

    var html = '';
    html += statCard('标的A 最新价', last.a.toFixed(r.decA), r.a.name + ' · ' + last.t);
    html += statCard('标的B 最新价', last.b.toFixed(r.decB), r.b.name + ' · ' + last.t);
    html += statCard('最新价差 (A−B)', last.spread.toFixed(decSpread), '最新时间 ' + last.t);
    html += statCard('较上一根变化', delta === null ? '—' : (delta > 0 ? '+' : '') + delta.toFixed(decSpread),
      prev ? '上一根 ' + prev.t : '暂无上一根', deltaCls);
    html += statCard('区间最高价差', maxItem.spread.toFixed(decSpread), maxItem.t);
    html += statCard('区间最低价差', minItem.spread.toFixed(decSpread), minItem.t);
    el.statGrid.innerHTML = html;
    return { mean: mean, decSpread: decSpread };
  }

  function loadScriptOnce(url, timeout) {
    return new Promise(function (resolve, reject) {
      var sc = document.createElement('script');
      var done = false;
      var timer = setTimeout(function () { finish(new Error('加载超时')); }, timeout || 10000);
      function finish(err) {
        if (done) return;
        done = true;
        clearTimeout(timer);
        if (err) {
          if (sc.parentNode) sc.parentNode.removeChild(sc);
          reject(err);
        } else {
          resolve();
        }
      }
      sc.onload = function () {
        if (window.echarts) finish(null);
        else finish(new Error('脚本未提供 echarts'));
      };
      sc.onerror = function () { finish(new Error('脚本请求失败')); };
      sc.src = url;
      document.head.appendChild(sc);
    });
  }

  function loadFallbackEcharts() {
    if (window.echarts) return Promise.resolve();
    if (echartsLoading) return echartsLoading;
    var chain = Promise.resolve();
    ECHARTS_CDN.forEach(function (url) {
      chain = chain.then(function () {
        if (window.echarts) return;
        return loadScriptOnce(url).then(function () {
          if (!window.echarts) throw new Error('脚本未提供 echarts');
        });
      });
    });
    echartsLoading = chain.then(function () {
      echartsLoading = null;
    }, function (err) {
      echartsLoading = null;
      throw err;
    });
    return echartsLoading;
  }

  function showChartNotice(msg) {
    ['chartSpread', 'chartPrice'].forEach(function (id) {
      var node = document.getElementById(id);
      if (!node) return;
      var old = node.querySelector('.chart-notice');
      if (old && old.parentNode) old.parentNode.removeChild(old);
      var d = document.createElement('div');
      d.className = 'chart-notice';
      d.textContent = msg;
      node.appendChild(d);
    });
  }

  function clearChartNotice() {
    var nodes = document.querySelectorAll('.chart-notice');
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i].parentNode) nodes[i].parentNode.removeChild(nodes[i]);
    }
  }

  function ensureCharts() {
    if (charts.spread && charts.price) return true;
    if (!window.echarts) return false;
    var s = document.getElementById('chartSpread');
    var p = document.getElementById('chartPrice');
    if (!s || !p) return false;
    // 样式表未加载等情况下兜底高度，避免容器高 0 导致图表不可见
    if (!s.clientHeight) s.style.height = '430px';
    if (!p.clientHeight) p.style.height = '430px';
    try {
      charts.spread = charts.spread ||
        (echarts.getInstanceByDom ? (echarts.getInstanceByDom(s) || echarts.init(s)) : echarts.init(s));
      charts.price = charts.price ||
        (echarts.getInstanceByDom ? (echarts.getInstanceByDom(p) || echarts.init(p)) : echarts.init(p));
      chartLibError = null;
    } catch (e) {
      chartLibError = '图表初始化失败：' + (e && e.message ? e.message : String(e));
      return false;
    }
    return !!(charts.spread && charts.price);
  }

  function initCharts() {
    if (!ensureCharts()) return;
    if (resizeBound) return;
    resizeBound = true;
    window.addEventListener('resize', function () {
      if (charts.spread) charts.spread.resize();
      if (charts.price) charts.price.resize();
    });
  }

  function dataZoomCfg() {
    return [
      { type: 'inside', filterMode: 'none' },
      {
        type: 'slider',
        height: 18,
        bottom: 14,
        borderColor: 'transparent',
        backgroundColor: '#f5f7fc',
        fillerColor: 'rgba(57,73,171,0.12)',
        handleStyle: { color: '#3949ab' },
        textStyle: { color: '#888', fontSize: 10 },
        filterMode: 'none'
      }
    ];
  }

  function xAxisCfg(labels) {
    return {
      type: 'category',
      data: labels,
      boundaryGap: false,
      axisTick: { alignWithLabel: true },
      axisLine: { lineStyle: { color: '#d5dceb' } },
      axisLabel: { hideOverlap: true, color: '#888', fontSize: 11 }
    };
  }

  function renderResult(r) {
    var m = r.merged;
    var stats = renderStats(r);
    var decSpread = stats.decSpread;
    var labels = m.map(function (x) { return shortTime(x.t); });
    var nameA = r.a.name || r.a.code;
    var nameB = r.b.name || r.b.code;

    el.spreadSub.textContent = '对齐 ' + m.length + ' 根 · 区间均值 ' + stats.mean.toFixed(decSpread);
    el.priceSub.textContent = nameA + '（左轴） vs ' + nameB + '（右轴）';

    if (!ensureCharts()) {
      showChartNotice(chartLibError ||
        '图表库 ECharts 不可用，无法绘制图表（数据已加载，上方统计可用；请检查 ../js/echarts.min.js 是否可访问）');
      return;
    }

    // 价差图
    var spreadOpt = {
      animation: false,
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross', label: { backgroundColor: '#5c6bc0' } },
        formatter: function (params) {
          if (!params || !params.length) return '';
          var p = m[params[0].dataIndex];
          if (!p) return '';
          return '<div style="font-size:12px;line-height:1.75">' +
            '<b>' + esc(p.t) + '</b><br>' +
            '<span style="color:#ef6c00">●</span> ' + esc(nameA) + '：' + p.a.toFixed(r.decA) + '<br>' +
            '<span style="color:#00897b">●</span> ' + esc(nameB) + '：' + p.b.toFixed(r.decB) + '<br>' +
            '<span style="color:#3949ab">●</span> 价差 (A−B)：<b>' + p.spread.toFixed(decSpread) + '</b>' +
            '</div>';
        }
      },
      grid: { left: 62, right: 24, top: 22, bottom: 66 },
      xAxis: xAxisCfg(labels),
      yAxis: {
        type: 'value',
        scale: true,
        axisLabel: { color: '#888', fontSize: 11, formatter: fmtAxis },
        splitLine: { lineStyle: { color: '#eef1f6' } }
      },
      dataZoom: dataZoomCfg(),
      series: [{
        name: '价差 (A−B)',
        type: 'line',
        data: m.map(function (x) { return +x.spread.toFixed(decSpread + 2); }),
        showSymbol: false,
        lineStyle: { width: 1.6, color: '#3949ab' },
        itemStyle: { color: '#3949ab' },
        areaStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: 'rgba(57,73,171,0.22)' },
            { offset: 1, color: 'rgba(57,73,171,0.02)' }
          ])
        },
        markLine: {
          silent: true,
          symbol: 'none',
          lineStyle: { color: '#b0b8c9', type: 'dashed', width: 1 },
          label: { show: false },
          data: [{ yAxis: 0 }]
        }
      }]
    };

    // 两标的价格对比图
    var priceOpt = {
      animation: false,
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross', label: { backgroundColor: '#5c6bc0' } },
        formatter: function (params) {
          if (!params || !params.length) return '';
          var p = m[params[0].dataIndex];
          if (!p) return '';
          return '<div style="font-size:12px;line-height:1.75">' +
            '<b>' + esc(p.t) + '</b><br>' +
            '<span style="color:#ef6c00">●</span> ' + esc(nameA) + '：' + p.a.toFixed(r.decA) + '<br>' +
            '<span style="color:#00897b">●</span> ' + esc(nameB) + '：' + p.b.toFixed(r.decB) + '<br>' +
            '<span style="color:#3949ab">●</span> 价差 (A−B)：<b>' + p.spread.toFixed(decSpread) + '</b>' +
            '</div>';
        }
      },
      legend: {
        top: 0,
        left: 'center',
        itemWidth: 16,
        itemHeight: 3,
        textStyle: { fontSize: 11, color: '#555' },
        data: [nameA, nameB]
      },
      grid: { left: 66, right: 66, top: 42, bottom: 66 },
      xAxis: xAxisCfg(labels),
      yAxis: [
        {
          type: 'value',
          scale: true,
          name: nameA,
          nameTextStyle: { color: '#ef6c00', fontSize: 11 },
          axisLabel: { color: '#888', fontSize: 11, formatter: fmtAxis },
          splitLine: { lineStyle: { color: '#eef1f6' } }
        },
        {
          type: 'value',
          scale: true,
          name: nameB,
          nameTextStyle: { color: '#00897b', fontSize: 11 },
          axisLabel: { color: '#888', fontSize: 11, formatter: fmtAxis },
          splitLine: { show: false }
        }
      ],
      dataZoom: dataZoomCfg(),
      series: [
        {
          name: nameA,
          type: 'line',
          yAxisIndex: 0,
          data: m.map(function (x) { return x.a; }),
          showSymbol: false,
          lineStyle: { width: 1.4, color: '#ef6c00' },
          itemStyle: { color: '#ef6c00' }
        },
        {
          name: nameB,
          type: 'line',
          yAxisIndex: 1,
          data: m.map(function (x) { return x.b; }),
          showSymbol: false,
          lineStyle: { width: 1.4, color: '#00897b' },
          itemStyle: { color: '#00897b' }
        }
      ]
    };

    try {
      charts.spread.setOption(spreadOpt, true);
      charts.price.setOption(priceOpt, true);
      clearChartNotice();
    } catch (err) {
      showChartNotice('图表绘制失败：' + (err && err.message ? err.message : String(err)));
    }
  }

  /* ---------------- 初始化 ---------------- */

  function initExamples() {
    var months = cffexContractMonths();
    var ic1 = 'IC' + contractYM(months[0][0], months[0][1]);
    var ic2 = 'IC' + contractYM(months[1][0], months[1][1]);
    var im1 = 'IM' + contractYM(months[0][0], months[0][1]);
    var examples = [
      { a: ic1, b: ic2, title: '当月与下月同品种期货' },
      { a: im1, b: ic1, title: 'IM 与 IC 当月合约' },
      { a: '510300', b: '510500', title: '两只 ETF' }
    ];
    el.exampleBtns.innerHTML = examples.map(function (ex, i) {
      return '<button type="button" class="example-btn" data-idx="' + i + '" title="' +
        esc(ex.title) + '">' + esc(ex.a + ' − ' + ex.b) + '</button>';
    }).join('');
    el.exampleBtns.addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('.example-btn') : null;
      if (!btn) return;
      var ex = examples[parseInt(btn.getAttribute('data-idx'), 10)];
      if (!ex) return;
      state.symA = resolveLocal(ex.a);
      state.symB = resolveLocal(ex.b);
      el.inputA.value = ex.a;
      el.inputB.value = ex.b;
      updateTag('symA');
      updateTag('symB');
      compute();
    });
    return examples[0];
  }

  function init() {
    el = {
      inputA: document.getElementById('inputA'),
      inputB: document.getElementById('inputB'),
      listA: document.getElementById('suggestA'),
      listB: document.getElementById('suggestB'),
      tagA: document.getElementById('tagA'),
      tagB: document.getElementById('tagB'),
      calcBtn: document.getElementById('calcBtn'),
      refreshBtn: document.getElementById('refreshBtn'),
      statusBar: document.getElementById('statusBar'),
      statGrid: document.getElementById('statGrid'),
      spreadSub: document.getElementById('spreadSub'),
      priceSub: document.getElementById('priceSub'),
      dataSource: document.getElementById('dataSource'),
      intervalTabs: document.getElementById('intervalTabs'),
      exampleBtns: document.getElementById('exampleBtns')
    };

    initCharts();
    if (!window.echarts) {
      // 本地 echarts.min.js 未加载成功时尝试备用 CDN，成功后补渲染已有结果
      showChartNotice('图表库正在加载…');
      loadFallbackEcharts().then(function () {
        initCharts();
        if (ensureCharts() && state.result) renderResult(state.result);
      }, function () {
        chartLibError = '图表库 ECharts 加载失败（../js/echarts.min.js 与备用 CDN 均不可用），' +
          '数据已加载，上方统计可用';
        if (state.result) renderResult(state.result);
      });
    }

    bindSymbolInput({ which: 'symA', input: el.inputA, list: el.listA });
    bindSymbolInput({ which: 'symB', input: el.inputB, list: el.listB });

    el.calcBtn.addEventListener('click', function () { compute(); });
    el.refreshBtn.addEventListener('click', function () {
      if (getSym('symA') && getSym('symB')) compute();
    });

    el.intervalTabs.addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('.pill') : null;
      if (!btn) return;
      var interval = btn.getAttribute('data-interval');
      if (!interval || interval === state.interval) return;
      state.interval = interval;
      var pills = el.intervalTabs.querySelectorAll('.pill');
      for (var i = 0; i < pills.length; i++) {
        pills[i].classList.toggle('on', pills[i] === btn);
      }
      if (getSym('symA') && getSym('symB')) compute();
      else setStatus('已切换为' + INTERVAL_LABEL[interval] + '，请选择两个标的后查看价差');
    });

    var firstExample = initExamples();
    // 默认填入一组示例并加载
    if (firstExample) {
      state.symA = resolveLocal(firstExample.a);
      state.symB = resolveLocal(firstExample.b);
      el.inputA.value = firstExample.a;
      el.inputB.value = firstExample.b;
      updateTag('symA');
      updateTag('symB');
      compute();
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
