#!/usr/bin/env python3
"""Этап 2 — мини-бэктест на кэшированных свечах Binance (data-api.binance.vision).

Стратегии (все long-only, перп, фиксированные параметры без оптимизации):
  mr    — мейкер mean-reversion: лимитный вход на откате z<=-2, тейк на средней,
          стоп по z<=-3.5 (тейкер), тайм-стоп 90 баров.
  mom   — тейкер-моментум (5м/15м): пробой Donchian-20, SL = 0.6*средний диапазон
          20 баров, TP = 2R (тейкер), тайм-стоп 72 бара.
  base  — базлайн: вход каждые 37 баров, выход через 45 баров, тейкер в обе стороны.
          Контроль: если у него ~0 или минус, а у стратегий плюс — модель честная.

Издержки (VIP0, round-trip-ноги):
  maker 0.02% за ногу, taker 0.05% за ногу; funding 0.01%/8ч пропорционально времени
  в позиции. Мейкер-ордер исполняется, если цена бара коснулась лимита (pessimistic
  same-bar rule: если на одном баре касаются и TP, и SL — считаем SL).

Запуск: python3 analysis/backtest.py  →  analysis/backtest_results.json + stdout.
"""
import json, math, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, 'cache_klines')
OUT = os.path.join(HERE, 'backtest_results.json')

MAKER = 0.0002
TAKER = 0.0005
FUNDING_PER_BAR = {1: 0.0001 * 1 / 480.0, 5: 0.0001 * 5 / 480.0, 15: 0.0001 * 15 / 480.0}

