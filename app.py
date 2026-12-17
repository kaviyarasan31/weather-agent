#!/usr/bin/env python3
"""
Weather Agent (console app)
Open-Meteo (no API key) -> Groq LLM guidance -> Gmail SMTP, on a precise schedule.

Requires Python 3.9+. Standard library only, nothing to install.
Run:  python app.py
"""
import getpass
import html
import json
import os
import re
import smtplib
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

# ======================================================================
# CONFIGURATION  (edit these)
# ======================================================================
# Your exact coordinates. In Google Maps, right-click your building and
# click the two numbers to copy them. CHECK THE VALUES BELOW.
LATITUDE = 11.0018
LONGITUDE = 76.9947
PLACE_NAME = "Coimbatore, Tamil Nadu, India"

# Time zone used for scheduling. India Standard Time is UTC+05:30.
UTC_OFFSET_HOURS = 5.5

SENDER_EMAIL = ""      # your Gmail address (or env GMAIL_ADDRESS)
RECEIVER_EMAIL = ""    # receiver(s), comma separated (or env RECEIVER_EMAIL)
# Keep secrets out of the file: set env variables, or type them when asked.
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")

# Tried in this order, after checking which ones your Groq account lists.
PREFERRED_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]

PREPARE_SECONDS_BEFORE = 90   # fetch data and write the mail this early
LATE_LIMIT_SECONDS = 600      # skip a run if the PC woke up later than this
# ======================================================================

SENDER_EMAIL = SENDER_EMAIL or os.getenv("GMAIL_ADDRESS", "")
RECEIVER_EMAIL = RECEIVER_EMAIL or os.getenv("RECEIVER_EMAIL", "")
TZ = timezone(timedelta(hours=UTC_OFFSET_HOURS))
GROQ_BASE = "https://api.groq.com/openai/v1"
LOG_FILE = Path(__file__).with_name("weather_agent.log")
PREVIEW_FILE = Path(__file__).with_name("weather_briefing.html")

WMO = {0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
       45: "Fog", 48: "Rime fog", 51: "Light drizzle", 53: "Drizzle",
       55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
       61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain",
       67: "Freezing rain", 71: "Light snow", 73: "Snow", 75: "Heavy snow",
       77: "Snow grains", 80: "Light showers", 81: "Showers",
       82: "Violent showers", 85: "Snow showers", 86: "Snow showers",
       95: "Thunderstorm", 96: "Thunderstorm with hail",
       99: "Thunderstorm with hail"}

ADVICE_FIELDS = [("summary", "Summary"), ("umbrella", "Umbrella"), ("car", "Car"),
                 ("bike", "Bike"), ("mode", "Recommended mode"),
                 ("clothing", "Clothing"), ("health", "Health"),
                 ("best_time", "Best time to go out")]

def now():
    return datetime.now(TZ)


def log(message):
    line = f"[{now():%Y-%m-%d %H:%M:%S}] {message}"
    print(line)
    try:
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- HTTP
def http_json(url, payload=None, headers=None, retries=3, timeout=25):
    headers = {"User-Agent": "weather-agent/1.0", "Accept": "application/json",
               **(headers or {})}
    body = None
    if payload is not None:
        body = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, data=body, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as err:
            detail = err.read().decode(errors="replace")[:300]
            if (err.code != 429 and err.code < 500) or attempt == retries:
                raise RuntimeError(f"HTTP {err.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError,
                json.JSONDecodeError) as err:
            if attempt == retries:
                raise RuntimeError(f"Network error: {err}") from None
        time.sleep(2 * attempt)


# ---------------------------------------------------------------- Weather
def compass(degrees):
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][round(degrees / 45) % 8]


