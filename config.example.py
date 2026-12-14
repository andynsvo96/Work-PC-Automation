"""Example machine-local configuration.

Copy this file to ``config.py``. All supported settings are inherited from the
tracked ``config_defaults.py`` module, so application updates can introduce a
new safe default without requiring every machine's ignored config file to be
rewritten immediately.
"""

from config_defaults import *  # noqa: F403,F401


# Add machine-specific overrides below. Common examples:
# AUTOMATION_REMOTE_ACCESS_MODE = "tailscale"
# AUTOMATION_APP_PIN_REQUIRED = True
# AUTOMATION_USE_LEGACY_PROFILES = True
# AUTOMATION_AUTO_UPDATE_ENABLED = False  # opt out of background updates for clean checkouts unless Automatic Updates is on in Settings
# AUTOMATION_OPENRGB_STARTUP_PROFILE = r"%APPDATA%\OpenRGB\Stealth.orp"
# SLACK_CHANNEL_URL = "https://app.slack.com/client/<workspace>/<channel>"
# CRM_REPORT_URL = "https://crm.example/report/..."
# CRM_SHIPPING_BYPASS_FREE_URL = "https://crm.example/report/..."
# CRM_SHIPPING_BYPASS_ALL_URL = "https://crm.example/report/..."
# CRM_PUSH_BACK_FREE_URL = "https://crm.example/report/..."
# CRM_PUSH_BACK_ALL_URL = "https://crm.example/report/..."
# Use authenticated browser sessions; omit session/CSRF tokens from report URLs.
# CRM_PROFILE_DIR = "chrome_profile_crm"

# Secrets do not belong in this file. Store them with manage_credentials.py
# (or manage_windows_credentials.py on Windows).