def load(pair, tf):
    path = os.path.join(CACHE, f'{pair}_{tf}m.json')
    k = json.load(open(path))
    # [open_time, o, h, l, c, ...] — берём только OHLC как float
    return [(float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in k]

class Trade:
    __slots__ = ('pnl', 'bars', 'exit_reason')

def run_mr(bars, tf, lookback=120, z_in=2.0, z_stop=3.5, max_hold=90, cancel=10):
    trades = []
    n = len(bars)
    closes = [b[3] for b in bars]
    in_pos = False
    pending = None  # (limit_price, bars_since_placed)
    entry = sl = tp = 0.0
    held = 0
    for i in range(lookback, n):
        o, h, l, c = bars[i]
        if in_pos:
            held += 1
            hit_sl = l <= sl
            hit_tp = h >= tp
            if hit_sl:                      # pessimistic: SL приоритетнее TP
                t = Trade(); t.pnl = (sl - entry) / entry - TAKER - MAKER - held * FUNDING_PER_BAR[tf]
                t.bars = held; t.exit_reason = 'sl'
                trades.append(t); in_pos = False
            elif hit_tp:
                t = Trade(); t.pnl = (tp - entry) / entry - MAKER - MAKER - held * FUNDING_PER_BAR[tf]
                t.bars = held; t.exit_reason = 'tp'
                trades.append(t); in_pos = False
            elif held >= max_hold:
                t = Trade(); t.pnl = (c - entry) / entry - TAKER - MAKER - held * FUNDING_PER_BAR[tf]
                t.bars = held; t.exit_reason = 'time'
                trades.append(t); in_pos = False
            continue
        # расчёт z по закрытию предыдущего бара (без подглядывания)
        j = i - 1
        window = closes[j - lookback:j]
        mean = sum(window) / lookback
        var = sum((x - mean) ** 2 for x in window) / lookback
        std = math.sqrt(var) if var > 0 else 0.0
        if std == 0: continue
        z = (closes[j] - mean) / std
        if z <= -z_in and pending is None:
            pending = (closes[j], 0)        # лимит по цене закрытия сигнального бара
        if pending:
            price, age = pending
            if l <= price:                  # fill
                entry = min(o, price)
                sl = entry * (1 - z_stop * std / entry if False else 0)  # placeholder
                sl = entry - z_stop * std
                tp = mean
                in_pos = True; held = 0; pending = None
            else:
                age += 1
                pending = (price, age) if age < cancel else None
    return trades

def run_mom(bars, tf, lookback=20, tp_r=2.0, sl_frac=0.6, max_hold=72):
    trades = []
    n = len(bars)
    in_pos = False
    entry = sl = tp = 0.0
    held = 0
    for i in range(lookback + 1, n):
        o, h, l, c = bars[i]
        if in_pos:
            held += 1
            hit_sl = l <= sl
            hit_tp = h >= tp
            if hit_sl:
                t = Trade(); t.pnl = (sl - entry) / entry - 2 * TAKER - held * FUNDING_PER_BAR[tf]
                t.bars = held; t.exit_reason = 'sl'; trades.append(t); in_pos = False
            elif hit_tp:
                t = Trade(); t.pnl = (tp - entry) / entry - 2 * TAKER - held * FUNDING_PER_BAR[tf]
                t.bars = held; t.exit_reason = 'tp'; trades.append(t); in_pos = False
            elif held >= max_hold:
                t = Trade(); t.pnl = (c - entry) / entry - 2 * TAKER - held * FUNDING_PER_BAR[tf]
                t.bars = held; t.exit_reason = 'time'; trades.append(t); in_pos = False
            continue
        hh = max(b[1] for b in bars[i - lookback:i])
        avg_range = sum(b[1] - b[2] for b in bars[i - lookback:i]) / lookback
        if c > hh:
            entry = c                        # тейкер по закрытию сигнального бара
            sl = entry - sl_frac * avg_range
            tp = entry + tp_r * sl_frac * avg_range
            in_pos = True; held = 0
    return trades

def run_mr_ls(bars, tf, lookback=120, z_in=2.0, z_stop=3.5, max_hold=90, cancel=10):
    """То же, но в обе стороны: z<=-2 → лонг по лимиту, z>=+2 → шорт по лимиту."""
    trades = []
    n = len(bars)
    closes = [b[3] for b in bars]
    in_pos = False
    pending = None  # (limit_price, age, side)
    entry = sl = tp = 0.0
    held = 0
    for i in range(lookback, n):
        o, h, l, c = bars[i]
        if in_pos:
            held += 1
            if side == 1:
                hit_sl = l <= sl; hit_tp = h >= tp
            else:
                hit_sl = h >= sl; hit_tp = l <= tp
            if hit_sl:
                t = Trade(); t.pnl = side * (sl - entry) / entry - TAKER - MAKER - held * FUNDING_PER_BAR[tf]
                t.bars = held; t.exit_reason = 'sl'; trades.append(t); in_pos = False
            elif hit_tp:
                t = Trade(); t.pnl = side * (tp - entry) / entry - MAKER - MAKER - held * FUNDING_PER_BAR[tf]
                t.bars = held; t.exit_reason = 'tp'; trades.append(t); in_pos = False
            elif held >= max_hold:
                t = Trade(); t.pnl = side * (c - entry) / entry - TAKER - MAKER - held * FUNDING_PER_BAR[tf]
                t.bars = held; t.exit_reason = 'time'; trades.append(t); in_pos = False
            continue
        j = i - 1
        window = closes[j - lookback:j]
        mean = sum(window) / lookback
        var = sum((x - mean) ** 2 for x in window) / lookback
        std = math.sqrt(var) if var > 0 else 0.0
        if std == 0: continue
        z = (closes[j] - mean) / std
        if z <= -z_in and pending is None:
            pending = (closes[j], 0, 1)
        elif z >= z_in and pending is None:
            pending = (closes[j], 0, -1)
        if pending:
            price, age, sd = pending
            filled = l <= price if sd == 1 else h >= price
            if filled:
                if sd == 1:
                    entry = min(o, price); sl = entry - z_stop * std; tp = mean
                else:
                    entry = max(o, price); sl = entry + z_stop * std; tp = mean
                side = sd; in_pos = True; held = 0; pending = None
            else:
                age += 1
                pending = (price, age, sd) if age < cancel else None
    return trades

def run_mom_ls(bars, tf, lookback=20, tp_r=2.0, sl_frac=0.6, max_hold=72):
    """Пробой Donchian в обе стороны: up → лонг, down → шорт (тейкер)."""
    trades = []
    n = len(bars)
    in_pos = False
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
                t = Trade(); t.pnl = side * (sl - entry) / entry - 2 * TAKER - held * FUNDING_PER_BAR[tf]
                t.bars = held; t.exit_reason = 'sl'; trades.append(t); in_pos = False
            elif hit_tp:
                t = Trade(); t.pnl = side * (tp - entry) / entry - 2 * TAKER - held * FUNDING_PER_BAR[tf]
                t.bars = held; t.exit_reason = 'tp'; trades.append(t); in_pos = False
            elif held >= max_hold:
                t = Trade(); t.pnl = side * (c - entry) / entry - 2 * TAKER - held * FUNDING_PER_BAR[tf]
                t.bars = held; t.exit_reason = 'time'; trades.append(t); in_pos = False
            continue
        hh = max(b[1] for b in bars[i - lookback:i])
        ll = min(b[2] for b in bars[i - lookback:i])
        avg_range = sum(b[1] - b[2] for b in bars[i - lookback:i]) / lookback
        if c > hh:
            entry = c; sl = entry - sl_frac * avg_range
            tp = entry + tp_r * sl_frac * avg_range
            side = 1; in_pos = True; held = 0
        elif c < ll:
            entry = c; sl = entry + sl_frac * avg_range
            tp = entry - tp_r * sl_frac * avg_range
            side = -1; in_pos = True; held = 0
    return trades

def run_base_ls(bars, tf, every=37, hold=45):
    """Нейтральный базлайн: направление чередуется (long/short 50/50)."""
    trades = []
    n = len(bars)
    i = every
    sd = 1
    while i < n - hold:
        entry = bars[i][3]
        ex = bars[i + hold][3]
        t = Trade(); t.pnl = sd * (ex - entry) / entry - 2 * TAKER - hold * FUNDING_PER_BAR[tf]
        t.bars = hold; t.exit_reason = 'time'; trades.append(t)
        i += every; sd = -sd
    return trades


def run_base(bars, tf, every=37, hold=45):
    trades = []
    n = len(bars)
    i = every
    while i < n - hold:
        entry = bars[i][3]
        ex = bars[i + hold][3]
        t = Trade(); t.pnl = (ex - entry) / entry - 2 * TAKER - hold * FUNDING_PER_BAR[tf]
        t.bars = hold; t.exit_reason = 'time'; trades.append(t)
        i += every
    return trades

def stats(trades):
    if not trades:
        return {'n': 0}
    pnls = [t.pnl for t in trades]
    wins = sum(1 for p in pnls if p > 0)
    gross_w = sum(p for p in pnls if p > 0)
    gross_l = -sum(p for p in pnls if p <= 0)
    return {
        'n': len(pnls),
        'win_rate': round(wins / len(pnls), 3),
        'avg_pnl_pct': round(100 * sum(pnls) / len(pnls), 4),
        'total_pnl_pct': round(100 * sum(pnls), 1),
        'profit_factor': round(gross_w / gross_l, 2) if gross_l > 0 else None,
        'exit_sl': sum(1 for t in trades if t.exit_reason == 'sl'),
        'exit_tp': sum(1 for t in trades if t.exit_reason == 'tp'),
        'exit_time': sum(1 for t in trades if t.exit_reason == 'time'),
    }

def main():
    pairs = sorted({f.rsplit('_', 1)[0] for f in os.listdir(CACHE) if f.endswith('.json')})
    results = {}
    # side инициализируем на всякий случай (используется внутри функций с замыканием)
    for strat, fn, tfs in [('mr', run_mr, [1, 5]), ('mom', run_mom, [5, 15]), ('base', run_base, [1, 5, 15]),
                           ('mr_ls', run_mr_ls, [1, 5]), ('mom_ls', run_mom_ls, [5, 15]),
                           ('base_ls', run_base_ls, [1, 5, 15])]:
        for tf in tfs:
            agg = {'pairs': {}}
            all_trades = []
            for pair in pairs:
                path = os.path.join(CACHE, f'{pair}_{tf}m.json')
                if not os.path.exists(path): continue
                bars = load(pair, tf)
                half = len(bars) * 2 // 3          # train / test по времени
                tr = fn(bars[:half], tf)
                te = fn(bars[half - 120 if tf != 1 else half - 200:], tf)
                agg['pairs'][pair] = {'train': stats(tr), 'test': stats(te)}
                all_trades.extend(tr)
            results[f'{strat}_{tf}m'] = {'train': stats(all_trades), 'pairs': agg['pairs']}
            r = results[f'{strat}_{tf}m']['train']
            print(f"{strat:5} {tf}m  n={r.get('n',0):5}  win={r.get('win_rate','-')}  "
                  f"avg={r.get('avg_pnl_pct','-')}%  PF={r.get('profit_factor','-')}", flush=True)
    json.dump(results, open(OUT, 'w'), ensure_ascii=False, indent=1)
    print('saved:', OUT)

if __name__ == '__main__':
    main()
