#!/usr/bin/env python3
"""Этап 2.1 — доработка мейкер mean-reversion (5м, long/short).

Что добавляем к базовому mr_ls из backtest.py:
  * фильтр тренда: лонг только если close > MA(trend), шорт только если < MA(trend);
  * адаптивные выходы: TP/SL в единицах сигма-отклонения σ (вместо TP=mean),
  * опциональная просадка лимитки (entry_offset) — место для мейкера глубже в откат;
  * ограничение времени в позиции (max_hold).

Схема отбора: сетка параметров гоняется ТОЛЬКО на train (первые 2/3),
топ-конфиги проверяются на test (последняя 1/3) — защита от подгонки.

Запуск: python3 analysis/mr_improve.py
"""
import json, math, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backtest import load, MAKER, TAKER, FUNDING_PER_BAR, CACHE, stats

TF = 5

def rolling_stats(closes, n):
    """Для каждого i: mean/std окна closes[i-n:i] (прошлые бары, без подглядывания)."""
    N = len(closes)
    mean = [0.0] * N
    std = [0.0] * N
    s = 0.0; s2 = 0.0
    for i in range(N):
        if i > 0:
            x = closes[i - 1]
            s += x; s2 += x * x
            if i > n:
                y = closes[i - n - 1]
                s -= y; s2 -= y * y
        k = min(i, n)
        if k > 1:
            m = s / k
            v = s2 / k - m * m
            mean[i] = m
            std[i] = math.sqrt(v) if v > 0 else 0.0
    return mean, std

def rolling_ma(closes, n):
    N = len(closes)
    ma = [0.0] * N
    s = 0.0
    for i in range(N):
        if i > 0:
            s += closes[i - 1]
            if i > n:
                s -= closes[i - n - 1]
        k = min(i, n)
        if k > 0:
            ma[i] = s / k
    return ma

def run(bars, mean, std, ma, lookback=120, z_in=2.0, k_sl=3.5, k_tp=None,
        max_hold=90, cancel=10, trend_n=0, entry_offset=0.0, vol_max=None):
    """k_tp=None → TP на средней (mean reversion к среднему)."""
    trades = []
    n = len(bars)
    in_pos = False
    side = 0
    pending = None  # (limit, age, side, mean, std)
    entry = sl = tp = 0.0
    held = 0
    for i in range(lookback + 1, n):
        o, h, l, c = bars[i]
        if in_pos:
            held += 1
            if side == 1:
                hit_sl = l <= sl; hit_tp = h >= tp
            else:
                hit_sl = h >= sl; hit_tp = l <= tp
            if hit_sl:
                t = type('T', (), {})()
                t.pnl = side * (sl - entry) / entry - TAKER - MAKER - held * FUNDING_PER_BAR[TF]
                t.bars = held; t.exit_reason = 'sl'; trades.append(t); in_pos = False
            elif hit_tp:
                t = type('T', (), {})()
                t.pnl = side * (tp - entry) / entry - MAKER - MAKER - held * FUNDING_PER_BAR[TF]
                t.bars = held; t.exit_reason = 'tp'; trades.append(t); in_pos = False
            elif held >= max_hold:
                t = type('T', (), {})()
                t.pnl = side * (c - entry) / entry - TAKER - MAKER - held * FUNDING_PER_BAR[TF]
                t.bars = held; t.exit_reason = 'time'; trades.append(t); in_pos = False
            continue
        j = i - 1
        m = mean[j]; sd = std[j]
        if sd == 0 or m == 0: continue
        z = (closes[j] - m) / sd
        # фильтр волатильности: σ/mean не выше vol_max (отсев аномальных баров)
        if vol_max is not None and sd / m > vol_max:
            continue
        # фильтр тренда
        if trend_n and ma[j] > 0:
            allow_long = closes[j] > ma[j]
            allow_short = closes[j] < ma[j]
        else:
            allow_long = allow_short = True
        if pending is None:
            if z <= -z_in and allow_long:
                pending = (closes[j] * (1 - entry_offset), 0, 1, m, sd)
            elif z >= z_in and allow_short:
                pending = (closes[j] * (1 + entry_offset), 0, -1, m, sd)
        if pending:
            price, age, s_, m_, sd_ = pending
            filled = (l <= price) if s_ == 1 else (h >= price)
            if filled:
                if s_ == 1:
                    entry = min(o, price)
                    sl = entry - k_sl * sd_
                    tp = (m_ - 0) if k_tp is None else entry + k_tp * sd_
                else:
                    entry = max(o, price)
                    sl = entry + k_sl * sd_
                    tp = m_ if k_tp is None else entry - k_tp * sd_
                side = s_; in_pos = True; held = 0; pending = None
            else:
                age += 1
                pending = (price, age, s_, m_, sd_) if age < cancel else None
    return trades

