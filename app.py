import os
import re
import sqlite3
import secrets
import hmac
from datetime import datetime, timezone
from urllib.parse import quote_plus

import requests
from pathlib import Path
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, abort
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "guild_glory.db"
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1", PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 7)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE COLLATE NOCASE, password_hash TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")

def safe_next(value):
    if value and value.startswith('/') and not value.startswith('//'):
        return value
    return '/'

@app.context_processor
def inject_user():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return {"current_user": session.get("username"), "csrf_token": session["csrf_token"]}

@app.before_request
def protect_auth_forms():
    if request.method == "POST" and request.endpoint in {"register", "login", "logout"}:
        supplied = request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not expected or not hmac.compare_digest(supplied, expected):
            abort(400)

@app.get('/')
def home():
    return render_template('index.html')

@app.get('/how-to-use')
def how_to_use():
    return render_template('how_to_use.html')

@app.get('/account')
def account():
    if session.get('username'):
        return redirect('/')
    return render_template('account.html', mode=request.args.get('mode', 'login'), next_url=safe_next(request.args.get('next')))

@app.post('/register')
def register():
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '')
    confirm = request.form.get('confirm_password', '')
    next_url = safe_next(request.form.get('next'))
    if not re.fullmatch(r'[A-Za-z0-9_.-]{3,24}', username):
        flash('Username must be 3–24 characters: letters, numbers, dot, dash or underscore.')
        return render_template('account.html', mode='register', next_url=next_url), 400
    if len(password) < 8:
        flash('Password must contain at least 8 characters.')
        return render_template('account.html', mode='register', next_url=next_url), 400
    if password != confirm:
        flash('Password and confirm password do not match.')
        return render_template('account.html', mode='register', next_url=next_url), 400
    try:
        with db() as con:
            cur = con.execute('INSERT INTO users (username, password_hash) VALUES (?, ?)', (username, generate_password_hash(password)))
            user_id = cur.lastrowid
    except sqlite3.IntegrityError:
        flash('That username is already registered. Please log in.')
        return render_template('account.html', mode='register', next_url=next_url), 409
    session.clear(); session['user_id'] = user_id; session['username'] = username; session.permanent = True
    return redirect(next_url)

@app.post('/login')
def login():
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '')
    next_url = safe_next(request.form.get('next'))
    with db() as con:
        user = con.execute('SELECT id, username, password_hash FROM users WHERE username = ? COLLATE NOCASE', (username,)).fetchone()
    if not user or not check_password_hash(user['password_hash'], password):
        flash('Incorrect username or password.')
        return render_template('account.html', mode='login', next_url=next_url), 401
    session.clear(); session['user_id'] = user['id']; session['username'] = user['username']; session.permanent = True
    return redirect(next_url)

@app.post('/logout')
def logout():
    session.clear()
    return redirect('/')


# =========================================================
# FamGateway payment integration
# Configure credentials through environment variables.
# =========================================================
FAMGATEWAY_BASE = os.getenv("FAMGATEWAY_BASE_URL", "https://famgateway.in").rstrip("/")
FAMGATEWAY_API_KEY = os.getenv("FAMGATEWAY_API_KEY", "fam_e7550ab52ec3e5c3bf492abf1d1f9ccbca904bf9").strip()
FAMGATEWAY_UPI_ID = os.getenv("FAMGATEWAY_UPI_ID", "om-dhali.07@fam").strip()
MERCHANT_NAME = os.getenv("MERCHANT_NAME", "Guild Glory").strip()
APP_BASE_URL = os.getenv("APP_BASE_URL", "http://localhost:5000").rstrip("/")

PLANS = {
    "starter":   {"label": "Starter",           "amount": 20.00,  "bots": 4,  "glory": "20K"},
    "basic":     {"label": "Basic",             "amount": 40.00,  "bots": 8,  "glory": "40K"},
    "pro":       {"label": "Pro",               "amount": 60.00,  "bots": 12, "glory": "60K", "popular": True},
    "elite":     {"label": "Elite",             "amount": 80.00,  "bots": 16, "glory": "80K"},
    "guild_max": {"label": "Guild Level 7 MAX", "amount": 700.00, "bots": 0,  "glory": "MAX"},
}

