"""Service infrastructure settings, from environment variables only.
User settings (language, city, stop, schedule, units, time zone) live in settings.py."""
import os
from pathlib import Path

DATA_DIR = Path(os.getenv("DATA_DIR", "./data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

API_TOKEN = os.getenv("API_TOKEN", "")                 # token of the device and for changing settings (X-Token)
DEV = os.getenv("DEV", "") == "1"
DEFAULT_DEVICE = os.getenv("DEFAULT_DEVICE", "e1002")
PUBLIC_URL = os.getenv("PUBLIC_URL", "http://localhost:8000")     # for Open Graph tags; set your https address in production
BATTERY_MAH = float(os.getenv("BATTERY_MAH", "2000"))  # capacity, to estimate the average current

# Transit schedule source (GTFS + GTFS-Realtime). Sofia by default; set your own for another city.
GTFS_STATIC_URL = os.getenv("GTFS_STATIC_URL", "https://gtfs.sofiatraffic.bg/api/v1/static")
GTFS_TRIP_UPDATES_URL = os.getenv("GTFS_TRIP_UPDATES_URL", "https://gtfs.sofiatraffic.bg/api/v1/trip-updates")

SAMPLE_INTERVAL_S = int(os.getenv("SAMPLE_INTERVAL_S", "900"))     # hint for the firmware: sample every 15 min
UPLOAD_EVERY_S = int(os.getenv("UPLOAD_EVERY_S", "3600"))          # upload a batch once an hour
BUTTONS = {"left": "prev", "right": "next", "green": "refresh"}    # physical order, left to right
PAGES = ["main", "bus", "forecast", "sensors", "trends", "calendar", "night"]         # tab order