def fetch_air_quality():
    """Optional: the report is still sent if this service is down."""
    query = urllib.parse.urlencode({
        "latitude": LATITUDE, "longitude": LONGITUDE, "timezone": "auto",
        "current": "us_aqi,pm2_5,pm10"})
    try:
        cur = http_json("https://air-quality-api.open-meteo.com/v1/air-quality?"
                        + query)["current"]
        aqi = cur["us_aqi"]
        level = next(name for limit, name in [
            (50, "Good"), (100, "Moderate"),
            (150, "Unhealthy for sensitive groups"), (200, "Unhealthy"),
            (300, "Very unhealthy"), (10000, "Hazardous")] if aqi <= limit)
        return (f"US AQI {aqi} ({level}), PM2.5 {cur['pm2_5']}, "
                f"PM10 {cur['pm10']}")
    except (RuntimeError, KeyError, TypeError, StopIteration):
        return "Not available"


def fetch_weather():
    params = {
        "latitude": LATITUDE, "longitude": LONGITUDE, "timezone": "auto",
        "forecast_days": 2,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,"
                   "precipitation,weather_code,cloud_cover,surface_pressure,"
                   "wind_speed_10m,wind_direction_10m,wind_gusts_10m",
        "hourly": "temperature_2m,precipitation_probability,precipitation,"
                  "weather_code,wind_speed_10m,visibility",
        "daily": "weather_code,wind_speed_10m_max,"
                 "temperature_2m_max,temperature_2m_min,"
                 "precipitation_probability_max,precipitation_sum,"
                 "uv_index_max,sunrise,sunset",
    }
    data = http_json("https://api.open-meteo.com/v1/forecast?"
                     + urllib.parse.urlencode(params))
    cur, hourly, daily = data["current"], data["hourly"], data["daily"]
    # Next 12 hours, starting with the current hour at the location.
    hour_now = cur["time"][:13] + ":00"
    start = next((i for i, t in enumerate(hourly["time"]) if t >= hour_now), 0)
    hours = [{
        "time": hourly["time"][i][11:16],
        "temp": hourly["temperature_2m"][i],
        "rain_chance": hourly["precipitation_probability"][i] or 0,
        "rain_mm": hourly["precipitation"][i] or 0,
        "sky": WMO.get(hourly["weather_code"][i], "Unknown"),
        "wind": hourly["wind_speed_10m"][i],
        "visibility_km": round((hourly["visibility"][i] or 0) / 1000, 1),
    } for i in range(start, min(start + 12, len(hourly["time"])))]
    return {
        "place": PLACE_NAME,
        "coordinates": f"{LATITUDE}, {LONGITUDE}",
        "observed_at": cur["time"].replace("T", " "),
        "current": {
            "sky": WMO.get(cur["weather_code"], "Unknown"),
            "temp": cur["temperature_2m"],
            "feels_like": cur["apparent_temperature"],
            "humidity": cur["relative_humidity_2m"],
            "rain_mm": cur["precipitation"],
            "wind": cur["wind_speed_10m"],
            "gusts": cur["wind_gusts_10m"],
            "wind_direction": compass(cur["wind_direction_10m"]),
            "cloud_cover": cur["cloud_cover"],
            "pressure": round(cur["surface_pressure"]),
        },
        "air_quality": fetch_air_quality(),
        "today": {
            "outlook": WMO.get(daily["weather_code"][0], "Unknown"),
            "max_wind": daily["wind_speed_10m_max"][0],
            "max": daily["temperature_2m_max"][0],
            "min": daily["temperature_2m_min"][0],
            "rain_chance": daily["precipitation_probability_max"][0] or 0,
            "rain_total_mm": daily["precipitation_sum"][0] or 0,
            "uv_max": daily["uv_index_max"][0],
            "sunrise": daily["sunrise"][0][11:16],
            "sunset": daily["sunset"][0][11:16],
        },
        "next_hours": hours,
    }


