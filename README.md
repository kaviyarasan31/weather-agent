# Weather Agent — AI-Powered Weather Briefing

A Python weather briefing app that retrieves live weather data from **Open-Meteo**, generates practical travel guidance with **Groq AI** (with built-in rule-based fallback), and can deliver the report through **Gmail**.

The application creates a clean HTML weather report and opens it in your browser. It can also send the same report by email immediately or on a daily schedule.

## Features

- Live current weather, daily forecast, and next 12 hours of hourly forecast.
- Current conditions: temperature, feels-like temperature, humidity, rain, cloud cover, wind, pressure, and air quality when available.
- Groq-powered travel guidance for umbrella, car, bike, clothing, health, and best time to go out.
- Built-in guidance fallback when a Groq API key is not configured or the AI service is unavailable.
- Responsive HTML email/report with sections for Current Conditions, Today, Next 12 Hours, Travel Guidance, and Precautions.
- Gmail delivery using secure SMTP (STARTTLS on port 587, with SSL on port 465 as fallback).
- One-time or repeating scheduled email delivery.
- Connection checks for Open-Meteo, Groq models, and Gmail SMTP.

## Report layout

The HTML report contains Current Conditions, Today, Next 12 Hours, Travel Guidance, and Precautions sections. It is generated locally and opened in your default browser.

## Requirements

- Python 3.9 or newer.
- Internet connection.
- No third-party Python packages are required; the application uses the Python standard library.
- Optional: Groq API key for AI-generated guidance.
- Optional: Gmail account with 2-Step Verification and a Gmail App Password for sending email.

## Setup

1. Clone this repository:

   ```bash
   git clone https://github.com/YOUR-USERNAME/weather-agent.git
   cd weather-agent
   ```

2. Run the application:

   ```bash
   python app.py
   ```

3. On first launch, enter your Groq API key when prompted. Press Enter to skip it and use the built-in guidance instead.

The application fetches the weather, generates a local HTML preview, and opens it in your default browser. It then displays the interactive console menu.

## Configure API keys securely

Do not paste API keys or passwords into the Python source code or commit them to GitHub.

### Groq API key (PowerShell)

Create an API key in the [Groq Console](https://console.groq.com/keys), then set it in the current PowerShell window:

```powershell
$env:GROQ_API_KEY="YOUR_GROQ_API_KEY"
python app.py
```

The app checks the configured preferred models in this order:

1. `openai/gpt-oss-120b`
2. `openai/gpt-oss-20b`
3. `qwen/qwen3.8-27b`

The application uses a model available to the API key and falls back to built-in rules if Groq cannot be used.

### Gmail configuration

To send email, the app asks for:

- Sender Gmail address.
- Gmail App Password (entered as a hidden prompt).
- Receiver email address or comma-separated receiver addresses.

Use a Google [App Password](https://support.google.com/accounts/answer/185833?hl=en) rather than your normal Google account password. App Passwords require 2-Step Verification. Keep the password private and never commit it to this repository.

You can also set the following environment variables in PowerShell before running the app:

```powershell
$env:GMAIL_ADDRESS="sender@gmail.com"
$env:GMAIL_APP_PASSWORD="YOUR_GMAIL_APP_PASSWORD"
$env:RECEIVER_EMAIL="receiver@gmail.com"
python app.py
```

## Console menu

| Option | Action |
|---|---|
| `1` | Check Open-Meteo, Groq models, and Gmail SMTP connections |
| `2` | Generate or reopen the HTML report without sending email |
| `3` | Send the weather briefing by email now |
| `4` | Schedule email delivery at one or more times |
| `0` | Exit |

For scheduled delivery, keep the computer awake and leave the application running. The scheduler runs while the process is active; it is not a Windows background service.

## Location and time zone

The default location is configured in `app.py` as Coimbatore, Tamil Nadu, India. Update `LATITUDE`, `LONGITUDE`, `PLACE_NAME`, and `UTC_OFFSET_HOURS` near the top of the file to use another location. The default time zone offset is India Standard Time (UTC+05:30).

## Generated local files

The following files are generated while the app runs and are intentionally excluded from Git:

- `weather_briefing.html` — local HTML preview.
- `weather_agent.log` — application log.
- `__pycache__/` and Python bytecode files.

## Data sources

- [Open-Meteo Forecast API](https://open-meteo.com/)
- [Open-Meteo Air Quality API](https://open-meteo.com/en/docs/air-quality-api)
- [Groq API](https://console.groq.com/docs)

## Security

Never commit `.env` files, API keys, Gmail App Passwords, access tokens, or other credentials. If a credential is accidentally exposed, revoke it and create a replacement immediately.
