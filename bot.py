import threading
import time
import json
import datetime
import os
import math
import requests
import pandas as pd
import telebot
from telebot import types

# --- پیکربندی پروژه AegisXT ---
PAPER_MODE = True                 # True = شبیه‌سازی با پول فرضی | False = معامله واقعی
INITIAL_PAPER_BALANCE = 10.0      # موجودی فرضی اولیه (دلار)
PAPER_STATE_FILE = "paper_state.json"
DAILY_SIGNALS_FILE = "daily_signals.json"
NIGHT_REPORT_HOUR = 23            # ساعت گزارش شبانه (0 تا 23)
NIGHT_REPORT_MINUTE = 55          # دقیقه گزارش شبانه (0 تا 59)

apikeyval = os.environ.get("XT_API_KEY", "")
secretkeyval = os.environ.get("XT_SECRET_KEY", "")
tokenval = os.environ.get("TOKEN", "")
chatidval = os.environ.get("CHAT_ID", "")
positionsfile = "active_positions.json"

symbols = [
    "btc_usdt", "eth_usdt", "sol_usdt", "xrp_usdt", "bnb_usdt", "doge_usdt", "ada_usdt",
    "avax_usdt", "link_usdt", "near_usdt", "dot_usdt", "ltc_usdt", "uni_usdt", "matic_usdt",
    "pepe_usdt", "shib_usdt", "apt_usdt", "ton_usdt", "fet_usdt", "render_usdt", "injective_usdt",
    "sui_usdt", "fil_usdt", "aave_usdt", "arb_usdt", "op_usdt", "xlm_usdt", "trx_usdt", "etc_usdt", "gala_usdt"
]

bot = telebot.TeleBot(tokenval) if tokenval else None
xt = None
if not PAPER_MODE and apikeyval and secretkeyval:
    try:
        from pyxt.perp import Perp
        xt = Perp(host="https://fapi.xt.com", access_key=apikeyval, secret_key=secretkeyval)
    except Exception as e:
        print(f"XT init warning: {e}")

datalock = threading.Lock()
symbol_rules_cache = {}


def today_str():
    return datetime.datetime.now().strftime("%Y-%m-%d")


def send_alert(message):
    print(message)
    if chatidval and bot:
        try:
            bot.send_message(chatidval, message, parse_mode="Markdown")
        except Exception:
            try:
                bot.send_message(chatidval, message)
            except Exception:
                pass


def get_reply_keyboard():
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row("📊 گزارش امروز", "💼 وضعیت ربات")
    kb.row("⏸ توقف ربات", "▶️ شروع ربات")
    return kb


def send_long_message(target_chat_id, text):
    if not bot:
        print(text)
        return
    max_len = 3800
    if len(text) <= max_len:
        try:
            bot.send_message(target_chat_id, text, parse_mode="Markdown", reply_markup=get_reply_keyboard())
        except Exception:
            bot.send_message(target_chat_id, text, reply_markup=get_reply_keyboard())
        return

    parts = []
    current = ""
    for line in text.split("\n"):
        if len(current) + len(line) + 1 > max_len:
            parts.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        parts.append(current)

    for idx, part in enumerate(parts):
        markup = get_reply_keyboard() if idx == len(parts) - 1 else None
        try:
            bot.send_message(target_chat_id, part, parse_mode="Markdown", reply_markup=markup)
        except Exception:
            bot.send_message(target_chat_id, part, reply_markup=markup)


