const {
    events,
    controls,
    paths,
    t,
    ops,
  } = require(require("node:path").resolve(process.argv[2])),
  hs = [0, 1, 5, 20, 30, 40, 60, 61, 65, 90, 120],
  log = console.log,
  idx = Object.fromEntries(t.map(([d], i) => [d, i]));
const mean = (a) => a.reduce((s, v) => s + v, 0) / a.length,
  pct = (x) => +(100 * x).toFixed(2),
  fmt = (x) => +x.toFixed(2);
const A = events.filter((x) => x[22] != null),
  C = controls.filter((x) => x[16] != null);
function stats(a, f = (x) => x[22], lag = 3) {
  let v = a.map(f),
    m = mean(v),
    z = Array(120).fill(0),
    n = z.slice();
  a.forEach((x, i) => {
    let k = (+x[1].slice(0, 4) - 2017) * 12 + Number(x[1].slice(5, 7)) - 1;
    z[k] += v[i] - m;
    n[k]++;
  });
  let s = 0;
  for (let i = 0; i < 120; i++) {
    s += z[i] ** 2;
    for (let j = 1; j <= Math.min(i, lag); j++)
      s += 2 * (1 - j / (lag + 1)) * z[i] * z[i - j];
  }
  let se = Math.sqrt(s) / v.length;
  return [
    a.length,
    pct(m),
    pct(m - 1.96 * se),
    pct(m + 1.96 * se),
    fmt(m / se),
    pct(mean(v.map((x) => +(x > 0)))),
  ];
}
function show(k, a, f) {
  log(k, ...stats(a, f));
}
let yr = (x) => +x[1].slice(0, 4);
for (let y = 2017; y <= 2026; y++)
  show(
    y,
    A.filter((x) => yr(x) == y)
  );
for (let a of [
  A,
  A.filter((x) => yr(x) < 2021),
  A.filter((x) => yr(x) >= 2021),
  A.filter((x) => yr(x) >= 2023),
  A.filter((x) => yr(x) >= 2025),
]) {
  show("gross", a);
  show("net", a, (x) => x[22] - 0.005);
  show("abs", a, (x) => x[27] - 0.005);
  show(
    "drop5",
    a
      .slice()
      .sort((x, y) => x[22] - y[22])
      .slice(0, Math.floor(0.95 * a.length)),
    (x) => x[22] - 0.005
  );
}
for (let [k, f] of Object.entries({
  noLimit: (x) => !x[13],
  onePrice: (x) => x[31],
  FY: (x) => x[2],
  next: (x) => x[2] && x[10] >= 0.1,
  otherFY: (x) => x[2] && x[10] < 0.1,
  mid: (x) => !x[2],
  opflat: (x) => !x[2] && x[8] === 0,
  opUp: (x) => !x[2] && x[8] >= 0.05,
  large: (x) => x[5] >= 5,
  strict: (x) => x[4] / (1 + x[12]) >= 0.035,
  low: (x) => x[4] < 0.04,
  high: (x) => x[4] >= 0.05,
  rep: (x) => x[9],
  only: (x) => !x[9],
  recent: (x) => yr(x) == 2026 && !x[13],
}))
  show(k, A.filter(f));
for (let j of [17, 18, 19, 20, 21, 22, 25, 26])
  show(
    "day" + j,
    events.filter((x) => x[j] != null),
    (x) => x[j]
  );
for (let [j, k] of [
  [17, 23],
  [18, 24],
  [20, 22],
  [20, 25],
  [22, 26],
]) {
  let a = events.filter((x) => x[j] != null && x[k] != null && x[29] > 0);
  let r = (x) => {
    let i = idx[x[1]] + 1;
    let b = (h) => t[i + hs[h - 16]][1] / t[i][1];
    return (x[k] + b(k)) / (x[j] + b(j)) - b(k) / b(j) - 0.005;
  };
  show("delay" + j + "-" + k, a, r);
  show(
    "2026",
    a.filter((x) => yr(x) == 2026),
    r
  );
}
show(
  "close",
  A,
  (x) => (1 + x[27]) / (1 + x[16]) - ((1 + x[28]) * x[32]) / x[33] - 0.005
);
show(
  "zero",
  C.filter((x) => x[3] == 0),
  (x) => x[16]
);
show(
  "small",
  C.filter((x) => x[3] > 0),
  (x) => x[16]
);