def init_payment_db():
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY,
                plan TEXT NOT NULL,
                amount REAL NOT NULL,
                customer_name TEXT,
                customer_email TEXT,
                game_id TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                utr TEXT,
                transaction_id TEXT,
                payer_name TEXT,
                checkout_url TEXT,
                qr_url TEXT,
                upi_intent TEXT,
                created_at TEXT NOT NULL,
                paid_at TEXT
            )
        """)

def save_order(order):
    with db() as con:
        con.execute("""
            INSERT OR REPLACE INTO orders
            (order_id, plan, amount, customer_name, customer_email, game_id, status,
             utr, transaction_id, payer_name, checkout_url, qr_url, upi_intent,
             created_at, paid_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            order["order_id"], order["plan"], order["amount"],
            order.get("customer_name"), order.get("customer_email"), order.get("game_id"),
            order.get("status", "pending"), order.get("utr"), order.get("transaction_id"),
            order.get("payer_name"), order.get("checkout_url"), order.get("qr_url"),
            order.get("upi_intent"),
            order.get("created_at", datetime.now(timezone.utc).isoformat()),
            order.get("paid_at")
        ))

def get_order(order_id):
    with db() as con:
        row = con.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone()
        return dict(row) if row else None

def mark_order_paid(order_id, utr=None, transaction_id=None, payer_name=None):
    with db() as con:
        cur = con.execute("""
            UPDATE orders SET status='paid',
                utr=COALESCE(?, utr),
                transaction_id=COALESCE(?, transaction_id),
                payer_name=COALESCE(?, payer_name),
                paid_at=?
            WHERE order_id=?
        """, (utr, transaction_id, payer_name, datetime.now(timezone.utc).isoformat(), order_id))
        return cur.rowcount > 0

def mark_order_expired(order_id):
    with db() as con:
        con.execute("UPDATE orders SET status='expired' WHERE order_id=? AND status='pending'", (order_id,))

def fam_headers():
    return {
        "X-Api-Key": FAMGATEWAY_API_KEY,
        "Content-Type": "application/json",
        "Accept": "application/json"
    }

def fam_create_order(amount, customer_name=None, customer_email=None, customer_phone=None):
    if not FAMGATEWAY_API_KEY:
        raise RuntimeError("FAMGATEWAY_API_KEY is not configured")
    payload = {"amount": float(amount), "redirect_url": f"{APP_BASE_URL}/payment-success"}
    if customer_name: payload["customer_name"] = customer_name
    if customer_email: payload["customer_email"] = customer_email
    if customer_phone: payload["customer_phone"] = customer_phone
    response = requests.post(
        f"{FAMGATEWAY_BASE}/api/create-order",
        json=payload, headers=fam_headers(), timeout=25
    )
    response.raise_for_status()
    return response.json()

def fam_verify_order(order_id):
    if not FAMGATEWAY_API_KEY:
        raise RuntimeError("FAMGATEWAY_API_KEY is not configured")
    response = requests.get(
        f"{FAMGATEWAY_BASE}/api/verify-order.php",
        params={"order_id": order_id}, headers=fam_headers(), timeout=25
    )
    response.raise_for_status()
    return response.json()

def fam_public_checkout_status(order_id):
    response = requests.get(
        f"{FAMGATEWAY_BASE}/api/checkout-status.php",
        params={"order_id": order_id}, timeout=20
    )
    response.raise_for_status()
    return response.json()

def sync_order_from_verify(order_id):
    data = fam_verify_order(order_id)
    status = (data.get("status") or "").lower()
    inner = data.get("data") or {}
    if status == "success" and inner:
        mark_order_paid(
            order_id, utr=inner.get("utr"),
            transaction_id=inner.get("transaction_id"),
            payer_name=inner.get("sender_name") or inner.get("payer_name")
        )
        return True, data
    if status == "expired":
        mark_order_expired(order_id)
    return False, data

def make_qr_url(upi_intent):
    return "https://api.qrserver.com/v1/create-qr-code/?size=220x220&data=" + quote_plus(upi_intent)

def extract_upi_intent(data, amount, order_id):
    intent = (data.get("upi_intent") or data.get("upi_link") or data.get("upi_uri")
              or data.get("intent_url") or data.get("intent") or data.get("qr_data"))
    if intent and str(intent).lower().startswith("upi://"):
        return intent
    upi_id = data.get("upi_id") or data.get("merchant_upi") or data.get("vpa") or FAMGATEWAY_UPI_ID
    if upi_id:
        merchant = quote_plus(data.get("merchant_name") or MERCHANT_NAME)
        return (f"upi://pay?pa={quote_plus(upi_id)}&pn={merchant}"
                f"&am={amount:.2f}&cu=INR&tr={quote_plus(str(order_id))}"
                f"&tn={quote_plus('GuildGlory-' + str(order_id))}")
    return None

def extract_qr_url(data, upi_intent):
    qr = data.get("qr_url") or data.get("qr_code") or data.get("qr_image")
    if qr and str(qr).lower().startswith("upi://"):
        upi_intent = upi_intent or qr
        return make_qr_url(qr), upi_intent
    if not qr and upi_intent:
        qr = make_qr_url(upi_intent)
    return qr, upi_intent