closes = None  # устанавливается в main

def prep(bars, lookback, trend_n):
    global closes
    closes = [b[3] for b in bars]
    mean, std = rolling_stats(closes, lookback)
    ma = rolling_ma(closes, trend_n) if trend_n else []
    return mean, std, ma

def evaluate(data, cfg):
    """data: list of (bars, closes, mean, std, ma) — по парам."""
    global closes
    all_trades = []
    for bars, cls_, mean, std, ma in data:
        closes = cls_
        all_trades.extend(run(bars, mean, std, ma, **cfg))
    return stats(all_trades), all_trades

def main():
    pairs = sorted({f.rsplit('_', 1)[0] for f in os.listdir(CACHE) if f.endswith(f'_{TF}m.json')})
    raw = {}
    print('загрузка пар...', flush=True)
    for p in pairs:
        bars = load(p, TF)
        raw[p] = bars
    # сплит по времени: train = первые 2/3, test = последняя 1/3
    train, test = {}, {}
    for p, bars in raw.items():
        h = len(bars) * 2 // 3
        train[p] = bars[:h]
        test[p] = bars[h:]

    grid = []
    for lookback in (120, 288):
        for z_in in (2.0, 2.5):
            for k_sl, k_tp in ((3.5, None), (2.0, 1.0), (1.0, 1.0)):
                for trend_n in (0, 200, 480):
                    for max_hold in (24, 90):
                        grid.append(dict(lookback=lookback, z_in=z_in, k_sl=k_sl, k_tp=k_tp,
                                         max_hold=max_hold, trend_n=trend_n))

    # предпочтение — простота: сначала проверим «без фильтра» как ориентир
    print(f'сетка: {len(grid)} конфигов; train...', flush=True)
    train_data_cache = {}
    res = []
    for gi, cfg in enumerate(grid):
        key = (cfg['lookback'], cfg['trend_n'])
        if key not in train_data_cache:
            train_data_cache[key] = []
            for p in pairs:
                bars = train[p]
                cls_ = [b[3] for b in bars]
                mean, std = rolling_stats(cls_, cfg['lookback'])
                ma = rolling_ma(cls_, cfg['trend_n']) if cfg['trend_n'] else []
                train_data_cache[key].append((bars, cls_, mean, std, ma))
        st, _ = evaluate(train_data_cache[key], cfg)
        res.append((cfg, st))
        if gi % 12 == 0:
            print(f'  {gi}/{len(grid)} best so far: {max(r[1].get("n",0) and r[1].get("avg_pnl_pct",-9) for r in res):+.4f}%', flush=True)

    # полная таблица — в файл (для анализа)
    json.dump([{'cfg': c, 'train': s} for c, s in res],
              open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mr_improve_train_all.json'), 'w'),
              ensure_ascii=False, indent=1)

    # топ-8 по train (с минимумом сделок 300)
    cand = [r for r in res if r[1].get('n', 0) >= 300]
    cand.sort(key=lambda r: r[1]['avg_pnl_pct'], reverse=True)
    print('\n=== ТОП-8 на train ===')
    for cfg, st in cand[:8]:
        print(f"n={st['n']:5} win={st['win_rate']:.3f} avg={st['avg_pnl_pct']:+.4f}% PF={st['profit_factor']} "
              f"| lb={cfg['lookback']} z={cfg['z_in']} ksl={cfg['k_sl']} ktp={cfg['k_tp']} tr={cfg['trend_n']} hold={cfg['max_hold']}")

    # валидация топ-8 на test
    print('\n=== ТОП-8 на TEST (невидимые данные) ===')
    test_data_cache = {}
    out = []
    for cfg, st_tr in cand[:8]:
        key = (cfg['lookback'], cfg['trend_n'])
        if key not in test_data_cache:
            test_data_cache[key] = []
            for p in pairs:
                bars = test[p]
                cls_ = [b[3] for b in bars]
                mean, std = rolling_stats(cls_, cfg['lookback'])
                ma = rolling_ma(cls_, cfg['trend_n']) if cfg['trend_n'] else []
                test_data_cache[key].append((bars, cls_, mean, std, ma))
        st_te, _ = evaluate(test_data_cache[key], cfg)
        out.append({'cfg': cfg, 'train': st_tr, 'test': st_te})
        print(f"n={st_te.get('n',0):5} win={st_te.get('win_rate','-')} avg={st_te.get('avg_pnl_pct','-'):+.4f}% "
              f"PF={st_te.get('profit_factor','-')} | lb={cfg['lookback']} z={cfg['z_in']} ksl={cfg['k_sl']} ktp={cfg['k_tp']} tr={cfg['trend_n']} hold={cfg['max_hold']}")

    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mr_improve_results.json'), 'w'),
              ensure_ascii=False, indent=1)

if __name__ == '__main__':
    main()
