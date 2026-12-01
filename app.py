import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path

import requests
from flask import Flask, abort, jsonify, render_template, request, send_file, session
from fpdf import FPDF

BASE = Path(__file__).resolve().parent
KUSHA = "https://kushasms.com"
NEPAL_TIME = timezone(timedelta(hours=5, minutes=45))
OTP_TTL = 300
VERIFIED_TTL = 900
RESEND_WAIT = 60
DEMO_CODE = "123456"

# Check and reserve the send budget and create the challenge atomically.
RESERVE = """
if redis.call('EXISTS', KEYS[2]) == 1 then return 'wait' end
if tonumber(redis.call('GET', KEYS[3]) or '0') >= 3 then return 'limit' end
if tonumber(redis.call('GET', KEYS[4]) or '0') >= 30 then return 'limit' end
for i = 3, 4 do
  if redis.call('INCR', KEYS[i]) == 1 then redis.call('EXPIRE', KEYS[i], 3600) end
end
redis.call('SET', KEYS[2], '1', 'EX', tonumber(ARGV[3]))
redis.call('SET', KEYS[1], 'pending:' .. ARGV[1], 'EX', tonumber(ARGV[2]))
redis.call('DEL', KEYS[5], KEYS[6])
return 'ok'
"""

MARK_QUEUED = """
if redis.call('GET', KEYS[1]) ~= 'pending:' .. ARGV[1] then return 0 end
redis.call('SET', KEYS[1], ARGV[1], 'KEEPTTL')
return 1
"""

VERIFY = """
local current = redis.call('GET', KEYS[1])
if not current then return 'expired' end
if string.sub(current, 1, 8) == 'pending:' then return 'pending' end
if current == ARGV[1] then
  redis.call('DEL', KEYS[1], KEYS[2])
  redis.call('SET', KEYS[3], ARGV[2], 'EX', tonumber(ARGV[3]))
  return 'ok'
end
if redis.call('INCR', KEYS[2]) == 1 then redis.call('EXPIRE', KEYS[2], tonumber(ARGV[4])) end
if tonumber(redis.call('GET', KEYS[2])) >= 5 then
  redis.call('DEL', KEYS[1], KEYS[2])
  return 'locked'
end
return 'wrong'
"""