# ---------------------------------------------------------------- Guidance
def rule_advice(w):
    """Used when Groq is unavailable, so the mail still goes out."""
    hours = w["next_hours"]
    rain = max((h["rain_chance"] for h in hours), default=0)
    wet = rain >= 40 or w["current"]["rain_mm"] > 0
    storm = any("Thunder" in h["sky"] for h in hours)
    feels = w["current"]["feels_like"]
    best = min(hours, key=lambda h: (h["rain_chance"], abs(h["temp"] - 26)),
               default=None)
    car = "Suitable. Drive carefully on wet roads." if wet else "Suitable."
    bike = ("Avoid. Rain, storm or strong gusts expected."
            if wet or storm or w["current"]["gusts"] >= 40 else "Suitable.")
    hot = (w["today"]["uv_max"] or 0) >= 6 or feels >= 32
    precautions = ["Stay hydrated", "Check tyre pressure before travel"]
    if hot:
        precautions.append("Apply sunscreen SPF30+")
    if wet:
        precautions.append("Carry an umbrella or raincoat")
    return {
        "summary": f"{w['current']['sky']}, {w['current']['temp']} C. "
                   f"Highest rain chance in the next 12 hours: {rain}%.",
        "umbrella": "Carry an umbrella." if wet else "Not needed for now.",
        "car": car,
        "bike": bike,
        "mode": "Car" if bike.startswith("Avoid") else "Car or bike",
        "clothing": "Light cotton clothes." if feels >= 28 else
                    "Comfortable clothes; carry a light layer.",
        "health": "Drink water and use sun protection." if hot
                  else "No special precautions.",
        "best_time": f"Around {best['time']}." if best else "No forecast available.",
        "precautions": precautions,
    }


def list_groq_models():
    data = http_json(f"{GROQ_BASE}/models",
                     headers={"Authorization": f"Bearer {GROQ_API_KEY}"})
    return sorted(m["id"] for m in data["data"] if m.get("active", True))


def ask_model(model, weather):
    keys = [k for k, _ in ADVICE_FIELDS]
    system = (
        "You are a travel-readiness advisor. Use only the weather data given. "
        "Reply with one JSON object with these string keys: "
        + ", ".join(keys) + ", plus 'precautions', a list of exactly 5 short "
        "strings. 'car' and 'bike' each state suitability with a reason; "
        "'mode' says which to prefer. Each string is concise plain text. "
        "No emojis, no markdown."
    )
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": json.dumps(weather)}],
        "temperature": 0.3,
        "max_completion_tokens": 2000,
        "response_format": {"type": "json_object"},
    }
    if model.startswith("openai/gpt-oss"):
        payload["reasoning_effort"] = "low"
    elif model.startswith("qwen/"):
        payload["reasoning_effort"] = "none"
    data = http_json(f"{GROQ_BASE}/chat/completions", payload,
                     {"Authorization": f"Bearer {GROQ_API_KEY}"},
                     retries=2, timeout=20)
    advice = json.loads(data["choices"][0]["message"]["content"])
    if not all(str(advice.get(k, "")).strip() for k in keys):
        raise ValueError("reply is missing fields")
    items = advice.get("precautions")
    if not isinstance(items, list) or not items:
        raise ValueError("reply has no precautions list")
    result = {k: clean(advice[k]) for k in keys}
    result["precautions"] = [clean(i) for i in items[:5]]
    return result


def clean(text):
    text = re.sub(r"[\U00010000-\U0010FFFF☀-➿️*#`]", "", str(text))
    return " ".join(text.split())[:300]


def get_advice(weather):
    if not GROQ_API_KEY:
        log("No Groq key. Using built-in rules.")
        return rule_advice(weather), "Built-in rules"
    try:
        available = list_groq_models()
        models = [m for m in PREFERRED_MODELS if m in available]
    except RuntimeError as err:
        log(f"Could not list Groq models: {err}")
        models = PREFERRED_MODELS
    for model in models:
        try:
            return ask_model(model, weather), model
        except (RuntimeError, ValueError, KeyError, TypeError,
                AttributeError) as err:
            log(f"Model {model} failed: {err}")
    log("No Groq model worked. Using built-in rules.")
    return rule_advice(weather), "Built-in rules"


