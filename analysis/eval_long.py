#!/usr/bin/env python3
"""Этап 2.3 — оценка на расширенной выборке: 365 дней 5м × 12 пар.

Схема:
  * данные делятся по времени: train = первые 3 квартала, test = последний квартал;
  * на train гоняется та же сетка MR, что в mr_improve.py + mom_ls + base_ls;
  * топ-8 конфигов MR по train валидируются на test;
  * отдельно — стабильность по кварталам (4 квартала) для лучших конфигов
    и базлайнов: год разбит на 4 равные части, avg на сделку в каждой.

Запуск: python3 analysis/eval_long.py
"""
import json, math, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from backtest import load, MAKER, TAKER, FUNDING_PER_BAR, stats, run_mom_ls, run_base_ls
import mr_improve as M

TF = 5
CACHE = os.path.join(HERE, 'cache_klines_long')
OUT = os.path.join(HERE, 'eval_long_results.json')


def quarterly(bars, nq=4):
    """Делит бары на nq равных частей по времени."""
    size = len(bars) // nq
    return [bars[i * size:(i + 1) * size] for i in range(nq)]


def build_data(pairs, bars_map, lookback, trend_n):
    data = []
    for p in pairs:
        bars = bars_map[p]
        cls_ = [b[3] for b in bars]
        mean, std = M.rolling_stats(cls_, lookback)
        ma = M.rolling_ma(cls_, trend_n) if trend_n else []
        data.append((bars, cls_, mean, std, ma))
    return data


def main():
    pairs = sorted({f.rsplit('_', 1)[0] for f in os.listdir(CACHE) if f.endswith(f'_{TF}m.json')})
    bars_map = {}
    print('загрузка...', flush=True)
    def load_long(pair, tf):
        k = json.load(open(os.path.join(CACHE, f'{pair}_{tf}m.json')))
        return [(float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in k]
    for p in pairs:
        bars_map[p] = load_long(p, TF)
    n_bars = len(bars_map[pairs[0]])
    print(f'{len(pairs)} пар × {n_bars} баров (~{n_bars*TF//1440} дней)', flush=True)

    quarters = {p: quarterly(bars_map[p]) for p in pairs}

    # --- сетка MR (как в mr_improve) + базлайны ---
    grid = []
    for lookback in (120, 288):
        for z_in in (2.0, 2.5):
            for k_sl, k_tp in ((3.5, None), (2.0, 1.0), (1.0, 1.0)):
                for trend_n in (0, 200, 480):
                    for max_hold in (24, 90):
                        grid.append(dict(lookback=lookback, z_in=z_in, k_sl=k_sl, k_tp=k_tp,
                                         max_hold=max_hold, trend_n=trend_n))

    # train = первые 3 квартала, test = 4-й
    train_bars = {p: sum((q for q in quarters[p][:3]), []) for p in pairs}
    test_bars = {p: quarters[p][3] for p in pairs}

    res = []
    cache = {}
    print(f'сетка MR: {len(grid)} конфигов, train...', flush=True)
    for gi, cfg in enumerate(grid):
        key = (cfg['lookback'], cfg['trend_n'])
        if key not in cache:
            cache[key] = build_data(pairs, train_bars, cfg['lookback'], cfg['trend_n'])
        st, _ = M.evaluate(cache[key], cfg)
        res.append((cfg, st))
        if gi % 18 == 0:
            print(f'  {gi}/{len(grid)}', flush=True)

    cand = [r for r in res if r[1].get('n', 0) >= 500]
    cand.sort(key=lambda r: r[1]['avg_pnl_pct'], reverse=True)
    print('\n=== ТОП-8 MR на train (3 квартала, n>=500) ===')
    for cfg, st in cand[:8]:
        print(f"n={st['n']:5} win={st['win_rate']:.3f} avg={st['avg_pnl_pct']:+.4f}% PF={st['profit_factor']} "
              f"| lb={cfg['lookback']} z={cfg['z_in']} ksl={cfg['k_sl']} ktp={cfg['k_tp']} tr={cfg['trend_n']} hold={cfg['max_hold']}")

    print('\n=== ТОП-8 MR на test (4-й квартал) ===')
    results = {'mr_grid': []}
    for cfg, st_tr in cand[:8]:
        tdata = build_data(pairs, test_bars, cfg['lookback'], cfg['trend_n'])
        st_te, _ = M.evaluate(tdata, cfg)
        # поквартальная стабильность train-конфига
        q_stats = []
        for qi in range(4):
            qb = {p: quarters[p][qi] for p in pairs}
            qd = build_data(pairs, qb, cfg['lookback'], cfg['trend_n'])
            qs, _ = M.evaluate(qd, cfg)
            q_stats.append({'q': qi + 1, **{k: qs.get(k) for k in ('n', 'avg_pnl_pct', 'win_rate')}})
        results['mr_grid'].append({'cfg': cfg, 'train': st_tr, 'test': st_te, 'quarters': q_stats})
        print(f"n={st_te.get('n',0):5} avg={st_te.get('avg_pnl_pct','-')}% | "
              f"lb={cfg['lookback']} z={cfg['z_in']} ksl={cfg['k_sl']} tr={cfg['trend_n']} hold={cfg['max_hold']} "
              f"| по кварталам: {[round(q['avg_pnl_pct'] or 0,3) for q in q_stats]}")

    # --- mom_ls и base_ls на годе: train/test ---
    print('\n=== mom_ls / base_ls (train 3q → test 4q) ===')
    for name, fn, kwargs in [
        ('mom_ls', run_mom_ls, dict(lookback=20, tp_r=2.0, sl_frac=0.6, max_hold=72)),
        ('base_ls', run_base_ls, dict(every=37, hold=45)),
    ]:
        tr = stats([t for p in pairs for t in fn(train_bars[p], TF, **kwargs)])
        te = stats([t for p in pairs for t in fn(test_bars[p], TF, **kwargs)])
        qs = []
        for qi in range(4):
            qb = {p: quarters[p][qi] for p in pairs}
            q = stats([t for p in pairs for t in fn(qb[p], TF, **kwargs)])
            qs.append({'q': qi + 1, **{k: q.get(k) for k in ('n', 'avg_pnl_pct', 'win_rate')}})
        results[name] = {'train': tr, 'test': te, 'quarters': qs}
        print(f"{name:7} train: n={tr.get('n',0)} avg={tr.get('avg_pnl_pct')}% | test: n={te.get('n',0)} avg={te.get('avg_pnl_pct')}%")
        print(f"        по кварталам: {[round(x['avg_pnl_pct'] or 0,3) for x in qs]}")

    json.dump(results, open(OUT, 'w'), ensure_ascii=False, indent=1)
    print('saved:', OUT, flush=True)


if __name__ == '__main__':
    main()