CONSUME = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
return redis.call('DEL', KEYS[1])
"""


def normalize_phone(value):
    if not isinstance(value, str):
        return None
    local = re.sub(r"[ ()-]", "", value.strip())
    if local.startswith("+977"):
        local = local[4:]
    elif len(local) == 13 and local.startswith("977"):
        local = local[3:]
    return local if re.fullmatch(r"9[0-9]{9}", local) else None


class UpstreamError(RuntimeError):
    def __init__(self, service, operation, reason, status=None):
        super().__init__(reason)
        self.service = service
        self.operation = operation
        self.reason = reason
        self.status = status


def request_json(service, operation, method, url, **kwargs):
    try:
        response = method(url, timeout=8, allow_redirects=False, **kwargs)
    except requests.RequestException as exc:
        raise UpstreamError(service, operation, type(exc).__name__) from None

    if not 200 <= response.status_code < 300:
        reason = "http-error"
        if service == "Upstash":
            # Inspect only known error categories. Never log upstream bodies or headers.
            body = response.text.lower()
            if "wrongpass" in body or response.status_code == 401:
                reason = "invalid-token"
            elif "noperm" in body or "readonly" in body or "read-only" in body:
                reason = "insufficient-token-permissions"
            elif "user_script" in body or "script" in body and response.status_code == 400:
                reason = "redis-script-error"
        raise UpstreamError(service, operation, reason, response.status_code)

    try:
        data = response.json()
    except ValueError:
        raise UpstreamError(service, operation, "invalid-json", response.status_code) from None
    if not isinstance(data, dict):
        raise UpstreamError(service, operation, "unexpected-json", response.status_code)
    return data


def redis_command(*command, operation="command"):
    url = os.getenv("UPSTASH_REDIS_REST_URL", "").strip()
    token = os.getenv("UPSTASH_REDIS_REST_TOKEN", "").strip()
    if not url or not token:
        raise UpstreamError("Upstash", operation, "missing-rest-url-or-token")
    data = request_json(
        "Upstash", operation, requests.post, url.rstrip("/"),
        headers={"Authorization": f"Bearer {token}"},
        json=list(command),
    )
    if "result" not in data:
        raise UpstreamError("Upstash", operation, "missing-result", 200)
    return data["result"]


def redis_script(script, keys, *args):
    operation = {
        RESERVE: "reserve-otp",
        MARK_QUEUED: "activate-otp",
        VERIFY: "verify-otp",
        CONSUME: "consume-verification",
    }[script]
    return redis_command("EVAL", script, len(keys), *keys, *args, operation=operation)


def send_kusha_sms(phone, code, send_id):
    headers = {"auth-token": os.environ["KUSHA_AUTH_TOKEN"].strip()}
    balance = request_json(
        "Kusha SMS", "check-credit", requests.get,
        f"{KUSHA}/sms/v4/available-credit", headers=headers,
    )
    available = balance.get("available_credit")
    if not isinstance(available, (int, float)):
        reason = "invalid-token" if "auth token" in str(balance.get("message", "")).lower() else "missing-credit-balance"
        raise UpstreamError("Kusha SMS", "check-credit", reason, 200)
    if available < 1:
        raise UpstreamError("Kusha SMS", "check-credit", "insufficient-api-credit", 200)

    data = request_json(
        "Kusha SMS", "queue-otp", requests.post, f"{KUSHA}/sms/v4/send-user",
        headers={**headers, "Idempotency-Key": send_id},
        json={"to": [phone], "text": [f"Your form verification code is {code}. It expires in 5 minutes."]},
    )
    return any(
        item.get("status") == "queued" and normalize_phone(item.get("mobile")) == phone
        for result in data.get("responses", [])
        if result.get("error") is False
        for item in result.get("data", {}).get("valid", [])
    )


def make_pdf(name, phone, address, email):
    pdf = FPDF()
    pdf.set_title("Form submission")
    pdf.add_page()
    pdf.add_font("Noto", fname=BASE / "fonts" / "NotoSans-Regular.ttf")
    pdf.add_font("NotoDevanagari", fname=BASE / "fonts" / "NotoSansDevanagari-Regular.ttf")
    pdf.set_font("Noto", size=20)
    pdf.set_fallback_fonts(["NotoDevanagari"])
    pdf.set_text_shaping(True)
    pdf.cell(0, 13, "Form submission", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    for label, value in (
        ("Full name", name),
        ("Verified mobile", f"+977 {phone}"),
        ("Address", address),
        ("Email", email or "—"),
        ("Submitted on", datetime.now(NEPAL_TIME).strftime("%d %b %Y, %I:%M %p (Nepal time)")),
    ):
        pdf.set_font_size(10)
        pdf.set_text_color(70, 85, 100)
        pdf.cell(0, 6, label, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font_size(12)
        pdf.set_text_color(20, 34, 50)
        pdf.multi_cell(0, 7, value, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)
    return BytesIO(pdf.output())


def create_app(application=None):
    app = Flask(__name__) if application is None else application
    secret = os.getenv("APP_SECRET")
    if not secret or len(secret) < 32:
        raise RuntimeError("Set APP_SECRET to a random value with at least 32 characters.")
    mode = os.getenv("APP_MODE", "demo")
    if mode not in {"demo", "live"}:
        raise RuntimeError("APP_MODE must be demo or live.")
    demo = mode == "demo"
    allowed = {
        normalized for value in os.getenv("OTP_ALLOWED_NUMBERS", "").split(",")
        if (normalized := normalize_phone(value)) is not None
    }
    if not demo and (not allowed or not os.getenv("KUSHA_AUTH_TOKEN")):
        raise RuntimeError("Live mode requires KUSHA_AUTH_TOKEN and OTP_ALLOWED_NUMBERS.")
    app.config.update(
        SECRET_KEY=secret,
        SESSION_COOKIE_SECURE=os.getenv("LOCAL_HTTP") != "1",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=16_384,
    )

    def digest(value):
        return hmac.digest(secret.encode(), value.encode(), "sha256").hex()

    def keys_for(phone):
        scope = "form:demo:" if demo else "form:live:"
        identity = digest(f"phone:{phone}")
        browser = session["browser"]
        challenge = f"{scope}{identity}:{browser}"
        return challenge + ":otp", challenge + ":attempts", challenge + ":verified", scope + identity, scope

    def fail(message, status=400):
        return jsonify(error=message), status

    @app.before_request
    def check_form_request():
        if request.method == "POST" and request.path.startswith("/api/"):
            token = session.get("csrf", "")
            supplied = request.headers.get("X-Form-Token", "")
            if not token or not supplied.isascii() or not hmac.compare_digest(token, supplied):
                abort(403)
            if not request.is_json or not isinstance(request.get_json(silent=True), dict):
                abort(400)

    @app.after_request
    def secure_pages(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        if request.path == "/" or request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def index():
        if "browser" not in session:
            session["browser"] = secrets.token_hex(16)
            session["csrf"] = secrets.token_urlsafe(24)
        return render_template("index.html", csrf=session["csrf"], demo=demo)

    @app.get("/healthz")
    def health():
        return jsonify(status="ok")

    @app.post("/api/otp/send")
    def send_code():
        phone = normalize_phone(request.json.get("phone"))
        if not phone:
            return fail("Enter a valid Nepal mobile number.")
        if not demo and phone not in allowed:
            return fail("This phone number is outside the approved test group.", 403)
        otp, attempts, verified, phone_key, scope = keys_for(phone)
        code = DEMO_CODE if demo else f"{secrets.randbelow(1_000_000):06d}"
        code_hash = digest(f"{otp}:{code}")
        result = redis_script(
            RESERVE, [otp, phone_key + ":cooldown", phone_key + ":hour", scope + "hour", attempts, verified],
            code_hash, OTP_TTL, RESEND_WAIT,
        )
        if result == "wait":
            return fail("Please wait one minute between OTP requests.", 429)
        if result == "limit":
            return fail("Too many OTP requests. Please try again later.", 429)
        if result != "ok":
            return fail("OTP verification is temporarily unavailable.", 503)
        if not demo and not send_kusha_sms(phone, code, secrets.token_hex(16)):
            return fail("The SMS gateway could not queue the OTP. Please try again in one minute.", 502)
        if not redis_script(MARK_QUEUED, [otp], code_hash):
            return fail("Please request a new OTP.", 409)
        return jsonify(message="Use demo code 123456." if demo else "OTP requested. Check your SMS inbox.",
                       resendAfter=RESEND_WAIT)

    @app.post("/api/otp/verify")
    def verify_code():
        phone = normalize_phone(request.json.get("phone"))
        code = request.json.get("code")
        if not phone or not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
            return fail("Enter the six-digit OTP.")
        otp, attempts, verified, _, _ = keys_for(phone)
        result = redis_script(VERIFY, [otp, attempts, verified], digest(f"{otp}:{code}"),
                              secrets.token_hex(16), VERIFIED_TTL, OTP_TTL)
        messages = {
            "pending": "The OTP is being sent. Please try again shortly.",
            "wrong": "The OTP is incorrect.",
            "locked": "Too many incorrect attempts. Request a new OTP.",
            "expired": "The OTP has expired. Request a new one.",
        }
        if result != "ok":
            return fail(messages.get(result, "Please request a new OTP."))
        return jsonify(message="Mobile number verified.")

    @app.post("/api/submit")
    def submit():
        payload = request.json
        phone = normalize_phone(payload.get("phone"))
        fields = []
        for field, maximum in (("name", 100), ("address", 300), ("email", 160)):
            value = payload.get(field, "")
            if not isinstance(value, str) or len(value.strip()) > maximum:
                return fail("One of the form fields is invalid.")
            fields.append(" ".join(value.split()))
        name, address, email = fields
        if not name or not address or not phone or (email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)):
            return fail("Check the required fields and the email address.")
        _, _, verified, _, _ = keys_for(phone)
        ticket = redis_command("GET", verified)
        if not ticket:
            return fail("Verify your mobile number before submitting.", 403)
        pdf = make_pdf(name, phone, address, email)
        if not redis_script(CONSUME, [verified], ticket):
            return fail("Verify your mobile number before submitting.", 403)
        return send_file(pdf, mimetype="application/pdf", as_attachment=True,
                         download_name="form-submission.pdf", max_age=0)

    @app.errorhandler(UpstreamError)
    def upstream_error(error):
        app.logger.warning(
            "OTP provider error: provider=%s operation=%s upstream_status=%s reason=%s",
            error.service, error.operation, error.status if error.status is not None else "-",
            error.reason,
        )
        if error.service == "Upstash":
            return fail("The OTP store is temporarily unavailable. Please try again shortly.", 503)
        if error.reason == "insufficient-api-credit":
            return fail("The SMS gateway has insufficient API credit.", 503)
        return fail("The SMS gateway is temporarily unavailable. Please try again shortly.", 502)

    @app.errorhandler(requests.RequestException)
    @app.errorhandler(RuntimeError)
    @app.errorhandler(KeyError)
    def service_error(error):
        app.logger.warning("Form service error: %s", type(error).__name__)
        return fail("The verification service is temporarily unavailable. Please try again shortly.", 503)

    @app.errorhandler(403)
    def forbidden(_error):
        return fail("Refresh the form and try again.", 403)

    return app


app = Flask(__name__)
create_app(app)