# ---------------------------------------------------------------- Mail template
def table(title, rows, headers=None):
    cell = ("padding:8px 10px;border:1px solid #e3e6ea;text-align:left;"
            "vertical-align:top;")
    head = ""
    if headers:
        head = "<tr>" + "".join(
            f'<th style="{cell}padding:6px;background:#eef1f4;">{html.escape(h)}</th>'
            for h in headers) + "</tr>"
    body = ""
    for n, row in enumerate(rows):
        shade = "background:#f8f9fb;" if n % 2 else ""
        body += "<tr>"
        for col, value in enumerate(row):
            if headers:
                style = cell + "padding:6px;" + shade
            elif col == 0:
                style = cell + "width:32%;font-weight:bold;background:#eef1f4;"
            else:
                style = cell + shade
            body += f'<td style="{style}">{html.escape(str(value))}</td>'
        body += "</tr>"
    size = "11px" if headers else "13px"
    return (f'<div style="font-size:12px;margin:18px 0 6px;color:#4a5563;">'
            f'{html.escape(title.upper())}</div><table width="100%" cellspacing="0" '
            f'cellpadding="0" style="border-collapse:collapse;font-size:{size};">'
            f'{head}{body}</table>')


def build_report(weather, advice, source):
    cur, day = weather["current"], weather["today"]
    hour_heads = ["Time", "Condition", "Temp", "Rain chance", "Rain", "Wind",
                  "Visibility"]
    sections = [
        ("Current conditions", [
            ("Condition", cur["sky"]),
            ("Temperature", f"{cur['temp']} C (feels like {cur['feels_like']} C)"),
            ("Humidity", f"{cur['humidity']} %"),
            ("Rain now", f"{cur['rain_mm']} mm"),
            ("Cloud cover", f"{cur['cloud_cover']} %"),
            ("Wind", f"{cur['wind']} km/h {cur['wind_direction']}, "
                     f"gusts {cur['gusts']} km/h"),
            ("Pressure", f"{cur['pressure']} hPa"),
            ("Air quality", weather["air_quality"])], None),
        ("Today", [
            ("Outlook", day["outlook"]),
            ("High / Low", f"{day['max']} C / {day['min']} C"),
            ("Rain chance (max) / total",
             f"{day['rain_chance']} % / {day['rain_total_mm']} mm"),
            ("UV index (max)", day["uv_max"]),
            ("Max wind", f"{day['max_wind']} km/h"),
            ("Sunrise / Sunset", f"{day['sunrise']} / {day['sunset']}")], None),
        ("Next 12 hours",
         [(h["time"], h["sky"], f"{h['temp']} C", f"{h['rain_chance']} %",
           f"{h['rain_mm']} mm", f"{h['wind']} km/h", f"{h['visibility_km']} km")
          for h in weather["next_hours"]], hour_heads),
        ("Travel guidance",
         [(label, advice[key]) for key, label in ADVICE_FIELDS], None),
        ("Precautions", list(enumerate(advice["precautions"], 1)), None),
    ]
    stamp = now()
    subject = f"Weather Briefing | {weather['place']} | {stamp:%d %b %Y, %H:%M}"
    place = f"{weather['place']} ({weather['coordinates']})"
    zone = "IST" if UTC_OFFSET_HOURS == 5.5 else f"UTC{stamp:%z}"
    times = (f"Observed {weather['observed_at']} | "
             f"Generated {stamp:%Y-%m-%d %H:%M:%S} {zone}")
    footer = [f"Data source: Open-Meteo. Guidance generated by: {source}.",
              "This is an automated message."]
    page = (
        '<!doctype html><html><head>'
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>Weather Briefing</title></head>'
        '<body style="margin:0;padding:12px;'
        'background:#f3f5f7;font-family:Arial,sans-serif;color:#333;">'
        '<div style="max-width:640px;margin:auto;background:#fff;">'
        '<div style="padding:18px 20px;border-bottom:1px solid #e3e6ea;">'
        '<div style="font-size:19px;font-weight:bold;color:#1f2933;">'
        'Weather Briefing</div>'
        f'<div style="font-size:12px;color:#6b7280;margin-top:4px;">'
        f'{html.escape(place)}<br>{html.escape(times)}</div></div>'
        '<div style="padding:2px 20px 20px;">'
        + "".join(table(*s) for s in sections)
        + '<p style="font-size:11px;color:#6b7280;margin:18px 0 0;">'
        + "<br>".join(html.escape(f) for f in footer)
        + '</p></div></div></body></html>')
    text = ["Weather Briefing", place, times]
    for title, rows, headers in sections:
        text += ["", title.upper()]
        if headers:
            text.append(" | ".join(headers))
        text += [" | ".join(str(v) for v in row) for row in rows]
    text += [""] + footer
    return subject, "\n".join(text), page


