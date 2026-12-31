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
const MODEL_EVAL_FORECAST_JUMP_ANCHORS = ["net_sales", "gross_profit", "sga"];
const MODEL_EVAL_FORECAST_JUMP_BOUNDS = [0.5, 2];

function modelEvalTightness(node){
  return MODEL_EVAL_TIGHTNESS[node[0]] || 6;
}

function modelEvalChildren(node){
  const op = node[0];
  if(op === "if") return [node[1], node[2], node[3]];
  if(MODEL_EVAL_VARIADIC.has(op)) return node[1];
  if(op === "neg" || op === "abs" || op === "not" || op === "round") return [node[1]];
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
  if(op === "cell") return node[1];
  if(op === "val") return `val(${node[1]}, "${node[2]}")`;
  if(op === "market") return `market("${node[1]}")`;
  if(op === "prev" || op === "yoy") return `${op}(${node[1]})`;
  if(op === "lag") return `lag(${node[1]}, ${node[2]})`;
  if(op === "neg") return `-${part(node[1], 4)}`;
  if(op === "^") return `${part(node[1], 6)} ^ ${part(node[2], 4)}`;
  if(op in MODEL_EVAL_TIGHTNESS){
    const tight = MODEL_EVAL_TIGHTNESS[op];
    return `${part(node[1], tight === 1 ? 2 : tight)} ${op} ${part(node[2], tight + 1)}`;
  }
  if(MODEL_EVAL_VARIADIC.has(op)) return `${op}(${node[1].map(modelEvalText).join(", ")})`;
  if(op === "round") return node[2] === 0 ? `round(${modelEvalText(node[1])})` : `round(${modelEvalText(node[1])}, ${node[2]})`;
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

function modelEvalNumber(value){
  return Number.isFinite(value) ? value : null;
}

function modelEvalFormula(tree, grid, periods, index, annual, market, nulls){
  const source = node => {
    const op = node[0];
    if(op === "cell") return periods[index];
    if(op === "prev" || op === "yoy" || op === "lag"){
      if(annual && op === "lag") return null;
      const at = index - (annual ? 1 : Number(node[2]));
      return at >= 0 ? periods[at] : null;
    }
    if(op === "val" && !annual) return node[2];
    return null;
  };
  const cellOf = node => {
    const period = source(node);
    return period ? `${node[1]}@${period}` : null;
  };
  const shown = cell => {
    const [row, period] = cell.split("@");
    return String(grid[period][row]);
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
  const ev = node => {
    const op = node[0];
    switch(op){
      case "num": return node[1];
      case "market": {
        const value = modelEvalNumber(market[node[1]]);
        if(value === null) nulls.push(modelEvalText(node));
        return value;
      }
      case "cell": case "prev": case "yoy": case "lag": case "val": {
        const period = source(node);
        if(period === null){
          nulls.push(modelEvalText(node));
          return null;
        }
        const value = grid[period][node[1]];
        if(value === null) nulls.push(`${node[1]}@${period}`);
        return value;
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
      default: {
        const a = ev(node[1]);
        const b = ev(node[2]);
        return a === null || b === null ? null : binary(node, a, b);
      }
    }
  };

  return ev(tree);
}

function modelEvalPins(overrides, plan, report){
  const pins = Object.create(null);
  const object = v => v !== null && typeof v === "object" && !Array.isArray(v);
  if(overrides == null) return pins;
  if(!object(overrides)){
    report("error", "SCHEMA", "overrides は {行 id: {期 id: 数値}} の形で書く");
    return pins;
  }
  const periods = new Set([...plan.quarters, ...plan.annuals].map(p => p.id));
  for(const [row, values] of Object.entries(overrides)){
    if(!Object.hasOwn(plan.values, row)){
      report("error", "UNKNOWN_ROW", `上書き先の行 ${row} は rows に無い`, row);
    }else if(!object(values)){
      report("error", "SCHEMA", `行 ${row} の上書きは {期 id: 数値} の形で書く`, row);
    }else{
      pins[row] = {};
      for(const [period, value] of Object.entries(values)){
        if(!periods.has(period)){
          report("error", "UNKNOWN_PERIOD", `行 ${row} の上書き先の期 ${period} は無い`, row, period);
        }else if(!Number.isFinite(value)){
          report("error", "SCHEMA", `${row}@${period} の上書きは有限な数値で書く`, row, period);
        }else pins[row][period] = value;
      }
    }
  }
  return pins;
}

function modelEvalExpand(plan, pins, base, report){
  const actual = new Set(plan.quarters.filter(q => q.isActual).map(q => q.id));
  for(const [row, cells] of Object.entries(pins)){
    for(const {id: fy, quarterIds: ids, hasForecast} of plan.annuals){
      if(!(fy in cells) || !hasForecast) continue;
      let target = cells[fy];
      const future = ids.filter(q => !actual.has(q));
      let total = null;
      if(plan.aggs[row] === "sum"){
        if(future.length < 4){
          for(const q of ids) if(actual.has(q)) target -= cells[q] ?? base[q][row] ?? 0;
          target /= future.length;
        }else{
          const amounts = ids.map(q => base[q][row]);
          if(!amounts.includes(null)) total = amounts.reduce((s, v) => s + v, 0);
          if(!total || !Number.isFinite(total)){
            total = null;
            target /= 4;
          }
        }
      }
      for(const q of future){
        if(q in cells) continue;
        const value = total ? base[q][row] / total * target : target;
        if(Number.isFinite(value)) cells[q] = value;
        else report("error", "NOT_FINITE", `${row}@${q} の通期配分が有限な数にならない`, row, q);
      }
    }
  }
}

function modelEvalQuarters(plan, actual, market, pins, allowed, report){
  const ids = plan.quarters.map(q => q.id);
  const index = new Map(ids.map((q, i) => [q, i]));
  const grid = Object.fromEntries(ids.map(q => [q, {}]));
  for(const [row, q] of plan.steps){
    if(actual[q] && Object.hasOwn(actual[q], row)){
      grid[q][row] = actual[q][row];
      continue;
    }
    const cells = plan.values[row] ?? {};
    let value = pins[row]?.[q] ?? cells[q] ?? null;
    if(value === null && Object.hasOwn(plan.formulas, row) && !(actual[q] && Object.hasOwn(cells, q))){
      const nulls = [];
      try{
        value = modelEvalFormula(plan.formulas[row], grid, ids, index.get(q), false, market, nulls);
        if(value === null && !actual[q] && !allowed.has(row)){
          const causes = [...new Set(nulls)].join(", ");
          report("error", "NULL_FORECAST", `${row}@${q} の数式が null になった。null だった参照: ${causes}`, row, q);
        }
      }catch(exc){
        if(!exc.modelEvalStop) throw exc;
        report(actual[q] ? "warning" : "error", exc.code, `${row}@${q} の数式: ${exc.detail}`, row, q);
      }
    }
    grid[q][row] = value;
  }
  return grid;
}

function modelEvalJumps(plan, grid, report){
  const split = plan.quarters.filter(q => q.isActual).length;
  const before = plan.quarters[split - 1].id, after = plan.quarters[split].id;
  const [low, high] = MODEL_EVAL_FORECAST_JUMP_BOUNDS;
  for(const key of MODEL_EVAL_FORECAST_JUMP_ANCHORS){
    if(!plan.anchors.includes(key)) continue;
    const actual = grid[before][key], forecast = grid[after][key];
    if(actual === null || forecast === null || actual <= 0 || forecast <= 0) continue;
    if(forecast < actual * low || forecast > actual * high){
      report("warning", "FORECAST_JUMP", `${key}@${after} の予想 ${forecast} が直前の実績 ${key}@${before} = ${actual} の ${low}〜${high} 倍を外れた。単位か式のつなぎの誤りかもしれない`, key, after);
    }
  }
}

function modelEvalAnnuals(plan, quarters, market, report){
  const ids = plan.annuals.map(y => y.id);
  const annuals = {};
  for(const [i, year] of plan.annuals.entries()){
    const fy = year.id;
    annuals[fy] = {};
    for(const row of plan.annualOrder){
      const agg = plan.aggs[row];
      const cells = year.quarterIds.map(q => quarters[q][row]);
      let value = null;
      try{
        if(agg === "formula"){
          value = modelEvalFormula(plan.formulas[row], annuals, ids, i, true, market, []);
        }else if(agg === "end"){
          value = cells[3];
        }else if(!cells.includes(null)){
          const total = modelEvalFold("sum", cells);
          value = agg === "avg" ? total / 4 : total;
        }
      }catch(exc){
        if(!exc.modelEvalStop) throw exc;
        report(year.hasForecast ? "error" : "warning", exc.code, `${row}@${fy} の通期計算: ${exc.detail}`, row, fy);
      }
      annuals[fy][row] = value;
    }
  }
  return annuals;
}

function modelEvalValuations(annuals, anchors, market, guidance){
  const number = modelEvalNumber;
  const price = number(market.price), cap = number(market.marketCapM), cash = number(market.netCashM);
  const evM = cap !== null && cash !== null ? number(cap - cash) : null;
  const result = {};
  for(const [fy, values] of Object.entries(annuals)){
    const {eps, operating_income: op} = values;
    let guidanceDiff = null;
    if(guidance?.fy === fy){
      guidanceDiff = {};
      for(const key of anchors){
        const target = number(guidance[key]);
        if(target !== null && values[key] !== null){
          const diff = values[key] - target;
          guidanceDiff[key] = {diff: number(diff), pct: target ? number(diff / Math.abs(target)) : null};
        }
      }
    }
    result[fy] = {
      per: price > 0 && eps > 0 ? number(price / eps) : null,
      evM,
      evEbit: evM !== null && op > 0 ? number(evM / op) : null,
      guidanceDiff,
    };
  }
  return result;
}

function modelEvaluate(doc, plan, overrides, market, actuals){
  market ??= {price: 1000, netShares: 1000000, netCashM: 0};
  const actual = {};
  for(const {id: q, isActual} of plan.quarters){
    if(!isActual) continue;
    actual[q] = {};
    for(const key of plan.anchors){
      actual[q][key] = doc.actualOverrides?.[q]?.[key]?.value ?? modelEvalNumber(actuals?.quarters?.[q]?.[key]);
    }
  }
  const issues = [];
  const report = (level, code, message, rowId, periodId) => {
    const issue = {level, code, message};
    if(rowId != null) issue.rowId = rowId;
    if(periodId != null) issue.periodId = periodId;
    issues.push(issue);
  };
  for(const entry of plan.warnings) report("warning", ...entry);
  const allowed = new Set(doc.rows.filter(r => r.allowNull).map(r => r.id));
  const pins = modelEvalPins(overrides, plan, report);
  let base = {};
  if(Object.entries(pins).some(([row, cells]) =>
    plan.aggs[row] === "sum" && plan.annuals.some(y => y.hasForecast && y.id in cells))){
    base = modelEvalQuarters(plan, actual, market, Object.create(null), allowed, () => {});
  }
  modelEvalExpand(plan, pins, base, report);
  const grid = modelEvalQuarters(plan, actual, market, pins, allowed, report);
  modelEvalJumps(plan, grid, report);
  if(doc.segments){
    for(const {id:q, isActual} of plan.quarters){
      if(isActual) continue;
      for(const [key, anchor] of [["salesRow","net_sales"],["profitRow","operating_income"]]){
        const values = doc.segments.items.map(s => grid[q][s[key]]);
        const target = grid[q][anchor];
        if(values.includes(null) || target == null || Math.abs(values.reduce((a,b) => a+b, 0) - target) > 0.001){
          report("error", "SEGMENT_TOTAL", `${q} の事業別予想と ${anchor} が不一致。調整額も確認`, anchor, q);
        }
      }
    }
  }
  const annuals = modelEvalAnnuals(plan, grid, market, report);
  const quarters = {};
  for(const row of Object.keys(plan.aggs)){
    quarters[row] = Object.fromEntries(plan.quarters.map(q => [q.id, grid[q.id][row]]));
  }
  const valuations = modelEvalValuations(annuals, plan.anchors, market, actuals?.guidance);
  return {computed: {quarters, annuals, valuations}, issues};
}

if(typeof module !== "undefined" && module.exports){
  module.exports = {modelEvaluate};
}