def safe_save_json(filepath, data):
    temp_file = filepath + ".tmp"
    try:
        with open(temp_file, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
        os.replace(temp_file, filepath)
    except Exception as e:
        send_alert(f"⚠️ خطا در ذخیره فایل اطلاعات:\n`{str(e)}`")
        if os.path.exists(temp_file):
            try:
                os.remove(temp_file)
            except Exception:
                pass


def load_paper_state():
    default_data = {
        "balance": float(INITIAL_PAPER_BALANCE),
        "initial_balance": float(INITIAL_PAPER_BALANCE),
        "trades_count": 0,
        "last_report_date": ""
    }
    if os.path.exists(PAPER_STATE_FILE):
        try:
            with open(PAPER_STATE_FILE, 'r', encoding='utf-8') as f:
                loaded = json.load(f)
                default_data.update(loaded)
        except Exception:
            pass
    return default_data


def save_paper_state(paper_data):
    with datalock:
        safe_save_json(PAPER_STATE_FILE, paper_data)


def load_daily_signals():
    if os.path.exists(DAILY_SIGNALS_FILE):
        try:
            with open(DAILY_SIGNALS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {}


def save_daily_signals(data):
    with datalock:
        safe_save_json(DAILY_SIGNALS_FILE, data)


paper_state = load_paper_state()
daily_signals = load_daily_signals()


def record_opened_signal(trade_id, symbol, side, entry_price, leverage, reason):
    day = today_str()
    sym_clean = symbol.upper().replace("_", "/")
    side_label = "LONG" if side == "BUY" else "SHORT"
    record = {
        "id": trade_id,
        "symbol": sym_clean,
        "side": side_label,
        "entry": entry_price,
        "leverage": leverage,
        "reason": reason,
        "status": "OPEN",
        "pnl": 0.0,
        "exit_price": None,
        "opened_at": datetime.datetime.now().strftime("%H:%M:%S"),
        "closed_at": None
    }
    with datalock:
        if day not in daily_signals:
            daily_signals[day] = []
        daily_signals[day].append(record)
        snapshot = json.loads(json.dumps(daily_signals))
    save_daily_signals(snapshot)


def record_closed_signal(trade_id, symbol, pnl, exit_price):
    day = today_str()
    sym_clean = symbol.upper().replace("_", "/")
    with datalock:
        matched = False
        for d_key in [day] + sorted(daily_signals.keys(), reverse=True):
            items = daily_signals.get(d_key, [])
            for item in reversed(items):
                if (trade_id and item.get("id") == trade_id) or (not trade_id and item.get("symbol") == sym_clean and item.get("status") == "OPEN"):
                    item["status"] = "WIN" if pnl > 0 else ("LOSS" if pnl < 0 else "BREAKEVEN")
                    item["pnl"] = round(float(pnl), 4)
                    item["exit_price"] = exit_price
                    item["closed_at"] = datetime.datetime.now().strftime("%H:%M:%S")
                    matched = True
                    break
            if matched:
                break
        if not matched:
            daily_signals.setdefault(day, []).append({
                "id": trade_id or f"closed_{int(time.time())}",
                "symbol": sym_clean,
                "side": "UNKNOWN",
                "entry": None,
                "leverage": None,
                "reason": "بسته‌شده",
                "status": "WIN" if pnl > 0 else ("LOSS" if pnl < 0 else "BREAKEVEN"),
                "pnl": round(float(pnl), 4),
                "exit_price": exit_price,
                "opened_at": "-",
                "closed_at": datetime.datetime.now().strftime("%H:%M:%S")
            })
        snapshot = json.loads(json.dumps(daily_signals))
    save_daily_signals(snapshot)


def build_day_signals_report(title_prefix="📊 گزارش فوری سیگنال‌های امروز"):
    day = today_str()
    with datalock:
        items = list(daily_signals.get(day, []))
        bal = float(paper_state.get("balance", INITIAL_PAPER_BALANCE))
        init_bal = float(paper_state.get("initial_balance", INITIAL_PAPER_BALANCE))

    net_total = bal - init_bal
    total_sign = "+" if net_total >= 0 else ""

    if not items:
        return (
            f"{title_prefix}\n"
            f"📅 تاریخ: `{day}`\n"
            f"💼 موجودی فرضی فعلی: `{bal:.2f} USDT` (شروع: `{init_bal:.2f}` | تغییر کل: `{total_sign}{net_total:.2f}`)\n\n"
            f"📭 امروز هنوز هیچ سیگنال/معامله‌ای باز نشده است."
        )

    wins = 0
    losses = 0
    open_cnt = 0
    today_pnl = 0.0
    lines = [
        f"{title_prefix}",
        f"📅 تاریخ: `{day}`",
        f"💼 موجودی فرضی: `{bal:.2f} USDT` (`{total_sign}{net_total:.2f}` نسبت به شروع `{init_bal:.2f}`)",
        f"📌 تعداد کل سیگنال‌های امروز: `{len(items)}`",
        "────────────────────────"
    ]

    for idx, item in enumerate(items, start=1):
        sym = item.get("symbol", "UNKNOWN")
        side = item.get("side", "-")
        status = item.get("status", "OPEN")
        pnl = float(item.get("pnl", 0.0))
        opened_at = item.get("opened_at", "-")

        if status == "OPEN":
            open_cnt += 1
            badge = "⏳ در حال باز بودن"
            pnl_text = "باز"
        elif pnl > 0:
            wins += 1
            today_pnl += pnl
            badge = "🟢 سود"
            pnl_text = f"+{pnl:.2f} USDT"
        elif pnl < 0:
            losses += 1
            today_pnl += pnl
            badge = "🔴 ضرر"
            pnl_text = f"{pnl:.2f} USDT"
        else:
            today_pnl += pnl
            badge = "⚪ بدون تغییر / سر به سر"
            pnl_text = f"{pnl:.2f} USDT"

        lines.append(f"{idx}. **#{sym}** | `{side}` | {badge} | `{pnl_text}` ({opened_at})")

    day_sign = "+" if today_pnl >= 0 else ""
    lines.extend([
        "────────────────────────",
        f"✅ سودده: `{wins}` | ❌ ضررده: `{losses}` | ⏳ باز: `{open_cnt}`",
        f"💰 جمع سود/زیان بسته‌شده امروز: `{day_sign}{today_pnl:.2f} USDT`"
    ])
    return "\n".join(lines)


def get_symbol_rules(symbol):
    if symbol in symbol_rules_cache:
        return symbol_rules_cache[symbol]
    try:
        url = f"https://fapi.xt.com/future/market/v1/public/symbol/detail?symbol={symbol}"
        res = requests.get(url, timeout=5).json()
        result = res.get('result', {})
        if result:
            rules = {
                "price_precision": int(result.get("pricePrecision", 4)),
                "amount_precision": int(result.get("amountPrecision", 0)),
                "min_qty": float(result.get("minQty", 0.001)),
                "contract_size": float(result.get("contractSize", 1.0))
            }
            symbol_rules_cache[symbol] = rules
            return rules
    except Exception:
        pass
    return {"price_precision": 4, "amount_precision": 2, "min_qty": 0.001, "contract_size": 1.0}


def format_quantity(symbol, raw_qty):
    rules = get_symbol_rules(symbol)
    prec = rules["amount_precision"]
    min_q = rules["min_qty"]
    if prec == 0:
        qty = math.floor(raw_qty)
    else:
        factor = 10 ** prec
        qty = math.floor(raw_qty * factor) / factor
    return max(qty, min_q)


def format_price(symbol, raw_price):
    rules = get_symbol_rules(symbol)
    return round(raw_price, rules["price_precision"])


def get_current_price(symbol):
    try:
        url = f"https://fapi.xt.com/future/market/v1/public/q/instrument/kline?symbol={symbol}&interval=1m&limit=1"
        res = requests.get(url, timeout=5).json()
        result = res.get('result', [])
        if result:
            return float(result[-1].get('c', 0))
    except Exception:
        pass
    return 0.0


def parse_xt_response(res):
    if not res:
        return False, "پاسخ خالی از صرافی"
    if isinstance(res, tuple) and len(res) > 1:
        resp_data = res[1]
        if isinstance(resp_data, str):
            try:
                resp_data = json.loads(resp_data)
            except Exception:
                return False, resp_data
        if isinstance(resp_data, dict):
            if resp_data.get('returnCode', -1) == 0:
                return True, resp_data.get('result', {})
            return False, str(resp_data)
    return True, res


def place_exchange_sl(symbol, sl_price, quantity, position_side):
    if PAPER_MODE or not xt:
        return True
    try:
        close_side = "SELL" if position_side == "LONG" else "BUY"
        formatted_sl = format_price(symbol, sl_price)
        try:
            if hasattr(xt, 'cancel_all_trigger_orders'):
                xt.cancel_all_trigger_orders(symbol=symbol)
        except Exception:
            pass

        sl_kwargs = {
            "symbol": symbol,
            "order_side": close_side,
            "order_type": "MARKET",
            "amount": str(quantity),
            "position_side": position_side,
            "trigger_price": str(formatted_sl),
            "trigger_price_type": "MARK_PRICE"
        }
        if hasattr(xt, 'send_trigger_order'):
            res = xt.send_trigger_order(**sl_kwargs)
            ok, info = parse_xt_response(res)
            if not ok:
                send_alert(f"⚠️ هشدار ثبت حد ضرر واقعی در صرافی برای {symbol}:\n`{info}`")
            return ok
    except Exception as e:
        send_alert(f"⚠️ خطا در ارسال حد ضرر به صرافی ({symbol}):\n`{str(e)}`")
    return False


def get_safe_balance():
    if PAPER_MODE:
        with datalock:
            return float(paper_state.get("balance", INITIAL_PAPER_BALANCE))
    if not xt:
        return 0.0
    try:
        acc = xt.get_account_capital()
        data = acc[1] if isinstance(acc, tuple) and len(acc) > 1 else acc
        if isinstance(data, str):
            data = json.loads(data)
        if isinstance(data, dict):
            result = data.get('result') or data.get('data') or data
            if isinstance(result, list):
                for item in result:
                    if isinstance(item, dict) and str(item.get('coin') or '').lower() in ('usdt', 'usdt_perp'):
                        bal = item.get('walletBalance') or item.get('availableBalance') or item.get('balance')
                        if bal is not None:
                            return float(bal)
            elif isinstance(result, dict):
                bal = result.get('walletBalance') or result.get('availableBalance') or result.get('balance')
                if bal is not None:
                    return float(bal)
        return 0.0
    except Exception as e:
        send_alert(f"⚠️ خطا در دریافت موجودی حساب:\n`{str(e)}`")
        return 0.0


class Brain:
    def __init__(self):
        self.file = "brain_data.json"
        self.data = self.load()

    def load(self):
        if os.path.exists(self.file):
            try:
                with open(self.file, 'r') as f:
                    return json.load(f)
            except Exception:
                pass
        return {"win_rate": 0.5, "total_trades": 0}

    def save(self):
        with datalock:
            safe_save_json(self.file, self.data)

    def learn(self, success):
        with datalock:
            self.data['total_trades'] += 1
            factor = 1 if success else 0
            self.data['win_rate'] = (self.data['win_rate'] * (self.data['total_trades'] - 1) + factor) / self.data['total_trades']
        self.save()


def load_active_positions():
    if os.path.exists(positionsfile):
        try:
            with open(positionsfile, 'r') as f:
                return json.load(f)
        except Exception as e:
            send_alert(f"⚠️ خطا در خواندن پوزیشن‌های فعال:\n`{str(e)}`")
            return {}
    return {}


def save_active_positions():
    with datalock:
        safe_save_json(positionsfile, active_positions)


brain = Brain()
active_positions = load_active_positions()
state = {
    "running": True,
    "capital_percent": 0.1,
    "leverage": 10,
    "daily_stats": {"trades": 0, "pnl": 0.0}
}


class MasterXTBot:
    def get_data(self, symbol):
        try:
            url = f"https://fapi.xt.com/future/market/v1/public/q/instrument/kline?symbol={symbol}&interval=15m&limit=30"
            response = requests.get(url, timeout=5)
            data = response.json()
            result = data.get('result', [])
            if not result or len(result) < 21:
                return None

            df_list = []
            for item in result:
                df_list.append({
                    'close': float(item.get('c', item.get('close', 0)))
                })
            df = pd.DataFrame(df_list)
            return df
        except Exception:
            return None

    def analyze(self, df, symbol):
        if df is None or len(df) < 21:
            return None, "داده ناقص است"

        df['sma20'] = df['close'].rolling(window=20).mean()

        delta = df['close'].diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
        rs = gain / loss
        df['rsi'] = 100 - (100 / (1 + rs))

        closed_close = float(df['close'].iloc[-2])
        closed_sma = float(df['sma20'].iloc[-2])
        closed_rsi = float(df['rsi'].iloc[-2])

        if pd.isna(closed_sma) or pd.isna(closed_rsi):
            return None, "اندیکاتور آماده نیست"

        if closed_close > closed_sma and 40 < closed_rsi < 65:
            return "BUY", f"روند صعودی تاییدشده روی کندل بسته (RSI: {closed_rsi:.1f})"
        elif closed_close < closed_sma and 35 < closed_rsi < 60:
            return "SELL", f"روند نزولی تاییدشده روی کندل بسته (RSI: {closed_rsi:.1f})"

        return None, "روند خنثی"

    def execute_trade(self, symbol, signal_type, reason, price):
        try:
            balance = get_safe_balance()
            if balance < 0.5:
                err_msg = f"⚠️ اخطار موجودی کم ({balance:.2f} USDT)"
                print(err_msg)
                send_alert(err_msg)
                return False

            with datalock:
                cap_percent = state['capital_percent']
                lev = state['leverage']

            if not PAPER_MODE and xt:
                try:
                    if hasattr(xt, 'set_account_leverage'):
                        xt.set_account_leverage(symbol=symbol, leverage=lev)
                except Exception as e:
                    print(f"Leverage warning: {e}")

            rules = get_symbol_rules(symbol)
            capital_in_trade = balance * cap_percent
            raw_qty = (capital_in_trade * lev) / (price * rules["contract_size"]) if price > 0 else 0
            quantity = format_quantity(symbol, raw_qty)

            position_side = "LONG" if signal_type == "BUY" else "SHORT"
            order_side = "BUY" if signal_type == "BUY" else "SELL"

            if PAPER_MODE:
                order_sent = True
                last_error = ""
            else:
                if not xt:
                    order_sent = False
                    last_error = "کلاینت صرافی فعال نیست"
                else:
                    kwargs = {
                        "symbol": symbol,
                        "order_side": order_side,
                        "order_type": "MARKET",
                        "amount": str(quantity),
                        "position_side": position_side
                    }
                    try:
                        res = xt.send_order(**kwargs)
                        order_sent, last_error = parse_xt_response(res)
                    except Exception as e:
                        order_sent = False
                        last_error = str(e)

            if not order_sent:
                err_msg = f"❌ خطای صرافی در باز کردن #{symbol.upper().replace('_', '/')}:\n`{last_error}`"
                print(err_msg)
                send_alert(err_msg)
                return False

            if signal_type == "BUY":
                tp1 = format_price(symbol, price * 1.015)
                tp2 = format_price(symbol, price * 1.030)
                tp3 = format_price(symbol, price * 1.050)
                sl = format_price(symbol, price * 0.980)
            else:
                tp1 = format_price(symbol, price * 0.985)
                tp2 = format_price(symbol, price * 0.970)
                tp3 = format_price(symbol, price * 0.950)
                sl = format_price(symbol, price * 1.020)

            place_exchange_sl(symbol, sl, quantity, position_side)
            trade_id = f"{symbol}_{int(time.time() * 1000)}"

            with datalock:
                active_positions[symbol] = {
                    "trade_id": trade_id,
                    "entry": price,
                    "tp1": tp1,
                    "tp2": tp2,
                    "tp3": tp3,
                     "sl": sl,
                    "quantity": quantity,
                    "type": signal_type,
                    "is_risk_free": False,
                    "paper": PAPER_MODE
                }
                state['daily_stats']['trades'] += 1

            save_active_positions()
            record_opened_signal(trade_id, symbol, signal_type, price, lev, reason)

            sym_clean = symbol.upper().replace('_', '/')
            side_text = "LONG 🟢" if signal_type == "BUY" else "SHORT 🔴"
            mode_text = "شبیه‌سازی (PAPER)" if PAPER_MODE else "واقعی (LIVE)"
            msg = (
                f"🚀 *سیگنال و ورود جدید ({mode_text})*\n"
                f"📌 نماد: *#{sym_clean}* | جهت: *{side_text}*\n"
                f"💰 قیمت ورود: `{price}`\n"
                f"⚡ اهرم: `{lev}x` | حجم: `{quantity}`\n"
                f"🎯 تارگت‌ها: TP1=`{tp1}` | TP2=`{tp2}` | TP3=`{tp3}`\n"
                f"🛑 حد ضرر (SL): `{sl}`\n"
                f"📝 دلیل: {reason}"
            )
            send_alert(msg)
            return True
        except Exception as e:
            send_alert(f"❌ خطا در اجرای معامله {symbol}:\n`{str(e)}`")
            return False

    def monitor_positions(self):
        with datalock:
            syms = list(active_positions.keys())

        for sym in syms:
            with datalock:
                pos = active_positions.get(sym)
            if not pos:
                continue

            curr_price = get_current_price(sym)
            if curr_price <= 0:
                continue

            side = pos.get("type", "BUY")
            entry = float(pos.get("entry", curr_price))
            sl = float(pos.get("sl", 0))
            tp1 = float(pos.get("tp1", 0))
            tp2 = float(pos.get("tp2", 0))
            tp3 = float(pos.get("tp3", 0))
            qty = float(pos.get("quantity", 0))
            trade_id = pos.get("trade_id", "")
            is_rf = pos.get("is_risk_free", False)

            closed_reason = None
            pnl_usdt = 0.0

            if side == "BUY":
                if sl > 0 and curr_price <= sl:
                    closed_reason = "حد ضرر (SL) / ریسک‌فری"
                    pnl_usdt = (curr_price - entry) * qty * 0.1
                elif tp3 > 0 and curr_price >= tp3:
                    closed_reason = "تارگت 3 (TP3)"
                    pnl_usdt = (curr_price - entry) * qty * 0.1
                elif tp2 > 0 and curr_price >= tp2:
                    closed_reason = "تارگت 2 (TP2)"
                    pnl_usdt = (curr_price - entry) * qty * 0.1
                elif tp1 > 0 and curr_price >= tp1 and not is_rf:
                    with datalock:
                        active_positions[sym]["sl"] = entry
                        active_positions[sym]["is_risk_free"] = True
                    save_active_positions()
                    send_alert(f"🛡️ پوزیشن *#{sym.upper().replace('_', '/')}* به TP1 رسید؛ حد ضرر روی نقطه ورود (`{entry}`) ریسک‌فری شد.")
            else:
                if sl > 0 and curr_price >= sl:
                    closed_reason = "حد ضرر (SL) / ریسک‌فری"
                    pnl_usdt = (entry - curr_price) * qty * 0.1
                elif tp3 > 0 and curr_price <= tp3:
                    closed_reason = "تارگت 3 (TP3)"
                    pnl_usdt = (entry - curr_price) * qty * 0.1
                elif tp2 > 0 and curr_price <= tp2:
                    closed_reason = "تارگت 2 (TP2)"
                    pnl_usdt = (entry - curr_price) * qty * 0.1
                elif tp1 > 0 and curr_price <= tp1 and not is_rf:
                    with datalock:
                        active_positions[sym]["sl"] = entry
                        active_positions[sym]["is_risk_free"] = True
                    save_active_positions()
                    send_alert(f"🛡️ پوزیشن *#{sym.upper().replace('_', '/')}* به TP1 رسید؛ حد ضرر روی نقطه ورود (`{entry}`) ریسک‌فری شد.")

            if closed_reason:
                pnl_usdt = round(max(min(pnl_usdt, 5.0), -3.0), 4)
                with datalock:
                    if PAPER_MODE:
                        paper_state["balance"] = round(float(paper_state.get("balance", INITIAL_PAPER_BALANCE)) + pnl_usdt, 4)
                        paper_state["trades_count"] = int(paper_state.get("trades_count", 0)) + 1
                    state["daily_stats"]["pnl"] = round(float(state["daily_stats"].get("pnl", 0.0)) + pnl_usdt, 4)
                    active_positions.pop(sym, None)

                if PAPER_MODE:
                    save_paper_state(paper_state)
                save_active_positions()
                record_closed_signal(trade_id, sym, pnl_usdt, curr_price)
                brain.learn(pnl_usdt > 0)

                sign_txt = "+" if pnl_usdt >= 0 else ""
                send_alert(
                    f"🔒 بسته شدن پوزیشن *#{sym.upper().replace('_', '/')}*\n"
                    f"📌 علت: {closed_reason}\n"
                    f"💵 قیمت خروج: `{curr_price}`\n"
                    f"📊 سود/زیان: `{sign_txt}{pnl_usdt:.2f} USDT`"
                )


def bot_worker_loop():
    engine = MasterXTBot()
    send_alert("🤖 ربات *AegisXT* روشن شد و در حال پایش بازار است.")

    while True:
        try:
            with datalock:
                is_running = state.get("running", True)

            if is_running:
                engine.monitor_positions()
                for sym in symbols:
                    with datalock:
                        if sym in active_positions or len(active_positions) >= 3:
                            continue
                    df = engine.get_data(sym)
                    sig, reason = engine.analyze(df, sym)
                    if sig in ("BUY", "SELL"):
                        curr_p = get_current_price(sym)
                        if curr_p > 0:
                            engine.execute_trade(sym, sig, reason, curr_p)
                    time.sleep(0.3)

            now = datetime.datetime.now()
            day = today_str()
            with datalock:
                last_rep = paper_state.get("last_report_date", "")
            if now.hour == NIGHT_REPORT_HOUR and now.minute >= NIGHT_REPORT_MINUTE and last_rep != day:
                report_txt = build_day_signals_report("🌙 گزارش شبانه سیگنال‌های امروز")
                send_alert(report_txt)
                with datalock:
                    paper_state["last_report_date"] = day
                save_paper_state(paper_state)

        except Exception as e:
            print(f"Worker loop error: {e}")

        time.sleep(15)


def register_telegram_handlers():
    if not bot:
        return

    @bot.message_handler(commands=["start", "help"])
    def handle_start(message):
        bot.send_message(
            message.chat.id,
            "سلام! ربات *AegisXT* آماده است. از دکمه‌های زیر برای مدیریت و گرفتن گزارش استفاده کن:",
            parse_mode="Markdown",
            reply_markup=get_reply_keyboard()
        )

    @bot.message_handler(func=lambda m: m.text == "📊 گزارش امروز")
    def handle_report(message):
        txt = build_day_signals_report("📊 گزارش فوری سیگنال‌های امروز")
        send_long_message(message.chat.id, txt)

    @bot.message_handler(func=lambda m: m.text == "💼 وضعیت ربات")
    def handle_status(message):
        with datalock:
            running = state.get("running", True)
            bal = float(paper_state.get("balance", INITIAL_PAPER_BALANCE))
            open_cnt = len(active_positions)
        status_txt = "فعال ✅" if running else "متوقف ⏸"
        mode_txt = "شبیه‌سازی (PAPER)" if PAPER_MODE else "واقعی (LIVE)"
        msg = (
            f"⚙️ *وضعیت ربات AegisXT*\n"
            f"• وضعیت: *{status_txt}*\n"
            f"• حالت: *{mode_txt}*\n"
            f"• موجودی فرضی: `{bal:.2f} USDT`\n"
            f"• پوزیشن‌های باز: `{open_cnt}`"
        )
        send_long_message(message.chat.id, msg)

    @bot.message_handler(func=lambda m: m.text == "⏸ توقف ربات")
    def handle_pause(message):
        with datalock:
            state["running"] = False
        bot.send_message(message.chat.id, "⏸ ربات متوقف شد.", reply_markup=get_reply_keyboard())

    @bot.message_handler(func=lambda m: m.text == "▶️ شروع ربات")
    def handle_resume(message):
        with datalock:
            state["running"] = True
        bot.send_message(message.chat.id, "▶️ ربات دوباره فعال شد.", reply_markup=get_reply_keyboard())


if __name__ == "__main__":
    t = threading.Thread(target=bot_worker_loop, daemon=True)
    t.start()

    if bot:
        register_telegram_handlers()
        while True:
            try:
                bot.infinity_polling(timeout=20, long_polling_timeout=20)
            except Exception as e:
                print(f"Polling error: {e}")
                time.sleep(5)
    else:
        print("TOKEN تنظیم نشده است؛ فقط حلقه پایش در حال اجراست.")
        while True:
            time.sleep(30)
                   