def prepare():
    log("Fetching weather from Open-Meteo...")
    weather = fetch_weather()
    log("Generating guidance...")
    advice, source = get_advice(weather)
    log(f"Report ready (guidance: {source}).")
    return build_report(weather, advice, source)


def save_preview(report, open_browser=True):
    """Save the same HTML body used by the email and optionally open it."""
    _, _, page = report
    PREVIEW_FILE.write_text(page, encoding="utf-8")
    path = PREVIEW_FILE.resolve()
    log(f"HTML report saved: {path}")
    if open_browser:
        try:
            opened = webbrowser.open(path.as_uri())
            if opened:
                print("Your Weather Briefing is opening in the browser.")
            else:
                print("Could not open a browser automatically. Open this file:")
                print(path)
        except Exception as err:
            print(f"Browser could not be opened: {err}")
            print(f"Open the report manually: {path}")
    return path


def preview_report():
    report = prepare()
    path = save_preview(report, open_browser=True)
    print(f"\nReport ready: {path}")
    return report


# ---------------------------------------------------------------- Gmail
def recipients():
    return [r.strip() for r in RECEIVER_EMAIL.split(",") if r.strip()]


def smtp_login():
    """Connect to Gmail using STARTTLS (587), then SSL (465) as fallback."""
    if not SENDER_EMAIL or not GMAIL_APP_PASSWORD:
        raise smtplib.SMTPException(
            "Gmail address or Gmail App Password is missing."
        )

    password = GMAIL_APP_PASSWORD.replace(" ", "")
    context = ssl.create_default_context()
    errors = []

    # First try the commonly supported STARTTLS connection on port 587.
    server = None
    try:
        server = smtplib.SMTP("smtp.gmail.com", 587, timeout=30)
        server.ehlo()
        server.starttls(context=context)
        server.ehlo()
        server.login(SENDER_EMAIL, password)
        log("Gmail SMTP connected successfully using STARTTLS (port 587).")
        return server
    except smtplib.SMTPAuthenticationError:
        if server is not None:
            try:
                server.close()
            except OSError:
                pass
        raise
    except (smtplib.SMTPException, OSError, ssl.SSLError) as err:
        errors.append(f"port 587 STARTTLS: {err}")
        if server is not None:
            try:
                server.close()
            except OSError:
                pass

    # If the network blocks or closes port 587, try implicit SSL on port 465.
    server = None
    try:
        server = smtplib.SMTP_SSL(
            "smtp.gmail.com", 465, timeout=30, context=context
        )
        server.ehlo()
        server.login(SENDER_EMAIL, password)
        log("Gmail SMTP connected successfully using SSL (port 465).")
        return server
    except smtplib.SMTPAuthenticationError:
        if server is not None:
            try:
                server.close()
            except OSError:
                pass
        raise
    except (smtplib.SMTPException, OSError, ssl.SSLError) as err:
        errors.append(f"port 465 SSL: {err}")
        if server is not None:
            try:
                server.close()
            except OSError:
                pass
        details = " | ".join(errors)
        raise smtplib.SMTPException(
            "Could not connect to Gmail SMTP using either supported secure "
            f"connection. {details}. Check your internet connection, VPN, "
            "firewall, and whether ports 587/465 are blocked."
        ) from None