@app.get("/payment-success")
def payment_success():
    return render_template("index.html")

@app.get("/api/plans")
def api_plans():
    return jsonify({"plans": [
        {"id": key, "label": value["label"], "amount": value["amount"]}
        for key, value in PLANS.items()
    ]})

@app.post("/api/create-order")
def api_create_order():
    body = request.get_json(silent=True) or {}
    plan_id = (body.get("plan") or "starter").lower().strip()
    if plan_id not in PLANS:
        return jsonify({"error": "Invalid plan"}), 400
    if not FAMGATEWAY_API_KEY:
        return jsonify({"error": "Payment gateway is not configured. Set FAMGATEWAY_API_KEY."}), 503

    plan = PLANS[plan_id]
    customer_name = str(body.get("customer_name") or "Guild Member").strip()[:100]
    customer_email = str(body.get("customer_email") or "").strip()[:200] or None
    game_id = str(body.get("game_id") or "").strip()[:80]
    customer_phone = str(body.get("customer_phone") or "").strip()[:30] or None

    try:
        gateway_resp = fam_create_order(
            plan["amount"], customer_name, customer_email, customer_phone
        )
    except requests.RequestException:
        app.logger.exception("FamGateway create-order failed")
        return jsonify({"error": "Payment gateway connection failed"}), 502
    except Exception:
        app.logger.exception("Order creation failed")
        return jsonify({"error": "Order could not be created"}), 500

    if (gateway_resp.get("status") or "").lower() != "success":
        app.logger.error("Gateway rejected order: %s", gateway_resp)
        return jsonify({"error": "Payment order failed"}), 502

    data = gateway_resp.get("data") or {}
    order_id = data.get("order_id")
    if not order_id:
        return jsonify({"error": "Gateway response did not include order_id"}), 502

    upi_intent = extract_upi_intent(data, plan["amount"], order_id)
    qr_url, upi_intent = extract_qr_url(data, upi_intent)
    save_order({
        "order_id": order_id, "plan": plan_id, "amount": plan["amount"],
        "customer_name": customer_name, "customer_email": customer_email,
        "game_id": game_id, "status": "pending",
        "checkout_url": data.get("checkout_url"), "qr_url": qr_url,
        "upi_intent": upi_intent
    })
    return jsonify({
        "order_id": order_id, "plan": plan_id, "amount": plan["amount"],
        "checkout_url": data.get("checkout_url"), "qr_url": qr_url,
        "upi_intent": upi_intent
    })

@app.get("/api/verify-order/<order_id>")
def api_verify_order(order_id):
    local = get_order(order_id)
    if not local:
        return jsonify({"error": "Order not found"}), 404
    if local["status"] == "paid":
        return jsonify({"paid": True, "status": "paid", "utr": local.get("utr"),
                        "transaction_id": local.get("transaction_id"),
                        "payer_name": local.get("payer_name")})
    try:
        paid, raw = sync_order_from_verify(order_id)
    except Exception:
        app.logger.exception("Payment verification failed")
        return jsonify({"error": "Verification failed"}), 502
    refreshed = get_order(order_id) or local
    inner = raw.get("data") or {}
    return jsonify({
        "paid": paid, "status": refreshed["status"],
        "utr": refreshed.get("utr") or inner.get("utr"),
        "transaction_id": refreshed.get("transaction_id") or inner.get("transaction_id"),
        "payer_name": refreshed.get("payer_name") or inner.get("sender_name")
    })

@app.get("/api/checkout-status/<order_id>")
def api_checkout_status(order_id):
    local = get_order(order_id)
    if not local:
        return jsonify({"error": "Order not found"}), 404
    if local["status"] == "paid":
        return jsonify({"payment_status": "success", "paid": True})
    try:
        public = fam_public_checkout_status(order_id)
    except Exception:
        app.logger.exception("Checkout status request failed")
        return jsonify({"error": "Status check failed"}), 502
    payment_status = (public.get("payment_status") or "").lower()
    if payment_status == "success":
        try:
            sync_order_from_verify(order_id)
        except Exception:
            app.logger.exception("Could not sync verified payment")
        return jsonify({"payment_status": "success", "paid": True})
    if payment_status == "expired":
        mark_order_expired(order_id)
        return jsonify({"payment_status": "expired", "paid": False})
    return jsonify({"payment_status": "pending", "paid": False})

init_payment_db()

@app.errorhandler(404)
def not_found(_):
    return render_template('404.html'), 404

init_db()

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5009)), debug=False)
