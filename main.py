"""
Render Webhook Service - TON + Supabase Database Webhooks
Обрабатывает:
1. TONAPI транзакции (/webhook/tonapi)
2. Supabase Database изменения (/webhook/order_update)
"""

import os
import logging
from flask import Flask, request, jsonify
from supabase import create_client

# Загрузка .env для локальной разработки
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# Конфигурация
SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "")
TON_WALLET_ADDRESS = os.environ.get("TON_WALLET_ADDRESS", "")
TELEGRAM_BOT_TOKEN = os.environ.get("API_TOKEN", "")  # Для уведомлений

# Инициализация
app = Flask(__name__)
logging.basicConfig(level=logging.INFO)

# Supabase клиент
supabase = None
if SUPABASE_URL and SUPABASE_KEY:
    supabase = create_client(SUPABASE_URL, SUPABASE_KEY)

@app.route("/")
def health():
    return jsonify({
        "service": "Render Webhook Service",
        "status": "ok",
        "wallet": TON_WALLET_ADDRESS[:20] + "..." if TON_WALLET_ADDRESS else "not set",
        "endpoints": ["/webhook/tonapi", "/webhook/order_update"]
    })

@app.route("/health")
def health_check():
    return jsonify({"status": "healthy"})


# ============ TONAPI Webhook ============
@app.route("/webhook/tonapi", methods=["POST"])
def tonapi_webhook():
    """
    Обрабатывает входящие транзакции от TONAPI.
    При совпадении суммы и комментария — помечает заказ как 'paid'.
    """
    try:
        data = request.json
        logging.info(f"📨 TONAPI webhook received: {data}")
        
        if not data:
            return jsonify({"error": "No data"}), 400
        
        # Извлекаем транзакции
        events = data.get("events", [data]) if isinstance(data, dict) else [data]
        
        for event in events:
            actions = event.get("actions", [])
            
            for action in actions:
                if action.get("type") != "TonTransfer":
                    continue
                    
                ton_transfer = action.get("TonTransfer", {})
                recipient = ton_transfer.get("recipient", {}).get("address", "")
                
                # Проверяем что это наш кошелёк
                if TON_WALLET_ADDRESS and TON_WALLET_ADDRESS not in recipient:
                    continue
                
                # Извлекаем данные
                amount_nano = int(ton_transfer.get("amount", 0))
                amount_ton = amount_nano / 1_000_000_000
                comment = ton_transfer.get("comment", "")
                tx_hash = event.get("event_id", "")
                
                logging.info(f"💰 Transaction: {amount_ton} TON, comment: {comment}")
                
                if not comment or not supabase:
                    continue
                
                # Ищем pending_payment с таким комментарием
                result = supabase.table("pending_payments").select(
                    "order_id, expected_amount"
                ).eq("expected_comment", comment).eq("processed", 0).execute()
                
                if not result.data:
                    logging.info(f"No pending payment found for comment: {comment}")
                    continue
                
                pending = result.data[0]
                order_id = pending["order_id"]
                expected_amount = float(pending["expected_amount"])
                
                # Проверяем сумму (с погрешностью 1%)
                if abs(amount_ton - expected_amount) / expected_amount > 0.01:
                    logging.warning(f"Amount mismatch: got {amount_ton}, expected {expected_amount}")
                    continue
                
                # Обновляем статус заказа на 'paid'
                supabase.table("orders").update({
                    "status": "paid"
                }).eq("order_id", order_id).execute()
                
                # Помечаем pending_payment как обработанный
                supabase.table("pending_payments").update({
                    "processed": 1,
                    "tx_hash": tx_hash
                }).eq("order_id", order_id).execute()
                
                logging.info(f"✅ Order #{order_id} marked as PAID!")
        
        return jsonify({"status": "processed"})
        
    except Exception as e:
        logging.error(f"TONAPI webhook error: {e}")
        return jsonify({"error": str(e)}), 500


# ============ Supabase Database Webhook ============
@app.route("/webhook/order_update", methods=["POST"])
def order_update_webhook():
    """
    Обрабатывает изменения в таблице orders от Supabase Database Webhook.
    Когда статус меняется на 'paid' — можно отправить уведомление или выполнить заказ.
    """
    try:
        data = request.json
        logging.info(f"📨 Order update webhook received: {data}")
        
        if not data:
            return jsonify({"error": "No data"}), 400
        
        # Supabase Database Webhook format
        record = data.get("record", {})
        old_record = data.get("old_record", {})
        event_type = data.get("type", "UPDATE")
        
        order_id = record.get("order_id")
        new_status = record.get("status")
        old_status = old_record.get("status") if old_record else None
        
        logging.info(f"Order #{order_id}: {old_status} -> {new_status}")
        
        # Если статус изменился на 'paid' — логируем (бот сам обработает через process_webhook_paid_orders)
        if new_status == "paid" and old_status != "paid":
            logging.info(f"🎉 Order #{order_id} is now PAID! Bot will process it.")
            
            # Здесь можно добавить отправку Telegram уведомления напрямую
            # если нужна мгновенная реакция без polling
        
        return jsonify({"status": "received", "order_id": order_id})
        
    except Exception as e:
        logging.error(f"Order update webhook error: {e}")
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    logging.info(f"🚀 Webhook server starting on port {port}")
    app.run(host="0.0.0.0", port=port)
