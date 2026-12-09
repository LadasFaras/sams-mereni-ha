"""Konstanty integrace SAMS měření."""
from datetime import timedelta

DOMAIN = "sams_mereni"
BASE_URL = "https://sams.enerooo.cloud"

CONF_SPACE_ID = "space_id"
CONF_SPACE_NAME = "space_name"

SCAN_INTERVAL = timedelta(minutes=30)
