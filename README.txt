GUILD GLORY WEBSITE — TERMUX SETUP

1. Extract this folder.
2. Open Termux in this folder.
3. Run: python -m pip install -r requirements.txt
4. Set a persistent private secret key (required for stable sessions, especially in production):
   export SECRET_KEY='a-long-random-secret-value'
5. For HTTPS hosting set: export COOKIE_SECURE=1
6. Run: python app.py
7. Open: http://127.0.0.1:5000

ACCOUNT SYSTEM
- Create account with username, password and confirm password.
- Passwords are stored as Werkzeug password hashes in guild_glory.db.
- Login/logout uses Flask sessions.

HOW TO USE
- The How to Use button opens /how-to-use as a separate page.

VIDEO AD
- A sample Guild Glory promotional MP4 is already included at static/ads/ad.mp4.
- The video is muted autoplay and loops; users can use the player controls.
- This is a promotional video clip, not a paid third-party ad network integration.

PAYMENT SETUP
- FamGateway order creation and server-side verification routes are integrated in app.py.
- Set FAMGATEWAY_API_KEY as an environment variable before enabling payments. Optional settings: FAMGATEWAY_BASE_URL, FAMGATEWAY_UPI_ID, MERCHANT_NAME and APP_BASE_URL.
- Never put the private API key in HTML, JavaScript, screenshots, or a public repository.
- The API key is intentionally not hardcoded in this ZIP. Payment must be tested with the gateway account before accepting real payments.

SECURITY
- Use HTTPS in production, set a strong SECRET_KEY, keep guild_glory.db private, back it up securely, and do not run Flask debug mode publicly.