show(
  "2018-20",
  A.filter((x) => yr(x) >= 2018 && yr(x) <= 2020)
);
show(
  "2026 net",
  A.filter((x) => yr(x) == 2026),
  (x) => x[22] - 0.005
);
log("issuers", new Set(A.map((x) => x[0])).size);
for (let a of [
  A,
  A.filter((x) => yr(x) >= 2023),
  A.filter((x) => yr(x) == 2026),
]) {
  let v = a.map((x) => x[22] - 0.005).sort((a, b) => a - b);
  log([0.05, 0.5, 0.95].map((p) => pct(v[Math.floor(p * v.length)])));
  show(
    "first",
    a.filter((x) => !x[13]),
    (x) => x[17] - 0.005
  );
}
for (let a of [
  A,
  A.filter((x) => x[1].slice(5, 7) == "11"),
  A.filter((x) => yr(x) >= 2021 && x[1].slice(5, 7) == "11"),
]) {
  let f = (x) => {
    let i = idx[x[1]] + 1,
      b = t[i + 30][1] / t[i][1];
    return (1 + x[27]) / (x[20] + b) - (1 + x[28]) / b - 0.005;
  };
  show("late", a, f);
  log(
    "late by year",
    Array.from({ length: 10 }, (_, i) =>
      pct(mean(a.filter((x) => yr(x) == 2017 + i).map(f)))
    )
  );
}
for (let lag of [3, 6, 12])
  log(
    "HAC",
    lag,
    stats(A, (x) => x[22] - 0.005, lag)
  );
for (let a of [
  A,
  A.filter((x) => yr(x) >= 2021),
  A.filter((x) => yr(x) >= 2023),
]) {
  let m = a.reduce((o, x) => {
    (o[x[1].slice(0, 7)] ??= []).push(x);
    return o;
  }, {});
  log(
    "months",
    Object.keys(m).length,
    pct(mean(Object.values(m).map((b) => mean(b.map((x) => x[22])))))
  );
}

for (let mode = 0; mode < 5; mode++) {
  let pairs = [];
  for (let x of A)
    if (x[9] && x[15] != null) {
      let pool = C.filter(
        (y) =>
          x[0] != y[0] &&
          y[15] != null &&
          x[2] == y[2] &&
          Math.abs(idx[x[1]] - idx[y[1]]) <= 10 &&
          ((mode != 1 && mode != 2) || x[6] == y[6]) &&
          (mode != 3 || y[3] > 0) &&
          (mode != 4 || y[3] == 0)
      );
      let score = (y) =>
        Math.abs(x[4] - y[4]) / 0.01 +
        Math.abs(Math.log(x[5] / y[5])) / 2 +
        Math.abs(x[14] - y[14]) / 0.15 +
        Math.abs(idx[x[1]] - idx[y[1]]) / 10 +
        (mode == 1 ? 0 : Math.abs(x[15] - y[15]) / 0.03);
      pool = pool
        .filter((y) => mode == 1 || Math.abs(x[15] - y[15]) <= 0.025)
        .sort((a, b) => score(a) - score(b));
      if (pool.length) {
        let y = pool[0];
        pairs.push([...x, y[16], y[15], y[0] + y[1]]);
      }
    }
  let diff = (x) => x[22] - x[34];
  show("match" + mode, pairs, diff);
  log(
    "unique",
    new Set(pairs.map((x) => x[36])).size,
    "gap",
    pct(mean(pairs.map((x) => x[15] - x[35])))
  );
  show(
    "recent",
    pairs.filter((x) => yr(x) == 2026),
    diff
  );
}

let calendar = t.map(() => []),
  bad = 0,
  lookup = new Map(A.map((x) => [x[0] + x[1], x]));
