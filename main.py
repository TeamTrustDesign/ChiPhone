import os
import json
import requests
from urllib.parse import urlencode, quote
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

# Load env
load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
PARTS = [p.strip() for p in os.getenv("APPLE_PARTS", "").split(",") if p.strip()]
LAT = os.getenv("LAT", "41.889386").strip()
LON = os.getenv("LON", "-87.624103").strip()
STORE_NAME_FILTER = os.getenv("STORE_NAME_FILTER", "Apple Michigan Avenue").strip()
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "300"))

STATE_FILE = "state.json"
state = {"last_status": None}

def load_state():
    global state
    try:
        if os.path.exists(STATE_FILE):
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                state = json.load(f)
    except Exception:
        pass

def save_state():
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def build_fulfillment_url(parts, lat, lon):
    base = "https://www.apple.com/shop/fulfillment-messages"
    params = []
    for idx, part in enumerate(parts):
        params.append((f"parts.{idx}", part))
    params += [
        ("searchNearby", "true"),
        ("location", f"{lat},{lon}")
    ]
    return f"{base}?{urlencode(params, doseq=True, quote_via=quote)}"

def check_inventory():
    if not PARTS:
        return {"ok": False, "error": "APPLE_PARTS is empty"}
    url = build_fulfillment_url(PARTS, LAT, LON)
    headers = {
        "User-Agent": "Mozilla/5.0 (inventory-checker)",
        "Accept": "application/json",
        "Accept-Language": "en-US,en;q=0.9"
    }
    resp = requests.get(url, headers=headers, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    stores = data.get("body", {}).get("stores", [])
    target = None
    for s in stores:
        name = (s.get("storeName") or s.get("storeNameRegular") or "").strip()
        if STORE_NAME_FILTER.lower() in name.lower():
            target = s
            break
    if not target:
        return {"ok": True, "available": False, "why": "Store not found nearby", "url": url}

    available_parts = []
    parts_avail = target.get("partsAvailability") or {}
    for part in PARTS:
        pa = parts_avail.get(part)
        if not pa:
            continue
        status = pa.get("pickupDisplay")
        if status == "available":
            available_parts.append({"part": part, "message": pa.get("pickupSearchQuote")})

    return {
        "ok": True,
        "available": len(available_parts) > 0,
        "store": target.get("storeName"),
        "available_parts": available_parts,
        "url": url
    }

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Бот готов. Команды: /status чтобы проверить сейчас.\n"
        "Я пришлю уведомление, когда появится доступность Pickup в Apple Michigan Avenue."
    )

async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        res = check_inventory()
        if not res.get("ok"):
            await update.message.reply_text(f"Ошибка проверки: {res.get('error')}")
            return
        if res.get("available"):
            parts_list = ", ".join([p["part"] for p in res["available_parts"]])
            await update.message.reply_text(
                f"✅ Доступно для Pickup в {res.get('store')}\nАртикулы: {parts_list}\nПроверьте и оформите заказ:\n{res.get('url')}"
            )
        else:
            await update.message.reply_text("Пока нет наличия для Pickup.")
    except Exception as e:
        await update.message.reply_text(f"Ошибка: {e}")

async def notify_job(context: ContextTypes.DEFAULT_TYPE):
    # Runs periodically, posts only on state change
    load_state()
    chat_ids = context.application.bot_data.get("subscribers", set())
    try:
        res = check_inventory()
    except Exception as e:
        # silent fail
        return
    new_status = "AVAILABLE" if (res.get("ok") and res.get("available")) else "UNAVAILABLE"
    if new_status != state.get("last_status"):
        state["last_status"] = new_status
        save_state()
        if chat_ids:
            if new_status == "AVAILABLE":
                parts_list = ", ".join([p["part"] for p in res.get("available_parts", [])]) if res.get("available") else ""
                msg = (
                    f"✅ Появилось наличие Pickup в {res.get('store')}\n"
                    f"Артикулы: {parts_list}\n"
                    f"Проверьте и оформите заказ:\n{res.get('url')}"
                )
            else:
                msg = "❌ Наличие пропало. Сейчас Pickup недоступен."
            for chat_id in chat_ids:
                try:
                    await context.bot.send_message(chat_id=chat_id, text=msg)
                except Exception:
                    pass

async def subscribe(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Store chat id in memory for this run
    app = context.application
    subs = app.bot_data.get("subscribers", set())
    subs.add(update.effective_chat.id)
    app.bot_data["subscribers"] = subs
    await update.message.reply_text("Подписка включена. Я пришлю уведомления об изменениях наличия.")

def main():
    if not TELEGRAM_TOKEN:
        raise SystemExit("TELEGRAM_TOKEN is not set")
    load_state()
    application = Application.builder().token(TELEGRAM_TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("status", status))
    application.add_handler(CommandHandler("subscribe", subscribe))

    # Periodic check
    application.job_queue.run_repeating(notify_job, interval=CHECK_INTERVAL, first=5)

    application.run_polling(close_loop=False)

if __name__ == "__main__":
    main()
