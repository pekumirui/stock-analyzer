const MODEL_EVAL_DEFAULT_TOLERANCE = 1;
const MODEL_EVAL_SQRT2 = 1.4142135623730951;
const MODEL_EVAL_SQRT1_2 = 0.7071067811865476;
const MODEL_EVAL_LN2_HI = 6.93147180369123816490e-01;
const MODEL_EVAL_LN2_LO = 1.90821492927058770002e-10;
const MODEL_EVAL_LN_TERMS = 13;
const MODEL_EVAL_EXP_TERMS = 18;
const MODEL_EVAL_EXP_MAX = 745;
const MODEL_EVAL_COMPARE = {
  "<": (a, b) => a < b,
  "<=": (a, b) => a <= b,
  ">": (a, b) => a > b,
  ">=": (a, b) => a >= b,
  "==": (a, b) => a === b,
  "!=": (a, b) => a !== b,
};

const MODEL_EVAL_TIGHTNESS = {"<": 1, "<=": 1, ">": 1, ">=": 1, "==": 1, "!=": 1, "+": 2, "-": 2, "*": 3, "/": 3, neg: 4, "^": 5};
const MODEL_EVAL_VARIADIC = new Set(["sum", "min", "max", "and", "or"]);

function modelEvalTightness(node){
  return MODEL_EVAL_TIGHTNESS[node[0]] || 6;
}

function modelEvalChildren(node){
  const op = node[0];
  if(op === "if") return [node[1], node[2], node[3]];
  if(MODEL_EVAL_VARIADIC.has(op)) return node[1];
  if(op === "neg" || op === "abs" || op === "not" || op === "round" || op === "npv") return [node[1]];
  if(op in MODEL_EVAL_TIGHTNESS || op === "coalesce") return [node[1], node[2]];
  return [];
}

function modelEvalText(node){
  const op = node[0];
  const part = (child, loosest) => {
    const text = modelEvalText(child);
    return modelEvalTightness(child) < loosest ? `(${text})` : text;
  };
  if(op === "num") return String(node[1]);
  if(op === "cell" || op === "scalar") return node[1];
  if(op === "val") return `val(${node[1]}, "${node[2]}")`;
  if(op === "lag") return node[2] === 1 ? `prev(${node[1]})` : `lag(${node[1]}, ${node[2]})`;
  if(op === "neg") return `-${part(node[1], 4)}`;
  if(op === "^") return `${part(node[1], 6)} ^ ${part(node[2], 4)}`;
  if(op in MODEL_EVAL_TIGHTNESS){
    const tight = MODEL_EVAL_TIGHTNESS[op];
    return `${part(node[1], tight === 1 ? 2 : tight)} ${op} ${part(node[2], tight + 1)}`;
  }
  if(MODEL_EVAL_VARIADIC.has(op)) return `${op}(${node[1].map(modelEvalText).join(", ")})`;
  if(op === "round") return node[2] === 0 ? `round(${modelEvalText(node[1])})` : `round(${modelEvalText(node[1])}, ${node[2]})`;
  if(op === "total") return `total(${node[1]})`;
  if(op === "npv") return `npv(${modelEvalText(node[1])}, ${node[2]})`;
  if(op === "if") return `if(${modelEvalText(node[1])}, ${modelEvalText(node[2])}, ${modelEvalText(node[3])})`;
  if(op === "coalesce") return `coalesce(${modelEvalText(node[1])}, ${modelEvalText(node[2])})`;
  return `${op}(${modelEvalText(node[1])})`;
}

function modelEvalStop(code, detail){
  return {modelEvalStop: true, code, detail};
}

function modelEvalFinite(value, what){
  if(!Number.isFinite(value)) throw modelEvalStop("NOT_FINITE", `${what} の結果が有限な数にならない`);
  return value;
}

function modelEvalIntegerPower(base, exponent){
  let result = 1;
  let factor = base;
  let remaining = Math.abs(exponent);
  while(remaining > 0){
    if(remaining % 2 === 1) result = result * factor;
    remaining = Math.floor(remaining / 2);
    if(remaining > 0) factor = factor * factor;
  }
  if(exponent >= 0) return result;
  if(result === 0) throw modelEvalStop("NOT_FINITE", "^ の結果が有限な数にならない");
  return 1 / result;
}