for (let [c, d, raw] of paths) {
  let p = raw.split("|").map(Number),
    j = idx[d] + 1,
    x = lookup.get(c + d);
  if (x && Math.abs(p[60] / 1e4 - 1 - x[27]) > 0.00006) bad++;
  for (let i = 1; i < p.length; i++) if (!p[i]) p[i] = p[i - 1];
  if (p[0]) calendar[j].push({ c, p, j });
}
log("bad", bad);
function sim(start, weight, cost, delay) {
  let book = [],
    cash = 1,
    nav = 1,
    peak = 1,
    dd = 0,
    invest = [],
    turn = 0,
    bm = 1,
    count = 0,
    years = [],
    prev = 1,
    pb = 1;
  let first = t.findIndex((x) => x[0] >= start);
  for (let i = first; i < t.length; i++) {
    let value = (o) => o.qty * o.p[i - o.j];
    book = book.filter((o) => {
      if (i - o.j < 60 + delay) return true;
      cash += value(o) * (1 - cost / 2);
      return false;
    });
    nav = cash + book.reduce((s, o) => s + value(o), 0);
    let batch = calendar[i - delay].filter(
      (x) => !book.some((o) => o.c == x.c) && x.p[delay]
    );
    let size = Math.min(weight * nav, cash / (1 + cost / 2) / batch.length);
    if (size > 1e-8)
      for (let o of batch) {
        book.push({ ...o, qty: size / o.p[delay] });
        cash -= size * (1 + cost / 2);
        turn += size / nav;
        count++;
      }
    invest.push(1 - cash / nav);
    peak = Math.max(peak, nav);
    dd = Math.min(dd, nav / peak - 1);
    if (i < t.length - 1) bm *= 1 + invest.at(-1) * (t[i + 1][1] / t[i][1] - 1);
    if (!t[i + 1] || t[i][0].slice(0, 4) != t[i + 1][0].slice(0, 4)) {
      years.push(pct(nav / prev - bm / pb));
      prev = nav;
      pb = bm;
    }
  }
  let ann = (v) =>
    pct(
      v **
        (365.25 /
          ((Date.parse(t.at(-1)[0]) - Date.parse(t[first][0])) / 86400000)) -
        1
    );
  log(
    start,
    weight,
    cost,
    count,
    pct(mean(invest)),
    ann(nav),
    ann(bm),
    ann(t.at(-1)[1] / t[first][1]),
    pct(dd),
    years
  );
}
for (let y of ["2017", "2021", "2023", "2026"])
  for (let w of [0.01, 0.02]) for (let c of [0.005, 0.01]) sim(y, w, c, 0);

let om = new Map(ops.map(([c, d, v]) => [c + d, v])),
  op = (x) => om.get(x[0] + x[1]);
for (let a of [A.filter((x) => x[9] && x[2]), A.filter((x) => x[9] && !x[2])]) {
  show(
    "flat",
    a.filter((x) => op(x) != null && Math.abs(op(x)) < 0.05)
  );
  show(
    "up",
    a.filter((x) => op(x) >= 0.05)
  );
  show(
    "down",
    a.filter((x) => op(x) < -0.05)
  );
}
for (let mode = 0; mode < 3; mode++) {
  let pairs = [];
  for (let x of A)
    if (x[9] && x[15] != null) {
      let pool = C.filter(
        (y) =>
          op(x) != null &&
          op(y) != null &&
          Math.abs(op(x) - op(y)) <= 0.05 &&
          x[0] != y[0] &&
          y[15] != null &&
          x[2] == y[2] &&
          Math.abs(idx[x[1]] - idx[y[1]]) <= 10 &&
          ((mode != 1 && mode != 2) || x[6] == y[6]) &&
          (mode != 3 || y[3] > 0) &&
          (mode != 4 || y[3] == 0)
      );
      let score = (y) =>
        Math.abs(x[4] - y[4]) / 0.01 +
        Math.abs(Math.log(x[5] / y[5])) / 2 +
        Math.abs(x[14] - y[14]) / 0.15 +
        Math.abs(idx[x[1]] - idx[y[1]]) / 10 +
        (mode == 1 ? 0 : Math.abs(x[15] - y[15]) / 0.03);
      pool = pool
        .filter((y) => mode == 1 || Math.abs(x[15] - y[15]) <= 0.025)
        .sort((a, b) => score(a) - score(b));
      if (pool.length) {
        let y = pool[0];
        pairs.push([...x, y[16], y[15], y[0] + y[1]]);
      }
    }
  let diff = (x) => x[22] - x[34];
  show("match" + mode, pairs, diff);
  log(
    "unique",
    new Set(pairs.map((x) => x[36])).size,
    "gap",
    pct(mean(pairs.map((x) => x[15] - x[35])))
  );
  show(
    "recent",
    pairs.filter((x) => yr(x) == 2026),
    diff
  );
}