def send_mail(report, server=None):
    subject, text, page = report
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"Weather Agent <{SENDER_EMAIL}>"
    people = recipients()
    if len(people) == 1:
        msg["To"] = people[0]
    else:  # keep the receivers' addresses hidden from each other
        msg["To"], msg["Bcc"] = SENDER_EMAIL, ", ".join(people)
    msg.set_content(text)
    msg.add_alternative(page, subtype="html")
    for attempt in range(1, 4):
        try:
            server = server or smtp_login()
            server.send_message(msg)
            log(f"Mail sent to {len(people)} receiver(s).")
            try:
                server.quit()
            except (smtplib.SMTPException, OSError):
                pass
            return True
        except smtplib.SMTPAuthenticationError:
            log("Gmail rejected the login. Use a 16-character App Password.")
            return False
        except (smtplib.SMTPException, OSError) as err:
            log(f"Send attempt {attempt} failed: {err}")
            server = None
            time.sleep(3 * attempt)
    return False


# ---------------------------------------------------------------- Scheduler
def next_run(hhmm, after):
    hour, minute = map(int, hhmm.split(":"))
    target = after.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return target if target > after else target + timedelta(days=1)


def wait_until(target, show=False):
    """Re-reads the wall clock in shrinking steps, so there is no drift."""
    while True:
        left = (target - now()).total_seconds()
        if left <= 0:
            break
        if show:
            h, rest = divmod(int(left), 3600)
            print(f"\r  Time remaining {h:02d}:{rest // 60:02d}:{rest % 60:02d} ",
                  end="", flush=True)
        time.sleep(min(1, left / 2) if left > 0.02 else left)
    if show:
        print()


def run_at(target):
    """Prepare early, then send exactly at target. True if the mail was sent."""
    wait_until(target - timedelta(seconds=PREPARE_SECONDS_BEFORE), show=True)
    if (now() - target).total_seconds() > LATE_LIMIT_SECONDS:
        log("Missed the slot (computer asleep?). Skipping.")
        return False
    report = None
    while report is None:
        try:
            report = prepare()
        except (RuntimeError, KeyError, IndexError, TypeError) as err:
            log(f"Preparation failed: {err}")
            if (now() - target).total_seconds() > LATE_LIMIT_SECONDS:
                return False
            time.sleep(20)
    wait_until(target - timedelta(seconds=8), show=True)
    server = None
    try:
        server = smtp_login()  # log in early so sending at T is immediate
    except (smtplib.SMTPException, OSError) as err:
        log(f"Early login failed, will retry: {err}")
    wait_until(target)
    if (now() - target).total_seconds() > LATE_LIMIT_SECONDS:
        log("Missed the slot (computer asleep?). Skipping.")
        return False
    log(f"Trigger fired {(now() - target).total_seconds():+.3f}s from schedule.")
    return send_mail(report, server)


def schedule(times, repeat):
    pending = list(times)
    print("\nScheduler running. Keep this window open. Press Ctrl+C to stop.")
    try:
        while pending:
            upcoming = {t: next_run(t, now()) for t in pending}
            slot = min(upcoming, key=upcoming.get)
            log(f"Next run: {upcoming[slot]:%a %d %b %H:%M:%S}")
            run_at(upcoming[slot])
            wait_until(upcoming[slot] + timedelta(seconds=1))
            if not repeat:
                pending.remove(slot)
    except KeyboardInterrupt:
        print("\nScheduler stopped.")


# ---------------------------------------------------------------- Console UI
def ask(prompt, secret=False):
    return (getpass.getpass if secret else input)(prompt).strip()


def ensure_mail_settings():
    global SENDER_EMAIL, RECEIVER_EMAIL, GMAIL_APP_PASSWORD
    SENDER_EMAIL = SENDER_EMAIL or ask("Your Gmail address: ")
    GMAIL_APP_PASSWORD = GMAIL_APP_PASSWORD or ask(
        "Gmail App Password (hidden): ", secret=True)
    RECEIVER_EMAIL = RECEIVER_EMAIL or ask("Receiver email(s): ")
    pattern = r"[^@\s,]+@[^@\s,]+\.[^@\s,]+"
    if not (re.fullmatch(pattern, SENDER_EMAIL) and recipients()
            and all(re.fullmatch(pattern, r) for r in recipients())):
        print("Invalid email address. Please enter it again.")
        SENDER_EMAIL = RECEIVER_EMAIL = ""
        return False
    return bool(GMAIL_APP_PASSWORD)