function modelEvalLn(value){
  let mantissa = value;
  let halvings = 0;
  while(mantissa >= MODEL_EVAL_SQRT2){
    mantissa = mantissa * 0.5;
    halvings = halvings + 1;
  }
  while(mantissa < MODEL_EVAL_SQRT1_2){
    mantissa = mantissa * 2;
    halvings = halvings - 1;
  }
  const s = (mantissa - 1) / (mantissa + 1);
  const square = s * s;
  let series = 0;
  for(let j = MODEL_EVAL_LN_TERMS; j >= 0; j--) series = 1 / (2 * j + 1) + square * series;
  return halvings * MODEL_EVAL_LN2_HI + (2 * s * series + halvings * MODEL_EVAL_LN2_LO);
}

function modelEvalExp(value){
  if(value > MODEL_EVAL_EXP_MAX) throw modelEvalStop("NOT_FINITE", "^ の結果が有限な数にならない");
  if(value < -MODEL_EVAL_EXP_MAX) return 0;
  let doublings = Math.floor(value / MODEL_EVAL_LN2_HI + 0.5);
  const rest = (value - doublings * MODEL_EVAL_LN2_HI) - doublings * MODEL_EVAL_LN2_LO;
  let result = 1;
  for(let i = MODEL_EVAL_EXP_TERMS; i > 0; i--) result = 1 + rest * result / i;
  for(; doublings > 0; doublings--) result = result * 2;
  for(; doublings < 0; doublings++) result = result * 0.5;
  return result;
}

function modelEvalPower(base, exponent){
  if(exponent === Math.floor(exponent)) return modelEvalFinite(modelEvalIntegerPower(base, exponent), "^");
  if(base < 0 || (base === 0 && exponent < 0)) throw modelEvalStop("NOT_FINITE", "^ の結果が有限な数にならない");
  if(base === 0) return 0;
  if(exponent === 0.5) return Math.sqrt(base);
  return modelEvalFinite(modelEvalExp(exponent * modelEvalLn(base)), "^");
}

function modelEvalShift(value, places){
  const [mantissa, exponent] = String(value).split("e");
  return modelEvalFinite(Number(`${mantissa}e${parseInt(exponent || "0", 10) + places}`), "round");
}

function modelEvalRound(value, digits){
  const scaled = modelEvalShift(Math.abs(value), digits);
  let whole = Math.floor(scaled);
  if(scaled - whole >= 0.5) whole = whole + 1;
  const result = modelEvalShift(whole, -digits);
  return value < 0 && result !== 0 ? -result : result;
}

function modelEvalFold(op, args){
  if(op === "sum"){
    let total = 0;
    for(const value of args) total = total + value;
    return modelEvalFinite(total, "sum");
  }
  if(op === "min" || op === "max"){
    let best = args[0];
    for(const value of args) if(op === "min" ? value < best : value > best) best = value;
    return best;
  }
  if(op === "and") return args.every(value => value !== 0) ? 1 : 0;
  return args.some(value => value !== 0) ? 1 : 0;
}

function modelTerminalShare(v, values){
  if(!v.terminalPvRowId) return null;
  const pv = values[v.terminalPvRowId], ev = values[v.enterpriseValueRowId];
  if(pv == null || !(ev > 0)) return null;
  const share = pv / ev;
  return Number.isFinite(share * 100) ? share : null;
}

function modelValuationWarnings(v, values, forecast, report){
  const warn = (code, message, row, period = null) => report("warning", code, message, row, period);
  const flow = v.firstFlow;
  if(flow){
    const {rowId: row, periodId: period, fullYearRowId: full} = flow;
    const actual = values[row][period];
    if(actual === null){
      warn("FLOW_MISSING", "初回 CF が空。対象期間と参照先を確認する", row, period);
    }else if(full){
      const annual = values[full][period], ytd = values[flow.ytdRowId];
      if(annual === null || ytd === null){
        warn("FLOW_MISSING", "通期 CF または累計実績が空。残期間を照合できない", row, period);
      }else if(Math.abs(actual - (annual - ytd)) > MODEL_EVAL_DEFAULT_TOLERANCE){
        warn("FLOW_MISMATCH", `初回 CF ${actual} が通期 ${annual} − 累計実績 ${ytd} と合わない（百万円）。定義と対象期間を確認する`, row, period);
      }
    }
  }
  const {terminalPvRowId: tv, priceRowId: price, cashRowId: cash} = v;
  const share = modelTerminalShare(v, values);
  if(share !== null && share > 0.9){
    const scaled = share * 1000;
    const shown = Number.isFinite(scaled) ? `約 ${Math.floor(scaled + 0.5) / 10}%` : "90% 超";
    warn("HIGH_TERMINAL_SHARE", `継続価値の比率は ${shown}（90% 超）。最終期の持続性を確認する`, tv);
  }
  if(price && values[price] < 0){
    const amount = values[price];
    const rounded = Number.isInteger(amount) ? amount : modelEvalRound(amount, 2);
    const shown = rounded ? `${rounded} 円` : "負（絶対値は 0.01 円未満）";
    warn("NEGATIVE_PRICE", `1株価値が ${shown}。純負債と下振れ前提を確認する`, price);
  }
  if(cash){
    for(const period of forecast){
      const balance = values[cash][period];
      if(balance !== null && balance < 0){
        warn("NEGATIVE_CASH", `${period} の現金が ${balance} 百万円。資金調達と希薄化を確認する`, cash, period);
        break;
      }
    }
  }
}

