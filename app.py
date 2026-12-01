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