def check_connections():
    global GMAIL_APP_PASSWORD
    try:
        w = fetch_weather()
        print(f"  Open-Meteo : OK ({w['current']['temp']} C, {w['current']['sky']})")
    except (RuntimeError, KeyError) as err:
        print(f"  Open-Meteo : FAILED - {err}")
    if GROQ_API_KEY:
        try:
            available = list_groq_models()
            sample = fetch_weather()
            for model in PREFERRED_MODELS:
                if model not in available:
                    print(f"  {model:<22}: not available to your key")
                    continue
                try:
                    ask_model(model, sample)
                    print(f"  {model:<22}: working")
                except (RuntimeError, ValueError, KeyError, TypeError,
                        AttributeError) as err:
                    print(f"  {model:<22}: FAILED - {err}")
            print("  All models on your account:", ", ".join(available))
        except (RuntimeError, KeyError) as err:
            print(f"  Groq       : FAILED - {err}")
    else:
        print("  Groq       : no API key entered")
    if ensure_mail_settings():
        try:
            smtp_login().quit()
            print("  Gmail SMTP : OK")
        except (smtplib.SMTPException, OSError) as err:
            GMAIL_APP_PASSWORD = ""
            print(f"  Gmail SMTP : FAILED - {err}")


def schedule_menu():
    if not ensure_mail_settings():
        return
    raw = ask("Send time(s), 24-hour HH:MM, comma separated (e.g. 06:30,17:00): ")
    times = [t.strip() for t in raw.split(",") if t.strip()]
    if not times or not all(
            re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", t) for t in times):
        print("Invalid time format.")
        return
    repeat = ask("Repeat every day? (y/n): ").lower().startswith("y")
    try:
        smtp_login().quit()  # catch a wrong password now, not at send time
    except (smtplib.SMTPException, OSError) as err:
        global GMAIL_APP_PASSWORD
        GMAIL_APP_PASSWORD = ""
        print(f"Gmail login failed, nothing scheduled: {err}")
        return
    schedule(times, repeat)


def main():
    global GROQ_API_KEY
    print("\n=== WEATHER AGENT ===")
    print(f"Location : {PLACE_NAME} ({LATITUDE}, {LONGITUDE})")
    print(f"Clock    : {now():%d %b %Y %H:%M:%S} (UTC{now():%z})")
    if not GROQ_API_KEY:
        GROQ_API_KEY = ask("Groq API key (hidden, Enter to use built-in guidance): ", secret=True)

    # On launch, immediately create the HTML report and open it in the browser.
    # This is a local preview; sending the report by email is still menu option 3.
    print("\nGenerating your Weather Briefing preview...")
    try:
        preview_report()
    except (RuntimeError, KeyError, IndexError, TypeError, OSError) as err:
        log(f"Automatic preview could not be generated: {err}")
        print("You can retry from menu option 2 after checking your internet connection.")

    while True:
        print("\n  1. Check all connections and models"
              "\n  2. Generate / reopen HTML report (no mail)"
              "\n  3. Send the matching HTML report by email"
              "\n  4. Schedule email delivery"
              "\n  0. Exit")
        choice = ask("Choose: ")
        try:
            if choice == "1":
                check_connections()
            elif choice == "2":
                report = preview_report()
                print("\nPlain-text version of the report:\n")
                print(report[1])
            elif choice == "3":
                if ensure_mail_settings():
                    send_mail(prepare())
            elif choice == "4":
                schedule_menu()
            elif choice == "0":
                break
            else:
                print("Please enter 0 to 4.")
        except (RuntimeError, KeyError, IndexError, TypeError, OSError) as err:
            log(f"Operation failed: {err}")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nBye.")
        sys.exit(0)
