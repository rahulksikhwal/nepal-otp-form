# Nepal OTP Contact Form

A mobile-friendly Flask form for full name, Nepal mobile number, address, and optional email. Submit unlocks after OTP verification. The app generates the PDF in memory and opens a Save PDF dialog. No form database is used.

## 1. Put the project on GitHub

1. Extract the ZIP. Open the extracted `nepal-otp-form` folder. Keep its contents at the root of the repository.
2. In [GitHub](https://github.com/new), create a **private** repository called `nepal-otp-form`. Leave the README option unchecked.
3. From the project folder, run these commands, substituting your GitHub username. Sign in to GitHub when prompted.

   ```bash
   git init -b main
   git add .
   git commit -m "Add Nepal OTP contact form"
   git remote add origin https://github.com/YOUR_USERNAME/nepal-otp-form.git
   git push -u origin main
   ```

## 2. Create free Upstash Redis

1. Open [Upstash Console](https://console.upstash.com/), choose **Redis → Create Database**, choose the **Free** plan and select a region near the web service.
2. In the database’s REST connection details, copy the HTTPS URL and standard REST token. The read-only token cannot create challenges or count attempts.
3. Generate a separate signing secret locally with `python -c "import secrets; print(secrets.token_hex(32))"`.

Use these variables in the hosting dashboard. Set `APP_MODE=demo` initially.

| Name | Value |
|---|---|
| `APP_SECRET` | Random value generated above |
| `UPSTASH_REDIS_REST_URL` | HTTPS REST URL |
| `UPSTASH_REDIS_REST_TOKEN` | Standard REST token |
| `APP_MODE` | `demo` initially. Use `live` when ready to send real SMS. |
| `KUSHA_AUTH_TOKEN` | For live mode, the API token from Kusha SMS → Developers → API Tokens |
| `OTP_ALLOWED_NUMBERS` | For live mode, comma-separated Nepal mobile numbers you are authorized to test |

Keep credentials in hosting environment settings. The example environment file has blank values. Use a separate Upstash database for another deployment if testing both hosts so their send limits do not share counters.

## 3A. Deploy on Vercel for a personal, non-commercial demo

1. In [Vercel](https://vercel.com/new), sign in and connect GitHub. Import the repository above. On Hobby, use a personal GitHub repository you own.
2. Use the detected **Flask** preset and the repository root. Flask is exported as `app` in `app.py`. Leave the default build settings.
3. Under **Environment Variables**, add the four initial variables from step 2 to **Production**. Use the **Secret** type for the signing secret and Redis token. Add the Kusha token as a **Secret** when enabling live mode.
4. Click **Deploy**. From the project dashboard, open the production `*.vercel.app` domain. Use that stable project domain for the QR, since individual deployment URLs can change.
5. After a change to environment variables, redeploy the production deployment to apply the new values.

[Vercel Flask guide](https://vercel.com/docs/frameworks/backend/flask) · [Vercel Hobby terms](https://vercel.com/legal/terms#hobby-plan)

## 3B. Deploy on Render Free for a CG office pilot

1. In [Render Dashboard](https://dashboard.render.com/), choose **New → Web Service** and connect the private GitHub repository.
2. Choose branch `main`, a Python runtime and the **Free** instance. Leave root directory empty.
3. Set **Build Command** to `pip install -r requirements.txt` and **Start Command** to `gunicorn --bind 0.0.0.0:$PORT app:app`.
4. Add the four initial variables from step 2 to **Environment Variables** and deploy. The optional health check path is `/healthz`.
5. Use the dashboard’s `*.onrender.com` service URL for the QR. The first open after an idle period may take about a minute.

[Render Flask guide](https://render.com/docs/deploy-flask) · [Render free tier](https://render.com/docs/free)

## 4. Verify the flow, then enable live OTP

1. Open the deployment on a phone and enter sample information and a Nepal-format mobile number. Request an OTP and verify with `123456`. Demo mode uses the same verification and PDF flow and sends no text messages.
2. Submit, select **Save PDF**, and open the downloaded file to check the details. Browser settings determine where the file is saved.
3. In Kusha SMS, check that the **API wallet** has an SMS credit. Set `KUSHA_AUTH_TOKEN` and `OTP_ALLOWED_NUMBERS` on the host. Start with one number you control. Set `APP_MODE=live` and redeploy.
4. Request one OTP on that number, verify the code received by SMS, and download the PDF again. Kusha has no sandbox. A live send uses an API credit.
5. Live safeguards include a 60-second resend cooldown, 3 sends per number per hour, 30 total requests reserved for SMS per hour, 5 incorrect verification attempts per challenge, and a five-minute OTP lifetime. A successful verification is valid for 15 minutes and consumed after one PDF submission. The application temporarily keeps a keyed phone identifier, challenge state and rate counters in Redis. Name, address and email are used to render the PDF and are not saved by the app.

## 5. Generate the static QR

After verifying the final HTTPS URL on a phone, run these commands in the project folder.

```bash
python -m pip install -r requirements.txt
python make_qr.py https://YOUR-FINAL-DEPLOYMENT-URL/
```

Use `form-qr.png` for sharing and `form-qr.svg` for print. Scan the result to check the URL before printing.

## Run locally

Install Python 3.12 and `python -m pip install -r requirements.txt`. Set the four demo variables above in your shell and set `LOCAL_HTTP=1` only for localhost. Start the app with `python -m flask --app app run` and open `http://127.0.0.1:5000`. A local run still uses your Upstash database. The `.env.example` file lists variable names. Set them in your shell or load them with a local environment manager.