function modelEvaluate(doc, plan, overrides){
  const over = overrides || {};
  const periodIds = doc.periods.map(p => p.id);
  const periodIndex = new Map(periodIds.map((id, i) => [id, i]));
  const forecast = doc.periods.filter(p => p.type === "forecast").map(p => p.id);
  const forecastSet = new Set(forecast);
  const nullAllowed = new Set(doc.rows.filter(row => row.allowNull).map(row => row.id));
  const values = {};
  const issues = [];
  const pinned = new Set();
  const tainted = new Set();
  const nulls = [];
  let period = null;

  const number = value => Number.isFinite(value) ? value : null;
  const name = (rowId, periodId) => periodId === null ? rowId : `${rowId}@${periodId}`;
  const report = (level, code, message, rowId, periodId) => {
    const issue = {level, code, message};
    if(rowId !== null) issue.rowId = rowId;
    if(periodId !== null) issue.periodId = periodId;
    issues.push(issue);
  };

  for(const row of doc.rows){
    const o = over[row.id];
    if(row.isScalar){
      const pin = number(o);
      if(pin !== null) pinned.add(row.id);
      values[row.id] = pin !== null ? pin : number(row.scalarValue);
      continue;
    }
    const given = row.values || {};
    const cells = {};
    for(const periodId of periodIds){
      const pin = o !== null && typeof o === "object" ? number(o[periodId]) : null;
      if(pin !== null) pinned.add(name(row.id, periodId));
      cells[periodId] = pin !== null ? pin : number(given[periodId]);
    }
    values[row.id] = cells;
  }

  const read = (rowId, periodId) => {
    const value = periodId === null ? values[rowId] : values[rowId][periodId];
    if(value === null) nulls.push(name(rowId, periodId));
    return value;
  };
  const lagged = node => {
    const at = periodIndex.get(period) - node[2];
    return at >= 0 ? periodIds[at] : null;
  };
  const cellOf = node => {
    const kind = node[0];
    if(kind === "cell") return name(node[1], period);
    if(kind === "scalar") return node[1];
    if(kind === "val") return name(node[1], node[2]);
    if(kind === "lag"){
      const source = lagged(node);
      return source === null ? null : name(node[1], source);
    }
    return null;
  };
  const shown = cell => {
    const [rowId, periodId] = cell.split("@");
    const value = periodId === undefined ? values[rowId] : values[rowId][periodId];
    return value === null ? "null" : String(value);
  };
  const denominator = node => {
    const own = cellOf(node);
    if(own !== null) return `分母 ${own} が 0`;
    const found = [];
    const stack = [node];
    while(stack.length){
      const current = stack.pop();
      const cell = cellOf(current);
      if(cell !== null && !found.includes(cell)) found.push(cell);
      stack.push(...modelEvalChildren(current).slice().reverse());
    }
    const refs = found.length ? `（${found.map(cell => `${cell} = ${shown(cell)}`).join("、")}）` : "";
    return `分母 ${modelEvalText(node)} が 0${refs}`;
  };
  const binary = (node, a, b) => {
    const op = node[0];
    if(op === "+") return modelEvalFinite(a + b, op);
    if(op === "-") return modelEvalFinite(a - b, op);
    if(op === "*") return modelEvalFinite(a * b, op);
    if(op === "/"){
      if(b === 0) throw modelEvalStop("DIV_ZERO", `0 で割った。${denominator(node[2])}`);
      return modelEvalFinite(a / b, op);
    }
    if(op === "^") return modelEvalPower(a, b);
    return MODEL_EVAL_COMPARE[op](a, b) ? 1 : 0;
  };
  const series = rowId => {
    const cells = forecast.map(periodId => read(rowId, periodId));
    return cells.includes(null) ? null : cells;
  };
  const ev = node => {
    const op = node[0];
    switch(op){
      case "num": return node[1];
      case "cell": return read(node[1], period);
      case "scalar": return read(node[1], null);
      case "val": return read(node[1], node[2]);
      case "lag": {
        const source = lagged(node);
        if(source === null){
          nulls.push(`${name(node[1], period)} の ${node[2]} 期前（最初の期より前）`);
          return null;
        }
        return read(node[1], source);
      }
      case "neg": {
        const a = ev(node[1]);
        return a === null ? null : -a;
      }
      case "if": {
        const cond = ev(node[1]);
        return cond === null ? null : ev(cond !== 0 ? node[2] : node[3]);
      }
      case "coalesce": {
        const mark = nulls.length;
        const a = ev(node[1]);
        if(a !== null) return a;
        const b = ev(node[2]);
        if(b !== null) nulls.length = mark;
        return b;
      }
      case "sum": case "min": case "max": case "and": case "or": {
        const args = node[1].map(arg => ev(arg));
        return args.includes(null) ? null : modelEvalFold(op, args);
      }
      case "abs": {
        const a = ev(node[1]);
        return a === null ? null : Math.abs(a);
      }
      case "not": {
        const a = ev(node[1]);
        return a === null ? null : (a === 0 ? 1 : 0);
      }
      case "round": {
        const a = ev(node[1]);
        return a === null ? null : modelEvalRound(a, node[2]);
      }
      case "total": {
        const cells = series(node[1]);
        return cells === null ? null : modelEvalFold("sum", cells);
      }
      case "npv": {
        const rate = ev(node[1]);
        const cells = series(node[2]);
        if(rate === null || cells === null) return null;
        let discount = 1;
        let present = 0;
        for(const cell of cells){
          discount = discount * (1 + rate);
          if(discount === 0) throw modelEvalStop("DIV_ZERO", "0 で割った。npv の割引係数 (1 + rate) が 0");
          present = present + cell / discount;
        }
        return modelEvalFinite(present, "npv");
      }
      default: {
        const a = ev(node[1]);
        const b = ev(node[2]);
        return a === null || b === null ? null : binary(node, a, b);
      }
    }
  };

  for(const step of plan.steps){
    period = step.period;
    const mustCompute = period === null || forecastSet.has(period);
    for(const rowId of step.rows){
      const cell = name(rowId, period);
      if(pinned.has(cell)) continue;
      nulls.length = 0;
      let value;
      try{
        value = ev(plan.formulas[rowId]);
      }catch(stop){
        if(!stop || !stop.modelEvalStop) throw stop;
        const message = `${cell} の数式: ${stop.detail}`;
        if(mustCompute){
          report("error", stop.code, message, rowId, period);
          tainted.add(cell);
        }else report("warning", stop.code, message, rowId, period);
        continue;
      }
      if(value === null){
        if(nulls.some(cause => tainted.has(cause))) tainted.add(cell);
        else if(mustCompute && !nullAllowed.has(rowId)){
          report("error", "NULL_FORECAST", `${cell} の数式が null になった。null だった参照: ${[...new Set(nulls)].join(", ")}`, rowId, period);
          tainted.add(cell);
        }
        continue;
      }
      if(period === null) values[rowId] = value + 0;
      else values[rowId][period] = value + 0;
    }
  }

  for(const row of doc.rows){
    if(row.kind !== "check") continue;
    const given = number(row.tolerance);
    const tolerance = given === null ? MODEL_EVAL_DEFAULT_TOLERANCE : given;
    for(const periodId of row.isScalar ? [null] : periodIds){
      const value = periodId === null ? values[row.id] : values[row.id][periodId];
      if(value !== null && Math.abs(value) > tolerance){
        report("error", "CHECK_FAILED", `${name(row.id, periodId)} のチェックが外れた。値 ${value} の絶対値が許容 ${tolerance} を超える`, row.id, periodId);
      }
    }
  }
  if(doc.valuation){
    for(const args of plan.dateWarnings) report("warning", ...args);
    modelValuationWarnings(doc.valuation, values, forecast, report);
  }
  return {values, issues};
}

if(typeof module !== "undefined" && module.exports){
  module.exports = {modelEvaluate};
}
