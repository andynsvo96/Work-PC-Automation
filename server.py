"""
Paycom Automation HTTP Server
"""

import ast
import base64
import gzip
import importlib
import inspect
import json
import logging
import math
import os
import re
import secrets
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qsl, urlencode, urlparse, urlsplit, urlunsplit

from flask import Flask, Response, g, jsonify, redirect, request, session, url_for
import pystray
from PIL import Image, ImageDraw

from automation_audit import AUDIT_LOG_FILE, log_automation_event, log_automation_result
from automation_runtime import (
    HELD_CRM_ORDER_IDS_ENV,
    build_chrome_driver,
    is_chrome_profile_in_use,
    resolve_automation_profile_path,
    resolve_existing_automation_profile_path,
    safe_driver_quit,
    safe_get_with_partial_load,
)
from app_security import load_app_security
from clipboard_runtime import (
    ClipboardPeerClient,
    ClipboardRuntime,
    PeerRequestAuthenticator,
    UnsupportedClipboardAdapter,
    create_platform_clipboard_adapter,
)
from credential_store import CREDENTIAL_TARGETS
from crm_list_url import (
    CRM_LINK_SETTING_KEYS,
    CRM_RUSH_REPORT_KEYS,
    normalize_custom_crm_list_url,
    normalize_custom_crm_order_ids,
    normalize_custom_crm_target,
    normalize_rush_contracted_steps,
)
import config as config_module
from m6_posting import M6PostingError, get_m6_posting_enabled, set_m6_posting_enabled
from node_preferences import load_node_preferences, update_node_preferences
from platform_runtime import get_platform_snapshot, normalize_os_name, resolve_worker_count
from queue_order_work import parallel_order_request, SCANNER_WORKFLOWS
from profile_setup_autofill import (
    ChromeProfileInUseError,
    open_and_prefill_setup_profile,
    open_native_setup_profile,
)
from runtime_paths import STATE_DIR, log_file as runtime_log_file
from runtime_paths import resolve_runtime_file, result_file, state_file
from runtime_maintenance import run_startup_maintenance
from routes.connectivity_routes import register_connectivity_routes
from routes.salesforce_template_routes import register_salesforce_template_routes
from routes.system_routes import register_system_routes
from routes.work_routes import register_work_routes
from routes.reorder_routes import register_reorder_routes
from safe_sync import publish_repository_update
from salesforce_templates import default_template_store
import stock_issue_data
from shipping_bypasser_mappings import (
    SHIPPING_BRAND_RULES,
    load_mapping_document,
    mapping_counts,
    save_mapping_products,
)
from workers.salesforce_verification import (
    cancel_request as cancel_salesforce_verification_request,
    list_pending_requests as list_pending_salesforce_verification_requests,
    submit_code as submit_salesforce_verification_code,
)
from workers.salesforce_activity_confirmation import (
    FAILURE_MARKER as SALESFORCE_EMAIL_FAILURE_MARKER,
    REFRESH_MARKER as SALESFORCE_EMAIL_REFRESH_MARKER,
    refresh_warning as salesforce_email_refresh_warning,
)
from slack_message_rotation import select_slack_day_message
from slack_post_history import get_todays_slack_posts
from version_state import get_git_version_state, refresh_origin_main

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(SCRIPT_DIR, "config.py")
RESULT_FILE = result_file("last_result.json")
AUTOMATION_STATUS_FILE = state_file("automation_status.json")
AUTOMATION_QUEUE_STATE_FILE = state_file("automation_queue.json")
UI_TEMPLATE_FILE = os.path.join(SCRIPT_DIR, "ui_panel.html")
WORKERS_DIR = os.path.join(SCRIPT_DIR, "workers")

log_file = runtime_log_file("server.log")
logger = logging.getLogger(__name__)


def configure_server_logging():
    """Configure bounded file logging only in the real server process.

    Importing ``server`` is intentionally side-effect free for tests and helper
    commands. On Windows, a second process cannot rotate a log file held by the
    running dashboard, so configuration occurs after the previous server has
    been stopped during startup.
    """
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            RotatingFileHandler(
                log_file,
                maxBytes=10 * 1024 * 1024,
                backupCount=5,
                encoding="utf-8",
            ),
            logging.StreamHandler(),
        ],
        force=True,
    )

CLOCK_SCRIPT = os.path.join(WORKERS_DIR, "paycom_clock.py")
SLACK_SCRIPT = os.path.join(WORKERS_DIR, "slack_team.py")
PAYCOM_HOURS_SCRIPT = os.path.join(WORKERS_DIR, "paycom_hours.py")
CRM_SCRIPT = os.path.join(WORKERS_DIR, "crm_unlock_orders.py")
CRM_ADDRESS_VALIDATOR_SCRIPT = os.path.join(WORKERS_DIR, "crm_validate_address.py")
CRM_PRODUCT_SEPARATOR_SCRIPT = os.path.join(WORKERS_DIR, "crm_product_separator.py")
CRM_ORDER_GOODS_SCRIPT = os.path.join(WORKERS_DIR, "crm_order_goods.py")
CRM_SHIPPING_BYPASSER_SCRIPT = os.path.join(WORKERS_DIR, "crm_shipping_bypasser.py")
CRM_REORDER_SCRIPT = os.path.join(WORKERS_DIR, "crm_reorder.py")
CRM_PUSH_BACK_SCRIPT = os.path.join(WORKERS_DIR, "crm_push_back.py")
CRM_AUTO_SPLITTER_SCRIPT = os.path.join(WORKERS_DIR, "crm_auto_splitter.py")
CRM_MASS_EMAILER_SCRIPT = os.path.join(WORKERS_DIR, "crm_copyright_cancel.py")
CRM_QUEUE_ORDER_SCRIPT = os.path.join(WORKERS_DIR, "crm_queue_order.py")
CRM_STOCK_ISSUE_EXTENSION_SCRIPT = os.path.join(WORKERS_DIR, "crm_stock_issue_extension.py")
CRM_STOCK_ISSUE_COLOR_SCRIPT = os.path.join(WORKERS_DIR, "crm_stock_issue_color.py")
CRM_STOCK_ISSUE_SIZE_SCRIPT = os.path.join(WORKERS_DIR, "crm_stock_issue_size.py")
CRM_STOCK_SWAP_SCRIPT = os.path.join(WORKERS_DIR, "crm_stock_swap.py")
CRM_STOCK_ISSUE_REACHOUT_SCRIPT = os.path.join(WORKERS_DIR, "crm_stock_issue_reachout.py")
CRM_STOCK_ISSUE_ITEM_SCRIPT = os.path.join(WORKERS_DIR, "crm_stock_issue_item.py")
CRM_SLEEVE_PRINTS_SCRIPT = os.path.join(WORKERS_DIR, "crm_sleeve_prints.py")
SLACK_SCRIPT_TIMEOUT_SECONDS = 150
BROWSER_WORKER_FILENAMES = frozenset(
    {
        os.path.basename(CLOCK_SCRIPT),
        os.path.basename(SLACK_SCRIPT),
        os.path.basename(PAYCOM_HOURS_SCRIPT),
        os.path.basename(CRM_SCRIPT),
        os.path.basename(CRM_ADDRESS_VALIDATOR_SCRIPT),
        os.path.basename(CRM_PRODUCT_SEPARATOR_SCRIPT),
        os.path.basename(CRM_ORDER_GOODS_SCRIPT),
        os.path.basename(CRM_SHIPPING_BYPASSER_SCRIPT),
        os.path.basename(CRM_REORDER_SCRIPT),
        os.path.basename(CRM_PUSH_BACK_SCRIPT),
        os.path.basename(CRM_AUTO_SPLITTER_SCRIPT),
        os.path.basename(CRM_MASS_EMAILER_SCRIPT),
        os.path.basename(CRM_QUEUE_ORDER_SCRIPT),
        os.path.basename(CRM_STOCK_ISSUE_EXTENSION_SCRIPT),
        os.path.basename(CRM_STOCK_ISSUE_COLOR_SCRIPT),
        os.path.basename(CRM_STOCK_ISSUE_SIZE_SCRIPT),
        os.path.basename(CRM_STOCK_SWAP_SCRIPT),
        os.path.basename(CRM_STOCK_ISSUE_REACHOUT_SCRIPT),
        os.path.basename(CRM_STOCK_ISSUE_ITEM_SCRIPT),
        os.path.basename(CRM_SLEEVE_PRINTS_SCRIPT),
    }
)
CRM_VISIBLE_FLAG_WORKER_FILENAMES = BROWSER_WORKER_FILENAMES - {
    os.path.basename(CLOCK_SCRIPT),
    os.path.basename(SLACK_SCRIPT),
    os.path.basename(PAYCOM_HOURS_SCRIPT),
}

WORK_CLOCK_CAPPED = True
WORK_CLOCK_CAP_HOURS = 40.0
WORK_CLOCK_BREAK_MINUTES = 30
WORK_CLOCK_BREAK_APPLIES_AFTER_HOURS = 4.0
WORK_CLOCK_DEFAULT_DAILY_HOURS = 8.0
WORK_CLOCK_AUTO_OUT_MAX_HOURS = 24.0
WORK_CLOCK_STATE_FILE = "work_hours.json"
WORK_CLOCK_RESET_ON_FRIDAY_CLOCK_OUT = True
WORK_CLOCK_SYNC_FROM_PAYCOM = True
WORK_CLOCK_SYNC_BEFORE_CLOCK_IN = True
WORK_CLOCK_SYNC_AFTER_CLOCK_OUT = True
WORK_STATE_FILE = resolve_runtime_file(WORK_CLOCK_STATE_FILE, STATE_DIR)
CRM_MAX_RETRIES = 2
CRM_RETRY_DELAY_SECONDS = 3
CRM_ACTION_TIMEOUT = 15
CRM_UNLOCKER_FREE_URL = str(getattr(config_module, "CRM_UNLOCKER_FREE_URL", "") or "").strip()
CRM_UNLOCKER_ALL_URL = str(getattr(config_module, "CRM_UNLOCKER_ALL_URL", "") or "").strip()
CRM_UNLOCKER_HIGH_VALUE_URL = str(getattr(config_module, "CRM_UNLOCKER_HIGH_VALUE_URL", "") or "").strip()
CRM_SHIPPING_ALL_URL = str(getattr(config_module, "CRM_SHIPPING_ALL_URL", "") or "").strip()
CRM_SHIPPING_HIGH_VALUE_URL = str(getattr(config_module, "CRM_SHIPPING_HIGH_VALUE_URL", "") or "").strip()
CRM_SHIPPING_813_URL = str(getattr(config_module, "CRM_SHIPPING_813_URL", "") or "").strip()
CRM_813_VALIDATOR_URL = str(getattr(config_module, "CRM_813_VALIDATOR_URL", CRM_SHIPPING_813_URL) or "").strip()
CRM_813_ORDER_GOODS_URL = str(getattr(config_module, "CRM_813_ORDER_GOODS_URL", "") or "").strip()
CRM_813_BYPASS_URL = str(getattr(config_module, "CRM_813_BYPASS_URL", "") or "").strip()
CRM_ORDER_GOODS_HIGH_VALUE_URL = str(getattr(config_module, "CRM_ORDER_GOODS_HIGH_VALUE_URL", "") or "").strip()
CRM_ORDER_GOODS_FREE_URL = str(getattr(config_module, "CRM_ORDER_GOODS_FREE_URL", "") or "").strip()
CRM_ORDER_GOODS_ALL_URL = str(getattr(config_module, "CRM_ORDER_GOODS_ALL_URL", "") or "").strip()
CRM_SHIPPING_BYPASS_HIGH_VALUE_URL = str(getattr(config_module, "CRM_SHIPPING_BYPASS_HIGH_VALUE_URL", "") or "").strip()
CRM_SHIPPING_BYPASS_FREE_URL = str(getattr(config_module, "CRM_SHIPPING_BYPASS_FREE_URL", "") or "").strip()
CRM_SHIPPING_BYPASS_ALL_URL = str(getattr(config_module, "CRM_SHIPPING_BYPASS_ALL_URL", "") or "").strip()
CRM_PUSH_BACK_FREE_URL = str(getattr(config_module, "CRM_PUSH_BACK_FREE_URL", "") or "").strip()
CRM_PUSH_BACK_ALL_URL = str(getattr(config_module, "CRM_PUSH_BACK_ALL_URL", "") or "").strip()
CRM_PUSH_BACK_HIGH_VALUE_URL = str(getattr(config_module, "CRM_PUSH_BACK_HIGH_VALUE_URL", "") or "").strip()
PRODUCT_SEPARATOR_LIST_URL_HIGH_VALUE = str(getattr(config_module, "PRODUCT_SEPARATOR_LIST_URL_HIGH_VALUE", "") or "").strip()
CRM_PUSH_BACK_RUSH_URL = str(getattr(config_module, "CRM_PUSH_BACK_RUSH_URL", "") or "").strip()
CRM_PUSH_BACK_813_URL = str(getattr(config_module, "CRM_PUSH_BACK_813_URL", "") or "").strip()
CRM_ADDRESS_CONTINUOUS_BATCH_TIMEOUT_SECONDS = 12 * 60 * 60
CRM_AUTO_SPLITTER_PREFLIGHT_REUSE_SECONDS = 10 * 60
CRM_AUTO_SPLITTER_LIST_URL_RUSH = str(getattr(config_module, "CRM_AUTO_SPLITTER_LIST_URL_RUSH", "") or "").strip()
CRM_AUTO_SPLITTER_LIST_URL_FREE = str(getattr(config_module, "CRM_AUTO_SPLITTER_LIST_URL_FREE", "") or "").strip()
CRM_AUTO_SPLITTER_LIST_URL_ALL = str(getattr(config_module, "CRM_AUTO_SPLITTER_LIST_URL_ALL", "") or "").strip()
CRM_AUTO_SPLITTER_LIST_URL_HIGH_VALUE = str(
    getattr(config_module, "CRM_AUTO_SPLITTER_LIST_URL_HIGH_VALUE", "") or ""
).strip()
CRM_SHIPPING_BYPASSER_BASE_TIMEOUT_SECONDS = int(
    getattr(config_module, "CRM_SHIPPING_BYPASSER_BASE_TIMEOUT_SECONDS", 30 * 60)
    or (30 * 60)
)
CRM_SHIPPING_BYPASSER_EXTRA_ORDER_TIMEOUT_SECONDS = int(
    getattr(config_module, "CRM_SHIPPING_BYPASSER_EXTRA_ORDER_TIMEOUT_SECONDS", 15 * 60)
    or (15 * 60)
)
CRM_STATE_FILE = state_file("crm_state.json")
CRM_ADDRESS_STATE_FILE = state_file("crm_address_validator_state.json")
CRM_PROCESSING_STATE_FILE = state_file("crm_processing_state.json")
CRM_MASS_EMAILER_STATE_FILE = state_file("crm_mass_emailer_state.json")
SALESFORCE_WORKER_SETUP_STATE_FILE = state_file("salesforce_worker_setup_state.json")
CRM_SHARED_MAX_PARALLEL_WORKERS = 8
CRM_ORDER_GOODS_MAX_PARALLEL_WORKERS = CRM_SHARED_MAX_PARALLEL_WORKERS
CRM_ADDRESS_REPORT_MAX_ITEMS = 500
CRM_MASS_EMAILER_TIMEOUT_SECONDS = 2 * 60 * 60
REMOTE_ACCESS_MODE = str(getattr(config_module, "AUTOMATION_REMOTE_ACCESS_MODE", "local") or "local").strip().lower()
if REMOTE_ACCESS_MODE not in {"local", "tailscale"}:
    REMOTE_ACCESS_MODE = "local"
APP_PIN_REQUIRED = bool(getattr(config_module, "AUTOMATION_APP_PIN_REQUIRED", REMOTE_ACCESS_MODE == "tailscale"))
try:
    # A permanent Flask session is a signed, HttpOnly browser cookie. It acts
    # as a trusted-device record without collecting a hardware fingerprint.
    APP_TRUSTED_DEVICE_DAYS = int(getattr(config_module, "AUTOMATION_APP_TRUSTED_DEVICE_DAYS", 365) or 365)
except (TypeError, ValueError):
    APP_TRUSTED_DEVICE_DAYS = 365
APP_TRUSTED_DEVICE_DAYS = max(1, min(APP_TRUSTED_DEVICE_DAYS, 3650))
HOME_AUTOMATION_TRIGGERS_ENABLED = bool(
    getattr(config_module, "AUTOMATION_HOME_ASSISTANT_ENABLED", True)
)
LAN_REST_ACCESS_ENABLED = bool(getattr(config_module, "AUTOMATION_LAN_REST_ENABLED", False))
SERVER_BIND_HOST = (
    "0.0.0.0"
    if REMOTE_ACCESS_MODE != "tailscale" or LAN_REST_ACCESS_ENABLED
    else "127.0.0.1"
)
SERVER_PORT = 5123
CHROME_EXTENSION_BRIDGE_PROTOCOL = "automation.chrome-extension.bridge/v2"
CLIPBOARD_PEER_URL = str(getattr(config_module, "AUTOMATION_CLIPBOARD_PEER_URL", "") or "").strip()
SERVER_STARTED_AT = datetime.now()
SERVER_START_GIT_STATE = get_git_version_state(SCRIPT_DIR)
SERVER_APP_COMMIT = str(SERVER_START_GIT_STATE.get("commit") or "")
app = Flask(__name__)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=REMOTE_ACCESS_MODE == "tailscale",
    # A new browser/device, cleared site data, logout, or expiry requires the PIN.
    PERMANENT_SESSION_LIFETIME=timedelta(days=APP_TRUSTED_DEVICE_DAYS),
)
app_security_config = None
app_security_initialization_error = None
app_login_attempts = {}
app_login_lock = threading.RLock()
clock_lock = threading.Lock()
state_lock = threading.Lock()
config_lock = threading.Lock()
crm_lock = threading.Lock()
crm_state_lock = threading.Lock()
crm_address_state_lock = threading.Lock()
crm_processing_state_lock = threading.Lock()
crm_runtime_lock = threading.Lock()
crm_address_runtime_lock = threading.Lock()
crm_product_separator_runtime_lock = threading.Lock()
crm_order_goods_runtime_lock = threading.Lock()
crm_shipping_bypasser_runtime_lock = threading.Lock()
crm_push_back_runtime_lock = threading.Lock()
crm_auto_splitter_runtime_lock = threading.Lock()
crm_processing_runtime_lock = threading.Lock()
crm_extension_order_runtime_lock = threading.Lock()
crm_extension_order_runtime = {
    "queued": False,
    "running": False,
    "startedAt": None,
    "completedAt": None,
    "orderId": None,
    "runKind": None,
    "currentStep": None,
    "lastMessage": "No CRM extension order runs yet.",
    "lastSuccess": None,
    "steps": [],
}
crm_mass_emailer_state_lock = threading.Lock()
crm_mass_emailer_runtime_lock = threading.Lock()
salesforce_worker_setup_state_lock = threading.Lock()
automation_process_lock = threading.RLock()
auto_clock_timer = None
tray_icon_ref = None
tray_auto_out_text = "Scheduled auto clock-out: not scheduled"
tray_week_hours_text = "Current week hours: 0.00"
tray_auto_out_active = False
power_timer_lock = threading.Lock()
power_countdown_timer = None
power_countdown_state = {
    "action": None,
    "scheduled_at": None,
    "execute_at": None,
    "duration_seconds": 0,
}
SLACK_LUNCH_START_MESSAGE_FALLBACK = "breaking"
SLACK_LUNCH_RETURN_MESSAGE_FALLBACK = "back"
SLACK_LUNCH_BREAK_SECONDS = 3600
lunch_timer_lock = threading.Lock()
lunch_return_timer = None
lunch_break_state = {
    "active": False,
    "started_at": None,
    "return_at": None,
    "start_message": None,
    "return_message": None,
    "day_name": None,
    "force_test_url": False,
}
crm_runtime = {
    "running": False,
    "startedAt": None,
    "completedAt": None,
    "lastAction": None,
    "lastMessage": "No CRM runs yet.",
    "lastSuccess": None,
    "dryRun": False,
    "attempt": 0,
    "attemptsPlanned": 0,
}
crm_address_runtime = {
    "running": False,
    "startedAt": None,
    "completedAt": None,
    "lastAction": None,
    "targetOrderId": None,
    "activeFilter": "free",
    "listUrl": None,
    "batchSize": 1,
    "parallelWorkers": 1,
    "orderCount": 0,
    "refreshPasses": 0,
    "lastMessage": "No Address Validator runs yet.",
    "lastSuccess": None,
    "dryRun": False,
    "attempt": 0,
    "attemptsPlanned": 0,
}
crm_order_goods_runtime = {
    "running": False,
    "startedAt": None,
    "completedAt": None,
    "lastAction": None,
    "targetOrderId": None,
    "batchSize": None,
    "parallelWorkers": 1,
    "listUrl": None,
    "orderCount": 0,
    "currentOrderIndex": 0,
    "totalOrderCount": 0,
    "currentStage": None,
    "refreshPasses": 0,
    "lastMessage": "No Order Goods runs yet.",
    "lastSuccess": None,
    "dryRun": False,
    "payload": None,
}
crm_shipping_bypasser_runtime = {
    "running": False,
    "startedAt": None,
    "completedAt": None,
    "lastAction": None,
    "targetOrderId": None,
    "batchSize": None,
    "parallelWorkers": 1,
    "listUrl": None,
    "orderCount": 0,
    "currentOrderIndex": 0,
    "totalOrderCount": 0,
    "currentStage": None,
    "refreshPasses": 0,
    "lastMessage": "No Shipping Bypasser runs yet.",
    "lastSuccess": None,
    "dryRun": False,
    "payload": None,
}
crm_push_back_runtime = {
    "running": False,
    "startedAt": None,
    "completedAt": None,
    "lastAction": None,
    "targetOrderId": None,
    "batchSize": None,
    "parallelWorkers": 1,
    "listUrl": None,
    "orderCount": 0,
    "currentOrderIndex": 0,
    "totalOrderCount": 0,
    "currentStage": None,
    "refreshPasses": 0,
    "lastMessage": "No Push Back runs yet.",
    "lastSuccess": None,
    "dryRun": False,
    "payload": None,
}
crm_product_separator_runtime = {
    "running": False,
    "startedAt": None,
    "completedAt": None,
    "lastAction": None,
    "targetOrderId": None,
    "listMode": "rush",
    "listUrl": None,
    "orderCount": 0,
    "splitOrderCount": 0,
    "currentOrderIndex": 0,
    "totalOrderCount": 0,
    "parallelWorkers": 1,
    "lastMessage": "No Product Separator runs yet.",
    "lastSuccess": None,
    "dryRun": False,
    "payload": None,
}
crm_auto_splitter_runtime = {
    "running": False,
    "startedAt": None,
    "completedAt": None,
    "lastAction": None,
    "targetOrderId": None,
    "orderUrl": None,
    "listUrl": None,
    "orderCount": 0,
    "currentOrderIndex": 0,
    "totalOrderCount": 0,
    "tabCount": None,
    "divisions": None,
    "minimumTabs": 10,
    "parallelWorkers": 1,
    "lastMessage": "No Auto Splitter runs yet.",
    "lastSuccess": None,
    "dryRun": True,
    "payload": None,
}
crm_mass_emailer_runtime = {
    "running": False,
    "startedAt": None,
    "completedAt": None,
    "lastAction": None,
    "orderCount": 0,
    "failureCount": 0,
    "skippedCount": 0,
    "currentOrderIndex": 0,
    "totalOrderCount": 0,
    "parallelWorkers": 1,
    "currentStage": None,
    "lastMessage": "No Sheets Scanner runs yet.",
    "lastSuccess": None,
    "dryRun": True,
    "payload": None,
}
crm_processing_runtime = {
    "running": False,
    "startedAt": None,
    "completedAt": None,
    "currentStep": None,
    "processingFilter": "rush",
    "selectedSteps": [],
    "completedSteps": [],
    "currentOrderProgress": None,
    "lastMessage": "No automated processing runs yet.",
    "lastSuccess": None,
}
active_automation_processes = {}
force_stopped_process_pids = set()
automation_stop_requested_at = 0.0
automation_stop_block_until = 0.0
automation_queue_lock = threading.RLock()
automation_queue_condition = threading.Condition(automation_queue_lock)
automation_queue_tasks = []
automation_queue_worker_started = False
automation_queue_current_task_id = None
# Enabled only by real startup (or an explicit restore), keeping imports and
# isolated route/worker tests from reading or replacing the machine's queue.
automation_queue_persistence_enabled = False
automation_queue_persistence_error = None
VERSION_CHECK_INTERVAL_SECONDS = max(
    15.0,
    # A 30-second Git check is responsive without continuously spawning Git
    # processes on either computer.  The UI only polls faster while a clean
    # automatic update is already pending.
    float(getattr(config_module, "AUTOMATION_VERSION_CHECK_INTERVAL_SECONDS", 30) or 30),
)
version_monitor_lock = threading.RLock()
version_monitor_stop = threading.Event()
version_monitor_thread = None
app_update_restart_lock = threading.RLock()
app_update_restart_scheduled = False
server_singleton_handle = None
version_monitor_state = {
    "last_checked_at": None,
    "last_error": None,
    "block_reason": None,
    "automatic_wait_reason": None,
    "git": None,
}
DAY_NAMES = ["SUNDAY", "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY"]
AUTOMATION_TEST_CATALOG = [
    {"id": "paycom_in", "label": "Paycom In (Dry Run)", "kind": "paycom", "action": "in", "default": True},
    {"id": "paycom_out", "label": "Paycom Out (Dry Run)", "kind": "paycom", "action": "out", "default": True},
    {"id": "slack_in", "label": "Slack In", "kind": "slack", "action": "in", "default": True},
    {"id": "slack_out", "label": "Slack Out", "kind": "slack", "action": "out", "default": True},
    {
        "id": "slack_lunch",
        "label": "Slack Lunch (Test Channel)",
        "kind": "slack_lunch",
        "action": "lunch",
        "default": False,
    },
]
AUTOMATION_TEST_IDS = [x["id"] for x in AUTOMATION_TEST_CATALOG]
DESKTOP_METRICS_INIT_RETRY_SECONDS = 30
LHM_LISTENER_DEFAULT_PORT = 8085
LHM_LISTENER_REQUEST_TIMEOUT_SECONDS = 0.6
LHM_LISTENER_AUTOSTART_RETRY_SECONDS = 60
LHM_LISTENER_AUTOSTART_WAIT_SECONDS = 2.5
LHM_CONFIG_TEMP_INDEX_RE = re.compile(r"^/amdcpu/0/temperature/(\d+)/values$")
LHM_CONFIG_CPU_TEMP_INDEX = 2
LHM_CONFIG_CPU_PACKAGE_INDEX = 3
desktop_metrics_lock = threading.RLock()
desktop_metrics_runtime = {
    "ready": False,
    "computer": None,
    "hardware": None,
    "psutil": None,
    "error": None,
    "lhm_path": None,
    "last_init_attempt_at": 0.0,
    "last_lhm_launch_attempt_at": 0.0,
    "last_lhm_launch_error": None,
    "lhm_autostart_in_flight": False,
}


def _audit_result(automation_name, success, message):
    log_automation_result(automation_name, success, message, source="server.py")


def _resolve_console_python():
    p = sys.executable.strip().strip('"').strip("'")
    if os.path.basename(p).lower() == "pythonw.exe":
        p = os.path.join(os.path.dirname(p), "python.exe")
    return os.path.normpath(p)


def _resolve_windowless_python():
    p = sys.executable.strip().strip('"').strip("'")
    base = os.path.basename(p).lower()
    if base == "pythonw.exe":
        return os.path.normpath(p)
    if base == "python.exe":
        candidate = os.path.join(os.path.dirname(p), "pythonw.exe")
        if os.path.exists(candidate):
            return os.path.normpath(candidate)
    return os.path.normpath(p)


def _powershell_single_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def _launch_credential_setup_terminal(service):
    """Open an interactive OS terminal for the credential setup command."""
    service_key = str(service or "").strip().lower()
    allowed_services = {"paycom", "crm", "slack", "sanmar", "salesforce"}
    if service_key not in allowed_services or service_key not in CREDENTIAL_TARGETS:
        raise ValueError("Unknown credential setup service.")

    python_exe = _resolve_console_python()
    setup_script = os.path.join(SCRIPT_DIR, "manage_credentials.py")
    platform_name = normalize_os_name()
    if platform_name == "windows":
        command = "& {python} {script} set {service}".format(
            python=_powershell_single_quote(python_exe),
            script=_powershell_single_quote(setup_script),
            service=_powershell_single_quote(service_key),
        )
        subprocess.Popen(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-NoExit", "-Command", command],
            cwd=SCRIPT_DIR,
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
        )
        return "Windows Credential Manager"

    if platform_name == "macos":
        shell_command = "cd {cwd} && {python} {script} set {service}".format(
            cwd=shlex.quote(SCRIPT_DIR),
            python=shlex.quote(python_exe),
            script=shlex.quote(setup_script),
            service=shlex.quote(service_key),
        )
        apple_script_command = shell_command.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.Popen(
            [
                "osascript",
                "-e",
                'tell application "Terminal"',
                "-e",
                "activate",
                "-e",
                f'do script "{apple_script_command}"',
                "-e",
                "end tell",
            ],
            cwd=SCRIPT_DIR,
            start_new_session=True,
        )
        return "macOS Keychain"

    raise RuntimeError("Credential setup terminals are supported on Windows and macOS.")


def _safe_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _normalize_duration_seconds(value):
    if value is None or value == "":
        return None
    return round(max(0.0, _safe_float(value, 0.0)), 1)


def _normalize_stage_timings(items, limit=50):
    rows = items if isinstance(items, list) else []
    cleaned = []
    for item in rows[: max(1, int(limit or 50))]:
        if not isinstance(item, dict):
            continue
        stage = str(item.get("stage") or "").strip()
        if not stage:
            continue
        row = {
            "stage": stage,
            "duration_seconds": _normalize_duration_seconds(item.get("duration_seconds")),
        }
        for key in (
            "refresh_pass",
            "order_count",
            "worker_count",
            "attempt",
            "retryable",
            "success",
        ):
            if key in item:
                row[key] = item.get(key)
        cleaned.append(row)
    return cleaned


def _runtime_duration_seconds(runtime):
    if not isinstance(runtime, dict):
        return None
    started = runtime.get("startedAt")
    if not started:
        return None
    try:
        start_dt = datetime.fromisoformat(str(started))
        end_raw = runtime.get("completedAt")
        end_dt = datetime.fromisoformat(str(end_raw)) if end_raw else datetime.now()
    except Exception:
        return None
    return _normalize_duration_seconds((end_dt - start_dt).total_seconds())


def _is_trueish(value):
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _tail_text_file(path, max_lines=300, max_bytes=512 * 1024):
    try:
        max_lines = max(1, int(max_lines))
    except (TypeError, ValueError):
        max_lines = 300
    max_lines = min(max_lines, 1000)
    if not os.path.exists(path):
        return []
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes), os.SEEK_SET)
            raw = f.read()
    except OSError:
        return []
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    return lines[-max_lines:]


def get_console_log_payload(max_lines=300):
    try:
        max_lines = int(max_lines)
    except (TypeError, ValueError):
        max_lines = 300
    max_lines = min(max(max_lines, 50), 1000)
    lines = _tail_text_file(AUDIT_LOG_FILE, max_lines=max_lines)
    return {
        "success": True,
        "lines": lines,
        "line_count": len(lines),
        "max_lines": max_lines,
        "path": AUDIT_LOG_FILE,
        "updated_at": datetime.now().isoformat(),
    }


def _desktop_metrics_payload_template():
    return {
        "available": False,
        "permissionRequired": False,
        "error": None,
        "cpuTempC": None,
        "gpuTempC": None,
        "cpuPackageTempC": None,
        "gpuHotspotTempC": None,
        "cpuUsagePercent": None,
        "gpuUsagePercent": None,
        "ramUsagePercent": None,
        "lhmPath": None,
        "cpuTempSource": None,
        "cpuPackageTempSource": None,
        "gpuTempSource": None,
        "gpuHotspotTempSource": None,
        "gpuUsageSource": None,
        "sensorNotes": [],
    }


def _desktop_metrics_error_payload(message, permission_required=False):
    payload = _desktop_metrics_payload_template()
    payload["available"] = False
    payload["permissionRequired"] = bool(permission_required)
    payload["error"] = str(message)
    payload["lhmPath"] = desktop_metrics_runtime.get("lhm_path")
    return payload


def _resolve_lhm_install_path():
    candidate_paths = []
    env_path = os.environ.get("LHM_PATH")
    if env_path:
        candidate_paths.append(Path(env_path))

    candidate_paths.extend(
        [
            Path(SCRIPT_DIR) / "LibreHardwareMonitor",
            Path(SCRIPT_DIR),
            Path(r"C:\LibreHardwareMonitor"),
        ]
    )

    for candidate in candidate_paths:
        dll_path = candidate / "LibreHardwareMonitorLib.dll"
        if dll_path.exists():
            return candidate
    return None


def _init_desktop_metrics_locked(force=False):
    if desktop_metrics_runtime["ready"]:
        return True, None

    now_ts = time.time()
    last_attempt = _safe_float(desktop_metrics_runtime.get("last_init_attempt_at"), 0.0)
    if not force and (now_ts - last_attempt) < DESKTOP_METRICS_INIT_RETRY_SECONDS:
        return False, desktop_metrics_runtime.get("error") or "Desktop metrics initialization failed."
    desktop_metrics_runtime["last_init_attempt_at"] = now_ts
    desktop_metrics_runtime["error"] = None

    try:
        import psutil as psutil_module
    except Exception as e:
        msg = f"psutil import failed: {e}"
        desktop_metrics_runtime["error"] = msg
        return False, msg

    try:
        import clr
    except Exception as e:
        msg = f"pythonnet import failed: {e}"
        desktop_metrics_runtime["error"] = msg
        return False, msg

    lhm_path = _resolve_lhm_install_path()
    if lhm_path is None:
        msg = (
            "LibreHardwareMonitorLib.dll not found. Set LHM_PATH to the folder containing the DLL "
            "or place the LibreHardwareMonitor folder under the Automation directory."
        )
        desktop_metrics_runtime["error"] = msg
        desktop_metrics_runtime["lhm_path"] = None
        return False, msg

    try:
        path_str = str(lhm_path)
        if path_str not in sys.path:
            sys.path.append(path_str)
        clr.AddReference(str(lhm_path / "LibreHardwareMonitorLib.dll"))
        from LibreHardwareMonitor import Hardware

        computer = Hardware.Computer()
        computer.IsCpuEnabled = True
        computer.IsGpuEnabled = True
        computer.IsMemoryEnabled = True
        computer.IsMotherboardEnabled = True
        computer.Open()
    except Exception as e:
        msg = f"LibreHardwareMonitor initialization failed: {e}"
        desktop_metrics_runtime["error"] = msg
        desktop_metrics_runtime["lhm_path"] = str(lhm_path)
        return False, msg

    desktop_metrics_runtime["ready"] = True
    desktop_metrics_runtime["computer"] = computer
    desktop_metrics_runtime["hardware"] = Hardware
    desktop_metrics_runtime["psutil"] = psutil_module
    desktop_metrics_runtime["error"] = None
    desktop_metrics_runtime["lhm_path"] = str(lhm_path)
    logger.info("Desktop metrics initialized from %s", lhm_path)
    return True, None


def _iter_desktop_hardware_nodes(nodes):
    for hw in nodes:
        yield hw
        for sub in _iter_desktop_hardware_nodes(hw.SubHardware):
            yield sub


def _update_desktop_hardware(computer):
    for hw in _iter_desktop_hardware_nodes(computer.Hardware):
        hw.Update()


def _iter_desktop_sensors(computer, sensor_type_name=None, hardware_type_contains=None):
    hw_contains = (hardware_type_contains or "").lower()
    for hw in _iter_desktop_hardware_nodes(computer.Hardware):
        hw_type = str(hw.HardwareType)
        if hw_contains and hw_contains not in hw_type.lower():
            continue
        for sensor in hw.Sensors:
            sensor_type = str(sensor.SensorType)
            if sensor_type_name and sensor_type != sensor_type_name:
                continue
            value = None
            if sensor.Value is not None:
                try:
                    value = float(sensor.Value)
                except Exception:
                    value = None
            yield {
                "hardware_type": hw_type,
                "sensor_type": sensor_type,
                "sensor_name": str(sensor.Name),
                "value": value,
            }


def _is_valid_temperature(value):
    try:
        val = float(value)
    except (TypeError, ValueError):
        return False
    return 0.1 <= val <= 150.0


def _sensor_name_has_keyword(row, keywords):
    name = str(row.get("sensor_name") or "").lower()
    return any((k or "").lower() in name for k in (keywords or []))


def _pick_sensor_row(rows, keywords=None, validator=None, choose_highest=False):
    if validator is None:
        validator = lambda v: v is not None
    valid_rows = [r for r in rows if validator(r.get("value"))]
    if not valid_rows:
        return None

    if keywords:
        keyword_rows = [r for r in valid_rows if _sensor_name_has_keyword(r, keywords)]
        if keyword_rows:
            if choose_highest:
                return max(keyword_rows, key=lambda r: float(r.get("value") or 0.0))
            return keyword_rows[0]

    if choose_highest:
        return max(valid_rows, key=lambda r: float(r.get("value") or 0.0))
    return valid_rows[0]


def _extract_first_number(value):
    m = re.search(r"-?\d+(?:\.\d+)?", str(value or ""))
    if not m:
        return None
    try:
        return float(m.group(0))
    except (TypeError, ValueError):
        return None


def _parse_temperature_to_celsius(raw_value):
    text = str(raw_value or "").strip()
    num = _extract_first_number(text)
    if num is None:
        return None
    low = text.lower().replace("°", "")
    if " fahrenheit" in low or low.endswith("f") or " f" in low:
        return (num - 32.0) * (5.0 / 9.0)
    if " celsius" in low or low.endswith("c") or " c" in low:
        return num
    if num > 120.0:
        return (num - 32.0) * (5.0 / 9.0)
    return num


def _format_lhm_listener_source(row):
    path = row.get("path") or []
    cleaned = [str(x).strip() for x in path if str(x).strip()]
    if cleaned:
        return "LHM Listener / " + " / ".join(cleaned)
    name = str(row.get("text") or "").strip()
    if name:
        return f"LHM Listener / {name}"
    return "LHM Listener"


def _iter_lhm_listener_nodes(node, path=None):
    if not isinstance(node, dict):
        return
    base_path = list(path or [])
    text = str(node.get("Text") or "").strip()
    current_path = base_path + ([text] if text else [])
    children = node.get("Children") if isinstance(node.get("Children"), list) else []
    yield {
        "text": text,
        "value": node.get("Value"),
        "min": node.get("Min"),
        "max": node.get("Max"),
        "children": children,
        "path": current_path,
    }
    for child in children:
        for nested in _iter_lhm_listener_nodes(child, current_path):
            yield nested


def _is_lhm_temperature_node(row):
    path_low = " / ".join([str(x).lower() for x in (row.get("path") or [])])
    value_low = str(row.get("value") or "").lower()
    if "temperature" in path_low:
        return True
    if "°c" in value_low or "°f" in value_low:
        return True
    if re.search(r"\bc\b", value_low) or re.search(r"\bf\b", value_low):
        return True
    return False


def _is_lhm_cpu_row(row):
    text_low = str(row.get("text") or "").lower()
    path_low = " / ".join([str(x).lower() for x in (row.get("path") or [])])
    if any(x in text_low for x in ["tctl", "tdie", "package", "ccd", "iod"]):
        return True
    if any(x in path_low for x in ["nvidia", "radeon", "gpu"]):
        return False
    return any(x in path_low for x in ["cpu", "ryzen", "intel"])


def _is_lhm_gpu_row(row):
    text_low = str(row.get("text") or "").lower()
    path_low = " / ".join([str(x).lower() for x in (row.get("path") or [])])
    if "gpu" in text_low:
        return True
    return any(x in path_low for x in ["gpu", "nvidia", "radeon"])


def _parse_lhm_listener_config(lhm_path):
    cfg_path = Path(str(lhm_path or "")) / "LibreHardwareMonitor.config"
    if not cfg_path.exists():
        return None, None, f"LibreHardwareMonitor.config not found at {cfg_path}"
    try:
        root = ET.parse(cfg_path).getroot()
        values = {}
        for add in root.findall(".//add"):
            key = str(add.get("key") or "")
            if key in {"listenerIp", "listenerPort"}:
                values[key] = str(add.get("value") or "").strip()
        listener_ip = values.get("listenerIp", "").strip()
        listener_port = int(values.get("listenerPort") or LHM_LISTENER_DEFAULT_PORT)
        return listener_ip, listener_port, None
    except Exception as e:
        return None, None, f"Failed to parse {cfg_path}: {e}"


def _decode_lhm_plot_latest_float(encoded_value, validator=None):
    text = str(encoded_value or "").strip()
    if not text:
        return None
    try:
        raw = gzip.decompress(base64.b64decode(text))
    except Exception:
        return None

    if len(raw) <= 8:
        return None

    # LHM stores plot history as an 8-byte header followed by repeated records:
    # 4-byte float value + 8-byte timestamp/counter.
    body = raw[8:]
    rec_count = len(body) // 12
    latest = None
    for i in range(rec_count):
        chunk = body[i * 12 : (i + 1) * 12]
        try:
            value = float(struct.unpack("<f", chunk[:4])[0])
        except Exception:
            continue
        if not math.isfinite(value):
            continue
        if validator and not validator(value):
            continue
        latest = value
    return latest


def _read_lhm_config_metrics(lhm_path):
    cfg_path = Path(str(lhm_path or "")) / "LibreHardwareMonitor.config"
    if not cfg_path.exists():
        return {"ok": False, "error": f"Config fallback unavailable: {cfg_path} was not found."}

    try:
        cfg_mtime_ts = cfg_path.stat().st_mtime
        cfg_updated_at = datetime.fromtimestamp(cfg_mtime_ts)
    except Exception:
        cfg_mtime_ts = None
        cfg_updated_at = None

    try:
        root = ET.parse(cfg_path).getroot()
    except Exception as e:
        return {"ok": False, "error": f"Config fallback failed to parse {cfg_path}: {e}"}

    encoded_by_index = {}
    for add in root.findall(".//add"):
        key = str(add.get("key") or "")
        m = LHM_CONFIG_TEMP_INDEX_RE.match(key)
        if not m:
            continue
        try:
            idx = int(m.group(1))
        except (TypeError, ValueError):
            continue
        encoded_by_index[idx] = str(add.get("value") or "")

    if not encoded_by_index:
        return {"ok": False, "error": "Config fallback found no Ryzen temperature history entries."}

    cpu_temp = _decode_lhm_plot_latest_float(
        encoded_by_index.get(LHM_CONFIG_CPU_TEMP_INDEX),
        validator=_is_valid_temperature,
    )
    cpu_package_temp = _decode_lhm_plot_latest_float(
        encoded_by_index.get(LHM_CONFIG_CPU_PACKAGE_INDEX),
        validator=_is_valid_temperature,
    )

    if cpu_temp is None and cpu_package_temp is not None:
        cpu_temp = cpu_package_temp
    if cpu_package_temp is None and cpu_temp is not None:
        cpu_package_temp = cpu_temp

    if cpu_temp is None and cpu_package_temp is None:
        return {"ok": False, "error": "Config fallback parsed no valid CPU temperature samples."}

    cfg_age_seconds = None
    if cfg_mtime_ts is not None:
        cfg_age_seconds = max(0.0, time.time() - cfg_mtime_ts)

    return {
        "ok": True,
        "cpuTempC": cpu_temp,
        "cpuTempSource": f"LHM Config / /amdcpu/0/temperature/{LHM_CONFIG_CPU_TEMP_INDEX}/values",
        "cpuPackageTempC": cpu_package_temp,
        "cpuPackageTempSource": f"LHM Config / /amdcpu/0/temperature/{LHM_CONFIG_CPU_PACKAGE_INDEX}/values",
        "configUpdatedAt": cfg_updated_at.isoformat() if cfg_updated_at else None,
        "configAgeSeconds": cfg_age_seconds,
    }


def _candidate_listener_hosts(listener_ip):
    raw = str(listener_ip or "").strip()
    if not raw:
        return []
    if raw in {"?", "disabled"}:
        return []
    if raw in {"*", "+", "0.0.0.0", "::", "[::]"}:
        return ["127.0.0.1"]
    if raw in {"localhost", "127.0.0.1"}:
        return ["127.0.0.1"]
    hosts = [raw]
    if "127.0.0.1" not in hosts:
        hosts.append("127.0.0.1")
    return hosts


def _maybe_start_lhm_listener_process(lhm_path):
    path_obj = Path(str(lhm_path or ""))
    exe_path = path_obj / "LibreHardwareMonitor.exe"
    if not exe_path.exists():
        return False, f"Could not auto-start LHM listener. Missing {exe_path}"

    now_ts = time.time()
    with desktop_metrics_lock:
        last_attempt = _safe_float(desktop_metrics_runtime.get("last_lhm_launch_attempt_at"), 0.0)
        if (now_ts - last_attempt) < LHM_LISTENER_AUTOSTART_RETRY_SECONDS:
            remaining = int(max(0, LHM_LISTENER_AUTOSTART_RETRY_SECONDS - (now_ts - last_attempt)))
            return False, f"Skipping auto-start retry for {remaining}s (cooldown)."
        desktop_metrics_runtime["last_lhm_launch_attempt_at"] = now_ts

    try:
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([str(exe_path)], cwd=str(path_obj), creationflags=flags)
        time.sleep(LHM_LISTENER_AUTOSTART_WAIT_SECONDS)
        with desktop_metrics_lock:
            desktop_metrics_runtime["last_lhm_launch_error"] = None
        return True, f"Started {exe_path.name} and waited {LHM_LISTENER_AUTOSTART_WAIT_SECONDS:.1f}s."
    except OSError as e:
        if os.name == "nt" and getattr(e, "winerror", None) == 740:
            # WinError 740 means elevation is required. Shell launch can trigger UAC.
            try:
                os.startfile(str(exe_path))
                time.sleep(LHM_LISTENER_AUTOSTART_WAIT_SECONDS)
                with desktop_metrics_lock:
                    desktop_metrics_runtime["last_lhm_launch_error"] = None
                return (
                    True,
                    f"Requested launch of {exe_path.name} via Windows shell (UAC approval may be required).",
                )
            except Exception as shell_err:
                err = f"Auto-start of {exe_path} requires elevation and shell launch failed: {shell_err}"
                with desktop_metrics_lock:
                    desktop_metrics_runtime["last_lhm_launch_error"] = err
                return False, err
        err = f"Auto-start of {exe_path} failed: {e}"
        with desktop_metrics_lock:
            desktop_metrics_runtime["last_lhm_launch_error"] = err
        return False, err
    except Exception as e:
        err = f"Auto-start of {exe_path} failed: {e}"
        with desktop_metrics_lock:
            desktop_metrics_runtime["last_lhm_launch_error"] = err
        return False, err


def _request_lhm_listener_autostart_async(lhm_path):
    with desktop_metrics_lock:
        if desktop_metrics_runtime.get("lhm_autostart_in_flight"):
            return False, "Auto-start already in progress."
        last_attempt = _safe_float(desktop_metrics_runtime.get("last_lhm_launch_attempt_at"), 0.0)
        now_ts = time.time()
        if (now_ts - last_attempt) < LHM_LISTENER_AUTOSTART_RETRY_SECONDS:
            return False, "Auto-start retry cooldown active."
        desktop_metrics_runtime["lhm_autostart_in_flight"] = True

    def _runner():
        try:
            _maybe_start_lhm_listener_process(lhm_path)
        finally:
            with desktop_metrics_lock:
                desktop_metrics_runtime["lhm_autostart_in_flight"] = False

    threading.Thread(target=_runner, daemon=True).start()
    return True, "Requested background auto-start of LibreHardwareMonitor listener."


def _load_lhm_listener_json(listener_ip, listener_port, lhm_path=None, auto_start=False):
    hosts = _candidate_listener_hosts(listener_ip)
    if not hosts:
        return None, None, "LHM web listener is disabled (listenerIp is '?')."

    def _try_hosts():
        errs = []
        for host in hosts:
            url = f"http://{host}:{listener_port}/data.json"
            req = urllib.request.Request(url, headers={"User-Agent": "AutomationServer/desktop-metrics"})
            try:
                with urllib.request.urlopen(req, timeout=LHM_LISTENER_REQUEST_TIMEOUT_SECONDS) as resp:
                    body = resp.read()
                decoded = body.decode("utf-8", errors="replace")
                payload = json.loads(decoded)
                return payload, url, None
            except Exception as e:
                errs.append(f"{url}: {e}")
        return None, None, errs

    payload, url, errors = _try_hosts()
    if payload is not None:
        return payload, url, None

    start_note = ""
    if auto_start:
        started, start_msg = _maybe_start_lhm_listener_process(lhm_path)
        start_note = f" Auto-start: {start_msg}"
        payload, url, retry_errors = _try_hosts()
        if payload is not None:
            return payload, url, None
        errors = list(errors or []) + list(retry_errors or [])

    return None, None, "LHM listener was not reachable. " + " | ".join(errors or []) + start_note


def _pick_lhm_listener_row(rows, keywords=None, choose_highest=False):
    if not rows:
        return None
    selected = rows
    if keywords:
        keys = [str(k or "").lower() for k in keywords if str(k or "").strip()]
        named = []
        for row in rows:
            text_low = str(row.get("text") or "").lower()
            if any(k in text_low for k in keys):
                named.append(row)
        if named:
            selected = named
    if choose_highest:
        return max(selected, key=lambda r: float(r.get("temp_c") or 0.0))
    return selected[0]


def _read_lhm_listener_metrics(lhm_path):
    listener_ip, listener_port, cfg_error = _parse_lhm_listener_config(lhm_path)
    if cfg_error:
        return {"ok": False, "error": cfg_error}

    payload, url, load_error = _load_lhm_listener_json(
        listener_ip,
        listener_port,
        lhm_path=lhm_path,
        auto_start=False,
    )
    if payload is None:
        return {"ok": False, "error": load_error}

    temp_rows = []
    for row in _iter_lhm_listener_nodes(payload):
        if row.get("children"):
            continue
        if not _is_lhm_temperature_node(row):
            continue
        temp_c = _parse_temperature_to_celsius(row.get("value"))
        if temp_c is None or not _is_valid_temperature(temp_c):
            continue
        row_copy = dict(row)
        row_copy["temp_c"] = float(temp_c)
        temp_rows.append(row_copy)

    cpu_rows = [r for r in temp_rows if _is_lhm_cpu_row(r)]
    gpu_rows = [r for r in temp_rows if _is_lhm_gpu_row(r)]

    cpu_temp_row = _pick_lhm_listener_row(
        cpu_rows,
        keywords=["core (tctl/tdie)", "tctl/tdie", "tctl", "tdie", "cpu", "core"],
    )
    cpu_package_row = _pick_lhm_listener_row(cpu_rows, keywords=["package"])
    if cpu_temp_row is None and cpu_package_row is not None:
        cpu_temp_row = cpu_package_row
    if cpu_package_row is None and cpu_temp_row is not None and "package" in str(cpu_temp_row.get("text") or "").lower():
        cpu_package_row = cpu_temp_row

    gpu_temp_row = _pick_lhm_listener_row(gpu_rows, keywords=["gpu core", "edge", "gpu"])
    gpu_hotspot_row = _pick_lhm_listener_row(
        gpu_rows,
        keywords=["hot spot", "hotspot", "junction", "memory junction"],
        choose_highest=True,
    )
    if gpu_hotspot_row is None and gpu_temp_row is not None:
        gpu_hotspot_row = gpu_temp_row

    return {
        "ok": True,
        "listenerUrl": url,
        "cpuTempC": cpu_temp_row.get("temp_c") if cpu_temp_row else None,
        "cpuTempSource": _format_lhm_listener_source(cpu_temp_row) if cpu_temp_row else None,
        "cpuPackageTempC": cpu_package_row.get("temp_c") if cpu_package_row else None,
        "cpuPackageTempSource": _format_lhm_listener_source(cpu_package_row) if cpu_package_row else None,
        "gpuTempC": gpu_temp_row.get("temp_c") if gpu_temp_row else None,
        "gpuTempSource": _format_lhm_listener_source(gpu_temp_row) if gpu_temp_row else None,
        "gpuHotspotTempC": gpu_hotspot_row.get("temp_c") if gpu_hotspot_row else None,
        "gpuHotspotTempSource": _format_lhm_listener_source(gpu_hotspot_row) if gpu_hotspot_row else None,
    }


def read_desktop_metrics():
    with desktop_metrics_lock:
        ready, init_error = _init_desktop_metrics_locked()
        if not ready:
            return _desktop_metrics_error_payload(init_error or "Desktop metrics is unavailable.")

        computer = desktop_metrics_runtime["computer"]
        psutil_module = desktop_metrics_runtime["psutil"]

        try:
            _update_desktop_hardware(computer)

            cpu_temp_rows = list(_iter_desktop_sensors(computer, "Temperature", hardware_type_contains="Cpu"))
            gpu_temp_rows = list(_iter_desktop_sensors(computer, "Temperature", hardware_type_contains="Gpu"))
            gpu_load_rows = list(_iter_desktop_sensors(computer, "Load", hardware_type_contains="Gpu"))

            cpu_temp_row = _pick_sensor_row(
                cpu_temp_rows,
                keywords=["package", "tctl", "tdie", "core", "cpu"],
                validator=_is_valid_temperature,
            )
            if cpu_temp_row is None:
                cpu_temp_row = _pick_sensor_row(cpu_temp_rows, validator=_is_valid_temperature, choose_highest=True)

            cpu_package_row = _pick_sensor_row(
                cpu_temp_rows,
                keywords=["package"],
                validator=_is_valid_temperature,
            )
            if cpu_package_row is None and cpu_temp_row is not None:
                cpu_package_row = cpu_temp_row

            gpu_temp_row = _pick_sensor_row(
                gpu_temp_rows,
                keywords=["gpu core", "core", "edge"],
                validator=_is_valid_temperature,
            )
            if gpu_temp_row is None:
                gpu_temp_row = _pick_sensor_row(gpu_temp_rows, validator=_is_valid_temperature, choose_highest=True)

            gpu_hotspot_row = _pick_sensor_row(
                gpu_temp_rows,
                keywords=["hot spot", "hotspot", "junction"],
                validator=_is_valid_temperature,
                choose_highest=True,
            )
            if gpu_hotspot_row is None and gpu_temp_row is not None:
                gpu_hotspot_row = gpu_temp_row

            gpu_usage_row = _pick_sensor_row(
                gpu_load_rows,
                keywords=["gpu core", "core"],
                validator=lambda v: v is not None,
            )
            if gpu_usage_row is None:
                gpu_usage_row = _pick_sensor_row(
                    gpu_load_rows,
                    keywords=["d3d 3d", "d3d"],
                    validator=lambda v: v is not None,
                    choose_highest=True,
                )
            if gpu_usage_row is None:
                gpu_usage_row = _pick_sensor_row(gpu_load_rows, validator=lambda v: v is not None, choose_highest=True)

            cpu_usage = psutil_module.cpu_percent(interval=0.3)
            ram_usage = psutil_module.virtual_memory().percent

            cpu_temp = cpu_temp_row.get("value") if cpu_temp_row else None
            cpu_package_temp = cpu_package_row.get("value") if cpu_package_row else None
            gpu_temp = gpu_temp_row.get("value") if gpu_temp_row else None
            gpu_hotspot_temp = gpu_hotspot_row.get("value") if gpu_hotspot_row else None
            gpu_usage = gpu_usage_row.get("value") if gpu_usage_row else None

            cpu_temp_source = f"{cpu_temp_row.get('hardware_type')} / {cpu_temp_row.get('sensor_name')}" if cpu_temp_row else None
            cpu_package_source = (
                f"{cpu_package_row.get('hardware_type')} / {cpu_package_row.get('sensor_name')}" if cpu_package_row else None
            )
            gpu_temp_source = f"{gpu_temp_row.get('hardware_type')} / {gpu_temp_row.get('sensor_name')}" if gpu_temp_row else None
            gpu_hotspot_source = (
                f"{gpu_hotspot_row.get('hardware_type')} / {gpu_hotspot_row.get('sensor_name')}" if gpu_hotspot_row else None
            )

            lhm_path = desktop_metrics_runtime.get("lhm_path")
            listener_result = None
            listener_used_fields = []
            listener_autostart_note = None
            if cpu_temp is None or cpu_package_temp is None or gpu_hotspot_temp is None:
                listener_result = _read_lhm_listener_metrics(lhm_path)
                if listener_result.get("ok"):
                    if cpu_temp is None and listener_result.get("cpuTempC") is not None:
                        cpu_temp = float(listener_result.get("cpuTempC"))
                        cpu_temp_source = listener_result.get("cpuTempSource")
                        listener_used_fields.append("CPU temp")
                    if cpu_package_temp is None and listener_result.get("cpuPackageTempC") is not None:
                        cpu_package_temp = float(listener_result.get("cpuPackageTempC"))
                        cpu_package_source = listener_result.get("cpuPackageTempSource")
                        listener_used_fields.append("CPU package")
                    if gpu_temp is None and listener_result.get("gpuTempC") is not None:
                        gpu_temp = float(listener_result.get("gpuTempC"))
                        gpu_temp_source = listener_result.get("gpuTempSource")
                    if gpu_hotspot_temp is None and listener_result.get("gpuHotspotTempC") is not None:
                        gpu_hotspot_temp = float(listener_result.get("gpuHotspotTempC"))
                        gpu_hotspot_source = listener_result.get("gpuHotspotTempSource")
                        listener_used_fields.append("GPU hotspot")
                else:
                    needs_listener = cpu_temp is None or cpu_package_temp is None or gpu_hotspot_temp is None
                    if needs_listener:
                        started, start_note = _request_lhm_listener_autostart_async(lhm_path)
                        if started:
                            listener_autostart_note = start_note

            config_result = None
            config_used_fields = []
            if cpu_temp is None or cpu_package_temp is None:
                config_result = _read_lhm_config_metrics(lhm_path)
                if config_result.get("ok"):
                    if cpu_temp is None and config_result.get("cpuTempC") is not None:
                        cpu_temp = float(config_result.get("cpuTempC"))
                        cpu_temp_source = config_result.get("cpuTempSource")
                        config_used_fields.append("CPU temp")
                    if cpu_package_temp is None and config_result.get("cpuPackageTempC") is not None:
                        cpu_package_temp = float(config_result.get("cpuPackageTempC"))
                        cpu_package_source = config_result.get("cpuPackageTempSource")
                        config_used_fields.append("CPU package")

            sensor_notes = []
            raw_cpu_temp_row = _pick_sensor_row(cpu_temp_rows, keywords=["core", "cpu", "package"], validator=lambda v: v is not None)
            if cpu_temp is None:
                if raw_cpu_temp_row is not None:
                    raw_name = raw_cpu_temp_row.get("sensor_name")
                    raw_val = raw_cpu_temp_row.get("value")
                    sensor_notes.append(f"CPU temp sensor '{raw_name}' reported {raw_val}; treated as unavailable.")
                else:
                    sensor_notes.append("No CPU temperature sensor is currently exposed by LibreHardwareMonitor.")
            if cpu_package_temp is None:
                sensor_notes.append("CPU package temperature is not currently exposed by LibreHardwareMonitor on this system.")
            if gpu_hotspot_temp is None:
                sensor_notes.append("GPU hotspot/junction temperature is not currently exposed by LibreHardwareMonitor on this system.")
            if listener_used_fields and listener_result and listener_result.get("listenerUrl"):
                used_text = ", ".join(listener_used_fields)
                sensor_notes.append(
                    f"Using LHM web listener fallback ({listener_result.get('listenerUrl')}) for {used_text}."
                )
            elif (
                listener_result
                and not listener_result.get("ok")
                and (cpu_temp is None or cpu_package_temp is None or gpu_hotspot_temp is None)
            ):
                sensor_notes.append(
                    "LHM web listener fallback unavailable. "
                    "Enable LibreHardwareMonitor Web Server for full Ryzen CPU sensors. "
                    f"Details: {listener_result.get('error')}"
                )
            if listener_autostart_note:
                sensor_notes.append(listener_autostart_note)
            if config_used_fields and config_result:
                used_text = ", ".join(config_used_fields)
                updated_at = config_result.get("configUpdatedAt") or "unknown"
                age_seconds = config_result.get("configAgeSeconds")
                age_text = "unknown age"
                if age_seconds is not None:
                    age_text = f"{int(age_seconds)}s old"
                sensor_notes.append(
                    f"Using LHM config-history fallback for {used_text} "
                    f"(config updated: {updated_at}, {age_text})."
                )
            elif (
                config_result
                and not config_result.get("ok")
                and (cpu_temp is None or cpu_package_temp is None)
            ):
                sensor_notes.append(f"LHM config-history fallback unavailable. Details: {config_result.get('error')}")

            payload = _desktop_metrics_payload_template()
            payload.update(
                {
                    "available": True,
                    "permissionRequired": False,
                    "error": None,
                    "cpuTempC": round(float(cpu_temp), 1) if cpu_temp is not None else None,
                    "gpuTempC": round(float(gpu_temp), 1) if gpu_temp is not None else None,
                    "cpuPackageTempC": round(float(cpu_package_temp), 1) if cpu_package_temp is not None else None,
                    "gpuHotspotTempC": round(float(gpu_hotspot_temp), 1) if gpu_hotspot_temp is not None else None,
                    "cpuUsagePercent": round(float(cpu_usage), 1),
                    "gpuUsagePercent": round(float(gpu_usage), 1) if gpu_usage is not None else None,
                    "ramUsagePercent": round(float(ram_usage), 1),
                    "lhmPath": lhm_path,
                    "cpuTempSource": cpu_temp_source,
                    "cpuPackageTempSource": cpu_package_source,
                    "gpuTempSource": gpu_temp_source,
                    "gpuHotspotTempSource": gpu_hotspot_source,
                    "gpuUsageSource": (
                        f"{gpu_usage_row.get('hardware_type')} / {gpu_usage_row.get('sensor_name')}" if gpu_usage_row else None
                    ),
                    "sensorNotes": sensor_notes,
                }
            )
            return payload
        except PermissionError as e:
            return _desktop_metrics_error_payload(e, permission_required=True)
        except Exception as e:
            desktop_metrics_runtime["error"] = str(e)
            return _desktop_metrics_error_payload(e, permission_required=False)


def close_desktop_metrics_runtime():
    with desktop_metrics_lock:
        computer = desktop_metrics_runtime.get("computer")
        if computer is not None:
            try:
                computer.Close()
            except Exception:
                pass

        desktop_metrics_runtime["ready"] = False
        desktop_metrics_runtime["computer"] = None
        desktop_metrics_runtime["hardware"] = None
        desktop_metrics_runtime["psutil"] = None


def _get_local_ipv4_addresses():
    addresses = set()
    try:
        hostname = socket.gethostname()
        for entry in socket.getaddrinfo(hostname, None, socket.AF_INET, socket.SOCK_STREAM):
            ip = str(entry[4][0] or "")
            if ip and not ip.startswith("169.254."):
                addresses.add(ip)
    except Exception:
        pass

    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.settimeout(0.5)
        probe.connect(("8.8.8.8", 80))
        ip = probe.getsockname()[0]
        if ip and not ip.startswith("169.254."):
            addresses.add(ip)
        probe.close()
    except Exception:
        pass

    addresses.add("127.0.0.1")
    return sorted(addresses, key=lambda x: (x.startswith("127."), x))


def get_server_runtime_payload():
    local_ips = _get_local_ipv4_addresses()
    ui_urls = [f"http://{ip}:{SERVER_PORT}/ui" for ip in local_ips]
    metrics_urls = [f"http://{ip}:{SERVER_PORT}/api/metrics" for ip in local_ips]
    uptime_seconds = max(0, int((datetime.now() - SERVER_STARTED_AT).total_seconds()))

    with desktop_metrics_lock:
        metrics_ready = bool(desktop_metrics_runtime.get("ready"))
        metrics_error = desktop_metrics_runtime.get("error")
        lhm_path = desktop_metrics_runtime.get("lhm_path")
        lhm_launch_error = desktop_metrics_runtime.get("last_lhm_launch_error")

    listener_ip, listener_port, listener_cfg_error = _parse_lhm_listener_config(lhm_path) if lhm_path else (None, None, None)
    listener_enabled = bool(listener_ip and str(listener_ip).strip() not in {"?", "disabled"})

    return {
        "success": True,
        "bindHost": SERVER_BIND_HOST,
        "port": SERVER_PORT,
        "bindAddress": f"{SERVER_BIND_HOST}:{SERVER_PORT}",
        "startedAt": SERVER_STARTED_AT.isoformat(),
        "uptimeSeconds": uptime_seconds,
        "pid": os.getpid(),
        "pythonExecutable": sys.executable,
        "cwd": SCRIPT_DIR,
        "localIpAddresses": local_ips,
        "uiUrls": ui_urls,
        "metricsUrls": metrics_urls,
        "metricsRuntimeReady": metrics_ready,
        "metricsRuntimeError": str(metrics_error) if metrics_error else None,
        "lhmPath": lhm_path,
        "lhmListenerIp": listener_ip,
        "lhmListenerPort": listener_port,
        "lhmListenerEnabled": listener_enabled,
        "lhmListenerConfigError": listener_cfg_error,
        "lhmLastLaunchError": lhm_launch_error,
    }


def _git_update_block_reason(git_state):
    if not isinstance(git_state, dict) or not git_state.get("available"):
        return None
    loaded_commit = str(SERVER_APP_COMMIT or "").strip()
    checkout_commit = str(git_state.get("commit") or "").strip()
    if loaded_commit and checkout_commit and checkout_commit != loaded_commit:
        return "Update required: the checkout changed after this server started. Run Safe Sync & Start."
    if git_state.get("dirty"):
        return "Update required: commit or discard local code changes, then run Safe Sync & Start."
    relation = str(git_state.get("relation") or "unknown").strip().lower()
    if relation == "behind":
        return "Update required: this computer is behind origin/main. Run Safe Sync & Start."
    if relation == "ahead":
        return "Update required: this computer has unpushed commits. Push them, then run Safe Sync & Start on both computers."
    if relation == "diverged":
        return "Update required: this checkout diverged from origin/main. Resolve Git before running another automation."
    return None


def get_version_monitor_state():
    with version_monitor_lock:
        return dict(version_monitor_state)


def _automation_version_block_reason():
    startup_reason = str(os.environ.get("AUTOMATION_VERSION_BLOCK_REASON") or "").strip()
    if startup_reason:
        return startup_reason
    return ""


def get_app_update_payload(git_state=None):
    git_state = dict(git_state or get_git_version_state(SCRIPT_DIR))
    reason = _automation_version_block_reason() or _git_update_block_reason(git_state) or ""
    relation = str(git_state.get("relation") or "unknown").strip().lower()
    automatic_available = bool(
        reason
        and git_state.get("available")
        and not git_state.get("dirty")
        and relation in {"behind", "current"}
    )
    interactive_available = bool(
        reason
        and git_state.get("available")
        and str(git_state.get("branch") or "") == "main"
        and relation in {"behind", "current", "ahead", "diverged"}
    )
    origin_commit = str(git_state.get("origin_commit") or "").strip()
    checkout_commit = str(git_state.get("commit") or "").strip()
    with app_update_restart_lock:
        automatic_scheduled = bool(app_update_restart_scheduled)
    with version_monitor_lock:
        automatic_wait_reason = str(version_monitor_state.get("automatic_wait_reason") or "").strip()
    safety_block_reason = _app_update_safety_block_reason() if reason else None
    return {
        "required": bool(reason),
        "automatic_enabled": _automatic_app_updates_enabled(),
        "automatic_available": automatic_available,
        "interactive_available": interactive_available,
        "automatic_scheduled": automatic_scheduled,
        "automatic_wait_reason": automatic_wait_reason or None,
        "safety_block_reason": safety_block_reason,
        "reason": reason or None,
        "relation": relation,
        "loaded_commit": str(SERVER_APP_COMMIT or "") or None,
        "checkout_commit": checkout_commit or None,
        "target_commit": origin_commit or None,
        "current_short_commit": (checkout_commit or str(SERVER_APP_COMMIT or ""))[:8] or None,
        "target_short_commit": origin_commit[:8] or None,
    }


def _automatic_app_updates_enabled():
    value = getattr(config_module, "AUTOMATION_AUTO_UPDATE_ENABLED", True)
    return value if isinstance(value, bool) else _is_trueish(value)


def _set_automatic_update_wait_reason(reason=None):
    with version_monitor_lock:
        version_monitor_state["automatic_wait_reason"] = str(reason or "").strip() or None


def refresh_remote_version_state():
    try:
        git_state = refresh_origin_main(SCRIPT_DIR)
        block_reason = _git_update_block_reason(git_state)
        error = None
    except Exception as exc:
        git_state = get_git_version_state(SCRIPT_DIR)
        block_reason = _git_update_block_reason(git_state)
        error = str(exc)
        logger.warning("Could not refresh origin/main for update detection: %s", exc)
    with version_monitor_lock:
        version_monitor_state.update(
            {
                "last_checked_at": datetime.now().isoformat(),
                "last_error": error,
                "block_reason": block_reason,
                "git": git_state,
            }
        )
    return get_version_monitor_state()


def _version_monitor_loop():
    while not version_monitor_stop.is_set():
        monitor = refresh_remote_version_state()
        try:
            _maybe_schedule_automatic_app_update(monitor.get("git"), refresh_error=monitor.get("last_error"))
        except Exception as exc:
            logger.warning("Could not schedule automatic app update: %s", exc)
        if version_monitor_stop.wait(VERSION_CHECK_INTERVAL_SECONDS):
            break


def start_version_monitor():
    global version_monitor_thread
    if not _automatic_app_updates_enabled():
        return None
    with version_monitor_lock:
        if version_monitor_thread is not None and version_monitor_thread.is_alive():
            return version_monitor_thread
        version_monitor_stop.clear()
        version_monitor_thread = threading.Thread(
            target=_version_monitor_loop,
            name="automation-version-monitor",
            daemon=True,
        )
        version_monitor_thread.start()
        return version_monitor_thread


def _local_queue_state_payload():
    return {
        "mode": "local",
        "connected": True,
        "eligible": True,
        "block_reason": None,
        "configured": True,
    }


def get_node_runtime_payload():
    snapshot = get_platform_snapshot()
    preferences = load_node_preferences()
    workers = resolve_worker_count(
        preferences.get("worker_mode"),
        preferences.get("manual_workers"),
        snapshot=snapshot,
    )
    git_state = get_git_version_state(SCRIPT_DIR)
    version_block_reason = _automation_version_block_reason()
    version_eligible = bool(
        git_state.get("available")
        and not git_state.get("dirty")
        and git_state.get("relation") == "current"
        and (not SERVER_APP_COMMIT or git_state.get("commit") == SERVER_APP_COMMIT)
        and not version_block_reason
    )
    return {
        "success": True,
        "platform": snapshot.to_dict(),
        "worker_settings": workers,
        "headless": bool(preferences.get("headless", True)),
        "git": git_state,
        "version_eligible": version_eligible,
        "version_block_reason": version_block_reason or None,
        "version_monitor": get_version_monitor_state(),
        "app_update": get_app_update_payload(git_state),
        "windows_only_message": "Windows only",
        "queue": _local_queue_state_payload(),
    }


def _normalize_inline_text(value):
    return " ".join(str(value or "").replace("\xa0", " ").split())


def _is_placeholder_punch_text(text):
    raw = _normalize_inline_text(text)
    if not raw:
        return True
    low = raw.lower()
    if low in {"--", "??", "n/a", "na", "missing"}:
        return True
    if low in {
        "error_outline",
        "highlight_off",
        "warning",
        "warning_amber",
        "help_outline",
        "cancel",
        "report_problem",
    }:
        return True
    if "request new punch" in low or "forgot to clock in/out" in low:
        return True
    return False


def _clean_paycom_punch_value(value):
    raw = _normalize_inline_text(value)
    if _is_placeholder_punch_text(raw):
        return None
    return raw


def _apply_runtime_config_from_module():
    global WORK_CLOCK_CAPPED, WORK_CLOCK_CAP_HOURS, WORK_CLOCK_BREAK_MINUTES
    global WORK_CLOCK_BREAK_APPLIES_AFTER_HOURS
    global WORK_CLOCK_DEFAULT_DAILY_HOURS, WORK_CLOCK_AUTO_OUT_MAX_HOURS, WORK_CLOCK_STATE_FILE
    global WORK_CLOCK_RESET_ON_FRIDAY_CLOCK_OUT, WORK_CLOCK_SYNC_FROM_PAYCOM
    global WORK_CLOCK_SYNC_BEFORE_CLOCK_IN, WORK_CLOCK_SYNC_AFTER_CLOCK_OUT
    global WORK_STATE_FILE, CRM_MAX_RETRIES, CRM_RETRY_DELAY_SECONDS, CRM_ACTION_TIMEOUT
    global CRM_UNLOCKER_FREE_URL, CRM_UNLOCKER_ALL_URL, CRM_UNLOCKER_HIGH_VALUE_URL
    global CRM_SHIPPING_ALL_URL, CRM_SHIPPING_HIGH_VALUE_URL, CRM_SHIPPING_813_URL, CRM_813_VALIDATOR_URL
    global CRM_813_ORDER_GOODS_URL, CRM_813_BYPASS_URL, CRM_ORDER_GOODS_HIGH_VALUE_URL
    global CRM_ORDER_GOODS_FREE_URL, CRM_ORDER_GOODS_ALL_URL
    global CRM_SHIPPING_BYPASS_HIGH_VALUE_URL, CRM_PUSH_BACK_HIGH_VALUE_URL
    global CRM_SHIPPING_BYPASS_FREE_URL, CRM_SHIPPING_BYPASS_ALL_URL
    global CRM_PUSH_BACK_FREE_URL, CRM_PUSH_BACK_ALL_URL
    global PRODUCT_SEPARATOR_LIST_URL_HIGH_VALUE
    global CRM_PUSH_BACK_RUSH_URL, CRM_PUSH_BACK_813_URL
    global CRM_AUTO_SPLITTER_PREFLIGHT_REUSE_SECONDS
    global CRM_AUTO_SPLITTER_LIST_URL_RUSH, CRM_AUTO_SPLITTER_LIST_URL_FREE
    global CRM_AUTO_SPLITTER_LIST_URL_ALL, CRM_AUTO_SPLITTER_LIST_URL_HIGH_VALUE

    WORK_CLOCK_CAPPED = bool(getattr(config_module, "WORK_CLOCK_CAPPED", WORK_CLOCK_CAPPED))
    WORK_CLOCK_CAP_HOURS = _safe_float(getattr(config_module, "WORK_CLOCK_CAP_HOURS", WORK_CLOCK_CAP_HOURS), 40.0)
    WORK_CLOCK_BREAK_MINUTES = int(getattr(config_module, "WORK_CLOCK_BREAK_MINUTES", WORK_CLOCK_BREAK_MINUTES))
    WORK_CLOCK_BREAK_APPLIES_AFTER_HOURS = _safe_float(
        getattr(config_module, "WORK_CLOCK_BREAK_APPLIES_AFTER_HOURS", WORK_CLOCK_BREAK_APPLIES_AFTER_HOURS),
        4.0,
    )
    WORK_CLOCK_DEFAULT_DAILY_HOURS = _safe_float(
        getattr(config_module, "WORK_CLOCK_DEFAULT_DAILY_HOURS", WORK_CLOCK_DEFAULT_DAILY_HOURS), 8.0
    )
    WORK_CLOCK_AUTO_OUT_MAX_HOURS = _safe_float(
        getattr(config_module, "WORK_CLOCK_AUTO_OUT_MAX_HOURS", WORK_CLOCK_AUTO_OUT_MAX_HOURS), 24.0
    )
    WORK_CLOCK_STATE_FILE = str(getattr(config_module, "WORK_CLOCK_STATE_FILE", WORK_CLOCK_STATE_FILE))
    WORK_CLOCK_RESET_ON_FRIDAY_CLOCK_OUT = bool(
        getattr(config_module, "WORK_CLOCK_RESET_ON_FRIDAY_CLOCK_OUT", WORK_CLOCK_RESET_ON_FRIDAY_CLOCK_OUT)
    )
    WORK_CLOCK_SYNC_FROM_PAYCOM = bool(
        getattr(config_module, "WORK_CLOCK_SYNC_FROM_PAYCOM", WORK_CLOCK_SYNC_FROM_PAYCOM)
    )
    WORK_CLOCK_SYNC_BEFORE_CLOCK_IN = bool(
        getattr(config_module, "WORK_CLOCK_SYNC_BEFORE_CLOCK_IN", WORK_CLOCK_SYNC_BEFORE_CLOCK_IN)
    )
    WORK_CLOCK_SYNC_AFTER_CLOCK_OUT = bool(
        getattr(config_module, "WORK_CLOCK_SYNC_AFTER_CLOCK_OUT", WORK_CLOCK_SYNC_AFTER_CLOCK_OUT)
    )
    WORK_STATE_FILE = resolve_runtime_file(WORK_CLOCK_STATE_FILE, STATE_DIR)
    CRM_MAX_RETRIES = max(0, int(getattr(config_module, "CRM_MAX_RETRIES", CRM_MAX_RETRIES)))
    CRM_RETRY_DELAY_SECONDS = max(0, int(getattr(config_module, "CRM_RETRY_DELAY_SECONDS", CRM_RETRY_DELAY_SECONDS)))
    CRM_ACTION_TIMEOUT = max(5, int(getattr(config_module, "CRM_ACTION_TIMEOUT", CRM_ACTION_TIMEOUT)))
    CRM_SHIPPING_ALL_URL = str(getattr(config_module, "CRM_SHIPPING_ALL_URL", CRM_SHIPPING_ALL_URL) or "").strip()
    CRM_SHIPPING_HIGH_VALUE_URL = str(getattr(config_module, "CRM_SHIPPING_HIGH_VALUE_URL", CRM_SHIPPING_HIGH_VALUE_URL) or "").strip()
    CRM_SHIPPING_813_URL = str(getattr(config_module, "CRM_SHIPPING_813_URL", CRM_SHIPPING_813_URL) or "").strip()
    CRM_813_VALIDATOR_URL = str(getattr(config_module, "CRM_813_VALIDATOR_URL", CRM_SHIPPING_813_URL) or "").strip()
    CRM_813_ORDER_GOODS_URL = str(getattr(config_module, "CRM_813_ORDER_GOODS_URL", CRM_813_ORDER_GOODS_URL) or "").strip()
    CRM_813_BYPASS_URL = str(getattr(config_module, "CRM_813_BYPASS_URL", CRM_813_BYPASS_URL) or "").strip()
    CRM_ORDER_GOODS_HIGH_VALUE_URL = str(getattr(config_module, "CRM_ORDER_GOODS_HIGH_VALUE_URL", CRM_ORDER_GOODS_HIGH_VALUE_URL) or "").strip()
    CRM_ORDER_GOODS_FREE_URL = str(getattr(config_module, "CRM_ORDER_GOODS_FREE_URL", CRM_ORDER_GOODS_FREE_URL) or "").strip()
    CRM_ORDER_GOODS_ALL_URL = str(getattr(config_module, "CRM_ORDER_GOODS_ALL_URL", CRM_ORDER_GOODS_ALL_URL) or "").strip()
    CRM_SHIPPING_BYPASS_HIGH_VALUE_URL = str(getattr(config_module, "CRM_SHIPPING_BYPASS_HIGH_VALUE_URL", CRM_SHIPPING_BYPASS_HIGH_VALUE_URL) or "").strip()
    CRM_SHIPPING_BYPASS_FREE_URL = str(getattr(config_module, "CRM_SHIPPING_BYPASS_FREE_URL", CRM_SHIPPING_BYPASS_FREE_URL) or "").strip()
    CRM_SHIPPING_BYPASS_ALL_URL = str(getattr(config_module, "CRM_SHIPPING_BYPASS_ALL_URL", CRM_SHIPPING_BYPASS_ALL_URL) or "").strip()
    CRM_PUSH_BACK_FREE_URL = str(getattr(config_module, "CRM_PUSH_BACK_FREE_URL", CRM_PUSH_BACK_FREE_URL) or "").strip()
    CRM_PUSH_BACK_ALL_URL = str(getattr(config_module, "CRM_PUSH_BACK_ALL_URL", CRM_PUSH_BACK_ALL_URL) or "").strip()
    CRM_PUSH_BACK_HIGH_VALUE_URL = str(getattr(config_module, "CRM_PUSH_BACK_HIGH_VALUE_URL", CRM_PUSH_BACK_HIGH_VALUE_URL) or "").strip()
    PRODUCT_SEPARATOR_LIST_URL_HIGH_VALUE = str(getattr(config_module, "PRODUCT_SEPARATOR_LIST_URL_HIGH_VALUE", PRODUCT_SEPARATOR_LIST_URL_HIGH_VALUE) or "").strip()
    CRM_PUSH_BACK_RUSH_URL = str(getattr(config_module, "CRM_PUSH_BACK_RUSH_URL", CRM_PUSH_BACK_RUSH_URL) or "").strip()
    CRM_PUSH_BACK_813_URL = str(getattr(config_module, "CRM_PUSH_BACK_813_URL", CRM_PUSH_BACK_813_URL) or "").strip()
    CRM_UNLOCKER_FREE_URL = str(getattr(config_module, "CRM_UNLOCKER_FREE_URL", CRM_UNLOCKER_FREE_URL) or "").strip()
    CRM_UNLOCKER_ALL_URL = str(getattr(config_module, "CRM_UNLOCKER_ALL_URL", CRM_UNLOCKER_ALL_URL) or "").strip()
    CRM_UNLOCKER_HIGH_VALUE_URL = str(getattr(config_module, "CRM_UNLOCKER_HIGH_VALUE_URL", "") or "").strip()
    CRM_AUTO_SPLITTER_PREFLIGHT_REUSE_SECONDS = max(
        0,
        int(getattr(config_module, "CRM_AUTO_SPLITTER_PREFLIGHT_REUSE_SECONDS", CRM_AUTO_SPLITTER_PREFLIGHT_REUSE_SECONDS)),
    )
    CRM_AUTO_SPLITTER_LIST_URL_RUSH = str(getattr(config_module, "CRM_AUTO_SPLITTER_LIST_URL_RUSH", CRM_AUTO_SPLITTER_LIST_URL_RUSH) or "").strip()
    CRM_AUTO_SPLITTER_LIST_URL_FREE = str(getattr(config_module, "CRM_AUTO_SPLITTER_LIST_URL_FREE", CRM_AUTO_SPLITTER_LIST_URL_FREE) or "").strip()
    CRM_AUTO_SPLITTER_LIST_URL_ALL = str(getattr(config_module, "CRM_AUTO_SPLITTER_LIST_URL_ALL", CRM_AUTO_SPLITTER_LIST_URL_ALL) or "").strip()
    CRM_AUTO_SPLITTER_LIST_URL_HIGH_VALUE = str(
        getattr(config_module, "CRM_AUTO_SPLITTER_LIST_URL_HIGH_VALUE", CRM_AUTO_SPLITTER_LIST_URL_HIGH_VALUE) or ""
    ).strip()


def reload_runtime_config():
    with config_lock:
        importlib.reload(config_module)
        _apply_runtime_config_from_module()


def _automation_queue_now_iso():
    return datetime.now().isoformat()


def _automation_request_client_os():
    if _home_automation_request_source():
        return "home_assistant"
    try:
        user_agent = str(request.headers.get("Sec-CH-UA-Platform") or request.headers.get("User-Agent") or "").lower()
    except RuntimeError:
        user_agent = ""
    if "android" in user_agent:
        return "android"
    if "windows" in user_agent:
        return "windows"
    if "mac" in user_agent or "darwin" in user_agent:
        return "macos"
    return get_platform_snapshot().os_name


def _home_automation_request_source():
    """Recognize Home Assistant/Alexa machine calls without weakening browser security."""
    if not HOME_AUTOMATION_TRIGGERS_ENABLED:
        return None
    try:
        explicit = str(request.headers.get("X-Automation-Source") or "").strip().lower()
        if explicit in {"home-assistant", "home_assistant", "homeassistant", "alexa"}:
            return "alexa" if explicit == "alexa" else "home_assistant"
        user_agent = str(request.headers.get("User-Agent") or "").strip().lower()
    except RuntimeError:
        return None
    if any(token in user_agent for token in ("homeassistant", "home-assistant", "home assistant")):
        return "home_assistant"
    if "alexa" in user_agent:
        return "alexa"
    return None


def _is_home_automation_route():
    try:
        path = str(request.path or "")
    except RuntimeError:
        return False
    return path.startswith(("/clock/", "/slack/", "/work/", "/crm/", "/pc/", "/automation/"))


def _is_home_automation_request():
    return bool(_home_automation_request_source() and _is_home_automation_route())


def _automation_client_visual(os_name):
    normalized = str(os_name or "unknown").lower()
    return {
        "source_os": normalized,
        "source_icon": {"windows": "windows", "macos": "macos", "android": "android"}.get(normalized, "computer"),
        "source_display_name": {"windows": "Windows", "macos": "Mac", "android": "Android tablet"}.get(normalized, normalized.title()),
    }


def _automation_queue_parse_datetime(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone().replace(tzinfo=None)
        return parsed
    except ValueError:
        pass
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M%p"):
        try:
            parsed_time = datetime.strptime(text.upper().replace(".", ""), fmt).time()
            now = datetime.now()
            scheduled = datetime.combine(now.date(), parsed_time)
            return scheduled
        except ValueError:
            continue
    return None


def _automation_queue_seconds_until(iso_value):
    due_at = _automation_queue_parse_datetime(iso_value)
    if not due_at:
        return None
    return max(0, int(math.ceil((due_at - datetime.now()).total_seconds())))


def _automation_queue_idle_message(task):
    mode = str(task.get("queue_mode") or "").strip().lower()
    seconds = _automation_queue_seconds_until(task.get("next_run_at"))
    if mode == "repeat" and task.get("idle_reason") != "scheduled_wait":
        if seconds is None:
            return "Idle between repeat runs."
        return f"Idle. Next repeat run in {_format_countdown_hms(seconds)}."
    if mode == "scheduled" or task.get("idle_reason") == "scheduled_wait":
        scheduled = task.get("scheduled_for") or task.get("next_run_at")
        if seconds is None:
            return "Idle until scheduled time."
        return f"Idle until {fmt_queue_time(scheduled)} ({_format_countdown_hms(seconds)})."
    return "Idle."


def fmt_queue_time(iso_value):
    try:
        return datetime.fromisoformat(str(iso_value)).strftime("%I:%M %p").lstrip("0")
    except Exception:
        return str(iso_value or "").strip()


def _automation_queue_progress_from_status_payload(payload):
    runtime = payload.get("runtime") if isinstance(payload, dict) else {}
    runtime = runtime if isinstance(runtime, dict) else {}
    progress = runtime.get("currentOrderProgress")
    if isinstance(progress, dict):
        current = progress.get("current")
        total = progress.get("total")
        normalized = _crm_processing_order_progress(current, total, source=progress.get("source") or "")
        if normalized:
            return normalized
    return _crm_processing_order_progress_from_runtime(runtime)


def _automation_queue_live_status(task):
    if task.get("status") == "running" and task.get("worker_status_file"):
        try:
            with open(task["worker_status_file"], "r", encoding="utf-8-sig") as handle:
                status = json.load(handle)
            if not isinstance(status, dict):
                return None
            live = {"message": str(status.get("message") or task.get("message") or "")}
            if status.get("stage"):
                live["stage"] = str(status["stage"])
            progress = _crm_processing_order_progress(status.get("current"), status.get("total"))
            if progress:
                live["progress"] = progress
            return live
        except (OSError, ValueError):
            return None
    if task.get("status") == "running" and task.get("worker_slot"):
        return None
    status_fn = task.get("status_fn")
    if str(task.get("status") or "").lower() != "running" or not callable(status_fn):
        return None
    try:
        payload = status_fn()
    except Exception as exc:
        return {"message": f"Status unavailable: {exc}"}
    if isinstance(payload, dict) and not payload.get("running"):
        return None
    runtime = payload.get("runtime") if isinstance(payload, dict) else {}
    runtime = runtime if isinstance(runtime, dict) else {}
    message = (
        runtime.get("lastMessage")
        or (payload.get("message") if isinstance(payload, dict) else "")
        or task.get("message")
        or ""
    )
    live = {"message": str(message)}
    progress = _automation_queue_progress_from_status_payload(payload if isinstance(payload, dict) else {})
    if progress:
        live["progress"] = progress
    stage = runtime.get("currentStage")
    if stage:
        live["stage"] = str(stage)
    target_order_id = runtime.get("targetOrderId")
    if target_order_id:
        live["targetOrderId"] = str(target_order_id)
    return live


def _sheet_scanner_queue_report_from_history_entry(entry):
    if not isinstance(entry, dict):
        return {}
    details = entry.get("order_details") if isinstance(entry.get("order_details"), list) else []
    return {
        "timestamp": entry.get("timestamp"),
        "success": bool(entry.get("success")),
        "message": str(entry.get("message") or ""),
        "order_count": max(0, int(_safe_float(entry.get("order_count"), 0))),
        "failure_count": max(0, int(_safe_float(entry.get("failure_count"), 0))),
        "order_details": [dict(row) for row in details if isinstance(row, dict)],
    }


def _sheet_scanner_queue_report_for_task(task):
    if str((task or {}).get("task_type") or "") != "crm.mass_emailer":
        return {}
    try:
        history = load_crm_mass_emailer_state().get("run_history") or []
    except Exception:
        return {}
    message = str((task or {}).get("message") or "").strip()
    exact = [row for row in history if str(row.get("message") or "").strip() == message]
    candidates = exact or history
    if not candidates:
        return {}
    completed_at = _automation_queue_parse_datetime((task or {}).get("completed_at"))
    if completed_at:
        def _distance(row):
            stamp = _automation_queue_parse_datetime(row.get("timestamp"))
            return abs((stamp - completed_at).total_seconds()) if stamp else float("inf")
        candidates = sorted(candidates, key=_distance)
    return _sheet_scanner_queue_report_from_history_entry(candidates[0])


def _sheet_scanner_report_row_key(row):
    row_number = max(0, int(_safe_float((row or {}).get("row_number"), 0)))
    if row_number:
        return ("row", row_number)
    return (
        "order",
        str((row or {}).get("order_id") or ""),
        str((row or {}).get("process") or (row or {}).get("outcome") or ""),
    )


def _merge_sheet_scanner_retry_report(original_report, retry_report):
    original = original_report if isinstance(original_report, dict) else {}
    retry = retry_report if isinstance(retry_report, dict) else {}
    retry_rows = {
        _sheet_scanner_report_row_key(row): row
        for row in (retry.get("order_details") or [])
        if isinstance(row, dict)
    }
    combined = []
    for source in original.get("order_details") or []:
        if not isinstance(source, dict):
            continue
        row = dict(source)
        if bool(row.get("success")):
            row["retry_status"] = str(row.get("retry_status") or "Initially successful")
            combined.append(row)
            continue
        retry_row = retry_rows.get(_sheet_scanner_report_row_key(row))
        row["original_error"] = str(row.get("message") or "")
        if retry_row and bool(retry_row.get("success")):
            row.update(dict(retry_row))
            row["success"] = True
            row["status"] = "Retried successfully"
            row["retry_status"] = "Retried successfully"
        elif retry_row:
            row.update(dict(retry_row))
            row["success"] = False
            row["status"] = "Retry failed"
            row["retry_status"] = "Retry failed"
        else:
            row["success"] = False
            row["status"] = "Retry failed"
            row["retry_status"] = "Retry failed"
            row["message"] = "The retry did not return a result for this failed row."
        combined.append(row)
    return {
        "timestamp": retry.get("timestamp"),
        "success": bool(retry.get("success")),
        "message": str(retry.get("message") or ""),
        "order_count": sum(1 for row in combined if row.get("success")),
        "failure_count": sum(1 for row in combined if not row.get("success")),
        "order_details": combined,
        "is_retry_report": True,
    }


_STOCK_ISSUE_EXTENSION_STAGE_LABELS = {
    "browser_start": "CRM/browser startup and order verification",
    "crm_order_verification": "CRM order and customer verification",
    "sales_note": "CRM Sales Note",
    "salesforce_email": "Salesforce email",
    "slack": "Slack notification",
    "crm_status": "Issue - Stock status update",
    "input_validation": "Stock Extension request validation",
}


def _stock_issue_extension_failure_message(result_payload, fallback="", workflow_label="Stock Issue - Extension Required"):
    """Explain the failure and whether any customer-facing actions already occurred."""
    payload = result_payload if isinstance(result_payload, dict) else {}
    stage = str(payload.get("failed_stage") or "").strip()
    cause = str(payload.get("error") or "").strip()
    fallback_text = str(fallback or "").strip()
    fallback_match = None
    if fallback_text:
        fallback_match = re.search(
            r"(?:Stock Extension|Suggest Different Color|Suggest Different Size) stopped at ([^:]+):\s*(.*?)(?:\.\s*Recovery state:|$)",
            fallback_text,
            flags=re.IGNORECASE | re.DOTALL,
        )
    if not stage and fallback_match:
        stage = fallback_match.group(1).strip()
    if not cause and fallback_text:
        cause = (fallback_match.group(2) if fallback_match else fallback_text).strip()
    stage_label = _STOCK_ISSUE_EXTENSION_STAGE_LABELS.get(stage, stage.replace("_", " ").title())
    if not stage_label:
        stage_label = workflow_label
    cause = cause.rstrip(".")
    summary = f"{stage_label} failed"
    if cause:
        summary += f": {cause}"
    summary += "."

    activity = dict(payload.get("activity")) if isinstance(payload.get("activity"), dict) else {}
    if not activity and fallback_text:
        activity = {
            key: value.casefold() == "true"
            for key, value in re.findall(
                r"\b(sales_note_saved|email_sent|email_send_attempted|slack_sent|slack_send_attempted|status_applied)=(True|False)\b",
                fallback_text,
                flags=re.IGNORECASE,
            )
        }
        if "sales_note_saved" not in activity and stage in {"salesforce_email", "slack", "crm_status"}:
            activity["sales_note_saved"] = True
    if not activity:
        return summary

    email_attempted = bool(activity.get("email_send_attempted"))
    email_sent = bool(activity.get("email_sent"))
    slack_attempted = bool(activity.get("slack_send_attempted"))
    slack_sent = bool(activity.get("slack_sent"))
    status_applied = bool(activity.get("status_applied"))

    states = ["Sales Note saved" if activity.get("sales_note_saved") else "Sales Note not saved"]
    if email_sent:
        states.append("email sent")
    elif email_attempted:
        states.append("email send attempted but not confirmed")
    else:
        states.append("email not sent")
    if slack_sent:
        states.append("Slack sent")
    elif slack_attempted:
        states.append("Slack send attempted but not confirmed")
    else:
        states.append("Slack not sent")
    states.append("Issue - Stock applied" if status_applied else "Issue - Stock not applied")
    summary += f" Completed-state check: {', '.join(states)}."

    if (email_attempted and not email_sent) or (slack_attempted and not slack_sent):
        summary += " Check the attempted send before retrying."
    elif email_sent or slack_sent or status_applied:
        summary += " Some actions already completed; review them before retrying the full workflow."
    return summary


def _automation_queue_result_context(task, ok, message):
    existing = dict((task or {}).get("result_context") or {})
    task_type = str((task or {}).get("task_type") or "")
    if task_type == "crm.reorder_batch":
        # Each completed order is already checkpointed. Retain that report if
        # startup, cancellation, or a subprocess exception stopped the batch.
        return {**existing, "retrying": False, "retry_completed": bool(existing.get("retrying"))}
    if task_type == "crm.processing":
        with crm_processing_state_lock:
            processing_state = load_crm_processing_state()
        latest_report = {
            "processing_filter": _normalize_crm_shipping_filter(processing_state.get("last_filter_used")),
            "selected_steps": list(processing_state.get("last_selected_steps") or []),
            "step_results": _normalize_crm_processing_step_results(processing_state.get("last_step_results")),
            "success": bool(processing_state.get("last_run_success")),
            "message": str(processing_state.get("last_run_message") or message or ""),
        }
        arguments = (task or {}).get("arguments") or (task or {}).get("task_arguments")
        original_arguments = existing.get("original_arguments")
        if not isinstance(original_arguments, dict) and isinstance(arguments, dict):
            original_arguments = dict(arguments)
            original_arguments.pop("retry_plan", None)
        return {
            **existing,
            "retrying": False,
            "retry_completed": bool(existing.get("retrying")),
            "original_arguments": dict(original_arguments or {}),
            "report": latest_report,
        }
    if task_type != "crm.mass_emailer":
        if existing.get("retrying") and task_type != "crm.reorder" and "worker_result_payload" not in task:
            return {
                **existing,
                "retrying": False,
                "retry_completed": True,
            }
        status_fn = (task or {}).get("status_fn")
        if "worker_result_payload" in task:
            status_fn = lambda: {"runtime": {"payload": task["worker_result_payload"]}}
        try:
            status_payload = status_fn() if callable(status_fn) else {}
        except Exception:
            status_payload = {}
        runtime = status_payload.get("runtime") if isinstance(status_payload, dict) else {}
        runtime = runtime if isinstance(runtime, dict) else {}
        result_payload = runtime.get("payload") if isinstance(runtime.get("payload"), dict) else {}
        if not result_payload and isinstance(status_payload, dict):
            result_payload = status_payload
        if task_type in {"crm.stock_issue_extension", "crm.stock_issue_color", "crm.stock_issue_size"} and result_payload:
            suggestion_type = "color" if task_type == "crm.stock_issue_color" else "size" if task_type == "crm.stock_issue_size" else ""
            process_key = f"stock_issue_{suggestion_type}" if suggestion_type else "stock_issue_extension"
            workflow_label = f"Stock Issue - Suggest Different {suggestion_type.title()}" if suggestion_type else "Stock Issue - Extension Required"
            failure_message = _stock_issue_extension_failure_message(result_payload, message, workflow_label)
            task_arguments = (task or {}).get("task_arguments") or (task or {}).get("arguments") or {}
            task_arguments = task_arguments if isinstance(task_arguments, dict) else {}
            order_id = str(
                result_payload.get("order_id")
                or task_arguments.get("order_id")
                or ""
            ).strip()
            failed_stage = str(result_payload.get("failed_stage") or "").strip()
            order_details = []
            if not ok:
                order_details.append(
                    {
                        "order_id": order_id,
                        "success": False,
                        "status": "Failed",
                        "process": process_key,
                        "outcome": failed_stage or "failed",
                        "function_label": _STOCK_ISSUE_EXTENSION_STAGE_LABELS.get(
                            failed_stage, failed_stage.replace("_", " ").title()
                        )
                        or workflow_label,
                        "message": failure_message,
                        "activity": dict(result_payload.get("activity") or {}),
                    }
                )
            return {
                **existing,
                process_key: dict(result_payload),
                "report": {
                    "success": bool(ok),
                    "message": str(message or result_payload.get("message") or "") if ok else failure_message,
                    "order_details": order_details,
                },
            }
        order_details = []
        if task_type == "crm.shipping_bypasser":
            order_details = result_payload.get("order_details")
            if not isinstance(order_details, list):
                order_details = _build_crm_shipping_bypasser_order_results(result_payload)
        elif task_type == "crm.order_goods":
            order_details = _build_crm_order_goods_order_results(result_payload)
        elif task_type == "crm.product_separator":
            order_details = _build_crm_product_separator_order_results(result_payload)
        elif task_type == "crm.push_back":
            order_details = _build_crm_push_back_order_results(result_payload)
        elif task_type == "crm.address_validator":
            order_details = _extract_crm_address_report(result_payload)
        elif task_type == "crm.sheet_scanner_order":
            order_details = _crm_mass_emailer_order_details_from_payload(result_payload)
        elif task_type == "crm.auto_splitter":
            order_details = result_payload.get("order_results") if isinstance(result_payload.get("order_results"), list) else []
        elif task_type == "crm.reorder":
            arguments = (task or {}).get("task_arguments") or {}
            order_details = [_crm_reorder_order_result(arguments.get("order_id", ""), ok, message, result_payload)]
        if result_payload or order_details:
            return {
                **existing,
                "retrying": False, "retry_completed": bool(existing.get("retrying")),
                "report": {
                    "success": bool(ok),
                    "message": str(message or result_payload.get("message") or ""),
                    "order_details": [dict(row) for row in order_details if isinstance(row, dict)],
                },
            }
        return existing or None
    latest_report = _sheet_scanner_queue_report_for_task({**dict(task or {}), "message": message})
    original_report = existing.get("original_report")
    if isinstance(original_report, dict):
        report = _merge_sheet_scanner_retry_report(original_report, latest_report)
        return {
            **existing,
            "retrying": False,
            "retry_completed": True,
            "report": report,
        }
    return {**existing, "report": latest_report}


def _enrich_automation_queue_reports(payload):
    if not isinstance(payload, dict):
        return payload
    shipping_history = None
    for task in payload.get("tasks") or []:
        if not isinstance(task, dict):
            continue
        # Serialized Communications entries no longer contain their callable;
        # retain the retry decision made from the actual queue task.
        task["retryable"] = task.get("retryable", _automation_queue_task_is_retryable_order(task))
        task_type = task.get("task_type")
        if task_type == "crm.shipping_bypasser" and task.get("status") == "failed":
            context = task.get("result_context") or {}
            report = context.get("report")
            if not isinstance(report, dict) or report.get("order_details") or not task.get("order_id"):
                continue
            if shipping_history is None:
                shipping_history = load_crm_state()["run_history"]
            rows = _saved_shipping_bypasser_report_rows(task, shipping_history)
            if rows:
                task["result_context"] = {**context, "report": {**report, "order_details": rows}}
            continue
        if task_type != "crm.mass_emailer":
            continue
        context = dict(task.get("result_context") or {})
        if not isinstance(context.get("report"), dict) or not context.get("report", {}).get("order_details"):
            report = _sheet_scanner_queue_report_for_task(task)
            if report:
                context["report"] = report
        task["result_context"] = context
    return payload


def _saved_shipping_bypasser_report_rows(task, history):
    """Recover legacy empty reports only from the corresponding local run."""
    started = _automation_queue_parse_datetime(task.get("started_at"))
    completed = _automation_queue_parse_datetime(task.get("completed_at"))
    if not started or not completed or task.get("restart_interrupted"):
        return []
    matches = []
    for entry in history:
        if entry.get("automation_key") != "shipping_bypasser" or entry.get("order_ids") != [task["order_id"]]:
            continue
        timestamp = _automation_queue_parse_datetime(entry.get("timestamp"))
        if timestamp and started <= timestamp <= completed:
            matches.append(entry)
    if len(matches) != 1:
        return []
    return [row for row in matches[0]["order_results"] if row.get("order_id") == task["order_id"]]


def _concise_automation_failure_message(task, message=""):
    """Return a short causal queue message while detailed errors stay in View Errors."""
    context = (task or {}).get("result_context") if isinstance((task or {}).get("result_context"), dict) else {}
    report = context.get("report") if isinstance(context.get("report"), dict) else {}
    task_type = str((task or {}).get("task_type") or "").strip().lower()
    details = report.get("order_details") if isinstance(report.get("order_details"), list) else []
    if task_type == "crm.processing":
        # Main Automation stores failures one level deeper than single-worker
        # queue entries. Flatten those rows so the queue summary uses the cause
        # that is already persisted in View Errors instead of claiming it was
        # not recorded.
        details = []
        step_results = report.get("step_results") if isinstance(report.get("step_results"), list) else []
        failed_steps = [step for step in step_results if isinstance(step, dict) and not step.get("success")]
        if len(failed_steps) == 1:
            step = failed_steps[0]
            if step.get("key") == "address_validator_batch" and str(step.get("message") or "").startswith("Processed "):
                total = max(0, int(_safe_float(step.get("order_count"), 0)))
                succeeded = max(0, int(_safe_float(step.get("successful_order_count"), 0)))
                errors = max(0, int(_safe_float(step.get("error_count"), 0)))
                if errors and total == succeeded + errors:
                    # An order timeout is a review item in a completed batch,
                    # not evidence that the entire automation timed out.
                    return f"Validator finished: {succeeded} succeeded; {errors} need review."
        for step_result in step_results:
            if not isinstance(step_result, dict):
                continue
            step_errors = step_result.get("errors") if isinstance(step_result.get("errors"), list) else []
            details.extend(error for error in step_errors if isinstance(error, dict))
            if (
                not step_errors
                and not bool(step_result.get("success"))
                and str(step_result.get("message") or "").strip()
            ):
                details.append(
                    {
                        "success": False,
                        "status": "Needs attention",
                        "message": str(step_result.get("message") or "").strip(),
                    }
                )
    if task_type in {"crm.stock_issue_extension", "crm.stock_issue_color", "crm.stock_issue_size"}:
        suggestion_type = "color" if task_type == "crm.stock_issue_color" else "size" if task_type == "crm.stock_issue_size" else ""
        context_key = f"stock_issue_{suggestion_type}" if suggestion_type else "stock_issue_extension"
        workflow_label = f"Stock Issue - Suggest Different {suggestion_type.title()}" if suggestion_type else "Stock Issue - Extension Required"
        stock_payload = context.get(context_key)
        if isinstance(stock_payload, dict) and stock_payload:
            return _stock_issue_extension_failure_message(stock_payload, message, workflow_label)
        for row in details:
            if isinstance(row, dict) and not bool(row.get("success")) and str(row.get("message") or "").strip():
                return str(row.get("message")).strip()
        return _stock_issue_extension_failure_message({}, message, workflow_label)
    evidence = [str(message or "")]
    for row in details:
        if not isinstance(row, dict) or bool(row.get("success")):
            continue
        evidence.extend((str(row.get("outcome") or ""), str(row.get("message") or ""), str(row.get("status") or "")))
    text = " ".join(evidence).lower()
    causal_messages = (
        (
            ("outside limit cancel template was not selectable", "could not select outside limit cancel template", "[auto] outside limit cancel"),
            "Salesforce template selection failed: [AUTO] Outside Limit Cancel.",
        ),
        (("sanmar_color_not_found", "color could not be selected", "color mismatch", "selected color"), "Stock color mismatch detected."),
        (("sanmar_product_not_found", "product could not be found"), "Stock product not found."),
        (("no_single_warehouse", "no available inventory", "insufficient stock", "out of stock"), "Required stock is unavailable."),
        (("sanmar_cart_not_empty", "shopping box already has items"), "SanMar cart needs review."),
        (("sanmar_inventory_missing", "inventory table was not found"), "SanMar inventory could not be read."),
        (("eta_after_due_date", "not before the crm due date"), "Stock would arrive too late."),
        (("crm_data_missing", "crm_product_data_missing", "crm_quantities_missing"), "CRM order data is incomplete."),
        (("address validation", "postal code", "zip code"), "Address validation failed."),
        (("separator", "separation"), "Product separation failed."),
        (("split", "division"), "Order split failed."),
        (("stale element reference", "staleelementreferenceexception", "inputs kept changing", "email links kept changing"), "Page changed during automation."),
        (("email verification", "login", "authentication", "challenge"), "Login verification is required."),
        (("manual order", "recording_crm"), "CRM stock recording failed."),
        (("shipping is too expensive", "shipment cost", "shipping cost"), "Shipping cost exceeds the limit."),
        (("timed out", "timeout"), "Automation timed out."),
        (("browser session", "webdriver", "chrome failed"), "Browser session failed."),
    )
    for needles, concise in causal_messages:
        if any(needle in text for needle in needles):
            return concise

    # Do not hide a useful worker exception behind a generic queue label. Prefer
    # the per-order cause, then the top-level cause, while rejecting aggregate
    # summaries such as "1 order needs attention".
    candidates = [
        str(row.get("message") or "").strip()
        for row in details
        if isinstance(row, dict) and not bool(row.get("success"))
    ]
    candidates.append(str(message or "").strip())
    generic_patterns = (
        r"\bneeds? attention\b",
        r"^(?:automation|order|task|run|processing|sheets scanner) (?:failed|error)\.?$",
        r"^(?:failed|error)\.?$",
    )
    for candidate in candidates:
        if not candidate or any(re.search(pattern, candidate, re.IGNORECASE) for pattern in generic_patterns):
            continue
        candidate = re.sub(
            r"^(?:sheet scanner order|automation|order|task|run) failed:\s*",
            "",
            candidate,
            flags=re.IGNORECASE,
        ).strip()
        if candidate:
            return candidate
    return "Failure reason was not recorded."


def _automation_runtime_display_message(task_type, ok, message, payload=None):
    if ok:
        return str(message)
    payload = payload if isinstance(payload, dict) else {}
    if task_type == "crm.address_validator" and payload.get("action") == "validate_batch" and payload.get("resolution") == "batch":
        return str(message)
    if task_type == "crm.shipping_bypasser":
        details = _build_crm_shipping_bypasser_order_results(payload)
    elif task_type == "crm.order_goods":
        details = _build_crm_order_goods_order_results(payload)
    elif task_type == "crm.product_separator":
        details = _build_crm_product_separator_order_results(payload)
    elif task_type == "crm.push_back":
        details = _build_crm_push_back_order_results(payload)
    elif task_type == "crm.address_validator":
        details = _extract_crm_address_report(payload)
    elif task_type == "crm.auto_splitter":
        details = payload.get("order_results") if isinstance(payload.get("order_results"), list) else []
    else:
        details = payload.get("order_details") if isinstance(payload.get("order_details"), list) else []
    return _concise_automation_failure_message(
        {
            "task_type": task_type,
            "result_context": {"report": {"order_details": details}},
        },
        message,
    )


_RETRYABLE_SINGLE_ORDER_TASK_TYPES = frozenset(
    {
        "crm.address_validator",
        "crm.auto_splitter",
        "crm.extension_order",
        "crm.order_goods",
        "crm.product_separator",
        "crm.push_back",
        "crm.sheet_scanner_order",
        "crm.shipping_bypasser",
        "crm.reorder",
        "crm.sleeve_prints",
        "crm.stock_issue_color",
        "crm.stock_issue_extension",
        "crm.stock_issue_size",
        "crm.stock_issue_item",
        "crm.stock_swap",
        "crm.stock_issue_reachout",
    }
)
_QUEUE_ORDER_LABEL_RE = re.compile(r"\border\s+\d{7}\b", re.IGNORECASE)


_AUTOMATION_QUEUE_STATE_FIELDS = frozenset("""
    id label category details status queue_mode idle_reason next_run_at
    repeat_interval_minutes scheduled_for automation_signature advanced_summary
    run_count run_history activated_at started_at completed_at duration_seconds
    message success cancel_requested requested_client_os task_type task_arguments
    result_context execution_descriptor restart_interrupted restore_error worker_slot
""".split())


def _persist_automation_queue_locked():
    """Checkpoint under the queue lock, excluding callables and live status."""
    global automation_queue_persistence_error
    if not automation_queue_persistence_enabled:
        return True
    document = {
        "version": 1,
        "tasks": [
            {key: value for key, value in task.items() if key in _AUTOMATION_QUEUE_STATE_FIELDS}
            for task in automation_queue_tasks
        ],
    }
    try:
        _write_json_file_atomic(AUTOMATION_QUEUE_STATE_FILE, document)
    except (OSError, TypeError, ValueError):
        automation_queue_persistence_error = "Could not save the queue locally. Check disk space and file access before restarting."
        logger.exception("Could not checkpoint the local automation queue")
        return False
    automation_queue_persistence_error = None
    return True


def _restore_automation_queue_callables(task):
    """Rebuild only known local runners; never deserialize executable code."""
    arguments = dict(task["task_arguments"])
    runners = {
        "communications.paycom_clock": (run_clock, None),
        "communications.slack": (run_slack, None),
        "communications.slack_lunch": (start_slack_lunch_break, None),
        "communications.work": (run_work, None),
        "communications.work_sync": (run_work_sync, None),
        "communications.automatic_work_out": (_run_automatic_work_clock_out_queued, None),
        "communications.slack_lunch_return": (_run_slack_lunch_return_queued, None),
        "communications.work_hours_target": (
            lambda scope, target_hours, expected_clock_in_at: run_work(
                "out", automatic=False, expected_clock_in_at=expected_clock_in_at
            ), None,
        ),
        "development.test_suite": (lambda selected_tests: run_automation_test_suite(selected_tests)[:2], None),
        "system.power": (_run_system_power_task, None),
        "crm.stock_unlocker": (run_crm_run_queued, get_crm_status_payload),
        "crm.address_validator": (run_crm_address_run_queued, get_crm_address_status_payload),
        "crm.product_separator": (run_crm_product_separator_run_queued, get_crm_product_separator_status_payload),
        "crm.order_goods": (run_crm_order_goods_run_queued, get_crm_order_goods_status_payload),
        "crm.shipping_bypasser": (run_crm_shipping_bypasser_run_queued, get_crm_shipping_bypasser_status_payload),
        "crm.reorder": (run_crm_reorder_order_queued, get_crm_reorder_status_payload),
        "crm.reorder_batch": (run_crm_reorder_batch_queued, get_crm_reorder_status_payload),
        "crm.push_back": (run_crm_push_back_run_queued, get_crm_push_back_status_payload),
        "crm.auto_splitter": (run_crm_auto_splitter_run_queued, get_crm_auto_splitter_status_payload),
        "crm.mass_emailer": (run_crm_mass_emailer_run_queued, get_crm_mass_emailer_status_payload),
        "crm.processing": (run_crm_processing_run_queued, get_crm_processing_status_payload),
        "crm.extension_order": (run_crm_extension_order_run_queued, get_crm_extension_order_status_payload),
        "crm.sheet_scanner_order": (run_crm_sheet_scanner_order_queued, get_crm_mass_emailer_status_payload),
    }
    descriptor = task.get("execution_descriptor")
    if descriptor:
        if not isinstance(descriptor, dict) or descriptor.get("kind") != "crm.extension_manual":
            raise ValueError("Unknown queue execution descriptor")
        arguments = dict(descriptor.get("arguments") or {})
        automation = CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS.get(arguments.get("automation_key"))
        if not automation or automation["task_type"] != task.get("task_type"):
            raise ValueError("Unknown extension automation")
        saved_order_id = task["task_arguments"].get("order_id") or task["task_arguments"].get("order_target")
        if not _normalize_crm_single_order_id(arguments.get("order_id")) or arguments.get("order_id") != saved_order_id:
            raise ValueError("Extension order scope is unavailable")
        runner, status_fn = run_crm_extension_manual_order_run_queued, get_crm_extension_order_status_payload
    else:
        runner, status_fn = runners[task.get("task_type")]
    inspect.signature(runner).bind(**arguments)
    return partial(runner, **arguments), status_fn


def restore_automation_queue():
    """Restore once after singleton acquisition and Safe Sync, before workers."""
    global automation_queue_persistence_enabled, automation_queue_current_task_id
    with automation_queue_condition:
        if automation_queue_persistence_enabled:
            return len(automation_queue_tasks)
        try:
            with open(AUTOMATION_QUEUE_STATE_FILE, "r", encoding="utf-8") as handle:
                document = json.load(handle)
        except FileNotFoundError:
            document = {"version": 1, "tasks": []}
        except (OSError, ValueError) as exc:
            raise RuntimeError("Could not load the saved automation queue; the state file has been preserved for recovery.") from exc
        if not isinstance(document, dict) or document.get("version") != 1 or not isinstance(document.get("tasks"), list):
            raise RuntimeError("Unsupported saved automation queue; the state file has been preserved for recovery.")
        restored = []
        seen_ids = set()
        for saved in document["tasks"]:
            if (
                not isinstance(saved, dict)
                or not isinstance(saved.get("id"), str) or not saved["id"] or saved["id"] in seen_ids
                or saved.get("status") not in {"queued", "idle", "running", "completed", "failed", "canceled"}
                or not isinstance(saved.get("task_arguments"), dict)
                # Tasks without extra result details are checkpointed as null.
                or (saved.get("result_context") is not None and not isinstance(saved["result_context"], dict))
                or not isinstance(saved.get("run_history", []), list)
            ):
                raise RuntimeError("Invalid saved automation queue; the state file has been preserved for recovery.")
            task = {key: value for key, value in saved.items() if key in _AUTOMATION_QUEUE_STATE_FIELDS}
            seen_ids.add(task["id"])
            task["fn"], task["status_fn"] = None, None
            try:
                task["fn"], task["status_fn"] = _restore_automation_queue_callables(task)
            except (KeyError, TypeError, ValueError):
                task["restore_error"] = "The saved task cannot be restored safely. Review its original request before queuing it again."
            if task["status"] == "running":
                task["restart_interrupted"] = True
                previous_message = str(task.get("message") or "")
                task["message"] = f"Interrupted by server restart. Review the previous run before retrying. {previous_message}".strip()
                task["status"] = "canceled" if task.get("cancel_requested") else "failed"
                task["success"] = False
                task["completed_at"] = _automation_queue_now_iso()
                task["duration_seconds"] = _automation_queue_duration_seconds(task)
                task["idle_reason"] = None
                task["next_run_at"] = None
                task["cancel_requested"] = False
            elif task["status"] in {"queued", "idle"} and task.get("restore_error"):
                task["status"] = "failed"
                task["success"] = False
                task["message"] = task["restore_error"]
                task["completed_at"] = _automation_queue_now_iso()
            restored.append(task)
        automation_queue_tasks[:] = restored
        automation_queue_current_task_id = None
        automation_queue_persistence_enabled = True
        if not _persist_automation_queue_locked():
            raise RuntimeError(automation_queue_persistence_error)
        return len(restored)


def _automation_queue_result_requires_review(task, message):
    text = str(message or "").lower()
    if task.get("restart_interrupted") and str(task.get("task_type") or "").startswith("communications."):
        return True
    return "slack delivery unconfirmed" in text or (
        str(task.get("task_type") or "").lower() == "communications.work" and any(marker in text for marker in (
            "paycom punch was recorded", "work clock-in completed", "work clock-out completed",
        ))
    )


def _automation_queue_task_is_retryable_order(task):
    """Allow safe retries for unfinished communications and targeted CRM work."""
    if not isinstance(task, dict):
        return False
    if task.get("restore_error"):
        return False
    if str(task.get("status") or "").strip().lower() not in {"failed", "canceled"}:
        return False
    task_type = str(task.get("task_type") or "").strip().lower()
    # Communications tasks are single, user-initiated actions.  Retrying a
    # failed or canceled one uses the original or restored callable and puts it
    # back into the same queue, just like the Processing retry control.
    if task_type.startswith("communications."):
        if _automation_queue_result_requires_review(task, task.get("message")):
            return False
        return callable(task.get("fn"))
    if str(task.get("queue_mode") or "normal").strip().lower() != "normal":
        return False
    if task_type == "crm.processing":
        context = task.get("result_context") if isinstance(task.get("result_context"), dict) else {}
        return bool(_crm_processing_retry_plan(context.get("report")))
    if task_type == "crm.reorder_batch":
        try:
            normalize_custom_crm_order_ids((task.get("task_arguments") or {}).get("order_ids"))
            return True
        except ValueError:
            return False
    if task_type not in _RETRYABLE_SINGLE_ORDER_TASK_TYPES:
        return False
    arguments = task.get("task_arguments") or task.get("arguments")
    if isinstance(arguments, dict):
        order_id = arguments.get("order_id") or arguments.get("order_target")
        if re.fullmatch(r"\d{7}", str(order_id or "").strip()):
            return True
    searchable = " ".join(str(task.get(key) or "") for key in ("label", "details"))
    return bool(_QUEUE_ORDER_LABEL_RE.search(searchable))


def _automation_queue_order_id(task):
    descriptor = task.get("execution_descriptor") or {}
    arguments = descriptor.get("arguments") if isinstance(descriptor, dict) else None
    arguments = arguments if isinstance(arguments, dict) else task.get("task_arguments") or {}
    order_id = str(arguments.get("order_id") or arguments.get("order_target") or "")
    return order_id if re.fullmatch(r"\d{7}", order_id) else None


def _automation_queue_task_payload(task):
    next_run_at = task.get("next_run_at")
    run_history = task.get("run_history") if isinstance(task.get("run_history"), list) else []
    live_status = _automation_queue_live_status(task)
    message = task.get("message")
    if live_status and live_status.get("message"):
        message = live_status.get("message")
    if str(task.get("status") or "").strip().lower() == "failed" and task.get("task_type") != "crm.reorder_batch":
        message = _concise_automation_failure_message(task, message)
    payload = {
        "id": task.get("id"),
        "label": task.get("label"),
        "category": task.get("category"),
        "details": task.get("details"),
        "status": task.get("status"),
        "queue_mode": task.get("queue_mode"),
        "idle_reason": task.get("idle_reason"),
        "next_run_at": next_run_at,
        "next_run_seconds": _automation_queue_seconds_until(next_run_at),
        "repeat_interval_minutes": task.get("repeat_interval_minutes"),
        "scheduled_for": task.get("scheduled_for"),
        "automation_signature": task.get("automation_signature"),
        "advanced_summary": task.get("advanced_summary"),
        "run_count": task.get("run_count"),
        "run_history": run_history[:50],
        "activated_at": task.get("activated_at"),
        "started_at": task.get("started_at"),
        "completed_at": task.get("completed_at"),
        "duration_seconds": task.get("duration_seconds"),
        "message": message,
        "success": task.get("success"),
        "cancel_requested": bool(task.get("cancel_requested")),
        "position": task.get("position"),
        "task_type": task.get("task_type"),
        "order_id": _automation_queue_order_id(task),
        "worker_slot": task.get("worker_slot"),
        "result_context": dict(task.get("result_context") or {}),
        "restart_interrupted": bool(task.get("restart_interrupted")),
        "restore_error": task.get("restore_error"),
        "retryable": _automation_queue_task_is_retryable_order(task),
    }
    if task.get("task_type") == "crm.reorder_batch":
        context = payload["result_context"]
        if not context.get("report"):
            ids = (task.get("task_arguments") or {}).get("order_ids") or []
            context["report"] = _crm_reorder_batch_report([
                _crm_reorder_waiting_result(order_id) for order_id in ids
            ])
        if task.get("status") in {"failed", "canceled"}:
            rows = [dict(row) for row in context["report"].get("order_details", [])]
            for row in rows:
                if row.get("success") is None:
                    interrupted = row.get("status") == "Running"
                    row.update(success=False, status="Needs review" if interrupted else "Not run",
                               message="Interrupted during this order. Review its cart and receipt before Retry." if interrupted else "Batch stopped before this order ran.")
            context["report"] = _crm_reorder_batch_report(rows)
    if live_status:
        payload["live_status"] = live_status
        if live_status.get("progress"):
            payload["progress"] = live_status.get("progress")
    payload.update(_automation_client_visual(task.get("requested_client_os")))
    return payload


def _automation_queue_duration_seconds(task):
    try:
        started_at = task.get("started_at")
        completed_at = task.get("completed_at")
        if not started_at or not completed_at:
            return None
        start_dt = datetime.fromisoformat(str(started_at))
        end_dt = datetime.fromisoformat(str(completed_at))
        return round(max(0.0, (end_dt - start_dt).total_seconds()), 1)
    except Exception:
        return None


def _automation_queue_snapshot_locked():
    running_tasks = []
    queued = []
    idle = []
    history = []
    for task in automation_queue_tasks:
        payload = _automation_queue_task_payload(task)
        if task.get("status") == "running":
            running_tasks.append(payload)
        elif task.get("status") == "queued":
            queued.append(payload)
        elif task.get("status") == "idle":
            idle.append(payload)
        else:
            history.append(payload)
    for index, task in enumerate(queued, start=1):
        task["position"] = index
    for index, task in enumerate(idle, start=1):
        task["position"] = len(queued) + index
    return {
        "success": True,
        "running": running_tasks[0] if running_tasks else None,
        "running_tasks": running_tasks,
        "queued": queued,
        "idle": idle,
        "history": history,
        "tasks": running_tasks + queued + idle + history,
        "queued_count": len(queued),
        "idle_count": len(idle),
        "running_count": len(running_tasks),
    }


def get_automation_queue_payload():
    with automation_queue_lock:
        payload = _enrich_automation_queue_reports(_automation_queue_snapshot_locked())
        payload["mode"] = "local"
        payload["persistence_error"] = automation_queue_persistence_error
        payload["parallel_worker_limit"] = _saved_crm_automation_parallel_workers(default=1)
        return payload


def _automation_queue_coerce_result(result):
    if isinstance(result, tuple):
        if len(result) >= 2:
            return bool(result[0]), str(result[1])
        if len(result) == 1:
            return bool(result[0]), str(result[0])
    if isinstance(result, dict):
        return bool(result.get("success")), str(result.get("message") or "Task finished.")
    if result is None:
        return True, "Task finished."
    return bool(result), str(result)


def _automation_queue_promote_due_idle_locked():
    now = datetime.now()
    promoted = []
    for task in automation_queue_tasks:
        if task.get("status") != "idle" or task.get("cancel_requested"):
            continue
        due_at = _automation_queue_parse_datetime(task.get("next_run_at"))
        if due_at and due_at <= now:
            task["status"] = "queued"
            task["idle_reason"] = None
            task["message"] = "Waiting in queue."
            task["activated_at"] = _automation_queue_now_iso()
            promoted.append(task)
    if promoted:
        promoted_ids = {task.get("id") for task in promoted}
        automation_queue_tasks[:] = [
            task for task in automation_queue_tasks
            if task.get("id") not in promoted_ids
        ] + promoted
    return promoted


def _automation_queue_next_idle_wait_seconds_locked():
    due_times = []
    now = datetime.now()
    for task in automation_queue_tasks:
        if task.get("status") != "idle" or task.get("cancel_requested"):
            continue
        due_at = _automation_queue_parse_datetime(task.get("next_run_at"))
        if due_at:
            due_times.append(max(0.0, (due_at - now).total_seconds()))
    if not due_times:
        return None
    return max(0.5, min(30.0, min(due_times)))


def _automation_queue_append_run_history(task, ok, message, started_at, completed_at, duration_seconds):
    if str(task.get("queue_mode") or "").strip().lower() != "repeat":
        return
    history = task.get("run_history") if isinstance(task.get("run_history"), list) else []
    history.insert(
        0,
        {
            "run_number": max(1, int(_safe_float(task.get("run_count"), 0))),
            "started_at": started_at,
            "completed_at": completed_at,
            "duration_seconds": duration_seconds,
            "success": bool(ok),
            "message": str(message),
            "details": task.get("details"),
            "automation_signature": task.get("automation_signature"),
            "advanced_summary": task.get("advanced_summary"),
        },
    )
    task["run_history"] = history[:50]


def _normalize_automation_repeat_interval_minutes(value, default=5):
    number = _safe_float(value, default)
    if not math.isfinite(number):
        number = float(default)
    return max(0, int(number))


def _start_automation_queue_task_locked(task, worker_slot=None):
    global automation_queue_current_task_id
    before_start = dict(task)
    task.update(status="running", started_at=_automation_queue_now_iso(), completed_at=None,
                run_count=max(0, int(_safe_float(task.get("run_count"), 0))) + 1,
                message=f"Starting {task.get('label') or 'queued task'}.")
    task.pop("worker_result_payload", None)
    task.pop("worker_status_file", None)
    if worker_slot:
        task["worker_slot"] = worker_slot
    else:
        task.pop("worker_slot", None)
    # Checkpoint before submission: an interrupted action is never replayed.
    if not _persist_automation_queue_locked():
        task.clear()
        task.update(before_start)
        return False
    if not automation_queue_current_task_id:
        automation_queue_current_task_id = task["id"]
    return True


def _finish_automation_queue_task(next_task, ok, message, *, worker_result_payload=None):
    global automation_queue_current_task_id
    with automation_queue_condition:
        task = next((item for item in automation_queue_tasks if item.get("id") == next_task.get("id")), None)
        canceled = bool(task and task.get("cancel_requested"))
        if task:
            started_at = task.get("started_at")
            completed_at = _automation_queue_now_iso()
            task.update(completed_at=completed_at, success=bool(ok), message=str(message))
            task["duration_seconds"] = _automation_queue_duration_seconds(task)
            if worker_result_payload is not None:
                task["worker_result_payload"] = worker_result_payload
            try:
                task["result_context"] = _automation_queue_result_context(task, ok, message)
            except Exception:
                logger.exception("Could not build the queue report")
                task["result_context"] = {"report": {"success": bool(ok), "message": str(message)}}
            if task.get("worker_slot"):
                context = task.get("result_context") or {}
                report = context.setdefault("report", {"success": bool(ok), "message": str(message)})
                if not report.get("order_details"):
                    report["order_details"] = [{"order_id": _automation_queue_order_id(task), "success": bool(ok),
                                               "status": "Success" if ok else "Failed", "message": str(message)}]
                task["result_context"] = context
            task.pop("worker_result_payload", None)
            task.pop("worker_status_file", None)
            _automation_queue_append_run_history(task, ok, message, started_at, completed_at, task["duration_seconds"])
            if canceled:
                task.update(status="canceled", success=False, cancel_requested=False)
            elif str(task.get("queue_mode") or "").strip().lower() == "repeat" and not (
                not ok and _automation_queue_result_requires_review(task, message)
            ):
                interval_minutes = _normalize_automation_repeat_interval_minutes(task.get("repeat_interval_minutes"))
                now = datetime.now()
                next_run_at = now + timedelta(minutes=interval_minutes)
                anchor = _automation_queue_parse_datetime(task.get("scheduled_for"))
                if anchor and interval_minutes > 0:
                    interval = timedelta(minutes=interval_minutes)
                    next_run_at = anchor + (max(0, (now - anchor) // interval) + 1) * interval
                task.update(status="idle", idle_reason="repeat_wait", next_run_at=next_run_at.isoformat(),
                            started_at=None, completed_at=None)
                task["message"] = _automation_queue_idle_message(task)
            else:
                task["status"] = "completed" if ok else "failed"
        automation_queue_current_task_id = next((item["id"] for item in automation_queue_tasks if item.get("status") == "running"), None)
        _persist_automation_queue_locked()
        automation_queue_condition.notify_all()
    log_automation_event("automation.queue", "CANCELED" if canceled else ("COMPLETED" if ok else "FAILED"),
                         f"{next_task.get('label')}: {message}", source="server.py")


def _queue_order_profiles(request_data, slot):
    if WORKERS_DIR not in sys.path:
        sys.path.insert(0, WORKERS_DIR)
    from crm_validate_address import _clone_profile_for_worker, _worker_profile_path
    scanner = request_data["automation_key"] in SCANNER_WORKFLOWS
    base = getattr(config_module, "PROCESSOR_PROFILE_DIR" if scanner else "CRM_PROFILE_DIR")
    base = resolve_existing_automation_profile_path(os.path.join(SCRIPT_DIR, base))
    # CRM-only slots start with the current connection login. Scanner slots
    # retain their own authenticated Salesforce session and setup ownership.
    _root, crm_profile = _clone_profile_for_worker(base, f"queue_{slot}", worker_slot=slot,
                                                  pool_name="sheet_scanner_crm" if scanner else "queue_crm",
                                                  rebuild=not scanner)
    slack_base = resolve_existing_automation_profile_path(os.path.join(SCRIPT_DIR, "slack_chrome_profile"))
    slack_pool = "sheet_scanner_slack" if scanner else "queue_slack"
    slack_profile = _worker_profile_path(slack_pool, slot)
    if os.path.isdir(slack_base):
        _root, slack_profile = _clone_profile_for_worker(slack_base, f"queue_slack_{slot}",
                                                       worker_slot=slot, pool_name=slack_pool)
    return crm_profile, slack_profile


def _persist_queue_order_result(task, request_data, ok, message, payload):
    automation = request_data["automation_key"]
    dry_run = bool(request_data.get("dry_run"))
    if automation in SCANNER_WORKFLOWS:
        _persist_crm_mass_emailer_run_result(ok, message, payload, dry_run=dry_run)
    elif automation == "address_validator":
        _persist_crm_address_run_result(ok, message, payload, request_data["order_id"],
                                       request_data.get("shipping_filter") or "free", dry_run=dry_run)
    else:
        persist = {"product_separator": _persist_crm_product_separator_run_result,
                   "order_goods": _persist_crm_order_goods_run_result,
                   "push_back": _persist_crm_push_back_run_result}[automation]
        persist(ok, message, payload, dry_run=dry_run)


def _run_queue_order_worker(task, request_data, slot):
    """The pool owns crm_lock; each subprocess owns its profiles and handoff files."""
    started = time.monotonic()
    stem = f"queue_{uuid.uuid4().hex}"
    result_path = result_file(f"{stem}.json")
    helper_path = result_file(f"{stem}_helper.json")
    status_path = state_file(f"{stem}_status.json")
    ok, message, payload = False, "Order worker did not run.", {}
    with automation_queue_condition:
        task["worker_status_file"] = status_path
    try:
        log_automation_event("automation.queue", "STARTED", str(task.get("label")), source="server.py")
        crm_profile, slack_profile = _queue_order_profiles(request_data, slot)
        def run_worker():
            return _run_script(
                CRM_QUEUE_ORDER_SCRIPT,
                ["--request-json", json.dumps(request_data), "--profile-dir", crm_profile, "--result-file", result_path],
                f"QueueWorker{slot}_{request_data['order_id']}", timeout=CRM_MASS_EMAILER_TIMEOUT_SECONDS,
                require_result=True, result_path=result_path, status_path=status_path, task_id=task["id"],
                stop_requested_after=datetime.fromisoformat(task["started_at"]).timestamp(),
                env_overrides={"SLACK_PROFILE_DIR": slack_profile, "SALESFORCE_WORKER_SLOT": str(slot),
                               "SALESFORCE_INTERACTIVE_VERIFICATION": "1",
                               "SALESFORCE_VERIFICATION_ORDER_ID": request_data["order_id"],
                               "AUTOMATION_RESULT_FILE": helper_path},
            )
        ok, message, payload = run_worker()
        if request_data["automation_key"] == "product_separator" and _crm_product_separator_payload_retryable(ok, message, payload):
            first_message = str(message)
            ok, message, payload = run_worker()
            payload.update(retried_after_transient_error=True, first_attempt_message=first_message)
        ok, message, payload = _report_salesforce_email_result(ok, message, payload)
    except Exception as exc:
        logger.exception("Queue order worker failed")
        message = str(exc)
    finally:
        payload = dict(payload or {})
        payload.setdefault("order_id", request_data["order_id"])
        payload.setdefault("duration_seconds", round(time.monotonic() - started, 2))
        payload.update(success=bool(ok), message=str(message))
        try:
            _persist_queue_order_result(task, request_data, ok, message, payload)
        except Exception:
            logger.exception("Could not update order workflow history; retaining the queue result")
        with automation_queue_condition:
            task["worker_result_payload"] = payload
        _finish_automation_queue_task(task, ok, message)
        for path in (() if automation_queue_persistence_error else (result_path, helper_path, status_path)):
            try:
                os.remove(path)
            except OSError:
                pass


def _run_automation_queue_order_pool():
    """Continuously fill slots from the queue head, stopping at every barrier."""
    if not crm_lock.acquire(blocking=False):
        with automation_queue_condition:
            automation_queue_condition.wait(timeout=0.25)
        return
    active = {}
    started_at = time.time()
    try:
        with ThreadPoolExecutor(max_workers=CRM_SHARED_MAX_PARALLEL_WORKERS) as executor:
            while True:
                with automation_queue_condition:
                    for slot, (future, _order_id, task) in list(active.items()):
                        if not future.done():
                            continue
                        try:
                            future.result()
                        except Exception as exc:
                            logger.exception("Queue worker exited unexpectedly")
                            if task.get("status") == "running":
                                task["worker_result_payload"] = {"order_id": _automation_queue_order_id(task), "success": False, "message": str(exc)}
                                _finish_automation_queue_task(task, False, str(exc))
                        del active[slot]
                    _automation_queue_promote_due_idle_locked()
                    limit = _saved_crm_automation_parallel_workers(default=1)
                    next_task = next((task for task in automation_queue_tasks if task.get("status") == "queued"), None)
                    request_data = parallel_order_request(next_task) if next_task else None
                    free_slot = next((slot for slot in range(1, limit + 1) if slot not in active), None)
                    allowed = (not _automation_version_block_reason() and not automation_queue_persistence_error
                               and not _automation_stop_is_blocking() and not _automation_stop_requested_since(started_at))
                    if (allowed and request_data and free_slot and len(active) < limit
                            and request_data["order_id"] not in {item[1] for item in active.values()}):
                        if _start_automation_queue_task_locked(next_task, free_slot):
                            future = executor.submit(_run_queue_order_worker, next_task, request_data, free_slot)
                            active[free_slot] = (future, request_data["order_id"], next_task)
                            continue
                    if not active:
                        return
                    automation_queue_condition.wait(timeout=0.2)
    finally:
        crm_lock.release()


def _automation_queue_worker_loop():
    while True:
        with automation_queue_condition:
            while True:
                if _automation_version_block_reason() or (
                    automation_queue_persistence_error and not _persist_automation_queue_locked()
                ):
                    automation_queue_condition.wait(timeout=5.0)
                    continue
                _automation_queue_promote_due_idle_locked()
                next_task = next((task for task in automation_queue_tasks if task.get("status") == "queued"), None)
                if next_task:
                    break
                automation_queue_condition.wait(timeout=_automation_queue_next_idle_wait_seconds_locked())
            parallel = parallel_order_request(next_task) is not None
            if not parallel and not _start_automation_queue_task_locked(next_task):
                automation_queue_condition.wait(timeout=5.0)
                continue
        if parallel:
            _run_automation_queue_order_pool()
            continue
        ok, message = False, "Task did not run."
        worker_result_payload = None
        try:
            log_automation_event("automation.queue", "STARTED", str(next_task.get("label") or "Queued task"), source="server.py")
            result = next_task["fn"]()
            ok, message = _automation_queue_coerce_result(result)
            if isinstance(result, tuple) and len(result) >= 3 and isinstance(result[2], dict):
                worker_result_payload = result[2]
        except Exception as exc:
            logger.exception("Queued automation task failed unexpectedly")
            message = str(exc)
        _finish_automation_queue_task(next_task, ok, message, worker_result_payload=worker_result_payload)


def _ensure_automation_queue_worker():
    global automation_queue_worker_started
    with automation_queue_condition:
        if automation_queue_worker_started:
            return
        automation_queue_worker_started = True
        threading.Thread(target=_automation_queue_worker_loop, daemon=True).start()


def enqueue_automation(
    label,
    category,
    fn,
    details=None,
    status_fn=None,
    queue_mode=None,
    repeat_interval_minutes=None,
    scheduled_for=None,
    automation_signature=None,
    advanced_summary=None,
    task_type=None,
    task_arguments=None,
    execution_descriptor=None,
):
    startup_block = _automation_version_block_reason()
    if startup_block:
        return False, f"Safe Sync & Start blocked automation: {startup_block}", None
    if not callable(fn):
        return False, "Queued automation needs a callable task.", None
    mode = str(queue_mode or "normal").strip().lower()
    if mode not in {"normal", "repeat", "scheduled"}:
        mode = "normal"
    interval_minutes = None
    if mode == "repeat":
        interval_minutes = _normalize_automation_repeat_interval_minutes(repeat_interval_minutes)
    scheduled_dt = _automation_queue_parse_datetime(scheduled_for)
    has_schedule = mode == "scheduled" or (mode == "repeat" and scheduled_for is not None)
    if has_schedule and scheduled_dt is None:
        return False, "Scheduled queue task needs a valid time.", None
    if has_schedule and scheduled_dt <= datetime.now():
        return False, "Choose a scheduled time later today. Past times cannot be queued.", None
    _ensure_automation_queue_worker()
    now_iso = _automation_queue_now_iso()
    status = "queued"
    next_run_at = None
    idle_reason = None
    message = "Waiting in queue."
    if has_schedule:
        status = "idle"
        next_run_at = scheduled_dt.isoformat()
        idle_reason = "scheduled_wait"
    task_label = str(label or "Automation Task")
    task = {
        "id": uuid.uuid4().hex,
        "label": task_label,
        "category": str(category or "Automation"),
        "details": str(details or "").strip() or None,
        "status": status,
        "queue_mode": mode,
        "idle_reason": idle_reason,
        "next_run_at": next_run_at,
        "repeat_interval_minutes": interval_minutes,
        "scheduled_for": scheduled_dt.isoformat() if scheduled_dt else None,
        "automation_signature": automation_signature,
        "advanced_summary": advanced_summary,
        "run_count": 0,
        "run_history": [],
        "activated_at": now_iso,
        "started_at": None,
        "completed_at": None,
        "duration_seconds": None,
        "message": message,
        "success": None,
        "cancel_requested": False,
        "requested_client_os": _automation_request_client_os(),
        "task_type": str(task_type or "").strip() or None,
        "task_arguments": dict(task_arguments or {}) if isinstance(task_arguments, dict) else {},
        "execution_descriptor": execution_descriptor,
        "result_context": {},
        "fn": fn,
        "status_fn": status_fn if callable(status_fn) else None,
    }
    if status == "idle":
        task["message"] = _automation_queue_idle_message(task)
    with automation_queue_condition:
        automation_queue_tasks.append(task)
        if not _persist_automation_queue_locked():
            automation_queue_tasks.remove(task)
            return False, automation_queue_persistence_error, None
        automation_queue_condition.notify_all()
        position = sum(1 for item in automation_queue_tasks if item.get("status") == "queued")
        payload = _automation_queue_task_payload(task)
        payload["position"] = position if status == "queued" else None
    if status == "idle":
        msg = f"Queued {task['label']} as idle. {task['message']}"
    else:
        msg = f"Queued {task['label']} at position {position}."
    log_automation_event("automation.queue", "QUEUED", msg, source="server.py")
    return True, msg, payload


def cancel_automation_queue_task(task_id):
    task_id = str(task_id or "").strip()
    if not task_id:
        return False, "Missing queue task ID."
    running_cancel = False
    with automation_queue_condition:
        task = next((item for item in automation_queue_tasks if item.get("id") == task_id), None)
        if not task:
            return False, "Queue task was not found."
        status = task.get("status")
        if status in {"queued", "idle"}:
            task["status"] = "canceled"
            task["success"] = False
            task["cancel_requested"] = False
            task["completed_at"] = _automation_queue_now_iso()
            task["message"] = "Canceled before start."
            if not _persist_automation_queue_locked():
                return False, automation_queue_persistence_error
            automation_queue_condition.notify_all()
            log_automation_event("automation.queue", "CANCELED", f"{task.get('label')} canceled before start.", source="server.py")
            return True, f"Canceled {task.get('label')}."
        if status == "running":
            task["cancel_requested"] = True
            task["message"] = "Cancel requested by user."
            _persist_automation_queue_locked()
            running_cancel = True
        else:
            return False, "Only queued, idle, or running tasks can be canceled."
    if running_cancel:
        if task.get("worker_slot"):
            return _stop_queue_task_processes(task_id)
        ok, msg = force_stop_automation()
        return ok, f"Cancel requested for running task. {msg}"
    return False, "Queue task could not be canceled."


def retry_automation_queue_task(task_id):
    task_id = str(task_id or "").strip()
    if not task_id:
        return False, "Missing queue task ID."
    retry_arguments = {
        "action": "process_queue",
        "dry_run": False,
        "limit": None,
        "retry_errors": True,
    }
    with automation_queue_condition:
        task = next((row for row in automation_queue_tasks if str(row.get("id") or "") == task_id), None)
        if not task:
            return False, "Queue task was not found."
        if task.get("restore_error"):
            return False, task["restore_error"]
        existing_context = dict(task.get("result_context") or {})
        retry_count = max(0, int(_safe_float(existing_context.get("retry_count"), 0))) + 1
        if task.get("status") == "failed" and task.get("task_type") == "crm.mass_emailer" and task.get("label") == "Sheets Scanner":
            original_report = existing_context.get("report") or _sheet_scanner_queue_report_for_task(task)
            if not isinstance(original_report, dict) or not original_report.get("order_details"):
                return False, "The failed Sheets Scanner report is unavailable; retry was not started."
            task["task_arguments"] = dict(retry_arguments)
            task["fn"] = lambda: run_crm_mass_emailer_run_queued(**retry_arguments)
            retry_context = {
                "retry_count": retry_count,
                "retrying": True,
                "retry_completed": False,
                "original_report": original_report,
                "report": original_report,
                "retry_requested_at": _automation_queue_now_iso(),
            }
            success_message = f"Retry {retry_count} queued in the original Sheets Scanner entry."
        elif task.get("task_type") == "crm.reorder_batch":
            if not _automation_queue_task_is_retryable_order(task):
                return False, "Only unfinished Reorder batches with explicit order IDs can be retried."
            report = existing_context.get("report") or {}
            arguments = dict(task.get("task_arguments") or {})
            arguments["previous_results"] = [dict(row) for row in report.get("order_details", []) if isinstance(row, dict)]
            task["task_arguments"] = arguments
            task["fn"] = partial(run_crm_reorder_batch_queued, **arguments)
            retry_context = {
                **existing_context, "retry_count": retry_count, "retrying": True,
                "retry_completed": False, "retry_requested_at": _automation_queue_now_iso(),
            }
            success_message = f"Retry {retry_count} queued in the same Reorder batch; successful orders will be skipped."
        elif task.get("task_type") == "crm.processing":
            original_report = existing_context.get("report") if isinstance(existing_context.get("report"), dict) else {}
            main_retry_plan = _crm_processing_retry_plan(original_report)
            original_arguments = existing_context.get("original_arguments") or task.get("task_arguments")
            if not main_retry_plan or not isinstance(original_arguments, dict):
                return False, "This Main Automation entry has no failed order details available for a safe targeted retry."
            main_retry_arguments = {**original_arguments, "retry_plan": main_retry_plan}
            task["task_arguments"] = main_retry_arguments
            task["fn"] = lambda: run_crm_processing_run_queued(**main_retry_arguments)
            failed_order_tasks = sum(len(order_ids) for order_ids in main_retry_plan.values())
            retry_context = {
                **existing_context,
                "retry_count": retry_count,
                "retrying": True,
                "retry_completed": False,
                "original_report": existing_context.get("original_report") or original_report,
                "report": original_report,
                "retry_plan": main_retry_plan,
                "retry_requested_at": _automation_queue_now_iso(),
            }
            success_message = (
                f"Retry {retry_count} queued in the same Main Automation entry for "
                f"{failed_order_tasks} failed order task(s)."
            )
        else:
            if not _automation_queue_task_is_retryable_order(task):
                return False, "Only canceled or failed Communications tasks and CRM tasks with a safe retry scope can be retried."
            if not callable(task.get("fn")):
                return False, "The original task is no longer available to retry safely."
            retry_context = {
                "retry_count": retry_count,
                "retrying": True,
                "retry_completed": False,
                "previous_result_context": existing_context,
                "retry_requested_at": _automation_queue_now_iso(),
            }
            if str(task.get("task_type") or "").strip().lower().startswith("communications."):
                success_message = f"Retry {retry_count} queued for {task.get('label') or 'the communication task'}."
            else:
                success_message = (
                    f"Retry {retry_count} queued for {task.get('label') or 'the order task'}; "
                    "completed CRM work will be detected and skipped."
                )
        task["status"] = "queued"
        task["success"] = None
        task["cancel_requested"] = False
        task["started_at"] = None
        task["completed_at"] = None
        task["duration_seconds"] = None
        task["idle_reason"] = None
        task["next_run_at"] = None
        if str(task.get("task_type") or "").strip().lower().startswith("communications."):
            # A retry is a fresh, immediate attempt rather than a second pass
            # at the original scheduled time.
            task["queue_mode"] = "normal"
            task["scheduled_for"] = None
            task["advanced_summary"] = None
        task["message"] = "Retry waiting in queue."
        task["activated_at"] = _automation_queue_now_iso()
        task["result_context"] = retry_context
        if not _persist_automation_queue_locked():
            return False, automation_queue_persistence_error
        automation_queue_condition.notify_all()
    return True, success_message


# Backwards-compatible name for callers that imported the original helper.
retry_failed_automation_queue_task = retry_automation_queue_task


def cancel_all_automation_queue_tasks():
    running_cancel = False
    canceled_count = 0
    with automation_queue_condition:
        for task in automation_queue_tasks:
            status = task.get("status")
            if status in {"queued", "idle"}:
                task["status"] = "canceled"
                task["success"] = False
                task["cancel_requested"] = False
                task["completed_at"] = _automation_queue_now_iso()
                task["message"] = "Canceled before start."
                canceled_count += 1
            elif status == "running":
                task["cancel_requested"] = True
                task["message"] = "Cancel requested by user."
                running_cancel = True
        saved = _persist_automation_queue_locked()
        automation_queue_condition.notify_all()
    extra = ""
    if running_cancel:
        _ok, stop_msg = force_stop_automation()
        extra = f" {stop_msg}"
    msg = f"Canceled {canceled_count} queued or idle task{'s' if canceled_count != 1 else ''}."
    if running_cancel:
        msg += extra
    log_automation_event("automation.queue", "CANCELED", msg, source="server.py")
    if not saved:
        return False, automation_queue_persistence_error
    return True, msg


def delete_automation_queue_task(task_id):
    task_id = str(task_id or "").strip()
    if not task_id:
        return False, "Missing queue task ID."
    with automation_queue_condition:
        task = next((item for item in automation_queue_tasks if item.get("id") == task_id), None)
        if not task:
            return False, "Queue task was not found."
        if task.get("status") in {"queued", "running", "idle"}:
            return False, "Only finished or failed tasks can be deleted. Cancel active tasks instead."
        automation_queue_tasks.remove(task)
        if not _persist_automation_queue_locked():
            return False, automation_queue_persistence_error
        automation_queue_condition.notify_all()
    return True, f"Deleted {task.get('label')} from queue activity."


def clear_finished_automation_queue_tasks():
    with automation_queue_condition:
        before = len(automation_queue_tasks)
        automation_queue_tasks[:] = [
            task for task in automation_queue_tasks
            if task.get("status") in {"queued", "running", "idle"}
        ]
        removed = before - len(automation_queue_tasks)
        if not _persist_automation_queue_locked():
            return False, automation_queue_persistence_error
        automation_queue_condition.notify_all()
    return True, f"Cleared {removed} finished queue entr{'y' if removed == 1 else 'ies'}."


def reorder_automation_queue(task_ids):
    desired = [str(value or "").strip() for value in (task_ids if isinstance(task_ids, list) else [])]
    desired = [value for value in desired if value]
    with automation_queue_condition:
        queued = [task for task in automation_queue_tasks if task.get("status") == "queued"]
        queued_by_id = {task.get("id"): task for task in queued}
        reordered = [queued_by_id[task_id] for task_id in desired if task_id in queued_by_id]
        reordered_ids = {task.get("id") for task in reordered}
        reordered.extend([task for task in queued if task.get("id") not in reordered_ids])
        queue_iter = iter(reordered)
        rebuilt = []
        for task in automation_queue_tasks:
            if task.get("status") == "queued":
                rebuilt.append(next(queue_iter))
            else:
                rebuilt.append(task)
        automation_queue_tasks[:] = rebuilt
        if not _persist_automation_queue_locked():
            return False, automation_queue_persistence_error, _automation_queue_snapshot_locked()
        automation_queue_condition.notify_all()
        payload = _automation_queue_snapshot_locked()
    log_automation_event("automation.queue", "REORDERED", "Queued task order updated.", source="server.py")
    return True, "Queue order updated.", payload


def _wait_for_status_completion(status_payload_fn, fallback_message="Queued task started."):
    return _wait_for_queued_run_result(status_payload_fn, fallback_message)[:2]


def _wait_for_queued_run_result(status_payload_fn, fallback_message):
    wait_started_at = time.time()
    while True:
        if _automation_stop_is_blocking() or _automation_stop_requested_since(wait_started_at):
            return False, "Queued task canceled by user.", {}
        payload = status_payload_fn()
        runtime = payload.get("runtime") if isinstance(payload, dict) else {}
        state = payload.get("state") if isinstance(payload, dict) else {}
        if not payload.get("running"):
            success = runtime.get("lastSuccess")
            if success is None and isinstance(state, dict):
                success = state.get("last_run_success")
            message = (
                runtime.get("lastMessage")
                or payload.get("message")
                or (state.get("last_run_message") if isinstance(state, dict) else "")
                or fallback_message
            )
            worker_payload = runtime.get("payload")
            return (
                bool(success) if success is not None else True,
                str(message),
                worker_payload if isinstance(worker_payload, dict) else {},
            )
        time.sleep(1.0)


def _automation_stop_is_blocking():
    with automation_process_lock:
        return time.time() < automation_stop_block_until


def _automation_stop_requested_since(started_at):
    with automation_process_lock:
        return automation_stop_requested_at >= started_at


def _register_automation_process(proc, label, task_id=None):
    if not proc or not getattr(proc, "pid", None):
        return
    with automation_process_lock:
        active_automation_processes[int(proc.pid)] = {"proc": proc, "label": str(label), "task_id": task_id}


def _unregister_automation_process(proc):
    if not proc or not getattr(proc, "pid", None):
        return
    with automation_process_lock:
        active_automation_processes.pop(int(proc.pid), None)


def _consume_force_stopped_pid(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    with automation_process_lock:
        if pid in force_stopped_process_pids:
            force_stopped_process_pids.discard(pid)
            return True
    return False


def _force_stop_message(label):
    return f"{label} force-stopped by user."


def _kill_process_tree(pid):
    if os.name != "nt":
        try:
            import psutil

            parent = psutil.Process(int(pid))
            children = parent.children(recursive=True)
            for process in children:
                process.terminate()
            parent.terminate()
            _gone, alive = psutil.wait_procs(children + [parent], timeout=8)
            for process in alive:
                process.kill()
            return True
        except psutil.NoSuchProcess:
            return True
        except Exception as e:
            logger.warning("Could not force-stop process tree %s: %s", pid, e)
            return False
    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, text=True, timeout=10)
        return True
    except Exception as e:
        logger.warning("Could not force-stop process tree %s: %s", pid, e)
        return False


def _stop_queue_task_processes(task_id):
    """Stop only this order; a cancellation flag also blocks a late launch."""
    with automation_process_lock:
        active_items = [(pid, info) for pid, info in active_automation_processes.items() if info.get("task_id") == task_id]
        force_stopped_process_pids.update(pid for pid, _info in active_items)
    for pid, _info in active_items:
        _kill_process_tree(pid)
    return True, "Cancel requested for this order's worker. Other workers continue."


def force_stop_automation():
    global automation_stop_requested_at, automation_stop_block_until
    now_ts = time.time()
    with automation_process_lock:
        automation_stop_requested_at = now_ts
        automation_stop_block_until = max(automation_stop_block_until, now_ts + 8)
        active_items = list(active_automation_processes.items())
        for pid, _info in active_items:
            force_stopped_process_pids.add(pid)

    stopped_labels = []
    for pid, info in active_items:
        label = str((info or {}).get("label") or pid)
        if _kill_process_tree(pid):
            stopped_labels.append(label)

    with crm_runtime_lock:
        if crm_runtime.get("running"):
            crm_runtime["lastMessage"] = "Force stop requested by user."
            crm_runtime["lastSuccess"] = False
    with crm_address_runtime_lock:
        if crm_address_runtime.get("running"):
            crm_address_runtime["lastMessage"] = "Force stop requested by user."
            crm_address_runtime["lastSuccess"] = False
    with crm_product_separator_runtime_lock:
        if crm_product_separator_runtime.get("running"):
            crm_product_separator_runtime["lastMessage"] = "Force stop requested by user."
            crm_product_separator_runtime["lastSuccess"] = False
    with crm_order_goods_runtime_lock:
        if crm_order_goods_runtime.get("running"):
            crm_order_goods_runtime["lastMessage"] = "Force stop requested by user."
            crm_order_goods_runtime["lastSuccess"] = False
    with crm_shipping_bypasser_runtime_lock:
        if crm_shipping_bypasser_runtime.get("running"):
            crm_shipping_bypasser_runtime["lastMessage"] = "Force stop requested by user."
            crm_shipping_bypasser_runtime["lastSuccess"] = False
    with crm_push_back_runtime_lock:
        if crm_push_back_runtime.get("running"):
            crm_push_back_runtime["lastMessage"] = "Force stop requested by user."
            crm_push_back_runtime["lastSuccess"] = False
    with crm_auto_splitter_runtime_lock:
        if crm_auto_splitter_runtime.get("running"):
            crm_auto_splitter_runtime["lastMessage"] = "Force stop requested by user."
            crm_auto_splitter_runtime["lastSuccess"] = False
    with crm_mass_emailer_runtime_lock:
        if crm_mass_emailer_runtime.get("running"):
            crm_mass_emailer_runtime["lastMessage"] = "Force stop requested by user."
            crm_mass_emailer_runtime["lastSuccess"] = False
    with crm_processing_runtime_lock:
        if crm_processing_runtime.get("running"):
            crm_processing_runtime["lastMessage"] = "Force stop requested by user."
            crm_processing_runtime["lastSuccess"] = False

    msg = (
        "Force stop requested. Stopping: " + ", ".join(stopped_labels)
        if stopped_labels
        else "Force stop requested. No active worker process was found, but the current automation sequence was interrupted."
    )
    log_automation_event("automation.force_stop", "STOPPED", msg, source="server.py")
    return True, msg


def _run_script(script_path, args, label, timeout=120, show_terminal=False, require_result=False,
                result_path=None, status_path=None, env_overrides=None, task_id=None, stop_requested_after=None):
    started_at = time.time() if stop_requested_after is None else stop_requested_after
    # macOS LaunchAgents write the server's inherited stderr to a broad
    # launchd log.  When a worker fails during import/startup it cannot write
    # last_result.json, which previously reduced the control-panel error to
    # only "exit code 1".  Keep a small, per-worker log on macOS so that error
    # can be returned to the UI and inspected directly.
    worker_log_path = None
    worker_output = None
    worker_args = list(args)
    worker_result_file = result_path or RESULT_FILE
    worker_status_file = status_path or AUTOMATION_STATUS_FILE
    def read_worker_result():
        return _read_result_file_with_retry(path=result_path) if result_path else _read_result_file_with_retry()
    def canceled():
        if not task_id:
            return False
        with automation_queue_lock:
            return any(task.get("id") == task_id and task.get("cancel_requested") for task in automation_queue_tasks)
    headless = bool(load_node_preferences().get("headless", True))
    worker_filename = os.path.basename(str(script_path or ""))
    if (
        not headless
        and worker_filename in CRM_VISIBLE_FLAG_WORKER_FILENAMES
        and "--visible" not in worker_args
    ):
        worker_args.append("--visible")
    if (_automation_stop_is_blocking() or canceled()
            or (task_id and _automation_stop_requested_since(started_at))):
        msg = _force_stop_message(label)
        return False, msg, {"success": False, "message": msg, "stopped": True}
    try:
        if os.path.exists(worker_result_file):
            try:
                os.remove(worker_result_file)
            except OSError:
                pass
        if os.path.exists(worker_status_file):
            try:
                os.remove(worker_status_file)
            except OSError:
                pass
        creation_flags = (
            getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            if show_terminal
            else getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
        env = os.environ.copy()
        env.update(env_overrides or {})
        env["AUTOMATION_STATUS_FILE"] = worker_status_file
        env["AUTOMATION_HEADLESS"] = "1" if headless else "0"
        # A visible browser is required for some human verification steps, but
        # it should still close when the worker finishes.  Keep a browser open
        # only when an operator explicitly enables the debugging override.
        visible_debug = os.getenv("AUTOMATION_VISIBLE_DEBUG", "").strip().lower() in ("1", "true", "yes", "on")
        env["AUTOMATION_KEEP_BROWSER_OPEN"] = "1" if visible_debug else "0"
        popen_kwargs = {
            "cwd": SCRIPT_DIR,
            "creationflags": creation_flags,
            "env": env,
        }
        if os.name != "nt" and not show_terminal:
            safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(label or "worker")).strip("._") or "worker"
            worker_log_path = runtime_log_file(f"{safe_label}.worker.log")
            worker_output = open(worker_log_path, "w", encoding="utf-8", errors="replace")
            popen_kwargs["stdout"] = worker_output
            popen_kwargs["stderr"] = subprocess.STDOUT
        proc = subprocess.Popen(
            [_resolve_console_python(), script_path] + worker_args,
            **popen_kwargs,
        )
        if task_id:
            _register_automation_process(proc, label, task_id=task_id)
            # Close the cancel-before-registration race without stopping peers.
            if canceled() or _automation_stop_requested_since(started_at):
                _stop_queue_task_processes(task_id)
        else:
            _register_automation_process(proc, label)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            if task_id:
                _kill_process_tree(proc.pid)
            else:
                proc.kill()
            try:
                proc.wait(timeout=5)
            except Exception:
                pass

            # Retain the order, profile and slot until the isolated worker exits,
            # including when the OS refuses a process-tree kill.
            if task_id:
                while proc.poll() is None:
                    with automation_queue_condition:
                        task = next((item for item in automation_queue_tasks if item.get("id") == task_id), None)
                        if task:
                            task["message"] = "Worker timed out and is still stopping. Its order and slot remain reserved."
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        continue

            # If the child wrote last_result.json before hanging in cleanup,
            # prefer that payload over a generic timeout failure.
            payload = read_worker_result()
            if isinstance(payload, dict):
                try:
                    base_msg = payload.get("message", "Unknown result")
                    msg = f"{base_msg} (process exceeded {timeout}s while exiting)"
                    payload["message"] = msg
                    return bool(payload.get("success")), msg, payload
                except Exception:
                    pass

            msg = f"{label} timed out after {timeout} seconds."
            return False, msg, {"success": False, "message": msg}
        finally:
            _unregister_automation_process(proc)
            if worker_output is not None:
                worker_output.close()
                worker_output = None

        if _consume_force_stopped_pid(proc.pid) or _automation_stop_requested_since(started_at):
            msg = _force_stop_message(label)
            return False, msg, {"success": False, "message": msg, "stopped": True}

        payload = read_worker_result()
        if isinstance(payload, dict):
            return bool(payload.get("success")), payload.get("message", "Unknown result"), payload

        if proc.returncode == 0:
            if require_result:
                msg = f"{label} exited without a completion result. Completion could not be verified; check the order before retrying."
                return False, msg, {"success": False, "message": msg, "missing_result": True}
            msg = f"{label} completed successfully."
            return True, msg, {"success": True, "message": msg}

        msg = f"{label} failed (exit code {proc.returncode})."
        diagnostic_lines = _tail_text_file(worker_log_path, max_lines=20) if worker_log_path else []
        diagnostic = "\n".join(line.strip() for line in diagnostic_lines if str(line).strip())[-4000:]
        if diagnostic:
            msg = f"{msg} Details:\n{diagnostic}"
        payload = {"success": False, "message": msg}
        if worker_log_path:
            payload["worker_log_path"] = worker_log_path
        return False, msg, payload
    except Exception as e:
        return False, str(e), {"success": False, "message": str(e)}
    finally:
        if worker_output is not None:
            worker_output.close()


def _read_result_file_with_retry(retries=8, delay=0.25, path=None):
    target_file = path or RESULT_FILE
    if not os.path.exists(target_file):
        return None
    last_error = None
    for attempt in range(max(1, int(retries or 1))):
        try:
            with open(target_file, "r", encoding="utf-8-sig") as f:
                loaded = json.load(f)
            return loaded if isinstance(loaded, dict) else None
        except Exception as exc:
            last_error = exc
            time.sleep(float(delay or 0) * (attempt + 1))
    logger.warning("Could not read %s after retries: %s", target_file, last_error)
    return None


def _run_automation_script(path, action, label, extra_args=None, timeout=120, require_result=False):
    args = [action]
    if extra_args:
        args.extend([str(x) for x in extra_args if str(x).strip()])
    ok, msg, _ = _run_script(path, args, f"{label}-{action}", timeout=timeout, require_result=require_result)
    return ok, msg


def _sunday_of(day):
    return day - timedelta(days=(day.weekday() + 1) % 7)


def _new_work_state(today=None):
    if today is None:
        today = datetime.now().date()
    return {
        "version": 1,
        "week_start": _sunday_of(today).isoformat(),
        "total_paid_hours": 0.0,
        "days": {},
        "active_shift": None,
        "last_paycom_sync": None,
        "sync_history": [],
        "updated_at": datetime.now().isoformat(),
    }


def load_work_state(now=None):
    if now is None:
        now = datetime.now()
    state = _new_work_state(now.date())
    if os.path.exists(WORK_STATE_FILE):
        try:
            with open(WORK_STATE_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                state.update(loaded)
        except Exception as e:
            logger.warning("Could not read %s: %s", WORK_STATE_FILE, e)

    state["days"] = state.get("days") if isinstance(state.get("days"), dict) else {}
    for day_key, day_entry in list(state["days"].items()):
        if not isinstance(day_entry, dict):
            state["days"][day_key] = {}
            continue
        day_entry.pop("local_paid_hours", None)
        day_entry.pop("clock_out_mode", None)
    state["active_shift"] = state.get("active_shift") if isinstance(state.get("active_shift"), dict) else None
    state["total_paid_hours"] = round(_safe_float(state.get("total_paid_hours")), 2)
    state["sync_history"] = state.get("sync_history") if isinstance(state.get("sync_history"), list) else []

    expected = _sunday_of(now.date()).isoformat()
    if state.get("week_start") != expected:
        state = _new_work_state(now.date())
    return state


def save_work_state(state):
    state["updated_at"] = datetime.now().isoformat()
    with open(WORK_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def _format_time(dt):
    return dt.strftime("%I:%M %p").lstrip("0")


def _format_auto_clock_out_label(dt, now=None):
    if now is None:
        now = datetime.now()
    day = dt.date()
    if day == now.date():
        prefix = "today"
    elif day == (now + timedelta(days=1)).date():
        prefix = "tomorrow"
    else:
        prefix = day.isoformat()
    return f"{prefix} {_format_time(dt)}"


def _get_day_suffix_for_datetime(dt):
    idx = (dt.weekday() + 1) % 7
    return DAY_NAMES[idx]


def _is_auto_clock_out_day(day_obj):
    return True


def _get_active_shift_date(active_shift, default_day=None):
    if default_day is None:
        default_day = datetime.now().date()
    if not isinstance(active_shift, dict):
        return default_day

    date_iso = (active_shift.get("date") or "").strip()
    if date_iso:
        try:
            return datetime.fromisoformat(date_iso).date()
        except ValueError:
            pass

    clock_in_iso = (active_shift.get("clock_in_at") or "").strip()
    if clock_in_iso:
        try:
            return datetime.fromisoformat(clock_in_iso).date()
        except ValueError:
            pass

    return default_day


def _max_auto_clock_out_horizon_hours():
    return max(1.0 / 60.0, _safe_float(WORK_CLOCK_AUTO_OUT_MAX_HOURS, 24.0))


def _apply_auto_clock_out_horizon(clock_in_dt, auto_dt):
    max_dt = clock_in_dt + timedelta(hours=_max_auto_clock_out_horizon_hours())
    if auto_dt > max_dt:
        return max_dt
    return auto_dt


def _active_shift_open_status(state, active_shift, now=None):
    if now is None:
        now = datetime.now()
    if not isinstance(active_shift, dict) or not active_shift:
        return False, "No active shift found."

    clock_in_iso = str(active_shift.get("clock_in_at") or "").strip()
    if not clock_in_iso:
        return False, "Active shift is missing clock-in time."
    try:
        clock_in_dt = datetime.fromisoformat(clock_in_iso)
    except ValueError:
        return False, "Active shift has invalid clock-in time format."
    if clock_in_dt > now + timedelta(minutes=1):
        return False, "Active shift has a future clock-in time."

    shift_day = _get_active_shift_date(active_shift, default_day=clock_in_dt.date())
    max_open_until = clock_in_dt + timedelta(hours=_max_auto_clock_out_horizon_hours(), minutes=10)
    if now > max_open_until:
        return False, (
            "Auto clock-out skipped because the active shift is older than "
            f"the {_max_auto_clock_out_horizon_hours():g}-hour auto-out limit."
        )

    days = state.get("days") if isinstance(state, dict) and isinstance(state.get("days"), dict) else {}
    day_entry = days.get(shift_day.isoformat()) if isinstance(days.get(shift_day.isoformat()), dict) else {}
    if day_entry.get("clock_out_at"):
        return False, "Auto clock-out skipped because the local shift is already clocked out."

    paycom_out = _clean_paycom_punch_value(day_entry.get("paycom_clock_out"))
    if paycom_out and (_parse_paycom_clock_time_to_iso(shift_day.isoformat(), paycom_out) or "") >= clock_in_iso:
        return False, "Auto clock-out skipped because Paycom already shows a clock-out time."

    return True, ""


def _auto_clock_out_allowed_for_active_shift(active_shift, now=None, state=None):
    if now is None:
        now = datetime.now()
    if not WORK_CLOCK_CAPPED:
        return False, "Auto schedule is disabled because WORK_CLOCK_CAPPED is False."

    if state is not None:
        return _active_shift_open_status(state, active_shift, now=now)

    if not isinstance(active_shift, dict) or not active_shift:
        return False, "No active shift found."
    if not active_shift.get("clock_in_at"):
        return False, "Active shift is missing clock-in time."
    try:
        clock_in_dt = datetime.fromisoformat(str(active_shift.get("clock_in_at")))
    except ValueError:
        return False, "Active shift has invalid clock-in time format."
    if clock_in_dt > now + timedelta(minutes=1):
        return False, "Active shift has a future clock-in time."
    max_open_until = clock_in_dt + timedelta(hours=_max_auto_clock_out_horizon_hours(), minutes=10)
    if now > max_open_until:
        return False, (
            "Auto clock-out skipped because the active shift is older than "
            f"the {_max_auto_clock_out_horizon_hours():g}-hour auto-out limit."
        )
    return True, ""


def _get_slack_message_for_day(action, dt=None):
    if dt is None:
        dt = datetime.now()
    if action not in ("in", "out"):
        return ""
    try:
        selection = select_slack_day_message(config_module, action, now=dt)
        return str(selection.get("message") or "")
    except Exception:
        suffix = _get_day_suffix_for_datetime(dt)
        prefix = "SLACK_MESSAGE_OUT_" if action == "out" else "SLACK_MESSAGE_IN_"
        key = f"{prefix}{suffix}"
        return str(getattr(config_module, key, "") or "")


def _build_week_hours_text(total_paid):
    if WORK_CLOCK_CAPPED:
        return f"Current week hours: {total_paid:.2f} / {WORK_CLOCK_CAP_HOURS:.2f}"
    return f"Current week hours: {total_paid:.2f} (manual mode)"


def _refresh_tray_menu():
    if tray_icon_ref:
        try:
            tray_icon_ref.update_menu()
        except Exception:
            pass


def _set_tray_status(auto_text=None, week_text=None):
    global tray_auto_out_text, tray_week_hours_text
    if auto_text is not None:
        tray_auto_out_text = auto_text
    if week_text is not None:
        tray_week_hours_text = week_text
    _refresh_tray_menu()


def refresh_tray_status_from_state(state=None):
    global tray_auto_out_active
    if state is None:
        state = load_work_state()
    total_paid = _safe_float(state.get("total_paid_hours"))
    auto_active = False
    auto_text = "Scheduled auto clock-out: manual mode (CAPPED=False)"
    if WORK_CLOCK_CAPPED:
        active = state.get("active_shift") or {}
        auto_text = "Scheduled auto clock-out: waiting for Work In"
        auto_iso = active.get("auto_clock_out_at")
        manual_override = bool(active.get("manual_auto_clock_out"))
        if auto_iso:
            try:
                when_dt = datetime.fromisoformat(auto_iso)
                auto_active = True
                if manual_override:
                    auto_text = f"Scheduled auto clock-out: {_format_auto_clock_out_label(when_dt)} (manual override)"
                else:
                    auto_text = f"Scheduled auto clock-out: {_format_auto_clock_out_label(when_dt)}"
            except ValueError:
                pass
    tray_auto_out_active = auto_active
    _set_tray_status(auto_text=auto_text, week_text=_build_week_hours_text(total_paid))


def _cancel_auto_clock_timer_locked():
    global auto_clock_timer
    if auto_clock_timer:
        auto_clock_timer.cancel()
        auto_clock_timer = None


def cancel_auto_clock_out_timer():
    with state_lock:
        _cancel_auto_clock_timer_locked()


def notify_user(title, message):
    logger.info("%s: %s", title, message)
    if tray_icon_ref:
        try:
            tray_icon_ref.notify(message, title)
        except Exception:
            pass


def _notify_unconfirmed_salesforce_emails(payload, message=""):
    """Report each affected order once, including errors nested in a batch result."""
    text = f"{message} {json.dumps(payload, default=str)}"
    order_ids = dict.fromkeys(re.findall(
        re.escape(SALESFORCE_EMAIL_FAILURE_MARKER) + r"\s+(\d{7})\b", text,
    ))
    for order_id in order_ids:
        notify_user(
            "Salesforce Email Needs Review",
            f"Email sending stopped for order #{order_id}: Salesforce Activity could not confirm the email. "
            "Review Activity before retrying; automatic resending is blocked.",
        )


def _salesforce_email_refresh_warnings(payload, message=""):
    """Find fresh refresh events in direct, batch, and wrapped failure results."""
    order_ids = {}

    def collect(value):
        if isinstance(value, dict):
            # A receipt reused on a later run describes an earlier refresh.
            if value.get("skipped") is True:
                return
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)
        elif isinstance(value, str):
            for order_id in re.findall(re.escape(SALESFORCE_EMAIL_REFRESH_MARKER) + r"\s+#(\d{7})\b", value):
                order_ids[order_id] = None

    collect(payload)
    collect(str(message or ""))
    return [salesforce_email_refresh_warning(order_id) for order_id in order_ids]


def _append_salesforce_refresh_warnings(message, warnings):
    missing = [warning for warning in warnings if warning not in str(message or "")]
    return str(message or "") + (" Warning: " + " ".join(missing) if missing else "")


def _report_salesforce_email_result(ok, message, payload):
    """Surface refreshes even when Activity is eventually confirmed successfully."""
    warnings = _salesforce_email_refresh_warnings(payload, message)
    if warnings:
        message = _append_salesforce_refresh_warnings(message, warnings)
        payload["salesforce_refresh_warnings"] = warnings
        payload["message"] = message
        for warning in warnings:
            notify_user("Salesforce Activity Refresh Used", warning)
    if not ok:
        _notify_unconfirmed_salesforce_emails(payload, message)
    return ok, message, payload


def _record_sync_result(state, success, message, week_hours=None):
    entry = {"at": datetime.now().isoformat(), "success": bool(success), "message": str(message)}
    if week_hours is not None:
        entry["week_hours"] = round(_safe_float(week_hours), 2)
        state["paycom_week_hours"] = entry["week_hours"]
        state["total_paid_hours"] = entry["week_hours"]
    state["last_paycom_sync"] = entry
    history = state.get("sync_history") if isinstance(state.get("sync_history"), list) else []
    history.append(entry)
    state["sync_history"] = history[-100:]


def _paycom_label_to_iso_date(label, week_start_iso):
    if not isinstance(label, str):
        return None
    m = re.match(r"^\s*(Sun|Mon|Tue|Wed|Thu|Fri|Sat)\s+(\d{2})/(\d{2})\s*$", label, flags=re.IGNORECASE)
    if not m:
        return None

    mm = int(m.group(2))
    dd = int(m.group(3))
    try:
        week_start_dt = datetime.fromisoformat(str(week_start_iso)).date()
    except Exception:
        week_start_dt = datetime.now().date()

    candidates = []
    for year in (week_start_dt.year - 1, week_start_dt.year, week_start_dt.year + 1):
        try:
            d = datetime(year, mm, dd).date()
        except ValueError:
            continue
        delta = abs((d - week_start_dt).days)
        candidates.append((delta, d))
    if not candidates:
        return None

    candidates.sort(key=lambda x: x[0])
    return candidates[0][1].isoformat()


def _merge_paycom_day_rows_into_state(state, day_rows):
    if not isinstance(day_rows, list):
        return 0
    merged = 0
    days = state.setdefault("days", {})
    week_start_iso = state.get("week_start")

    for row in day_rows:
        if not isinstance(row, dict):
            continue
        label = row.get("date_label")
        day_key = _paycom_label_to_iso_date(label, week_start_iso)
        if not day_key:
            continue

        entry = days.get(day_key, {}) if isinstance(days.get(day_key), dict) else {}
        entry["paycom_date_label"] = str(label)

        raw_hours = row.get("hours")
        try:
            paycom_hours = round(float(raw_hours), 2) if raw_hours is not None else None
        except Exception:
            paycom_hours = None
        entry["paycom_hours"] = paycom_hours

        paycom_in = row.get("clock_in")
        paycom_out = row.get("clock_out")
        paycom_code = row.get("pay_code")
        entry["paycom_clock_in"] = _clean_paycom_punch_value(paycom_in)
        entry["paycom_clock_out"] = _clean_paycom_punch_value(paycom_out)
        if isinstance(row.get("segments"), list):
            entry["paycom_segments"] = row["segments"]
            if row["segments"] and not row["segments"][-1].get("clock_out"):
                entry["paycom_clock_out"] = None
        else:
            entry.pop("paycom_segments", None)
        # A successful sync supplies the authoritative completed daily total.
        if paycom_hours is not None:
            entry["paid_hours"] = paycom_hours
        entry["paycom_pay_code"] = str(paycom_code).strip() if paycom_code else None
        entry["paycom_is_flex"] = bool(row.get("is_flex"))
        entry["paycom_is_possible_pto"] = bool(row.get("is_possible_pto"))
        entry["paycom_is_paid_leave_code"] = bool(row.get("is_paid_leave_code"))
        entry["paycom_synced_at"] = datetime.now().isoformat()

        days[day_key] = entry
        merged += 1

    state["days"] = days
    return merged


def _parse_paycom_clock_time_to_iso(day_iso, time_text):
    if not day_iso or not time_text:
        return None
    try:
        day = datetime.fromisoformat(str(day_iso)).date()
    except Exception:
        return None

    raw = _clean_paycom_punch_value(time_text)
    if not raw:
        return None

    candidates = [_normalize_inline_text(raw).upper().replace(".", "")]
    extracted = re.search(r"\b\d{1,2}:\d{2}\s*(?:[AP]M)?\b", candidates[0], flags=re.IGNORECASE)
    if extracted:
        token = extracted.group(0).upper().replace(".", "")
        if token and token not in candidates:
            candidates.insert(0, token)

    fmts = ("%I:%M %p", "%I:%M%p", "%H:%M")
    for cand in candidates:
        for fmt in fmts:
            try:
                t = datetime.strptime(cand, fmt).time()
                return datetime.combine(day, t).isoformat()
            except ValueError:
                continue
    return None


def _planned_paid_hours_to_weekly_cap(total_paid_hours):
    remaining = max(0.0, WORK_CLOCK_CAP_HOURS - _safe_float(total_paid_hours, 0.0))
    if remaining <= 0:
        return 0.01
    return remaining


def _break_hours_for_gross_shift(gross_hours):
    gross = _safe_float(gross_hours, 0.0)
    if gross > WORK_CLOCK_BREAK_APPLIES_AFTER_HOURS:
        return max(0.0, WORK_CLOCK_BREAK_MINUTES / 60.0)
    return 0.0


def _paid_hours_for_gross_shift(gross_hours):
    gross = max(0.0, _safe_float(gross_hours, 0.0))
    return max(0.0, gross - _break_hours_for_gross_shift(gross))


def _gross_hours_for_paid_target(paid_hours):
    paid = max(0.0, _safe_float(paid_hours, 0.0))
    break_hours = max(0.0, WORK_CLOCK_BREAK_MINUTES / 60.0)
    if paid <= WORK_CLOCK_BREAK_APPLIES_AFTER_HOURS:
        return paid
    return paid + break_hours


def _infer_active_shift_from_paycom_rows(state, now=None):
    """
    If user is already clocked in in Paycom (today has IN and no final OUT),
    infer an active shift in local state so auto clock-out can be scheduled.
    """
    if now is None:
        now = datetime.now()

    days = state.get("days") if isinstance(state.get("days"), dict) else {}
    today_key = now.date().isoformat()
    today = days.get(today_key) if isinstance(days.get(today_key), dict) else None
    if not today:
        return False, "No Paycom row for today."

    segments = today.get("paycom_segments")
    active = state.get("active_shift") or {}
    if isinstance(segments, list) and segments:
        latest = segments[-1]
        paycom_in = _clean_paycom_punch_value(latest.get("clock_in"))
        paycom_out = _clean_paycom_punch_value(latest.get("clock_out"))
    else:
        if active:
            return False, "Active shift already exists."
        paycom_in = _clean_paycom_punch_value(today.get("paycom_clock_in"))
        paycom_out = _clean_paycom_punch_value(today.get("paycom_clock_out"))
    clock_in_iso = _parse_paycom_clock_time_to_iso(today_key, paycom_in)
    if not clock_in_iso:
        return False, "No valid Paycom clock-in time found for today."
    out_iso = _parse_paycom_clock_time_to_iso(today_key, paycom_out)
    # Do not overwrite a newer local punch with an older sync snapshot.
    if active and str(active.get("clock_in_at") or "") > (out_iso or clock_in_iso):
        return False, "Local clock-in is newer than Paycom."
    if out_iso:
        if active and active.get("date") == today_key:
            state["active_shift"] = None
            _cancel_auto_clock_timer_locked()
        today["clock_out_at"] = out_iso
        return False, "Paycom row already has clock-out time."
    if today.get("clock_out_at") and str(today["clock_out_at"]) >= clock_in_iso:
        return False, "Local row already has clock-out time."
    if active and active.get("clock_in_at") == clock_in_iso:
        return False, "Active shift already matches Paycom."
    today["clock_out_at"] = None
    today["clock_in_at"] = clock_in_iso
    days[today_key] = today
    state["days"] = days
    state["active_shift"] = {
        "date": today_key,
        "clock_in_at": clock_in_iso,
        "auto_clock_out_at": None,
        "automatic_mode": bool(WORK_CLOCK_CAPPED),
        "manual_auto_clock_out": False,
        "auto_clock_out_source": None,
        "source": "paycom-sync",
    }
    return True, f"Detected active Paycom clock-in for today at {paycom_in}."


def sync_week_hours_from_paycom(reason):
    if not WORK_CLOCK_SYNC_FROM_PAYCOM:
        return False, "Paycom sync disabled by config.", None, []
    if not os.path.exists(PAYCOM_HOURS_SCRIPT):
        return False, "paycom_hours.py is missing.", None, []
    timeout = 360 if normalize_os_name() == "macos" else 120
    ok, msg, payload = _run_script(PAYCOM_HOURS_SCRIPT, ["week"], f"PaycomHoursSync-{reason}", timeout=timeout)
    if not ok:
        return False, msg, None, []
    raw = payload.get("week_hours")
    val = round(_safe_float(raw, -1), 2)
    if val < 0:
        return False, f"Paycom sync returned invalid week_hours: {raw}", None, []
    day_rows = payload.get("day_rows") if isinstance(payload.get("day_rows"), list) else []
    return True, msg, val, day_rows


def _sync_paycom_hours_into_work_state(reason, update_total_hours=True):
    ok, msg, hours, day_rows = sync_week_hours_from_paycom(reason)
    possible_pto_days = _count_paycom_possible_pto_days(day_rows) if ok else 0
    with state_lock:
        state = load_work_state()
        _record_sync_result(state, ok, msg, hours if ok and update_total_hours else None)
        merged_days = _merge_paycom_day_rows_into_state(state, day_rows) if ok else 0
        save_work_state(state)
        refresh_tray_status_from_state(state)
    return ok, msg, hours, merged_days, possible_pto_days


def _count_paycom_possible_pto_days(day_rows):
    if not isinstance(day_rows, list):
        return 0
    return sum(1 for row in day_rows if isinstance(row, dict) and bool(row.get("is_possible_pto")))


def _auto_clock_out_timer_callback():
    global auto_clock_timer
    with state_lock:
        auto_clock_timer = None
    enqueue_automation(
        "Automatic Work Clock Out",
        "Communications",
        _run_automatic_work_clock_out_queued,
        task_type="communications.automatic_work_out",
        task_arguments={},
    )


def _run_automatic_work_clock_out_queued():
    if WORK_CLOCK_SYNC_FROM_PAYCOM:
        _sync_paycom_hours_into_work_state("auto-clock-out-precheck", update_total_hours=True)
    with state_lock:
        state = load_work_state()
        active = state.get("active_shift") or {}
        allowed, reason = _auto_clock_out_allowed_for_active_shift(active, state=state)
        if not allowed:
            if not _clear_closed_active_shift_locked(state):
                _clear_active_auto_clock_out_locked(state)
            save_work_state(state)
            refresh_tray_status_from_state(state)
            msg = f"Skipped auto clock-out: {reason}"
            _audit_result("work.auto_clock_out_timer", True, msg)
            return True, msg
    ok, msg = run_work("out", automatic=True)
    if not ok:
        notify_user("Work Auto Clock-Out Failed", msg)
    return ok, msg


def schedule_auto_clock_out(auto_dt):
    global auto_clock_timer
    delay = max(1.0, (auto_dt - datetime.now()).total_seconds())
    with state_lock:
        _cancel_auto_clock_timer_locked()
        auto_clock_timer = threading.Timer(delay, _auto_clock_out_timer_callback)
        auto_clock_timer.daemon = True
        auto_clock_timer.start()


def _set_active_auto_clock_out_locked(state, auto_dt, source="auto"):
    active = state.get("active_shift") or {}
    if not active:
        return False

    source_key = "manual" if str(source or "").lower() == "manual" else "auto"
    auto_iso = auto_dt.isoformat() if auto_dt else None
    manual_override = source_key == "manual"

    active["auto_clock_out_at"] = auto_iso
    active["automatic_mode"] = bool(auto_dt)
    active["manual_auto_clock_out"] = manual_override
    active["auto_clock_out_source"] = source_key if auto_dt else None
    state["active_shift"] = active

    day_key = active.get("date")
    if day_key:
        day_entry = state.setdefault("days", {}).get(day_key, {})
        day_entry["auto_clock_out_at"] = auto_iso
        day_entry["manual_auto_clock_out"] = manual_override if auto_dt else False
        day_entry["auto_clock_out_source"] = source_key if auto_dt else None
        state["days"][day_key] = day_entry
    return True


def _parse_manual_auto_clock_out_datetime(raw_value, active_shift, now=None):
    if now is None:
        now = datetime.now()

    text = str(raw_value or "").strip()
    if not text:
        return None, "Manual auto clock-out time is required (use HH:MM)."

    shift_day = _get_active_shift_date(active_shift, default_day=now.date())
    parsed_dt = None

    try:
        parsed_dt = datetime.fromisoformat(text)
        if parsed_dt.tzinfo is not None:
            parsed_dt = parsed_dt.astimezone().replace(tzinfo=None)
    except ValueError:
        parsed_dt = None

    if parsed_dt is None:
        normalized = text.upper().replace(".", "")
        for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M%p"):
            try:
                parsed_time = datetime.strptime(normalized, fmt).time()
                parsed_dt = datetime.combine(shift_day, parsed_time)
                break
            except ValueError:
                continue

    if parsed_dt is None:
        return None, "Invalid time format. Use HH:MM (24-hour) or h:mm AM/PM."

    if parsed_dt.date() != shift_day:
        return None, (
            f"Manual auto clock-out time must be on {shift_day.isoformat()} "
            "to match the active shift date."
        )

    if parsed_dt <= now:
        return None, (
            f"Manual auto clock-out time must be in the future. "
            f"Current time is {_format_time(now)}."
        )
    return parsed_dt, ""

def preview_work_hours_target(scope, target_hours):
    """Resolve a one-time paid-hours target without changing the weekly cap timer."""
    now = datetime.now()
    try:
        target = float(target_hours)
    except (TypeError, ValueError):
        target = 0
    if scope not in ("today", "week") or not math.isfinite(target) or target <= 0:
        return {"success": False, "message": "Choose Today or This week and a positive paid-hours target."}
    with state_lock:
        state = load_work_state(now)
        active = state.get("active_shift") or {}
        allowed, reason = _active_shift_open_status(state, active, now=now)
        if not allowed:
            return {"success": False, "message": reason}
        clock_in = datetime.fromisoformat(active["clock_in_at"])
        if scope == "today" and clock_in.date() != now.date():
            return {"success": False, "message": "Today's target requires a shift started today."}
        day = (state.get("days") or {}).get(now.date().isoformat()) or {}
        baseline = max(0.0, _safe_float(
            state.get("total_paid_hours") if scope == "week" else day.get("paid_hours", day.get("paycom_hours")), 0.0
        ))
        gross_now = max(0.0, (now - clock_in).total_seconds() / 3600)
        if target <= baseline + _paid_hours_for_gross_shift(gross_now):
            return {"success": False, "message": "That paid-hours target has already been reached. Choose a higher target."}
        needed = target - baseline
        gross_target = _gross_hours_for_paid_target(needed)
        due = clock_in + timedelta(hours=gross_target)
        # After the deduction, a target at/below the threshold may be reached a second time.
        if due <= now:
            gross_target = needed + max(0.0, WORK_CLOCK_BREAK_MINUTES / 60.0)
            due = clock_in + timedelta(hours=gross_target)
        if due <= now or due > clock_in + timedelta(hours=_max_auto_clock_out_horizon_hours()):
            return {"success": False, "message": "Target is outside the active shift's scheduling limit."}
        if scope == "today" and due.date() != now.date():
            return {"success": False, "message": "Today's target cannot be reached before midnight."}
        return {
            "success": True, "scope": scope, "target_hours": target,
            "scheduled_for": due.isoformat(), "clock_in_at": active["clock_in_at"],
            "remaining_minutes": (due - now).total_seconds() / 60,
            "break_minutes": round(_break_hours_for_gross_shift(gross_target) * 60),
            "message": f"Work Out at {target:g} paid hours {'today' if scope == 'today' else 'this week'}: {_format_auto_clock_out_label(due, now=now)}.",
        }


def _compute_auto_out_for_active_shift(state, now=None):
    if now is None:
        now = datetime.now()

    active = state.get("active_shift") or {}
    if not active:
        return None, "No active shift found. Run Work In first."

    allowed, reason = _auto_clock_out_allowed_for_active_shift(active, now=now, state=state)
    if not allowed:
        return None, reason

    clock_in_iso = active.get("clock_in_at")
    if not clock_in_iso:
        return None, "Active shift is missing clock-in time."
    try:
        clock_in_dt = datetime.fromisoformat(clock_in_iso)
    except ValueError:
        return None, "Active shift has invalid clock-in time format."

    total_paid = _safe_float(state.get("total_paid_hours"), 0.0)
    planned_paid = _planned_paid_hours_to_weekly_cap(total_paid)
    planned_gross = _gross_hours_for_paid_target(planned_paid)

    auto_dt = _apply_auto_clock_out_horizon(clock_in_dt, clock_in_dt + timedelta(hours=planned_gross))
    if auto_dt <= now:
        auto_dt = now + timedelta(minutes=1)
    return auto_dt, ""


def _compute_auto_out_for_new_clock_in(total_paid, clock_in_dt):
    if not WORK_CLOCK_CAPPED:
        return None, "CAPPED mode is off."

    planned_paid = _planned_paid_hours_to_weekly_cap(total_paid)
    planned_gross = _gross_hours_for_paid_target(planned_paid)
    return _apply_auto_clock_out_horizon(clock_in_dt, clock_in_dt + timedelta(hours=planned_gross)), ""


def schedule_auto_clock_out_from_active_shift():
    with state_lock:
        state = load_work_state()
        inferred_active = False
        infer_note = ""
        if not state.get("active_shift"):
            inferred_active, infer_note = _infer_active_shift_from_paycom_rows(state)
            if inferred_active:
                save_work_state(state)

        auto_dt, err = _compute_auto_out_for_active_shift(state)
        if err:
            if _clear_closed_active_shift_locked(state):
                save_work_state(state)
                refresh_tray_status_from_state(state)
            if (not inferred_active) and infer_note and "No active shift found" in err:
                err = f"{err} ({infer_note})"
            _audit_result("work.schedule_auto_clock_out", False, err)
            return False, err

        _set_active_auto_clock_out_locked(state, auto_dt, source="auto")
        save_work_state(state)

    schedule_auto_clock_out(auto_dt)
    with state_lock:
        refresh_tray_status_from_state(load_work_state())
    msg = f"Auto clock-out is now scheduled for {_format_auto_clock_out_label(auto_dt)}."
    _audit_result("work.schedule_auto_clock_out", True, msg)
    return True, msg


def update_manual_auto_clock_out_schedule(raw_time_value):
    now = datetime.now()
    with state_lock:
        state = load_work_state()
        active = state.get("active_shift") or {}
        if not active:
            err = "No active shift found. Run Work In first."
            _audit_result("work.update_auto_clock_out_schedule", False, err)
            return False, err

        allowed, reason = _auto_clock_out_allowed_for_active_shift(active, now=now, state=state)
        if not allowed:
            if _clear_closed_active_shift_locked(state, now=now):
                save_work_state(state)
                refresh_tray_status_from_state(state)
            _audit_result("work.update_auto_clock_out_schedule", False, reason)
            return False, reason

        auto_dt, err = _parse_manual_auto_clock_out_datetime(raw_time_value, active, now=now)
        if err:
            _audit_result("work.update_auto_clock_out_schedule", False, err)
            return False, err

        _set_active_auto_clock_out_locked(state, auto_dt, source="manual")
        save_work_state(state)

    schedule_auto_clock_out(auto_dt)
    with state_lock:
        refresh_tray_status_from_state(load_work_state())
    msg = f"Auto clock-out manually updated to {_format_auto_clock_out_label(auto_dt)}."
    _audit_result("work.update_auto_clock_out_schedule", True, msg)
    return True, msg


def _clear_active_auto_clock_out_locked(state):
    changed = False
    active = state.get("active_shift") or {}
    if active and active.get("auto_clock_out_at"):
        active["auto_clock_out_at"] = None
        active["automatic_mode"] = False
        active["manual_auto_clock_out"] = False
        active["auto_clock_out_source"] = None
        active.pop("auto_clock_out_queue_task_id", None)
        active.pop("auto_clock_out_queue_at", None)
        active.pop("auto_clock_out_queue_origin", None)
        state["active_shift"] = active
        changed = True

        day_key = active.get("date")
        if day_key and day_key in state.get("days", {}):
            day_entry = state["days"][day_key]
            if day_entry.get("auto_clock_out_at"):
                day_entry["auto_clock_out_at"] = None
                day_entry["manual_auto_clock_out"] = False
                day_entry["auto_clock_out_source"] = None
                state["days"][day_key] = day_entry
    return changed


def _clear_closed_active_shift_locked(state, now=None):
    active = state.get("active_shift") or {}
    if not active:
        return False
    is_open, _reason = _active_shift_open_status(state, active, now=now)
    if is_open:
        return False
    _cancel_auto_clock_timer_locked()
    _clear_active_auto_clock_out_locked(state)
    state["active_shift"] = None
    return True


def clear_auto_clock_out_schedule():
    cancel_auto_clock_out_timer()
    with state_lock:
        state = load_work_state()
        if _clear_active_auto_clock_out_locked(state):
            save_work_state(state)
        refresh_tray_status_from_state(state)
    msg = "Auto clock-out timer was canceled."
    _audit_result("work.clear_auto_clock_out_schedule", True, msg)
    return True, msg


def restore_auto_clock_out_timer_from_state():
    with state_lock:
        state = load_work_state()
        active = state.get("active_shift") or {}
        auto_iso = active.get("auto_clock_out_at")
        allowed, reason = _auto_clock_out_allowed_for_active_shift(active, state=state)
        manual_override = bool(active.get("manual_auto_clock_out"))
        if auto_iso and not allowed:
            _cancel_auto_clock_timer_locked()
            if not _clear_closed_active_shift_locked(state):
                _clear_active_auto_clock_out_locked(state)
            save_work_state(state)
            refresh_tray_status_from_state(state)
            _audit_result("work.restore_auto_clock_out", True, reason)
            return

        # Recompute target auto clock-out from current weekly remaining hours.
        # This keeps persisted schedules aligned after config/logic updates.
        if WORK_CLOCK_CAPPED and active and allowed and not manual_override:
            recomputed_dt, recompute_err = _compute_auto_out_for_active_shift(state)
            if not recompute_err and recomputed_dt:
                recomputed_iso = recomputed_dt.isoformat()
                if active.get("auto_clock_out_at") != recomputed_iso:
                    _set_active_auto_clock_out_locked(state, recomputed_dt, source="auto")
                    save_work_state(state)
                auto_iso = recomputed_iso

        refresh_tray_status_from_state(state)

    if not WORK_CLOCK_CAPPED or not auto_iso:
        return
    try:
        auto_dt = datetime.fromisoformat(auto_iso)
    except ValueError:
        return
    if auto_dt <= datetime.now():
        auto_dt = datetime.now() + timedelta(minutes=1)
    schedule_auto_clock_out(auto_dt)


def ensure_auto_clock_out_schedule_if_needed(force_recompute=False):
    """
    Ensure an active shift has an auto clock-out timestamp and timer when capped mode is on.
    Returns (changed: bool, message: str).
    """
    if not WORK_CLOCK_CAPPED:
        return False, "CAPPED mode is off."

    now = datetime.now()
    with state_lock:
        state = load_work_state()
        active = state.get("active_shift") or {}
        infer_note = ""
        if not active:
            inferred, infer_note = _infer_active_shift_from_paycom_rows(state, now=now)
            if inferred:
                save_work_state(state)
                active = state.get("active_shift") or {}
            else:
                refresh_tray_status_from_state(state)
                msg = "No active shift found."
                if infer_note:
                    msg = f"{msg} {infer_note}"
                return False, msg
        allowed, reason = _auto_clock_out_allowed_for_active_shift(active, state=state)
        if not allowed:
            changed = False
            if auto_clock_timer is not None:
                _cancel_auto_clock_timer_locked()
                changed = True
            if _clear_closed_active_shift_locked(state, now=now):
                changed = True
            elif _clear_active_auto_clock_out_locked(state):
                changed = True
            if changed:
                save_work_state(state)
            refresh_tray_status_from_state(state)
            return False, reason
        manual_override = bool(active.get("manual_auto_clock_out"))
        has_auto = bool(active.get("auto_clock_out_at"))
        has_timer = auto_clock_timer is not None
        auto_iso = active.get("auto_clock_out_at")

    if has_auto and manual_override:
        if has_timer:
            try:
                manual_dt = datetime.fromisoformat(auto_iso)
                return False, f"Manual auto clock-out override remains scheduled for {_format_auto_clock_out_label(manual_dt, now=now)}."
            except ValueError:
                return False, "Manual auto clock-out override remains scheduled."
        try:
            manual_dt = datetime.fromisoformat(auto_iso)
        except ValueError:
            manual_dt = None
        if manual_dt is None:
            return False, "Manual auto clock-out override has an invalid saved time."
        if manual_dt <= now:
            manual_dt = now + timedelta(minutes=1)
        schedule_auto_clock_out(manual_dt)
        return True, f"Manual auto clock-out override remains scheduled for {_format_auto_clock_out_label(manual_dt, now=now)}."

    if has_auto and has_timer and not force_recompute:
        return False, "Auto clock-out already scheduled."

    ok, msg = schedule_auto_clock_out_from_active_shift()
    return ok, msg


def _build_auto_clock_payload(state):
    now = datetime.now()
    active = state.get("active_shift") or {}
    manual_override = bool(active.get("manual_auto_clock_out"))
    auto_allowed_today = bool(WORK_CLOCK_CAPPED)
    auto_allowed_for_shift = bool(WORK_CLOCK_CAPPED)
    blocked_reason = ""
    if WORK_CLOCK_CAPPED and active:
        auto_allowed_for_shift, blocked_reason = _auto_clock_out_allowed_for_active_shift(active, now=now, state=state)
    total_paid = _safe_float(state.get("total_paid_hours"), 0.0)
    remaining_to_cap = max(0.0, WORK_CLOCK_CAP_HOURS - total_paid) if WORK_CLOCK_CAPPED else None
    planned_paid_today = None
    if WORK_CLOCK_CAPPED:
        planned_paid_today = _planned_paid_hours_to_weekly_cap(total_paid)

    auto_iso = active.get("auto_clock_out_at") if active else None
    auto_dt = None
    if auto_iso:
        try:
            auto_dt = datetime.fromisoformat(auto_iso)
        except ValueError:
            auto_dt = None

    slack_out_message = _get_slack_message_for_day("out", now)
    if not WORK_CLOCK_CAPPED:
        status_text = "Auto clock-out disabled because CAPPED is False."
    elif not active:
        status_text = "Auto clock-out not scheduled yet. Run Work In to start an active shift."
    elif not auto_allowed_for_shift:
        status_text = blocked_reason or "Auto clock-out unavailable because the active shift is not open."
    elif auto_dt:
        if manual_override:
            status_text = (
                f"Auto clock-out manually set for {_format_auto_clock_out_label(auto_dt, now=now)} "
                f"({WORK_CLOCK_BREAK_MINUTES}m unpaid break applies only after "
                f"{WORK_CLOCK_BREAK_APPLIES_AFTER_HOURS:g}h)."
            )
        else:
            status_text = (
                f"Auto clock-out scheduled for {_format_auto_clock_out_label(auto_dt, now=now)} "
                f"({WORK_CLOCK_BREAK_MINUTES}m unpaid break applies only after "
                f"{WORK_CLOCK_BREAK_APPLIES_AFTER_HOURS:g}h)."
            )
    else:
        status_text = "Active shift found, but auto clock-out time is missing. Click Schedule Auto Out."

    return {
        "capped": WORK_CLOCK_CAPPED,
        "active_shift": bool(active),
        "active_shift_source": active.get("source"),
        "timer_active": bool(auto_clock_timer),
        "auto_clock_out_at": auto_iso,
        "scheduled": bool(auto_dt) and auto_allowed_for_shift,
        "manual_override": manual_override,
        "auto_clock_out_source": (
            active.get("auto_clock_out_source")
            or ("manual" if manual_override else ("auto" if auto_iso else None))
        ),
        "friday_only": False,
        "auto_allowed_today": auto_allowed_today,
        "auto_allowed_for_active_shift": auto_allowed_for_shift,
        "status_text": status_text,
        "remaining_to_cap_hours": round(remaining_to_cap, 2) if remaining_to_cap is not None else None,
        "planned_paid_hours_today": round(planned_paid_today, 2) if planned_paid_today is not None else None,
        "break_minutes": int(WORK_CLOCK_BREAK_MINUTES),
        "break_applies_after_hours": round(_safe_float(WORK_CLOCK_BREAK_APPLIES_AFTER_HOURS, 4.0), 2),
        "auto_out_max_hours": round(_max_auto_clock_out_horizon_hours(), 2),
        "slack_out_message_today": slack_out_message,
    }


def _run_clock_action(action, dry_run=False):
    mode_flag = "--dry-run" if dry_run else "--real"
    label = "ClockTest" if dry_run else "Clock"
    timeout = 360 if normalize_os_name() == "macos" else 120
    return _run_automation_script(CLOCK_SCRIPT, action, label, extra_args=[mode_flag], timeout=timeout)


def _is_retryable_clock_failure(message):
    from paycom_access import is_paycom_ip_block

    if is_paycom_ip_block(message):
        return False
    text = str(message or "").lower()
    if "force-stopped" in text or "force stopped" in text:
        return False
    retry_signals = (
        "session not created",
        "devtoolsactiveport",
        "chrome failed to start",
        "timed out",
        "renderer",
        "unable to discover open pages",
        "disconnected: not connected to devtools",
        "invalid session id",
        "still on paycom login page after submitting pin",
        "failed (exit code",
    )
    return any(signal in text for signal in retry_signals)


def _run_clock_action_with_retry(action, dry_run=False, retries=1, delay_seconds=3):
    ok, msg = _run_clock_action(action, dry_run=dry_run)
    if ok:
        return ok, msg

    if not _is_retryable_clock_failure(msg):
        return ok, msg

    for attempt in range(1, retries + 1):
        if _automation_stop_is_blocking():
            return False, _force_stop_message(f"Clock-{action}")
        time.sleep(delay_seconds)
        ok, msg2 = _run_clock_action(action, dry_run=dry_run)
        if ok:
            return True, f"{msg2} (retry {attempt} succeeded)"
        msg = msg2
    return False, msg


def run_clock(action, dry_run=False):
    mode_name = "test" if dry_run else "real"
    automation_name = f"clock.{action}.{mode_name}"
    if not clock_lock.acquire(blocking=False):
        msg = "Another operation is already running."
        _audit_result(automation_name, False, msg)
        return False, msg
    try:
        prefix_notes = []
        if action == "in" and not dry_run and WORK_CLOCK_SYNC_FROM_PAYCOM and WORK_CLOCK_SYNC_BEFORE_CLOCK_IN:
            s_ok, s_msg, s_hours, merged_days, pto_days = _sync_paycom_hours_into_work_state("clock-in-direct")
            if s_ok:
                prefix_notes.append(f"Paycom sync before clock-in: week is {s_hours:.2f}h ({merged_days} daily rows).")
                if pto_days:
                    prefix_notes.append(f"Possible PTO/paid leave rows detected: {pto_days}.")
                if WORK_CLOCK_CAPPED and s_hours >= WORK_CLOCK_CAP_HOURS:
                    msg = (
                        f"{' '.join(prefix_notes)} "
                        f"Weekly cap already reached ({s_hours:.2f}/{WORK_CLOCK_CAP_HOURS:.2f} hours). Clock-in skipped."
                    ).strip()
                    _audit_result(automation_name, False, msg)
                    return False, msg
            else:
                with state_lock:
                    local_total = _safe_float(load_work_state().get("total_paid_hours"), 0.0)
                prefix_notes.append(
                    f"Paycom sync before clock-in failed: {s_msg} Using local total {local_total:.2f}h."
                )

        ok, msg = _run_clock_action_with_retry(action, dry_run=dry_run, retries=1, delay_seconds=3)
        if ok and action == "in" and not dry_run:
            now = datetime.now()
            auto_out_dt = None
            active_already_tracked = False
            with state_lock:
                state = load_work_state(now)
                active = state.get("active_shift") or {}
                if not active:
                    total_paid = _safe_float(state.get("total_paid_hours"), 0.0)
                    auto_out_note = ""
                    if WORK_CLOCK_CAPPED and total_paid < WORK_CLOCK_CAP_HOURS:
                        auto_out_dt, auto_out_note = _compute_auto_out_for_new_clock_in(total_paid, now)

                    day_key = now.date().isoformat()
                    day_entry = state.setdefault("days", {}).get(day_key, {})
                    day_entry["clock_in_at"] = now.isoformat()
                    day_entry["clock_out_at"] = None
                    day_entry["break_minutes"] = WORK_CLOCK_BREAK_MINUTES
                    day_entry["auto_clock_out_at"] = auto_out_dt.isoformat() if auto_out_dt else None
                    day_entry["manual_auto_clock_out"] = False
                    day_entry["auto_clock_out_source"] = "auto" if auto_out_dt else None
                    state["days"][day_key] = day_entry
                    state["active_shift"] = {
                        "date": day_key,
                        "clock_in_at": now.isoformat(),
                        "auto_clock_out_at": auto_out_dt.isoformat() if auto_out_dt else None,
                        "automatic_mode": bool(auto_out_dt),
                        "manual_auto_clock_out": False,
                        "auto_clock_out_source": "auto" if auto_out_dt else None,
                        "source": "clock-direct",
                    }
                    save_work_state(state)
                else:
                    active_already_tracked = True
                refresh_tray_status_from_state(state)

            if auto_out_dt:
                schedule_auto_clock_out(auto_out_dt)
                prefix_notes.append(f"Auto clock-out scheduled for {_format_auto_clock_out_label(auto_out_dt)}.")
                notify_user("Paycom Clock In", f"Auto clock-out {_format_auto_clock_out_label(auto_out_dt)}.")
            elif active_already_tracked and WORK_CLOCK_CAPPED:
                sch_ok, sch_msg = ensure_auto_clock_out_schedule_if_needed(force_recompute=True)
                prefix_notes.append(sch_msg)
            elif WORK_CLOCK_CAPPED:
                prefix_notes.append(auto_out_note or "Auto clock-out was not scheduled because cap is reached.")

        if ok and action == "out" and not dry_run and WORK_CLOCK_SYNC_FROM_PAYCOM:
            s_ok, s_msg, s_hours, merged_days, pto_days = _sync_paycom_hours_into_work_state("clock-out-direct")
            if s_ok:
                msg = f"{msg} Paycom sync after clock-out: week is {s_hours:.2f}h ({merged_days} daily rows)."
                if pto_days:
                    msg += f" Possible PTO/paid leave rows detected: {pto_days}."
            else:
                msg = f"{msg} Paycom sync after clock-out failed: {s_msg}"
        if prefix_notes:
            msg = f"{msg} {' '.join(prefix_notes)}".strip()
        _audit_result(automation_name, ok, msg)
        return ok, msg
    finally:
        clock_lock.release()


def run_slack(action, custom_message=None, force_test_url=False):
    action_key = str(action or "").strip().lower()
    automation_name = f"slack.{action_key or 'unknown'}"
    if action_key not in ("in", "out", "custom"):
        msg = "Invalid action argument."
        _audit_result(automation_name, False, msg)
        return False, msg

    custom_text = ""
    if action_key == "custom":
        custom_text = str(custom_message or "").strip()
        if not custom_text:
            msg = "Custom Slack message cannot be empty."
            _audit_result(automation_name, False, msg)
            return False, msg

    if not clock_lock.acquire(blocking=False):
        msg = "Another operation is already running."
        _audit_result(automation_name, False, msg)
        return False, msg
    try:
        if action_key == "custom":
            ok, msg = _run_slack_custom_action_with_retry(
                custom_text,
                retries=1,
                delay_seconds=3,
                force_test_url=force_test_url,
            )
        elif force_test_url:
            ok, msg = _run_slack_action_with_retry(
                action_key,
                retries=1,
                delay_seconds=3,
                extra_args=["--test-url"],
                label="SlackTest",
            )
        else:
            ok, msg = _run_slack_action_with_retry(action_key, retries=1, delay_seconds=3)
        _audit_result(automation_name, ok, msg)
        return ok, msg
    finally:
        clock_lock.release()


def _is_retryable_slack_failure(message):
    """Retry only known failures before a Slack submission could occur."""
    text = str(message or "").lower()
    if "slack delivery unconfirmed" in text or "force-stopped" in text or "force stopped" in text:
        return False
    return any(marker in text for marker in (
        "unable to place message text in slack composer",
        "could not find slack message composer after navigation retries",
        "slack team message failed before submit:",
    ))


def _slack_failure_message(message):
    text = str(message or "")
    if _is_retryable_slack_failure(text) or any(marker in text.lower() for marker in (
        "slack delivery unconfirmed", "slack login is required", "invalid action argument",
        "message is empty", "custom slack message cannot be empty",
    )):
        return text
    return (
        "Slack delivery unconfirmed. Automatic resend stopped to avoid duplicates. "
        "Check the Slack conversation before using a Slack-only action to try again. "
        + text
    )


def _run_slack_action_with_retry(action, retries=1, delay_seconds=3, extra_args=None, label="Slack"):
    ok, msg = _run_automation_script(
        SLACK_SCRIPT,
        action,
        label,
        extra_args=extra_args,
        timeout=SLACK_SCRIPT_TIMEOUT_SECONDS,
        require_result=True,
    )
    if ok:
        return ok, msg
    if not _is_retryable_slack_failure(msg):
        return False, _slack_failure_message(msg)
    for attempt in range(1, retries + 1):
        if _automation_stop_is_blocking():
            return False, _force_stop_message(f"{label}-{action}")
        time.sleep(delay_seconds)
        ok, msg2 = _run_automation_script(
            SLACK_SCRIPT,
            action,
            label,
            extra_args=extra_args,
            timeout=SLACK_SCRIPT_TIMEOUT_SECONDS,
            require_result=True,
        )
        if ok:
            return True, f"{msg2} (retry {attempt} succeeded)"
        msg = msg2
        if not _is_retryable_slack_failure(msg):
            break
    return False, _slack_failure_message(msg)


def _run_slack_custom_action_with_retry(custom_message, retries=1, delay_seconds=3, force_test_url=False):
    message = str(custom_message or "").strip()
    if not message:
        return False, "Custom Slack message cannot be empty."

    extra_args = ["--message", message]
    if force_test_url:
        extra_args.append("--test-url")
    label = "SlackCustomTest" if force_test_url else "SlackCustom"
    return _run_slack_action_with_retry(
        "custom",
        retries=retries,
        delay_seconds=delay_seconds,
        extra_args=extra_args,
        label=label,
    )


def _run_slack_test_action_with_retry(action, retries=1, delay_seconds=3):
    return _run_slack_action_with_retry(
        action,
        retries=retries,
        delay_seconds=delay_seconds,
        extra_args=["--test-url"],
        label="SlackTest",
    )


def _resolve_slack_day_message(prefix, fallback, now=None):
    if now is None:
        now = datetime.now()
    day_index = (now.weekday() + 1) % 7
    day_name = DAY_NAMES[day_index]
    key = f"{prefix}_{day_name}"
    raw = getattr(config_module, key, fallback)
    message = str(raw if raw is not None else fallback).strip()
    if not message:
        message = str(fallback or "").strip()
    return day_name, message


def _resolve_slack_lunch_messages(now=None):
    day_name, start_message = _resolve_slack_day_message(
        "SLACK_MESSAGE_LUNCH",
        SLACK_LUNCH_START_MESSAGE_FALLBACK,
        now=now,
    )
    _day_name_back, return_message = _resolve_slack_day_message(
        "SLACK_MESSAGE_BACK",
        SLACK_LUNCH_RETURN_MESSAGE_FALLBACK,
        now=now,
    )
    return day_name, start_message, return_message


def _clear_lunch_break_timer_locked():
    global lunch_return_timer
    if lunch_return_timer:
        lunch_return_timer.cancel()
        lunch_return_timer = None
    lunch_break_state["active"] = False
    lunch_break_state["started_at"] = None
    lunch_break_state["return_at"] = None
    lunch_break_state["start_message"] = None
    lunch_break_state["return_message"] = None
    lunch_break_state["day_name"] = None
    lunch_break_state["force_test_url"] = False


def get_slack_lunch_payload(now=None):
    if now is None:
        now = datetime.now()
    with lunch_timer_lock:
        started_at = lunch_break_state.get("started_at")
        return_at = lunch_break_state.get("return_at")
        start_message = lunch_break_state.get("start_message")
        return_message = lunch_break_state.get("return_message")
        day_name = lunch_break_state.get("day_name")
        force_test_url = bool(lunch_break_state.get("force_test_url"))
        active = bool(lunch_break_state.get("active") and lunch_return_timer is not None and isinstance(return_at, datetime))
    remaining_seconds = 0
    if active and isinstance(return_at, datetime):
        remaining_seconds = max(0, int(math.ceil((return_at - now).total_seconds())))
    status_text = (
        f"Lunch timer active: {_format_countdown_hms(remaining_seconds)} remaining."
        if active
        else "No active lunch timer."
    )
    return {
        "success": True,
        "active": active,
        "status_text": status_text,
        "start_message": str(start_message or SLACK_LUNCH_START_MESSAGE_FALLBACK),
        "return_message": str(return_message or SLACK_LUNCH_RETURN_MESSAGE_FALLBACK),
        "day_name": day_name,
        "force_test_url": force_test_url,
        "channel_mode": ("test" if force_test_url else "production"),
        "duration_seconds": SLACK_LUNCH_BREAK_SECONDS,
        "started_at": started_at.isoformat() if isinstance(started_at, datetime) else None,
        "return_at": return_at.isoformat() if isinstance(return_at, datetime) else None,
        "remaining_seconds": remaining_seconds,
        "remaining_text": _format_countdown_hms(remaining_seconds),
    }


def _run_slack_custom_when_available(custom_message, wait_seconds=120, force_test_url=False):
    wait_for = max(1, int(_safe_float(wait_seconds, 120)))
    deadline = time.time() + wait_for
    while True:
        if clock_lock.acquire(blocking=False):
            try:
                return _run_slack_custom_action_with_retry(
                    custom_message,
                    retries=2,
                    delay_seconds=3,
                    force_test_url=force_test_url,
                )
            finally:
                clock_lock.release()
        if time.time() >= deadline:
            return False, "Another operation is already running."
        time.sleep(1.0)


def _slack_lunch_return_timer_callback():
    with lunch_timer_lock:
        scheduled_at = lunch_break_state.get("return_at")
        return_message = str(lunch_break_state.get("return_message") or SLACK_LUNCH_RETURN_MESSAGE_FALLBACK)
        force_test_url = bool(lunch_break_state.get("force_test_url"))
        day_name = lunch_break_state.get("day_name")
        _clear_lunch_break_timer_locked()

    arguments = {
        "return_message": return_message,
        "force_test_url": force_test_url,
        "scheduled_at": scheduled_at.isoformat() if isinstance(scheduled_at, datetime) else None,
        "day_name": day_name,
    }
    enqueue_automation(
        "Slack Lunch Return",
        "Communications",
        lambda: _run_slack_lunch_return_queued(**arguments),
        task_type="communications.slack_lunch_return",
        task_arguments=arguments,
    )


def _run_slack_lunch_return_queued(return_message, force_test_url=False, scheduled_at=None, day_name=None):
    ok, msg = _run_slack_custom_when_available(
        return_message,
        wait_seconds=120,
        force_test_url=force_test_url,
    )
    summary = msg
    if scheduled_at:
        summary = (
            f"{msg} (scheduled return at {scheduled_at}, "
            f"day={day_name or 'unknown'}, channel={'test' if force_test_url else 'production'})"
        )
    _audit_result("slack.lunch.return", ok, summary)
    notify_user("Slack Lunch Return", msg if ok else f"Failed: {msg}")
    return ok, summary


def _start_slack_lunch_break_locked(force_test_url=False):
    global lunch_return_timer
    now = datetime.now()
    day_name, start_message, return_message = _resolve_slack_lunch_messages(now=now)
    if not start_message.strip():
        return False, f"Slack lunch message is empty for {day_name}. Check config.py."

    ok, msg = _run_slack_custom_action_with_retry(
        start_message,
        retries=1,
        delay_seconds=3,
        force_test_url=force_test_url,
    )
    if not ok:
        return False, f"Lunch start message failed: {msg}"

    return_at = now + timedelta(seconds=SLACK_LUNCH_BREAK_SECONDS)
    with lunch_timer_lock:
        had_active = bool(lunch_break_state.get("active") and lunch_return_timer is not None)
        _clear_lunch_break_timer_locked()
        timer = threading.Timer(SLACK_LUNCH_BREAK_SECONDS, _slack_lunch_return_timer_callback)
        timer.daemon = True
        timer.start()
        lunch_return_timer = timer
        lunch_break_state["active"] = True
        lunch_break_state["started_at"] = now
        lunch_break_state["return_at"] = return_at
        lunch_break_state["start_message"] = start_message
        lunch_break_state["return_message"] = return_message
        lunch_break_state["day_name"] = day_name
        lunch_break_state["force_test_url"] = bool(force_test_url)

    when = return_at.strftime("%I:%M:%S %p").lstrip("0")
    replace_note = " Replaced a previous active lunch timer." if had_active else ""
    channel_name = "test" if force_test_url else "production"
    summary = (
        f"Slack lunch started for {day_name.title()} on {channel_name} channel. "
        f"Sent '{start_message}'. Return message '{return_message}' is scheduled for {when} (in 01:00:00)."
        f"{replace_note}"
    )
    return True, summary


def start_slack_lunch_break(force_test_url=False):
    automation_name = "slack.lunch.start.test" if force_test_url else "slack.lunch.start"
    if not clock_lock.acquire(blocking=False):
        msg = "Another operation is already running."
        _audit_result(automation_name, False, msg)
        return False, msg
    try:
        ok, msg = _start_slack_lunch_break_locked(force_test_url=force_test_url)
        _audit_result(automation_name, ok, msg)
        return ok, msg
    finally:
        clock_lock.release()


def cancel_slack_lunch_break(audit=False):
    with lunch_timer_lock:
        was_active = bool(lunch_break_state.get("active") and lunch_return_timer is not None)
        _clear_lunch_break_timer_locked()
    msg = "Canceled active Slack lunch timer." if was_active else "No active Slack lunch timer."
    if audit:
        _audit_result("slack.lunch.cancel", True, msg)
    return True, msg


def _normalize_automation_suite_selection(selected):
    if selected is None:
        return list(AUTOMATION_TEST_IDS), []
    if not isinstance(selected, list):
        return [], ["Selection must be a list."]

    normalized = []
    invalid = []
    seen = set()
    for raw in selected:
        key = str(raw or "").strip().lower()
        if not key:
            continue
        if key not in AUTOMATION_TEST_IDS:
            invalid.append(key)
            continue
        if key in seen:
            continue
        normalized.append(key)
        seen.add(key)
    return normalized, invalid


def run_automation_test_suite(selected_tests=None):
    automation_name = "automation.test_suite"
    selected, invalid = _normalize_automation_suite_selection(selected_tests)
    if invalid:
        msg = f"Invalid test IDs: {', '.join(sorted(set(invalid)))}"
        _audit_result(automation_name, False, msg)
        return False, msg, []
    if not selected:
        msg = "No tests selected."
        _audit_result(automation_name, False, msg)
        return False, msg, []

    if not clock_lock.acquire(blocking=False):
        msg = "Another operation is already running."
        _audit_result(automation_name, False, msg)
        return False, msg, []

    catalog = {item["id"]: item for item in AUTOMATION_TEST_CATALOG}
    results = []
    try:
        for test_id in selected:
            item = catalog[test_id]
            started = time.time()
            if item["kind"] == "paycom":
                ok, msg = _run_clock_action_with_retry(item["action"], dry_run=True, retries=1, delay_seconds=2)
            elif item["kind"] == "slack":
                ok, msg = _run_slack_test_action_with_retry(item["action"], retries=1, delay_seconds=3)
            elif item["kind"] == "slack_lunch":
                ok, msg = _start_slack_lunch_break_locked(force_test_url=True)
            else:
                ok, msg = False, f"Unsupported test kind: {item['kind']}"

            results.append(
                {
                    "id": test_id,
                    "label": item["label"],
                    "success": bool(ok),
                    "message": msg,
                    "duration_seconds": round(time.time() - started, 1),
                }
            )

        passed = sum(1 for r in results if r["success"])
        total = len(results)
        failed_labels = [r["label"] for r in results if not r["success"]]
        if passed == total:
            summary = f"Automation suite passed ({passed}/{total})."
        else:
            summary = f"Automation suite had failures ({passed}/{total} passed). Failed: {', '.join(failed_labels)}."
        ok_all = passed == total
        _audit_result(automation_name, ok_all, summary)
        return ok_all, summary, results
    finally:
        clock_lock.release()


def _default_crm_state():
    return {
        "last_run_timestamp": None,
        "last_run_success": None,
        "last_run_message": None,
        "last_run_duration_seconds": None,
        "last_stage_timings": [],
        "last_order_count": 0,
        "last_order_goods_parallel_workers": 1,
        "saved_order_goods_parallel_workers": 1,
        "last_product_separator_parallel_workers": 1,
        "saved_product_separator_parallel_workers": 1,
        "saved_auto_splitter_parallel_workers": 1,
        "total_runs": 0,
        "total_orders_processed": 0,
        "last_order_ids": [],
        "run_history": [],
    }


def ensure_crm_state_file():
    if os.path.exists(CRM_STATE_FILE):
        return
    with open(CRM_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(_default_crm_state(), f, indent=2)


def load_crm_state():
    state = _default_crm_state()
    if os.path.exists(CRM_STATE_FILE):
        try:
            with open(CRM_STATE_FILE, "r", encoding="utf-8-sig") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                state.update(loaded)
        except Exception as e:
            logger.warning("Could not read %s: %s", CRM_STATE_FILE, e)

    state["last_order_count"] = max(0, int(_safe_float(state.get("last_order_count"), 0)))
    state["last_run_duration_seconds"] = _normalize_duration_seconds(state.get("last_run_duration_seconds"))
    state["last_stage_timings"] = _normalize_stage_timings(state.get("last_stage_timings"))
    state["last_order_goods_parallel_workers"] = _normalize_crm_positive_int(
        state.get("last_order_goods_parallel_workers"),
        default=1,
        minimum=1,
        maximum=CRM_ORDER_GOODS_MAX_PARALLEL_WORKERS,
    )
    state["saved_order_goods_parallel_workers"] = _normalize_crm_positive_int(
        state.get("saved_order_goods_parallel_workers"),
        default=1,
        minimum=1,
        maximum=CRM_ORDER_GOODS_MAX_PARALLEL_WORKERS,
    )
    state["last_product_separator_parallel_workers"] = _normalize_crm_positive_int(
        state.get("last_product_separator_parallel_workers"),
        default=1,
        minimum=1,
        maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
    )
    state["saved_product_separator_parallel_workers"] = _normalize_crm_positive_int(
        state.get("saved_product_separator_parallel_workers"),
        default=1,
        minimum=1,
        maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
    )
    state["saved_auto_splitter_parallel_workers"] = _normalize_crm_positive_int(
        state.get("saved_auto_splitter_parallel_workers"),
        default=1,
        minimum=1,
        maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
    )
    state["total_runs"] = max(0, int(_safe_float(state.get("total_runs"), 0)))
    state["total_orders_processed"] = max(0, int(_safe_float(state.get("total_orders_processed"), 0)))
    state["last_order_ids"] = _extract_crm_order_ids({"order_ids": state.get("last_order_ids")})
    history = state.get("run_history") if isinstance(state.get("run_history"), list) else []
    # Auto Splitter used to keep a separate history. Fold those legacy entries
    # into Stock Tools History so every stock automation has one shared log.
    auto_history = state.get("auto_splitter_run_history") if isinstance(state.get("auto_splitter_run_history"), list) else []
    last_result_payload = _load_last_result_payload()
    cleaned_history = []
    for entry in list(history) + list(auto_history):
        if not isinstance(entry, dict):
            continue
        row = dict(entry)
        row["automation_key"] = str(row.get("automation_key") or "stock_unlocker")
        row["automation_label"] = str(row.get("automation_label") or "Stock Unlocker")
        if row["automation_key"] == "auto_splitter":
            normalized_auto_rows = _normalize_crm_auto_splitter_history([row])
            if normalized_auto_rows:
                cleaned_history.append(normalized_auto_rows[0])
            continue
        row["duration_seconds"] = _normalize_duration_seconds(row.get("duration_seconds"))
        row["stage_timings"] = _normalize_stage_timings(row.get("stage_timings"))
        row["order_ids"] = _extract_crm_order_ids({"order_ids": row.get("order_ids")})
        if (
            row["automation_key"] == "order_goods"
            and not row.get("order_results")
            and isinstance(last_result_payload, dict)
            and str(last_result_payload.get("action") or "") == "order_goods_batch"
            and _extract_crm_order_ids(last_result_payload) == row["order_ids"]
        ):
            row["order_results"] = _build_crm_order_goods_order_results(last_result_payload)
        row["order_results"] = _normalize_crm_stock_order_results(
            row.get("order_results"),
            row["order_ids"],
            row.get("success", True),
            row.get("message", ""),
        )
        if row["automation_key"] == "shipping_bypasser":
            row["message"] = _compact_crm_shipping_bypasser_history_message(row.get("message") or "")
        cleaned_history.append(row)
    cleaned_history.sort(key=lambda row: str(row.get("timestamp") or ""), reverse=True)
    state["run_history"] = cleaned_history[:20]
    if cleaned_history:
        latest = cleaned_history[0]
        if (
            latest.get("automation_key") == "shipping_bypasser"
            and latest.get("timestamp") == state.get("last_run_timestamp")
            and latest.get("message")
        ):
            state["last_run_message"] = latest.get("message")
    state.pop("auto_splitter_run_history", None)
    state = _backfill_crm_address_state_from_last_result(state)
    return state


def _write_json_file_atomic(path, data):
    directory = os.path.dirname(os.path.abspath(path)) or "."
    temp_path = os.path.join(directory, f".{os.path.basename(path)}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp_path, path)


def save_crm_state(state):
    _write_json_file_atomic(CRM_STATE_FILE, state)


def _crm_runtime_snapshot():
    with crm_runtime_lock:
        return dict(crm_runtime)


def _extract_crm_order_count(payload):
    if not isinstance(payload, dict):
        return 0
    raw = payload.get("order_count")
    if raw is None:
        raw = payload.get("last_order_count")
    return max(0, int(_safe_float(raw, 0)))


def _extract_crm_order_ids(payload):
    if not isinstance(payload, dict):
        return []
    raw_ids = payload.get("order_ids")
    if not isinstance(raw_ids, list):
        return []
    cleaned = []
    seen = set()
    for raw in raw_ids:
        text = "".join(ch for ch in str(raw) if ch.isdigit())
        if len(text) != 7 or text in seen:
            continue
        seen.add(text)
        cleaned.append(text)
    return cleaned


def _normalize_crm_stock_order_results(items, fallback_order_ids=None, fallback_success=True, fallback_message=""):
    rows = items if isinstance(items, list) else []
    cleaned = []
    seen = set()
    for item in rows[:100]:
        if not isinstance(item, dict):
            continue
        order_ids = _extract_crm_order_ids({"order_ids": [item.get("order_id")]})
        if not order_ids:
            continue
        order_id = order_ids[0]
        tab_index = item.get("stock_tab_index")
        tab_count = item.get("stock_tab_count")
        tab_label = str(item.get("stock_tab_label") or "").strip()
        if tab_index is not None or tab_count is not None or tab_label:
            result_key = (order_id, str(tab_index or ""), str(tab_count or ""), tab_label)
        else:
            result_key = (order_id,)
        if result_key in seen:
            continue
        seen.add(result_key)
        row = {
            "order_id": order_id,
            "success": bool(item.get("success")),
            "status": str(item.get("status") or ("Success" if item.get("success") else "Needs attention")),
            "outcome": str(item.get("outcome") or ""),
            "message": str(item.get("message") or ""),
            "duration_seconds": _normalize_duration_seconds(item.get("duration_seconds") or item.get("session_duration_seconds")),
            "sanmar_confirmation": item.get("sanmar_confirmation") if isinstance(item.get("sanmar_confirmation"), dict) else None,
        }
        if tab_index is not None:
            row["stock_tab_index"] = tab_index
        if tab_count is not None:
            row["stock_tab_count"] = tab_count
        if tab_label:
            row["stock_tab_label"] = tab_label
        if isinstance(item.get("partial_success_details"), list):
            row["partial_success_details"] = item.get("partial_success_details")
        for key in ("warehouse", "warehouses", "eta", "eta_by_warehouse", "stock_orders", "stock_order_complete"):
            if item.get(key) is not None:
                row[key] = item.get(key)
        cleaned.append(row)
    if cleaned:
        return cleaned
    fallback_success = bool(fallback_success)
    fallback_message = "" if fallback_success else str(fallback_message or "")
    return [
        {
            "order_id": order_id,
            "success": fallback_success,
            "status": "Success" if fallback_success else "Needs attention",
            "outcome": "",
            "message": fallback_message,
        }
        for order_id in _extract_crm_order_ids({"order_ids": fallback_order_ids or []})
    ]


def _crm_order_goods_outcome_label(outcome, success):
    key = str(outcome or "").strip().lower()
    if key == "order_goods_submitted":
        return "Submitted"
    if key == "order_goods_skipped":
        return "Skipped"
    if key == "partial_success":
        return "Partially successful"
    if key == "already_stock_ordered":
        return "Already stock ordered"
    if key == "order_goods_locked":
        return "Locked"
    if key == "order_goods_clicked":
        return "Ordered"
    if key == "order_goods_ready":
        return "Ready"
    if key == "shipping_bypass_ordered":
        return "Bypassed"
    if key == "shipping_bypass_ready":
        return "Ready"
    if key in {"push_back_saved", "push_back_saved_stock_ordered"}:
        return "Pushed"
    if key == "push_back_saved_stock_failed":
        return "Stock needs attention"
    if key == "push_back_shipping_bypass_ordered":
        return "Pushed + bypassed"
    if key == "push_back_shipping_bypass_failed":
        return "Shipping bypass needs attention"
    if key == "push_back_no_purchase_plan_due_date_reached":
        return "No purchase plan"
    if key == "push_back_stock_issue_skipped":
        return "Stock issue · Push Back skipped"
    if key in {"push_back_ready", "push_back_ready_stock_ready"}:
        return "Ready"
    if key == "push_back_ready_stock_failed":
        return "Stock dry run needs attention"
    if key == "absolute_latest_date_skipped":
        return "Skipped (Absolute Latest Date)"
    if key == "absolute_latest_date_unavailable":
        return "Skipped (date unavailable)"
    if key in {"due_date_guard_skipped", "stock_already_ordered_skipped", "max_rush_lime_green_skipped", "missing_production_date", "missing_due_date", "missing_order_production_date", "missing_order_due_date"}:
        return "Skipped"
    if key in {"sanmar_cart_not_empty", "eta_on_or_after_due_date", "no_single_warehouse", "multiple_warehouses", "checkout_warehouse_mismatch", "sanmar_product_mismatch"}:
        return "Skipped"
    return "Success" if success else "Needs attention"


def _crm_stock_tab_descriptor(item):
    if not isinstance(item, dict):
        return ""
    tab_index = item.get("stock_tab_index")
    tab_count = item.get("stock_tab_count")
    label = str(item.get("stock_tab_label") or "").strip()
    try:
        tab_index = int(tab_index)
    except Exception:
        tab_index = None
    try:
        tab_count = int(tab_count)
    except Exception:
        tab_count = None
    if tab_index and tab_count and tab_count > 1:
        base = f"tab {tab_index} of {tab_count}"
    elif tab_index:
        base = f"tab {tab_index}"
    else:
        base = "tab"
    return f"{base} ({label})" if label else base


def _crm_partial_stock_message(failed_items):
    parts = []
    for item in failed_items if isinstance(failed_items, list) else []:
        descriptor = _crm_stock_tab_descriptor(item)
        message = str(item.get("message") or "").strip()
        if descriptor and message:
            parts.append(f"{descriptor}: {message}")
        elif descriptor:
            parts.append(descriptor)
        elif message:
            parts.append(message)
    if not parts:
        return "Partially successful; at least one stock tab needs attention."
    return "Partially successful; skipped " + "; ".join(parts[:4]) + "."


def _build_crm_order_goods_order_results(payload):
    if not isinstance(payload, dict):
        return []
    report = payload.get("report") if isinstance(payload.get("report"), list) else []
    by_order = {}
    for item in report:
        if not isinstance(item, dict):
            continue
        order_ids = _extract_crm_order_ids({"order_ids": [item.get("order_id")]})
        if not order_ids:
            continue
        order_id = order_ids[0]
        bucket = by_order.setdefault(order_id, {"items": []})
        bucket["items"].append(item)

    results = []
    for order_id in _extract_crm_order_ids(payload):
        items = by_order.get(order_id, {}).get("items") or []
        if not items:
            results.append(
                {
                    "order_id": order_id,
                    "success": bool(payload.get("success")),
                    "status": "Success" if payload.get("success") else "Needs attention",
                    "outcome": "",
                    "message": str(payload.get("message") or ""),
                }
            )
            continue
        success = all(bool(item.get("success")) for item in items)
        failed_items = [item for item in items if not item.get("success")]
        partial_success = bool(failed_items) and any(bool(item.get("success")) for item in items)
        already_ordered_items = [item for item in items if str(item.get("outcome") or "") == "already_stock_ordered"]
        primary = failed_items[0] if failed_items else (already_ordered_items[0] if already_ordered_items else items[-1])
        unique_messages = []
        for item in items:
            msg = str(item.get("message") or "").strip()
            if msg and msg not in unique_messages:
                unique_messages.append(msg)
        tab_count = len(items)
        base_message = _crm_partial_stock_message(failed_items) if partial_success else str(primary.get("message") or "").strip()
        message = base_message or "; ".join(unique_messages)
        if tab_count > 1:
            message = f"{message} ({tab_count} stock tab(s) checked.)".strip()
        duration_values = [
            _normalize_duration_seconds(item.get("duration_seconds") or item.get("session_duration_seconds"))
            for item in items
        ]
        duration_values = [value for value in duration_values if value is not None]
        results.append(
            {
                "order_id": order_id,
                "success": success,
                "status": "Partially successful" if partial_success else _crm_order_goods_outcome_label(primary.get("outcome"), success),
                "outcome": "partial_success" if partial_success else str(primary.get("outcome") or ""),
                "message": message,
                "duration_seconds": max(duration_values) if duration_values else None,
                "sanmar_confirmation": primary.get("sanmar_confirmation") if isinstance(primary.get("sanmar_confirmation"), dict) else None,
            }
        )
    return results


CRM_SHIPPING_BYPASSER_STOCK_ORDER_SUCCESS_OUTCOMES = {"shipping_bypass_ordered"}
CRM_SHIPPING_BYPASSER_POST_SUBMIT_RECORD_FAILURE_OUTCOMES = {
    "sanmar_submitted_crm_record_failed",
    "pending_sanmar_submitted_crm_record_failed",
}


def _crm_shipping_bypasser_customer_po(item):
    if not isinstance(item, dict):
        return ""
    confirmation = item.get("sanmar_confirmation") if isinstance(item.get("sanmar_confirmation"), dict) else {}
    po = str(confirmation.get("po") or "").strip()
    if po:
        return po
    order = item.get("order") if isinstance(item.get("order"), dict) else {}
    po = str(order.get("po") or item.get("po") or "").strip()
    if po:
        return po
    tab_label = str(item.get("stock_tab_label") or "").strip()
    match = re.search(r"\b(H-[A-Za-z0-9]+)\b", tab_label, flags=re.I)
    return match.group(1) if match else ""


def _crm_shipping_bypasser_confirmation_url(item):
    if not isinstance(item, dict):
        return ""
    confirmation = item.get("sanmar_confirmation") if isinstance(item.get("sanmar_confirmation"), dict) else {}
    return str(confirmation.get("url") or "").strip()


def _crm_shipping_bypasser_ordered_stock_success_detail(item):
    if not isinstance(item, dict) or not item.get("success"):
        return None
    if str(item.get("outcome") or "") not in CRM_SHIPPING_BYPASSER_STOCK_ORDER_SUCCESS_OUTCOMES:
        return None
    descriptor = _crm_stock_tab_descriptor(item)
    po = _crm_shipping_bypasser_customer_po(item)
    url = _crm_shipping_bypasser_confirmation_url(item)
    if not descriptor or not po or not url:
        return None
    return {
        "stock_tab": descriptor,
        "po": po,
        "url": url,
        "sanmar_confirmation": item.get("sanmar_confirmation") if isinstance(item.get("sanmar_confirmation"), dict) else None,
    }


def _crm_shipping_bypasser_submitted_stock_detail(item):
    if not isinstance(item, dict):
        return None
    if str(item.get("outcome") or "") not in CRM_SHIPPING_BYPASSER_POST_SUBMIT_RECORD_FAILURE_OUTCOMES:
        return None
    descriptor = _crm_stock_tab_descriptor(item)
    po = _crm_shipping_bypasser_customer_po(item)
    url = _crm_shipping_bypasser_confirmation_url(item)
    if not descriptor or not po or not url:
        return None
    return {
        "stock_tab": descriptor,
        "po": po,
        "url": url,
        "sanmar_confirmation": item.get("sanmar_confirmation") if isinstance(item.get("sanmar_confirmation"), dict) else None,
    }


def _crm_shipping_bypasser_success_detail_text(details):
    parts = []
    seen = set()
    for detail in details if isinstance(details, list) else []:
        if not isinstance(detail, dict):
            continue
        text = f"{detail.get('stock_tab')}, customer PO {detail.get('po')}, SanMar confirmation {detail.get('url')}"
        if text in seen:
            continue
        seen.add(text)
        parts.append(text)
    return "; ".join(parts[:4])


def _crm_shipping_bypasser_ordered_stock_successfully(item):
    return _crm_shipping_bypasser_ordered_stock_success_detail(item) is not None


def _build_crm_shipping_bypasser_order_results(payload):
    if not isinstance(payload, dict):
        return []
    report = payload.get("report") if isinstance(payload.get("report"), list) else []
    order_success_details = {}
    has_non_cleanup_row = {}
    for item in report:
        if not isinstance(item, dict):
            continue
        order_ids = _extract_crm_order_ids({"order_ids": [item.get("order_id")]})
        if not order_ids:
            continue
        order_id = order_ids[0]
        stock_orders = item.get("stock_orders") if isinstance(item.get("stock_orders"), list) else []
        detail_items = [item]
        if stock_orders:
            detail_items = [dict(
                item, success=group.get("state") == "recorded", outcome="shipping_bypass_ordered",
                sanmar_confirmation=group.get("sanmar_confirmation"),
            ) for group in stock_orders if isinstance(group, dict)]
        for detail_item in detail_items:
            success_detail = _crm_shipping_bypasser_ordered_stock_success_detail(detail_item)
            if success_detail is not None:
                order_success_details.setdefault(order_id, []).append(success_detail)
        if str(item.get("outcome") or "") != "sanmar_cart_cleanup_failed":
            has_non_cleanup_row[order_id] = True

    results = []
    for item in report[:100]:
        if not isinstance(item, dict):
            continue
        order_ids = _extract_crm_order_ids({"order_ids": [item.get("order_id")]})
        if not order_ids:
            continue
        order_id = order_ids[0]
        if (
            str(item.get("outcome") or "") == "sanmar_cart_cleanup_failed"
            and has_non_cleanup_row.get(order_id)
        ):
            continue
        item_success = bool(item.get("success"))
        partial_details = order_success_details.get(order_id) or []
        partial_success = bool((not item_success) and partial_details)
        effective_success = bool(item_success or partial_success)
        if item.get("stock_order_complete") is False:
            effective_success = False
        status = (
            _crm_order_goods_outcome_label(item.get("outcome"), item_success)
            if item_success
            else ("Partially successful" if partial_success else "Needs attention")
        )
        message = str(item.get("message") or "")
        product = item.get("product")
        if not item_success and isinstance(product, dict) and product.get("product_id"):
            product_label = " · ".join(
                str(product[key]).strip() for key in ("product_id", "product_name", "color") if product.get(key)
            )
            message = f"CRM product {product_label}. {message}".strip()
        if partial_success:
            detail_text = _crm_shipping_bypasser_success_detail_text(partial_details)
            if detail_text:
                message = f"{message} Successful stock tab(s): {detail_text}.".strip()
        submitted_detail = _crm_shipping_bypasser_submitted_stock_detail(item)
        if submitted_detail and not item_success:
            submitted_text = _crm_shipping_bypasser_success_detail_text([submitted_detail])
            if submitted_text:
                message = f"{message} SanMar submitted stock: {submitted_text}.".strip()
        sanmar_confirmation = item.get("sanmar_confirmation") if isinstance(item.get("sanmar_confirmation"), dict) else None
        # Other tabs' purchases belong in the explicitly labeled order summary,
        # never in this tab's own PO link.
        if sanmar_confirmation is None and submitted_detail:
            candidate = submitted_detail.get("sanmar_confirmation") if isinstance(submitted_detail, dict) else None
            if isinstance(candidate, dict):
                sanmar_confirmation = candidate
        results.append(
            {
                "order_id": order_id,
                "success": effective_success,
                "status": status,
                "outcome": str(item.get("outcome") or ""),
                "message": message,
                "duration_seconds": _normalize_duration_seconds(item.get("duration_seconds") or item.get("session_duration_seconds")),
                "sanmar_confirmation": sanmar_confirmation,
                "partial_success_details": partial_details if partial_success else [],
                "stock_tab_index": item.get("stock_tab_index"),
                "stock_tab_count": item.get("stock_tab_count"),
                "stock_tab_label": str(item.get("stock_tab_label") or ""),
            }
        )
        if "stock_order_complete" in item:
            results[-1]["stock_order_complete"] = item["stock_order_complete"]
            results[-1]["stock_orders"] = item.get("stock_orders") or []
    if results:
        return results
    return _normalize_crm_stock_order_results(
        [],
        _extract_crm_order_ids(payload),
        bool(payload.get("success")),
        str(payload.get("message") or ""),
    )


CRM_SHIPPING_BYPASSER_PARTIAL_DETAIL_RE = re.compile(
    r"(\b\d+\s+order\(s\)\s+partially succeeded)(?::\s*.*?)(?=(?:\s+\d+\s+order\(s\)\s+need attention:)|$)",
    flags=re.I | re.S,
)


def _compact_crm_shipping_bypasser_history_message(message):
    text = str(message or "").strip()
    if not text:
        return text
    text = re.split(r"\s+Stock tabs:\s*", text, maxsplit=1, flags=re.I)[0].strip()
    text = CRM_SHIPPING_BYPASSER_PARTIAL_DETAIL_RE.sub(r"\1.", text)
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\.\s*\.", ".", text)


def _crm_shipping_bypasser_order_results_success(order_results):
    rows = order_results if isinstance(order_results, list) else []
    return bool(rows) and all(bool(item.get("success")) for item in rows if isinstance(item, dict))


def _crm_shipping_bypasser_history_tab_summary(order_results):
    rows = [row for row in (order_results if isinstance(order_results, list) else []) if isinstance(row, dict)]
    grouped = {}
    for row in rows:
        order_id = str(row.get("order_id") or "").strip()
        if order_id:
            grouped.setdefault(order_id, []).append(row)
    order_parts = []
    for order_id, items in grouped.items():
        has_multi_tab_context = len(items) > 1 or any(
            int(_safe_float(item.get("stock_tab_count"), 0)) > 1
            for item in items
            if isinstance(item, dict)
        )
        if not has_multi_tab_context:
            continue
        tab_parts = []
        for item in items:
            descriptor = _crm_stock_tab_descriptor(item)
            outcome = str(item.get("outcome") or "").strip().lower()
            if outcome == "shipping_bypass_ordered":
                po = _crm_shipping_bypasser_customer_po(item)
                url = _crm_shipping_bypasser_confirmation_url(item)
                detail = f"{descriptor} ordered stock" if descriptor else "ordered stock"
                if po:
                    detail = f"{detail}, customer PO {po}"
                if url:
                    detail = f"{detail}, SanMar confirmation {url}"
            elif outcome == "already_stock_ordered":
                detail = f"{descriptor} skipped because stock is already ordered" if descriptor else "skipped because stock is already ordered"
                po = _crm_shipping_bypasser_customer_po(item)
                url = _crm_shipping_bypasser_confirmation_url(item)
                if po:
                    detail = f"{detail}, customer PO {po}"
                if url:
                    detail = f"{detail}, SanMar confirmation {url}"
            else:
                status = str(item.get("status") or ("success" if item.get("success") else "needs attention")).strip()
                detail = f"{descriptor} {status}" if descriptor else status
            if detail and detail not in tab_parts:
                tab_parts.append(detail)
        if tab_parts:
            order_parts.append(f"{order_id}: " + "; ".join(tab_parts))
    if not order_parts:
        return ""
    return " Stock tabs: " + " | ".join(order_parts[:8]) + (" ..." if len(order_parts) > 8 else "") + "."


def _normalize_crm_single_order_id(raw):
    text = str(raw or "").strip()
    if not text:
        return None
    direct_match = re.search(r"/order/(\d{7})(?:\D|$)", text)
    if direct_match:
        return direct_match.group(1)
    matches = re.findall(r"\b\d{7}\b", text)
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]
    return matches[-1]


def _crm_order_url_for_id(raw_order_id):
    order_id = _normalize_crm_single_order_id(raw_order_id)
    if not order_id:
        return None
    template = str(
        getattr(
            config_module,
            "PROCESSOR_ORDER_URL_TEMPLATE",
            "https://crm2.legacy.printfly.com/order/{order_id}",
        )
        or ""
    ).strip()
    try:
        order_url = template.format(order_id=order_id)
    except (KeyError, IndexError, ValueError):
        order_url = ""
    parsed = urlparse(order_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        order_url = f"https://crm2.legacy.printfly.com/order/{order_id}"
    return order_url


def _normalize_crm_auto_split_orders(payload):
    payload = payload if isinstance(payload, dict) else {}
    raw_orders = payload.get("split_orders") if isinstance(payload.get("split_orders"), list) else []
    raw_order_ids = payload.get("new_order_ids") if isinstance(payload.get("new_order_ids"), list) else []
    cleaned = []
    seen = set()
    for raw in list(raw_orders) + list(raw_order_ids):
        order_id = _normalize_crm_single_order_id(raw.get("order_id") if isinstance(raw, dict) else raw)
        if not order_id or order_id in seen:
            continue
        seen.add(order_id)
        cleaned.append(
            {
                "order_id": order_id,
                "order_url": _crm_order_url_for_id(order_id),
            }
        )
    return cleaned[:100]


CRM_PROCESSING_FILTERS = ("rush", "free", "all", "813", "high_value", "custom")
# "all" is a Processing mode.  "all_reports" deliberately has a different key so
# report filtering can never confuse the two meanings of All.
CRM_PROCESSING_REPORT_FILTERS = CRM_PROCESSING_FILTERS + ("all_reports",)
CRM_PROCESSING_REPORT_STEPS = (
    "auto_process",
    "mass_emailer",
    "address_validator_batch",
    "product_separator",
    "auto_splitter",
    "stock_unlocker",
    "order_goods",
    "shipping_bypasser",
    "push_back",
)
CRM_PROCESSING_GLOBAL_PREF_KEYS = ()
CRM_PROCESSING_MODE_PREF_KEYS = (
    "stock_unlocker_enabled",
    "address_validator_enabled",
    "product_separator_enabled",
    "auto_splitter_enabled",
    "order_goods_enabled",
    "shipping_bypasser_enabled",
    "push_back_enabled",
)
CRM_PROCESSING_PREF_KEYS = CRM_PROCESSING_GLOBAL_PREF_KEYS + CRM_PROCESSING_MODE_PREF_KEYS
CRM_PROCESSING_STEPS_AFTER_SEPARATOR = frozenset({
    "auto_splitter", "stock_unlocker", "order_goods", "shipping_bypasser", "push_back",
})


def _normalize_crm_shipping_filter(value):
    key = str(value or "").strip().lower()
    key = key.replace("-", "_").replace(" ", "_")
    return key if key in set(CRM_PROCESSING_FILTERS) else "free"


def _crm_processing_filter_is_rush_like(value):
    return _normalize_crm_shipping_filter(value) in {"rush", "high_value"}


def _crm_processing_filter_supports_unlocker(value):
    return _normalize_crm_shipping_filter(value) in {"rush", "high_value", "free", "all", "custom"}


def _crm_processing_filter_supports_order_goods(value):
    return _normalize_crm_shipping_filter(value) in set(CRM_PROCESSING_FILTERS)


def _normalize_crm_address_action(value):
    key = str(value or "").strip().lower()
    return "validate_batch" if key in {"validate_batch", "batch"} else "validate_order"


def _normalize_crm_positive_int(value, default=1, minimum=1, maximum=25):
    number = int(_safe_float(value, default))
    return max(minimum, min(number, maximum))


def _normalize_crm_batch_size(value, default=1, minimum=1, maximum=25, allow_unlimited=False):
    if value is None:
        return None if allow_unlimited else _normalize_crm_positive_int(default, default=default, minimum=minimum, maximum=maximum)
    text = str(value).strip()
    if not text:
        return None if allow_unlimited else _normalize_crm_positive_int(default, default=default, minimum=minimum, maximum=maximum)
    if text.lower() in {"all", "continuous", "unlimited"}:
        return None if allow_unlimited else _normalize_crm_positive_int(default, default=default, minimum=minimum, maximum=maximum)
    number = int(_safe_float(text, default))
    if allow_unlimited and number <= 0:
        return None
    return max(minimum, min(number, maximum))


def _crm_batch_size_display(batch_size):
    normalized_batch_size = _normalize_crm_batch_size(batch_size, default=1, minimum=1, maximum=25, allow_unlimited=True)
    return "continuous" if normalized_batch_size is None else str(normalized_batch_size)


def _crm_batch_scope_phrase(batch_size):
    normalized_batch_size = _normalize_crm_batch_size(batch_size, default=1, minimum=1, maximum=25, allow_unlimited=True)
    if normalized_batch_size is None:
        return "continuously until no orders remain"
    return f"for up to {normalized_batch_size} order(s)"


def _normalize_crm_list_url(value):
    text = str(value or "").strip()
    return text or None


def _crm_processing_value_supplied(value):
    if value is None:
        return False
    return str(value).strip() != ""


def _normalize_crm_processing_enabled(value, default=False):
    if value is None:
        return bool(default)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if not text:
        return bool(default)
    if text in {"0", "false", "no", "off"}:
        return False
    if text in {"1", "true", "yes", "on"}:
        return True
    return bool(default)


def _default_crm_processing_mode_preferences(processing_filter):
    key = _normalize_crm_shipping_filter(processing_filter or "rush")
    defaults = {
        "stock_unlocker_enabled": _crm_processing_filter_supports_unlocker(key),
        "address_validator_enabled": True,
        "product_separator_enabled": key != "813",
        "auto_splitter_enabled": key != "813",
        "order_goods_enabled": _crm_processing_filter_supports_order_goods(key),
        "shipping_bypasser_enabled": key == "813",
        "push_back_enabled": False,
    }
    if key == "all":
        defaults.update(
            {
                "stock_unlocker_enabled": True,
                "order_goods_enabled": True,
                "shipping_bypasser_enabled": False,
                "push_back_enabled": False,
            }
        )
    elif key == "free":
        defaults.update(
            {
                "stock_unlocker_enabled": True,
                "order_goods_enabled": True,
                "shipping_bypasser_enabled": False,
                "push_back_enabled": False,
            }
        )
    elif key == "813":
        defaults.update(
            {
                "stock_unlocker_enabled": False,
                "product_separator_enabled": False,
                "auto_splitter_enabled": False,
            }
        )
    return defaults


def _sanitize_crm_processing_mode_preferences(processing_filter, values=None):
    key = _normalize_crm_shipping_filter(processing_filter or "rush")
    source = values if isinstance(values, dict) else {}
    prefs = _default_crm_processing_mode_preferences(key)
    for pref_key in CRM_PROCESSING_MODE_PREF_KEYS:
        if pref_key in source:
            prefs[pref_key] = _normalize_crm_processing_enabled(source.get(pref_key), default=prefs.get(pref_key))
    if key == "rush":
        prefs["rush_contracted_steps"] = normalize_rush_contracted_steps(source.get("rush_contracted_steps"), prefs)
    if key == "813":
        prefs["stock_unlocker_enabled"] = False
        prefs["product_separator_enabled"] = False
        prefs["auto_splitter_enabled"] = False
    elif key not in {"custom", "free", "all"} and not _crm_processing_filter_is_rush_like(key):
        prefs["stock_unlocker_enabled"] = False
        prefs["order_goods_enabled"] = False
        prefs["shipping_bypasser_enabled"] = False
        prefs["push_back_enabled"] = False
    return prefs


def _normalize_crm_processing_mode_preferences(raw_preferences, migrated_filter=None, migrated_values=None):
    raw_preferences = raw_preferences if isinstance(raw_preferences, dict) else {}
    mode_preferences = {}
    for processing_filter in CRM_PROCESSING_FILTERS:
        mode_preferences[processing_filter] = _sanitize_crm_processing_mode_preferences(
            processing_filter,
            raw_preferences.get(processing_filter),
        )
    if migrated_filter:
        normalized_filter = _normalize_crm_shipping_filter(migrated_filter)
        mode_preferences[normalized_filter] = _sanitize_crm_processing_mode_preferences(
            normalized_filter,
            migrated_values,
        )
    return mode_preferences


def _apply_crm_processing_mode_preferences_to_state(state, processing_filter=None):
    normalized_filter = _normalize_crm_shipping_filter(processing_filter or state.get("processing_filter") or "rush")
    preferences = state.get("mode_preferences") if isinstance(state.get("mode_preferences"), dict) else {}
    mode_preferences = _normalize_crm_processing_mode_preferences(preferences)
    state["mode_preferences"] = mode_preferences
    state["processing_filter"] = normalized_filter
    active_preferences = mode_preferences.get(normalized_filter) or _default_crm_processing_mode_preferences(normalized_filter)
    for pref_key in CRM_PROCESSING_MODE_PREF_KEYS:
        state[pref_key] = bool(active_preferences.get(pref_key))
    state["rush_contracted_steps"] = list(active_preferences.get("rush_contracted_steps", []))
    return state


def _crm_processing_step_label(step_key):
    if step_key == "auto_process":
        return "Auto-Process"
    if step_key == "mass_emailer":
        return "Sheets Scanner"
    if step_key == "address_validator_batch":
        return "Address Validator (Batch)"
    if step_key == "product_separator":
        return "Product Separator"
    if step_key == "auto_splitter":
        return "Auto Splitter"
    if step_key == "order_goods":
        return "Order Goods"
    if step_key == "shipping_bypasser":
        return "Shipping Bypasser"
    if step_key == "push_back":
        return "Push Back"
    return "Stock Unlocker"


def _crm_processing_selected_steps_from_state(state):
    steps = []
    processing_filter = _normalize_crm_shipping_filter(state.get("processing_filter"))
    if _normalize_crm_processing_enabled(state.get("address_validator_enabled"), default=True):
        steps.append("address_validator_batch")
    if processing_filter != "813" and _normalize_crm_processing_enabled(state.get("product_separator_enabled"), default=True):
        steps.append("product_separator")
    if processing_filter != "813" and _normalize_crm_processing_enabled(state.get("auto_splitter_enabled"), default=False):
        steps.append("auto_splitter")
    rush_like = _crm_processing_filter_is_rush_like(processing_filter)
    if _crm_processing_filter_supports_unlocker(processing_filter) and _normalize_crm_processing_enabled(state.get("stock_unlocker_enabled"), default=True):
        steps.append("stock_unlocker")
    if _crm_processing_filter_supports_order_goods(processing_filter) and _normalize_crm_processing_enabled(state.get("order_goods_enabled"), default=True):
        steps.append("order_goods")
    if (rush_like or processing_filter in {"813", "custom", "free", "all"}) and _normalize_crm_processing_enabled(state.get("shipping_bypasser_enabled"), default=False):
        steps.append("shipping_bypasser")
    if (rush_like or processing_filter in {"813", "custom", "free", "all"}) and _normalize_crm_processing_enabled(state.get("push_back_enabled"), default=False):
        steps.append("push_back")
    return steps


def _crm_processing_address_list_url_for_filter(processing_filter):
    normalized_filter = _normalize_crm_shipping_filter(processing_filter)
    if normalized_filter == "813":
        return str(CRM_813_VALIDATOR_URL or CRM_SHIPPING_813_URL or "").strip() or None
    if normalized_filter == "high_value":
        return str(CRM_SHIPPING_HIGH_VALUE_URL or "").strip() or None
    if normalized_filter == "all":
        return str(CRM_SHIPPING_ALL_URL or "").strip() or None
    return None


def _crm_processing_mode_list_url_for_step(processing_filter, step_key):
    normalized_filter = _normalize_crm_shipping_filter(processing_filter)
    if step_key == "auto_splitter":
        return {
            "rush": CRM_AUTO_SPLITTER_LIST_URL_RUSH,
            "free": CRM_AUTO_SPLITTER_LIST_URL_FREE,
            "all": CRM_AUTO_SPLITTER_LIST_URL_ALL,
            "high_value": CRM_AUTO_SPLITTER_LIST_URL_HIGH_VALUE,
        }.get(normalized_filter, "") or None
    if normalized_filter == "free":
        if step_key == "shipping_bypasser":
            return str(CRM_SHIPPING_BYPASS_FREE_URL or "").strip() or None
        if step_key == "push_back":
            return str(CRM_PUSH_BACK_FREE_URL or "").strip() or None
        if step_key == "stock_unlocker":
            return str(CRM_UNLOCKER_FREE_URL or "").strip() or None
        if step_key == "order_goods":
            return str(CRM_ORDER_GOODS_FREE_URL or "").strip() or None
    if normalized_filter == "all":
        if step_key == "shipping_bypasser":
            return str(CRM_SHIPPING_BYPASS_ALL_URL or "").strip() or None
        if step_key == "push_back":
            return str(CRM_PUSH_BACK_ALL_URL or "").strip() or None
        if step_key == "stock_unlocker":
            return str(CRM_UNLOCKER_ALL_URL or "").strip() or None
        if step_key == "order_goods":
            return str(CRM_ORDER_GOODS_ALL_URL or "").strip() or None
    if normalized_filter == "high_value":
        if step_key == "address_validator_batch":
            return str(CRM_SHIPPING_HIGH_VALUE_URL or "").strip() or None
        if step_key == "product_separator":
            return str(PRODUCT_SEPARATOR_LIST_URL_HIGH_VALUE or "").strip() or None
        if step_key == "stock_unlocker":
            return str(CRM_UNLOCKER_HIGH_VALUE_URL or "").strip() or None
        if step_key == "order_goods":
            return str(CRM_ORDER_GOODS_HIGH_VALUE_URL or "").strip() or None
        if step_key == "shipping_bypasser":
            return str(CRM_SHIPPING_BYPASS_HIGH_VALUE_URL or "").strip() or None
        if step_key == "push_back":
            return str(CRM_PUSH_BACK_HIGH_VALUE_URL or "").strip() or None
        return None
    if normalized_filter != "813":
        return None
    if step_key == "address_validator_batch":
        return str(CRM_813_VALIDATOR_URL or CRM_SHIPPING_813_URL or "").strip() or None
    if step_key == "order_goods":
        return str(CRM_813_ORDER_GOODS_URL or "").strip() or None
    if step_key == "shipping_bypasser":
        return str(CRM_813_BYPASS_URL or "").strip() or None
    if step_key == "push_back":
        return str(CRM_PUSH_BACK_813_URL or "").strip() or None
    return None


def _crm_processing_push_back_list_url_for_filter(processing_filter):
    normalized_filter = _normalize_crm_shipping_filter(processing_filter)
    if normalized_filter in {"free", "all"}:
        return _crm_processing_mode_list_url_for_step(normalized_filter, "push_back")
    if normalized_filter == "813":
        return str(CRM_PUSH_BACK_813_URL or "").strip() or None
    if normalized_filter == "high_value":
        return str(CRM_PUSH_BACK_HIGH_VALUE_URL or "").strip() or None
    if normalized_filter == "rush":
        return str(CRM_PUSH_BACK_RUSH_URL or "").strip() or None
    return None


def _crm_processing_mode_url_config_key_for_step(processing_filter, step_key):
    normalized_filter = _normalize_crm_shipping_filter(processing_filter)
    if step_key == "auto_splitter":
        return {
            "rush": "CRM_AUTO_SPLITTER_LIST_URL_RUSH",
            "free": "CRM_AUTO_SPLITTER_LIST_URL_FREE",
            "all": "CRM_AUTO_SPLITTER_LIST_URL_ALL",
            "high_value": "CRM_AUTO_SPLITTER_LIST_URL_HIGH_VALUE",
        }.get(normalized_filter, "CRM_AUTO_SPLITTER_LIST_URL_RUSH")
    if normalized_filter == "free":
        if step_key == "shipping_bypasser":
            return "CRM_SHIPPING_BYPASS_FREE_URL"
        if step_key == "push_back":
            return "CRM_PUSH_BACK_FREE_URL"
        if step_key == "stock_unlocker":
            return "CRM_UNLOCKER_FREE_URL"
        if step_key == "order_goods":
            return "CRM_ORDER_GOODS_FREE_URL"
    if normalized_filter == "all":
        if step_key == "shipping_bypasser":
            return "CRM_SHIPPING_BYPASS_ALL_URL"
        if step_key == "push_back":
            return "CRM_PUSH_BACK_ALL_URL"
        if step_key == "stock_unlocker":
            return "CRM_UNLOCKER_ALL_URL"
        if step_key == "order_goods":
            return "CRM_ORDER_GOODS_ALL_URL"
    if normalized_filter == "high_value":
        if step_key == "address_validator_batch":
            return "CRM_SHIPPING_HIGH_VALUE_URL"
        if step_key == "product_separator":
            return "PRODUCT_SEPARATOR_LIST_URL_HIGH_VALUE"
        if step_key == "stock_unlocker":
            return "CRM_UNLOCKER_HIGH_VALUE_URL"
        if step_key == "order_goods":
            return "CRM_ORDER_GOODS_HIGH_VALUE_URL"
        if step_key == "shipping_bypasser":
            return "CRM_SHIPPING_BYPASS_HIGH_VALUE_URL"
        if step_key == "push_back":
            return "CRM_PUSH_BACK_HIGH_VALUE_URL"
        return "CRM_SHIPPING_HIGH_VALUE_URL"
    if step_key == "address_validator_batch":
        return "CRM_813_VALIDATOR_URL"
    if step_key == "order_goods":
        return "CRM_813_ORDER_GOODS_URL"
    if step_key == "shipping_bypasser":
        return "CRM_813_BYPASS_URL"
    if step_key == "push_back":
        return "CRM_PUSH_BACK_813_URL"
    return "CRM_813_VALIDATOR_URL"


def _crm_processing_813_url_config_key_for_step(step_key):
    return _crm_processing_mode_url_config_key_for_step("813", step_key)


def _default_crm_processing_state():
    return {
        "free_unlocker_mode_available": True,
        "expanded_unlocker_order_goods_modes_available": True,
        "stock_unlocker_enabled": True,
        "address_validator_enabled": True,
        "product_separator_enabled": True,
        "auto_splitter_enabled": True,
        "order_goods_enabled": True,
        "shipping_bypasser_enabled": False,
        "push_back_enabled": False,
        "processing_filter": "rush",
        "custom_list_url": "",
        "custom_input_type": "link",
        "custom_order_ids": [],
        "mode_preferences": {
            processing_filter: _default_crm_processing_mode_preferences(processing_filter)
            for processing_filter in CRM_PROCESSING_FILTERS
        },
        "last_run_timestamp": None,
        "last_run_success": None,
        "last_run_message": None,
        "last_run_duration_seconds": None,
        "last_filter_used": "rush",
        "last_selected_steps": ["address_validator_batch", "product_separator", "auto_splitter", "stock_unlocker", "order_goods"],
        "last_step_results": [],
        "total_runs": 0,
        "run_history": [],
        "report_sheet_scanner_available": True,
        "report_tracking_started_at": None,
        "report_totals": {},
        "report_daily": {},
        "report_mode_totals": {},
        "report_mode_daily": {},
    }


def ensure_crm_processing_state_file():
    if os.path.exists(CRM_PROCESSING_STATE_FILE):
        return
    with open(CRM_PROCESSING_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(_default_crm_processing_state(), f, indent=2)


def _crm_processing_infer_step_metrics(item):
    item = item if isinstance(item, dict) else {}
    message = str(item.get("message") or "")
    lowered = message.lower()
    order_count = None

    ratio_match = re.search(r"\bcompleted\s+\d+\s*/\s*(\d+)\s+(?:live\s+)?order", message, flags=re.I)
    if ratio_match:
        order_count = max(0, int(ratio_match.group(1)))
    if order_count is None:
        for pattern in (
            r"\bprocessed\s+(\d+)\s+order",
            r"\bchecked\s+(\d+)\s+order",
            r"\bunlocked\s+(\d+)\s+order",
            r"\bfound\s+(\d+)\s+order",
        ):
            match = re.search(pattern, message, flags=re.I)
            if match:
                order_count = max(0, int(match.group(1)))
                break
    if order_count is None and "no order" in lowered:
        order_count = 0
    if order_count is None:
        order_count = max(0, int(_safe_float(item.get("order_count"), 0)))

    error_count = None
    for pattern in (
        r"\b(\d+)\s+order\(s\)\s+(?:need|needs|needed)\s+attention",
        r"\b(\d+)\s+order\(s\)\s+require(?:s|d)?\s+manual\s+review",
        r"\b(\d+)\s+order\(s\)\s+failed",
        r"\b(\d+)\s+error",
    ):
        match = re.search(pattern, message, flags=re.I)
        if match:
            error_count = max(0, int(match.group(1)))
            break
    if error_count is None:
        error_count = max(0, int(_safe_float(item.get("error_count"), 0)))
    if not item.get("success") and error_count <= 0:
        error_count = 1

    successful_order_count = max(0, order_count - min(order_count, error_count))
    return {
        "order_count": order_count,
        "successful_order_count": successful_order_count,
        "error_count": error_count,
    }


def _crm_processing_step_metrics(step_key, payload, success, message=""):
    payload = payload if isinstance(payload, dict) else {}
    order_ids = _extract_crm_order_ids(payload)
    result_rows = []
    if step_key == "address_validator_batch":
        result_rows = _extract_crm_address_report(payload)
    elif step_key == "product_separator":
        result_rows = _build_crm_product_separator_order_results(payload)
    elif step_key == "auto_splitter":
        result_rows = payload.get("order_results") if isinstance(payload.get("order_results"), list) else []
    elif step_key == "stock_unlocker":
        result_rows = _normalize_crm_stock_order_results(
            payload.get("order_results"),
            order_ids,
            bool(success),
            str(message or payload.get("message") or ""),
        )
    elif step_key == "order_goods":
        result_rows = _build_crm_order_goods_order_results(payload)
    elif step_key == "shipping_bypasser":
        result_rows = _build_crm_shipping_bypasser_order_results(payload)
    elif step_key == "push_back":
        result_rows = _build_crm_push_back_order_results(payload)

    order_outcomes = {}
    anonymous_results = []
    for row in result_rows if isinstance(result_rows, list) else []:
        if not isinstance(row, dict):
            continue
        order_id = _normalize_crm_single_order_id(row.get("order_id"))
        status_text = str(row.get("status") or "").lower()
        row_success = bool(row.get("success")) and not bool(row.get("manual_review_required"))
        row_error = (
            not bool(row.get("success"))
            or bool(row.get("manual_review_required"))
            or "partial" in status_text
            or "attention" in status_text
        )
        if order_id:
            outcome = order_outcomes.setdefault(order_id, {"success": False, "error": False})
            outcome["success"] = bool(outcome["success"] or row_success)
            outcome["error"] = bool(outcome["error"] or row_error)
        else:
            anonymous_results.append({"success": row_success, "error": row_error})

    order_count = max(
        _extract_crm_order_count(payload),
        len(order_ids),
        len(order_outcomes) + len(anonymous_results),
    )
    successful_order_count = sum(1 for outcome in order_outcomes.values() if outcome["success"])
    successful_order_count += sum(1 for outcome in anonymous_results if outcome["success"])
    error_count = sum(1 for outcome in order_outcomes.values() if outcome["error"])
    error_count += sum(1 for outcome in anonymous_results if outcome["error"])

    if not result_rows and order_count > 0:
        successful_order_count = order_count if success else 0
        error_count = 0 if success else order_count
    elif order_count > len(order_outcomes) + len(anonymous_results):
        unclassified_count = order_count - len(order_outcomes) - len(anonymous_results)
        if success:
            successful_order_count += unclassified_count
        else:
            error_count += unclassified_count
    if not success and order_count <= 0 and error_count <= 0:
        error_count = 1

    return {
        "order_count": max(0, order_count),
        "successful_order_count": max(0, min(order_count, successful_order_count)),
        "error_count": max(0, error_count),
    }


def _normalize_crm_processing_error_details(items):
    rows = items if isinstance(items, list) else []
    cleaned = []
    seen = set()
    for item in rows[:100]:
        if not isinstance(item, dict):
            continue
        order_id = _normalize_crm_single_order_id(item.get("order_id"))
        status = str(item.get("status") or "Needs attention").strip() or "Needs attention"
        message = str(item.get("message") or "").strip()
        outcome = str(item.get("outcome") or "").strip()
        if not message:
            message = outcome or status
        detail_key = (order_id or "", status, message)
        if detail_key in seen:
            continue
        seen.add(detail_key)
        cleaned.append(
            {
                "order_id": order_id,
                "status": status,
                "message": message,
                "outcome": outcome,
            }
        )
    return cleaned


def _crm_processing_step_error_details(step_key, payload, success, message=""):
    payload = payload if isinstance(payload, dict) else {}
    if step_key == "address_validator_batch":
        result_rows = _extract_crm_address_report(payload)
    elif step_key == "product_separator":
        result_rows = _build_crm_product_separator_order_results(payload)
    elif step_key == "auto_splitter":
        result_rows = payload.get("order_results") if isinstance(payload.get("order_results"), list) else []
    elif step_key == "stock_unlocker":
        result_rows = _normalize_crm_stock_order_results(
            payload.get("order_results"),
            _extract_crm_order_ids(payload),
            bool(success),
            str(message or payload.get("message") or ""),
        )
    elif step_key == "order_goods":
        result_rows = _build_crm_order_goods_order_results(payload)
    elif step_key == "shipping_bypasser":
        result_rows = _build_crm_shipping_bypasser_order_results(payload)
    elif step_key == "push_back":
        result_rows = _build_crm_push_back_order_results(payload)
    else:
        result_rows = []

    details = []
    for row in result_rows if isinstance(result_rows, list) else []:
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "").strip()
        status_key = status.lower()
        needs_attention = (
            not bool(row.get("success"))
            or bool(row.get("manual_review_required"))
            or "partial" in status_key
            or "attention" in status_key
            or "manual review" in status_key
            or "error" in status_key
        )
        if not needs_attention:
            continue
        detail_message = str(row.get("message") or row.get("outcome") or row.get("resolution") or "").strip()
        warnings = row.get("warnings") if isinstance(row.get("warnings"), list) else []
        warning_text = "; ".join(str(item).strip() for item in warnings if str(item).strip())
        if warning_text and warning_text not in detail_message:
            detail_message = f"{detail_message} Warnings: {warning_text}".strip()
        details.append(
            {
                "order_id": row.get("order_id"),
                "status": status or ("Manual review" if row.get("manual_review_required") else "Needs attention"),
                "message": detail_message or str(message or payload.get("message") or "Failure reason was not recorded."),
                "outcome": row.get("outcome") or row.get("resolution"),
            }
        )

    if not details and not success:
        fallback_order_ids = _extract_crm_order_ids(payload)
        details.append(
            {
                "order_id": fallback_order_ids[0] if len(fallback_order_ids) == 1 else None,
                "status": "Needs attention",
                "message": str(message or payload.get("message") or "Failure reason was not recorded."),
                "outcome": payload.get("resolution") or payload.get("outcome"),
            }
        )
    return _normalize_crm_processing_error_details(details)


def _normalize_crm_processing_step_results(items):
    rows = items if isinstance(items, list) else []
    cleaned = []
    for item in rows[:20]:
        if not isinstance(item, dict):
            continue
        step_key = str(item.get("key") or "").strip()
        if step_key not in {"auto_process", "mass_emailer", "address_validator_batch", "product_separator", "auto_splitter", "stock_unlocker", "order_goods", "shipping_bypasser", "push_back"}:
            continue
        metrics = _crm_processing_infer_step_metrics(item)
        cleaned.append(
            {
                "key": step_key,
                "label": _crm_processing_step_label(step_key),
                "success": bool(item.get("success")),
                "order_count": metrics["order_count"],
                "successful_order_count": metrics["successful_order_count"],
                "error_count": metrics["error_count"],
                "duration_seconds": _normalize_duration_seconds(item.get("duration_seconds")),
                "stage_timings": _normalize_stage_timings(item.get("stage_timings")),
                "message": str(item.get("message") or ""),
                "errors": _normalize_crm_processing_error_details(item.get("errors")),
                **({"stock_issues": _normalize_crm_processing_error_details(item.get("stock_issues"))}
                   if step_key == "push_back" and item.get("stock_issues") else {}),
                **({"skipped_orders": _normalize_crm_processing_error_details(item.get("skipped_orders"))}
                   if step_key == "push_back" and item.get("skipped_orders") else {}),
                "split_orders": _normalize_crm_auto_split_orders(item) if step_key == "auto_splitter" else [],
                "screenprinting_orders": _normalize_crm_auto_split_orders({"split_orders": item.get("screenprinting_orders")}) if step_key == "product_separator" else [],
            }
        )
        if (not cleaned[-1]["success"] or cleaned[-1]["error_count"] > 0) and not cleaned[-1]["errors"]:
            cleaned[-1]["errors"] = _normalize_crm_processing_error_details(
                [
                    {
                        "status": "Needs attention",
                        "message": cleaned[-1]["message"] or "Failure reason was not recorded.",
                    }
                ]
            )
    return cleaned


def _empty_crm_processing_report_row(step_key):
    return {
        "key": step_key,
        "label": _crm_processing_step_label(step_key),
        "orders_processed": 0,
        "successful_orders": 0,
        "error_count": 0,
        "duration_seconds": 0.0,
        "run_count": 0,
    }


def _normalize_crm_processing_report_rows(raw_rows):
    source = raw_rows if isinstance(raw_rows, dict) else {}
    cleaned = {}
    for step_key in CRM_PROCESSING_REPORT_STEPS:
        raw = source.get(step_key) if isinstance(source.get(step_key), dict) else {}
        row = _empty_crm_processing_report_row(step_key)
        row["orders_processed"] = max(0, int(_safe_float(raw.get("orders_processed"), 0)))
        row["successful_orders"] = max(0, int(_safe_float(raw.get("successful_orders"), 0)))
        row["successful_orders"] = min(row["orders_processed"], row["successful_orders"])
        row["error_count"] = max(0, int(_safe_float(raw.get("error_count"), 0)))
        row["duration_seconds"] = max(0.0, _safe_float(raw.get("duration_seconds"), 0))
        row["run_count"] = max(0, int(_safe_float(raw.get("run_count"), 0)))
        cleaned[step_key] = row
    return cleaned


def _add_crm_processing_report_step(rows, result):
    if not isinstance(result, dict):
        return
    step_key = str(result.get("key") or "").strip()
    if step_key not in CRM_PROCESSING_REPORT_STEPS:
        return
    row = rows.setdefault(step_key, _empty_crm_processing_report_row(step_key))
    row["orders_processed"] += max(0, int(_safe_float(result.get("order_count"), 0)))
    row["successful_orders"] += max(0, int(_safe_float(result.get("successful_order_count"), 0)))
    row["error_count"] += max(0, int(_safe_float(result.get("error_count"), 0)))
    row["duration_seconds"] += max(0.0, _safe_float(result.get("duration_seconds"), 0))
    row["run_count"] += 1


def _crm_processing_report_from_history(history):
    totals = _normalize_crm_processing_report_rows({})
    daily = {}
    tracking_started_at = None
    for entry in reversed(history if isinstance(history, list) else []):
        if not isinstance(entry, dict):
            continue
        timestamp = str(entry.get("timestamp") or "").strip()
        try:
            day_key = datetime.fromisoformat(timestamp).date().isoformat()
        except Exception:
            continue
        if tracking_started_at is None or timestamp < tracking_started_at:
            tracking_started_at = timestamp
        day_rows = daily.setdefault(day_key, _normalize_crm_processing_report_rows({}))
        for result in _normalize_crm_processing_step_results(entry.get("step_results")):
            _add_crm_processing_report_step(totals, result)
            _add_crm_processing_report_step(day_rows, result)
    return totals, daily, tracking_started_at


def _crm_processing_sheet_scanner_history_results():
    if not os.path.exists(CRM_MASS_EMAILER_STATE_FILE):
        return []
    try:
        with open(CRM_MASS_EMAILER_STATE_FILE, "r", encoding="utf-8-sig") as handle:
            state = json.load(handle)
    except Exception:
        return []
    history = state.get("run_history") if isinstance(state, dict) and isinstance(state.get("run_history"), list) else []
    results = []
    for entry in reversed(history[:20]):
        if not isinstance(entry, dict):
            continue
        action = str(entry.get("action") or "process_queue").strip().lower()
        if action in {"scan", "scan_sheet"} or bool(entry.get("dry_run")):
            continue
        timestamp = str(entry.get("timestamp") or "").strip()
        try:
            datetime.fromisoformat(timestamp)
        except Exception:
            continue
        successful_count = max(0, int(_safe_float(entry.get("order_count"), 0)))
        error_count = max(0, int(_safe_float(entry.get("failure_count"), 0)))
        if not entry.get("success") and successful_count <= 0 and error_count <= 0:
            error_count = 1
        results.append(
            (
                timestamp,
                {
                    "key": "mass_emailer",
                    "success": bool(entry.get("success")),
                    "order_count": successful_count + error_count,
                    "successful_order_count": successful_count,
                    "error_count": error_count,
                    "duration_seconds": _normalize_duration_seconds(entry.get("duration_seconds")),
                    "message": str(entry.get("message") or ""),
                },
            )
        )
    return results


def _normalize_crm_processing_report_daily(raw_daily):
    source = raw_daily if isinstance(raw_daily, dict) else {}
    cleaned = {}
    for raw_day, raw_rows in source.items():
        try:
            day_key = datetime.fromisoformat(str(raw_day)).date().isoformat()
        except Exception:
            continue
        cleaned[day_key] = _normalize_crm_processing_report_rows(raw_rows)
    return cleaned


def _empty_crm_processing_report_mode_totals():
    return {
        processing_filter: _normalize_crm_processing_report_rows({})
        for processing_filter in CRM_PROCESSING_FILTERS
    }


def _normalize_crm_processing_report_mode_totals(raw_totals):
    source = raw_totals if isinstance(raw_totals, dict) else {}
    return {
        processing_filter: _normalize_crm_processing_report_rows(source.get(processing_filter))
        for processing_filter in CRM_PROCESSING_FILTERS
    }


def _normalize_crm_processing_report_mode_daily(raw_daily):
    source = raw_daily if isinstance(raw_daily, dict) else {}
    return {
        processing_filter: _normalize_crm_processing_report_daily(source.get(processing_filter))
        for processing_filter in CRM_PROCESSING_FILTERS
    }


def _add_crm_processing_report_mode_result_at(mode_totals, mode_daily, processing_filter, timestamp, result):
    if processing_filter not in CRM_PROCESSING_FILTERS:
        return
    try:
        day_key = datetime.fromisoformat(str(timestamp)).date().isoformat()
    except Exception:
        day_key = datetime.now().date().isoformat()
    totals = mode_totals.setdefault(processing_filter, _normalize_crm_processing_report_rows({}))
    daily = mode_daily.setdefault(processing_filter, {})
    day_rows = daily.setdefault(day_key, _normalize_crm_processing_report_rows({}))
    _add_crm_processing_report_step(totals, result)
    _add_crm_processing_report_step(day_rows, result)


def _crm_processing_report_modes_from_history(history):
    mode_totals = _empty_crm_processing_report_mode_totals()
    mode_daily = {processing_filter: {} for processing_filter in CRM_PROCESSING_FILTERS}
    for entry in history if isinstance(history, list) else []:
        if not isinstance(entry, dict):
            continue
        timestamp = str(entry.get("timestamp") or "").strip()
        processing_filter = _normalize_crm_shipping_filter(entry.get("processing_filter") or "rush")
        for result in _normalize_crm_processing_step_results(entry.get("step_results")):
            _add_crm_processing_report_mode_result_at(
                mode_totals, mode_daily, processing_filter, timestamp, result
            )
    return mode_totals, mode_daily


def _add_crm_processing_report_result_at(state, timestamp, result, processing_filter=None):
    totals = _normalize_crm_processing_report_rows(state.get("report_totals"))
    daily = _normalize_crm_processing_report_daily(state.get("report_daily"))
    try:
        day_key = datetime.fromisoformat(str(timestamp)).date().isoformat()
    except Exception:
        day_key = datetime.now().date().isoformat()
    day_rows = daily.setdefault(day_key, _normalize_crm_processing_report_rows({}))
    _add_crm_processing_report_step(totals, result)
    _add_crm_processing_report_step(day_rows, result)
    state["report_totals"] = totals
    state["report_daily"] = daily
    mode_totals = _normalize_crm_processing_report_mode_totals(state.get("report_mode_totals"))
    mode_daily = _normalize_crm_processing_report_mode_daily(state.get("report_mode_daily"))
    _add_crm_processing_report_mode_result_at(mode_totals, mode_daily, processing_filter, timestamp, result)
    state["report_mode_totals"] = mode_totals
    state["report_mode_daily"] = mode_daily
    current_tracking = str(state.get("report_tracking_started_at") or "").strip()
    timestamp_text = str(timestamp)
    if not current_tracking or timestamp_text < current_tracking:
        state["report_tracking_started_at"] = timestamp_text


def _append_crm_processing_report(state, timestamp, step_results, processing_filter=None):
    for result in _normalize_crm_processing_step_results(step_results):
        _add_crm_processing_report_result_at(state, timestamp, result, processing_filter=processing_filter)


def _record_crm_processing_report_result(timestamp, result, processing_filter=None):
    ensure_crm_processing_state_file()
    with crm_processing_state_lock:
        state = load_crm_processing_state()
        _add_crm_processing_report_result_at(state, timestamp, result, processing_filter=processing_filter)
        save_crm_processing_state(state)


def _crm_processing_report_summary(rows):
    normalized = _normalize_crm_processing_report_rows(rows)
    ordered_rows = [normalized[step_key] for step_key in CRM_PROCESSING_REPORT_STEPS]
    for row in ordered_rows:
        row["duration_seconds"] = round(row["duration_seconds"], 1)
    return {
        "rows": ordered_rows,
        "total_orders_processed": sum(row["orders_processed"] for row in ordered_rows),
        "total_successful_orders": sum(row["successful_orders"] for row in ordered_rows),
        "total_errors": sum(row["error_count"] for row in ordered_rows),
        "total_duration_seconds": round(sum(row["duration_seconds"] for row in ordered_rows), 1),
        "total_runs": sum(row["run_count"] for row in ordered_rows),
    }


def _crm_processing_report_periods(totals, daily, now):
    daily = _normalize_crm_processing_report_daily(daily)
    today = now.date()
    week_start = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)

    def _rows_for_period(start_date):
        rows = _normalize_crm_processing_report_rows({})
        for day_key, day_rows in daily.items():
            try:
                day_value = datetime.fromisoformat(day_key).date()
            except Exception:
                continue
            if start_date <= day_value <= today:
                for step_key in CRM_PROCESSING_REPORT_STEPS:
                    source = day_rows.get(step_key) or {}
                    target = rows[step_key]
                    for field in ("orders_processed", "successful_orders", "error_count", "duration_seconds", "run_count"):
                        target[field] += source.get(field, 0)
        return rows

    return {
        "daily": _crm_processing_report_summary(_rows_for_period(today)),
        "weekly": _crm_processing_report_summary(_rows_for_period(week_start)),
        "monthly": _crm_processing_report_summary(_rows_for_period(month_start)),
        "all": _crm_processing_report_summary(totals),
    }


def _build_crm_processing_report(state, now=None):
    now = now or datetime.now()
    all_periods = _crm_processing_report_periods(state.get("report_totals"), state.get("report_daily"), now)
    mode_totals = _normalize_crm_processing_report_mode_totals(state.get("report_mode_totals"))
    mode_daily = _normalize_crm_processing_report_mode_daily(state.get("report_mode_daily"))
    filters = {"all_reports": all_periods}
    filters.update({
        processing_filter: _crm_processing_report_periods(
            mode_totals.get(processing_filter), mode_daily.get(processing_filter), now
        )
        for processing_filter in CRM_PROCESSING_FILTERS
    })

    return {
        "tracking_started_at": state.get("report_tracking_started_at"),
        # Kept for existing clients; new clients should select from filters.
        "periods": all_periods,
        "filters": filters,
    }


def _crm_processing_state_for_response(state):
    public_state = dict(state or {})
    public_state.pop("report_totals", None)
    public_state.pop("report_daily", None)
    public_state.pop("report_mode_totals", None)
    public_state.pop("report_mode_daily", None)
    return public_state


def load_crm_processing_state():
    state = _default_crm_processing_state()
    loaded_has_mode_preferences = False
    loaded_free_unlocker_mode_available = False
    loaded_expanded_modes_available = False
    loaded_has_processing_report = False
    loaded_has_processing_report_modes = False
    loaded_has_sheet_scanner_report = False
    if os.path.exists(CRM_PROCESSING_STATE_FILE):
        try:
            with open(CRM_PROCESSING_STATE_FILE, "r", encoding="utf-8-sig") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                loaded_has_mode_preferences = isinstance(loaded.get("mode_preferences"), dict)
                loaded_free_unlocker_mode_available = bool(loaded.get("free_unlocker_mode_available"))
                loaded_expanded_modes_available = bool(loaded.get("expanded_unlocker_order_goods_modes_available"))
                loaded_has_processing_report = "report_totals" in loaded
                loaded_has_processing_report_modes = (
                    "report_mode_totals" in loaded and "report_mode_daily" in loaded
                )
                loaded_has_sheet_scanner_report = bool(loaded.get("report_sheet_scanner_available"))
                state.update(loaded)
        except Exception as e:
            logger.warning("Could not read %s: %s", CRM_PROCESSING_STATE_FILE, e)

    state.pop("mass_emailer_enabled", None)
    state["stock_unlocker_enabled"] = _normalize_crm_processing_enabled(state.get("stock_unlocker_enabled"), default=True)
    state["address_validator_enabled"] = _normalize_crm_processing_enabled(state.get("address_validator_enabled"), default=True)
    state["product_separator_enabled"] = _normalize_crm_processing_enabled(state.get("product_separator_enabled"), default=True)
    state["auto_splitter_enabled"] = _normalize_crm_processing_enabled(state.get("auto_splitter_enabled"), default=True)
    state["order_goods_enabled"] = _normalize_crm_processing_enabled(state.get("order_goods_enabled"), default=True)
    state["shipping_bypasser_enabled"] = _normalize_crm_processing_enabled(state.get("shipping_bypasser_enabled"), default=False)
    state["push_back_enabled"] = _normalize_crm_processing_enabled(state.get("push_back_enabled"), default=False)
    state["processing_filter"] = _normalize_crm_shipping_filter(state.get("processing_filter") or "rush")
    state["last_filter_used"] = _normalize_crm_shipping_filter(state.get("last_filter_used") or state.get("processing_filter") or "rush")
    migrated_values = {pref_key: state.get(pref_key) for pref_key in CRM_PROCESSING_MODE_PREF_KEYS}
    raw_mode_preferences = state.get("mode_preferences")
    if loaded_has_mode_preferences and not loaded_free_unlocker_mode_available:
        raw_mode_preferences = dict(raw_mode_preferences)
        free_preferences = dict(raw_mode_preferences.get("free") or {})
        free_preferences["stock_unlocker_enabled"] = True
        raw_mode_preferences["free"] = free_preferences
    if loaded_has_mode_preferences and not loaded_expanded_modes_available:
        raw_mode_preferences = dict(raw_mode_preferences)
        free_preferences = dict(raw_mode_preferences.get("free") or {})
        free_preferences["order_goods_enabled"] = True
        raw_mode_preferences["free"] = free_preferences
        all_preferences = dict(raw_mode_preferences.get("all") or {})
        all_preferences["stock_unlocker_enabled"] = True
        all_preferences["order_goods_enabled"] = True
        raw_mode_preferences["all"] = all_preferences
    state["free_unlocker_mode_available"] = True
    state["expanded_unlocker_order_goods_modes_available"] = True
    state["mode_preferences"] = _normalize_crm_processing_mode_preferences(
        raw_mode_preferences,
        migrated_filter=state["processing_filter"] if not loaded_has_mode_preferences else None,
        migrated_values=migrated_values if not loaded_has_mode_preferences else None,
    )
    _apply_crm_processing_mode_preferences_to_state(state)
    state["last_selected_steps"] = _normalize_crm_processing_step_results(
        [{"key": step} for step in (state.get("last_selected_steps") if isinstance(state.get("last_selected_steps"), list) else [])]
    )
    state["last_selected_steps"] = [item["key"] for item in state["last_selected_steps"]]
    state["last_step_results"] = _normalize_crm_processing_step_results(state.get("last_step_results"))
    state["last_run_duration_seconds"] = _normalize_duration_seconds(state.get("last_run_duration_seconds"))
    state["total_runs"] = max(0, int(_safe_float(state.get("total_runs"), 0)))
    history = state.get("run_history") if isinstance(state.get("run_history"), list) else []
    cleaned_history = []
    for entry in history[:20]:
        if not isinstance(entry, dict):
            continue
        row = dict(entry)
        row["processing_filter"] = _normalize_crm_shipping_filter(row.get("processing_filter") or state.get("processing_filter") or "rush")
        row["selected_steps"] = _normalize_crm_processing_step_results(
            [{"key": step} for step in (row.get("selected_steps") if isinstance(row.get("selected_steps"), list) else [])]
        )
        row["selected_steps"] = [item["key"] for item in row["selected_steps"]]
        row["step_results"] = _normalize_crm_processing_step_results(row.get("step_results"))
        row["duration_seconds"] = _normalize_duration_seconds(row.get("duration_seconds"))
        row["success"] = bool(row.get("success") if row.get("success") is not None else False)
        row["message"] = str(row.get("message") or "")
        cleaned_history.append(row)
    state["run_history"] = cleaned_history
    if loaded_has_processing_report:
        state["report_totals"] = _normalize_crm_processing_report_rows(state.get("report_totals"))
        state["report_daily"] = _normalize_crm_processing_report_daily(state.get("report_daily"))
    else:
        report_totals, report_daily, tracking_started_at = _crm_processing_report_from_history(cleaned_history)
        state["report_totals"] = report_totals
        state["report_daily"] = report_daily
        state["report_tracking_started_at"] = tracking_started_at
    if loaded_has_processing_report_modes:
        state["report_mode_totals"] = _normalize_crm_processing_report_mode_totals(state.get("report_mode_totals"))
        state["report_mode_daily"] = _normalize_crm_processing_report_mode_daily(state.get("report_mode_daily"))
    else:
        state["report_mode_totals"], state["report_mode_daily"] = _crm_processing_report_modes_from_history(cleaned_history)
    if not loaded_has_sheet_scanner_report:
        for scanner_timestamp, scanner_result in _crm_processing_sheet_scanner_history_results():
            _add_crm_processing_report_result_at(state, scanner_timestamp, scanner_result)
    state["report_sheet_scanner_available"] = True
    tracking_started_at = str(state.get("report_tracking_started_at") or "").strip()
    state["report_tracking_started_at"] = tracking_started_at or None
    return state


def save_crm_processing_state(state):
    with open(CRM_PROCESSING_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def _crm_processing_runtime_snapshot():
    with crm_processing_runtime_lock:
        return dict(crm_processing_runtime)


def _crm_processing_order_progress(current, total, source=""):
    current_int = max(0, int(_safe_float(current, 0)))
    total_int = max(0, int(_safe_float(total, 0)))
    if total_int <= 0:
        return None
    current_int = min(current_int, total_int)
    payload = {
        "current": current_int,
        "total": total_int,
        "label": f"{current_int}/{total_int}",
    }
    if source:
        payload["source"] = str(source)
    return payload


def _crm_processing_order_progress_from_runtime(runtime, source=""):
    if not isinstance(runtime, dict) or not runtime.get("running"):
        return None

    progress = _crm_processing_order_progress(
        runtime.get("currentOrderIndex"),
        runtime.get("totalOrderCount") or runtime.get("orderCount"),
        source=source,
    )
    if progress:
        return progress

    match = re.search(r"\((\d+)\s*/\s*(\d+)\)", str(runtime.get("lastMessage") or ""))
    if match:
        return _crm_processing_order_progress(match.group(1), match.group(2), source=source)
    return None


def _crm_processing_current_order_progress(current_step):
    step = str(current_step or "").strip()
    if step == "product_separator":
        return _crm_processing_order_progress_from_runtime(_crm_product_separator_runtime_snapshot(), source=step)
    if step == "auto_splitter":
        return _crm_processing_order_progress_from_runtime(_crm_auto_splitter_runtime_snapshot(), source=step)
    if step == "order_goods":
        return _crm_processing_order_progress_from_runtime(_crm_order_goods_runtime_snapshot(), source=step)
    if step == "shipping_bypasser":
        return _crm_processing_order_progress_from_runtime(_crm_shipping_bypasser_runtime_snapshot(), source=step)
    if step == "push_back":
        return _crm_processing_order_progress_from_runtime(_crm_push_back_runtime_snapshot(), source=step)
    if step == "address_validator_batch":
        return _crm_processing_order_progress_from_runtime(_crm_address_runtime_snapshot(), source=step)
    return None


def _read_automation_status_file():
    if not os.path.exists(AUTOMATION_STATUS_FILE):
        return {}
    try:
        with open(AUTOMATION_STATUS_FILE, "r", encoding="utf-8-sig") as handle:
            payload = json.load(handle)
        return payload if isinstance(payload, dict) else {}
    except Exception:
        return {}


def _automation_status_name_matches(payload, expected_names):
    expected = {
        str(name or "").strip().lower()
        for name in (expected_names if isinstance(expected_names, (list, tuple, set)) else [expected_names])
        if str(name or "").strip()
    }
    actual = str((payload or {}).get("automation_name") or "").strip().lower()
    return bool(actual and actual in expected)


def _merge_live_automation_status(runtime, expected_names):
    runtime = dict(runtime or {})
    if not runtime.get("running"):
        return runtime
    status = _read_automation_status_file()
    if not _automation_status_name_matches(status, expected_names):
        return runtime

    message = str(status.get("message") or "").strip()
    if message:
        runtime["lastMessage"] = message
    stage = str(status.get("stage") or "").strip()
    if stage:
        runtime["currentStage"] = stage
    target_order_id = _normalize_crm_single_order_id(status.get("order_id"))
    if target_order_id:
        runtime["targetOrderId"] = target_order_id

    progress = status.get("progress") if isinstance(status.get("progress"), dict) else {}
    normalized_progress = _crm_processing_order_progress(progress.get("current"), progress.get("total"))
    if normalized_progress:
        runtime["currentOrderIndex"] = normalized_progress["current"]
        runtime["totalOrderCount"] = normalized_progress["total"]
        runtime["currentOrderProgress"] = normalized_progress
    return runtime


def _build_crm_processing_summary(step_results):
    results = _normalize_crm_processing_step_results(step_results)
    if not results:
        return False, "Automate Processing did not run any automation."
    failed = [
        item
        for item in results
        if not item.get("success") or item.get("error_count", 0) > 0 or item.get("errors")
    ]
    if not failed:
        labels = ", ".join(item["label"] for item in results)
        return True, f"Automate Processing completed successfully: {labels}."
    failure_labels = []
    for item in failed:
        label = item["label"]
        errors = item.get("errors") if isinstance(item.get("errors"), list) else []
        anonymous_error = next(
            (
                str(error.get("message") or "").strip()
                for error in errors
                if isinstance(error, dict)
                and not _normalize_crm_single_order_id(error.get("order_id"))
                and str(error.get("message") or "").strip()
            ),
            "",
        )
        failure_labels.append(f"{label} ({anonymous_error})" if anonymous_error else label)
    if len(failed) == len(results):
        labels = ", ".join(failure_labels)
        return False, f"Automate Processing finished with failures: {labels}."
    failed_labels = ", ".join(failure_labels)
    return False, f"Automate Processing completed with partial success. Needs attention: {failed_labels}."


def _persist_crm_processing_run_result(success, message, selected_steps, step_results, processing_filter="rush", custom_list_url=None, custom_input_type=None, custom_order_ids=None):
    ensure_crm_processing_state_file()
    timestamp = datetime.now().isoformat()
    normalized_steps = [
        step
        for step in selected_steps
        if step in {"stock_unlocker", "address_validator_batch", "product_separator", "auto_splitter", "order_goods", "shipping_bypasser", "push_back"}
    ]
    normalized_results = _normalize_crm_processing_step_results(step_results)
    normalized_filter = _normalize_crm_shipping_filter(processing_filter)
    duration_seconds = _runtime_duration_seconds(_crm_processing_runtime_snapshot())

    with crm_processing_state_lock:
        state = load_crm_processing_state()
        state["last_run_timestamp"] = timestamp
        state["last_run_success"] = bool(success)
        state["last_run_message"] = str(message)
        state["last_run_duration_seconds"] = duration_seconds
        state["last_filter_used"] = normalized_filter
        state["last_selected_steps"] = normalized_steps
        state["last_step_results"] = normalized_results
        state["total_runs"] = max(0, int(_safe_float(state.get("total_runs"), 0))) + 1
        entry = {
            "timestamp": timestamp,
            "success": bool(success),
            "processing_filter": normalized_filter,
            "selected_steps": normalized_steps,
            "step_results": normalized_results,
            "duration_seconds": duration_seconds,
            "message": str(message),
        }
        if normalized_filter == "custom":
            entry["custom_input_type"] = custom_input_type or "link"
            if entry["custom_input_type"] == "orders":
                entry["custom_order_ids"] = list(custom_order_ids or [])
            else:
                entry["custom_list_url"] = custom_list_url
        history = state.get("run_history") if isinstance(state.get("run_history"), list) else []
        state["run_history"] = [entry] + history[:19]
        _append_crm_processing_report(state, timestamp, normalized_results, processing_filter=normalized_filter)
        save_crm_processing_state(state)

    return state


def _start_crm_runtime(dry_run=False, last_message="Stock Unlocker queued."):
    with crm_runtime_lock:
        crm_runtime["running"] = True
        crm_runtime["startedAt"] = datetime.now().isoformat()
        crm_runtime["completedAt"] = None
        crm_runtime["lastAction"] = "unlock_all"
        crm_runtime["dryRun"] = bool(dry_run)
        crm_runtime["lastMessage"] = str(last_message)
        crm_runtime["lastSuccess"] = None
        crm_runtime["attempt"] = 0
        crm_runtime["attemptsPlanned"] = max(1, CRM_MAX_RETRIES + 1)


def _finish_crm_runtime(ok, message, state, release_lock=True):
    with crm_runtime_lock:
        crm_runtime["running"] = False
        crm_runtime["completedAt"] = datetime.now().isoformat()
        crm_runtime["lastMessage"] = str(message)
        crm_runtime["lastSuccess"] = bool(ok)
        crm_runtime["stateSnapshot"] = state
    if release_lock and crm_lock.locked():
        crm_lock.release()


def _start_crm_address_runtime(
    *,
    dry_run=False,
    action="validate_order",
    target_order_id=None,
    active_filter="free",
    list_url=None,
    batch_size=None,
    parallel_workers=1,
    last_message="Address Validator queued.",
):
    with crm_address_runtime_lock:
        crm_address_runtime["running"] = True
        crm_address_runtime["startedAt"] = datetime.now().isoformat()
        crm_address_runtime["completedAt"] = None
        crm_address_runtime["lastAction"] = _normalize_crm_address_action(action)
        crm_address_runtime["targetOrderId"] = _normalize_crm_single_order_id(target_order_id)
        crm_address_runtime["activeFilter"] = _normalize_crm_shipping_filter(active_filter)
        crm_address_runtime["listUrl"] = _normalize_crm_list_url(list_url)
        crm_address_runtime["batchSize"] = _normalize_crm_batch_size(batch_size, default=0, minimum=1, maximum=25, allow_unlimited=True)
        crm_address_runtime["parallelWorkers"] = _normalize_crm_positive_int(parallel_workers, default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)
        if crm_address_runtime["batchSize"] is not None:
            crm_address_runtime["parallelWorkers"] = min(crm_address_runtime["parallelWorkers"], crm_address_runtime["batchSize"])
        crm_address_runtime["orderCount"] = 0
        crm_address_runtime["refreshPasses"] = 0
        crm_address_runtime["dryRun"] = bool(dry_run)
        crm_address_runtime["lastMessage"] = str(last_message)
        crm_address_runtime["lastSuccess"] = None
        crm_address_runtime["attempt"] = 0
        crm_address_runtime["attemptsPlanned"] = _crm_address_total_attempts(action)


def _finish_crm_address_runtime(ok, message, payload, state, release_lock=True):
    with crm_address_runtime_lock:
        crm_address_runtime["running"] = False
        crm_address_runtime["completedAt"] = datetime.now().isoformat()
        crm_address_runtime["lastMessage"] = _automation_runtime_display_message("crm.address_validator", ok, message, payload)
        crm_address_runtime["lastSuccess"] = bool(ok)
        crm_address_runtime["orderCount"] = _extract_crm_order_count(payload if isinstance(payload, dict) else {})
        crm_address_runtime["refreshPasses"] = max(0, int(_safe_float(payload.get("refresh_passes") if isinstance(payload, dict) else 0, 0)))
        crm_address_runtime["stateSnapshot"] = state
    if release_lock and crm_lock.locked():
        crm_lock.release()


def _crm_address_total_attempts(action):
    normalized_action = _normalize_crm_address_action(action)
    if normalized_action == "validate_batch":
        # Batch runs already handle browser/session retries internally and should
        # not replay the whole batch from the server layer.
        return 1
    return max(1, CRM_MAX_RETRIES + 1)


def _crm_address_worker_timeout(action="validate_order", batch_size=1, parallel_workers=1):
    base_timeout = max(180, CRM_ACTION_TIMEOUT * 12)
    normalized_action = _normalize_crm_address_action(action)
    if normalized_action != "validate_batch":
        return base_timeout

    normalized_batch_size = _normalize_crm_batch_size(batch_size, default=1, minimum=1, maximum=25, allow_unlimited=True)
    normalized_parallel_workers = _normalize_crm_positive_int(parallel_workers, default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)
    if normalized_batch_size is None:
        return max(base_timeout, CRM_ADDRESS_CONTINUOUS_BATCH_TIMEOUT_SECONDS)
    normalized_parallel_workers = min(normalized_parallel_workers, normalized_batch_size)
    waves = max(1, math.ceil(normalized_batch_size / max(1, normalized_parallel_workers)))
    extra_wave_timeout = max(120, CRM_ACTION_TIMEOUT * 8)
    return base_timeout + max(0, waves - 1) * extra_wave_timeout


def _crm_shipping_filter_label(value):
    key = _normalize_crm_shipping_filter(value)
    if key == "custom":
        return "Custom List"
    if key == "813":
        return "813 Orders"
    if key == "high_value":
        return "High Value Orders"
    if key == "all":
        return "All Invalid-Address Orders"
    return "Rush Orders" if key == "rush" else "Free Ship Orders"


def _is_crm_transient_failure(message, payload):
    if isinstance(payload, dict) and payload.get("stopped") is True:
        return False
    if "force-stopped" in str(message or "").lower() or "force stopped" in str(message or "").lower():
        return False
    text = f"{message} {json.dumps(payload, default=str) if isinstance(payload, dict) else payload}".lower()
    if SALESFORCE_EMAIL_FAILURE_MARKER.lower() in text:
        return False
    if isinstance(payload, dict) and payload.get("retryable") is True:
        return True
    signals = (
        "timeout",
        "timed out",
        "renderer",
        "session not created",
        "devtoolsactiveport",
        "chrome failed to start",
        "navigation",
        "dns",
        "connection",
        "invalid session id",
        "disconnected: not connected to devtools",
        "unable to discover open pages",
    )
    return any(signal in text for signal in signals)


def _crm_processing_hold_environment(held_order_ids):
    return {HELD_CRM_ORDER_IDS_ENV: ",".join(sorted(held_order_ids))}


def _execute_crm_worker(dry_run=False, list_url=None, order_id=None, held_order_ids=()):
    args = ["--action", "unlock_all"]
    if order_id is not None:
        if not re.fullmatch(r"[0-9]{7}", str(order_id)):
            raise ValueError("Stock Unlocker requires a seven-digit order ID.")
        args.extend(["--order-id", str(order_id)])
    if list_url:
        args.extend(["--list-url", str(list_url)])
    if dry_run:
        args.append("--dry-run")
        args.append("--visible")
    timeout = max(600, CRM_ACTION_TIMEOUT * 40) if held_order_ids else max(180, CRM_ACTION_TIMEOUT * 12)
    return _run_script(CRM_SCRIPT, args, "CRMUnlock", timeout=timeout, show_terminal=bool(dry_run),
                       env_overrides=_crm_processing_hold_environment(held_order_ids))


def _persist_crm_run_result(ok, message, payload, dry_run=False):
    ensure_crm_state_file()
    timestamp = datetime.now().isoformat()
    order_count = _extract_crm_order_count(payload)
    order_ids = _extract_crm_order_ids(payload)
    duration_seconds = _normalize_duration_seconds(payload.get("duration_seconds") if isinstance(payload, dict) else None)
    if duration_seconds is None:
        duration_seconds = _runtime_duration_seconds(_crm_runtime_snapshot())

    with crm_state_lock:
        state = load_crm_state()
        state["last_run_timestamp"] = timestamp
        state["last_run_success"] = bool(ok)
        state["last_run_message"] = str(message)
        state["last_run_duration_seconds"] = duration_seconds
        state["last_order_count"] = order_count
        state["last_order_ids"] = order_ids
        state["total_runs"] = max(0, int(_safe_float(state.get("total_runs"), 0))) + 1
        if ok and not dry_run:
            state["total_orders_processed"] = (
                max(0, int(_safe_float(state.get("total_orders_processed"), 0))) + order_count
            )
        entry = {
            "timestamp": timestamp,
            "automation_key": "stock_unlocker",
            "automation_label": "Stock Unlocker",
            "success": bool(ok),
            "order_count": order_count,
            "order_ids": order_ids,
            "order_results": _normalize_crm_stock_order_results([], order_ids, ok, message),
            "duration_seconds": duration_seconds,
            "message": str(message),
            "dry_run": bool(dry_run),
        }
        history = state.get("run_history") if isinstance(state.get("run_history"), list) else []
        state["run_history"] = [entry] + history[:19]
        save_crm_state(state)

    _audit_result("crm.unlock_orders", ok, message)
    return state


def _persist_crm_order_goods_run_result(ok, message, payload, dry_run=False):
    ensure_crm_state_file()
    timestamp = datetime.now().isoformat()
    order_count = _extract_crm_order_count(payload)
    order_ids = _extract_crm_order_ids(payload)
    order_results = _build_crm_order_goods_order_results(payload)
    duration_seconds = _normalize_duration_seconds(payload.get("duration_seconds") if isinstance(payload, dict) else None)
    if duration_seconds is None:
        duration_seconds = _runtime_duration_seconds(_crm_order_goods_runtime_snapshot())
    stage_timings = _normalize_stage_timings(payload.get("stage_timings") if isinstance(payload, dict) else [])
    parallel_workers = _normalize_crm_positive_int(
        payload.get("parallel_workers") if isinstance(payload, dict) else 1,
        default=1,
        minimum=1,
        maximum=CRM_ORDER_GOODS_MAX_PARALLEL_WORKERS,
    )

    with crm_state_lock:
        state = load_crm_state()
        state["last_run_timestamp"] = timestamp
        state["last_run_success"] = bool(ok)
        state["last_run_message"] = str(message)
        state["last_run_duration_seconds"] = duration_seconds
        state["last_stage_timings"] = stage_timings
        state["last_order_count"] = order_count
        state["last_order_ids"] = order_ids
        state["last_order_goods_parallel_workers"] = parallel_workers
        state["total_runs"] = max(0, int(_safe_float(state.get("total_runs"), 0))) + 1
        if ok and not dry_run:
            state["total_orders_processed"] = (
                max(0, int(_safe_float(state.get("total_orders_processed"), 0))) + order_count
            )
        entry = {
            "timestamp": timestamp,
            "automation_key": "order_goods",
            "automation_label": "Rush Order Goods",
            "success": bool(ok),
            "order_count": order_count,
            "order_ids": order_ids,
            "parallel_workers": parallel_workers,
            "order_results": order_results,
            "duration_seconds": duration_seconds,
            "stage_timings": stage_timings,
            "message": str(message),
            "dry_run": bool(dry_run),
        }
        history = state.get("run_history") if isinstance(state.get("run_history"), list) else []
        state["run_history"] = [entry] + history[:19]
        save_crm_state(state)

    return state


def _run_crm_unlock_with_retry(dry_run=False, list_url=None, order_id=None, held_order_ids=()):
    total_attempts = max(1, CRM_MAX_RETRIES + 1)
    delay_seconds = max(0, CRM_RETRY_DELAY_SECONDS)
    last_result = (False, "CRM unlock did not run.", {"success": False, "message": "CRM unlock did not run."})

    for attempt in range(1, total_attempts + 1):
        if _automation_stop_is_blocking():
            msg = _force_stop_message("CRMUnlock")
            return False, msg, {"success": False, "message": msg, "stopped": True}
        with crm_runtime_lock:
            crm_runtime["attempt"] = attempt
            crm_runtime["attemptsPlanned"] = total_attempts
            crm_runtime["lastMessage"] = f"Attempt {attempt} of {total_attempts} started."

        log_automation_event(
            "crm.unlock_orders",
            "STARTED",
            f"Attempt {attempt}/{total_attempts} started. dry_run={bool(dry_run)}",
            source="server.py",
        )
        worker_options = {"dry_run": dry_run, "list_url": list_url}
        if order_id is not None:
            worker_options["order_id"] = order_id
        if held_order_ids:
            worker_options["held_order_ids"] = held_order_ids
        ok, message, payload = _execute_crm_worker(**worker_options)
        last_result = (ok, message, payload)

        with crm_runtime_lock:
            crm_runtime["lastMessage"] = str(message)
            crm_runtime["lastSuccess"] = bool(ok)

        if ok:
            return last_result

        if attempt < total_attempts and _is_crm_transient_failure(message, payload):
            retry_message = f"Attempt {attempt} failed with a transient error. Retrying in {delay_seconds}s. {message}"
            log_automation_event("crm.unlock_orders", "RETRY", retry_message, source="server.py")
            with crm_runtime_lock:
                crm_runtime["lastMessage"] = retry_message
            time.sleep(delay_seconds)
            continue

        return last_result

    return last_result


def _crm_run_thread(dry_run=False):
    ok = False
    message = "CRM run did not start."
    payload = {"success": False, "message": message}
    try:
        ok, message, payload = _run_crm_unlock_with_retry(dry_run=dry_run)
    except Exception as e:
        logger.exception("CRM background run failed unexpectedly")
        ok = False
        message = str(e)
        payload = {"success": False, "message": message, "error_type": type(e).__name__}
    finally:
        state = _persist_crm_run_result(ok, message, payload, dry_run=dry_run)
        _finish_crm_runtime(ok, message, state, release_lock=True)


def start_crm_run(dry_run=False):
    ensure_crm_state_file()
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress."

    _start_crm_runtime(dry_run=dry_run, last_message="Stock Unlocker queued.")
    threading.Thread(target=_crm_run_thread, args=(dry_run,), daemon=True).start()
    return True, ("Stock Unlocker dry run started." if dry_run else "Stock Unlocker started.")


def get_crm_status_payload():
    ensure_crm_state_file()
    with crm_state_lock:
        state = load_crm_state()
    runtime = _crm_runtime_snapshot()
    return {
        "success": True,
        "running": bool(runtime.get("running")),
        "runtime": runtime,
        "state": state,
    }


def get_crm_state_payload():
    ensure_crm_state_file()
    with crm_state_lock:
        state = load_crm_state()
    return {"success": True, "state": state}


def clear_crm_history():
    ensure_crm_state_file()
    with crm_state_lock:
        state = load_crm_state()
        state["run_history"] = []
        save_crm_state(state)
    with crm_runtime_lock:
        crm_runtime["stateSnapshot"] = state
    return True, "Stock tools history cleared."


def clear_crm_auto_splitter_history():
    ensure_crm_state_file()
    with crm_state_lock:
        state = load_crm_state()
        history = state.get("run_history") if isinstance(state.get("run_history"), list) else []
        state["run_history"] = [
            row for row in history
            if str(row.get("automation_key") or "") != "auto_splitter"
        ]
        save_crm_state(state)
    return True, "Auto Splitter history cleared."


def _default_crm_address_state():
    return {
        "active_filter": "free",
        "last_filter_used": "free",
        "last_action": "validate_order",
        "last_run_timestamp": None,
        "last_run_success": None,
        "last_run_message": None,
        "last_run_duration_seconds": None,
        "last_order_id": None,
        "last_order_count": 0,
        "last_order_ids": [],
        "last_batch_size": None,
        "last_parallel_workers": 1,
        "last_stage_timings": [],
        "saved_batch_size": None,
        "saved_parallel_workers": 1,
        "last_refresh_passes": 0,
        "last_list_url": None,
        "last_resolution": None,
        "last_manual_review_required": None,
        "last_report": [],
        "total_runs": 0,
        "run_history": [],
    }


def ensure_crm_address_state_file():
    if os.path.exists(CRM_ADDRESS_STATE_FILE):
        return
    with open(CRM_ADDRESS_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(_default_crm_address_state(), f, indent=2)


def _extract_crm_address_report(payload):
    if not isinstance(payload, dict):
        return []
    raw = payload.get("report")
    if not isinstance(raw, list):
        return []
    fallback_order_id = _normalize_crm_single_order_id(payload.get("target_order_id") or payload.get("order_id") or payload.get("last_order_id"))
    cleaned = []
    for item in raw[:CRM_ADDRESS_REPORT_MAX_ITEMS]:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        row["order_id"] = _normalize_crm_single_order_id(row.get("order_id")) or fallback_order_id
        row["warnings"] = row.get("warnings") if isinstance(row.get("warnings"), list) else []
        row["duration_seconds"] = _normalize_duration_seconds(row.get("duration_seconds") or row.get("session_duration_seconds"))
        row["session_duration_seconds"] = row["duration_seconds"]
        cleaned.append(row)
    return cleaned


def _extract_crm_address_order_id(payload):
    if not isinstance(payload, dict):
        return None
    direct = _normalize_crm_single_order_id(payload.get("target_order_id"))
    if direct:
        return direct
    order_ids = payload.get("order_ids") if isinstance(payload.get("order_ids"), list) else []
    if order_ids:
        normalized = _normalize_crm_single_order_id(order_ids[0])
        if normalized:
            return normalized
    report = _extract_crm_address_report(payload)
    if report:
        return _normalize_crm_single_order_id(report[0].get("order_id"))
    return None


def _load_last_result_payload():
    if not os.path.exists(RESULT_FILE):
        return None
    try:
        with open(RESULT_FILE, "r", encoding="utf-8-sig") as f:
            loaded = json.load(f)
        return loaded if isinstance(loaded, dict) else None
    except Exception:
        return None


def _report_addresses_match(left, right):
    if not isinstance(left, dict) or not isinstance(right, dict):
        return False
    return (
        str(left.get("original_address_text") or "").strip() == str(right.get("original_address_text") or "").strip()
        and str(left.get("final_address_text") or "").strip() == str(right.get("final_address_text") or "").strip()
        and str(left.get("message") or "").strip() == str(right.get("message") or "").strip()
    )


def _backfill_crm_address_state_from_last_result(state):
    if not isinstance(state, dict):
        return state
    last_result = _load_last_result_payload()
    if not isinstance(last_result, dict):
        return state
    if str(last_result.get("action") or "") != "validate_order":
        return state
    backfill_order_id = _extract_crm_address_order_id(last_result)
    report = _extract_crm_address_report(last_result)
    if not backfill_order_id or not report:
        return state

    changed = False
    state_last_report = state.get("last_report") if isinstance(state.get("last_report"), list) else []
    if state_last_report and _report_addresses_match(state_last_report[0], report[0]):
        if not state.get("last_order_id"):
            state["last_order_id"] = backfill_order_id
            changed = True
        for row in state_last_report:
            if not row.get("order_id"):
                row["order_id"] = backfill_order_id
                changed = True

    history = state.get("run_history") if isinstance(state.get("run_history"), list) else []
    for entry in history:
        rows = entry.get("report") if isinstance(entry.get("report"), list) else []
        if rows and _report_addresses_match(rows[0], report[0]):
            if not entry.get("order_id"):
                entry["order_id"] = backfill_order_id
                changed = True
            for row in rows:
                if not row.get("order_id"):
                    row["order_id"] = backfill_order_id
                    changed = True
            break

    if changed:
        save_crm_address_state(state)
    return state


def load_crm_address_state():
    state = _default_crm_address_state()
    if os.path.exists(CRM_ADDRESS_STATE_FILE):
        try:
            with open(CRM_ADDRESS_STATE_FILE, "r", encoding="utf-8-sig") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                state.update(loaded)
        except Exception as e:
            logger.warning("Could not read %s: %s", CRM_ADDRESS_STATE_FILE, e)

    state["active_filter"] = _normalize_crm_shipping_filter(state.get("active_filter"))
    state["last_filter_used"] = _normalize_crm_shipping_filter(state.get("last_filter_used") or state.get("active_filter"))
    state["last_action"] = _normalize_crm_address_action(state.get("last_action"))
    state["last_order_id"] = _normalize_crm_single_order_id(state.get("last_order_id"))
    state["last_order_count"] = _extract_crm_order_count({"order_count": state.get("last_order_count")})
    state["last_order_ids"] = _extract_crm_order_ids({"order_ids": state.get("last_order_ids")})
    state["last_run_duration_seconds"] = _normalize_duration_seconds(state.get("last_run_duration_seconds"))
    state["last_batch_size"] = _normalize_crm_batch_size(state.get("last_batch_size"), default=0, minimum=1, maximum=25, allow_unlimited=True)
    state["last_parallel_workers"] = _normalize_crm_positive_int(state.get("last_parallel_workers"), default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)
    state["saved_batch_size"] = _normalize_crm_batch_size(state.get("saved_batch_size"), default=0, minimum=1, maximum=25, allow_unlimited=True)
    state["saved_parallel_workers"] = _normalize_crm_positive_int(state.get("saved_parallel_workers"), default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)
    if state["last_batch_size"] is not None:
        state["last_parallel_workers"] = min(state["last_parallel_workers"], state["last_batch_size"])
    state["last_refresh_passes"] = max(0, int(_safe_float(state.get("last_refresh_passes"), 0)))
    state["last_stage_timings"] = _normalize_stage_timings(state.get("last_stage_timings"))
    state["last_list_url"] = _normalize_crm_list_url(state.get("last_list_url"))
    state["last_resolution"] = str(state.get("last_resolution") or "")
    state["last_manual_review_required"] = bool(state.get("last_manual_review_required"))
    state["last_report"] = _extract_crm_address_report({"report": state.get("last_report"), "last_order_id": state.get("last_order_id")})
    state["total_runs"] = max(0, int(_safe_float(state.get("total_runs"), 0)))
    history = state.get("run_history") if isinstance(state.get("run_history"), list) else []
    cleaned_history = []
    for entry in history[:20]:
        if not isinstance(entry, dict):
            continue
        row = dict(entry)
        row["action"] = _normalize_crm_address_action(row.get("action"))
        row["order_id"] = _normalize_crm_single_order_id(row.get("order_id"))
        row["order_count"] = _extract_crm_order_count({"order_count": row.get("order_count")})
        row["order_ids"] = _extract_crm_order_ids({"order_ids": row.get("order_ids")})
        row["duration_seconds"] = _normalize_duration_seconds(row.get("duration_seconds"))
        row["stage_timings"] = _normalize_stage_timings(row.get("stage_timings"))
        row["batch_size"] = _normalize_crm_batch_size(row.get("batch_size"), default=1, minimum=1, maximum=25, allow_unlimited=True)
        row["parallel_workers"] = _normalize_crm_positive_int(row.get("parallel_workers"), default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)
        row["refresh_passes"] = max(0, int(_safe_float(row.get("refresh_passes"), 0)))
        row["list_url"] = _normalize_crm_list_url(row.get("list_url"))
        row["filter"] = _normalize_crm_shipping_filter(row.get("filter") or state.get("active_filter"))
        row["resolution"] = str(row.get("resolution") or "")
        row["manual_review_required"] = bool(row.get("manual_review_required"))
        row["report"] = _extract_crm_address_report({"report": row.get("report"), "order_id": row.get("order_id")})
        cleaned_history.append(row)
    state["run_history"] = cleaned_history
    return state

def save_crm_address_state(state):
    with open(CRM_ADDRESS_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def _sync_crm_stock_parallel_worker_preferences(parallel_workers):
    normalized_workers = _normalize_crm_positive_int(
        parallel_workers,
        default=1,
        minimum=1,
        maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
    )
    ensure_crm_state_file()
    with crm_state_lock:
        state = load_crm_state()
        state["saved_product_separator_parallel_workers"] = normalized_workers
        state["saved_order_goods_parallel_workers"] = normalized_workers
        state["saved_auto_splitter_parallel_workers"] = normalized_workers
        save_crm_state(state)
    return state


def _saved_crm_automation_parallel_workers(default=1, *, legacy_manual_workers=None):
    preferences = load_node_preferences()
    resolved = resolve_worker_count(
        preferences.get("worker_mode"),
        preferences.get("manual_workers", default) if legacy_manual_workers is None else legacy_manual_workers,
        snapshot=get_platform_snapshot(),
    )
    return _normalize_crm_positive_int(
        resolved.get("effective_workers"),
        default=default,
        minimum=1,
        maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
    )


def _crm_address_runtime_snapshot():
    with crm_address_runtime_lock:
        return dict(crm_address_runtime)


def _execute_crm_address_worker(order_id=None, dry_run=False, shipping_filter=None, action="validate_order", batch_size=1, parallel_workers=1, list_url=None):
    normalized_action = _normalize_crm_address_action(action)
    normalized_batch_size = _normalize_crm_batch_size(batch_size, default=1, minimum=1, maximum=25, allow_unlimited=True)
    normalized_parallel_workers = _normalize_crm_positive_int(
        parallel_workers,
        default=1,
        minimum=1,
        maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
    )
    if normalized_batch_size is not None:
        normalized_parallel_workers = min(normalized_parallel_workers, normalized_batch_size)
    normalized_list_url = _normalize_crm_list_url(list_url)
    normalized_filter = _normalize_crm_shipping_filter(shipping_filter)
    args = ["--action", normalized_action, "--shipping-filter", _normalize_crm_shipping_filter(shipping_filter)]
    if order_id:
        args.extend(["--order-id", order_id])
    if normalized_action == "validate_batch":
        if normalized_batch_size is not None:
            args.extend(["--batch-size", str(normalized_batch_size)])
        args.extend(["--parallel-workers", str(normalized_parallel_workers)])
    if normalized_list_url:
        args.extend(["--list-url", normalized_list_url])
    if dry_run:
        args.append("--dry-run")
        args.append("--visible")
    timeout = _crm_address_worker_timeout(normalized_action, normalized_batch_size, normalized_parallel_workers)
    ok, message, payload = _run_script(
        CRM_ADDRESS_VALIDATOR_SCRIPT,
        args,
        "CRMAddressValidator",
        timeout=timeout,
        show_terminal=bool(dry_run),
    )
    if not isinstance(payload, dict):
        payload = {"success": bool(ok), "message": str(message)}
    payload.setdefault("action", normalized_action)
    payload.setdefault("dry_run", bool(dry_run))
    payload.setdefault("shipping_filter", normalized_filter)
    payload.setdefault("batch_size", normalized_batch_size)
    payload.setdefault("parallel_workers", normalized_parallel_workers)
    if normalized_list_url:
        payload.setdefault("list_url", normalized_list_url)
    return ok, message, payload

def _persist_crm_address_run_result(ok, message, payload, order_id, shipping_filter, dry_run=False, action="validate_order", batch_size=1, parallel_workers=1, list_url=None):
    ensure_crm_address_state_file()
    timestamp = datetime.now().isoformat()
    report = _extract_crm_address_report(payload)
    payload_action_source = payload.get("action") if isinstance(payload, dict) and payload.get("action") is not None else action
    payload_action = _normalize_crm_address_action(payload_action_source)
    final_order_id = _extract_crm_address_order_id(payload) or _normalize_crm_single_order_id(order_id)
    order_count = _extract_crm_order_count(payload if isinstance(payload, dict) else {"order_count": 0})
    order_ids = _extract_crm_order_ids(payload if isinstance(payload, dict) else {"order_ids": []})
    normalized_batch_size = _normalize_crm_batch_size(
        payload.get("batch_size") if isinstance(payload, dict) and "batch_size" in payload else batch_size,
        default=1,
        minimum=1,
        maximum=25,
        allow_unlimited=True,
    )
    normalized_parallel_workers = _normalize_crm_positive_int(payload.get("parallel_workers") if isinstance(payload, dict) and payload.get("parallel_workers") is not None else parallel_workers, default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)
    if normalized_batch_size is not None:
        normalized_parallel_workers = min(normalized_parallel_workers, normalized_batch_size)
    refresh_passes = max(0, int(_safe_float(payload.get("refresh_passes") if isinstance(payload, dict) else 0, 0)))
    duration_seconds = _normalize_duration_seconds(payload.get("duration_seconds") if isinstance(payload, dict) else None)
    if duration_seconds is None:
        duration_seconds = _runtime_duration_seconds(_crm_address_runtime_snapshot())
    stage_timings = _normalize_stage_timings(payload.get("stage_timings") if isinstance(payload, dict) else [])
    normalized_list_url = _normalize_crm_list_url(payload.get("list_url") if isinstance(payload, dict) else list_url)
    resolution = ""
    manual_review_required = False
    normalized_filter = _normalize_crm_shipping_filter(shipping_filter)
    if report:
        if isinstance(payload, dict) and payload.get("resolution") is not None:
            resolution = str(payload.get("resolution") or "")
        elif payload_action == "validate_batch":
            resolution = "batch"
        else:
            resolution = str(report[0].get("resolution") or "")
        manual_review_required = any(bool(item.get("manual_review_required")) for item in report)
    else:
        resolution = str(payload.get("resolution") or "") if isinstance(payload, dict) else ""
        manual_review_required = bool(payload.get("manual_review_required")) if isinstance(payload, dict) else False

    with crm_address_state_lock:
        state = load_crm_address_state()
        state["last_run_timestamp"] = timestamp
        state["last_run_success"] = bool(ok)
        state["last_run_message"] = str(message)
        state["last_run_duration_seconds"] = duration_seconds
        state["last_filter_used"] = normalized_filter
        state["last_action"] = payload_action
        state["last_order_id"] = final_order_id
        state["last_order_count"] = order_count
        state["last_order_ids"] = order_ids
        state["last_batch_size"] = normalized_batch_size
        state["last_parallel_workers"] = normalized_parallel_workers
        state["last_refresh_passes"] = refresh_passes
        state["last_stage_timings"] = stage_timings
        state["last_list_url"] = normalized_list_url
        state["last_resolution"] = resolution
        state["last_manual_review_required"] = bool(manual_review_required)
        state["last_report"] = _extract_crm_address_report({"report": report, "target_order_id": final_order_id})
        state["total_runs"] = max(0, int(_safe_float(state.get("total_runs"), 0))) + 1
        entry = {
            "timestamp": timestamp,
            "success": bool(ok),
            "action": payload_action,
            "order_id": final_order_id,
            "order_count": order_count,
            "order_ids": order_ids,
            "batch_size": normalized_batch_size,
            "parallel_workers": normalized_parallel_workers,
            "refresh_passes": refresh_passes,
            "duration_seconds": duration_seconds,
            "stage_timings": stage_timings,
            "list_url": normalized_list_url,
            "filter": normalized_filter,
            "message": str(message),
            "dry_run": bool(dry_run),
            "resolution": resolution,
            "manual_review_required": bool(manual_review_required),
            "report": _extract_crm_address_report({"report": report, "target_order_id": final_order_id}),
        }
        history = state.get("run_history") if isinstance(state.get("run_history"), list) else []
        state["run_history"] = [entry] + history[:19]
        save_crm_address_state(state)

    _audit_result("crm.address_validator", ok, message)
    return state

def _run_crm_address_with_retry(order_id, shipping_filter, dry_run=False, action="validate_order", batch_size=1, parallel_workers=1, list_url=None):
    total_attempts = _crm_address_total_attempts(action)
    delay_seconds = max(0, CRM_RETRY_DELAY_SECONDS)
    last_result = (False, "Address Validator did not run.", {"success": False, "message": "Address Validator did not run."})

    for attempt in range(1, total_attempts + 1):
        if _automation_stop_is_blocking():
            msg = _force_stop_message("CRMAddressValidator")
            return False, msg, {"success": False, "message": msg, "stopped": True}
        with crm_address_runtime_lock:
            crm_address_runtime["attempt"] = attempt
            crm_address_runtime["attemptsPlanned"] = total_attempts
            crm_address_runtime["lastMessage"] = (
                f"Attempt {attempt} of {total_attempts} started for "
                f"{'batch' if _normalize_crm_address_action(action) == 'validate_batch' else 'single-order'} "
                f"Address Validator on {_crm_shipping_filter_label(shipping_filter)}."
            )

        log_automation_event(
            "crm.address_validator",
            "STARTED",
            f"Attempt {attempt}/{total_attempts} started for order {order_id}. "
            f"action={_normalize_crm_address_action(action)} filter={_normalize_crm_shipping_filter(shipping_filter)} "
            f"dry_run={bool(dry_run)} batch_size={_crm_batch_size_display(batch_size)} parallel_workers={parallel_workers} list_url={_normalize_crm_list_url(list_url)}",
            source="server.py",
        )
        ok, message, payload = _execute_crm_address_worker(order_id, dry_run=dry_run, shipping_filter=shipping_filter, action=action, batch_size=batch_size, parallel_workers=parallel_workers, list_url=list_url)
        last_result = (ok, message, payload)

        with crm_address_runtime_lock:
            crm_address_runtime["lastMessage"] = str(message)
            crm_address_runtime["lastSuccess"] = bool(ok)

        if ok:
            return last_result

        if attempt < total_attempts and _is_crm_transient_failure(message, payload):
            retry_message = (
                f"Attempt {attempt} failed with a transient error for order {order_id}. "
                f"action={_normalize_crm_address_action(action)} filter={_normalize_crm_shipping_filter(shipping_filter)} "
                f"Retrying in {delay_seconds}s. {message}"
            )
            log_automation_event("crm.address_validator", "RETRY", retry_message, source="server.py")
            with crm_address_runtime_lock:
                crm_address_runtime["lastMessage"] = retry_message
            time.sleep(delay_seconds)
            continue

        return last_result

    return last_result

def _crm_address_run_thread(order_id, shipping_filter, dry_run=False, action="validate_order", batch_size=1, parallel_workers=1, list_url=None):
    ok = False
    message = "Address Validator run did not start."
    payload = {"success": False, "message": message}
    try:
        ok, message, payload = _run_crm_address_with_retry(order_id, shipping_filter, dry_run=dry_run, action=action, batch_size=batch_size, parallel_workers=parallel_workers, list_url=list_url)
    except Exception as e:
        logger.exception("CRM Address Validator background run failed unexpectedly")
        ok = False
        message = str(e)
        payload = {"success": False, "message": message, "error_type": type(e).__name__}
    finally:
        state = _persist_crm_address_run_result(ok, message, payload, order_id, shipping_filter, dry_run=dry_run, action=action, batch_size=batch_size, parallel_workers=parallel_workers, list_url=list_url)
        _finish_crm_address_runtime(ok, message, payload, state, release_lock=True)

def _crm_address_value_supplied(value):
    if value is None:
        return False
    return str(value).strip() != ""


def update_crm_address_preferences(batch_size=None, parallel_workers=None):
    ensure_crm_address_state_file()
    batch_size_supplied = _crm_address_value_supplied(batch_size)
    parallel_workers_supplied = _crm_address_value_supplied(parallel_workers)
    normalized_batch_size = _normalize_crm_batch_size(batch_size, default=0, minimum=1, maximum=25, allow_unlimited=True)
    normalized_parallel_workers = _normalize_crm_positive_int(parallel_workers, default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)

    with crm_address_state_lock:
        state = load_crm_address_state()
        if batch_size_supplied:
            state["saved_batch_size"] = normalized_batch_size
        if parallel_workers_supplied:
            state["saved_parallel_workers"] = normalized_parallel_workers
        save_crm_address_state(state)

    if parallel_workers_supplied:
        _sync_crm_stock_parallel_worker_preferences(state.get("saved_parallel_workers"))

    with crm_address_runtime_lock:
        crm_address_runtime["stateSnapshot"] = state

    batch_label = _crm_batch_size_display(state.get("saved_batch_size"))
    worker_label = int(_safe_float(state.get("saved_parallel_workers"), 1))
    return True, f"CRM settings saved. Batch Size {batch_label.title()} | Parallel Workers {worker_label}.", state


def update_crm_order_goods_preferences(parallel_workers=None):
    ensure_crm_state_file()
    if _crm_address_value_supplied(parallel_workers):
        ok, _message, address_state = update_crm_address_preferences(parallel_workers=parallel_workers)
        worker_label = int(_safe_float(address_state.get("saved_parallel_workers"), 1))
        with crm_state_lock:
            state = load_crm_state()
        return ok, f"CRM worker settings saved. Automation Workers {worker_label}.", state
    with crm_state_lock:
        state = load_crm_state()
    return True, "CRM worker settings unchanged.", state


def start_crm_address_run(order_id=None, dry_run=False, action="validate_order", batch_size=None, parallel_workers=None, list_url=None):
    ensure_crm_address_state_file()
    normalized_action = _normalize_crm_address_action(action)
    normalized_order_id = _normalize_crm_single_order_id(order_id) if order_id else None
    normalized_list_url = _normalize_crm_list_url(list_url)
    batch_size_supplied = _crm_address_value_supplied(batch_size)
    parallel_workers_supplied = _crm_address_value_supplied(parallel_workers)
    requested_batch_size = _normalize_crm_batch_size(batch_size, default=0, minimum=1, maximum=25, allow_unlimited=True)
    requested_parallel_workers = _normalize_crm_positive_int(parallel_workers, default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)
    if order_id and not normalized_order_id:
        return False, "Order ID must be a 7-digit value."
    if normalized_action == "validate_batch" and normalized_order_id:
        return False, "Batch mode does not accept a single order ID. Clear the order field or switch back to Single mode."
    with crm_address_state_lock:
        state = load_crm_address_state()
    active_filter = _normalize_crm_shipping_filter(state.get("active_filter"))
    saved_batch_size = _normalize_crm_batch_size(state.get("saved_batch_size"), default=0, minimum=1, maximum=25, allow_unlimited=True)
    saved_parallel_workers = _normalize_crm_positive_int(state.get("saved_parallel_workers"), default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)
    normalized_batch_size = requested_batch_size if batch_size_supplied else saved_batch_size
    normalized_parallel_workers = (
        requested_parallel_workers if parallel_workers_supplied
        else _saved_crm_automation_parallel_workers(legacy_manual_workers=saved_parallel_workers)
    )
    if normalized_batch_size is not None:
        normalized_parallel_workers = min(normalized_parallel_workers, normalized_batch_size)
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress."

    _start_crm_address_runtime(
        dry_run=dry_run,
        action=normalized_action,
        target_order_id=normalized_order_id,
        active_filter=active_filter,
        list_url=normalized_list_url,
        batch_size=normalized_batch_size,
        parallel_workers=normalized_parallel_workers,
        last_message=(
            f"Address Validator queued for order {normalized_order_id}."
            if normalized_order_id
            else (
                f"Address Validator batch queued {_crm_batch_scope_phrase(normalized_batch_size)} from {_crm_shipping_filter_label(active_filter)}{' via custom list URL' if normalized_list_url else ''}."
                if normalized_action == "validate_batch"
                else f"Address Validator queued to grab the first order from the {_crm_shipping_filter_label(active_filter)}{' via custom list URL' if normalized_list_url else ''} list."
            )
        ),
    )
    threading.Thread(target=_crm_address_run_thread, args=(normalized_order_id, active_filter, dry_run, normalized_action, normalized_batch_size, normalized_parallel_workers, normalized_list_url), daemon=True).start()
    if normalized_action == "validate_batch":
        if dry_run:
            return True, f"Address Validator batch dry run started {_crm_batch_scope_phrase(normalized_batch_size)} from the {_crm_shipping_filter_label(active_filter)}{' custom list' if normalized_list_url else ' list'}."
        return True, f"Address Validator batch started {_crm_batch_scope_phrase(normalized_batch_size)} from the {_crm_shipping_filter_label(active_filter)}{' custom list' if normalized_list_url else ' list'}."
    if normalized_order_id:
        if dry_run:
            return True, f"Address Validator dry run started for order {normalized_order_id}."
        return True, f"Address Validator started for order {normalized_order_id}."
    if dry_run:
        return True, f"Address Validator dry run started. It will grab the first order from the {_crm_shipping_filter_label(active_filter)}{' custom list' if normalized_list_url else ' list'}."
    return True, f"Address Validator started. It will grab the first order from the {_crm_shipping_filter_label(active_filter)}{' custom list' if normalized_list_url else ' list'}."

def get_crm_address_status_payload():
    ensure_crm_address_state_file()
    with crm_address_state_lock:
        state = load_crm_address_state()
    runtime = _crm_address_runtime_snapshot()
    if not runtime.get("running"):
        runtime["activeFilter"] = _normalize_crm_shipping_filter(state.get("active_filter"))
    return {
        "success": True,
        "running": bool(runtime.get("running")),
        "runtime": runtime,
        "state": state,
    }


def get_crm_address_state_payload():
    ensure_crm_address_state_file()
    with crm_address_state_lock:
        state = load_crm_address_state()
    return {"success": True, "state": state}


def clear_crm_address_history():
    ensure_crm_address_state_file()
    with crm_address_state_lock:
        state = load_crm_address_state()
        state["run_history"] = []
        save_crm_address_state(state)
    with crm_address_runtime_lock:
        crm_address_runtime["stateSnapshot"] = state
    return True, "Address Validator history cleared."


def set_crm_address_filter(filter_key):
    ensure_crm_address_state_file()
    normalized_filter = _normalize_crm_shipping_filter(filter_key)
    with crm_address_state_lock:
        state = load_crm_address_state()
        state["active_filter"] = normalized_filter
        save_crm_address_state(state)
    with crm_address_runtime_lock:
        crm_address_runtime["activeFilter"] = normalized_filter
        crm_address_runtime["stateSnapshot"] = state
    return True, f"Address Validator shipping filter switched to {_crm_shipping_filter_label(normalized_filter)}."


def _crm_order_goods_runtime_snapshot():
    with crm_order_goods_runtime_lock:
        runtime = dict(crm_order_goods_runtime)
    return _merge_live_automation_status(runtime, "crm.order_goods")


def _crm_product_separator_runtime_snapshot():
    with crm_product_separator_runtime_lock:
        return dict(crm_product_separator_runtime)


def _product_separator_mode_label(value):
    key = _normalize_crm_shipping_filter(value)
    if key == "813":
        return "813"
    if key == "all":
        return "All"
    return "Rush" if key == "rush" else "Free Ship"


def _product_separator_payload_order_ids(payload):
    if not isinstance(payload, dict):
        return []
    keys = (
        "split_order_ids",
        "live_order_ids",
        "order_ids",
        "skipped_order_ids",
        "custom_names_and_numbers_order_ids",
        "manual_review_order_ids",
        "failed_order_ids",
    )
    ordered = []
    for key in keys:
        raw_values = payload.get(key)
        if not isinstance(raw_values, list):
            continue
        for value in raw_values:
            order_id = _normalize_crm_single_order_id(value)
            if order_id and order_id not in ordered:
                ordered.append(order_id)
    single_id = _normalize_crm_single_order_id(payload.get("target_order_id") or payload.get("order_id"))
    if single_id and single_id not in ordered:
        ordered.insert(0, single_id)
    return ordered


def _build_crm_product_separator_order_results(payload):
    if not isinstance(payload, dict):
        return []
    rows = []
    source_rows = payload.get("order_results") if isinstance(payload.get("order_results"), list) else []
    if not source_rows and isinstance(payload.get("report"), list):
        source_rows = payload.get("report")
    if not source_rows:
        single_order_id = _normalize_crm_single_order_id(payload.get("target_order_id") or payload.get("order_id"))
        if single_order_id:
            source_rows = [payload]
    for item in source_rows[:100]:
        if not isinstance(item, dict):
            continue
        order_id = _normalize_crm_single_order_id(item.get("order_id") or item.get("target_order_id"))
        if not order_id:
            continue
        resolution = str(item.get("resolution") or item.get("outcome") or "").strip()
        needs_split = bool(item.get("needs_split"))
        manual_review = bool(item.get("manual_review_required"))
        if manual_review:
            status = "Manual review"
        elif resolution == "split_complete":
            status = "Separated"
        elif resolution == "dry_run_ready" or needs_split:
            status = "Ready"
        elif resolution in {
            "skipped_no_split_needed",
            "skipped_custom_names_and_numbers",
            "skipped_custom_names_and_numbers_after_refresh",
        }:
            status = "Skipped"
        else:
            status = "Success" if item.get("success") else "Needs attention"
        row = {
            "order_id": order_id,
            "success": bool(item.get("success")),
            "status": status,
            "outcome": resolution,
            "message": str(item.get("message") or ""),
            "duration_seconds": _normalize_duration_seconds(item.get("duration_seconds") or item.get("session_duration_seconds")),
            "manual_review_required": manual_review,
            "custom_names_and_numbers_present": bool(item.get("custom_names_and_numbers_present")),
            "custom_names_and_numbers_tabs": item.get("custom_names_and_numbers_tabs") or [],
            "screenprinting_warning": bool(item.get("screenprinting_warning") or (item.get("report") or {}).get("screenprinting_warning")),
        }
        stock_ordered_status = _product_separator_stock_ordered_status(item)
        if stock_ordered_status:
            row["stock_ordered_status"] = stock_ordered_status
        rows.append(
            row
        )
    if rows:
        return rows
    return _normalize_crm_stock_order_results(
        [],
        _product_separator_payload_order_ids(payload),
        bool(payload.get("success")),
        str(payload.get("message") or ""),
    )


def _product_separator_stock_ordered_status(item):
    if not isinstance(item, dict):
        return {}
    existing = item.get("stock_ordered_status") if isinstance(item.get("stock_ordered_status"), dict) else {}
    if existing.get("label"):
        return {
            "applied": bool(existing.get("applied")),
            "skipped": bool(existing.get("skipped")),
            "label": str(existing.get("label") or "").strip(),
            "reason": str(existing.get("reason") or "").strip(),
            "order_stock_status_before_split": str(existing.get("order_stock_status_before_split") or "").strip(),
        }
    report = item.get("report") if isinstance(item.get("report"), dict) else item
    if not isinstance(report, dict):
        return {}
    apply_state = report.get("stock_status_apply") if isinstance(report.get("stock_status_apply"), dict) else {}
    plan = report.get("plan") if isinstance(report.get("plan"), dict) else {}
    if not apply_state and not plan:
        return {}
    already_applied = bool(apply_state.get("already_applied"))
    applied = bool(apply_state.get("status_applied") or already_applied)
    skipped = bool(apply_state.get("skipped"))
    reason = str(apply_state.get("reason") or plan.get("stock_ordered_apply_skip_reason") or "").strip()
    if already_applied:
        label = "Stock Ordered already applied"
    elif applied:
        label = "Stock Ordered applied"
    elif skipped or reason:
        label = "Stock Ordered not applied"
    elif plan.get("apply_stock_ordered_after_split") is False:
        label = "Stock Ordered not applied"
    elif plan.get("apply_stock_ordered_after_split") is True:
        label = "Stock Ordered planned"
    else:
        label = ""
    if not label:
        return {}
    return {
        "applied": applied,
        "skipped": bool(skipped or (not applied and bool(reason))),
        "label": label,
        "reason": reason,
        "order_stock_status_before_split": str(
            apply_state.get("order_stock_status_before_split")
            or plan.get("order_stock_status_before_split")
            or ""
        ).strip(),
    }


def _product_separator_attention_rows(rows):
    attention = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        if not row.get("success") or row.get("status") in {"Needs attention", "Manual review", "Stopped"}:
            attention.append(row)
    return attention


def _product_separator_attention_row_is_manual_review(row):
    if not isinstance(row, dict):
        return False
    status = str(row.get("status") or "").strip().lower()
    outcome = str(row.get("outcome") or "").strip().lower()
    return bool(row.get("manual_review_required")) or status == "manual review" or "manual_review" in outcome


def _format_product_separator_order_ids(order_ids, limit=8):
    ordered = []
    for value in order_ids:
        order_id = _normalize_crm_single_order_id(value)
        if order_id and order_id not in ordered:
            ordered.append(order_id)
    if len(ordered) <= limit:
        return ", ".join(ordered)
    remaining = len(ordered) - limit
    return f"{', '.join(ordered[:limit])}, +{remaining} more"


def _format_product_separator_attention_summary(rows):
    attention = _product_separator_attention_rows(rows)
    if not attention:
        return ""
    manual_review_ids = [
        row.get("order_id")
        for row in attention
        if _product_separator_attention_row_is_manual_review(row)
    ]
    preflight_ids = [
        row.get("order_id")
        for row in attention
        if str(row.get("phase") or "").lower() == "preflight"
        and not _product_separator_attention_row_is_manual_review(row)
    ]
    live_ids = [
        row.get("order_id")
        for row in attention
        if str(row.get("phase") or "").lower() == "live"
        and not _product_separator_attention_row_is_manual_review(row)
    ]
    other_ids = [
        row.get("order_id")
        for row in attention
        if str(row.get("phase") or "").lower() not in {"preflight", "live"}
        and not _product_separator_attention_row_is_manual_review(row)
    ]
    parts = []
    if manual_review_ids:
        parts.append(f"manual review {_format_product_separator_order_ids(manual_review_ids)}")
    if preflight_ids:
        parts.append(f"preflight {_format_product_separator_order_ids(preflight_ids)}")
    if live_ids:
        parts.append(f"live {_format_product_separator_order_ids(live_ids)}")
    if other_ids:
        parts.append(_format_product_separator_order_ids(other_ids))
    return "; ".join(part for part in parts if part)


def _crm_product_separator_worker_timeout(order_count=1, workers=1, live_order_count=0):
    base_timeout = max(240, CRM_ACTION_TIMEOUT * 16)
    count = max(1, int(_safe_float(order_count, 1)))
    worker_count = _normalize_crm_positive_int(workers, default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)
    waves = max(1, math.ceil(count / max(1, worker_count)))
    live_count = max(0, int(_safe_float(live_order_count, 0)))
    return base_timeout + (waves * max(120, CRM_ACTION_TIMEOUT * 8)) + (live_count * max(300, CRM_ACTION_TIMEOUT * 20))


def _execute_crm_product_separator_script(args, timeout=None, show_terminal=False):
    ok, message, payload = _run_script(
        CRM_PRODUCT_SEPARATOR_SCRIPT,
        args,
        "CRMProductSeparator",
        timeout=timeout or max(300, CRM_ACTION_TIMEOUT * 20),
        show_terminal=bool(show_terminal),
    )
    if not isinstance(payload, dict):
        payload = {"success": bool(ok), "message": str(message)}
    return ok, message, payload


def _crm_product_separator_payload_retryable(ok, message, payload):
    if ok:
        return False
    if not isinstance(payload, dict):
        payload = {}
    if payload.get("success") or payload.get("manual_review_required"):
        return False
    text = " ".join(
        str(value or "")
        for value in (
            message,
            payload.get("message"),
            payload.get("error_type"),
            payload.get("resolution"),
        )
    ).lower()
    return any(
        phrase in text
        for phrase in (
            "crm app did not become ready",
            "not authenticated",
            "chrome not reachable",
            "disconnected",
            "timeout",
            "timed out",
        )
    )


def _execute_crm_product_separator_worker(dry_run=False, list_mode="rush", list_url=None, parallel_workers=1, order_id=None, visible=None, show_terminal=None):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    if _crm_address_value_supplied(order_id) and not normalized_order_id:
        return False, "Order ID must be a 7-digit value or CRM order URL.", {
            "success": False,
            "message": "Order ID must be a 7-digit value or CRM order URL.",
            "action": "product_separator_order",
            "dry_run": bool(dry_run),
            "manual_review_required": True,
            "resolution": "invalid_order_id",
        }
    normalized_mode = _normalize_crm_shipping_filter(list_mode)
    normalized_workers = _normalize_crm_positive_int(parallel_workers, default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)
    normalized_list_url = _normalize_crm_list_url(list_url)
    visible = bool(dry_run) if visible is None else bool(visible)
    show_terminal = bool(dry_run) if show_terminal is None else bool(show_terminal)

    if normalized_order_id:
        args = ["--action", "product_separator_order", "--order-id", normalized_order_id]
        args.append("--dry-run" if dry_run else "--real")
        if visible:
            args.append("--visible")
        ok, message, payload = _execute_crm_product_separator_script(
            args,
            timeout=_crm_product_separator_worker_timeout(order_count=1, workers=1, live_order_count=0 if dry_run else 1),
            show_terminal=show_terminal,
        )
        if _crm_product_separator_payload_retryable(ok, message, payload):
            first_message = str(message or payload.get("message") or "")
            ok, message, payload = _execute_crm_product_separator_script(
                args,
                timeout=_crm_product_separator_worker_timeout(order_count=1, workers=1, live_order_count=0 if dry_run else 1),
                show_terminal=show_terminal,
            )
            payload["retried_after_transient_error"] = True
            payload["first_attempt_message"] = first_message
        payload.setdefault("action", "product_separator_order")
        payload.setdefault("dry_run", bool(dry_run))
        payload.setdefault("target_order_id", normalized_order_id)
        payload.setdefault("order_ids", [normalized_order_id])
        return ok, message, payload

    preflight_args = [
        "--action",
        "product_separator_list",
        "--list-mode",
        normalized_mode,
        "--workers",
        str(normalized_workers),
        "--dry-run",
    ]
    if normalized_list_url:
        preflight_args.extend(["--list-url", normalized_list_url])
    if visible:
        preflight_args.append("--visible")
    preflight_ok, preflight_message, preflight_payload = _execute_crm_product_separator_script(
        preflight_args,
        timeout=max(1800, CRM_ACTION_TIMEOUT * 120),
        show_terminal=show_terminal,
    )
    if dry_run:
        preflight_payload.setdefault("action", "product_separator_list")
        preflight_payload.setdefault("dry_run", True)
        preflight_payload.setdefault("list_mode", normalized_mode)
        preflight_payload.setdefault("parallel_workers", normalized_workers)
        if normalized_list_url:
            preflight_payload.setdefault("list_url", normalized_list_url)
        return preflight_ok, preflight_message, preflight_payload

    split_order_ids = _extract_crm_order_ids({"order_ids": preflight_payload.get("split_order_ids")})
    skipped_order_ids = _extract_crm_order_ids({"order_ids": preflight_payload.get("skipped_order_ids")})
    custom_names_and_numbers_order_ids = _extract_crm_order_ids(
        {"order_ids": preflight_payload.get("custom_names_and_numbers_order_ids")}
    )
    preflight_order_results = _build_crm_product_separator_order_results(preflight_payload)
    preflight_attention_results = [
        row
        for row in preflight_order_results
        if not row.get("success") or row.get("status") == "Manual review"
    ]
    for row in preflight_attention_results:
        row["phase"] = "preflight"
    preflight_skipped_results = [
        row
        for row in preflight_order_results
        if row.get("order_id") in skipped_order_ids
    ]
    for row in preflight_skipped_results:
        row["phase"] = "preflight"
    if not preflight_ok and not split_order_ids:
        preflight_payload.setdefault("action", "product_separator_list")
        preflight_payload.setdefault("dry_run", True)
        preflight_payload.setdefault("list_mode", normalized_mode)
        preflight_payload.setdefault("parallel_workers", normalized_workers)
        if normalized_list_url:
            preflight_payload.setdefault("list_url", normalized_list_url)
        return preflight_ok, preflight_message, preflight_payload
    if not split_order_ids:
        no_orders_detected = not _product_separator_payload_order_ids(preflight_payload)
        payload = dict(preflight_payload)
        payload.update(
            {
                "success": True,
                "message": (
                    "No orders detected"
                    if no_orders_detected
                    else (
                        "Product Separator skipped custom names and numbers tabs for order(s): "
                        f"{_format_product_separator_order_ids(custom_names_and_numbers_order_ids)}."
                    )
                    if custom_names_and_numbers_order_ids
                    else f"Product Separator found no orders needing separation for {_product_separator_mode_label(normalized_mode)} mode."
                ),
                "action": "product_separator_batch",
                "dry_run": False,
                "preflight": preflight_payload,
                "live_order_ids": [],
                "order_results": _build_crm_product_separator_order_results(preflight_payload),
            }
        )
        return True, payload["message"], payload

    live_results = list(preflight_attention_results)
    live_ok = not preflight_attention_results
    live_success_count = 0
    attempted_live_order_ids = []
    with crm_product_separator_runtime_lock:
        crm_product_separator_runtime["orderCount"] = len(split_order_ids)
        crm_product_separator_runtime["splitOrderCount"] = len(split_order_ids)
        crm_product_separator_runtime["currentOrderIndex"] = 0
        crm_product_separator_runtime["totalOrderCount"] = len(split_order_ids)
    use_parallel_live_batch = normalized_workers > 1 and len(split_order_ids) > 1
    if use_parallel_live_batch:
        with crm_product_separator_runtime_lock:
            crm_product_separator_runtime["lastMessage"] = (
                f"Separating {len(split_order_ids)} orders with "
                f"{min(normalized_workers, len(split_order_ids))} workers."
            )
            crm_product_separator_runtime["targetOrderId"] = None
            crm_product_separator_runtime["currentOrderIndex"] = 0
            crm_product_separator_runtime["totalOrderCount"] = len(split_order_ids)
        live_args = [
            "--action",
            "product_separator_live_batch",
            "--order-ids",
            ",".join(split_order_ids),
            "--workers",
            str(normalized_workers),
            "--real",
        ]
        attempted_live_order_ids.extend(split_order_ids)
        live_batch_ok, live_batch_message, live_batch_payload = _execute_crm_product_separator_script(
            live_args,
            timeout=_crm_product_separator_worker_timeout(
                order_count=len(split_order_ids),
                workers=normalized_workers,
                live_order_count=math.ceil(len(split_order_ids) / max(1, normalized_workers)),
            ),
            show_terminal=False,
        )
        live_batch_payload = live_batch_payload if isinstance(live_batch_payload, dict) else {}
        live_ok = live_ok and bool(live_batch_ok)
        parallel_rows = _build_crm_product_separator_order_results(live_batch_payload)
        rows_by_order = {row.get("order_id"): row for row in parallel_rows if row.get("order_id")}
        for split_order_id in split_order_ids:
            row = rows_by_order.get(split_order_id)
            if row:
                row = dict(row)
                row["phase"] = "live"
                if row.get("success") and row.get("status") == "Success":
                    row["status"] = "Separated"
                    row["outcome"] = str(row.get("outcome") or "split_complete")
                live_results.append(row)
                if row.get("success"):
                    live_success_count += 1
                continue
            live_results.append(
                {
                    "order_id": split_order_id,
                    "success": False,
                    "status": "Needs attention",
                    "outcome": "missing_worker_result",
                    "message": str(live_batch_message or "Product Separator worker returned no result for this order."),
                    "phase": "live",
                }
            )
            live_ok = False
        with crm_product_separator_runtime_lock:
            crm_product_separator_runtime["currentOrderIndex"] = len(attempted_live_order_ids)
            crm_product_separator_runtime["lastMessage"] = str(live_batch_message)
    else:
        for index, split_order_id in enumerate(split_order_ids, start=1):
            if _automation_stop_is_blocking():
                msg = _force_stop_message("CRMProductSeparator")
                live_results.append(
                    {
                        "order_id": split_order_id,
                        "success": False,
                        "status": "Stopped",
                        "outcome": "force_stopped",
                        "message": msg,
                        "phase": "live",
                    }
                )
                live_ok = False
                break
            with crm_product_separator_runtime_lock:
                crm_product_separator_runtime["lastMessage"] = f"Separating order {split_order_id} ({index}/{len(split_order_ids)})."
                crm_product_separator_runtime["targetOrderId"] = split_order_id
                crm_product_separator_runtime["currentOrderIndex"] = index
                crm_product_separator_runtime["totalOrderCount"] = len(split_order_ids)
            live_args = ["--action", "product_separator_order", "--order-id", split_order_id, "--real"]
            attempted_live_order_ids.append(split_order_id)
            live_step_ok, live_message, live_payload = _execute_crm_product_separator_script(
                live_args,
                timeout=_crm_product_separator_worker_timeout(order_count=1, workers=1, live_order_count=1),
                show_terminal=False,
            )
            if _crm_product_separator_payload_retryable(live_step_ok, live_message, live_payload):
                first_message = str(live_message or live_payload.get("message") or "")
                live_step_ok, live_message, live_payload = _execute_crm_product_separator_script(
                    live_args,
                    timeout=_crm_product_separator_worker_timeout(order_count=1, workers=1, live_order_count=1),
                    show_terminal=False,
                )
                live_payload["retried_after_transient_error"] = True
                live_payload["first_attempt_message"] = first_message
            live_ok = live_ok and bool(live_step_ok)
            order_result = _build_crm_product_separator_order_results(live_payload)
            if order_result:
                for row in order_result:
                    row["phase"] = "live"
                    if live_step_ok and row.get("order_id") == split_order_id and row.get("status") == "Success":
                        row["status"] = "Separated"
                        row["outcome"] = str(live_payload.get("resolution") or row.get("outcome") or "split_complete")
                live_results.extend(order_result)
            else:
                live_results.append(
                    {
                        "order_id": split_order_id,
                        "success": bool(live_step_ok),
                        "status": "Separated" if live_step_ok else "Needs attention",
                        "outcome": str(live_payload.get("resolution") or ""),
                        "message": str(live_message),
                        "duration_seconds": _normalize_duration_seconds(live_payload.get("duration_seconds")),
                        "phase": "live",
                    }
                )
            if live_step_ok:
                live_success_count += 1
    success = bool(preflight_ok and live_ok)
    attention_results = _product_separator_attention_rows(live_results)
    attention_count = len(attention_results)
    manual_review_count = len(
        [row for row in attention_results if _product_separator_attention_row_is_manual_review(row)]
    )
    non_manual_attention_count = max(0, attention_count - manual_review_count)
    attention_summary = _format_product_separator_attention_summary(attention_results)
    attention_order_ids = _extract_crm_order_ids({"order_ids": [row.get("order_id") for row in attention_results]})
    live_result_order_ids = _extract_crm_order_ids({"order_ids": [row.get("order_id") for row in live_results]})
    all_result_order_ids = _extract_crm_order_ids(
        {
            "order_ids": (
                attempted_live_order_ids
                + attention_order_ids
                + live_result_order_ids
                + skipped_order_ids
                + custom_names_and_numbers_order_ids
            )
        }
    )
    all_order_results = live_results + [
        row
        for row in preflight_skipped_results
        if row.get("order_id") not in live_result_order_ids
    ]
    result_order_index = {order_id: index for index, order_id in enumerate(all_result_order_ids)}
    all_order_results.sort(key=lambda row: result_order_index.get(row.get("order_id"), 999999))
    if success:
        message = f"Product Separator completed {live_success_count}/{len(split_order_ids)} order(s)."
    else:
        attention_phrases = []
        if manual_review_count:
            attention_phrases.append(f"{manual_review_count} order(s) require manual review")
        if non_manual_attention_count:
            attention_phrases.append(f"{non_manual_attention_count} order(s) need attention")
        if not attention_phrases:
            attention_phrases.append(f"{attention_count} order(s) need attention")
        message = (
            f"Product Separator completed {live_success_count}/{len(split_order_ids)} live order(s); "
            + " and ".join(attention_phrases)
        )
        if attention_summary:
            message += f": {attention_summary}"
        message += "."
    if custom_names_and_numbers_order_ids:
        message += (
            " Custom names and numbers present; skipped those tabs for order(s): "
            f"{_format_product_separator_order_ids(custom_names_and_numbers_order_ids)}."
        )
    payload = {
        "success": success,
        "message": message,
        "action": "product_separator_batch",
        "dry_run": False,
        "list_mode": normalized_mode,
        "list_url": normalized_list_url,
        "parallel_workers": normalized_workers,
        "order_count": len(all_result_order_ids),
        "order_ids": all_result_order_ids,
        "split_order_ids": split_order_ids,
        "skipped_order_ids": skipped_order_ids,
        "custom_names_and_numbers_order_ids": custom_names_and_numbers_order_ids,
        "live_order_ids": attempted_live_order_ids,
        "attention_order_ids": attention_order_ids,
        "order_results": all_order_results,
        "preflight": preflight_payload,
        "duration_seconds": _normalize_duration_seconds(
            _safe_float(preflight_payload.get("duration_seconds"), 0)
            + sum(_safe_float(row.get("duration_seconds"), 0) for row in live_results)
        ),
    }
    try:
        _write_json_file_atomic(RESULT_FILE, payload)
    except Exception:
        pass
    return success, message, payload


def _persist_crm_product_separator_run_result(ok, message, payload, dry_run=False):
    ensure_crm_state_file()
    payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
    timestamp = datetime.now().isoformat()
    order_ids = _product_separator_payload_order_ids(payload)
    order_results = _build_crm_product_separator_order_results(payload)
    duration_seconds = _normalize_duration_seconds(payload.get("duration_seconds"))
    if duration_seconds is None:
        duration_seconds = _runtime_duration_seconds(_crm_product_separator_runtime_snapshot())
    parallel_workers = _normalize_crm_positive_int(payload.get("parallel_workers"), default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)

    with crm_state_lock:
        state = load_crm_state()
        state["last_run_timestamp"] = timestamp
        state["last_run_success"] = bool(ok)
        state["last_run_message"] = str(message)
        state["last_run_duration_seconds"] = duration_seconds
        state["last_order_count"] = len(order_ids)
        state["last_order_ids"] = order_ids
        state["last_product_separator_parallel_workers"] = parallel_workers
        state["total_runs"] = max(0, int(_safe_float(state.get("total_runs"), 0))) + 1
        if ok and not dry_run:
            state["total_orders_processed"] = (
                max(0, int(_safe_float(state.get("total_orders_processed"), 0))) + len(order_ids)
            )
        entry = {
            "timestamp": timestamp,
            "automation_key": "product_separator",
            "automation_label": "Product Separator",
            "success": bool(ok),
            "order_count": len(order_ids),
            "order_ids": order_ids,
            "parallel_workers": parallel_workers,
            "order_results": order_results,
            "duration_seconds": duration_seconds,
            "message": str(message),
            "dry_run": bool(dry_run),
        }
        history = state.get("run_history") if isinstance(state.get("run_history"), list) else []
        state["run_history"] = [entry] + history[:19]
        save_crm_state(state)

    _audit_result("crm.product_separator", ok, message)
    return state


def _start_crm_product_separator_runtime(dry_run=False, list_mode="rush", list_url=None, parallel_workers=1, order_id=None):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    normalized_mode = _normalize_crm_shipping_filter(list_mode)
    normalized_workers = _normalize_crm_positive_int(parallel_workers, default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)
    with crm_product_separator_runtime_lock:
        crm_product_separator_runtime["running"] = True
        crm_product_separator_runtime["startedAt"] = datetime.now().isoformat()
        crm_product_separator_runtime["completedAt"] = None
        crm_product_separator_runtime["lastAction"] = "product_separator_order" if normalized_order_id else "product_separator_batch"
        crm_product_separator_runtime["targetOrderId"] = normalized_order_id
        crm_product_separator_runtime["listMode"] = normalized_mode
        crm_product_separator_runtime["listUrl"] = None if normalized_order_id else _normalize_crm_list_url(list_url)
        crm_product_separator_runtime["orderCount"] = 1 if normalized_order_id else 0
        crm_product_separator_runtime["splitOrderCount"] = 0
        crm_product_separator_runtime["currentOrderIndex"] = 0
        crm_product_separator_runtime["totalOrderCount"] = 1 if normalized_order_id else 0
        crm_product_separator_runtime["parallelWorkers"] = normalized_workers
        crm_product_separator_runtime["lastMessage"] = (
            f"Single Product Separator queued for order {normalized_order_id}."
            if normalized_order_id
            else f"Product Separator queued for {_product_separator_mode_label(normalized_mode)} mode."
        )
        crm_product_separator_runtime["lastSuccess"] = None
        crm_product_separator_runtime["dryRun"] = bool(dry_run)
        crm_product_separator_runtime["payload"] = None


def _finish_crm_product_separator_runtime(ok, message, payload, release_lock=True):
    payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
    with crm_product_separator_runtime_lock:
        crm_product_separator_runtime["running"] = False
        crm_product_separator_runtime["completedAt"] = datetime.now().isoformat()
        crm_product_separator_runtime["lastMessage"] = _automation_runtime_display_message("crm.product_separator", ok, message, payload)
        crm_product_separator_runtime["lastSuccess"] = bool(ok)
        crm_product_separator_runtime["targetOrderId"] = _normalize_crm_single_order_id(payload.get("target_order_id"))
        crm_product_separator_runtime["orderCount"] = len(_product_separator_payload_order_ids(payload))
        crm_product_separator_runtime["splitOrderCount"] = len(_extract_crm_order_ids({"order_ids": payload.get("split_order_ids")}))
        crm_product_separator_runtime["currentOrderIndex"] = crm_product_separator_runtime["orderCount"]
        crm_product_separator_runtime["totalOrderCount"] = crm_product_separator_runtime["orderCount"]
        crm_product_separator_runtime["parallelWorkers"] = _normalize_crm_positive_int(
            payload.get("parallel_workers") or crm_product_separator_runtime.get("parallelWorkers"),
            default=1,
            minimum=1,
            maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
        )
        crm_product_separator_runtime["payload"] = payload
    if release_lock and crm_lock.locked():
        crm_lock.release()


def _crm_product_separator_run_thread(dry_run=False, list_mode="rush", list_url=None, parallel_workers=1, order_id=None):
    ok = False
    message = "Product Separator did not run."
    payload = {"success": False, "message": message}
    try:
        log_automation_event(
            "crm.product_separator",
            "STARTED",
            f"run started. dry_run={bool(dry_run)} action={'product_separator_order' if order_id else 'product_separator_batch'} order_id={order_id or ''} list_mode={_normalize_crm_shipping_filter(list_mode)} parallel_workers={parallel_workers} list_url={_normalize_crm_list_url(list_url)}",
            source="server.py",
        )
        ok, message, payload = _execute_crm_product_separator_worker(
            dry_run=dry_run,
            list_mode=list_mode,
            list_url=list_url,
            parallel_workers=parallel_workers,
            order_id=order_id,
        )
    except Exception as e:
        logger.exception("CRM Product Separator background run failed unexpectedly")
        ok = False
        message = str(e)
        payload = {"success": False, "message": message, "error_type": type(e).__name__}
    finally:
        state = _persist_crm_product_separator_run_result(ok, message, payload, dry_run=dry_run)
        payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
        payload["state"] = state
        _finish_crm_product_separator_runtime(ok, message, payload, release_lock=True)


def start_crm_product_separator_run(dry_run=False, list_mode="rush", list_url=None, parallel_workers=None, order_id=None):
    normalized_order_id = _normalize_crm_single_order_id(order_id) if _crm_address_value_supplied(order_id) else None
    if _crm_address_value_supplied(order_id) and not normalized_order_id:
        return False, "Order ID must be a 7-digit value or CRM order URL."
    normalized_mode = _normalize_crm_shipping_filter(list_mode)
    saved_workers = _saved_crm_automation_parallel_workers(default=1)
    normalized_workers = (
        _normalize_crm_positive_int(parallel_workers, default=saved_workers, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)
        if _crm_address_value_supplied(parallel_workers)
        else saved_workers
    )
    if normalized_order_id:
        normalized_workers = 1
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress."
    _start_crm_product_separator_runtime(
        dry_run=dry_run,
        list_mode=normalized_mode,
        list_url=list_url,
        parallel_workers=normalized_workers,
        order_id=normalized_order_id,
    )
    threading.Thread(
        target=_crm_product_separator_run_thread,
        args=(bool(dry_run), normalized_mode, _normalize_crm_list_url(list_url), normalized_workers, normalized_order_id),
        daemon=True,
    ).start()
    if normalized_order_id:
        if dry_run:
            return True, f"Single Product Separator dry run started for order {normalized_order_id}."
        return True, f"Single Product Separator run started for order {normalized_order_id}."
    if dry_run:
        return True, f"Product Separator list dry run started for {_product_separator_mode_label(normalized_mode)} mode with {normalized_workers} worker(s)."
    return True, f"Product Separator started for {_product_separator_mode_label(normalized_mode)} mode with {normalized_workers} worker(s)."


def get_crm_product_separator_status_payload():
    runtime = _crm_product_separator_runtime_snapshot()
    ensure_crm_state_file()
    with crm_state_lock:
        state = load_crm_state()
    return {
        "success": True,
        "running": bool(runtime.get("running")),
        "runtime": runtime,
        "state": state,
    }


def _crm_order_goods_worker_timeout(batch_size=None, parallel_workers=1):
    base_timeout = max(180, CRM_ACTION_TIMEOUT * 12)
    normalized_batch_size = _normalize_crm_batch_size(batch_size, default=0, minimum=1, maximum=25, allow_unlimited=True)
    normalized_parallel_workers = _normalize_crm_positive_int(
        parallel_workers,
        default=1,
        minimum=1,
        maximum=CRM_ORDER_GOODS_MAX_PARALLEL_WORKERS,
    )
    if normalized_batch_size is None:
        return max(base_timeout, CRM_ADDRESS_CONTINUOUS_BATCH_TIMEOUT_SECONDS)
    normalized_parallel_workers = min(normalized_parallel_workers, normalized_batch_size)
    waves = max(1, math.ceil(normalized_batch_size / max(1, normalized_parallel_workers)))
    return base_timeout + max(0, waves - 1) * max(45, CRM_ACTION_TIMEOUT * 3)


def _execute_crm_order_goods_worker(dry_run=False, batch_size=None, parallel_workers=1, list_url=None, visible=None, show_terminal=None, order_id=None, held_order_ids=()):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    if _crm_address_value_supplied(order_id) and not normalized_order_id:
        return False, "Order ID must be a 7-digit value or CRM order URL.", {
            "success": False,
            "message": "Order ID must be a 7-digit value or CRM order URL.",
            "action": "order_goods_single",
            "dry_run": bool(dry_run),
            "shipping_filter": "rush",
            "manual_review_required": True,
            "resolution": "invalid_order_id",
        }
    normalized_batch_size = _normalize_crm_batch_size(batch_size, default=0, minimum=1, maximum=25, allow_unlimited=True)
    normalized_parallel_workers = _normalize_crm_positive_int(
        parallel_workers,
        default=1,
        minimum=1,
        maximum=CRM_ORDER_GOODS_MAX_PARALLEL_WORKERS,
    )
    if normalized_batch_size is not None:
        normalized_parallel_workers = min(normalized_parallel_workers, normalized_batch_size)
    if normalized_order_id:
        normalized_batch_size = 1
        normalized_parallel_workers = 1
    normalized_list_url = _normalize_crm_list_url(list_url)
    action = "order_goods_single" if normalized_order_id else "order_goods_batch"
    args = ["--action", action]
    visible = bool(dry_run) if visible is None else bool(visible)
    show_terminal = bool(dry_run) if show_terminal is None else bool(show_terminal)
    if visible:
        args.append("--visible")
    if normalized_order_id:
        args.extend(["--order-id", normalized_order_id])
    elif normalized_batch_size is not None:
        args.extend(["--batch-size", str(normalized_batch_size)])
    args.extend(["--parallel-workers", str(normalized_parallel_workers)])
    if normalized_list_url and not normalized_order_id:
        args.extend(["--list-url", normalized_list_url])
    if dry_run:
        args.append("--dry-run")
    ok, message, payload = _run_script(
        CRM_ORDER_GOODS_SCRIPT,
        args,
        "CRMOrderGoods",
        timeout=_crm_order_goods_worker_timeout(normalized_batch_size, normalized_parallel_workers),
        show_terminal=show_terminal,
        env_overrides=_crm_processing_hold_environment(held_order_ids),
    )
    if not isinstance(payload, dict):
        payload = {"success": bool(ok), "message": str(message)}
    payload.setdefault("action", action)
    payload.setdefault("dry_run", bool(dry_run))
    payload.setdefault("shipping_filter", "rush")
    payload.setdefault("batch_size", normalized_batch_size)
    payload.setdefault("parallel_workers", normalized_parallel_workers)
    if normalized_order_id:
        payload.setdefault("target_order_id", normalized_order_id)
        payload.setdefault("order_ids", [normalized_order_id])
    if normalized_list_url and not normalized_order_id:
        payload.setdefault("list_url", normalized_list_url)
    if not ok:
        order_results = _build_crm_shipping_bypasser_order_results(payload)
        if _crm_shipping_bypasser_order_results_success(order_results):
            ok = True
            payload["success"] = True
    return ok, message, payload


def _start_crm_order_goods_runtime(dry_run=False, batch_size=None, parallel_workers=1, list_url=None, order_id=None):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    normalized_parallel_workers = _normalize_crm_positive_int(
        parallel_workers,
        default=1,
        minimum=1,
        maximum=CRM_ORDER_GOODS_MAX_PARALLEL_WORKERS,
    )
    normalized_batch_size = _normalize_crm_batch_size(
        batch_size,
        default=0,
        minimum=1,
        maximum=25,
        allow_unlimited=True,
    )
    if normalized_batch_size is not None:
        normalized_parallel_workers = min(normalized_parallel_workers, normalized_batch_size)
    if normalized_order_id:
        normalized_batch_size = 1
        normalized_parallel_workers = 1
    with crm_order_goods_runtime_lock:
        crm_order_goods_runtime["running"] = True
        crm_order_goods_runtime["startedAt"] = datetime.now().isoformat()
        crm_order_goods_runtime["completedAt"] = None
        crm_order_goods_runtime["lastAction"] = "order_goods_single" if normalized_order_id else "order_goods_batch"
        crm_order_goods_runtime["targetOrderId"] = normalized_order_id
        crm_order_goods_runtime["batchSize"] = normalized_batch_size
        crm_order_goods_runtime["parallelWorkers"] = normalized_parallel_workers
        crm_order_goods_runtime["listUrl"] = None if normalized_order_id else _normalize_crm_list_url(list_url)
        crm_order_goods_runtime["orderCount"] = 0
        crm_order_goods_runtime["currentOrderIndex"] = 0
        crm_order_goods_runtime["totalOrderCount"] = 1 if normalized_order_id else 0
        crm_order_goods_runtime["currentStage"] = "queued"
        crm_order_goods_runtime["refreshPasses"] = 0
        crm_order_goods_runtime["lastMessage"] = f"Single Stock queued for order {normalized_order_id}." if normalized_order_id else "Rush Order Goods queued."
        crm_order_goods_runtime["lastSuccess"] = None
        crm_order_goods_runtime["dryRun"] = bool(dry_run)
        crm_order_goods_runtime["payload"] = None


def _finish_crm_order_goods_runtime(ok, message, payload, release_lock=True):
    payload = payload if isinstance(payload, dict) else {}
    with crm_order_goods_runtime_lock:
        crm_order_goods_runtime["running"] = False
        crm_order_goods_runtime["completedAt"] = datetime.now().isoformat()
        crm_order_goods_runtime["lastMessage"] = _automation_runtime_display_message("crm.order_goods", ok, message, payload)
        crm_order_goods_runtime["lastSuccess"] = bool(ok)
        crm_order_goods_runtime["targetOrderId"] = _normalize_crm_single_order_id(payload.get("target_order_id"))
        crm_order_goods_runtime["orderCount"] = _extract_crm_order_count(payload)
        crm_order_goods_runtime["currentOrderIndex"] = crm_order_goods_runtime["orderCount"]
        crm_order_goods_runtime["totalOrderCount"] = crm_order_goods_runtime["orderCount"]
        crm_order_goods_runtime["currentStage"] = None
        crm_order_goods_runtime["parallelWorkers"] = _normalize_crm_positive_int(
            payload.get("parallel_workers"),
            default=crm_order_goods_runtime.get("parallelWorkers") or 1,
            minimum=1,
            maximum=CRM_ORDER_GOODS_MAX_PARALLEL_WORKERS,
        )
        crm_order_goods_runtime["refreshPasses"] = max(0, int(_safe_float(payload.get("refresh_passes"), 0)))
        crm_order_goods_runtime["payload"] = payload
    if release_lock and crm_lock.locked():
        crm_lock.release()


def _crm_order_goods_run_thread(dry_run=False, batch_size=None, parallel_workers=1, list_url=None, order_id=None):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    ok = False
    message = "Rush Order Goods did not run."
    payload = {"success": False, "message": message}
    try:
        log_automation_event(
            "crm.order_goods",
            "STARTED",
            f"Rush-only run started. dry_run={bool(dry_run)} action={'order_goods_single' if normalized_order_id else 'order_goods_batch'} order_id={normalized_order_id or ''} batch_size={_crm_batch_size_display(batch_size)} parallel_workers={parallel_workers} list_url={_normalize_crm_list_url(list_url)}",
            source="server.py",
        )
        ok, message, payload = _execute_crm_order_goods_worker(
            dry_run=dry_run,
            batch_size=batch_size,
            parallel_workers=parallel_workers,
            list_url=list_url,
            order_id=normalized_order_id,
        )
    except Exception as e:
        logger.exception("CRM Order Goods background run failed unexpectedly")
        ok = False
        message = str(e)
        payload = {"success": False, "message": message, "error_type": type(e).__name__}
    finally:
        state = _persist_crm_order_goods_run_result(ok, message, payload, dry_run=dry_run)
        _audit_result("crm.order_goods", ok, message)
        payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
        payload["state"] = state
        _finish_crm_order_goods_runtime(ok, message, payload, release_lock=True)


def start_crm_order_goods_run(dry_run=False, batch_size=None, parallel_workers=None, list_url=None, order_id=None):
    normalized_order_id = _normalize_crm_single_order_id(order_id) if _crm_address_value_supplied(order_id) else None
    if _crm_address_value_supplied(order_id) and not normalized_order_id:
        return False, "Order ID must be a 7-digit value or CRM order URL."
    normalized_batch_size = None
    requested_parallel_workers = _normalize_crm_positive_int(
        parallel_workers,
        default=1,
        minimum=1,
        maximum=CRM_ORDER_GOODS_MAX_PARALLEL_WORKERS,
    )
    saved_parallel_workers = _saved_crm_automation_parallel_workers(default=1)
    normalized_parallel_workers = (
        requested_parallel_workers
        if _crm_address_value_supplied(parallel_workers)
        else saved_parallel_workers
    )
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress."
    _start_crm_order_goods_runtime(
        dry_run=dry_run,
        batch_size=normalized_batch_size,
        parallel_workers=normalized_parallel_workers,
        list_url=list_url,
        order_id=normalized_order_id,
    )
    threading.Thread(
        target=_crm_order_goods_run_thread,
        args=(bool(dry_run), normalized_batch_size, normalized_parallel_workers, _normalize_crm_list_url(list_url), normalized_order_id),
        daemon=True,
    ).start()
    if normalized_order_id:
        if dry_run:
            return True, f"Single Stock dry run started for order {normalized_order_id}."
        return True, f"Single Stock run started for order {normalized_order_id}."
    scope = _crm_batch_scope_phrase(normalized_batch_size)
    if dry_run:
        return True, f"Order Goods dry run started {scope} in one browser."
    return True, f"Order Goods stock submissions started {scope} in one browser."


def get_crm_order_goods_status_payload():
    runtime = _crm_order_goods_runtime_snapshot()
    ensure_crm_state_file()
    with crm_state_lock:
        state = load_crm_state()
    return {
        "success": True,
        "running": bool(runtime.get("running")),
        "runtime": runtime,
        "state": state,
    }


def _crm_shipping_bypasser_runtime_snapshot():
    with crm_shipping_bypasser_runtime_lock:
        runtime = dict(crm_shipping_bypasser_runtime)
    return _merge_live_automation_status(runtime, "crm.shipping_bypasser")


def _shipping_bypasser_worker_timeout(batch_size=None):
    base_timeout = max(
        600,
        CRM_ACTION_TIMEOUT * 40,
        CRM_SHIPPING_BYPASSER_BASE_TIMEOUT_SECONDS,
    )
    extra_order_timeout = max(
        240,
        CRM_ACTION_TIMEOUT * 16,
        CRM_SHIPPING_BYPASSER_EXTRA_ORDER_TIMEOUT_SECONDS,
    )
    normalized_batch_size = _normalize_crm_batch_size(batch_size, default=0, minimum=1, maximum=25, allow_unlimited=True)
    if normalized_batch_size is None:
        return CRM_ADDRESS_CONTINUOUS_BATCH_TIMEOUT_SECONDS
    return base_timeout + max(0, normalized_batch_size - 1) * extra_order_timeout


def _execute_crm_shipping_bypasser_worker(
    dry_run=False,
    batch_size=None,
    list_url=None,
    visible=None,
    show_terminal=None,
    order_id=None,
    allow_low_stock_buffer=False,
    allow_nj_only_pickup=False,
    held_order_ids=(),
):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    if _crm_address_value_supplied(order_id) and not normalized_order_id:
        return False, "Order ID must be a 7-digit value or CRM order URL.", {
            "success": False,
            "message": "Order ID must be a 7-digit value or CRM order URL.",
            "action": "shipping_bypass_single",
            "dry_run": bool(dry_run),
            "shipping_filter": "rush",
            "manual_review_required": True,
            "resolution": "invalid_order_id",
        }
    normalized_batch_size = _normalize_crm_batch_size(batch_size, default=0, minimum=1, maximum=25, allow_unlimited=True)
    if normalized_order_id:
        normalized_batch_size = 1
    normalized_list_url = _normalize_crm_list_url(list_url)
    action = "shipping_bypass_single" if normalized_order_id else "shipping_bypass_batch"
    args = ["--action", action]
    visible = bool(dry_run) if visible is None else bool(visible)
    show_terminal = bool(dry_run) if show_terminal is None else bool(show_terminal)
    if visible:
        args.append("--visible")
    if normalized_order_id:
        args.extend(["--order-id", normalized_order_id])
    elif normalized_batch_size is not None:
        args.extend(["--batch-size", str(normalized_batch_size)])
    if normalized_list_url and not normalized_order_id:
        args.extend(["--list-url", normalized_list_url])
    if dry_run:
        args.append("--dry-run")
    if normalized_order_id and allow_low_stock_buffer:
        args.append("--allow-low-stock-buffer")
    if normalized_order_id and allow_nj_only_pickup:
        args.append("--allow-nj-only-pickup")
    ok, message, payload = _run_script(
        CRM_SHIPPING_BYPASSER_SCRIPT,
        args,
        "CRMShippingBypasser",
        timeout=_shipping_bypasser_worker_timeout(normalized_batch_size),
        show_terminal=show_terminal,
        env_overrides=_crm_processing_hold_environment(held_order_ids),
    )
    if not isinstance(payload, dict):
        payload = {"success": bool(ok), "message": str(message)}
    payload.setdefault("action", action)
    payload.setdefault("dry_run", bool(dry_run))
    payload.setdefault("shipping_filter", "rush")
    payload.setdefault("batch_size", normalized_batch_size)
    payload.setdefault("parallel_workers", 1)
    payload.setdefault("stock_buffer_override", bool(normalized_order_id and allow_low_stock_buffer))
    payload.setdefault("nj_only_pickup_allowed", bool(normalized_order_id and allow_nj_only_pickup))
    if normalized_order_id:
        payload.setdefault("target_order_id", normalized_order_id)
        payload.setdefault("order_ids", [normalized_order_id])
    if normalized_list_url and not normalized_order_id:
        payload.setdefault("list_url", normalized_list_url)
    return ok, message, payload


def _shipping_bypasser_failed_order_ids(payload):
    if not isinstance(payload, dict):
        return []
    candidates = []
    report = payload.get("report") if isinstance(payload.get("report"), list) else []
    for item in report:
        if not isinstance(item, dict) or item.get("success"):
            continue
        candidates.append(item.get("order_id"))
    if not candidates:
        for item in _build_crm_order_goods_order_results(payload):
            if isinstance(item, dict) and not item.get("success"):
                candidates.append(item.get("order_id"))
    cleaned = []
    seen = set()
    for raw in candidates:
        order_ids = _extract_crm_order_ids({"order_ids": [raw]})
        if not order_ids:
            continue
        order_id = order_ids[0]
        if order_id in seen:
            continue
        seen.add(order_id)
        cleaned.append(order_id)
    return cleaned


def _shipping_bypasser_problem_details(payload):
    if not isinstance(payload, dict):
        return []
    report = payload.get("report") if isinstance(payload.get("report"), list) else []
    details = []
    seen = set()
    for item in report:
        if not isinstance(item, dict) or item.get("success"):
            continue
        order_ids = _extract_crm_order_ids({"order_ids": [item.get("order_id")]})
        if not order_ids:
            continue
        order_id = order_ids[0]
        descriptor = _crm_stock_tab_descriptor(item)
        key = (order_id, descriptor, str(item.get("outcome") or ""))
        if key in seen:
            continue
        seen.add(key)
        if descriptor and descriptor != "tab":
            detail = f"{order_id} {descriptor}"
        else:
            detail = order_id
        reason = " ".join(str(item.get("message") or item.get("outcome") or "").split())
        details.append(f"{detail}: {reason[:300]}" if reason else detail)
    return details


def _notify_shipping_bypasser_problem_orders(payload, message=None):
    if not isinstance(payload, dict):
        return
    affected = _shipping_bypasser_problem_details(payload)
    # Confirmed purchases may make the overall run a partial success. Its failed
    # tabs still need an alert, including for Mach6 and manually queued orders.
    if bool(payload.get("success")) and not affected:
        return
    text = _concise_automation_failure_message(
        {
            "task_type": "crm.shipping_bypasser",
            "result_context": {
                "report": {
                    "order_details": payload.get("report") if isinstance(payload.get("report"), list) else [],
                }
            },
        },
        message or payload.get("message"),
    )
    if affected:
        suffix = f"; and {len(affected) - 10} more in the report" if len(affected) > 10 else ""
        text = f"{text.rstrip()} Affected: {'; '.join(affected[:10])}{suffix}."
    title = "Shipping Bypasser Needs Attention" if payload.get("success") else "Shipping Bypasser Failed"
    notify_user(title, text)


def _start_crm_shipping_bypasser_runtime(dry_run=False, batch_size=None, list_url=None, order_id=None):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    normalized_batch_size = _normalize_crm_batch_size(
        batch_size,
        default=0,
        minimum=1,
        maximum=25,
        allow_unlimited=True,
    )
    if normalized_order_id:
        normalized_batch_size = 1
    with crm_shipping_bypasser_runtime_lock:
        crm_shipping_bypasser_runtime["running"] = True
        crm_shipping_bypasser_runtime["startedAt"] = datetime.now().isoformat()
        crm_shipping_bypasser_runtime["completedAt"] = None
        crm_shipping_bypasser_runtime["lastAction"] = "shipping_bypass_single" if normalized_order_id else "shipping_bypass_batch"
        crm_shipping_bypasser_runtime["targetOrderId"] = normalized_order_id
        crm_shipping_bypasser_runtime["batchSize"] = normalized_batch_size
        crm_shipping_bypasser_runtime["parallelWorkers"] = 1
        crm_shipping_bypasser_runtime["listUrl"] = None if normalized_order_id else _normalize_crm_list_url(list_url)
        crm_shipping_bypasser_runtime["orderCount"] = 0
        crm_shipping_bypasser_runtime["currentOrderIndex"] = 0
        crm_shipping_bypasser_runtime["totalOrderCount"] = 1 if normalized_order_id else 0
        crm_shipping_bypasser_runtime["currentStage"] = "queued"
        crm_shipping_bypasser_runtime["refreshPasses"] = 0
        crm_shipping_bypasser_runtime["lastMessage"] = f"Single Shipping Bypasser queued for order {normalized_order_id}." if normalized_order_id else "Shipping Bypasser queued."
        crm_shipping_bypasser_runtime["lastSuccess"] = None
        crm_shipping_bypasser_runtime["dryRun"] = bool(dry_run)
        crm_shipping_bypasser_runtime["payload"] = None


def _finish_crm_shipping_bypasser_runtime(ok, message, payload, release_lock=True):
    payload = payload if isinstance(payload, dict) else {}
    with crm_shipping_bypasser_runtime_lock:
        crm_shipping_bypasser_runtime["running"] = False
        crm_shipping_bypasser_runtime["completedAt"] = datetime.now().isoformat()
        crm_shipping_bypasser_runtime["lastMessage"] = _automation_runtime_display_message("crm.shipping_bypasser", ok, message, payload)
        crm_shipping_bypasser_runtime["lastSuccess"] = bool(ok)
        crm_shipping_bypasser_runtime["targetOrderId"] = _normalize_crm_single_order_id(payload.get("target_order_id"))
        crm_shipping_bypasser_runtime["orderCount"] = _extract_crm_order_count(payload)
        crm_shipping_bypasser_runtime["currentOrderIndex"] = crm_shipping_bypasser_runtime["orderCount"]
        crm_shipping_bypasser_runtime["totalOrderCount"] = crm_shipping_bypasser_runtime["orderCount"]
        crm_shipping_bypasser_runtime["currentStage"] = None
        crm_shipping_bypasser_runtime["parallelWorkers"] = 1
        crm_shipping_bypasser_runtime["refreshPasses"] = max(0, int(_safe_float(payload.get("refresh_passes"), 0)))
        crm_shipping_bypasser_runtime["payload"] = payload
    if release_lock and crm_lock.locked():
        crm_lock.release()


def _persist_crm_shipping_bypasser_run_result(ok, message, payload, dry_run=False):
    ensure_crm_state_file()
    timestamp = datetime.now().isoformat()
    order_count = _extract_crm_order_count(payload)
    order_ids = _extract_crm_order_ids(payload)
    order_results = _build_crm_shipping_bypasser_order_results(payload)
    effective_ok = bool(ok or _crm_shipping_bypasser_order_results_success(order_results))
    history_message = _compact_crm_shipping_bypasser_history_message(message)
    duration_seconds = _normalize_duration_seconds(payload.get("duration_seconds") if isinstance(payload, dict) else None)
    if duration_seconds is None:
        duration_seconds = _runtime_duration_seconds(_crm_shipping_bypasser_runtime_snapshot())
    with crm_state_lock:
        state = load_crm_state()
        state["last_run_timestamp"] = timestamp
        state["last_run_success"] = effective_ok
        state["last_run_message"] = history_message
        state["last_run_duration_seconds"] = duration_seconds
        state["last_order_count"] = order_count
        state["last_order_ids"] = order_ids
        state["total_runs"] = max(0, int(_safe_float(state.get("total_runs"), 0))) + 1
        if effective_ok and not dry_run:
            state["total_orders_processed"] = (
                max(0, int(_safe_float(state.get("total_orders_processed"), 0))) + order_count
            )
        entry = {
            "timestamp": timestamp,
            "automation_key": "shipping_bypasser",
            "automation_label": "Shipping Bypasser",
            "success": effective_ok,
            "order_count": order_count,
            "order_ids": order_ids,
            "parallel_workers": 1,
            "order_results": order_results,
            "duration_seconds": duration_seconds,
            "message": history_message,
            "dry_run": bool(dry_run),
        }
        history = state.get("run_history") if isinstance(state.get("run_history"), list) else []
        state["run_history"] = [entry] + history[:19]
        save_crm_state(state)
    return state


def _crm_shipping_bypasser_run_thread(dry_run=False, batch_size=None, list_url=None, order_id=None, allow_low_stock_buffer=False):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    ok = False
    message = "Shipping Bypasser did not run."
    payload = {"success": False, "message": message}
    try:
        log_automation_event(
            "crm.shipping_bypasser",
            "STARTED",
            f"Run started. dry_run={bool(dry_run)} action={'shipping_bypass_single' if normalized_order_id else 'shipping_bypass_batch'} order_id={normalized_order_id or ''} batch_size={_crm_batch_size_display(batch_size)} list_url={_normalize_crm_list_url(list_url)}",
            source="server.py",
        )
        ok, message, payload = _execute_crm_shipping_bypasser_worker(
            dry_run=dry_run,
            batch_size=batch_size,
            list_url=list_url,
            order_id=normalized_order_id,
            allow_low_stock_buffer=allow_low_stock_buffer,
            # Standalone single-order tasks are manually queued; Processing steps call the worker directly.
            allow_nj_only_pickup=bool(normalized_order_id),
        )
    except Exception as e:
        logger.exception("CRM Shipping Bypasser background run failed unexpectedly")
        ok = False
        message = str(e)
        payload = {"success": False, "message": message, "error_type": type(e).__name__}
    finally:
        state = _persist_crm_shipping_bypasser_run_result(ok, message, payload, dry_run=dry_run)
        _audit_result("crm.shipping_bypasser", ok, message)
        payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
        payload["state"] = state
        _notify_shipping_bypasser_problem_orders(payload, message)
        _finish_crm_shipping_bypasser_runtime(ok, message, payload, release_lock=True)


def start_crm_shipping_bypasser_run(dry_run=False, batch_size=None, list_url=None, order_id=None, allow_low_stock_buffer=False):
    normalized_order_id = _normalize_crm_single_order_id(order_id) if _crm_address_value_supplied(order_id) else None
    if _crm_address_value_supplied(order_id) and not normalized_order_id:
        return False, "Order ID must be a 7-digit value or CRM order URL."
    normalized_batch_size = None
    if normalized_order_id:
        normalized_batch_size = 1
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress."
    _start_crm_shipping_bypasser_runtime(
        dry_run=dry_run,
        batch_size=normalized_batch_size,
        list_url=list_url,
        order_id=normalized_order_id,
    )
    threading.Thread(
        target=_crm_shipping_bypasser_run_thread,
        args=(
            bool(dry_run),
            normalized_batch_size,
            _normalize_crm_list_url(list_url),
            normalized_order_id,
            bool(normalized_order_id and allow_low_stock_buffer),
        ),
        daemon=True,
    ).start()
    if normalized_order_id:
        if dry_run:
            return True, f"Single Shipping Bypasser dry run started for order {normalized_order_id}."
        return True, f"Single Shipping Bypasser run started for order {normalized_order_id}."
    if dry_run:
        return True, "Shipping Bypasser dry run started."
    return True, "Shipping Bypasser started."


def get_crm_shipping_bypasser_status_payload():
    runtime = _crm_shipping_bypasser_runtime_snapshot()
    ensure_crm_state_file()
    with crm_state_lock:
        state = load_crm_state()
    return {
        "success": True,
        "running": bool(runtime.get("running")),
        "runtime": runtime,
        "state": state,
    }


def _crm_push_back_runtime_snapshot():
    with crm_push_back_runtime_lock:
        runtime = dict(crm_push_back_runtime)
    return _merge_live_automation_status(runtime, "crm.push_back")


def _push_back_worker_timeout(batch_size=None, parallel_workers=1):
    base_timeout = max(600, CRM_ACTION_TIMEOUT * 40)
    normalized_batch_size = _normalize_crm_batch_size(batch_size, default=0, minimum=1, maximum=25, allow_unlimited=True)
    normalized_parallel_workers = _normalize_crm_positive_int(
        parallel_workers,
        default=1,
        minimum=1,
        maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
    )
    if normalized_batch_size is None:
        return CRM_ADDRESS_CONTINUOUS_BATCH_TIMEOUT_SECONDS
    normalized_parallel_workers = min(normalized_parallel_workers, normalized_batch_size)
    waves = max(1, math.ceil(normalized_batch_size / max(1, normalized_parallel_workers)))
    return base_timeout + max(0, waves - 1) * max(180, CRM_ACTION_TIMEOUT * 12)


def _build_crm_push_back_order_results(payload):
    if not isinstance(payload, dict):
        return []
    report = payload.get("report") if isinstance(payload.get("report"), list) else []
    rows = []
    seen = set()
    for item in report[:100]:
        if not isinstance(item, dict):
            continue
        order_ids = _extract_crm_order_ids({"order_ids": [item.get("order_id")]})
        if not order_ids:
            continue
        order_id = order_ids[0]
        if order_id in seen:
            continue
        seen.add(order_id)
        success = bool(item.get("success"))
        outcome = str(item.get("outcome") or "")
        rows.append(
            {
                "order_id": order_id,
                "success": success,
                "status": _crm_order_goods_outcome_label(outcome, success),
                "outcome": outcome,
                "message": str(item.get("message") or ""),
                "duration_seconds": _normalize_duration_seconds(item.get("duration_seconds") or item.get("session_duration_seconds")),
                "production_date": item.get("production_date"),
                "target_production_date": item.get("target_production_date"),
                "saved_production_date": item.get("saved_production_date"),
                "due_date": item.get("due_date"),
                "original_due_date": item.get("original_due_date"),
                "target_due_date": item.get("target_due_date"),
                "absolute_latest_date": item.get("absolute_latest_date"),
                "manual_review_required": bool(item.get("manual_review_required")),
                "stock_order_attempted": bool(item.get("stock_order_attempted")),
                "stock_order_success": item.get("stock_order_success") if item.get("stock_order_attempted") else None,
                "stock_order_results": item.get("stock_order_results") if isinstance(item.get("stock_order_results"), list) else None,
                **({"stock_issues": list(item["stock_issues"])} if isinstance(item.get("stock_issues"), list) else {}),
            }
        )
    if rows:
        return rows
    return _normalize_crm_stock_order_results(
        [],
        fallback_order_ids=_extract_crm_order_ids(payload),
        fallback_success=bool(payload.get("success")),
        fallback_message=str(payload.get("message") or ""),
    )


def _execute_crm_push_back_worker(dry_run=False, batch_size=None, processing_filter="rush", list_url=None, visible=None, show_terminal=None, order_id=None, parallel_workers=1, held_order_ids=()):
    normalized_filter = _normalize_crm_shipping_filter(processing_filter)
    if normalized_filter not in {"rush", "high_value", "813", "free", "all"}:
        message = "Push Back is available for Rush, High Value, Free, ALL, and 813 modes."
        return False, message, {
            "success": False,
            "message": message,
            "action": "push_back_batch",
            "dry_run": bool(dry_run),
            "shipping_filter": normalized_filter,
            "manual_review_required": False,
            "resolution": "unsupported_filter",
        }
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    if _crm_address_value_supplied(order_id) and not normalized_order_id:
        message = "Order ID must be a 7-digit value or CRM order URL."
        return False, message, {
            "success": False,
            "message": message,
            "action": "push_back_single",
            "dry_run": bool(dry_run),
            "shipping_filter": normalized_filter,
            "manual_review_required": True,
            "resolution": "invalid_order_id",
        }
    normalized_batch_size = _normalize_crm_batch_size(batch_size, default=0, minimum=1, maximum=25, allow_unlimited=True)
    normalized_parallel_workers = _normalize_crm_positive_int(
        parallel_workers,
        default=1,
        minimum=1,
        maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
    )
    if normalized_batch_size is not None:
        normalized_parallel_workers = min(normalized_parallel_workers, normalized_batch_size)
    if normalized_order_id:
        normalized_batch_size = 1
        normalized_parallel_workers = 1
    normalized_list_url = _normalize_crm_list_url(list_url)
    action = "push_back_single" if normalized_order_id else "push_back_batch"
    args = ["--action", action, "--processing-filter", normalized_filter]
    visible = bool(dry_run) if visible is None else bool(visible)
    show_terminal = bool(dry_run) if show_terminal is None else bool(show_terminal)
    if visible:
        args.append("--visible")
    if normalized_order_id:
        args.extend(["--order-id", normalized_order_id])
    elif normalized_batch_size is not None:
        args.extend(["--batch-size", str(normalized_batch_size)])
    args.extend(["--parallel-workers", str(normalized_parallel_workers)])
    if normalized_list_url and not normalized_order_id:
        args.extend(["--list-url", normalized_list_url])
    if dry_run:
        args.append("--dry-run")
    ok, message, payload = _run_script(
        CRM_PUSH_BACK_SCRIPT,
        args,
        "CRMPushBack",
        timeout=_push_back_worker_timeout(normalized_batch_size, normalized_parallel_workers),
        show_terminal=show_terminal,
        env_overrides=_crm_processing_hold_environment(held_order_ids),
    )
    if not isinstance(payload, dict):
        payload = {"success": bool(ok), "message": str(message)}
    payload.setdefault("action", action)
    payload.setdefault("dry_run", bool(dry_run))
    payload.setdefault("shipping_filter", normalized_filter)
    payload.setdefault("batch_size", normalized_batch_size)
    payload.setdefault("parallel_workers", normalized_parallel_workers)
    if normalized_order_id:
        payload.setdefault("target_order_id", normalized_order_id)
        payload.setdefault("order_ids", [normalized_order_id])
    if normalized_list_url and not normalized_order_id:
        payload.setdefault("list_url", normalized_list_url)
    return ok, message, payload


def _start_crm_push_back_runtime(dry_run=False, batch_size=None, processing_filter="rush", list_url=None, order_id=None, parallel_workers=1):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    normalized_batch_size = _normalize_crm_batch_size(
        batch_size,
        default=0,
        minimum=1,
        maximum=25,
        allow_unlimited=True,
    )
    normalized_parallel_workers = _normalize_crm_positive_int(
        parallel_workers,
        default=1,
        minimum=1,
        maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
    )
    if normalized_batch_size is not None:
        normalized_parallel_workers = min(normalized_parallel_workers, normalized_batch_size)
    if normalized_order_id:
        normalized_batch_size = 1
        normalized_parallel_workers = 1
    with crm_push_back_runtime_lock:
        crm_push_back_runtime["running"] = True
        crm_push_back_runtime["startedAt"] = datetime.now().isoformat()
        crm_push_back_runtime["completedAt"] = None
        crm_push_back_runtime["lastAction"] = "push_back_single" if normalized_order_id else "push_back_batch"
        crm_push_back_runtime["targetOrderId"] = normalized_order_id
        crm_push_back_runtime["processingFilter"] = _normalize_crm_shipping_filter(processing_filter)
        crm_push_back_runtime["batchSize"] = normalized_batch_size
        crm_push_back_runtime["parallelWorkers"] = normalized_parallel_workers
        crm_push_back_runtime["listUrl"] = None if normalized_order_id else _normalize_crm_list_url(list_url)
        crm_push_back_runtime["orderCount"] = 0
        crm_push_back_runtime["currentOrderIndex"] = 0
        crm_push_back_runtime["totalOrderCount"] = 1 if normalized_order_id else 0
        crm_push_back_runtime["currentStage"] = "queued"
        crm_push_back_runtime["refreshPasses"] = 0
        crm_push_back_runtime["lastMessage"] = f"Single Push Back queued for order {normalized_order_id}." if normalized_order_id else "Push Back queued."
        crm_push_back_runtime["lastSuccess"] = None
        crm_push_back_runtime["dryRun"] = bool(dry_run)
        crm_push_back_runtime["payload"] = None


def _finish_crm_push_back_runtime(ok, message, payload, release_lock=True):
    payload = payload if isinstance(payload, dict) else {}
    with crm_push_back_runtime_lock:
        crm_push_back_runtime["running"] = False
        crm_push_back_runtime["completedAt"] = datetime.now().isoformat()
        crm_push_back_runtime["lastMessage"] = _automation_runtime_display_message("crm.push_back", ok, message, payload)
        crm_push_back_runtime["lastSuccess"] = bool(ok)
        crm_push_back_runtime["targetOrderId"] = _normalize_crm_single_order_id(payload.get("target_order_id"))
        crm_push_back_runtime["orderCount"] = _extract_crm_order_count(payload)
        crm_push_back_runtime["currentOrderIndex"] = crm_push_back_runtime["orderCount"]
        crm_push_back_runtime["totalOrderCount"] = crm_push_back_runtime["orderCount"]
        crm_push_back_runtime["currentStage"] = None
        crm_push_back_runtime["parallelWorkers"] = _normalize_crm_positive_int(
            payload.get("parallel_workers"),
            default=crm_push_back_runtime.get("parallelWorkers") or 1,
            minimum=1,
            maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
        )
        crm_push_back_runtime["refreshPasses"] = max(0, int(_safe_float(payload.get("refresh_passes"), 0)))
        crm_push_back_runtime["payload"] = payload
    if release_lock and crm_lock.locked():
        crm_lock.release()


def _persist_crm_push_back_run_result(ok, message, payload, dry_run=False):
    ensure_crm_state_file()
    timestamp = datetime.now().isoformat()
    order_count = _extract_crm_order_count(payload)
    order_ids = _extract_crm_order_ids(payload)
    order_results = _build_crm_push_back_order_results(payload)
    duration_seconds = _normalize_duration_seconds(payload.get("duration_seconds") if isinstance(payload, dict) else None)
    if duration_seconds is None:
        duration_seconds = _runtime_duration_seconds(_crm_push_back_runtime_snapshot())
    stage_timings = _normalize_stage_timings(payload.get("stage_timings") if isinstance(payload, dict) else [])
    parallel_workers = _normalize_crm_positive_int(
        payload.get("parallel_workers") if isinstance(payload, dict) else 1,
        default=1,
        minimum=1,
        maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
    )
    with crm_state_lock:
        state = load_crm_state()
        state["last_run_timestamp"] = timestamp
        state["last_run_success"] = bool(ok)
        state["last_run_message"] = str(message)
        state["last_run_duration_seconds"] = duration_seconds
        state["last_stage_timings"] = stage_timings
        state["last_order_count"] = order_count
        state["last_order_ids"] = order_ids
        state["total_runs"] = max(0, int(_safe_float(state.get("total_runs"), 0))) + 1
        if ok and not dry_run:
            state["total_orders_processed"] = (
                max(0, int(_safe_float(state.get("total_orders_processed"), 0))) + order_count
            )
        entry = {
            "timestamp": timestamp,
            "automation_key": "push_back",
            "automation_label": "Push Back",
            "success": bool(ok),
            "order_count": order_count,
            "order_ids": order_ids,
            "parallel_workers": parallel_workers,
            "order_results": order_results,
            "duration_seconds": duration_seconds,
            "stage_timings": stage_timings,
            "message": str(message),
            "dry_run": bool(dry_run),
        }
        history = state.get("run_history") if isinstance(state.get("run_history"), list) else []
        state["run_history"] = [entry] + history[:19]
        save_crm_state(state)
    return state


def _crm_push_back_run_thread(dry_run=False, batch_size=None, processing_filter="rush", list_url=None, order_id=None, parallel_workers=1):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    normalized_filter = _normalize_crm_shipping_filter(processing_filter)
    ok = False
    message = "Push Back did not run."
    payload = {"success": False, "message": message}
    try:
        log_automation_event(
            "crm.push_back",
            "STARTED",
            f"Run started. dry_run={bool(dry_run)} action={'push_back_single' if normalized_order_id else 'push_back_batch'} order_id={normalized_order_id or ''} filter={normalized_filter} batch_size={_crm_batch_size_display(batch_size)} parallel_workers={parallel_workers} list_url={_normalize_crm_list_url(list_url)}",
            source="server.py",
        )
        ok, message, payload = _execute_crm_push_back_worker(
            dry_run=dry_run,
            batch_size=batch_size,
            processing_filter=normalized_filter,
            list_url=list_url,
            order_id=normalized_order_id,
            parallel_workers=parallel_workers,
        )
    except Exception as e:
        logger.exception("CRM Push Back background run failed unexpectedly")
        ok = False
        message = str(e)
        payload = {"success": False, "message": message, "error_type": type(e).__name__}
    finally:
        state = _persist_crm_push_back_run_result(ok, message, payload, dry_run=dry_run)
        _audit_result("crm.push_back", ok, message)
        payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
        payload["state"] = state
        _finish_crm_push_back_runtime(ok, message, payload, release_lock=True)


def start_crm_push_back_run(dry_run=False, batch_size=None, processing_filter="rush", list_url=None, order_id=None, parallel_workers=None):
    normalized_filter = _normalize_crm_shipping_filter(processing_filter)
    if normalized_filter not in {"rush", "high_value", "813", "free", "all"}:
        return False, "Push Back is available for Rush, High Value, Free, ALL, and 813 modes."
    normalized_order_id = _normalize_crm_single_order_id(order_id) if _crm_address_value_supplied(order_id) else None
    if _crm_address_value_supplied(order_id) and not normalized_order_id:
        return False, "Order ID must be a 7-digit value or CRM order URL."
    normalized_batch_size = None
    requested_parallel_workers = _normalize_crm_positive_int(
        parallel_workers,
        default=1,
        minimum=1,
        maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
    )
    saved_parallel_workers = _saved_crm_automation_parallel_workers(default=1)
    normalized_parallel_workers = (
        requested_parallel_workers
        if _crm_address_value_supplied(parallel_workers)
        else saved_parallel_workers
    )
    if normalized_order_id:
        normalized_batch_size = 1
        normalized_parallel_workers = 1
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress."
    _start_crm_push_back_runtime(
        dry_run=dry_run,
        batch_size=normalized_batch_size,
        processing_filter=normalized_filter,
        list_url=list_url,
        order_id=normalized_order_id,
        parallel_workers=normalized_parallel_workers,
    )
    threading.Thread(
        target=_crm_push_back_run_thread,
        args=(bool(dry_run), normalized_batch_size, normalized_filter, _normalize_crm_list_url(list_url), normalized_order_id, normalized_parallel_workers),
        daemon=True,
    ).start()
    if normalized_order_id:
        if dry_run:
            return True, f"Single Push Back dry run started for order {normalized_order_id}."
        return True, f"Single Push Back run started for order {normalized_order_id}."
    if dry_run:
        return True, f"Push Back dry run started with {normalized_parallel_workers} worker(s)."
    return True, f"Push Back started with {normalized_parallel_workers} worker(s)."


def get_crm_push_back_status_payload():
    runtime = _crm_push_back_runtime_snapshot()
    ensure_crm_state_file()
    with crm_state_lock:
        state = load_crm_state()
    return {
        "success": True,
        "running": bool(runtime.get("running")),
        "runtime": runtime,
        "state": state,
    }


def _normalize_crm_auto_split_count(value, *, field_label, minimum=1, maximum=100):
    try:
        number = int(str(value or "").strip())
    except Exception:
        raise ValueError(f"{field_label} is required.")
    if number < minimum:
        raise ValueError(f"{field_label} must be at least {minimum}.")
    if number > maximum:
        raise ValueError(f"{field_label} must be {maximum} or less.")
    return number


def _normalize_crm_auto_split_target(raw):
    text = str(raw or "").strip()
    if not text:
        return None, None
    if re.match(r"^https?://", text, flags=re.I):
        return _normalize_crm_single_order_id(text), text
    order_id = _normalize_crm_single_order_id(text)
    return order_id, None


def _crm_auto_splitter_runtime_snapshot():
    with crm_auto_splitter_runtime_lock:
        return dict(crm_auto_splitter_runtime)


def _start_crm_auto_splitter_runtime(order_target, tab_count, divisions, minimum_tabs=10, dry_run=True, parallel_workers=1):
    order_id, order_url = _normalize_crm_auto_split_target(order_target)
    with crm_auto_splitter_runtime_lock:
        crm_auto_splitter_runtime["running"] = True
        crm_auto_splitter_runtime["startedAt"] = datetime.now().isoformat()
        crm_auto_splitter_runtime["completedAt"] = None
        crm_auto_splitter_runtime["lastAction"] = "split_order"
        crm_auto_splitter_runtime["targetOrderId"] = order_id
        crm_auto_splitter_runtime["orderUrl"] = order_url
        crm_auto_splitter_runtime["listUrl"] = None
        crm_auto_splitter_runtime["orderCount"] = 1
        crm_auto_splitter_runtime["currentOrderIndex"] = 0
        crm_auto_splitter_runtime["totalOrderCount"] = 1
        crm_auto_splitter_runtime["tabCount"] = tab_count
        crm_auto_splitter_runtime["divisions"] = divisions
        crm_auto_splitter_runtime["minimumTabs"] = minimum_tabs
        crm_auto_splitter_runtime["parallelWorkers"] = parallel_workers
        crm_auto_splitter_runtime["lastMessage"] = f"Auto Splitter queued for order {order_id or order_url}."
        crm_auto_splitter_runtime["lastSuccess"] = None
        crm_auto_splitter_runtime["dryRun"] = bool(dry_run)
        crm_auto_splitter_runtime["payload"] = None


def _start_crm_auto_splitter_batch_runtime(list_url, minimum_tabs=10, parallel_workers=1):
    with crm_auto_splitter_runtime_lock:
        crm_auto_splitter_runtime["running"] = True
        crm_auto_splitter_runtime["startedAt"] = datetime.now().isoformat()
        crm_auto_splitter_runtime["completedAt"] = None
        crm_auto_splitter_runtime["lastAction"] = "auto_splitter_batch"
        crm_auto_splitter_runtime["targetOrderId"] = None
        crm_auto_splitter_runtime["orderUrl"] = None
        crm_auto_splitter_runtime["listUrl"] = _normalize_crm_list_url(list_url)
        crm_auto_splitter_runtime["orderCount"] = 0
        crm_auto_splitter_runtime["currentOrderIndex"] = 0
        crm_auto_splitter_runtime["totalOrderCount"] = 0
        crm_auto_splitter_runtime["tabCount"] = None
        crm_auto_splitter_runtime["divisions"] = None
        crm_auto_splitter_runtime["minimumTabs"] = minimum_tabs
        crm_auto_splitter_runtime["parallelWorkers"] = parallel_workers
        crm_auto_splitter_runtime["lastMessage"] = "Auto Splitter is scanning the configured order list."
        crm_auto_splitter_runtime["lastSuccess"] = None
        crm_auto_splitter_runtime["dryRun"] = False
        crm_auto_splitter_runtime["payload"] = None


def _finish_crm_auto_splitter_runtime(ok, message, payload, release_lock=True):
    payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
    with crm_auto_splitter_runtime_lock:
        crm_auto_splitter_runtime["running"] = False
        crm_auto_splitter_runtime["completedAt"] = datetime.now().isoformat()
        crm_auto_splitter_runtime["lastMessage"] = _automation_runtime_display_message("crm.auto_splitter", ok, message, payload)
        crm_auto_splitter_runtime["lastSuccess"] = bool(ok)
        crm_auto_splitter_runtime["targetOrderId"] = _normalize_crm_single_order_id(payload.get("target_order_id"))
        crm_auto_splitter_runtime["orderUrl"] = str(payload.get("order_url") or crm_auto_splitter_runtime.get("orderUrl") or "").strip() or None
        crm_auto_splitter_runtime["orderCount"] = max(0, int(_safe_float(payload.get("order_count"), crm_auto_splitter_runtime.get("orderCount") or 0)))
        crm_auto_splitter_runtime["currentOrderIndex"] = crm_auto_splitter_runtime["orderCount"]
        crm_auto_splitter_runtime["totalOrderCount"] = crm_auto_splitter_runtime["orderCount"]
        tab_count = payload.get("expected_tab_count") or crm_auto_splitter_runtime.get("tabCount")
        divisions = payload.get("divisions") or crm_auto_splitter_runtime.get("divisions")
        crm_auto_splitter_runtime["tabCount"] = (
            _normalize_crm_auto_split_count(tab_count, field_label="Tab count", minimum=1, maximum=1000)
            if tab_count not in (None, "")
            else None
        )
        crm_auto_splitter_runtime["divisions"] = (
            _normalize_crm_auto_split_count(divisions, field_label="Divisions", minimum=1, maximum=100)
            if divisions not in (None, "")
            else None
        )
        crm_auto_splitter_runtime["parallelWorkers"] = _normalize_crm_positive_int(
            payload.get("parallel_workers") or payload.get("parallelWorkers") or crm_auto_splitter_runtime.get("parallelWorkers"),
            default=1,
            minimum=1,
            maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
        )
        crm_auto_splitter_runtime["payload"] = payload
    if release_lock and crm_lock.locked():
        crm_lock.release()


def _crm_auto_splitter_recovery_payload_is_usable(payload, order_id, tab_count, divisions):
    if not isinstance(payload, dict):
        return False
    if bool(payload.get("success")) or bool(payload.get("dry_run")):
        return False
    payload_order_id = _normalize_crm_single_order_id(payload.get("target_order_id") or payload.get("order_id"))
    if not payload_order_id or payload_order_id != _normalize_crm_single_order_id(order_id):
        return False
    if tab_count in (None, "") or divisions in (None, ""):
        return False
    if int(_safe_float(payload.get("expected_tab_count"), 0)) != int(_safe_float(tab_count, 0)):
        return False
    if int(_safe_float(payload.get("divisions"), 0)) != int(_safe_float(divisions, 0)):
        return False
    report = payload.get("report") if isinstance(payload.get("report"), dict) else {}
    return bool(report.get("partial")) and _crm_auto_splitter_recovery_order_ids_from_payload(payload)


def _crm_auto_splitter_recovery_order_ids_from_payload(payload):
    if not isinstance(payload, dict):
        return []
    direct_ids = payload.get("new_order_ids") if isinstance(payload.get("new_order_ids"), list) else []
    report = payload.get("report") if isinstance(payload.get("report"), dict) else {}
    split_orders = report.get("split_orders") if isinstance(report.get("split_orders"), list) else []
    original_order_id = _normalize_crm_single_order_id(
        payload.get("target_order_id") or payload.get("order_id") or report.get("original_order_id")
    )
    order_ids = list(direct_ids) + [
        item.get("order_id")
        for item in split_orders
        if isinstance(item, dict) and not item.get("retained_original")
    ]
    normalized = []
    for value in order_ids:
        order_id = _normalize_crm_single_order_id(value)
        if order_id and order_id != original_order_id and order_id not in normalized:
            normalized.append(order_id)
    return normalized


def _crm_auto_splitter_recovery_candidates(payload):
    if not isinstance(payload, dict):
        return []
    candidates = [payload]
    for row in payload.get("order_results") or []:
        if isinstance(row, dict) and isinstance(row.get("result"), dict):
            candidates.append(row["result"])
    return [
        item for item in candidates
        if _crm_auto_splitter_recovery_payload_is_usable(
            item, item.get("target_order_id") or item.get("order_id"),
            item.get("expected_tab_count"), item.get("divisions"),
        )
    ]


def _crm_auto_splitter_recovery_payload(order_id, tab_count=None, divisions=None):
    with crm_state_lock:
        state = load_crm_state()
        candidates = [
            state.get("last_auto_splitter_recovery_payload"),
            state.get("last_auto_splitter_payload"),
        ]
    for candidate in candidates:
        for payload in _crm_auto_splitter_recovery_candidates(candidate):
            if _crm_auto_splitter_recovery_payload_is_usable(
                payload, order_id,
                payload.get("expected_tab_count") if tab_count in (None, "") else tab_count,
                payload.get("divisions") if divisions in (None, "") else divisions,
            ):
                return payload
    return None


def _crm_auto_splitter_recovery_order_ids(order_id, tab_count, divisions):
    return _crm_auto_splitter_recovery_order_ids_from_payload(
        _crm_auto_splitter_recovery_payload(order_id, tab_count, divisions)
    )


def _crm_auto_splitter_payload_matches_request(payload, order_target, tab_count, divisions, minimum_tabs):
    if not isinstance(payload, dict):
        return False
    order_id, order_url = _normalize_crm_auto_split_target(order_target)
    payload_order_id = _normalize_crm_single_order_id(payload.get("target_order_id") or payload.get("order_id"))
    payload_order_url = str(payload.get("order_url") or "").strip()
    if order_id:
        if payload_order_id != order_id and _normalize_crm_single_order_id(payload_order_url) != order_id:
            return False
    elif order_url and payload_order_url and payload_order_url.rstrip("/") != order_url.rstrip("/"):
        return False

    report = payload.get("report") if isinstance(payload.get("report"), dict) else {}
    payload_minimum_tabs = payload.get("minimum_tabs") or report.get("minimum_tabs")
    if tab_count not in (None, "") and int(_safe_float(payload.get("expected_tab_count") or report.get("expected_tab_count"), 0)) != int(_safe_float(tab_count, 0)):
        return False
    if divisions not in (None, "") and int(_safe_float(payload.get("divisions") or report.get("divisions"), 0)) != int(_safe_float(divisions, 0)):
        return False
    if payload_minimum_tabs is not None and int(_safe_float(payload_minimum_tabs, 0)) != int(_safe_float(minimum_tabs, 0)):
        return False
    return True


def _crm_auto_splitter_recent_dry_run_payload(order_target, tab_count, divisions, minimum_tabs):
    if CRM_AUTO_SPLITTER_PREFLIGHT_REUSE_SECONDS <= 0:
        return None
    if tab_count in (None, "") or divisions in (None, ""):
        return None
    with crm_state_lock:
        state = load_crm_state()
        payload = state.get("last_auto_splitter_payload")
        timestamp = state.get("last_run_timestamp")
    if not isinstance(payload, dict) or not payload.get("success") or not payload.get("dry_run"):
        return None
    if not _crm_auto_splitter_payload_matches_request(payload, order_target, tab_count, divisions, minimum_tabs):
        return None
    try:
        completed_at = datetime.fromisoformat(str(timestamp))
    except Exception:
        return None
    age_seconds = (datetime.now() - completed_at).total_seconds()
    if age_seconds < 0 or age_seconds > CRM_AUTO_SPLITTER_PREFLIGHT_REUSE_SECONDS:
        return None
    reused = dict(payload)
    reused["preflight_reused"] = True
    reused["preflight_reused_age_seconds"] = round(age_seconds, 1)
    return reused


def _normalize_crm_auto_splitter_history(rows):
    cleaned = []
    seen = set()
    for entry in rows or []:
        if not isinstance(entry, dict):
            continue
        row = dict(entry)
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        report = row.get("report") if isinstance(row.get("report"), dict) else payload.get("report") if isinstance(payload.get("report"), dict) else {}
        row["automation_key"] = "auto_splitter"
        row["automation_label"] = "Auto Splitter"
        row["success"] = bool(row.get("success"))
        row["dry_run"] = bool(row.get("dry_run") if row.get("dry_run") is not None else payload.get("dry_run"))
        row["duration_seconds"] = _normalize_duration_seconds(row.get("duration_seconds") if row.get("duration_seconds") is not None else payload.get("duration_seconds"))
        row["message"] = str(row.get("message") or payload.get("message") or "")
        row["order_ids"] = _extract_crm_order_ids({"order_ids": row.get("order_ids") or payload.get("new_order_ids")})
        target_order_id = _normalize_crm_single_order_id(row.get("target_order_id") or payload.get("target_order_id"))
        if target_order_id and target_order_id not in row["order_ids"]:
            row["order_ids"] = [target_order_id] + row["order_ids"]
        row["order_count"] = len(row["order_ids"])
        row["expected_tab_count"] = int(_safe_float(row.get("expected_tab_count") or payload.get("expected_tab_count") or report.get("expected_tab_count"), 0))
        row["divisions"] = int(_safe_float(row.get("divisions") or payload.get("divisions") or report.get("divisions"), 0))
        row["parallel_workers"] = _normalize_crm_positive_int(row.get("parallel_workers") or payload.get("parallel_workers") or report.get("parallel_workers"), default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)
        row["report"] = report
        order_results = row.get("order_results") if isinstance(row.get("order_results"), list) else payload.get("order_results")
        row["order_results"] = _normalize_crm_stock_order_results(
            order_results,
            row["order_ids"],
            row["success"],
            row["message"],
        )
        key = (
            str(row.get("timestamp") or ""),
            row["message"],
            tuple(row["order_ids"]),
            bool(row["dry_run"]),
        )
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(row)
        if len(cleaned) >= 20:
            break
    return cleaned


def _crm_auto_splitter_history_entry(timestamp, ok, message, payload, duration_seconds, order_ids, dry_run):
    payload = payload if isinstance(payload, dict) else {}
    report = payload.get("report") if isinstance(payload.get("report"), dict) else {}
    entry = {
        "timestamp": timestamp,
        "automation_key": "auto_splitter",
        "automation_label": "Auto Splitter",
        "success": bool(ok),
        "order_count": len(order_ids),
        "order_ids": order_ids,
        "duration_seconds": duration_seconds,
        "message": str(message),
        "dry_run": bool(dry_run),
        "expected_tab_count": payload.get("expected_tab_count") or report.get("expected_tab_count"),
        "divisions": payload.get("divisions") or report.get("divisions"),
        "parallel_workers": payload.get("parallel_workers") or report.get("parallel_workers"),
        "report": report,
        "order_results": payload.get("order_results") if isinstance(payload.get("order_results"), list) else [],
    }
    return _normalize_crm_auto_splitter_history([entry])[0]


def _execute_crm_auto_splitter_worker(order_target, tab_count, divisions, minimum_tabs=10, dry_run=True, parallel_workers=1, show_terminal=None):
    order_id, order_url = _normalize_crm_auto_split_target(order_target)
    normalized_parallel_workers = _normalize_crm_positive_int(parallel_workers, default=1, minimum=1, maximum=CRM_SHARED_MAX_PARALLEL_WORKERS)
    if divisions not in (None, ""):
        normalized_parallel_workers = min(normalized_parallel_workers, max(1, int(divisions or 1)))
    if dry_run:
        normalized_parallel_workers = 1
    args = [
        "--action",
        "split_order",
        "--minimum-tabs",
        str(minimum_tabs),
        "--parallel-workers",
        str(normalized_parallel_workers),
    ]
    if tab_count not in (None, ""):
        args.extend(["--tab-count", str(tab_count)])
    if divisions not in (None, ""):
        args.extend(["--divisions", str(divisions)])
    if order_url:
        args.extend(["--order-url", order_url])
    elif order_id:
        args.extend(["--order-id", order_id])
    else:
        return False, "Enter a valid order number or CRM order link.", {"success": False, "message": "Enter a valid order number or CRM order link."}
    recovery_file = None
    recovery = _crm_auto_splitter_recovery_payload(order_id, tab_count, divisions)
    recovery_report = recovery.get("report") if recovery else {}
    if (recovery_report.get("retain_original") is True or recovery_report.get("stock_method_transition")) and recovery_report.get("split_plan"):
        recovery_file = result_file(f"crm_auto_splitter_resume_{uuid.uuid4().hex}.json")
        with open(recovery_file, "w", encoding="utf-8") as handle:
            json.dump(recovery_report, handle)
        args.extend(["--resume-report-file", recovery_file])
        for resume_order_id in _crm_auto_splitter_recovery_order_ids_from_payload(recovery):
            args.extend(["--resume-existing-order-id", resume_order_id])
    if dry_run:
        args.append("--dry-run")
    else:
        args.append("--real")
        if not recovery_file and tab_count not in (None, "") and divisions not in (None, ""):
            for resume_order_id in _crm_auto_splitter_recovery_order_ids(order_id, tab_count, divisions):
                args.extend(["--resume-existing-order-id", resume_order_id])
    try:
        ok, message, payload = _run_script(
            CRM_AUTO_SPLITTER_SCRIPT,
            args,
            "CRMAutoSplitter",
            timeout=max(1800, CRM_ACTION_TIMEOUT * 120),
            show_terminal=bool(dry_run) if show_terminal is None else bool(show_terminal),
        )
    finally:
        if recovery_file and os.path.isfile(recovery_file):
            os.remove(recovery_file)
    if not isinstance(payload, dict):
        payload = {"success": bool(ok), "message": str(message)}
    payload.setdefault("action", "split_order")
    payload.setdefault("dry_run", bool(dry_run))
    payload.setdefault("target_order_id", order_id)
    payload.setdefault("order_url", order_url)
    if tab_count not in (None, ""):
        payload.setdefault("expected_tab_count", tab_count)
    if divisions not in (None, ""):
        payload.setdefault("divisions", divisions)
    payload.setdefault("parallel_workers", normalized_parallel_workers)
    return ok, message, payload


def _crm_auto_splitter_preflight_fingerprint(payload):
    """Return a conservative fingerprint used only to block exact source duplicates."""
    if not isinstance(payload, dict) or not payload.get("success"):
        return None
    report = payload.get("report") if isinstance(payload.get("report"), dict) else {}
    designs = report.get("designs") if isinstance(report.get("designs"), list) else []
    design_rows = []
    for design in designs:
        if not isinstance(design, dict):
            return None
        design_id = str(design.get("design_id") or "").strip()
        if not design_id.isdigit():
            return None
        design_rows.append(
            (
                design_id,
                int(_safe_float(design.get("quantity"), 0)),
                str(design.get("subtotal") or "").strip(),
            )
        )
    if not design_rows:
        return None
    totals = report.get("totals") if isinstance(report.get("totals"), dict) else {}
    return (
        tuple(sorted(design_rows)),
        str(totals.get("grand_total") or "").strip(),
        str(totals.get("paid") or "").strip(),
        str(totals.get("shipping") or "").strip(),
        int(_safe_float(payload.get("detected_tab_count") or report.get("detected_tab_count"), 0)),
    )


def _crm_auto_splitter_duplicate_preflight_groups(preflight_rows):
    grouped = {}
    for order_id, payload in (preflight_rows or {}).items():
        fingerprint = _crm_auto_splitter_preflight_fingerprint(payload)
        if fingerprint is not None:
            grouped.setdefault(fingerprint, []).append(str(order_id))
    return [order_ids for order_ids in grouped.values() if len(order_ids) > 1]


def _crm_auto_splitter_payload_has_partial_mutation(payload):
    if not isinstance(payload, dict):
        return False
    if _extract_crm_order_ids({"order_ids": payload.get("new_order_ids")}):
        return True
    report = payload.get("report") if isinstance(payload.get("report"), dict) else {}
    split_orders = report.get("split_orders") if isinstance(report.get("split_orders"), list) else []
    if any(isinstance(item, dict) and item.get("order_id") for item in split_orders):
        return True
    return bool(report.get("partial") and int(_safe_float(report.get("completed_split_count"), 0)) > 0)


def _execute_crm_auto_splitter_batch(list_url, minimum_tabs=10, parallel_workers=1, held_order_ids=()):
    started = time.monotonic()
    normalized_list_url = _normalize_crm_list_url(list_url)
    normalized_workers = _normalize_crm_positive_int(
        parallel_workers,
        default=1,
        minimum=1,
        maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
    )
    scan_ok, scan_message, scan_payload = _run_script(
        CRM_AUTO_SPLITTER_SCRIPT,
        ["--action", "process_batch", "--list-url", normalized_list_url, "--dry-run"],
        "CRMAutoSplitterListScan",
        timeout=max(600, CRM_ACTION_TIMEOUT * 40),
        show_terminal=False,
    )
    scan_payload = scan_payload if isinstance(scan_payload, dict) else {}
    if not scan_ok:
        payload = {
            "success": False,
            "message": f"Auto Splitter list scan failed: {scan_message}",
            "action": "auto_splitter_batch",
            "list_url": normalized_list_url,
            "order_count": 0,
            "order_ids": [],
            "order_results": [],
            "list_scan": scan_payload,
            "duration_seconds": round(time.monotonic() - started, 2),
        }
        return False, payload["message"], payload

    order_ids = [order_id for order_id in _extract_crm_order_ids(scan_payload) if order_id not in held_order_ids]
    with crm_auto_splitter_runtime_lock:
        crm_auto_splitter_runtime["orderCount"] = len(order_ids)
        crm_auto_splitter_runtime["totalOrderCount"] = len(order_ids)

    order_results_by_id = {}
    new_order_ids = []
    preflight_rows = {}

    # Inspect every source before the first live mutation. This makes it
    # possible to block two different CRM order IDs that contain the exact
    # same designs, quantities, and money totals.
    for index, order_id in enumerate(order_ids, start=1):
        if _automation_stop_is_blocking():
            order_results_by_id[order_id] = {
                "order_id": order_id,
                "success": False,
                "status": "Stopped",
                "outcome": "stopped",
                "message": _force_stop_message("Auto Splitter"),
            }
            break
        with crm_auto_splitter_runtime_lock:
            crm_auto_splitter_runtime["targetOrderId"] = order_id
            crm_auto_splitter_runtime["currentOrderIndex"] = index
            crm_auto_splitter_runtime["lastMessage"] = f"Checking Auto Splitter order {order_id} ({index}/{len(order_ids)})."

        preflight_ok, preflight_message, preflight_payload = _execute_crm_auto_splitter_worker(
            order_id,
            None,
            None,
            minimum_tabs=minimum_tabs,
            dry_run=True,
            parallel_workers=1,
            show_terminal=False,
        )
        preflight_payload = preflight_payload if isinstance(preflight_payload, dict) else {}
        if not preflight_ok:
            order_results_by_id[order_id] = {
                "order_id": order_id,
                "success": False,
                "status": "Preflight failed",
                "outcome": "preflight_failed",
                "message": str(preflight_message),
                "preflight": preflight_payload,
            }
            continue
        preflight_rows[order_id] = preflight_payload

    duplicate_groups = _crm_auto_splitter_duplicate_preflight_groups(preflight_rows)
    for duplicate_order_ids in duplicate_groups:
        duplicate_label = " and ".join(duplicate_order_ids)
        for order_id in duplicate_order_ids:
            order_results_by_id[order_id] = {
                "order_id": order_id,
                "success": False,
                "status": "Duplicate source blocked",
                "outcome": "duplicate_source_blocked",
                "message": (
                    f"Blocked before making CRM changes because source orders {duplicate_label} "
                    "have the same designs, quantities, payment totals, and shipping total."
                ),
                "preflight": preflight_rows[order_id],
                "duplicate_order_ids": list(duplicate_order_ids),
            }

    stopped_after_partial_failure = None
    for index, order_id in enumerate(order_ids, start=1):
        if order_id in order_results_by_id:
            continue
        preflight_payload = preflight_rows.get(order_id)
        if not isinstance(preflight_payload, dict):
            continue
        if _automation_stop_is_blocking():
            order_results_by_id[order_id] = {
                "order_id": order_id,
                "success": False,
                "status": "Stopped",
                "outcome": "stopped",
                "message": _force_stop_message("Auto Splitter"),
            }
            break
        with crm_auto_splitter_runtime_lock:
            crm_auto_splitter_runtime["targetOrderId"] = order_id
            crm_auto_splitter_runtime["currentOrderIndex"] = index
            crm_auto_splitter_runtime["lastMessage"] = f"Auto-splitting order {order_id} ({index}/{len(order_ids)})."

        detected_tabs = preflight_payload.get("expected_tab_count") or preflight_payload.get("detected_tab_count")
        divisions = preflight_payload.get("divisions")
        live_ok, live_message, live_payload = _execute_crm_auto_splitter_worker(
            order_id,
            detected_tabs,
            divisions,
            minimum_tabs=minimum_tabs,
            dry_run=False,
            parallel_workers=normalized_workers,
            show_terminal=False,
        )
        live_payload = live_payload if isinstance(live_payload, dict) else {}
        created_ids = _extract_crm_order_ids({"order_ids": live_payload.get("new_order_ids")})
        for created_id in created_ids:
            if created_id not in new_order_ids:
                new_order_ids.append(created_id)
        order_results_by_id[order_id] = {
            "order_id": order_id,
            "success": bool(live_ok),
            "status": "Completed" if live_ok else "Needs attention",
            "outcome": "split_completed" if live_ok else "split_failed",
            "message": str(live_message),
            "detected_tab_count": detected_tabs,
            "divisions": divisions,
            "new_order_ids": created_ids,
            "preflight": preflight_payload,
            "result": live_payload,
        }
        # Keep partial failures in the report and continue with other source orders.
        # Never rerun the failed source here: it may already have created split orders.

    order_results = [order_results_by_id[order_id] for order_id in order_ids if order_id in order_results_by_id]

    failed_count = sum(1 for item in order_results if not item.get("success"))
    completed_count = sum(1 for item in order_results if item.get("success"))
    total_warnings = [
        f"Order {item['order_id']}: {item['result']['total_mismatch_warning']}"
        for item in order_results
        if (item.get("result") or {}).get("total_mismatch_warning")
    ]
    ok = failed_count == 0 and len(order_results) == len(order_ids)
    if not order_ids:
        message = "Auto Splitter found no orders on the configured list."
        ok = True
    elif ok:
        message = f"Auto Splitter completed {completed_count}/{len(order_ids)} order(s)."
    else:
        message = f"Auto Splitter completed {completed_count}/{len(order_ids)} order(s); {failed_count} need attention."
    if total_warnings:
        message += " Price warnings: " + " ".join(total_warnings)
    payload = {
        "success": ok,
        "message": message,
        "action": "auto_splitter_batch",
        "dry_run": False,
        "list_url": normalized_list_url,
        "order_count": len(order_ids),
        "order_ids": order_ids,
        "new_order_ids": new_order_ids,
        "order_results": order_results,
        "parallel_workers": normalized_workers,
        "duplicate_source_groups": duplicate_groups,
        "stopped_after_partial_failure_order_id": stopped_after_partial_failure,
        "list_scan": scan_payload,
        "duration_seconds": round(time.monotonic() - started, 2),
    }
    return ok, message, payload


def _persist_crm_auto_splitter_run_result(ok, message, payload, dry_run=True):
    ensure_crm_state_file()
    payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
    timestamp = datetime.now().isoformat()
    target_order_id = _normalize_crm_single_order_id(payload.get("target_order_id"))
    new_order_ids = [
        _normalize_crm_single_order_id(value)
        for value in (payload.get("new_order_ids") if isinstance(payload.get("new_order_ids"), list) else [])
    ]
    new_order_ids = [value for value in new_order_ids if value]
    order_ids = _extract_crm_order_ids(payload)
    if target_order_id and target_order_id not in order_ids:
        order_ids.insert(0, target_order_id)
    for new_order_id in new_order_ids:
        if new_order_id not in order_ids:
            order_ids.append(new_order_id)
    duration_seconds = _normalize_duration_seconds(payload.get("duration_seconds"))
    if duration_seconds is None:
        duration_seconds = _runtime_duration_seconds(_crm_auto_splitter_runtime_snapshot())

    with crm_state_lock:
        state = load_crm_state()
        previous_recovery_payload = state.get("last_auto_splitter_recovery_payload") or state.get("last_auto_splitter_payload")
        previous_recovery_usable = bool(_crm_auto_splitter_recovery_candidates(previous_recovery_payload))
        state["last_run_timestamp"] = timestamp
        state["last_run_success"] = bool(ok)
        state["last_run_message"] = str(message)
        state["last_run_duration_seconds"] = duration_seconds
        state["last_order_count"] = len(order_ids)
        state["last_order_ids"] = order_ids
        state["last_auto_splitter_payload"] = payload
        if ok and not dry_run:
            state.pop("last_auto_splitter_recovery_payload", None)
        elif (
            not ok
            and not dry_run
            and _crm_auto_splitter_recovery_candidates(payload)
        ):
            state["last_auto_splitter_recovery_payload"] = payload
        elif dry_run and previous_recovery_usable:
            state["last_auto_splitter_recovery_payload"] = previous_recovery_payload
        state["total_runs"] = max(0, int(_safe_float(state.get("total_runs"), 0))) + 1
        if ok and not dry_run:
            state["total_orders_processed"] = (
                max(0, int(_safe_float(state.get("total_orders_processed"), 0))) + len(new_order_ids)
            )
        entry = _crm_auto_splitter_history_entry(timestamp, ok, message, payload, duration_seconds, order_ids, dry_run)
        history = state.get("run_history") if isinstance(state.get("run_history"), list) else []
        state["run_history"] = _normalize_crm_auto_splitter_history([entry]) + history[:19]
        save_crm_state(state)

    _audit_result("crm.auto_splitter", ok, message)
    return state


def _crm_auto_splitter_run_thread(order_target, tab_count, divisions, minimum_tabs=10, dry_run=True, parallel_workers=1):
    ok = False
    message = "Auto Splitter did not run."
    payload = {"success": False, "message": message}
    try:
        if dry_run:
            ok, message, payload = _execute_crm_auto_splitter_worker(
                order_target,
                tab_count,
                divisions,
                minimum_tabs=minimum_tabs,
                dry_run=True,
                parallel_workers=1,
            )
        else:
            dry_payload = _crm_auto_splitter_recent_dry_run_payload(order_target, tab_count, divisions, minimum_tabs)
            if dry_payload:
                dry_ok = True
                dry_message = "Reused recent matching Auto Splitter dry run preflight."
                with crm_auto_splitter_runtime_lock:
                    crm_auto_splitter_runtime["lastMessage"] = dry_message
            else:
                with crm_auto_splitter_runtime_lock:
                    crm_auto_splitter_runtime["lastMessage"] = "Running Auto Splitter dry run preflight..."
                dry_ok, dry_message, dry_payload = _execute_crm_auto_splitter_worker(
                    order_target,
                    tab_count,
                    divisions,
                    minimum_tabs=minimum_tabs,
                    dry_run=True,
                    parallel_workers=1,
                    show_terminal=False,
                )
            if not dry_ok:
                ok = False
                message = f"Auto Splitter dry run failed: {dry_message}"
                payload = dry_payload if isinstance(dry_payload, dict) else {}
                payload.update({
                    "success": False,
                    "message": message,
                    "dry_run": False,
                    "preflight_dry_run": dry_payload,
                })
            else:
                if isinstance(dry_payload, dict):
                    tab_count = dry_payload.get("expected_tab_count") or dry_payload.get("detected_tab_count") or tab_count
                    divisions = dry_payload.get("divisions") or divisions
                    with crm_auto_splitter_runtime_lock:
                        crm_auto_splitter_runtime["tabCount"] = tab_count
                        crm_auto_splitter_runtime["divisions"] = divisions
                if tab_count in (None, "") or divisions in (None, ""):
                    ok = False
                    message = "Auto Splitter dry run passed but did not return computed tab and division counts."
                    payload = {
                        "success": False,
                        "message": message,
                        "dry_run": False,
                        "preflight_dry_run": dry_payload,
                    }
                    return
                with crm_auto_splitter_runtime_lock:
                    crm_auto_splitter_runtime["lastMessage"] = (
                        "Recent dry run reused. Starting live Auto Splitter run..."
                        if isinstance(dry_payload, dict) and dry_payload.get("preflight_reused")
                        else "Dry run passed. Starting live Auto Splitter run..."
                    )
                ok, message, payload = _execute_crm_auto_splitter_worker(
                    order_target,
                    tab_count,
                    divisions,
                    minimum_tabs=minimum_tabs,
                    dry_run=False,
                    parallel_workers=parallel_workers,
                )
                if isinstance(payload, dict):
                    payload["preflight_dry_run"] = dry_payload
                    if isinstance(dry_payload, dict) and dry_payload.get("preflight_reused"):
                        payload["preflight_reused"] = True
    except Exception as e:
        logger.exception("CRM Auto Splitter run failed unexpectedly")
        ok = False
        message = str(e)
        payload = {"success": False, "message": message, "error_type": type(e).__name__}
    finally:
        _persist_crm_auto_splitter_run_result(ok, message, payload, dry_run=dry_run)
        _finish_crm_auto_splitter_runtime(ok, message, payload, release_lock=True)


def start_crm_auto_splitter_run(order_target=None, tab_count=None, divisions=None, minimum_tabs=10, dry_run=True, parallel_workers=None):
    try:
        if minimum_tabs is None or str(minimum_tabs).strip() == "":
            minimum_tabs = 10
        tab_count_supplied = tab_count not in (None, "")
        divisions_supplied = divisions not in (None, "")
        normalized_tab_count = (
            _normalize_crm_auto_split_count(tab_count, field_label="Tab count", minimum=1, maximum=1000)
            if tab_count_supplied
            else None
        )
        normalized_divisions = (
            _normalize_crm_auto_split_count(divisions, field_label="Divisions", minimum=2, maximum=100)
            if divisions_supplied
            else None
        )
        normalized_minimum_tabs = _normalize_crm_auto_split_count(minimum_tabs, field_label="Minimum tabs", minimum=1, maximum=1000)
        parallel_workers_supplied = _crm_address_value_supplied(parallel_workers)
        saved_parallel_workers = _saved_crm_automation_parallel_workers(default=1)
        normalized_parallel_workers = _normalize_crm_positive_int(
            parallel_workers,
            default=saved_parallel_workers,
            minimum=1,
            maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
        )
        if normalized_divisions is not None:
            normalized_parallel_workers = min(normalized_parallel_workers, normalized_divisions)
        if dry_run:
            normalized_parallel_workers = 1
    except ValueError as e:
        return False, str(e)
    order_id, order_url = _normalize_crm_auto_split_target(order_target)
    if not order_id and not order_url:
        return False, "Enter a valid order number or CRM order link."
    if normalized_tab_count is not None and normalized_tab_count <= normalized_minimum_tabs:
        return False, f"Auto Splitter only splits orders with more than {normalized_minimum_tabs} tabs."
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress."

    if parallel_workers_supplied and not dry_run:
        update_crm_address_preferences(parallel_workers=parallel_workers)

    _start_crm_auto_splitter_runtime(
        order_target,
        normalized_tab_count,
        normalized_divisions,
        normalized_minimum_tabs,
        dry_run=dry_run,
        parallel_workers=normalized_parallel_workers,
    )
    threading.Thread(
        target=_crm_auto_splitter_run_thread,
        args=(order_target, normalized_tab_count, normalized_divisions, normalized_minimum_tabs, bool(dry_run), normalized_parallel_workers),
        daemon=True,
    ).start()
    if dry_run:
        return True, f"Auto Splitter dry run started for order {order_id or order_url}."
    return True, f"Auto Splitter started for order {order_id or order_url}. Dry run preflight will run before live split."


def get_crm_auto_splitter_status_payload():
    runtime = _crm_auto_splitter_runtime_snapshot()
    ensure_crm_state_file()
    with crm_state_lock:
        state = load_crm_state()
    return {
        "success": True,
        "running": bool(runtime.get("running")),
        "runtime": runtime,
        "state": state,
    }


def _default_crm_mass_emailer_state():
    return {
        "last_run_timestamp": None,
        "last_run_success": None,
        "last_run_message": None,
        "last_run_duration_seconds": None,
        "last_action": "process_queue",
        "last_order_count": 0,
        "last_failure_count": 0,
        "last_skipped_count": 0,
        "last_parallel_workers": 1,
        "last_order_ids": [],
        "last_payload": None,
        "total_runs": 0,
        "total_orders_processed": 0,
        "run_history": [],
    }


CRM_SHEET_SCANNER_RETRYABLE_PROCESSES = frozenset(
    {
        "copyright_cancel",
        "content_violation_cancel",
        "existing_designs_cancel",
        "outside_limit_cancel",
        "unresponsive_cancel",
        "complicated_emb_to_hdd",
        "oversize_emb_to_hdd",
        "copyright_removal",
        "copyright_reachout",
    }
)


def ensure_crm_mass_emailer_state_file():
    if os.path.exists(CRM_MASS_EMAILER_STATE_FILE):
        return
    _write_json_file_atomic(CRM_MASS_EMAILER_STATE_FILE, _default_crm_mass_emailer_state())


def _normalize_crm_mass_emailer_action(value):
    key = str(value or "").strip().lower()
    if key in {"scan", "scan_sheet"}:
        return "scan_sheet"
    if key in {"process_order", "order"}:
        return "process_order"
    return "process_queue"


def _crm_mass_emailer_sheet_function_label(row):
    if not isinstance(row, dict):
        return ""
    for key in ("function_label", "sheet_function", "issue_type"):
        value = str(row.get(key) or "").strip()
        if value:
            return value
    process_key = str(row.get("process") or row.get("outcome") or "").strip()
    if not process_key:
        return ""
    labels = {
        "copyright_cancel": getattr(config_module, "COPYRIGHT_CANCEL_ISSUE_TYPE", "Copyright - Cancel"),
        "content_violation_cancel": getattr(config_module, "CONTENT_VIOLATION_CANCEL_ISSUE_TYPE", "Content Violation - Cancel"),
        "existing_designs_cancel": getattr(config_module, "EXISTING_DESIGNS_CANCEL_ISSUE_TYPE", "CANCEL - Existing Designs"),
        "outside_limit_cancel": getattr(config_module, "OUTSIDE_LIMIT_CANCEL_ISSUE_TYPE", "CANCEL - Outside Limit"),
        "unresponsive_cancel": getattr(config_module, "UNRESPONSIVE_CANCEL_ISSUE_TYPE", "CANCEL - Unresponsive"),
        "complicated_emb_to_hdd": getattr(config_module, "COMPLICATED_EMB_ISSUE_TYPE", "Complicated EMB to HDD"),
        "oversize_emb_to_hdd": getattr(config_module, "OVERSIZE_EMB_TO_HDD_ISSUE_TYPE", "Oversize EMB to HDD"),
        "copyright_reachout": getattr(config_module, "COPYRIGHT_REACHOUT_ISSUE_TYPE", "Copyright - Reachout"),
        "copyright_removal": getattr(config_module, "COPYRIGHT_REMOVAL_ISSUE_TYPE", "Copyright Removal"),
        "auto_splitter": getattr(config_module, "AUTO_SPLITTER_ISSUE_TYPE", "Auto Splitter"),
        "manual_stock_order": getattr(config_module, "MANUAL_STOCK_ORDER_ISSUE_TYPE", "Manual Stock Order"),
    }
    label = labels.get(process_key)
    if label:
        return str(label)
    return process_key.replace("_", " ").strip().title()


def _crm_mass_emailer_order_ids_from_payload(payload):
    if not isinstance(payload, dict):
        return []
    rows = []
    for key in ("processed", "failures", "eligible_rows", "order_details"):
        value = payload.get(key)
        if isinstance(value, list):
            rows.extend(value)
    rows.extend(payload.get("order_ids") if isinstance(payload.get("order_ids"), list) else [])
    if payload.get("order_id"):
        rows.append(payload.get("order_id"))
    cleaned = []
    seen = set()
    for item in rows:
        raw = item.get("order_id") if isinstance(item, dict) else item
        text = "".join(ch for ch in str(raw or "") if ch.isdigit())
        if len(text) != 7 or text in seen:
            continue
        seen.add(text)
        cleaned.append(text)
    return cleaned


def _crm_mass_emailer_order_details_from_payload(payload):
    if not isinstance(payload, dict):
        return []

    def _row_message(row):
        for key in ("message", "error", "outcome"):
            value = row.get(key)
            if value:
                return str(value)
        for key in ("auto_splitter", "shipping_bypasser", "preflight_dry_run"):
            value = row.get(key)
            if isinstance(value, dict) and value.get("message"):
                return str(value.get("message"))
        return ""

    details = []
    seen = set()

    def _append(row, success, status, default_message=""):
        if not isinstance(row, dict):
            return
        order_id = _extract_crm_order_ids({"order_ids": [row.get("order_id")]})
        if not order_id:
            return
        order_id = order_id[0]
        message = _row_message(row) or default_message
        message = _append_salesforce_refresh_warnings(message, _salesforce_email_refresh_warnings(row))
        process_key = str(row.get("process") or "").strip()
        legacy_outcome = str(row.get("outcome") or "").strip()
        if not process_key and legacy_outcome in CRM_SHEET_SCANNER_RETRYABLE_PROCESSES:
            process_key = legacy_outcome
        process_identity = str(row.get("process") or row.get("outcome") or row.get("issue_type") or "").strip()
        row_identity = str(row.get("row_number") or "").strip()
        detail_key = (order_id, row_identity or process_identity or order_id)
        if detail_key in seen:
            if not success:
                for detail in details:
                    if detail.get("_detail_key") == detail_key:
                        detail["success"] = False
                        detail["status"] = str(status)
                        detail["message"] = str(message or detail.get("message") or "")
                        break
            return
        seen.add(detail_key)
        details.append(
            {
                "_detail_key": detail_key,
                "order_id": order_id,
                "success": bool(success),
                "status": str(status),
                "outcome": str(row.get("outcome") or row.get("process") or row.get("issue_type") or ""),
                "function_label": _crm_mass_emailer_sheet_function_label(row),
                "message": str(message or ""),
                "duration_seconds": _normalize_duration_seconds(row.get("duration_seconds")),
                "row_number": max(0, int(_safe_float(row.get("row_number") or row.get("sheet_row_number"), 0))),
                "process": process_key,
                "reason": str(row.get("reason") or row.get("cancellation_reason") or "").strip(),
                "retryable": bool(
                    not success
                    and _normalize_crm_mass_emailer_action(payload.get("action")) == "process_queue"
                    and not bool(payload.get("dry_run"))
                    and process_key in CRM_SHEET_SCANNER_RETRYABLE_PROCESSES
                ),
            }
        )

    for row in (payload.get("processed") if isinstance(payload.get("processed"), list) else []):
        _append(row, True, "Success", "Completed successfully.")
    for row in (payload.get("failures") if isinstance(payload.get("failures"), list) else []):
        _append(row, False, "Needs attention")
    for row in (payload.get("eligible_rows") if isinstance(payload.get("eligible_rows"), list) else []):
        has_error = bool(str(row.get("error") or "").strip()) if isinstance(row, dict) else False
        _append(row, not has_error, "Needs attention" if has_error else "Ready")
    for row in (payload.get("order_details") if isinstance(payload.get("order_details"), list) else []):
        if not isinstance(row, dict):
            continue
        success = row.get("success")
        if success is None:
            success = str(row.get("status") or "").strip().lower() not in {"needs attention", "failed", "error"}
        _append(row, bool(success), row.get("status") or ("Success" if success else "Needs attention"))

    for detail in details:
        detail.pop("_detail_key", None)
    return details


def _crm_mass_emailer_counts(payload):
    payload = payload if isinstance(payload, dict) else {}
    processed = payload.get("processed") if isinstance(payload.get("processed"), list) else []
    failures = payload.get("failures") if isinstance(payload.get("failures"), list) else []
    eligible = payload.get("eligible_rows") if isinstance(payload.get("eligible_rows"), list) else []
    skipped = payload.get("skipped_rows") if isinstance(payload.get("skipped_rows"), list) else []
    action = _normalize_crm_mass_emailer_action(payload.get("action"))
    if action == "scan_sheet":
        order_count = len(eligible)
    elif action == "process_order":
        order_count = 1 if payload.get("success") else 0
    else:
        order_count = len(processed)
    return {
        "order_count": max(0, int(_safe_float(payload.get("order_count"), order_count))),
        "failure_count": len(failures),
        "skipped_count": len(skipped),
        "eligible_count": len(eligible) if eligible else len(processed) + len(failures),
        "order_ids": _crm_mass_emailer_order_ids_from_payload(payload),
    }


def _crm_mass_emailer_payload_snapshot(payload):
    payload = payload if isinstance(payload, dict) else {}
    clean = dict(payload)
    clean.pop("state", None)
    try:
        return json.loads(json.dumps(clean))
    except Exception:
        return {
            "success": bool(clean.get("success")),
            "message": str(clean.get("message") or ""),
            "action": _normalize_crm_mass_emailer_action(clean.get("action")),
        }


def _normalize_crm_mass_emailer_history(rows):
    cleaned = []
    source = rows if isinstance(rows, list) else []
    for item in source[:20]:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        row["action"] = _normalize_crm_mass_emailer_action(row.get("action"))
        row["duration_seconds"] = _normalize_duration_seconds(row.get("duration_seconds"))
        row["order_count"] = max(0, int(_safe_float(row.get("order_count"), 0)))
        row["failure_count"] = max(0, int(_safe_float(row.get("failure_count"), 0)))
        row["skipped_count"] = max(0, int(_safe_float(row.get("skipped_count"), 0)))
        row["order_details"] = _crm_mass_emailer_order_details_from_payload(row)
        row["order_ids"] = _crm_mass_emailer_order_ids_from_payload(row)
        row["success"] = bool(row.get("success"))
        row["message"] = str(row.get("message") or "")
        cleaned.append(row)
    return cleaned


def load_crm_mass_emailer_state():
    state = _default_crm_mass_emailer_state()
    if os.path.exists(CRM_MASS_EMAILER_STATE_FILE):
        try:
            with open(CRM_MASS_EMAILER_STATE_FILE, "r", encoding="utf-8-sig") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                state.update(loaded)
        except Exception as e:
            logger.warning("Could not read %s: %s", CRM_MASS_EMAILER_STATE_FILE, e)
    state["last_run_duration_seconds"] = _normalize_duration_seconds(state.get("last_run_duration_seconds"))
    state["last_action"] = _normalize_crm_mass_emailer_action(state.get("last_action"))
    state["last_order_count"] = max(0, int(_safe_float(state.get("last_order_count"), 0)))
    state["last_failure_count"] = max(0, int(_safe_float(state.get("last_failure_count"), 0)))
    state["last_skipped_count"] = max(0, int(_safe_float(state.get("last_skipped_count"), 0)))
    state["last_parallel_workers"] = _normalize_crm_positive_int(
        state.get("last_parallel_workers"),
        default=1,
        minimum=1,
        maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
    )
    state["last_order_ids"] = _extract_crm_order_ids({"order_ids": state.get("last_order_ids")})
    state["total_runs"] = max(0, int(_safe_float(state.get("total_runs"), 0)))
    state["total_orders_processed"] = max(0, int(_safe_float(state.get("total_orders_processed"), 0)))
    state["run_history"] = _normalize_crm_mass_emailer_history(state.get("run_history"))
    # Older saved history omitted retry context, while last_payload retained the
    # original failed sheet rows. Enrich the latest matching run so an existing
    # failure gains the Retry button immediately after this update.
    last_payload = state.get("last_payload")
    if isinstance(last_payload, dict) and state["run_history"]:
        latest = state["run_history"][0]
        if str(latest.get("timestamp") or "") == str(state.get("last_run_timestamp") or ""):
            recovered_details = _crm_mass_emailer_order_details_from_payload(last_payload)
            if recovered_details:
                latest["order_details"] = recovered_details
    return state


def save_crm_mass_emailer_state(state):
    _write_json_file_atomic(CRM_MASS_EMAILER_STATE_FILE, state)


def _crm_mass_emailer_runtime_snapshot():
    with crm_mass_emailer_runtime_lock:
        return dict(crm_mass_emailer_runtime)


def _start_crm_mass_emailer_runtime(action="process_queue", dry_run=True, limit=None, retry_errors=True, parallel_workers=1):
    normalized_action = _normalize_crm_mass_emailer_action(action)
    with crm_mass_emailer_runtime_lock:
        crm_mass_emailer_runtime["running"] = True
        crm_mass_emailer_runtime["startedAt"] = datetime.now().isoformat()
        crm_mass_emailer_runtime["completedAt"] = None
        crm_mass_emailer_runtime["lastAction"] = normalized_action
        crm_mass_emailer_runtime["orderCount"] = 0
        crm_mass_emailer_runtime["failureCount"] = 0
        crm_mass_emailer_runtime["skippedCount"] = 0
        crm_mass_emailer_runtime["currentOrderIndex"] = 0
        crm_mass_emailer_runtime["totalOrderCount"] = 0
        crm_mass_emailer_runtime["parallelWorkers"] = _normalize_crm_positive_int(
            parallel_workers,
            default=1,
            minimum=1,
            maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
        )
        crm_mass_emailer_runtime["currentStage"] = "queued"
        if normalized_action == "scan_sheet":
            message = "Sheets Scanner sheet scan queued."
        else:
            mode = "dry run" if dry_run else "live run"
            suffix = f" | Limit {int(limit)}" if int(_safe_float(limit, 0)) > 0 else ""
            message = f"Sheets Scanner {mode} queued{suffix} | Includes previous errors."
        crm_mass_emailer_runtime["lastMessage"] = message
        crm_mass_emailer_runtime["lastSuccess"] = None
        crm_mass_emailer_runtime["dryRun"] = bool(dry_run)
        crm_mass_emailer_runtime["payload"] = None


def _finish_crm_mass_emailer_runtime(ok, message, payload, release_lock=True):
    payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
    counts = _crm_mass_emailer_counts(payload)
    runtime_payload = _crm_mass_emailer_payload_snapshot(payload)
    with crm_mass_emailer_runtime_lock:
        crm_mass_emailer_runtime["running"] = False
        crm_mass_emailer_runtime["completedAt"] = datetime.now().isoformat()
        crm_mass_emailer_runtime["lastMessage"] = _automation_runtime_display_message("crm.mass_emailer", ok, message, payload)
        crm_mass_emailer_runtime["lastSuccess"] = bool(ok)
        crm_mass_emailer_runtime["lastAction"] = _normalize_crm_mass_emailer_action(payload.get("action") or crm_mass_emailer_runtime.get("lastAction"))
        crm_mass_emailer_runtime["orderCount"] = counts["order_count"]
        crm_mass_emailer_runtime["failureCount"] = counts["failure_count"]
        crm_mass_emailer_runtime["skippedCount"] = counts["skipped_count"]
        crm_mass_emailer_runtime["currentOrderIndex"] = counts["order_count"]
        crm_mass_emailer_runtime["totalOrderCount"] = counts["eligible_count"]
        crm_mass_emailer_runtime["parallelWorkers"] = _normalize_crm_positive_int(
            payload.get("parallel_workers"),
            default=crm_mass_emailer_runtime.get("parallelWorkers") or 1,
            minimum=1,
            maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
        )
        crm_mass_emailer_runtime["currentStage"] = None
        crm_mass_emailer_runtime["payload"] = runtime_payload
    if release_lock and crm_lock.locked():
        crm_lock.release()


def _execute_crm_mass_emailer_worker(
    action="process_queue",
    dry_run=True,
    limit=None,
    retry_errors=True,
    show_terminal=None,
    order_id=None,
    process=None,
    reason="",
    delete_sheet_row=False,
    sheet_row_number=None,
    parallel_workers=1,
    designs=None,
    print_method=None,
):
    normalized_action = _normalize_crm_mass_emailer_action(action)
    args = ["--action", normalized_action]
    if normalized_action == "process_order":
        normalized_order_id = _normalize_crm_single_order_id(order_id)
        if not normalized_order_id:
            return False, "A valid 7-digit CRM order number is required.", {
                "success": False,
                "message": "A valid 7-digit CRM order number is required.",
                "action": normalized_action,
            }
        args.extend(["--order-id", normalized_order_id])
        if designs is not None:
            selection_flag = "--copyright-designs-json" if process == "copyright_cancel" else "--emb-designs-json"
            args.extend([selection_flag, json.dumps(designs)])
        if print_method is not None:
            args.extend(["--emb-print-method", print_method])
        if process:
            args.extend(["--process", str(process).strip()])
        if str(reason or "").strip():
            args.extend(["--reason", str(reason).strip()])
        if delete_sheet_row:
            args.append("--delete-sheet-row")
        if int(_safe_float(sheet_row_number, 0)) > 0:
            args.extend(["--sheet-row-number", str(int(_safe_float(sheet_row_number, 0)))])
    if int(_safe_float(limit, 0)) > 0:
        args.extend(["--limit", str(int(_safe_float(limit, 0)))])
    if retry_errors or normalized_action in {"scan_sheet", "process_queue"}:
        args.append("--retry-errors")
    normalized_parallel_workers = _normalize_crm_positive_int(
        parallel_workers,
        default=1,
        minimum=1,
        maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
    )
    if normalized_action == "process_queue":
        args.extend(["--parallel-workers", str(normalized_parallel_workers)])
    if normalized_action != "scan_sheet":
        if dry_run:
            args.append("--dry-run")
        else:
            args.append("--real")
    ok, message, payload = _run_script(
        CRM_MASS_EMAILER_SCRIPT,
        args,
        "CRMMassEmailer",
        timeout=CRM_MASS_EMAILER_TIMEOUT_SECONDS,
        show_terminal=bool(show_terminal),
        require_result=True,
    )
    if not isinstance(payload, dict):
        payload = {"success": bool(ok), "message": str(message)}
    payload.setdefault("action", normalized_action)
    payload.setdefault("dry_run", bool(dry_run))
    payload.setdefault("parallel_workers", normalized_parallel_workers if normalized_action == "process_queue" else 1)
    return _report_salesforce_email_result(ok, message, payload)


def _persist_crm_mass_emailer_run_result(ok, message, payload, dry_run=True):
    ensure_crm_mass_emailer_state_file()
    payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
    counts = _crm_mass_emailer_counts(payload)
    timestamp = datetime.now().isoformat()
    duration_seconds = payload.get("duration_seconds")
    if duration_seconds is None:
        duration_seconds = _runtime_duration_seconds(_crm_mass_emailer_runtime_snapshot())
    duration_seconds = _normalize_duration_seconds(duration_seconds)
    action = _normalize_crm_mass_emailer_action(payload.get("action"))
    entry = {
        "timestamp": timestamp,
        "success": bool(ok),
        "action": action,
        "dry_run": bool(dry_run),
        "order_count": counts["order_count"],
        "failure_count": counts["failure_count"],
        "skipped_count": counts["skipped_count"],
        "parallel_workers": _normalize_crm_positive_int(
            payload.get("parallel_workers"),
            default=1,
            minimum=1,
            maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
        ),
        "order_ids": counts["order_ids"],
        "order_details": _crm_mass_emailer_order_details_from_payload(payload),
        "duration_seconds": duration_seconds,
        "message": str(message),
    }
    with crm_mass_emailer_state_lock:
        state = load_crm_mass_emailer_state()
        state["last_run_timestamp"] = timestamp
        state["last_run_success"] = bool(ok)
        state["last_run_message"] = str(message)
        state["last_run_duration_seconds"] = duration_seconds
        state["last_action"] = action
        state["last_order_count"] = counts["order_count"]
        state["last_failure_count"] = counts["failure_count"]
        state["last_skipped_count"] = counts["skipped_count"]
        state["last_parallel_workers"] = entry["parallel_workers"]
        state["last_order_ids"] = counts["order_ids"]
        state["last_payload"] = _crm_mass_emailer_payload_snapshot(payload)
        state["total_runs"] = max(0, int(_safe_float(state.get("total_runs"), 0))) + 1
        if action != "scan_sheet" and not dry_run:
            state["total_orders_processed"] = max(0, int(_safe_float(state.get("total_orders_processed"), 0))) + counts["order_count"]
            try:
                _record_crm_processing_report_result(
                    timestamp,
                    {
                        "key": "mass_emailer",
                        "success": bool(ok),
                        "order_count": counts["order_count"] + counts["failure_count"],
                        "successful_order_count": counts["order_count"],
                        "error_count": counts["failure_count"],
                        "duration_seconds": duration_seconds,
                        "message": str(message),
                    },
                )
            except Exception as e:
                logger.warning("Could not update Processing Quick Report with Sheets Scanner result: %s", e)
        history = state.get("run_history") if isinstance(state.get("run_history"), list) else []
        state["run_history"] = _normalize_crm_mass_emailer_history([entry] + history[:19])
        save_crm_mass_emailer_state(state)
    _audit_result("crm.mass_emailer", ok, message)
    return state


def _crm_mass_emailer_run_thread(action="process_queue", dry_run=True, limit=None, retry_errors=True, parallel_workers=1):
    ok = False
    message = "Sheets Scanner did not run."
    payload = {"success": False, "message": message}
    try:
        ok, message, payload = _execute_crm_mass_emailer_worker(
            action=action,
            dry_run=dry_run,
            limit=limit,
            retry_errors=retry_errors,
            parallel_workers=parallel_workers,
            show_terminal=False,
        )
    except Exception as e:
        logger.exception("Sheets Scanner run failed unexpectedly")
        ok = False
        message = str(e)
        payload = {"success": False, "message": message, "error_type": type(e).__name__, "action": action}
    finally:
        state = _persist_crm_mass_emailer_run_result(ok, message, payload, dry_run=dry_run)
        payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
        payload["state"] = state
        _finish_crm_mass_emailer_runtime(ok, message, payload, release_lock=True)


def start_crm_mass_emailer_run(action="process_queue", dry_run=True, limit=None, retry_errors=True, parallel_workers=None):
    normalized_action = _normalize_crm_mass_emailer_action(action)
    normalized_parallel_workers = (
        1
        if normalized_action == "scan_sheet"
        else _normalize_crm_positive_int(
            parallel_workers,
            default=_saved_crm_automation_parallel_workers(default=1),
            minimum=1,
            maximum=CRM_SHARED_MAX_PARALLEL_WORKERS,
        )
    )
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress."
    _start_crm_mass_emailer_runtime(
        normalized_action,
        dry_run=dry_run,
        limit=limit,
        retry_errors=retry_errors,
        parallel_workers=normalized_parallel_workers,
    )
    threading.Thread(
        target=_crm_mass_emailer_run_thread,
        args=(normalized_action, bool(dry_run), limit, bool(retry_errors), normalized_parallel_workers),
        daemon=True,
    ).start()
    if normalized_action == "scan_sheet":
        return True, "Sheets Scanner sheet scan started."
    mode = "dry run" if dry_run else "live run"
    return True, f"Sheets Scanner {mode} started with {normalized_parallel_workers} worker(s)."


CRM_EXTENSION_SHEET_SCANNER_ORDER_AUTOMATIONS = {
    "copyright_cancel": {"label": "Copyright - Cancel", "requires_reason": True},
    "content_violation_cancel": {"label": "Content Violation - Cancel", "requires_reason": True},
    "existing_designs_cancel": {"label": "CANCEL - Existing Designs", "requires_reason": False},
    "outside_limit_cancel": {"label": "CANCEL - Outside Limit", "requires_reason": False},
    "unresponsive_cancel": {"label": "CANCEL - Unresponsive", "requires_reason": False},
    "complicated_emb_to_hdd": {"label": "Complicated EMB", "requires_reason": False},
    "complicated_emb_feedback": {"label": "Complicated EMB (Feedback)", "requires_reason": False},
    "oversize_emb_to_hdd": {"label": "Oversize EMB to HDD", "requires_reason": False},
    "copyright_removal": {"label": "Copyright Removal", "requires_reason": True},
    "copyright_reachout": {"label": "Copyright - Reachout", "requires_reason": True},
}


def run_crm_sheet_scanner_order_queued(order_id, process, reason="", delete_sheet_row=False, sheet_row_number=None,
                                       designs=None, print_method=None):
    """Run one confirmed Sheets Scanner process for one CRM order.

    This is separate from the report-wide scanner queue: extension controls
    may only operate on the currently open order.
    """
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    process_key = str(process or "").strip().lower()
    automation = CRM_EXTENSION_SHEET_SCANNER_ORDER_AUTOMATIONS.get(process_key)
    if not normalized_order_id:
        return False, "Open a CRM order with a valid 7-digit order number first."
    if not automation:
        return False, "Choose a supported Sheets Scanner automation."
    clean_reason = str(reason or "").strip()
    if automation["requires_reason"] and not clean_reason:
        return False, f"{automation['label']} requires a reason before it can be queued."
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress."
    try:
        ok, message, payload = _execute_crm_mass_emailer_worker(
            action="process_order",
            dry_run=False,
            show_terminal=False,
            order_id=normalized_order_id,
            process=process_key,
            reason=clean_reason,
            delete_sheet_row=bool(delete_sheet_row),
            sheet_row_number=sheet_row_number,
            **({"designs": designs} if designs is not None else {}),
            **({"print_method": print_method} if print_method is not None else {}),
        )
        _persist_crm_mass_emailer_run_result(ok, message, payload, dry_run=False)
        return ok, message
    finally:
        crm_lock.release()


def queue_crm_sheet_scanner_retry_order(order_id, process, reason="", sheet_row_number=None):
    """Queue a resume-safe retry for one failed live Sheets Scanner row."""
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    process_key = str(process or "").strip().lower()
    automation = CRM_EXTENSION_SHEET_SCANNER_ORDER_AUTOMATIONS.get(process_key)
    clean_reason = str(reason or "").strip()
    if not normalized_order_id:
        return False, "A valid 7-digit CRM order number is required for retry.", None
    if not automation:
        return False, "This failed Sheets Scanner automation cannot be retried safely.", None
    if automation["requires_reason"] and not clean_reason:
        return False, f"{automation['label']} requires its original reason before retry.", None
    row_number = max(0, int(_safe_float(sheet_row_number, 0)))
    task_arguments = {
        "order_id": normalized_order_id,
        "process": process_key,
        "reason": clean_reason,
        "delete_sheet_row": True,
        "sheet_row_number": row_number or None,
    }
    return enqueue_automation(
        f"Retry {automation['label']} Order {normalized_order_id}",
        "Processing",
        lambda: run_crm_sheet_scanner_order_queued(**task_arguments),
        details="Resume failed Sheets Scanner order; completed CRM actions are detected and skipped.",
        status_fn=get_crm_mass_emailer_status_payload,
        task_type="crm.sheet_scanner_order",
        task_arguments=task_arguments,
    )


def get_crm_mass_emailer_status_payload():
    ensure_crm_mass_emailer_state_file()
    runtime = _merge_live_automation_status(
        _crm_mass_emailer_runtime_snapshot(),
        "crm.copyright_cancel",
    )
    with crm_mass_emailer_state_lock:
        state = load_crm_mass_emailer_state()
    return {
        "success": True,
        "running": bool(runtime.get("running")),
        "runtime": runtime,
        "state": state,
        "salesforce_verification_requests": list_pending_salesforce_verification_requests(),
    }


def clear_crm_mass_emailer_history():
    ensure_crm_mass_emailer_state_file()
    with crm_mass_emailer_state_lock:
        state = load_crm_mass_emailer_state()
        state["run_history"] = []
        state["total_runs"] = 0
        state["total_orders_processed"] = 0
        save_crm_mass_emailer_state(state)
    return True, "Sheets Scanner history cleared."


def update_crm_processing_preferences(stock_unlocker_enabled=None, mass_emailer_enabled=None, address_validator_enabled=None, product_separator_enabled=None, auto_splitter_enabled=None, order_goods_enabled=None, shipping_bypasser_enabled=None, push_back_enabled=None, processing_filter=None, custom_list_url=None, custom_input_type=None, custom_order_ids=None, rush_contracted_steps=None):
    ensure_crm_processing_state_file()
    unlock_supplied = _crm_processing_value_supplied(stock_unlocker_enabled)
    address_supplied = _crm_processing_value_supplied(address_validator_enabled)
    separator_supplied = _crm_processing_value_supplied(product_separator_enabled)
    auto_splitter_supplied = _crm_processing_value_supplied(auto_splitter_enabled)
    order_goods_supplied = _crm_processing_value_supplied(order_goods_enabled)
    shipping_bypasser_supplied = _crm_processing_value_supplied(shipping_bypasser_enabled)
    push_back_supplied = _crm_processing_value_supplied(push_back_enabled)
    filter_supplied = _crm_processing_value_supplied(processing_filter)

    with crm_processing_state_lock:
        state = load_crm_processing_state()
        target_filter = _normalize_crm_shipping_filter(processing_filter) if filter_supplied else state.get("processing_filter")
        if target_filter == "custom":
            try:
                state.update(normalize_custom_crm_target({
                    "custom_input_type": custom_input_type, "custom_list_url": custom_list_url, "custom_order_ids": custom_order_ids,
                }, state))
            except ValueError as exc:
                return False, str(exc), state
        mode_preferences = state.get("mode_preferences") if isinstance(state.get("mode_preferences"), dict) else {}
        target_preferences = dict(
            mode_preferences.get(target_filter)
            or _default_crm_processing_mode_preferences(target_filter)
        )
        if unlock_supplied:
            target_preferences["stock_unlocker_enabled"] = _normalize_crm_processing_enabled(
                stock_unlocker_enabled,
                default=target_preferences.get("stock_unlocker_enabled"),
            )
        if address_supplied:
            target_preferences["address_validator_enabled"] = _normalize_crm_processing_enabled(
                address_validator_enabled,
                default=target_preferences.get("address_validator_enabled"),
            )
        if separator_supplied:
            target_preferences["product_separator_enabled"] = _normalize_crm_processing_enabled(
                product_separator_enabled,
                default=target_preferences.get("product_separator_enabled"),
            )
        if auto_splitter_supplied:
            target_preferences["auto_splitter_enabled"] = _normalize_crm_processing_enabled(
                auto_splitter_enabled,
                default=target_preferences.get("auto_splitter_enabled"),
            )
        if order_goods_supplied:
            target_preferences["order_goods_enabled"] = _normalize_crm_processing_enabled(
                order_goods_enabled,
                default=target_preferences.get("order_goods_enabled"),
            )
        if shipping_bypasser_supplied:
            target_preferences["shipping_bypasser_enabled"] = _normalize_crm_processing_enabled(
                shipping_bypasser_enabled,
                default=target_preferences.get("shipping_bypasser_enabled"),
            )
        if push_back_supplied:
            target_preferences["push_back_enabled"] = _normalize_crm_processing_enabled(
                push_back_enabled,
                default=target_preferences.get("push_back_enabled"),
            )
        if rush_contracted_steps is not None:
            target_preferences["rush_contracted_steps"] = rush_contracted_steps
        mode_preferences[target_filter] = _sanitize_crm_processing_mode_preferences(target_filter, target_preferences)
        state["mode_preferences"] = _normalize_crm_processing_mode_preferences(mode_preferences)
        _apply_crm_processing_mode_preferences_to_state(state, target_filter)
        save_crm_processing_state(state)

    with crm_processing_runtime_lock:
        crm_processing_runtime["stateSnapshot"] = state

    selected_labels = [_crm_processing_step_label(step) for step in _crm_processing_selected_steps_from_state(state)]
    selection_text = ", ".join(selected_labels) if selected_labels else "none selected"
    return True, f"Automate Processing saved for {_crm_shipping_filter_label(state.get('processing_filter'))}: {selection_text}.", state


def _normalize_crm_processing_retry_plan(value):
    source = value if isinstance(value, dict) else {}
    plan = {}
    allowed_steps = {
        "address_validator_batch",
        "product_separator",
        "auto_splitter",
        "stock_unlocker",
        "order_goods",
        "shipping_bypasser",
        "push_back",
    }
    for step_key, raw_order_ids in source.items():
        key = str(step_key or "").strip()
        if key not in allowed_steps:
            continue
        order_ids = _extract_crm_order_ids({"order_ids": raw_order_ids if isinstance(raw_order_ids, list) else []})
        if order_ids:
            plan[key] = order_ids[:100]
    return plan


def _crm_processing_retry_plan(report):
    report = report if isinstance(report, dict) else {}
    plan = {}
    for result in _normalize_crm_processing_step_results(report.get("step_results")):
        order_ids = []
        for error in result.get("errors") if isinstance(result.get("errors"), list) else []:
            order_id = _normalize_crm_single_order_id(error.get("order_id") if isinstance(error, dict) else None)
            if order_id and order_id not in order_ids:
                order_ids.append(order_id)
        if order_ids:
            plan[result["key"]] = order_ids
    return plan


def _crm_processing_targeted_list_url(list_url, order_id):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    if not normalized_order_id or not list_url:
        return list_url
    parts = urlsplit(str(list_url))
    replacements = {
        "id[low]": normalized_order_id,
        "id[high]": normalized_order_id,
        "_orderIds": normalized_order_id,
    }
    query_items = []
    replaced = set()
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key in replacements:
            query_items.append((key, replacements[key]))
            replaced.add(key)
        else:
            query_items.append((key, value))
    for key, value in replacements.items():
        if key not in replaced:
            query_items.append((key, value))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query_items), parts.fragment))


def _run_crm_processing_order_list_step(step_key, processing_filter, order_ids, processing_state=None, *, retry=False, blocked_orders=None):
    normalized_order_ids = _extract_crm_order_ids({"order_ids": order_ids})
    order_results = []
    split_orders = []
    screenprinting_orders = []
    stock_issues = []
    skipped_orders = []
    started_at = time.monotonic()
    for order_id in normalized_order_ids:
        try:
            if blocked_orders and order_id in blocked_orders:
                result = {"success": False, "message": f"Skipped: {blocked_orders[order_id]} needs review before this order can continue."}
            elif blocked_orders is not None and _automation_stop_is_blocking():
                result = {"success": False, "message": _force_stop_message("Automate Processing")}
            else:
                result = _run_crm_processing_step(
                    step_key,
                    processing_filter,
                    processing_state=processing_state,
                    target_order_id=order_id,
                )
        except Exception as exc:
            logger.exception("Automate Processing failed for %s order %s", step_key, order_id)
            result = {
                "success": False,
                "message": str(exc),
                "errors": [{"order_id": order_id, "status": "Needs attention", "message": str(exc)}],
            }
        errors = result.get("errors") if isinstance(result.get("errors"), list) else []
        if not result.get("success") and not errors:
            errors = [{"order_id": order_id, "status": "Needs attention", "message": result.get("message") or "Order processing failed."}]
        normalized_errors = _normalize_crm_processing_error_details(errors)
        for error in normalized_errors:
            if not error.get("order_id"):
                error["order_id"] = order_id
        order_results.append(
            {
                "order_id": order_id,
                "success": bool(result.get("success")) and not normalized_errors,
                "message": str(result.get("message") or ""),
                "errors": normalized_errors,
            }
        )
        split_orders.extend(result.get("split_orders") if isinstance(result.get("split_orders"), list) else [])
        screenprinting_orders.extend(result.get("screenprinting_orders") if isinstance(result.get("screenprinting_orders"), list) else [])
        stock_issues.extend(result.get("stock_issues") or [])
        skipped_orders.extend(result.get("skipped_orders") or [])
        if _automation_stop_is_blocking():
            break
    errors = [error for row in order_results for error in row.get("errors", [])]
    successful_count = sum(1 for row in order_results if row.get("success"))
    success = len(order_results) == len(normalized_order_ids) and not errors
    scope = "failed order(s)" if retry else "custom order(s)"
    prefix = "Retry completed" if retry else "Completed"
    message = f"{prefix} {successful_count}/{len(normalized_order_ids)} {scope} for {_crm_processing_step_label(step_key)}."
    return {
        "key": step_key,
        "label": _crm_processing_step_label(step_key),
        "success": success,
        "order_count": len(normalized_order_ids),
        "successful_order_count": successful_count,
        "error_count": len(errors),
        "duration_seconds": _normalize_duration_seconds(time.monotonic() - started_at),
        "message": message,
        "errors": errors,
        **({"stock_issues": stock_issues} if stock_issues else {}),
        **({"skipped_orders": skipped_orders} if skipped_orders else {}),
        "split_orders": split_orders,
        "screenprinting_orders": screenprinting_orders,
        "retry_order_ids" if retry else "order_ids": normalized_order_ids,
        "order_results": order_results,
    }


def _run_crm_processing_retry_step(step_key, processing_filter, order_ids, processing_state=None):
    return _run_crm_processing_order_list_step(step_key, processing_filter, order_ids, processing_state, retry=True)


def _run_crm_processing_auto_splitter_order(order_id):
    step_key = "auto_splitter"
    parallel_workers = _saved_crm_automation_parallel_workers(default=1)
    _start_crm_auto_splitter_runtime(order_id, None, None, minimum_tabs=10, dry_run=False, parallel_workers=parallel_workers)
    preflight_ok, preflight_message, preflight_payload = _execute_crm_auto_splitter_worker(
        order_id,
        None,
        None,
        minimum_tabs=10,
        dry_run=True,
        parallel_workers=1,
        show_terminal=False,
    )
    preflight_payload = preflight_payload if isinstance(preflight_payload, dict) else {}
    if not preflight_ok:
        ok = False
        message = str(preflight_message)
        outcome = "preflight_failed"
        payload = preflight_payload
    elif _crm_extension_order_split_not_needed(preflight_message, preflight_payload):
        ok = True
        message = "Skipped: the order has 10 or fewer tabs or was already split."
        outcome = "split_not_needed"
        payload = preflight_payload
    else:
        detected_tabs = preflight_payload.get("expected_tab_count") or preflight_payload.get("detected_tab_count")
        divisions = preflight_payload.get("divisions")
        ok, message, payload = _execute_crm_auto_splitter_worker(
            order_id,
            detected_tabs,
            divisions,
            minimum_tabs=10,
            dry_run=False,
            parallel_workers=parallel_workers,
            show_terminal=False,
        )
        payload = payload if isinstance(payload, dict) else {}
        outcome = "split_completed" if ok else "split_failed"
    payload = {
        **dict(payload or {}),
        "success": bool(ok),
        "message": str(message),
        "target_order_id": order_id,
        "order_ids": [order_id],
        "order_count": 1,
        "order_results": [
            {
                "order_id": order_id,
                "success": bool(ok),
                "status": "Completed" if ok else "Needs attention",
                "outcome": outcome,
                "message": str(message),
            }
        ],
    }
    state = _persist_crm_auto_splitter_run_result(ok, message, payload, dry_run=False)
    payload["state"] = state
    _finish_crm_auto_splitter_runtime(ok, message, payload, release_lock=False)
    return {
        "key": step_key,
        "label": _crm_processing_step_label(step_key),
        "success": bool(ok),
        **_crm_processing_step_metrics(step_key, payload, ok, message),
        "stage_timings": _normalize_stage_timings(payload.get("stage_timings")),
        "message": str(message),
        "errors": _crm_processing_step_error_details(step_key, payload, ok, message),
        "split_orders": _normalize_crm_auto_split_orders(payload),
    }


def _run_crm_processing_step(step_key, processing_filter, processing_state=None, target_order_id=None, held_order_ids=()):
    target_order_id = _normalize_crm_single_order_id(target_order_id)
    if target_order_id and step_key in CRM_PROCESSING_STEPS_AFTER_SEPARATOR and (
        Path(STATE_DIR, "product_separator", f"{target_order_id}.json").is_file()
    ):
        return {
            "key": step_key,
            "label": _crm_processing_step_label(step_key),
            "success": False,
            "message": f"Order {target_order_id} is on hold for Product Separator review.",
        }
    hold_options = {"held_order_ids": held_order_ids} if held_order_ids else {}
    contracted_list_url = None
    if (
        _normalize_crm_shipping_filter(processing_filter) == "rush"
        and step_key in (processing_state or {}).get("rush_contracted_steps", [])
        and step_key in CRM_RUSH_REPORT_KEYS
        and (not target_order_id or step_key == "stock_unlocker")
    ):
        _, config_key = CRM_RUSH_REPORT_KEYS[step_key]
        try:
            contracted_list_url = normalize_custom_crm_list_url(getattr(config_module, config_key, ""))
        except ValueError:
            label = _crm_processing_step_label(step_key)
            return {
                "key": step_key,
                "label": label,
                "success": False,
                "message": f"Set a valid Contracted Orders link for {label} in Settings > CRM links & defaults.",
            }
    custom_list_url = None
    if _normalize_crm_shipping_filter(processing_filter) == "custom":
        try:
            custom_target = normalize_custom_crm_target(state=processing_state)
            if custom_target["custom_input_type"] == "orders" and not target_order_id:
                raise ValueError("An explicit order list must target one order at a time.")
            custom_list_url = custom_target.get("custom_list_url")
        except ValueError as exc:
            return {"key": step_key, "label": _crm_processing_step_label(step_key), "success": False, "message": str(exc)}
        # Keep the existing worker modes and eligibility checks. Validator's All
        # mode determines shipping rules per order; other tools use normal Rush
        # behavior with the supplied list replacing their configured report.
        processing_filter = "all" if step_key == "address_validator_batch" else "rush"
    if step_key == "product_separator":
        normalized_filter = _normalize_crm_shipping_filter(processing_filter)
        list_url = custom_list_url or _crm_processing_mode_list_url_for_step(normalized_filter, step_key)
        if normalized_filter == "high_value" and not list_url and not target_order_id:
            message = f"{_crm_processing_mode_url_config_key_for_step(normalized_filter, step_key)} is empty in config.py."
            return {
                "key": step_key,
                "label": _crm_processing_step_label(step_key),
                "success": False,
                "message": message,
            }
        parallel_workers = _saved_crm_automation_parallel_workers(default=1)
        _start_crm_product_separator_runtime(
            dry_run=False,
            list_mode=normalized_filter,
            list_url=None if target_order_id else list_url,
            parallel_workers=parallel_workers,
            order_id=target_order_id,
        )
        ok = False
        message = "Product Separator did not run."
        payload = {"success": False, "message": message}
        try:
            ok, message, payload = _execute_crm_product_separator_worker(
                dry_run=False,
                list_mode=normalized_filter,
                list_url=None if target_order_id else list_url,
                parallel_workers=parallel_workers,
                order_id=target_order_id,
                visible=False,
                show_terminal=False,
            )
        except Exception as e:
            logger.exception("Automate Processing Product Separator step failed unexpectedly")
            ok = False
            message = str(e)
            payload = {"success": False, "message": message, "error_type": type(e).__name__}
        state = _persist_crm_product_separator_run_result(ok, message, payload, dry_run=False)
        payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
        payload["state"] = state
        _finish_crm_product_separator_runtime(ok, message, payload, release_lock=False)
        separator_rows = _build_crm_product_separator_order_results(payload)
        pending_orders = [
            row["order_id"] for row in separator_rows
            if row.get("outcome") == "split_save_pending"
        ]
        if not ok:
            for order_id in _product_separator_payload_order_ids(payload):
                if order_id not in pending_orders and os.path.isfile(os.path.join(
                    STATE_DIR, "product_separator", f"{order_id}.json"
                )):
                    pending_orders.append(order_id)
        return {
            "key": step_key,
            "label": _crm_processing_step_label(step_key),
            "success": bool(ok),
            **_crm_processing_step_metrics(step_key, payload, ok, message),
            "stage_timings": _normalize_stage_timings(payload.get("stage_timings") if isinstance(payload, dict) else []),
            "message": str(message),
            "errors": _crm_processing_step_error_details(step_key, payload, ok, message),
            "pending_split_order_ids": pending_orders,
            "screenprinting_orders": _normalize_crm_auto_split_orders({
                "split_orders": [row for row in separator_rows if row.get("screenprinting_warning")],
            }),
        }

    if step_key == "auto_splitter":
        if target_order_id:
            return _run_crm_processing_auto_splitter_order(target_order_id)
        normalized_filter = _normalize_crm_shipping_filter(processing_filter)
        list_url = custom_list_url or _crm_processing_mode_list_url_for_step(normalized_filter, step_key)
        if not list_url:
            config_key = _crm_processing_mode_url_config_key_for_step(normalized_filter, step_key)
            message = (
                f"Auto Splitter could not start because {config_key} is empty. "
                "Add the matching Auto Splitter list URL in Settings > Links."
            )
            payload = {
                "success": False,
                "message": message,
                "action": "auto_splitter_batch",
                "dry_run": False,
                "outcome": "missing_list_url",
                "config_key": config_key,
                "list_url": "",
                "order_count": 0,
                "order_ids": [],
                "order_results": [],
                "duration_seconds": 0.0,
            }
            state = _persist_crm_auto_splitter_run_result(False, message, payload, dry_run=False)
            payload["state"] = state
            return {
                "key": step_key,
                "label": _crm_processing_step_label(step_key),
                "success": False,
                **_crm_processing_step_metrics(step_key, payload, False, message),
                "stage_timings": [],
                "message": message,
                "errors": _crm_processing_step_error_details(step_key, payload, False, message),
                "split_orders": [],
            }
        parallel_workers = _saved_crm_automation_parallel_workers(default=1)
        _start_crm_auto_splitter_batch_runtime(list_url, minimum_tabs=10, parallel_workers=parallel_workers)
        ok = False
        message = "Auto Splitter did not run."
        payload = {"success": False, "message": message}
        try:
            ok, message, payload = _execute_crm_auto_splitter_batch(
                list_url,
                minimum_tabs=10,
                parallel_workers=parallel_workers,
                **hold_options,
            )
        except Exception as e:
            logger.exception("Automate Processing Auto Splitter step failed unexpectedly")
            ok = False
            message = str(e)
            payload = {"success": False, "message": message, "error_type": type(e).__name__}
        state = _persist_crm_auto_splitter_run_result(ok, message, payload, dry_run=False)
        payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
        payload["state"] = state
        _finish_crm_auto_splitter_runtime(ok, message, payload, release_lock=False)
        return {
            "key": step_key,
            "label": _crm_processing_step_label(step_key),
            "success": bool(ok),
            **_crm_processing_step_metrics(step_key, payload, ok, message),
            "stage_timings": _normalize_stage_timings(payload.get("stage_timings") if isinstance(payload, dict) else []),
            "message": str(message),
            "errors": _crm_processing_step_error_details(step_key, payload, ok, message),
            "split_orders": _normalize_crm_auto_split_orders(payload),
        }

    if step_key == "order_goods":
        normalized_filter = _normalize_crm_shipping_filter(processing_filter)
        list_url = contracted_list_url or custom_list_url or _crm_processing_mode_list_url_for_step(normalized_filter, step_key)
        if normalized_filter in {"813", "high_value", "free", "all"} and not list_url and not target_order_id:
            message = f"{_crm_processing_mode_url_config_key_for_step(normalized_filter, step_key)} is empty in config.py."
            return {
                "key": step_key,
                "label": _crm_processing_step_label(step_key),
                "success": False,
                "message": message,
            }
        parallel_workers = _saved_crm_automation_parallel_workers(default=1)
        order_goods_kwargs = {
            "dry_run": False,
            "batch_size": None,
            "parallel_workers": parallel_workers,
            "list_url": None if target_order_id else list_url,
        }
        if target_order_id:
            order_goods_kwargs["order_id"] = target_order_id
        _start_crm_order_goods_runtime(
            **order_goods_kwargs,
        )
        ok = False
        message = "Rush Order Goods did not run."
        payload = {"success": False, "message": message}
        try:
            ok, message, payload = _execute_crm_order_goods_worker(
                visible=False,
                show_terminal=False,
                **order_goods_kwargs,
                **hold_options,
            )
        except Exception as e:
            logger.exception("Automate Processing Rush Order Goods step failed unexpectedly")
            ok = False
            message = str(e)
            payload = {"success": False, "message": message, "error_type": type(e).__name__}
        state = _persist_crm_order_goods_run_result(ok, message, payload, dry_run=False)
        payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
        payload["state"] = state
        _finish_crm_order_goods_runtime(ok, message, payload, release_lock=False)
        return {
            "key": step_key,
            "label": _crm_processing_step_label(step_key),
            "success": bool(ok),
            **_crm_processing_step_metrics(step_key, payload, ok, message),
            "stage_timings": _normalize_stage_timings(payload.get("stage_timings") if isinstance(payload, dict) else []),
            "message": str(message),
            "errors": _crm_processing_step_error_details(step_key, payload, ok, message),
        }

    if step_key == "shipping_bypasser":
        normalized_filter = _normalize_crm_shipping_filter(processing_filter)
        list_url = contracted_list_url or custom_list_url or _crm_processing_mode_list_url_for_step(normalized_filter, step_key)
        if normalized_filter in {"813", "high_value", "free", "all"} and not list_url and not target_order_id:
            message = f"{_crm_processing_mode_url_config_key_for_step(normalized_filter, step_key)} is empty in config.py."
            return {
                "key": step_key,
                "label": _crm_processing_step_label(step_key),
                "success": False,
                "message": message,
            }
        if _automation_stop_is_blocking():
            ok = False
            message = _force_stop_message("Shipping Bypasser")
            payload = {"success": False, "message": message, "stopped": True}
        else:
            _start_crm_shipping_bypasser_runtime(
                dry_run=False,
                batch_size=None,
                list_url=None if target_order_id else list_url,
                order_id=target_order_id,
            )
            ok = False
            message = "Shipping Bypasser did not run."
            payload = {"success": False, "message": message}
            try:
                ok, message, payload = _execute_crm_shipping_bypasser_worker(
                    dry_run=False,
                    batch_size=None,
                    list_url=None if target_order_id else list_url,
                    visible=False,
                    show_terminal=False,
                    order_id=target_order_id,
                    **hold_options,
                )
            except Exception as e:
                logger.exception("Automate Processing Shipping Bypasser step failed unexpectedly")
                ok = False
                message = str(e)
                payload = {"success": False, "message": message, "error_type": type(e).__name__}
            bypass_state = _persist_crm_shipping_bypasser_run_result(ok, message, payload, dry_run=False)
            payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
            payload["state"] = bypass_state
            _notify_shipping_bypasser_problem_orders(payload, message)
            _finish_crm_shipping_bypasser_runtime(ok, message, payload, release_lock=False)
        return {
            "key": step_key,
            "label": _crm_processing_step_label(step_key),
            "success": bool(ok),
            **_crm_processing_step_metrics(step_key, payload, ok, message),
            "stage_timings": _normalize_stage_timings(payload.get("stage_timings") if isinstance(payload, dict) else []),
            "message": str(message),
            "errors": _crm_processing_step_error_details(step_key, payload, ok, message),
        }

    if step_key == "push_back":
        normalized_filter = _normalize_crm_shipping_filter(processing_filter)
        list_url = contracted_list_url or custom_list_url or _crm_processing_push_back_list_url_for_filter(normalized_filter)
        if normalized_filter not in {"rush", "high_value", "813", "free", "all"}:
            message = "Push Back is available for Rush, High Value, Free, ALL, and 813 modes."
            return {
                "key": step_key,
                "label": _crm_processing_step_label(step_key),
                "success": False,
                "message": message,
            }
        if not list_url and not target_order_id:
            config_key = _crm_processing_mode_url_config_key_for_step(normalized_filter, step_key)
            if normalized_filter == "rush":
                config_key = "CRM_PUSH_BACK_RUSH_URL"
            message = f"{config_key} is empty in config.py."
            return {
                "key": step_key,
                "label": _crm_processing_step_label(step_key),
                "success": False,
                "message": message,
            }
        if _automation_stop_is_blocking():
            ok = False
            message = _force_stop_message("Push Back")
            payload = {"success": False, "message": message, "stopped": True}
        else:
            parallel_workers = _saved_crm_automation_parallel_workers(default=1)
            _start_crm_push_back_runtime(
                dry_run=False,
                batch_size=None,
                processing_filter=normalized_filter,
                list_url=None if target_order_id else list_url,
                order_id=target_order_id,
                parallel_workers=parallel_workers,
            )
            ok = False
            message = "Push Back did not run."
            payload = {"success": False, "message": message}
            try:
                ok, message, payload = _execute_crm_push_back_worker(
                    dry_run=False,
                    batch_size=None,
                    processing_filter=normalized_filter,
                    list_url=None if target_order_id else list_url,
                    visible=False,
                    show_terminal=False,
                    parallel_workers=parallel_workers,
                    order_id=target_order_id,
                    **hold_options,
                )
            except Exception as e:
                logger.exception("Automate Processing Push Back step failed unexpectedly")
                ok = False
                message = str(e)
                payload = {"success": False, "message": message, "error_type": type(e).__name__}
            push_back_state = _persist_crm_push_back_run_result(ok, message, payload, dry_run=False)
            payload = payload if isinstance(payload, dict) else {"success": bool(ok), "message": str(message)}
            payload["state"] = push_back_state
            _finish_crm_push_back_runtime(ok, message, payload, release_lock=False)
        order_results = _build_crm_push_back_order_results(payload)
        stock_issues = [
            {"order_id": row["order_id"], "status": "Stock issue · Push Back skipped", "message": issue}
            for row in order_results
            for issue in row.get("stock_issues") or []
        ]
        skipped_orders = _normalize_crm_processing_error_details([
            row for row in order_results if row.get("outcome") == "absolute_latest_date_skipped" and row.get("success")
        ])
        return {
            "key": step_key,
            "label": _crm_processing_step_label(step_key),
            "success": bool(ok),
            **_crm_processing_step_metrics(step_key, payload, ok, message),
            "stage_timings": _normalize_stage_timings(payload.get("stage_timings") if isinstance(payload, dict) else []),
            "message": str(message),
            "errors": _crm_processing_step_error_details(step_key, payload, ok, message),
            **({"stock_issues": stock_issues} if stock_issues else {}),
            **({"skipped_orders": skipped_orders} if skipped_orders else {}),
        }

    if step_key == "stock_unlocker":
        normalized_filter = _normalize_crm_shipping_filter(processing_filter)
        list_url = contracted_list_url or custom_list_url or _crm_processing_mode_list_url_for_step(normalized_filter, step_key)
        if normalized_filter in {"free", "all"} and not list_url and not target_order_id:
            message = f"{_crm_processing_mode_url_config_key_for_step(normalized_filter, step_key)} is empty in config.py."
            return {
                "key": step_key,
                "label": _crm_processing_step_label(step_key),
                "success": False,
                "message": message,
            }
        _start_crm_runtime(dry_run=False, last_message="Stock Unlocker started by Automate Processing.")
        ok = False
        message = "Stock Unlocker did not run."
        payload = {"success": False, "message": message}
        try:
            base_list_url = list_url or getattr(config_module, "CRM_LOCKED_URL", "")
            if target_order_id and not base_list_url:
                raise RuntimeError("Stock Unlocker cannot target the failed order because its CRM list URL is empty.")
            targeted_list_url = _crm_processing_targeted_list_url(base_list_url, target_order_id)
            unlock_options = {"dry_run": False, "list_url": targeted_list_url}
            if target_order_id:
                unlock_options["order_id"] = target_order_id
            ok, message, payload = _run_crm_unlock_with_retry(**unlock_options, **hold_options)
        except Exception as e:
            logger.exception("Automate Processing stock unlocker step failed unexpectedly")
            ok = False
            message = str(e)
            payload = {"success": False, "message": message, "error_type": type(e).__name__}
        state = _persist_crm_run_result(ok, message, payload, dry_run=False)
        _finish_crm_runtime(ok, message, state, release_lock=False)
        return {
            "key": step_key,
            "label": _crm_processing_step_label(step_key),
            "success": bool(ok),
            **_crm_processing_step_metrics(step_key, payload, ok, message),
            "message": str(message),
            "errors": _crm_processing_step_error_details(step_key, payload, ok, message),
        }

    normalized_filter = _normalize_crm_shipping_filter(processing_filter)
    with crm_address_state_lock:
        address_state = load_crm_address_state()
    batch_size = _normalize_crm_batch_size(address_state.get("saved_batch_size"), default=0, minimum=1, maximum=25, allow_unlimited=True)
    parallel_workers = _saved_crm_automation_parallel_workers(legacy_manual_workers=address_state.get("saved_parallel_workers", 1))
    if batch_size is not None:
        parallel_workers = min(parallel_workers, batch_size)
    list_url = custom_list_url or _crm_processing_address_list_url_for_filter(normalized_filter)
    if normalized_filter in {"813", "high_value"} and not list_url and not target_order_id:
        message = f"{_crm_processing_mode_url_config_key_for_step(normalized_filter, 'address_validator_batch')} is empty in config.py."
        return {
            "key": step_key,
            "label": _crm_processing_step_label(step_key),
            "success": False,
            "message": message,
        }

    _start_crm_address_runtime(
        dry_run=False,
        action="validate_order" if target_order_id else "validate_batch",
        target_order_id=target_order_id,
        active_filter=normalized_filter,
        list_url=None if target_order_id else list_url,
        batch_size=1 if target_order_id else batch_size,
        parallel_workers=parallel_workers,
        last_message=(
            f"Address Validator batch queued {_crm_batch_scope_phrase(batch_size)} from "
            f"{_crm_shipping_filter_label(normalized_filter)}{' via configured mode list' if list_url else ''}."
        ),
    )
    ok = False
    message = "Address Validator batch did not run."
    payload = {"success": False, "message": message}
    try:
        ok, message, payload = _run_crm_address_with_retry(
            target_order_id,
            normalized_filter,
            dry_run=False,
            action="validate_order" if target_order_id else "validate_batch",
            batch_size=1 if target_order_id else batch_size,
            parallel_workers=parallel_workers,
            list_url=None if target_order_id else list_url,
        )
    except Exception as e:
        logger.exception("Automate Processing address validator step failed unexpectedly")
        ok = False
        message = str(e)
        payload = {"success": False, "message": message, "error_type": type(e).__name__}
    state = _persist_crm_address_run_result(
        ok,
        message,
        payload,
        target_order_id,
        normalized_filter,
        dry_run=False,
        action="validate_order" if target_order_id else "validate_batch",
        batch_size=1 if target_order_id else batch_size,
        parallel_workers=parallel_workers,
        list_url=None if target_order_id else list_url,
    )
    _finish_crm_address_runtime(ok, message, payload, state, release_lock=False)
    return {
        "key": step_key,
        "label": _crm_processing_step_label(step_key),
        "success": bool(ok),
        **_crm_processing_step_metrics(step_key, payload, ok, message),
        "stage_timings": _normalize_stage_timings(payload.get("stage_timings") if isinstance(payload, dict) else []),
        "message": str(message),
        "errors": _crm_processing_step_error_details(step_key, payload, ok, message),
    }


def _pending_product_separator_checkpoint_ids():
    try:
        with os.scandir(Path(STATE_DIR, "product_separator")) as entries:
            return {entry.name[:-5] for entry in entries
                    if re.fullmatch(r"[0-9]{7}\.json", entry.name) and entry.is_file()}
    except FileNotFoundError:
        return set()


def _crm_processing_run_thread(selected_steps, processing_filter, retry_plan=None, processing_state=None):
    step_results = []
    overall_success = False
    summary = "Automate Processing did not run."
    pending_split_orders = set()
    report_hold_ids = None
    normalized_filter = _normalize_crm_shipping_filter(processing_filter)
    normalized_retry_plan = _normalize_crm_processing_retry_plan(retry_plan)
    try:
        if processing_state is None:
            with crm_processing_state_lock:
                processing_state = load_crm_processing_state()
        custom_order_ids = []
        blocked_orders = {}
        if normalized_filter == "custom":
            custom_order_ids = normalize_custom_crm_target(state=processing_state).get("custom_order_ids") or []
        for step_key in selected_steps:
            if _automation_stop_is_blocking():
                summary = _force_stop_message("Automate Processing")
                step_results.append(
                    {
                        "key": step_key,
                        "label": _crm_processing_step_label(step_key),
                        "success": False,
                        "message": summary,
                    }
                )
                break
            step_label = _crm_processing_step_label(step_key)
            with crm_processing_runtime_lock:
                crm_processing_runtime["currentStep"] = step_key
                crm_processing_runtime["currentOrderProgress"] = None
                crm_processing_runtime["lastMessage"] = f"Running {step_label}."
            step_started_at = time.monotonic()
            if custom_order_ids:
                step_order_ids = (normalized_retry_plan.get(step_key) or []) if normalized_retry_plan else custom_order_ids
                result = _run_crm_processing_order_list_step(
                    step_key,
                    normalized_filter,
                    step_order_ids,
                    processing_state=processing_state,
                    retry=bool(normalized_retry_plan),
                    blocked_orders=blocked_orders,
                )
                for row in result.get("order_results") or []:
                    if not row.get("success"):
                        blocked_orders.setdefault(row["order_id"], step_label)
            elif normalized_retry_plan:
                result = _run_crm_processing_retry_step(
                    step_key,
                    normalized_filter,
                    normalized_retry_plan.get(step_key) or [],
                    processing_state=processing_state,
                )
            else:
                hold_options = {}
                if step_key in CRM_PROCESSING_STEPS_AFTER_SEPARATOR:
                    if report_hold_ids is None:
                        report_hold_ids = pending_split_orders | _pending_product_separator_checkpoint_ids()
                    if report_hold_ids:
                        hold_options["held_order_ids"] = report_hold_ids
                result = _run_crm_processing_step(step_key, normalized_filter, processing_state=processing_state, **hold_options)
                pending_split_orders.update(result.get("pending_split_order_ids") or ())
            result["duration_seconds"] = _normalize_duration_seconds(time.monotonic() - step_started_at)
            step_results.append(result)
            with crm_processing_runtime_lock:
                crm_processing_runtime["completedSteps"] = list(step_results)
                crm_processing_runtime["currentOrderProgress"] = None
                crm_processing_runtime["lastMessage"] = result["message"]
        overall_success, summary = _build_crm_processing_summary(step_results)
        if report_hold_ids:
            summary += f" Held orders {_format_product_separator_order_ids(sorted(report_hold_ids))} for Product Separator review during later steps."
    except Exception as e:
        logger.exception("Automate Processing run failed unexpectedly")
        overall_success = False
        summary = str(e)
        if not step_results:
            step_results.append(
                {
                    "key": "stock_unlocker",
                    "label": "Automate Processing",
                    "success": False,
                    "message": summary,
                }
            )
    finally:
        result_options = {"processing_filter": normalized_filter}
        if normalized_filter == "custom":
            result_options["custom_list_url"] = (processing_state or {}).get("custom_list_url")
            result_options["custom_input_type"] = (processing_state or {}).get("custom_input_type") or "link"
            result_options["custom_order_ids"] = (processing_state or {}).get("custom_order_ids")
        state = _persist_crm_processing_run_result(overall_success, summary, selected_steps, step_results, **result_options)
        _audit_result("crm.processing", overall_success, summary)
        with crm_processing_runtime_lock:
            crm_processing_runtime["running"] = False
            crm_processing_runtime["completedAt"] = datetime.now().isoformat()
            crm_processing_runtime["currentStep"] = None
            crm_processing_runtime["completedSteps"] = list(step_results)
            crm_processing_runtime["currentOrderProgress"] = None
            crm_processing_runtime["lastMessage"] = str(summary)
            crm_processing_runtime["lastSuccess"] = bool(overall_success)
            crm_processing_runtime["stateSnapshot"] = state
        if crm_lock.locked():
            crm_lock.release()


def start_crm_processing_run(
    stock_unlocker_enabled=None,
    mass_emailer_enabled=None,
    address_validator_enabled=None,
    product_separator_enabled=None,
    auto_splitter_enabled=None,
    order_goods_enabled=None,
    shipping_bypasser_enabled=None,
    push_back_enabled=None,
    processing_filter=None,
    persist_preferences=True,
    retry_plan=None,
    custom_list_url=None,
    custom_input_type=None,
    custom_order_ids=None,
    rush_contracted_steps=None,
):
    ensure_crm_processing_state_file()
    unlock_supplied = _crm_processing_value_supplied(stock_unlocker_enabled)
    address_supplied = _crm_processing_value_supplied(address_validator_enabled)
    separator_supplied = _crm_processing_value_supplied(product_separator_enabled)
    auto_splitter_supplied = _crm_processing_value_supplied(auto_splitter_enabled)
    order_goods_supplied = _crm_processing_value_supplied(order_goods_enabled)
    shipping_bypasser_supplied = _crm_processing_value_supplied(shipping_bypasser_enabled)
    push_back_supplied = _crm_processing_value_supplied(push_back_enabled)
    filter_supplied = _crm_processing_value_supplied(processing_filter)

    with crm_processing_state_lock:
        state = load_crm_processing_state()
        target_filter = _normalize_crm_shipping_filter(processing_filter) if filter_supplied else state.get("processing_filter")
        if target_filter == "custom":
            try:
                state.update(normalize_custom_crm_target({
                    "custom_input_type": custom_input_type, "custom_list_url": custom_list_url, "custom_order_ids": custom_order_ids,
                }, state))
            except ValueError as exc:
                return False, str(exc)
        mode_preferences = state.get("mode_preferences") if isinstance(state.get("mode_preferences"), dict) else {}
        target_preferences = dict(
            mode_preferences.get(target_filter)
            or _default_crm_processing_mode_preferences(target_filter)
        )
        if unlock_supplied:
            target_preferences["stock_unlocker_enabled"] = _normalize_crm_processing_enabled(
                stock_unlocker_enabled,
                default=target_preferences.get("stock_unlocker_enabled"),
            )
        if address_supplied:
            target_preferences["address_validator_enabled"] = _normalize_crm_processing_enabled(
                address_validator_enabled,
                default=target_preferences.get("address_validator_enabled"),
            )
        if separator_supplied:
            target_preferences["product_separator_enabled"] = _normalize_crm_processing_enabled(
                product_separator_enabled,
                default=target_preferences.get("product_separator_enabled"),
            )
        if auto_splitter_supplied:
            target_preferences["auto_splitter_enabled"] = _normalize_crm_processing_enabled(
                auto_splitter_enabled,
                default=target_preferences.get("auto_splitter_enabled"),
            )
        if order_goods_supplied:
            target_preferences["order_goods_enabled"] = _normalize_crm_processing_enabled(
                order_goods_enabled,
                default=target_preferences.get("order_goods_enabled"),
            )
        if shipping_bypasser_supplied:
            target_preferences["shipping_bypasser_enabled"] = _normalize_crm_processing_enabled(
                shipping_bypasser_enabled,
                default=target_preferences.get("shipping_bypasser_enabled"),
            )
        if push_back_supplied:
            target_preferences["push_back_enabled"] = _normalize_crm_processing_enabled(
                push_back_enabled,
                default=target_preferences.get("push_back_enabled"),
            )
        if rush_contracted_steps is not None or not persist_preferences:
            # Queued runs created before this option used the regular Rush reports.
            target_preferences["rush_contracted_steps"] = rush_contracted_steps
        mode_preferences[target_filter] = _sanitize_crm_processing_mode_preferences(target_filter, target_preferences)
        state["mode_preferences"] = _normalize_crm_processing_mode_preferences(mode_preferences)
        _apply_crm_processing_mode_preferences_to_state(state, target_filter)
        if persist_preferences:
            save_crm_processing_state(state)

    normalized_filter = _normalize_crm_shipping_filter(state.get("processing_filter"))
    normalized_retry_plan = _normalize_crm_processing_retry_plan(retry_plan)
    selected_steps = _crm_processing_selected_steps_from_state(state)
    if normalized_retry_plan:
        selected_steps = [step for step in selected_steps if step in normalized_retry_plan]
        selected_steps.extend(step for step in normalized_retry_plan if step not in selected_steps)
    if not selected_steps:
        return False, "Select at least one automation in Automate Processing before starting."
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress."

    log_automation_event(
        "crm.processing",
        "STARTED",
        f"Filter={normalized_filter} | Selected steps: {', '.join(selected_steps)}",
        source="server.py",
    )
    with crm_processing_runtime_lock:
        crm_processing_runtime["running"] = True
        crm_processing_runtime["startedAt"] = datetime.now().isoformat()
        crm_processing_runtime["completedAt"] = None
        crm_processing_runtime["currentStep"] = None
        crm_processing_runtime["processingFilter"] = normalized_filter
        crm_processing_runtime["customListUrl"] = state.get("custom_list_url") if normalized_filter == "custom" and state.get("custom_input_type") == "link" else None
        crm_processing_runtime["customInputType"] = state.get("custom_input_type") if normalized_filter == "custom" else None
        crm_processing_runtime["customOrderIds"] = list(state.get("custom_order_ids") or []) if normalized_filter == "custom" and state.get("custom_input_type") == "orders" else []
        crm_processing_runtime["selectedSteps"] = list(selected_steps)
        crm_processing_runtime["completedSteps"] = []
        crm_processing_runtime["currentOrderProgress"] = None
        crm_processing_runtime["lastMessage"] = "Automate Processing queued."
        crm_processing_runtime["lastSuccess"] = None

    threading.Thread(
        target=_crm_processing_run_thread,
        args=(list(selected_steps), normalized_filter, normalized_retry_plan, state),
        daemon=True,
    ).start()
    labels = ", ".join(_crm_processing_step_label(step) for step in selected_steps)
    if normalized_retry_plan:
        retry_count = sum(len(order_ids) for order_ids in normalized_retry_plan.values())
        return True, f"Automate Processing retry started for {retry_count} failed order task(s): {labels}."
    return True, f"Automate Processing started for {_crm_shipping_filter_label(normalized_filter)}: {labels}."


def get_crm_processing_status_payload():
    ensure_crm_processing_state_file()
    with crm_processing_state_lock:
        state = load_crm_processing_state()
    runtime = _crm_processing_runtime_snapshot()
    if not runtime.get("running"):
        runtime["processingFilter"] = _normalize_crm_shipping_filter(state.get("processing_filter"))
        runtime["currentOrderProgress"] = None
    else:
        runtime["currentOrderProgress"] = _crm_processing_current_order_progress(runtime.get("currentStep"))
    if isinstance(runtime.get("stateSnapshot"), dict):
        runtime["stateSnapshot"] = _crm_processing_state_for_response(runtime.get("stateSnapshot"))
    return {
        "success": True,
        "running": bool(runtime.get("running")),
        "runtime": runtime,
        "state": _crm_processing_state_for_response(state),
        "report": _build_crm_processing_report(state),
    }


def get_crm_processing_state_payload():
    ensure_crm_processing_state_file()
    with crm_processing_state_lock:
        state = load_crm_processing_state()
    return {
        "success": True,
        "state": _crm_processing_state_for_response(state),
        "report": _build_crm_processing_report(state),
    }


def _crm_extension_order_runtime_snapshot():
    with crm_extension_order_runtime_lock:
        return dict(crm_extension_order_runtime)


def get_crm_extension_order_status_payload(order_id=None, task_id=None):
    if order_id:
        with automation_queue_lock:
            matches = [task for task in automation_queue_tasks
                       if _automation_queue_order_id(task) == order_id
                       and (task.get("execution_descriptor") or {}).get("kind") == "crm.extension_manual"
                       and (not task_id or task.get("id") == task_id)]
            active = [task for task in matches if task.get("status") in {"running", "queued"}]
            task = next((task for task in active if task["status"] == "running"), None)
            task = task or (active[0] if active else None)
            task = task or (max(matches, key=lambda item: item.get("completed_at") or item.get("activated_at") or "") if matches else None)
            runtime = {"runKind": "manual", "orderId": order_id, "queued": False, "running": False,
                       "lastSuccess": None, "completedAt": None, "lastMessage": "", "taskId": None}
            if task:
                live = _automation_queue_live_status(task) or {}
                descriptor = task["execution_descriptor"]["arguments"]
                runtime.update(queued=task["status"] == "queued", running=task["status"] == "running",
                               startedAt=task.get("started_at"), completedAt=task.get("completed_at"),
                               lastSuccess=task.get("success"), lastMessage=live.get("message") or task.get("message") or "",
                               currentStep=descriptor["automation_key"], taskId=task["id"],
                               attempt=task.get("run_count", 0), workerSlot=task.get("worker_slot"))
            return {"success": True, "queued": runtime["queued"], "running": runtime["running"], "runtime": runtime}
    runtime = _crm_extension_order_runtime_snapshot()
    if runtime.get("runKind") == "manual" and runtime.get("currentStep") == "stock_swap":
        runtime = _merge_live_automation_status(runtime, "crm.stock_swap")
    if runtime.get("runKind") == "manual" and runtime.get("currentStep") in {"stock_issue_item", "stock_issue_item_sizes"}:
        runtime = _merge_live_automation_status(runtime, "crm.stock_issue_item")
    return {
        "success": True,
        "queued": bool(runtime.get("queued")),
        "running": bool(runtime.get("running")),
        "runtime": runtime,
    }


def _set_crm_extension_order_progress(step, message):
    with crm_extension_order_runtime_lock:
        crm_extension_order_runtime["currentStep"] = step
        crm_extension_order_runtime["lastMessage"] = str(message)


def _crm_extension_order_stage(key, label, ok, message, payload=None, skipped=False):
    return {
        "key": key,
        "label": label,
        "success": bool(ok),
        "skipped": bool(skipped),
        "message": str(message or ""),
        "payload": payload if isinstance(payload, dict) else {},
    }


def _crm_extension_order_step_not_needed(key, message, payload):
    """Return whether a successful single-order worker only checked, not changed, the order."""
    payload = payload if isinstance(payload, dict) else {}
    normalized_key = str(key or "").strip()
    normalized_message = " ".join(str(message or "").lower().split())

    if normalized_key == "address_validator":
        report = _extract_crm_address_report(payload)
        if report:
            report_items = [item for item in report if isinstance(item, dict)]
            return all(
                bool(item.get("success"))
                and (
                    str(item.get("resolution") or "").strip().lower() == "already_valid"
                    or str(item.get("outcome") or "").strip().lower().startswith("already_valid")
                )
                for item in report_items
            ) and len(report_items) == len(report)
        return "already showed a valid shipping address" in normalized_message

    if normalized_key == "product_separator":
        resolution = str(payload.get("resolution") or "").strip().lower()
        return resolution.startswith("skipped_") or "product separator skipped order" in normalized_message

    if normalized_key == "order_goods":
        report = payload.get("report") if isinstance(payload.get("report"), list) else []
        return bool(report) and all(
            isinstance(item, dict)
            and str(item.get("outcome") or "").strip().lower() == "already_stock_ordered"
            and not item.get("stock_unlocked_before_order_goods")
            for item in report
        )

    return False


def _crm_extension_order_split_not_needed(message, payload):
    text = " ".join(
        str(value or "")
        for value in (
            message,
            (payload or {}).get("message") if isinstance(payload, dict) else "",
        )
    ).lower()
    return "only splits orders with more than" in text


def _crm_extension_order_shipping_cost_detected(order_goods_results):
    for item in order_goods_results if isinstance(order_goods_results, list) else []:
        if not isinstance(item, dict):
            continue
        payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
        try:
            text = " ".join(
                (
                    str(item.get("message") or ""),
                    json.dumps(payload, default=str),
                )
            ).lower()
        except Exception:
            text = f"{item.get('message') or ''} {payload}".lower()
        text = " ".join(text.split())
        if (
            "auto_order_shipment_cost_exceeded" in text
            or "shipping is too expensive" in text
            or "shipment cost exceeded" in text
            or "exceeded maximum shipment cost" in text
        ):
            return True
    return False


def _crm_extension_order_order_goods_failure_detail(order_goods_results):
    """Keep the queue message specific when Order Goods could not proceed."""
    for item in order_goods_results if isinstance(order_goods_results, list) else []:
        if not isinstance(item, dict) or item.get("success"):
            continue
        payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
        report = payload.get("report") if isinstance(payload.get("report"), list) else []
        for row in report:
            if isinstance(row, dict) and not row.get("success") and str(row.get("message") or "").strip():
                return str(row["message"]).strip()
        if str(item.get("message") or "").strip():
            return str(item["message"]).strip()
    return ""


def _crm_extension_order_no_purchase_plan_decisions(order_goods_results):
    per_order_tab_decisions = {}
    for item in order_goods_results if isinstance(order_goods_results, list) else []:
        fallback_order_id = _normalize_crm_single_order_id(item.get("order_id") if isinstance(item, dict) else None)
        payload = item.get("payload") if isinstance(item, dict) and isinstance(item.get("payload"), dict) else {}
        report = payload.get("report") if isinstance(payload.get("report"), list) else []
        for row in report:
            if not isinstance(row, dict) or str(row.get("outcome") or "") != "auto_order_no_purchase_plan":
                continue
            order_id = _normalize_crm_single_order_id(row.get("order_id")) or fallback_order_id
            notes = row.get("auto_order_feedback") if isinstance(row.get("auto_order_feedback"), dict) else {}
            automated_notes = notes.get("automated_notes") if isinstance(notes.get("automated_notes"), dict) else {}
            classification = str(automated_notes.get("classification") or "unclassified").strip().lower()
            if order_id:
                stock_tab_index = row.get("stock_tab_index")
                stock_tab_label = str(row.get("stock_tab_label") or "").strip()
                tab_reference = stock_tab_label or (
                    f"Stock tab {stock_tab_index}" if stock_tab_index is not None else "Stock tab"
                )
                per_order_tab_decisions.setdefault(order_id, []).append({
                    "classification": classification,
                    "note": str(automated_notes.get("note") or "").strip(),
                    "message": str(automated_notes.get("message") or "").strip(),
                    "stock_tab_index": stock_tab_index,
                    "stock_tab_label": stock_tab_label,
                    "tab_reference": tab_reference,
                })

    decisions = {}
    for order_id, tab_decisions in per_order_tab_decisions.items():
        classifications = {str(decision.get("classification") or "unclassified") for decision in tab_decisions}
        # Any unavailable-inventory result must stop Push Back.  Likewise, an
        # unclassified result should not be hidden by a matching result from a
        # different tab.  This keeps every PO/tab outcome explicit.
        if "stock_issue" in classifications:
            classification = "stock_issue"
        elif "unclassified" in classifications:
            classification = "unclassified"
        else:
            classification = "push_back"
        tab_notes = [
            f"{decision['tab_reference']}: {decision['note']}"
            for decision in tab_decisions
            if decision.get("note")
        ]
        tab_messages = [
            f"{decision['tab_reference']}: {decision['message']}"
            for decision in tab_decisions
            if decision.get("message")
        ]
        decisions[order_id] = {
            "classification": classification,
            "note": " | ".join(tab_notes),
            "message": " | ".join(tab_messages),
            "tab_decisions": tab_decisions,
        }
    return decisions


def _crm_extension_order_report_result(order_ids, success, summary, started_at):
    count = len(order_ids if isinstance(order_ids, list) else [])
    return {
        "key": "auto_process",
        "success": bool(success),
        "order_count": count,
        "successful_order_count": count if success else 0,
        "error_count": 0 if success else 1,
        "duration_seconds": _normalize_duration_seconds(time.monotonic() - started_at),
        "message": str(summary or ""),
    }


def _crm_extension_order_thread(order_id, shipping_too_expensive=False):
    """Run the extension's intentionally single-order processing chain.

    The existing Automate Processing flow is report based.  This companion
    flow never opens a report, so a button on an open CRM order cannot affect
    other orders by accident.
    """
    steps = []
    target_order_ids = [order_id]
    started_at = time.monotonic()
    overall_success = False
    summary = "CRM order processing did not run."
    try:
        _set_crm_extension_order_progress("address_validator", "Checking the order address.")
        address_ok, address_message, address_payload = _run_crm_address_with_retry(
            order_id,
            "all",
            dry_run=False,
            action="validate_order",
            batch_size=1,
            parallel_workers=1,
        )
        address_skipped = _crm_extension_order_step_not_needed(
            "address_validator", address_message, address_payload
        )
        steps.append(
            _crm_extension_order_stage(
                "address_validator",
                "Address validation",
                address_ok,
                address_message,
                address_payload,
                skipped=address_skipped,
            )
        )
        if not address_ok:
            summary = "Stopped after address validation needs attention."
            return

        _set_crm_extension_order_progress("product_separator", "Separating listed and non-listed products when needed.")
        separator_ok, separator_message, separator_payload = _execute_crm_product_separator_worker(
            dry_run=False,
            list_mode="all",
            order_id=order_id,
            visible=False,
            show_terminal=False,
        )
        separator_skipped = _crm_extension_order_step_not_needed(
            "product_separator", separator_message, separator_payload
        )
        steps.append(
            _crm_extension_order_stage(
                "product_separator",
                "Product separation",
                separator_ok,
                separator_message,
                separator_payload,
                skipped=separator_skipped,
            )
        )
        if not separator_ok:
            summary = "Stopped after product separation needs attention."
            return

        _set_crm_extension_order_progress("auto_splitter", "Checking whether the order has more than 10 tabs.")
        preflight_ok, preflight_message, preflight_payload = _execute_crm_auto_splitter_worker(
            order_id,
            None,
            None,
            minimum_tabs=10,
            dry_run=True,
            parallel_workers=1,
            show_terminal=False,
        )
        preflight_payload = preflight_payload if isinstance(preflight_payload, dict) else {}
        if _crm_extension_order_split_not_needed(preflight_message, preflight_payload):
            steps.append(
                _crm_extension_order_stage(
                    "auto_splitter",
                    "Auto splitter",
                    True,
                    "Skipped: the order has 10 or fewer tabs.",
                    preflight_payload,
                    skipped=True,
                )
            )
        elif not preflight_ok:
            steps.append(
                _crm_extension_order_stage(
                    "auto_splitter", "Auto splitter", False, preflight_message, preflight_payload
                )
            )
            summary = "Stopped because the tab-split preflight needs attention."
            return
        else:
            detected_tabs = preflight_payload.get("expected_tab_count") or preflight_payload.get("detected_tab_count")
            divisions = preflight_payload.get("divisions")
            _set_crm_extension_order_progress("auto_splitter", "Splitting the order into 10-tab groups.")
            split_ok, split_message, split_payload = _execute_crm_auto_splitter_worker(
                order_id,
                detected_tabs,
                divisions,
                minimum_tabs=10,
                dry_run=False,
                parallel_workers=1,
                show_terminal=False,
            )
            split_payload = split_payload if isinstance(split_payload, dict) else {}
            steps.append(
                _crm_extension_order_stage("auto_splitter", "Auto splitter", split_ok, split_message, split_payload)
            )
            if not split_ok:
                summary = "Stopped because the tab split needs attention."
                return
            target_order_ids = _extract_crm_order_ids({"order_ids": split_payload.get("new_order_ids")})
            if not target_order_ids:
                summary = "Stopped because the split completed without reporting its new order numbers."
                steps.append(
                    _crm_extension_order_stage(
                        "split_targets", "Split order verification", False, summary, split_payload
                    )
                )
                return

        _set_crm_extension_order_progress("order_goods", "Submitting available stock requests for this order.")
        order_goods_results = []
        for target_order_id in target_order_ids:
            ok, message, payload = _execute_crm_order_goods_worker(
                dry_run=False,
                order_id=target_order_id,
                visible=False,
                show_terminal=False,
            )
            order_goods_results.append(
                {"order_id": target_order_id, "success": bool(ok), "message": str(message), "payload": payload}
            )
        order_goods_ok = bool(order_goods_results) and all(item["success"] for item in order_goods_results)
        order_goods_skipped = bool(order_goods_results) and all(
            _crm_extension_order_step_not_needed(
                "order_goods",
                item.get("message"),
                item.get("payload"),
            )
            for item in order_goods_results
        )
        steps.append(
            _crm_extension_order_stage(
                "order_goods",
                "Order goods",
                order_goods_ok,
                "Order Goods completed." if order_goods_ok else "Order Goods needs attention.",
                {"order_results": order_goods_results},
                skipped=order_goods_skipped,
            )
        )

        no_purchase_plan_decisions = _crm_extension_order_no_purchase_plan_decisions(order_goods_results)
        push_back_order_ids = [
            target_order_id for target_order_id in target_order_ids
            if no_purchase_plan_decisions.get(target_order_id, {}).get("classification") == "push_back"
        ]
        stock_issue_order_ids = [
            target_order_id for target_order_id in target_order_ids
            if no_purchase_plan_decisions.get(target_order_id, {}).get("classification") == "stock_issue"
        ]
        unclassified_no_purchase_plan_ids = [
            target_order_id for target_order_id in target_order_ids
            if no_purchase_plan_decisions.get(target_order_id, {}).get("classification") == "unclassified"
        ]
        if no_purchase_plan_decisions:
            _set_crm_extension_order_progress("automated_notes", "Refreshing once and checking CRM Automated Notes after the No Purchase Plan result.")
            steps.append(
                _crm_extension_order_stage(
                    "automated_notes",
                    "Automated Notes",
                    not bool(stock_issue_order_ids or unclassified_no_purchase_plan_ids),
                    "Automated Notes identified delivery-delay products for Push Back."
                    if push_back_order_ids and not stock_issue_order_ids and not unclassified_no_purchase_plan_ids
                    else (
                        f"Stock issue: order(s) {', '.join(stock_issue_order_ids)} have no available inventory and were skipped."
                        if stock_issue_order_ids
                        else "Automated Notes did not identify a supported No Purchase Plan outcome."
                    ),
                    {"decisions": no_purchase_plan_decisions},
                )
            )

        push_back_ok = True
        if push_back_order_ids:
            _set_crm_extension_order_progress("push_back", "CRM Automated Notes show a delivery delay; running Push Back.")
            push_back_results = []
            for target_order_id in push_back_order_ids:
                ok, message, payload = _execute_crm_push_back_worker(
                    dry_run=False,
                    order_id=target_order_id,
                    processing_filter="rush",
                    visible=False,
                    show_terminal=False,
                    parallel_workers=1,
                )
                push_back_results.append(
                    {"order_id": target_order_id, "success": bool(ok), "message": str(message), "payload": payload}
                )
            push_back_ok = bool(push_back_results) and all(item["success"] for item in push_back_results)
            steps.append(
                _crm_extension_order_stage(
                    "push_back",
                    "Push Back",
                    push_back_ok,
                    "Push Back completed." if push_back_ok else "Push Back needs attention.",
                    {"order_results": push_back_results},
                )
            )

        bypass_ok = True
        shipping_bypass_needed = bool(shipping_too_expensive or _crm_extension_order_shipping_cost_detected(order_goods_results))
        if shipping_bypass_needed:
            _set_crm_extension_order_progress("shipping_bypasser", "Shipping is too expensive; running the bypasser.")
            bypass_results = []
            for target_order_id in target_order_ids:
                ok, message, payload = _execute_crm_shipping_bypasser_worker(
                    dry_run=False,
                    order_id=target_order_id,
                    visible=False,
                    show_terminal=False,
                )
                bypass_results.append(
                    {"order_id": target_order_id, "success": bool(ok), "message": str(message), "payload": payload}
                )
            bypass_ok = bool(bypass_results) and all(item["success"] for item in bypass_results)
            steps.append(
                _crm_extension_order_stage(
                    "shipping_bypasser",
                    "Shipping bypasser",
                    bypass_ok,
                    "Shipping bypass completed." if bypass_ok else "Shipping bypass needs attention.",
                    {"order_results": bypass_results},
                )
            )
        else:
            steps.append(
                _crm_extension_order_stage(
                    "shipping_bypasser",
                    "Shipping bypasser",
                    True,
                    "Skipped: this CRM page did not show 'Shipping is too expensive'.",
                    skipped=True,
                )
            )

        # A successful bypass resolves an Order Goods failure caused by the
        # explicitly detected shipping-cost issue. Other failures still stop
        # the order for review.
        order_goods_resolved = bool(order_goods_ok or shipping_bypass_needed or (push_back_order_ids and push_back_ok))
        overall_success = bool(
            bypass_ok
            and push_back_ok
            and order_goods_resolved
            and not stock_issue_order_ids
            and not unclassified_no_purchase_plan_ids
        )
        if stock_issue_order_ids:
            summary = (
                f"Stock issue: order(s) {', '.join(stock_issue_order_ids)} have no available inventory. "
                "Skipped for stock review. Save a replacement before using Reachout > Stock Swap."
            )
        elif unclassified_no_purchase_plan_ids:
            summary = f"Order {order_id} needs attention: CRM Automated Notes did not classify the No Purchase Plan result."
        elif overall_success:
            summary = f"Finished processing order {order_id}."
        else:
            order_goods_failure = _crm_extension_order_order_goods_failure_detail(order_goods_results)
            summary = (
                f"Order {order_id} needs attention: {order_goods_failure}"
                if order_goods_failure
                else f"Order {order_id} needs attention in Order Goods, Push Back, or Shipping Bypasser."
            )
    except Exception as exc:
        logger.exception("CRM extension order processing failed unexpectedly")
        summary = f"CRM extension order processing failed: {type(exc).__name__}: {exc}"
        steps.append(_crm_extension_order_stage("unexpected_error", "Unexpected error", False, summary))
    finally:
        _audit_result("crm.extension_order", overall_success, summary)
        try:
            _record_crm_processing_report_result(
                _crm_extension_order_report_result(target_order_ids, overall_success, summary, started_at)
            )
        except Exception as exc:
            logger.warning("Could not update Processing Quick Report with Auto-Process result: %s", exc)
        with crm_extension_order_runtime_lock:
            crm_extension_order_runtime["queued"] = False
            crm_extension_order_runtime["running"] = False
            crm_extension_order_runtime["completedAt"] = datetime.now().isoformat()
            crm_extension_order_runtime["currentStep"] = None
            crm_extension_order_runtime["lastMessage"] = summary
            crm_extension_order_runtime["lastSuccess"] = bool(overall_success)
            crm_extension_order_runtime["steps"] = list(steps)
        if crm_lock.locked():
            crm_lock.release()


def start_crm_extension_order_run(order_id, shipping_too_expensive=False):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    if not normalized_order_id:
        return False, "Open a CRM order with a valid 7-digit order number first."
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress."
    with crm_extension_order_runtime_lock:
        crm_extension_order_runtime.update(
            {
                "queued": False,
                "running": True,
                "startedAt": datetime.now().isoformat(),
                "completedAt": None,
                "orderId": normalized_order_id,
                "runKind": "auto",
                "currentStep": "queued",
                "lastMessage": f"Queued all-in-one processing for order {normalized_order_id}.",
                "lastSuccess": None,
                "steps": [],
            }
        )
    threading.Thread(
        target=_crm_extension_order_thread,
        args=(normalized_order_id, bool(shipping_too_expensive)),
        daemon=True,
    ).start()
    return True, f"All-in-one processing started for order {normalized_order_id}."


def queue_crm_extension_order_run(order_id, shipping_too_expensive=False):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    if not normalized_order_id:
        return False, "Open a CRM order with a valid 7-digit order number first.", None
    with crm_extension_order_runtime_lock:
        crm_extension_order_runtime.update(
            {
                "queued": True,
                "running": False,
                "startedAt": None,
                "completedAt": None,
                "orderId": normalized_order_id,
                "runKind": "auto",
                "currentStep": "queued",
                "lastMessage": f"Order {normalized_order_id} is waiting in the Automation queue.",
                "lastSuccess": None,
                "steps": [],
            }
        )
    ok, message, task = enqueue_automation(
        f"Auto-Process Order {normalized_order_id}",
        "Processing",
        lambda: run_crm_extension_order_run_queued(normalized_order_id, bool(shipping_too_expensive)),
        details=f"Single CRM order {normalized_order_id}",
        status_fn=get_crm_extension_order_status_payload,
        task_type="crm.extension_order",
        task_arguments={
            "order_id": normalized_order_id,
            "shipping_too_expensive": bool(shipping_too_expensive),
        },
    )
    if not ok:
        with crm_extension_order_runtime_lock:
            crm_extension_order_runtime["queued"] = False
            crm_extension_order_runtime["currentStep"] = None
            crm_extension_order_runtime["lastMessage"] = str(message)
            crm_extension_order_runtime["lastSuccess"] = False
    return ok, message, task


# These are intentionally limited to operations that can safely target the
# single order currently open in CRM.  The extension must never use this
# bridge to start a report-wide batch automation.
CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS = {
    "address_validator": {
        "label": "Address Validator",
        "task_type": "crm.address_validator",
        "status_fn": get_crm_address_status_payload,
        "task_arguments": lambda order_id, _reason="": {
            "order_id": order_id,
            "dry_run": False,
            "action": "validate_order",
            "parallel_workers": 1,
        },
        "runner": lambda order_id, _reason="": run_crm_address_run_queued(
            order_id=order_id, dry_run=False, action="validate_order", parallel_workers=1
        ),
    },
    "product_separator": {
        "label": "Product Separator",
        "task_type": "crm.product_separator",
        "status_fn": get_crm_product_separator_status_payload,
        "task_arguments": lambda order_id, _reason="": {
            "order_id": order_id,
            "dry_run": False,
            "list_mode": "all",
            "parallel_workers": 1,
        },
        "runner": lambda order_id, _reason="": run_crm_product_separator_run_queued(
            order_id=order_id, dry_run=False, list_mode="all", parallel_workers=1
        ),
    },
    "order_goods": {
        "label": "Order Goods",
        "task_type": "crm.order_goods",
        "status_fn": get_crm_order_goods_status_payload,
        "task_arguments": lambda order_id, _reason="": {"order_id": order_id, "dry_run": False, "parallel_workers": 1},
        "runner": lambda order_id, _reason="": run_crm_order_goods_run_queued(
            order_id=order_id, dry_run=False, parallel_workers=1
        ),
    },
    "shipping_bypasser": {
        "label": "Shipping Bypasser",
        "task_type": "crm.shipping_bypasser",
        "status_fn": get_crm_shipping_bypasser_status_payload,
        "task_arguments": lambda order_id, _reason="": {
            "order_id": order_id,
            "dry_run": False,
            "allow_low_stock_buffer": True,
        },
        "runner": lambda order_id, _reason="": run_crm_shipping_bypasser_run_queued(
            order_id=order_id,
            dry_run=False,
            allow_low_stock_buffer=True,
        ),
    },
    "push_back": {
        "label": "Push Back",
        "task_type": "crm.push_back",
        "status_fn": get_crm_push_back_status_payload,
        "task_arguments": lambda order_id, _reason="": {
            "order_id": order_id,
            "dry_run": False,
            "processing_filter": "rush",
            "parallel_workers": 1,
        },
        "runner": lambda order_id, _reason="": run_crm_push_back_run_queued(
            order_id=order_id, dry_run=False, processing_filter="rush", parallel_workers=1
        ),
    },
    "auto_splitter": {
        "label": "Auto Splitter",
        "task_type": "crm.auto_splitter",
        "status_fn": get_crm_auto_splitter_status_payload,
        "task_arguments": lambda order_id, _reason="": {
            "order_target": order_id,
            "minimum_tabs": 10,
            "dry_run": False,
            "parallel_workers": 1,
        },
        "runner": lambda order_id, _reason="": run_crm_auto_splitter_run_queued(
            order_target=order_id, minimum_tabs=10, dry_run=False, parallel_workers=1
        ),
    },
}


def _normalize_stock_issue_extension_request(data):
    from workers.crm_stock_issue_extension import normalize_request

    payload = data if isinstance(data, dict) else {}
    return normalize_request(payload.get("days"), payload.get("products"))


def run_crm_stock_swap_queued(order_id, progress_callback=None):
    """Read the original quote and email the saved swaps for this order only."""
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    if not normalized_order_id:
        return False, "Open a CRM order with a valid 7-digit order number first.", {}
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress.", {}
    try:
        if callable(progress_callback):
            progress_callback("stock_swap", f"Reading the saved stock swaps for order {normalized_order_id}.")
        return _report_salesforce_email_result(*_run_script(
            CRM_STOCK_SWAP_SCRIPT, ["--order-id", normalized_order_id, "--real"],
            "Stock Swap", timeout=900, require_result=True))
    finally:
        crm_lock.release()


CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS["stock_swap"] = {
    "label": "Stock Swap",
    "task_type": "crm.stock_swap",
    "status_fn": get_crm_extension_order_status_payload,
    "structured_request": True,
    "request_validator": lambda _data: {},
    "task_arguments": lambda order_id, _reason="", request_data=None: {"order_id": order_id, "dry_run": False},
    "runner": lambda order_id, _reason="", request_data=None, progress_callback=None: run_crm_stock_swap_queued(
        order_id, progress_callback=progress_callback),
}


def _normalize_stock_issue_reachout_request(data):
    from workers.crm_stock_issue_reachout import normalize_request, render_preview

    order_id = _normalize_crm_single_order_id(data.get("order_id"))
    request_data = normalize_request(data)
    preview = render_preview(order_id, request_data)
    supplied = data.get("preview_id")
    if (len(request_data["issues"]) > 1 or supplied is not None) and preview["preview_id"] != supplied:
        raise ValueError("Review the current email preview before queueing this stock reachout.")
    return {**request_data, "preview_id": preview["preview_id"]}


def _run_stock_issue_reachout_worker(order_id, *, request_data=None, profile=None):
    root = Path(result_file("stock_issue_reachout.json")).parent
    with TemporaryDirectory(prefix="stock-reachout-", dir=root) as folder:
        directory = Path(folder)
        result_path = str(directory / "result.json")
        status_path = str(directory / "status.json")
        args = ["--order-id", order_id]
        task_id = None
        if request_data is None:
            args.append("--scan")
        else:
            request_path = directory / "request.json"
            request_path.write_text(json.dumps(request_data), encoding="utf-8")
            args.extend(["--request-file", str(request_path)])
            with automation_queue_lock:
                task = next((task for task in automation_queue_tasks
                             if task.get("id") == automation_queue_current_task_id
                             and task.get("task_type") == "crm.stock_issue_reachout"
                             and _automation_queue_order_id(task) == order_id), None)
                if task:
                    task_id = task["id"]
                    task["worker_status_file"] = status_path
        environment = {"AUTOMATION_RESULT_FILE": result_path}
        if profile:
            environment["COPYRIGHT_CANCEL_PROFILE_DIR"] = profile
        return _run_script(CRM_STOCK_ISSUE_REACHOUT_SCRIPT, args,
                           "Stock Swap Scan" if request_data is None else "Stock Issue Reachout",
                           timeout=150 if request_data is None else 900, require_result=True,
                           result_path=result_path, status_path=status_path,
                           env_overrides=environment, task_id=task_id)


def run_crm_stock_issue_reachout_queued(order_id, request_data, progress_callback=None):
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress.", {}
    try:
        if callable(progress_callback):
            progress_callback("stock_issue_reachout", f"Verifying the selected issues for order {order_id}.")
        return _report_salesforce_email_result(*_run_stock_issue_reachout_worker(
            order_id, request_data=request_data))
    finally:
        crm_lock.release()


CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS["stock_issue_reachout"] = {
    "label": "Stock Issue Reachout",
    "task_type": "crm.stock_issue_reachout",
    "status_fn": get_crm_extension_order_status_payload,
    "structured_request": True,
    "request_validator": _normalize_stock_issue_reachout_request,
    "task_arguments": lambda order_id, _reason="", request_data=None: {
        "order_id": order_id, "dry_run": False, **(request_data or {}),
    },
    "runner": lambda order_id, _reason="", request_data=None, progress_callback=None:
        run_crm_stock_issue_reachout_queued(order_id, request_data, progress_callback),
}


_stock_swap_scan_lock = threading.Lock()
_stock_swap_scan = {}


def _scan_stock_swaps_for_extension(order_id):
    try:
        from workers import crm_stock_swap
        from workers.crm_validate_address import _clone_profile_for_worker

        base = resolve_existing_automation_profile_path(crm_stock_swap.shared._profile_path())
        _root, profile = _clone_profile_for_worker(base, "stock_swap_scan", worker_slot=1, pool_name="stock_swap_scan")
        ok, message, payload = _run_stock_issue_reachout_worker(order_id, profile=profile)
        response = {"success": ok, "message": message, "swaps": payload.get("swaps", [])}
    except Exception as exc:
        response = {"success": False, "message": str(exc)}
    with _stock_swap_scan_lock:
        _stock_swap_scan.update(response, pending=False, finished=time.monotonic())


def _stock_swap_scan_response(order_id, scan_id):
    with _stock_swap_scan_lock:
        if scan_id is not None:
            if (_stock_swap_scan.get("order_id") != order_id or _stock_swap_scan.get("scan_id") != scan_id
                    or time.monotonic() - _stock_swap_scan.get("finished", time.monotonic()) > 180):
                return {"success": False, "message": "This Stock Swap scan expired. Scan the order again."}
        elif _stock_swap_scan.get("pending"):
            if _stock_swap_scan["order_id"] != order_id:
                return {"success": False, "message": "A Stock Swap scan is running for another order. Try again shortly."}
        else:
            _stock_swap_scan.clear()
            _stock_swap_scan.update(order_id=order_id, scan_id=uuid.uuid4().hex, pending=True, success=True)
            threading.Thread(target=_scan_stock_swaps_for_extension, args=(order_id,), daemon=True).start()
        return {key: value for key, value in _stock_swap_scan.items() if key != "finished"}


def _normalize_stock_issue_item_request(data):
    from workers.crm_stock_issue_item import normalize_request

    payload = data if isinstance(data, dict) else {}
    return normalize_request(payload.get("product"), payload.get("products"))


def run_crm_stock_issue_item_queued(order_id, product, products, progress_callback=None):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    if not normalized_order_id:
        return False, "Open a CRM order with a valid 7-digit order number first.", {}
    request = _normalize_stock_issue_item_request({"product": product, "products": products})
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress.", {}
    try:
        if callable(progress_callback):
            progress_callback("stock_issue_item", f"Verifying the selected stock for order {normalized_order_id}.")
        return _report_salesforce_email_result(*_run_script(
            CRM_STOCK_ISSUE_ITEM_SCRIPT,
            ["--order-id", normalized_order_id, "--request-json", json.dumps(request), "--real"],
            "Stock Issue - Suggest Different Item", timeout=900, require_result=True))
    finally:
        crm_lock.release()


CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS["stock_issue_item"] = {
    "label": "Stock Issue - Suggest Different Item",
    "task_type": "crm.stock_issue_item",
    "status_fn": get_crm_extension_order_status_payload,
    "structured_request": True,
    "request_validator": _normalize_stock_issue_item_request,
    "task_arguments": lambda order_id, _reason="", request_data=None: {
        "order_id": order_id,
        "product": (request_data or {}).get("product"),
        "products": (request_data or {}).get("products"),
        "dry_run": False,
    },
    "runner": lambda order_id, _reason="", request_data=None, progress_callback=None: run_crm_stock_issue_item_queued(
        order_id, (request_data or {}).get("product"), (request_data or {}).get("products"),
        progress_callback=progress_callback),
}


def _normalize_stock_issue_item_sizes_request(data):
    request = _normalize_stock_issue_item_request(data)
    if any("affected_sizes" not in row or "replacement_product" not in row for row in request["products"]):
        raise ValueError("Choose affected sizes and a replacement for every selected item before queueing.")
    return request


# A distinct request key makes older apps reject size selections instead of silently dropping them.
CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS["stock_issue_item_sizes"] = {
    **CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS["stock_issue_item"],
    "request_validator": _normalize_stock_issue_item_sizes_request,
}


def run_crm_stock_issue_extension_queued(order_id, days, products, progress_callback=None):
    """Run the dedicated Stock Issue Extension workflow for one CRM order."""
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    if not normalized_order_id:
        return False, "Open a CRM order with a valid 7-digit order number first.", {}
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress.", {}
    try:
        from workers.crm_stock_issue_extension import run_stock_issue_extension_order

        result = run_stock_issue_extension_order(
            normalized_order_id,
            days,
            products,
            dry_run=False,
            progress_callback=progress_callback,
        )
        return _report_salesforce_email_result(*result)
    finally:
        crm_lock.release()


CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS["stock_issue_extension"] = {
    "label": "Stock Issue - Extension Required",
    "task_type": "crm.stock_issue_extension",
    "status_fn": get_crm_extension_order_status_payload,
    "structured_request": True,
    "request_validator": _normalize_stock_issue_extension_request,
    "task_arguments": lambda order_id, _reason="", request_data=None: {
        "order_id": order_id,
        "days": int((request_data or {}).get("days") or 0),
        "products": list((request_data or {}).get("products") or []),
        "dry_run": False,
    },
    "runner": lambda order_id, _reason="", request_data=None, progress_callback=None: run_crm_stock_issue_extension_queued(
        order_id,
        (request_data or {}).get("days"),
        (request_data or {}).get("products"),
        progress_callback=progress_callback,
    ),
}


def _normalize_sleeve_prints_request(data):
    from workers.crm_sleeve_prints import normalize_request

    payload = data if isinstance(data, dict) else {}
    return normalize_request(
        payload.get("sleeves"),
        payload.get("ink_price"),
        payload.get("embroidery_price"),
        payload.get("reverse_price"),
    )


def run_crm_sleeve_prints_queued(order_id, sleeves, ink_price=None, embroidery_price=None, progress_callback=None, reverse_price=None):
    """Run the dedicated Extra Print Areas workflow for one CRM order."""
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    if not normalized_order_id:
        return False, "Open a CRM order with a valid 7-digit order number first.", {}
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress.", {}
    try:
        from workers.crm_sleeve_prints import run_sleeve_prints_order

        result = run_sleeve_prints_order(
            normalized_order_id,
            sleeves,
            ink_price,
            embroidery_price,
            reverse_price=reverse_price,
            dry_run=False,
            progress_callback=progress_callback,
        )
        return _report_salesforce_email_result(*result)
    finally:
        crm_lock.release()


CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS["sleeve_prints"] = {
    "label": "Extra Print Areas",
    "task_type": "crm.sleeve_prints",
    "status_fn": get_crm_extension_order_status_payload,
    "structured_request": True,
    "request_validator": _normalize_sleeve_prints_request,
    "task_arguments": lambda order_id, _reason="", request_data=None: {
        "order_id": order_id,
        "sleeves": list((request_data or {}).get("sleeves") or []),
        "ink_price": (request_data or {}).get("ink_price"),
        "embroidery_price": (request_data or {}).get("embroidery_price"),
        "reverse_price": (request_data or {}).get("reverse_price"),
        "dry_run": False,
    },
    "runner": lambda order_id, _reason="", request_data=None, progress_callback=None: run_crm_sleeve_prints_queued(
        order_id,
        (request_data or {}).get("sleeves"),
        (request_data or {}).get("ink_price"),
        (request_data or {}).get("embroidery_price"),
        progress_callback=progress_callback,
        reverse_price=(request_data or {}).get("reverse_price"),
    ),
}


def _normalize_stock_issue_color_request(data):
    from workers.crm_stock_issue_color import normalize_request

    payload = data if isinstance(data, dict) else {}
    return normalize_request(payload.get("colors"), payload.get("products"))


def run_crm_stock_issue_color_queued(order_id, colors, products, progress_callback=None):
    """Run Suggest Different Color for one CRM order."""
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    if not normalized_order_id:
        return False, "Open a CRM order with a valid 7-digit order number first.", {}
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress.", {}
    try:
        from workers.crm_stock_issue_color import run_stock_issue_color_order

        result = run_stock_issue_color_order(
            normalized_order_id,
            colors,
            products,
            dry_run=False,
            progress_callback=progress_callback,
        )
        return _report_salesforce_email_result(*result)
    finally:
        crm_lock.release()


CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS["stock_issue_color"] = {
    "label": "Stock Issue - Suggest Different Color",
    "task_type": "crm.stock_issue_color",
    "status_fn": get_crm_extension_order_status_payload,
    "structured_request": True,
    "request_validator": _normalize_stock_issue_color_request,
    "task_arguments": lambda order_id, _reason="", request_data=None: {
        "order_id": order_id,
        "colors": list((request_data or {}).get("colors") or []),
        "products": list((request_data or {}).get("products") or []),
        "dry_run": False,
    },
    "runner": lambda order_id, _reason="", request_data=None, progress_callback=None: run_crm_stock_issue_color_queued(
        order_id,
        (request_data or {}).get("colors"),
        (request_data or {}).get("products"),
        progress_callback=progress_callback,
    ),
}


def _normalize_stock_issue_size_request(data):
    from workers.crm_stock_issue_size import normalize_request

    payload = data if isinstance(data, dict) else {}
    return normalize_request(payload.get("sizes"), payload.get("products"))


def run_crm_stock_issue_size_queued(order_id, sizes, products, progress_callback=None):
    """Run Suggest Different Size for one CRM order."""
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    if not normalized_order_id:
        return False, "Open a CRM order with a valid 7-digit order number first.", {}
    if not crm_lock.acquire(blocking=False):
        return False, "A CRM automation run is already in progress.", {}
    try:
        from workers.crm_stock_issue_size import run_stock_issue_size_order

        result = run_stock_issue_size_order(
            normalized_order_id,
            sizes,
            products,
            dry_run=False,
            progress_callback=progress_callback,
        )
        return _report_salesforce_email_result(*result)
    finally:
        crm_lock.release()


CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS["stock_issue_size"] = {
    "label": "Stock Issue - Suggest Different Size",
    "task_type": "crm.stock_issue_size",
    "status_fn": get_crm_extension_order_status_payload,
    "structured_request": True,
    "request_validator": _normalize_stock_issue_size_request,
    "task_arguments": lambda order_id, _reason="", request_data=None: {
        "order_id": order_id,
        "sizes": list((request_data or {}).get("sizes") or []),
        "products": list((request_data or {}).get("products") or []),
        "dry_run": False,
    },
    "runner": lambda order_id, _reason="", request_data=None, progress_callback=None: run_crm_stock_issue_size_queued(
        order_id,
        (request_data or {}).get("sizes"),
        (request_data or {}).get("products"),
        progress_callback=progress_callback,
    ),
}


for _process_key, _process_automation in CRM_EXTENSION_SHEET_SCANNER_ORDER_AUTOMATIONS.items():
    CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS[_process_key] = {
        "label": _process_automation["label"],
        "task_type": "crm.sheet_scanner_order",
        "status_fn": get_crm_mass_emailer_status_payload,
        "requires_reason": _process_automation["requires_reason"],
        "task_arguments": lambda order_id, reason="", process_key=_process_key: {
            "order_id": order_id,
            "process": process_key,
            "reason": str(reason or "").strip(),
        },
        "runner": lambda order_id, reason="", process_key=_process_key: run_crm_sheet_scanner_order_queued(
            order_id, process_key, reason
        ),
    }


def _normalize_embroidery_reachout_request(data, process):
    from workers.complicated_emb import normalize_print_designs
    from workers.oversize_emb import normalize_designs, normalize_print_method
    data = data or {}
    normalize_selection = normalize_designs if process == "oversize_emb_to_hdd" else normalize_print_designs
    selection = {"designs": normalize_selection(data.get("designs"))}
    if "print_method" in data:
        selection["print_method"] = normalize_print_method(data["print_method"])
    return selection


def _normalize_copyright_cancel_request(data):
    from workers.copyright_cancel_designs import normalize_selection
    selection = normalize_selection((data or {}).get("designs"))
    if selection["order_id"] != _normalize_crm_single_order_id((data or {}).get("order_id")):
        raise ValueError("The copyright scan belongs to another order. Refresh this order and scan again.")
    return {"designs": selection}


CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS["copyright_cancel"].update({
    "structured_request": True,
    "request_validator": _normalize_copyright_cancel_request,
    "task_arguments": lambda order_id, reason="", request_data=None: {
        "order_id": order_id, "process": "copyright_cancel", "reason": str(reason or "").strip(),
        "designs": (request_data or {}).get("designs"),
    },
    "runner": lambda order_id, reason="", request_data=None, progress_callback=None: run_crm_sheet_scanner_order_queued(
        order_id, "copyright_cancel", reason, designs=(request_data or {}).get("designs"),
    ),
})


_EMBROIDERY_REACHOUT_PROCESSES = ("complicated_emb_to_hdd", "complicated_emb_feedback", "oversize_emb_to_hdd")

for _emb_key in _EMBROIDERY_REACHOUT_PROCESSES:
    CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS[_emb_key].update({
        "structured_request": True,
        "request_validator": lambda data, process_key=_emb_key: _normalize_embroidery_reachout_request(data, process_key),
        "task_arguments": lambda order_id, reason="", request_data=None, process_key=_emb_key: {
            "order_id": order_id, "process": process_key, "reason": str(reason or "").strip(),
            "designs": (request_data or {}).get("designs"),
            **({"print_method": request_data["print_method"]} if "print_method" in (request_data or {}) else {}),
        },
        "runner": lambda order_id, reason="", request_data=None, progress_callback=None, process_key=_emb_key: run_crm_sheet_scanner_order_queued(
            order_id, process_key, reason, designs=(request_data or {}).get("designs"),
            **({"print_method": request_data["print_method"]} if "print_method" in (request_data or {}) else {}),
        ),
    })


def run_crm_extension_manual_order_run_queued(order_id, automation_key, reason="", request_data=None):
    """Run one extension-triggered manual action while exposing its shared UI state."""
    automation_key = str(automation_key or "").strip().lower()
    automation = CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS[automation_key]
    label = automation["label"]
    started_at = datetime.now().isoformat()
    ok = False
    message = f"{label} did not run."
    result_payload = {}

    def publish_progress(stage, progress_message):
        with crm_extension_order_runtime_lock:
            crm_extension_order_runtime["currentStep"] = str(stage or automation_key)
            crm_extension_order_runtime["lastMessage"] = str(progress_message or f"Running {label}.")
    try:
        with crm_extension_order_runtime_lock:
            crm_extension_order_runtime.update(
                {
                    "queued": False,
                    "running": True,
                    "startedAt": started_at,
                    "completedAt": None,
                    "orderId": order_id,
                    "runKind": "manual",
                    "currentStep": automation_key,
                    "lastMessage": f"Running {label} for order {order_id}.",
                    "lastSuccess": None,
                    "steps": [],
                }
            )
        if automation.get("structured_request"):
            runner_result = automation["runner"](
                order_id,
                reason,
                request_data,
                progress_callback=publish_progress,
            )
        else:
            runner_result = automation["runner"](order_id, reason)
        if isinstance(runner_result, tuple) and len(runner_result) >= 3:
            ok, message, result_payload = runner_result[:3]
        else:
            ok, message = runner_result
        return ok, message
    except Exception as exc:
        logger.exception("Extension manual CRM action failed")
        message = f"{label} failed unexpectedly: {type(exc).__name__}: {exc}"
        return False, message
    finally:
        with crm_extension_order_runtime_lock:
            crm_extension_order_runtime.update(
                {
                    "queued": False,
                    "running": False,
                    "orderId": order_id,
                    "runKind": "manual",
                    "completedAt": datetime.now().isoformat(),
                    "currentStep": None,
                    "lastMessage": str(message),
                    "lastSuccess": bool(ok),
                    "steps": [_crm_extension_order_stage(automation_key, label, ok, message)],
                    "payload": result_payload if isinstance(result_payload, dict) else {},
                }
            )
        with automation_queue_lock:
            for task in automation_queue_tasks:
                if task.get("id") == automation_queue_current_task_id and _automation_queue_order_id(task) == order_id:
                    task["worker_result_payload"] = result_payload if isinstance(result_payload, dict) else {}
                    break


def queue_crm_extension_manual_order_run(order_id, automation_key, reason="", request_payload=None):
    normalized_order_id = _normalize_crm_single_order_id(order_id)
    if not normalized_order_id:
        return False, "Open a CRM order with a valid 7-digit order number first.", None
    automation = CRM_EXTENSION_MANUAL_ORDER_AUTOMATIONS.get(str(automation_key or "").strip().lower())
    if not automation:
        return False, "Choose a supported manual automation.", None

    label = automation["label"]
    automation_key = str(automation_key or "").strip().lower()
    clean_reason = str(reason or "").strip()
    if automation.get("requires_reason") and not clean_reason:
        return False, f"{label} requires a reason before it can be queued.", None
    request_data = None
    if automation.get("structured_request"):
        try:
            request_data = automation["request_validator"](request_payload)
        except Exception as exc:
            return False, str(exc), None
    with crm_extension_order_runtime_lock:
        crm_extension_order_runtime.update(
            {
                "queued": True,
                "running": False,
                "startedAt": None,
                "completedAt": None,
                "orderId": normalized_order_id,
                "runKind": "manual",
                "currentStep": automation_key,
                "lastMessage": f"{label} for order {normalized_order_id} is waiting in the Automation queue.",
                "lastSuccess": None,
                "steps": [],
                "payload": {},
            }
        )
    if automation.get("structured_request"):
        task_arguments = automation["task_arguments"](normalized_order_id, clean_reason, request_data)
    else:
        task_arguments = automation["task_arguments"](normalized_order_id, clean_reason)
    ok, message, task = enqueue_automation(
        f"{label} Order {normalized_order_id}",
        "Processing",
        lambda: run_crm_extension_manual_order_run_queued(
            normalized_order_id,
            automation_key,
            clean_reason,
            request_data,
        ),
        details=f"Single CRM order {normalized_order_id}",
        status_fn=get_crm_extension_order_status_payload,
        task_type=automation["task_type"],
        task_arguments=task_arguments,
        execution_descriptor={
            "kind": "crm.extension_manual",
            "arguments": {
                "order_id": normalized_order_id,
                "automation_key": automation_key,
                "reason": clean_reason,
                "request_data": request_data,
            },
        },
    )
    if not ok:
        with crm_extension_order_runtime_lock:
            crm_extension_order_runtime["queued"] = False
            crm_extension_order_runtime["currentStep"] = None
            crm_extension_order_runtime["lastMessage"] = str(message)
            crm_extension_order_runtime["lastSuccess"] = False
    return ok, message, task


def _continue_work_after_paycom_ip_block(action, message):
    notify_user("Paycom IP Address Blocked", f"{message} Continuing with Slack.")
    slack_ok, slack_msg = _run_slack_action_with_retry(action, retries=1, delay_seconds=3)
    slack_result = "Slack completed" if slack_ok else "Slack failed"
    return False, f"{message} {slack_result}: {slack_msg}"


def run_work(action, automatic=False, expected_clock_in_at=None):
    from paycom_access import is_paycom_ip_block

    mode = "automatic" if automatic else "manual"
    automation_name = f"work.{action}.{mode}"

    def _finish(ok, msg):
        _audit_result(automation_name, ok, msg)
        return ok, msg

    if action not in ("in", "out"):
        return _finish(False, "Invalid action argument.")
    if not clock_lock.acquire(blocking=False):
        return _finish(False, "Another operation is already running.")

    paycom_punch_recorded = False
    try:
        now = datetime.now()
        sync_note = None

        with state_lock:
            state = load_work_state(now)
            active_shift = state.get("active_shift")
            total_paid = _safe_float(state.get("total_paid_hours"))

        if expected_clock_in_at is not None:
            if action != "out" or (active_shift or {}).get("clock_in_at") != expected_clock_in_at:
                return _finish(False, "Scheduled hours target skipped: the original shift is no longer active.")
            allowed, reason = _active_shift_open_status(state, active_shift, now=now)
            if not allowed:
                return _finish(False, reason)

        if action == "in":
            if active_shift:
                return _finish(False, "Work clock-in rejected: an active shift already exists.")

            # If a previous Paycom sync already shows an open shift today, import it first.
            inferred_from_existing = False
            inferred_existing_note = ""
            with state_lock:
                state = load_work_state(now)
                inferred_from_existing, inferred_existing_note = _infer_active_shift_from_paycom_rows(state, now)
                if inferred_from_existing:
                    save_work_state(state)
                    refresh_tray_status_from_state(state)
            if inferred_from_existing:
                schedule_note = ""
                if WORK_CLOCK_CAPPED:
                    sch_ok, sch_msg = ensure_auto_clock_out_schedule_if_needed(force_recompute=True)
                    schedule_note = sch_msg if sch_ok else sch_msg
                with state_lock:
                    st_after = load_work_state()
                    active_after = st_after.get("active_shift") or {}
                    auto_iso = active_after.get("auto_clock_out_at")
                auto_txt = ""
                if auto_iso:
                    try:
                        auto_txt = f" Auto clock-out: {_format_time(datetime.fromisoformat(auto_iso))}."
                    except ValueError:
                        pass
                return _finish(True, (
                    f"{inferred_existing_note} Imported as active shift to avoid duplicate Paycom clock-in."
                    f" {schedule_note}{auto_txt}"
                ).strip())

            if WORK_CLOCK_SYNC_FROM_PAYCOM and WORK_CLOCK_SYNC_BEFORE_CLOCK_IN:
                s_ok, s_msg, s_hours, s_day_rows = sync_week_hours_from_paycom("clock-in")
                inferred_active_from_sync = False
                inferred_note = ""
                with state_lock:
                    state = load_work_state()
                    _record_sync_result(state, s_ok, s_msg, s_hours if s_ok else None)
                    merged_days = _merge_paycom_day_rows_into_state(state, s_day_rows) if s_ok else 0
                    if s_ok:
                        inferred_active_from_sync, inferred_note = _infer_active_shift_from_paycom_rows(state, now)
                    save_work_state(state)
                    total_paid = _safe_float(state.get("total_paid_hours"))
                if s_ok:
                    pto_days = _count_paycom_possible_pto_days(s_day_rows)
                    sync_note = f"Paycom sync before clock-in: week is {s_hours:.2f}h ({merged_days} daily rows)."
                    if pto_days:
                        sync_note += f" Possible PTO/paid leave rows detected: {pto_days}."
                else:
                    sync_note = f"Paycom sync before clock-in failed: {s_msg} Using local total {total_paid:.2f}h."

                if inferred_active_from_sync:
                    schedule_note = ""
                    if WORK_CLOCK_CAPPED:
                        sch_ok, sch_msg = ensure_auto_clock_out_schedule_if_needed(force_recompute=True)
                        schedule_note = sch_msg if sch_ok else sch_msg
                    with state_lock:
                        st_after = load_work_state()
                        active_after = st_after.get("active_shift") or {}
                        auto_iso = active_after.get("auto_clock_out_at")
                    auto_txt = ""
                    if auto_iso:
                        try:
                            auto_txt = f" Auto clock-out: {_format_time(datetime.fromisoformat(auto_iso))}."
                        except ValueError:
                            pass
                    msg = (
                        f"{inferred_note} Imported as active shift to avoid duplicate Paycom clock-in."
                        f" {schedule_note}{auto_txt}"
                    ).strip()
                    return _finish(True, msg)

            if WORK_CLOCK_CAPPED and total_paid >= WORK_CLOCK_CAP_HOURS:
                return _finish(False, f"Weekly cap already reached ({total_paid:.2f}/{WORK_CLOCK_CAP_HOURS:.2f} hours). Clock-in skipped.")

            c_ok, c_msg = _run_clock_action_with_retry("in", dry_run=False, retries=1, delay_seconds=3)
            if not c_ok:
                if is_paycom_ip_block(c_msg):
                    return _finish(*_continue_work_after_paycom_ip_block("in", c_msg))
                return _finish(False, c_msg)

            paycom_punch_recorded = True
            now = datetime.now()
            auto_out_dt = None
            auto_out_note = ""
            auto_allowed_today = bool(WORK_CLOCK_CAPPED)

            with state_lock:
                state = load_work_state(now)
                total_paid = _safe_float(state.get("total_paid_hours"))
                if auto_allowed_today:
                    auto_out_dt, auto_out_note = _compute_auto_out_for_new_clock_in(total_paid, now)

                day_key = now.date().isoformat()
                day_entry = state.setdefault("days", {}).get(day_key, {})
                day_entry["clock_in_at"] = now.isoformat()
                day_entry["clock_out_at"] = None
                day_entry["break_minutes"] = WORK_CLOCK_BREAK_MINUTES
                day_entry["auto_clock_out_at"] = auto_out_dt.isoformat() if auto_out_dt else None
                day_entry["manual_auto_clock_out"] = False
                day_entry["auto_clock_out_source"] = "auto" if auto_out_dt else None
                state["days"][day_key] = day_entry
                state["active_shift"] = {
                    "date": day_key,
                    "clock_in_at": now.isoformat(),
                    "auto_clock_out_at": auto_out_dt.isoformat() if auto_out_dt else None,
                    "automatic_mode": bool(auto_out_dt),
                    "manual_auto_clock_out": False,
                    "auto_clock_out_source": "auto" if auto_out_dt else None,
                }
                save_work_state(state)

            if auto_out_dt:
                schedule_auto_clock_out(auto_out_dt)
            else:
                cancel_auto_clock_out_timer()
            with state_lock:
                refresh_tray_status_from_state(load_work_state())

            if auto_out_dt:
                at = _format_auto_clock_out_label(auto_out_dt)
                notify_user("Work Clock In", f"Auto clock-out {at}.")
            s_ok, s_msg = _run_slack_action_with_retry("in", retries=1, delay_seconds=3)
            parts = ["Work clock-in completed.", s_msg if s_ok else f"Slack in failed: {s_msg}"]
            if not s_ok:
                parts.append("Paycom punch was recorded. Do not repeat Work In; check Slack, then use Slack In only if needed.")
                notify_user("Work In: Slack failed", "Paycom clock-in completed, but Slack failed. Check the queue result and Slack conversation.")
            return _finish(bool(s_ok), " ".join(parts))

        if automatic and not active_shift:
            cancel_auto_clock_out_timer()
            with state_lock:
                refresh_tray_status_from_state(load_work_state())
            return _finish(False, "Auto clock-out skipped: no active tracked shift found.")

        if automatic:
            with state_lock:
                state = load_work_state(now)
                active_shift = state.get("active_shift") or {}
                allowed, reason = _auto_clock_out_allowed_for_active_shift(active_shift, now=now, state=state)
                if not allowed:
                    _cancel_auto_clock_timer_locked()
                    if not _clear_closed_active_shift_locked(state, now=now):
                        _clear_active_auto_clock_out_locked(state)
                    save_work_state(state)
                    refresh_tray_status_from_state(state)
                    return _finish(False, reason)

        c_ok, c_msg = _run_clock_action_with_retry("out", dry_run=False, retries=1, delay_seconds=3)
        if not c_ok:
            if is_paycom_ip_block(c_msg):
                return _finish(*_continue_work_after_paycom_ip_block("out", c_msg))
            return _finish(False, c_msg)

        paycom_punch_recorded = True
        now = datetime.now()
        paid = 0.0
        gross = 0.0
        did_reset = False

        with state_lock:
            state = load_work_state(now)
            active = state.get("active_shift") or {}
            day_key = active.get("date") or now.date().isoformat()
            day_entry = state.setdefault("days", {}).get(day_key, {})
            clock_in_iso = active.get("clock_in_at") or day_entry.get("clock_in_at")
            clock_in_dt = None
            if clock_in_iso:
                try:
                    clock_in_dt = datetime.fromisoformat(clock_in_iso)
                except ValueError:
                    pass
            if clock_in_dt:
                gross = max(0.0, (now - clock_in_dt).total_seconds() / 3600.0)
                paid = _paid_hours_for_gross_shift(gross)

            prev_paid = _safe_float(day_entry.get("paid_hours", day_entry.get("paycom_hours")), 0.0)
            day_entry["clock_in_at"] = clock_in_iso
            day_entry["clock_out_at"] = now.isoformat()
            day_entry["break_minutes"] = WORK_CLOCK_BREAK_MINUTES
            day_entry["gross_hours"] = round(gross, 2)
            day_entry["paid_hours"] = round(prev_paid + paid, 2)
            if active.get("auto_clock_out_at"):
                day_entry["auto_clock_out_at"] = active.get("auto_clock_out_at")
            state["days"][day_key] = day_entry
            state["total_paid_hours"] = round(max(0.0, _safe_float(state.get("total_paid_hours"), 0.0) - prev_paid + day_entry["paid_hours"]), 2)
            state["active_shift"] = None
            _cancel_auto_clock_timer_locked()

            if WORK_CLOCK_RESET_ON_FRIDAY_CLOCK_OUT and now.weekday() == 4:
                state = _new_work_state(now.date())
                state["last_reset_reason"] = "friday_clock_out"
                state["last_reset_at"] = now.isoformat()
                did_reset = True

            save_work_state(state)
            refresh_tray_status_from_state(state)

        s_ok, s_msg = _run_slack_action_with_retry("out", retries=1, delay_seconds=3)

        if WORK_CLOCK_SYNC_FROM_PAYCOM and WORK_CLOCK_SYNC_AFTER_CLOCK_OUT:
            ps_ok, ps_msg, ps_hours, merged_days, pto_days = _sync_paycom_hours_into_work_state(
                "clock-out",
                update_total_hours=not did_reset,
            )
            if ps_ok:
                sync_note = f"Paycom sync after clock-out: week is {ps_hours:.2f}h ({merged_days} daily rows)."
                if pto_days:
                    sync_note += f" Possible PTO/paid leave rows detected: {pto_days}."
                if did_reset:
                    sync_note += " Weekly tracker stayed reset for the next Sunday cycle."
            else:
                sync_note = f"Paycom sync after clock-out failed: {ps_msg}"

        parts = ["Work clock-out completed.", c_msg, s_msg if s_ok else f"Slack out failed: {s_msg}"]
        if not s_ok:
            parts.append("Paycom punch was recorded. Do not repeat Work Out; check Slack, then use Slack Out only if needed.")
            notify_user("Work Out: Slack failed", "Paycom clock-out completed, but Slack failed. Check the queue result and Slack conversation.")
        if _break_hours_for_gross_shift(gross) > 0:
            break_note = f"includes {WORK_CLOCK_BREAK_MINUTES}m unpaid break deduction"
        else:
            break_note = f"no unpaid break because shift was not over {WORK_CLOCK_BREAK_APPLIES_AFTER_HOURS:g}h"
        parts.append(f"Tracked paid hours for this shift: {paid:.2f} ({break_note}).")
        if sync_note:
            parts.append(sync_note)
        if did_reset:
            parts.append("Weekly hour tracker was reset after Friday clock-out for the next Sunday cycle.")
        if automatic:
            auto_note = f"Automatically clocked out at {_format_time(now)}."
            parts.append(auto_note)
            notify_user("Work Auto Clock-Out", auto_note)
        return _finish(bool(s_ok), " ".join(parts))
    except Exception as e:
        logger.error("Work-%s error: %s", action, e)
        if paycom_punch_recorded:
            message = (
                f"Paycom punch was recorded. Work {action.title()} stopped afterward: {e}. "
                f"Do not repeat Work {action.title()}; review the tracker and Slack conversation before recovery."
            )
            notify_user(f"Work {action.title()}: review needed", message)
            return _finish(False, message)
        return _finish(False, str(e))
    finally:
        clock_lock.release()


def run_work_sync():
    automation_name = "work.sync.manual"

    def _finish(ok, msg):
        _audit_result(automation_name, ok, msg)
        return ok, msg

    if not WORK_CLOCK_SYNC_FROM_PAYCOM:
        return _finish(False, "Manual sync is disabled because WORK_CLOCK_SYNC_FROM_PAYCOM is False.")
    if not clock_lock.acquire(blocking=False):
        return _finish(False, "Another operation is already running.")
    try:
        ok, msg, hours, day_rows = sync_week_hours_from_paycom("manual")
        has_active_shift = False
        inferred_active = False
        inferred_note = ""
        possible_pto_days = _count_paycom_possible_pto_days(day_rows) if ok else 0
        with state_lock:
            state = load_work_state()
            _record_sync_result(state, ok, msg, hours if ok else None)
            merged_days = _merge_paycom_day_rows_into_state(state, day_rows) if ok else 0
            if ok:
                inferred_active, inferred_note = _infer_active_shift_from_paycom_rows(state)
            has_active_shift = bool(state.get("active_shift"))
            save_work_state(state)
            refresh_tray_status_from_state(state)

        if ok:
            schedule_note = ""
            if has_active_shift and WORK_CLOCK_CAPPED:
                sch_ok, sch_msg = ensure_auto_clock_out_schedule_if_needed(force_recompute=True)
                if sch_ok:
                    schedule_note = f" {sch_msg}"
            inferred_note_text = f" {inferred_note}" if inferred_active and inferred_note else ""
            pto_note = f" Possible PTO/paid leave rows detected: {possible_pto_days}." if possible_pto_days else ""
            return _finish(True, (
                f"Manual Paycom sync completed. Week hours: {hours:.2f}. Daily rows: {merged_days}."
                f"{inferred_note_text}{pto_note}{schedule_note}"
            ))
        return _finish(False, f"Manual Paycom sync failed: {msg}")
    except Exception as e:
        logger.error("Work sync error: %s", e)
        return _finish(False, str(e))
    finally:
        clock_lock.release()


def _power_action_label(action):
    lookup = {
        "shutdown": "Shutdown",
        "sleep": "Sleep",
        "restart": "Restart",
    }
    return lookup.get(str(action or "").lower(), "Unknown")


def _format_countdown_hms(total_seconds):
    sec = max(0, int(math.ceil(_safe_float(total_seconds, 0))))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def _clear_power_countdown_locked():
    global power_countdown_timer, power_countdown_state
    if power_countdown_timer:
        power_countdown_timer.cancel()
        power_countdown_timer = None
    power_countdown_state = {
        "action": None,
        "scheduled_at": None,
        "execute_at": None,
        "duration_seconds": 0,
    }


def _power_countdown_payload_locked(now=None):
    if now is None:
        now = datetime.now()
    action = power_countdown_state.get("action")
    scheduled_at = power_countdown_state.get("scheduled_at")
    execute_at = power_countdown_state.get("execute_at")
    duration_seconds = int(max(0, _safe_float(power_countdown_state.get("duration_seconds"), 0)))
    is_active = bool(action and execute_at)
    remaining_seconds = 0
    if is_active:
        remaining_seconds = max(0, int(math.ceil((execute_at - now).total_seconds())))
    action_label = _power_action_label(action)
    status_text = (
        f"{action_label} scheduled in {_format_countdown_hms(remaining_seconds)}."
        if is_active
        else "No active power countdown."
    )
    return {
        "success": True,
        "active": is_active,
        "action": action,
        "action_label": action_label,
        "scheduled_at": scheduled_at.isoformat() if isinstance(scheduled_at, datetime) else None,
        "execute_at": execute_at.isoformat() if isinstance(execute_at, datetime) else None,
        "duration_seconds": duration_seconds,
        "remaining_seconds": remaining_seconds,
        "remaining_text": _format_countdown_hms(remaining_seconds),
        "status_text": status_text,
    }


def get_power_countdown_payload():
    with power_timer_lock:
        return _power_countdown_payload_locked()


def _dispatch_power_action(action):
    action_key = str(action or "").strip().lower()
    if action_key == "shutdown":
        return trigger_pc_shutdown()
    if action_key == "sleep":
        return trigger_pc_sleep()
    if action_key == "restart":
        return trigger_pc_restart()
    return False, f"Unsupported power action: {action}"


def _parse_power_time_token(raw_time):
    text = str(raw_time or "").strip()
    if not text:
        return None
    normalized = text.upper().replace(".", "")
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M%p"):
        try:
            return datetime.strptime(normalized, fmt).time()
        except ValueError:
            continue
    return None


def _resolve_power_schedule_datetime(raw_execute_at=None, raw_date=None, raw_time=None, now=None):
    if now is None:
        now = datetime.now()

    execute_text = str(raw_execute_at or "").strip()
    if execute_text:
        try:
            dt = datetime.fromisoformat(execute_text)
        except ValueError:
            return None, "Invalid execute_at format. Use YYYY-MM-DDTHH:MM."
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt, ""

    parsed_time = _parse_power_time_token(raw_time)
    if parsed_time is None:
        return None, "Provide either delay_seconds/delay_minutes or a valid schedule time."

    date_text = str(raw_date or "").strip()
    if date_text:
        try:
            target_day = datetime.fromisoformat(date_text).date()
        except ValueError:
            return None, "Invalid schedule_date format. Use YYYY-MM-DD."
        dt = datetime.combine(target_day, parsed_time)
        return dt, ""

    dt = datetime.combine(now.date(), parsed_time)
    if dt <= now:
        dt = dt + timedelta(days=1)
    return dt, ""


def schedule_power_at_datetime(action, execute_at):
    if not isinstance(execute_at, datetime):
        return False, "Invalid scheduled datetime."
    now = datetime.now()
    delay_seconds = int(math.ceil((execute_at - now).total_seconds()))
    if delay_seconds < 1:
        return False, "Scheduled time must be in the future."
    ok, msg = schedule_power_countdown(action, delay_seconds)
    if not ok:
        return ok, msg
    payload = get_power_countdown_payload()
    when = execute_at.strftime("%I:%M %p").lstrip("0")
    day = execute_at.strftime("%Y-%m-%d")
    return True, f"{_power_action_label(action)} scheduled for {when} on {day} (in {payload['remaining_text']})."


def _power_countdown_timer_callback():
    global power_countdown_timer, power_countdown_state
    with power_timer_lock:
        action = power_countdown_state.get("action")
        power_countdown_timer = None
        power_countdown_state = {
            "action": None,
            "scheduled_at": None,
            "execute_at": None,
            "duration_seconds": 0,
        }
    _refresh_tray_menu()
    if not action:
        return

    def _queued_power_countdown_action():
        ok, msg = _dispatch_power_action(action)
        label = _power_action_label(action)
        _audit_result(f"pc.countdown.{action}", ok, msg)
        notify_user(f"{label} Countdown {'OK' if ok else 'Failed'}", msg)
        return ok, msg

    enqueue_automation(
        f"{_power_action_label(action)} Countdown Action",
        "System Power",
        _queued_power_countdown_action,
        task_type="system.power",
        task_arguments={"action": action},
    )


def schedule_power_countdown(action, delay_seconds):
    action_key = str(action or "").strip().lower()
    if action_key not in {"shutdown", "sleep", "restart"}:
        return False, "Invalid action. Use shutdown, sleep, or restart."

    seconds = int(math.ceil(_safe_float(delay_seconds, -1)))
    if seconds < 1:
        return False, "Countdown must be at least 1 second."
    if seconds > (7 * 24 * 3600):
        return False, "Countdown is too long. Maximum is 7 days."

    now = datetime.now()
    execute_at = now + timedelta(seconds=seconds)
    with power_timer_lock:
        _clear_power_countdown_locked()
        power_countdown_state["action"] = action_key
        power_countdown_state["scheduled_at"] = now
        power_countdown_state["execute_at"] = execute_at
        power_countdown_state["duration_seconds"] = seconds
        global power_countdown_timer
        power_countdown_timer = threading.Timer(seconds, _power_countdown_timer_callback)
        power_countdown_timer.daemon = True
        power_countdown_timer.start()

    payload = get_power_countdown_payload()
    _refresh_tray_menu()
    msg = (
        f"{_power_action_label(action_key)} scheduled in {payload['remaining_text']} "
        f"(at {execute_at.strftime('%I:%M:%S %p').lstrip('0')})."
    )
    _audit_result("pc.countdown.schedule", True, msg)
    return True, msg


def cancel_power_countdown(audit=True):
    with power_timer_lock:
        action = power_countdown_state.get("action")
        execute_at = power_countdown_state.get("execute_at")
        is_active = bool(action and execute_at)
        _clear_power_countdown_locked()
    _refresh_tray_menu()
    if is_active:
        msg = f"Canceled {_power_action_label(action)} countdown."
    else:
        msg = "No active power countdown to cancel."
    if audit:
        _audit_result("pc.countdown.cancel", True, msg)
    return True, msg


def cancel_scheduled_power_tasks():
    cancel_power_countdown(audit=False)
    canceled = 0
    with automation_queue_condition:
        for task in list(automation_queue_tasks):
            if task.get("status") != "idle" or task.get("category") != "System Power":
                continue
            if task.get("queue_mode") != "scheduled":
                continue
            automation_queue_tasks.remove(task)
            canceled += 1
        if not _persist_automation_queue_locked():
            return False, automation_queue_persistence_error
        automation_queue_condition.notify_all()
    return True, f"Canceled {canceled} scheduled power task{'s' if canceled != 1 else ''}."


def _launch_subprocess_async(cmd, automation_name):
    def worker():
        try:
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode == 0:
                _audit_result(automation_name, True, "System command finished.")
            else:
                details = (result.stderr or result.stdout or "").strip()
                msg = f"System command failed (exit code {result.returncode})."
                if details:
                    msg = f"{msg} {details}"
                _audit_result(automation_name, False, msg)
        except Exception as e:
            _audit_result(automation_name, False, f"System command error: {e}")

    threading.Thread(target=worker, daemon=True).start()


def trigger_pc_shutdown():
    automation_name = "pc.shutdown"
    log_automation_event(automation_name, "STARTED", "Dispatching system command.", source="server.py")
    _launch_subprocess_async(["shutdown", "/s", "/t", "0"], automation_name)
    return True, "PC is shutting down."


def trigger_pc_sleep():
    automation_name = "pc.sleep"
    log_automation_event(automation_name, "STARTED", "Dispatching system command.", source="server.py")
    _launch_subprocess_async(
        [
            "powershell",
            "-Command",
            "Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.Application]::SetSuspendState('Suspend', $false, $false)",
        ],
        automation_name,
    )
    return True, "PC is going to sleep."


def trigger_pc_restart():
    automation_name = "pc.restart"
    log_automation_event(automation_name, "STARTED", "Dispatching system command.", source="server.py")
    _launch_subprocess_async(["shutdown", "/r", "/t", "0"], automation_name)
    return True, "PC is restarting."


def trigger_pc_restart_explorer():
    automation_name = "pc.restart_explorer"
    log_automation_event(automation_name, "STARTED", "Restarting explorer.exe shell.", source="server.py")
    _launch_subprocess_async(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Stop-Process -Name explorer -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2; Start-Process explorer.exe",
        ],
        automation_name,
    )
    return True, "Explorer.exe restart requested."


def run_crm_run_queued(dry_run=False):
    ok, msg = start_crm_run(dry_run=dry_run)
    if not ok:
        return ok, msg
    return _wait_for_status_completion(get_crm_status_payload, msg)


def run_crm_address_run_queued(order_id=None, dry_run=False, action="validate_order", batch_size=None, parallel_workers=None, list_url=None):
    ok, msg = start_crm_address_run(
        order_id=order_id,
        dry_run=dry_run,
        action=action,
        batch_size=batch_size,
        parallel_workers=parallel_workers,
        list_url=list_url,
    )
    if not ok:
        return ok, msg
    return _wait_for_status_completion(get_crm_address_status_payload, msg)


def run_crm_order_goods_run_queued(dry_run=False, batch_size=None, parallel_workers=None, list_url=None, order_id=None):
    ok, msg = start_crm_order_goods_run(
        dry_run=dry_run,
        batch_size=batch_size,
        parallel_workers=parallel_workers,
        list_url=list_url,
        order_id=order_id,
    )
    if not ok:
        return ok, msg
    return _wait_for_status_completion(get_crm_order_goods_status_payload, msg)


crm_reorder_runtime = {}
crm_reorder_runtime_lock = threading.Lock()


def get_crm_reorder_status_payload():
    with crm_reorder_runtime_lock:
        runtime = dict(crm_reorder_runtime)
    return {"running": bool(runtime.get("running")), "runtime": runtime}


def _crm_reorder_waiting_result(order_id):
    return {"order_id": order_id, "success": None, "status": "Waiting", "function_label": "Reorder Stock", "message": "Waiting to reorder.", "purchases": []}


def _crm_reorder_order_result(order_id, ok, message, payload):
    # Retain historical supplier labels/links when retired purchases need review.
    purchases = []
    for group in payload.get("groups") or []:
        if not isinstance(group, dict):
            continue
        confirmation = group.get("confirmation") if isinstance(group.get("confirmation"), dict) else {}
        if group.get("state") != "confirmed" or confirmation.get("po_confirmed") is not True or confirmation.get("po") != order_id:
            continue
        purchases.append({
            "vendor": "S&S Activewear" if group.get("vendor") == "ssactivewear" else "SanMar",
            "reference": str(confirmation.get("order_number") or confirmation.get("web_reference") or ""),
            "url": str(confirmation.get("url") or ""),
        })
    return {
        "order_id": order_id, "success": bool(ok), "status": "Success" if ok else "Failed",
        "function_label": "Reorder Stock", "message": str(message),
        "outcome": str(payload.get("outcome") or ""), "purchases": purchases,
    }


def _crm_reorder_batch_report(rows):
    succeeded = sum(row.get("success") is True for row in rows)
    failed = sum(row.get("success") is False and row.get("status") != "Not run" for row in rows)
    remaining = len(rows) - succeeded - failed
    message = f"Reorder: {succeeded} succeeded; {failed} failed"
    if remaining:
        message += f"; {remaining} waiting or not run"
    return {"success": succeeded == len(rows), "message": message + ".", "order_details": [dict(row) for row in rows]}


def _checkpoint_crm_reorder_batch(task_id, rows, message=None):
    report = _crm_reorder_batch_report(rows)
    with crm_reorder_runtime_lock:
        crm_reorder_runtime.update(payload={"order_results": report["order_details"]}, lastMessage=message or report["message"])
    with automation_queue_condition:
        task = next((task for task in automation_queue_tasks if task.get("id") == task_id and task.get("task_type") == "crm.reorder_batch"), None)
        if task:
            task["result_context"] = {**dict(task.get("result_context") or {}), "report": report}
            return _persist_automation_queue_locked()
    return True


def _run_crm_reorder_worker(order_id, dry_run=False):
    arguments = ["--order-id", order_id]
    if dry_run:
        arguments.append("--dry-run")
    ok, message, payload = _run_script(CRM_REORDER_SCRIPT, arguments, "CRMReorder", timeout=1800, require_result=True)
    if not isinstance(payload, dict):
        ok, message, payload = False, "Reorder worker returned no result.", {}
    return ok, message, payload


def run_crm_reorder_batch_queued(order_ids, dry_run=False, previous_results=None):
    try:
        order_ids = normalize_custom_crm_order_ids(order_ids)
    except ValueError as exc:
        return False, str(exc)
    task_id = automation_queue_current_task_id
    previous = {row.get("order_id"): dict(row) for row in (previous_results or []) if isinstance(row, dict) and row.get("success") is True}
    rows = [previous.get(order_id) or _crm_reorder_waiting_result(order_id) for order_id in order_ids]
    if not crm_lock.acquire(blocking=False):
        rows = [row if row.get("success") is True else _crm_reorder_order_result(row["order_id"], False, "Another CRM automation is running.", {}) for row in rows]
        _checkpoint_crm_reorder_batch(task_id, rows)
        return False, "Another CRM automation is running."
    started_at = time.time()
    try:
        with crm_reorder_runtime_lock:
            crm_reorder_runtime.clear()
            crm_reorder_runtime.update(running=True, startedAt=datetime.now().isoformat())
        for index, order_id in enumerate(order_ids):
            if rows[index].get("success") is True:
                continue
            with automation_queue_condition:
                canceled = any(task.get("id") == task_id and task.get("cancel_requested") for task in automation_queue_tasks)
            if canceled or _automation_stop_requested_since(started_at) or _automation_stop_is_blocking():
                for row in rows[index:]:
                    if row.get("success") is not True:
                        row.update(success=False, status="Not run", message="Batch stopped before this order ran.")
                break
            rows[index].update(status="Running", message="Reordering stock.")
            with crm_reorder_runtime_lock:
                crm_reorder_runtime.update(targetOrderId=order_id)
            if not _checkpoint_crm_reorder_batch(task_id, rows, f"Reordering order {index + 1} of {len(rows)}: {order_id}."):
                return False, automation_queue_persistence_error
            order_started = time.monotonic()
            try:
                ok, message, payload = _run_crm_reorder_worker(order_id, dry_run)
            except Exception as exc:
                ok, message, payload = False, str(exc), {}
            rows[index] = _crm_reorder_order_result(order_id, ok, message, payload)
            rows[index]["duration_seconds"] = round(time.monotonic() - order_started, 2)
            if not _checkpoint_crm_reorder_batch(task_id, rows):
                return False, automation_queue_persistence_error
        report = _crm_reorder_batch_report(rows)
        if not _checkpoint_crm_reorder_batch(task_id, rows):
            return False, automation_queue_persistence_error
        _audit_result("crm.reorder", report["success"], report["message"])
        return report["success"], report["message"]
    finally:
        with crm_reorder_runtime_lock:
            crm_reorder_runtime.update(running=False, completedAt=datetime.now().isoformat())
        crm_lock.release()


def run_crm_reorder_order_queued(order_id, dry_run=False):
    if not re.fullmatch(r"\d{7}", str(order_id)):
        return False, "Reorder requires a seven-digit CRM order number."
    if not crm_lock.acquire(blocking=False):
        return False, "Another CRM automation is running."
    try:
        with crm_reorder_runtime_lock:
            crm_reorder_runtime.clear()
            crm_reorder_runtime.update(running=True, targetOrderId=order_id, startedAt=datetime.now().isoformat())
        ok, message, payload = _run_crm_reorder_worker(order_id, dry_run)
        with crm_reorder_runtime_lock:
            crm_reorder_runtime.update(payload=payload, lastSuccess=bool(ok), lastMessage=message)
        _audit_result("crm.reorder", ok, message)
        return ok, message
    finally:
        with crm_reorder_runtime_lock:
            crm_reorder_runtime.update(running=False, completedAt=datetime.now().isoformat())
        crm_lock.release()


def run_crm_shipping_bypasser_run_queued(dry_run=False, batch_size=None, list_url=None, order_id=None, allow_low_stock_buffer=False):
    ok, msg = start_crm_shipping_bypasser_run(
        dry_run=dry_run,
        batch_size=batch_size,
        list_url=list_url,
        order_id=order_id,
        allow_low_stock_buffer=allow_low_stock_buffer,
    )
    if not ok:
        return ok, msg, {"success": False, "message": msg}
    ok, message, payload = _wait_for_queued_run_result(get_crm_shipping_bypasser_status_payload, msg)
    return ok, message, {
        "success": ok,
        "message": message,
        "order_details": _build_crm_shipping_bypasser_order_results(payload),
    }


def run_crm_push_back_run_queued(dry_run=False, batch_size=None, processing_filter="rush", list_url=None, order_id=None, parallel_workers=None):
    ok, msg = start_crm_push_back_run(
        dry_run=dry_run,
        batch_size=batch_size,
        processing_filter=processing_filter,
        list_url=list_url,
        order_id=order_id,
        parallel_workers=parallel_workers,
    )
    if not ok:
        return ok, msg
    return _wait_for_status_completion(get_crm_push_back_status_payload, msg)


def run_crm_product_separator_run_queued(dry_run=False, list_mode="rush", list_url=None, parallel_workers=None, order_id=None):
    ok, msg = start_crm_product_separator_run(
        dry_run=dry_run,
        list_mode=list_mode,
        list_url=list_url,
        parallel_workers=parallel_workers,
        order_id=order_id,
    )
    if not ok:
        return ok, msg
    return _wait_for_status_completion(get_crm_product_separator_status_payload, msg)


def run_crm_auto_splitter_run_queued(order_target=None, tab_count=None, divisions=None, minimum_tabs=10, dry_run=True, parallel_workers=None):
    ok, msg = start_crm_auto_splitter_run(
        order_target=order_target,
        tab_count=tab_count,
        divisions=divisions,
        minimum_tabs=minimum_tabs,
        dry_run=dry_run,
        parallel_workers=parallel_workers,
    )
    if not ok:
        return ok, msg
    return _wait_for_status_completion(get_crm_auto_splitter_status_payload, msg)


def run_crm_mass_emailer_run_queued(action="process_queue", dry_run=True, limit=None, retry_errors=True, parallel_workers=None):
    ok, msg = start_crm_mass_emailer_run(
        action=action,
        dry_run=dry_run,
        limit=limit,
        retry_errors=retry_errors,
        parallel_workers=parallel_workers,
    )
    if not ok:
        return ok, msg
    return _wait_for_status_completion(get_crm_mass_emailer_status_payload, msg)


def run_crm_processing_run_queued(stock_unlocker_enabled=None, mass_emailer_enabled=None, address_validator_enabled=None, product_separator_enabled=None, auto_splitter_enabled=None, order_goods_enabled=None, shipping_bypasser_enabled=None, push_back_enabled=None, processing_filter=None, retry_plan=None, custom_list_url=None, custom_input_type=None, custom_order_ids=None, rush_contracted_steps=None):
    ok, msg = start_crm_processing_run(
        stock_unlocker_enabled=stock_unlocker_enabled,
        mass_emailer_enabled=mass_emailer_enabled,
        address_validator_enabled=address_validator_enabled,
        product_separator_enabled=product_separator_enabled,
        auto_splitter_enabled=auto_splitter_enabled,
        order_goods_enabled=order_goods_enabled,
        shipping_bypasser_enabled=shipping_bypasser_enabled,
        push_back_enabled=push_back_enabled,
        processing_filter=processing_filter,
        persist_preferences=False,
        retry_plan=retry_plan,
        custom_list_url=custom_list_url,
        custom_input_type=custom_input_type,
        custom_order_ids=custom_order_ids,
        rush_contracted_steps=rush_contracted_steps,
    )
    if not ok:
        return ok, msg
    return _wait_for_status_completion(get_crm_processing_status_payload, msg)


def run_crm_extension_order_run_queued(order_id, shipping_too_expensive=False):
    ok, msg = start_crm_extension_order_run(order_id, shipping_too_expensive=shipping_too_expensive)
    if not ok:
        return ok, msg
    return _wait_for_status_completion(get_crm_extension_order_status_payload, msg)


def _run_system_power_task(action):
    if not get_platform_snapshot().capabilities.get("system_power"):
        return False, "Windows only"
    action = str(action or "").strip().lower()
    cancel_power_countdown(audit=False)
    if action == "restart_explorer":
        return trigger_pc_restart_explorer()
    time.sleep(1)
    return _dispatch_power_action(action)


def _load_config_assignment_keys():
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as config_file:
            src = config_file.read()
        tree = ast.parse(src)
    except Exception:
        return []
    keys = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name.isupper():
                keys.append(name)
    return keys


def _assignment_ranges(source):
    tree = ast.parse(source)
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name.isupper():
                out[name] = (node.lineno, getattr(node, "end_lineno", node.lineno))
    return out


def _field_kind(v):
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return "number"
    if isinstance(v, list):
        return "list"
    return "string"


def _cfg_group(key):
    if key == "PIN" or key.startswith("PAYCOM_"):
        return "paycom"
    if key.startswith("SLACK_"):
        return "slack"
    if key.startswith("WORK_"):
        return "work"
    if key.startswith("CRM_"):
        return "crm"
    return "other"


def _coerce_value(raw, expected):
    if isinstance(expected, bool):
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str):
            s = raw.strip().lower()
            if s in ("1", "true", "yes", "on"):
                return True
            if s in ("0", "false", "no", "off"):
                return False
        raise ValueError("Expected boolean value")

    if isinstance(expected, int) and not isinstance(expected, bool):
        return int(raw)
    if isinstance(expected, float):
        return float(raw)
    if isinstance(expected, list):
        if isinstance(raw, list):
            return [str(x) for x in raw]
        if isinstance(raw, str):
            t = raw.strip()
            if not t:
                return []
            if t.startswith("["):
                parsed = json.loads(t)
                if not isinstance(parsed, list):
                    raise ValueError("Expected JSON list")
                return [str(x) for x in parsed]
            return [x.strip() for x in t.splitlines() if x.strip()]
        raise ValueError("Expected list value")

    return str(raw)


def _format_python_literal(v):
    if isinstance(v, str):
        return json.dumps(v)
    if isinstance(v, bool):
        return "True" if v else "False"
    if v is None:
        return "None"
    return repr(v)


def get_config_ui_payload():
    groups = {"paycom": [], "slack": [], "work": [], "crm": [], "other": []}
    with config_lock:
        importlib.reload(config_module)
        _apply_runtime_config_from_module()
        for key in dict.fromkeys([*_load_config_assignment_keys(), *CRM_LINK_SETTING_KEYS]):
            if hasattr(config_module, key) or key in CRM_LINK_SETTING_KEYS:
                val = getattr(config_module, key, "")
                groups[_cfg_group(key)].append({"key": key, "type": _field_kind(val), "value": val})
    return {"success": True, "groups": groups}


def update_config_values(updates):
    if not isinstance(updates, dict) or not updates:
        return False, "No config values provided."

    with config_lock:
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as config_file:
            src = config_file.read()
        keys = _load_config_assignment_keys()
        allowed = set(keys).union(CRM_LINK_SETTING_KEYS)
        bad = [k for k in updates if k not in allowed]
        if bad:
            return False, f"Invalid config keys: {', '.join(sorted(bad))}"

        importlib.reload(config_module)
        current = {k: getattr(config_module, k) for k in keys if hasattr(config_module, k)}
        current.update({k: getattr(config_module, k, "") for k in CRM_LINK_SETTING_KEYS})
        parsed = {}
        for k, raw in updates.items():
            if k in current:
                try:
                    parsed[k] = _coerce_value(raw, current[k])
                except Exception as e:
                    return False, f"Invalid value for {k}: {e}"

        lines = src.splitlines()
        ranges = _assignment_ranges(src)
        repl = []
        for k, v in parsed.items():
            line = f"{k} = {_format_python_literal(v)}"
            if k in ranges:
                s, e = ranges[k]
                repl.append((s, e, line))
            elif v != current[k]:
                repl.append((len(lines) + 1, len(lines), line))
        repl.sort(key=lambda x: x[0], reverse=True)
        for s, e, line in repl:
            if s <= len(lines):
                lines[s - 1:e] = [line]
            else:
                lines.append(line)

        new_src = "\n".join(lines) + "\n"
        backup = src
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                f.write(new_src)
            importlib.reload(config_module)
            _apply_runtime_config_from_module()
        except Exception as e:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                f.write(backup)
            importlib.reload(config_module)
            _apply_runtime_config_from_module()
            return False, f"Failed to save config: {e}"

    cancel_auto_clock_out_timer()
    restore_auto_clock_out_timer_from_state()
    return True, "Settings saved successfully."


def _run_async_with_notification(title, fn):
    def worker():
        ok, msg = fn()
        notify_user(f"{title} {'OK' if ok else 'Failed'}", msg)

    threading.Thread(target=worker, daemon=True).start()


def initialize_app_security():
    global app_security_config, app_security_initialization_error
    if app.secret_key and (not APP_PIN_REQUIRED or app_security_config is not None):
        return app_security_config
    if not APP_PIN_REQUIRED:
        app.secret_key = secrets.token_hex(32)
        return None
    try:
        app_security_config = load_app_security()
        app.secret_key = app_security_config.session_secret
        app_security_initialization_error = None
    except Exception as exc:
        app_security_initialization_error = str(exc)
        app.secret_key = secrets.token_hex(32)
        logger.error("App PIN access is fail-closed: %s", exc)
    return app_security_config


def _login_client_key():
    forwarded = str(request.headers.get("X-Forwarded-For") or "").split(",", 1)[0].strip()
    return forwarded or str(request.remote_addr or "unknown")


def _login_retry_after(client_key):
    now = time.monotonic()
    with app_login_lock:
        attempts = [stamp for stamp in app_login_attempts.get(client_key, []) if now - stamp < 300]
        app_login_attempts[client_key] = attempts
        if len(attempts) < 5:
            return 0
        return max(1, int(60 - (now - attempts[-1])))


def _version_lock_allows_request(path):
    safe_paths = {
        "/api/auth/login",
        "/api/auth/logout",
        "/api/app/update",
        "/automation/force-stop",
        "/api/queue/cancel-all",
        "/api/queue/clear-finished",
        "/pc/cancel-schedule",
        "/work/cancel-schedule",
        "/slack/lunch/cancel",
    }
    normalized = str(path or "").rstrip("/") or "/"
    if normalized.startswith("/api/clipboard/peer/"):
        return True
    if normalized in safe_paths:
        return True
    return normalized.startswith("/api/queue/") and normalized.endswith("/cancel")


@app.before_request
def enforce_app_access_security():
    home_automation_request = _is_home_automation_request()
    route_is_action = bool(request.url_rule and "POST" in request.url_rule.methods)
    mutating_request = request.method in {"POST", "PUT", "PATCH", "DELETE"} or (
        home_automation_request and route_is_action
    )
    if mutating_request and not _version_lock_allows_request(request.path):
        version_block = _automation_version_block_reason()
        if version_block:
            return jsonify(
                {
                    "success": False,
                    "message": f"Automation locked until update: {version_block}",
                    "update_required": True,
                }
            ), 409
    if home_automation_request:
        g.home_automation_request = True
        g.home_automation_source = _home_automation_request_source()
        # Machine calls keep their existing action URLs. Browser traffic still
        # requires the app PIN and CSRF token below.
        return None
    # These machine-to-machine endpoints use timestamped HMAC authentication
    # inside their route handlers instead of a browser session and CSRF token.
    if request.path.startswith("/api/clipboard/peer/"):
        return None
    if not APP_PIN_REQUIRED:
        return None
    initialize_app_security()
    public_paths = {
        "/health",
        "/login",
        "/api/auth/login",
        "/api/auth/status",
        "/api/extension/bridge/status",
        "/api/extension/bridge/process-order",
        "/api/extension/bridge/process-order/status",
        "/api/extension/bridge/process-order/manual",
        "/api/extension/bridge/process-order/manual/copyright-designs",
        "/api/extension/bridge/process-order/manual/embroidery-print-method",
        "/api/extension/bridge/process-order/manual/stock-issue",
    }
    if request.path in public_paths:
        return None
    if app_security_config is None:
        message = app_security_initialization_error or "App PIN security is not configured."
        return jsonify({"success": False, "message": message}), 503
    if not session.get("app_authenticated"):
        if request.path.startswith("/api/"):
            return jsonify({"success": False, "message": "App PIN required."}), 401
        return redirect(url_for("login_page", next=request.full_path if request.path != "/" else "/ui"))
    if request.method == "GET" and request.url_rule and "POST" in request.url_rule.methods:
        if request.endpoint not in {"api_config"}:
            return jsonify({"success": False, "message": "Use POST for actions when remote access is enabled."}), 405
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        expected = str(session.get("csrf_token") or "")
        supplied = str(request.headers.get("X-CSRF-Token") or "")
        if not expected or not supplied or not secrets.compare_digest(expected, supplied):
            return jsonify({"success": False, "message": "Security token missing or expired. Refresh the page."}), 403
    return None


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


def _is_chrome_extension_origin(origin):
    """Return whether *origin* is a valid Chrome extension origin.

    This is intentionally an origin check rather than application-session
    authentication. The control routes remain loopback-only and queue work.
    """
    parsed = urlparse(str(origin or ""))
    extension_id = parsed.netloc
    return (
        parsed.scheme == "chrome-extension"
        and not parsed.path
        and len(extension_id) == 32
        and all("a" <= character <= "p" for character in extension_id)
    )


def _extension_bridge_response(payload, status_code=200):
    response = jsonify(payload)
    response.status_code = status_code
    origin = request.headers.get("Origin")
    if origin and _is_chrome_extension_origin(origin):
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Vary"] = "Origin"
    response.headers["Cache-Control"] = "no-store"
    return response


def _extension_bridge_request_is_local_extension():
    if str(request.remote_addr or "") not in {"127.0.0.1", "::1"}:
        return False
    # Chrome service-worker requests covered by an extension host permission
    # can omit Origin. A web page's cross-origin request supplies (and fails)
    # its Origin; this bridge is limited to loopback Chrome extension traffic.
    origin = request.headers.get("Origin")
    return not origin or _is_chrome_extension_origin(origin)


@app.route("/login", methods=["GET"])
def login_page():
    if not APP_PIN_REQUIRED:
        return redirect("/ui")
    next_path = request.args.get("next") or "/ui"
    html = """<!doctype html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>Automation Login</title><style>body{font-family:system-ui;background:#0f172a;color:#e2e8f0;display:grid;place-items:center;min-height:100vh;margin:0}.card{width:min(360px,88vw);background:#1e293b;padding:28px;border-radius:16px;box-shadow:0 20px 50px #0008}input,button{box-sizing:border-box;width:100%;font-size:18px;padding:12px;border-radius:9px;margin-top:12px}button{background:#2563eb;color:white;border:0;font-weight:700}.error{color:#fca5a5;min-height:24px}</style></head>
<body><form class='card' id='loginForm'><h1>Automation Control Board</h1><p>Enter the shared app PIN.</p><input id='pin' inputmode='numeric' pattern='[0-9]*' minlength='6' maxlength='12' type='password' autocomplete='current-password' required autofocus><button>Unlock</button><p class='error' id='error'></p></form>
<script>const nextPath=__NEXT__;document.getElementById('loginForm').addEventListener('submit',async(e)=>{e.preventDefault();const error=document.getElementById('error');error.textContent='Checking…';const r=await fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({pin:document.getElementById('pin').value})});const d=await r.json().catch(()=>({message:'Login failed'}));if(r.ok){location.href=nextPath}else{error.textContent=d.message||'Login failed'}});</script></body></html>"""
    safe_next = next_path if str(next_path).startswith("/") and not str(next_path).startswith("//") else "/ui"
    return Response(html.replace("__NEXT__", json.dumps(safe_next)), mimetype="text/html")


@app.route("/api/auth/login", methods=["POST"])
def api_auth_login():
    initialize_app_security()
    if app_security_config is None:
        return jsonify({"success": False, "message": app_security_initialization_error or "PIN unavailable."}), 503
    client_key = _login_client_key()
    retry_after = _login_retry_after(client_key)
    if retry_after:
        return jsonify({"success": False, "message": f"Too many attempts. Try again in {retry_after} seconds."}), 429
    data = request.get_json(silent=True) or {}
    if not app_security_config.verify_pin(data.get("pin")):
        with app_login_lock:
            app_login_attempts.setdefault(client_key, []).append(time.monotonic())
        return jsonify({"success": False, "message": "Incorrect app PIN."}), 401
    with app_login_lock:
        app_login_attempts.pop(client_key, None)
    session.clear()
    session.permanent = True
    session["app_authenticated"] = True
    session["csrf_token"] = secrets.token_urlsafe(32)
    return jsonify({"success": True, "csrf_token": session["csrf_token"]})


@app.route("/api/auth/status", methods=["GET"])
def api_auth_status():
    authenticated = bool(not APP_PIN_REQUIRED or session.get("app_authenticated"))
    return jsonify(
        {
            "success": True,
            "pin_required": APP_PIN_REQUIRED,
            "authenticated": authenticated,
            "csrf_token": session.get("csrf_token") if authenticated else None,
        }
    )


@app.route("/api/auth/logout", methods=["POST"])
def api_auth_logout():
    session.clear()
    return jsonify({"success": True, "message": "Signed out."})


def _clipboard_shared_secret():
    security = initialize_app_security()
    return security.session_secret if security is not None else ""


def _update_clipboard_preference(enabled):
    return update_node_preferences({"clipboard_auto_sync": bool(enabled)})


try:
    _clipboard_adapter = create_platform_clipboard_adapter()
except Exception as exc:
    logger.warning("Clipboard integration is unavailable: %s", exc)
    _clipboard_adapter = UnsupportedClipboardAdapter()

clipboard_peer_authenticator = PeerRequestAuthenticator(_clipboard_shared_secret)
clipboard_peer_client = ClipboardPeerClient(CLIPBOARD_PEER_URL, clipboard_peer_authenticator)
clipboard_runtime = ClipboardRuntime(
    _clipboard_adapter,
    clipboard_peer_client,
    enabled=bool(load_node_preferences().get("clipboard_auto_sync")),
    preference_updater=_update_clipboard_preference,
)


def authenticate_clipboard_peer_request(method, path, body, headers):
    return clipboard_peer_authenticator.verify(method, path, body, headers)


def open_control_panel():
    try:
        webbrowser.open(f"http://127.0.0.1:{SERVER_PORT}/ui")
    except Exception as e:
        logger.warning("Could not open control panel: %s", e)


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


@app.route("/api/extension/bridge/status", methods=["GET"])
def api_chrome_extension_bridge_status():
    """Provide the safe, unpaired endpoint used to establish the bridge.

    It is deliberately limited to loopback Chrome-extension requests. The
    response confirms that the local app and its v2 protocol are available;
    it neither reads CRM content nor exposes app/session credentials.
    """
    client_address = str(request.remote_addr or "")
    if client_address not in {"127.0.0.1", "::1"}:
        return jsonify({"success": False, "message": "Bridge requests must use loopback."}), 403

    origin = request.headers.get("Origin")
    # Extension service-worker fetches are authorized by Chrome host
    # permissions and can omit Origin. The endpoint is loopback-only and
    # contains no data, so permit that request shape while rejecting every web
    # origin.
    if origin and not _is_chrome_extension_origin(origin):
        return jsonify({"success": False, "message": "Chrome extension origin required."}), 403

    return _extension_bridge_response(
        {
            "success": True,
            "protocol": CHROME_EXTENSION_BRIDGE_PROTOCOL,
            "message": "Local Automation app bridge is available.",
        }
    )


@app.route("/api/extension/bridge/process-order", methods=["POST", "OPTIONS"])
def api_chrome_extension_bridge_process_order():
    if request.method == "OPTIONS":
        return _extension_bridge_response({"success": True})
    if not _extension_bridge_request_is_local_extension():
        return _extension_bridge_response({"success": False, "message": "Chrome extension requests must use loopback."}, 403)
    data = request.get_json(silent=True) or {}
    ok, message, task = queue_crm_extension_order_run(
        data.get("order_id"),
        shipping_too_expensive=bool(data.get("shipping_too_expensive")),
    )
    payload = get_crm_extension_order_status_payload()
    payload.update({"success": ok, "message": message, "queued": ok, "queue_task": task})
    return _extension_bridge_response(payload, 202 if ok else 409)


@app.route("/api/extension/bridge/process-order/status", methods=["GET", "OPTIONS"])
def api_chrome_extension_bridge_process_order_status():
    if request.method == "OPTIONS":
        return _extension_bridge_response({"success": True})
    if not _extension_bridge_request_is_local_extension():
        return _extension_bridge_response({"success": False, "message": "Chrome extension requests must use loopback."}, 403)
    order_id = request.args.get("order_id")
    if order_id is not None and not re.fullmatch(r"\d{7}", order_id):
        return _extension_bridge_response({"success": False, "message": "A seven-digit order ID is required."}, 409)
    return _extension_bridge_response(get_crm_extension_order_status_payload(order_id, request.args.get("task_id")))


@app.route("/api/extension/bridge/process-order/manual", methods=["POST", "OPTIONS"])
@app.route("/api/extension/bridge/process-order/manual/copyright-designs", methods=["POST", "OPTIONS"])
@app.route("/api/extension/bridge/process-order/manual/embroidery-print-method", methods=["POST", "OPTIONS"])
def api_chrome_extension_bridge_manual_process_order():
    if request.method == "OPTIONS":
        return _extension_bridge_response({"success": True})
    if not _extension_bridge_request_is_local_extension():
        return _extension_bridge_response({"success": False, "message": "Chrome extension requests must use loopback."}, 403)
    data = request.get_json(silent=True) or {}
    if request.path.endswith("/copyright-designs") and data.get("automation") != "copyright_cancel":
        return _extension_bridge_response({"success": False, "message": "This endpoint requires a copyright design selection."}, 409)
    if request.path.endswith("/embroidery-print-method") and (
        data.get("automation") not in _EMBROIDERY_REACHOUT_PROCESSES or "print_method" not in data
    ):
        return _extension_bridge_response({"success": False, "message": "Choose an embroidery reachout and one print method."}, 409)
    ok, message, task = queue_crm_extension_manual_order_run(
        data.get("order_id"),
        data.get("automation"),
        data.get("reason"),
        data,
    )
    payload = get_crm_extension_order_status_payload(_normalize_crm_single_order_id(data.get("order_id")))
    payload.update(
        {
            "success": ok,
            "message": message,
            "automation": str(data.get("automation") or "").strip().lower(),
            "queue_task": task,
        }
    )
    return _extension_bridge_response(payload, 202 if ok else 409)


@app.route("/api/extension/bridge/process-order/manual/stock-issue", methods=["POST", "OPTIONS"])
def api_chrome_extension_stock_issue():
    if request.method == "OPTIONS":
        return _extension_bridge_response({"success": True})
    if not _extension_bridge_request_is_local_extension():
        return _extension_bridge_response({"success": False, "message": "Chrome extension requests must use loopback."}, 403)
    data = request.get_json(silent=True)
    order_id = _normalize_crm_single_order_id(data.get("order_id")) if isinstance(data, dict) else None
    if not order_id:
        return _extension_bridge_response({"success": False, "message": "A seven-digit order ID is required."}, 409)
    operation = data.get("operation")
    if operation in ("scan", "scan-status"):
        scan_id = str(data.get("scan_id") or "") if operation == "scan-status" else None
        response = _stock_swap_scan_response(order_id, scan_id)
        return _extension_bridge_response(response, 200 if response["success"] else 409)
    if operation != "preview":
        return _extension_bridge_response({"success": False, "message": "Choose a Stock Issue preview or scan."}, 409)
    from workers.crm_stock_issue_reachout import normalize_request, render_preview
    try:
        request_data = normalize_request(data)
        if len(request_data["issues"]) == 1:
            raise ValueError("Queue single stock issues directly. Email preview is available for combined reachouts.")
        preview = render_preview(order_id, request_data)
    except (ValueError, RuntimeError, OSError) as exc:
        return _extension_bridge_response({"success": False, "message": str(exc)}, 409)
    return _extension_bridge_response({"success": True, "subject": preview["subject"],
                                       "body_html": preview["body_html"], "preview_id": preview["preview_id"]})


@app.route("/service-worker.js", methods=["GET"])
def service_worker():
    script = "self.addEventListener('install',()=>self.skipWaiting());self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));"
    response = Response(script, mimetype="application/javascript")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Service-Worker-Allowed"] = "/"
    return response


@app.route("/", methods=["GET"])
def root():
    return Response('<html><body><meta http-equiv="refresh" content="0; url=/ui"></body></html>', mimetype="text/html")


@app.route("/ui", methods=["GET"])
def ui_page():
    try:
        with open(UI_TEMPLATE_FILE, "r", encoding="utf-8") as f:
            html = f.read()
    except Exception as e:
        logger.error("Could not load UI template %s: %s", UI_TEMPLATE_FILE, e)
        html = "<html><body><h1>Automation UI Failed To Load</h1><p>Check ui_panel.html file.</p></body></html>"
    return Response(html, mimetype="text/html")


@app.route("/api/server-runtime", methods=["GET"])
def api_server_runtime():
    try:
        return jsonify(get_server_runtime_payload())
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/node-runtime", methods=["GET"])
def api_node_runtime():
    try:
        payload = get_node_runtime_payload()
        payload["client_os"] = _automation_request_client_os()
        return jsonify(payload)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


def _app_update_safety_block_reason():
    queue = get_automation_queue_payload()
    if int(queue.get("running_count") or 0) > 0:
        return "Waiting for the running automation to finish before updating."
    if get_power_countdown_payload().get("active"):
        return "Waiting for the active power countdown to finish or be canceled."
    if get_slack_lunch_payload().get("active"):
        return "Waiting for the active Slack lunch timer to finish or be canceled."
    return None


def _schedule_app_update_restart(delay_seconds=0.75):
    global app_update_restart_scheduled
    with app_update_restart_lock:
        if app_update_restart_scheduled:
            return False
        app_update_restart_scheduled = True

    def _launch():
        global app_update_restart_scheduled
        time.sleep(max(0.0, float(delay_seconds)))
        ok, message = _restart_server_process()
        if not ok:
            logger.error("App update restart failed: %s", message)
            with app_update_restart_lock:
                app_update_restart_scheduled = False
            return

        # The replacement launcher performs Safe Sync before starting the new
        # server. Release port 5123 now instead of requiring that descendant to
        # terminate its elevated parent. This also makes the handoff deterministic:
        # a successful launcher starts the replacement; a failed launcher leaves
        # this server running and clears the scheduled flag above.
        logger.info("App update replacement launched; exiting the old server process.")
        os._exit(0)

    threading.Thread(target=_launch, name="app-update-restart", daemon=True).start()
    return True


def _maybe_schedule_automatic_app_update(git_state=None, *, refresh_error=None):
    if not _automatic_app_updates_enabled() or refresh_error:
        return False
    update = get_app_update_payload(git_state)
    if not update.get("automatic_available"):
        _set_automatic_update_wait_reason()
        return False
    block_reason = _app_update_safety_block_reason()
    if block_reason:
        _set_automatic_update_wait_reason(block_reason)
        logger.info("Automatic app update deferred: %s", block_reason)
        return False
    _set_automatic_update_wait_reason()
    scheduled = _schedule_app_update_restart(delay_seconds=2.0)
    if scheduled:
        logger.info(
            "Automatic app update scheduled: %s -> %s",
            update.get("current_short_commit") or "unknown",
            update.get("target_short_commit") or "unknown",
        )
    return scheduled


@app.route("/api/app/update", methods=["POST"])
def api_app_update():
    try:
        monitor = refresh_remote_version_state()
        git_state = monitor.get("git") if isinstance(monitor, dict) else None
        update = get_app_update_payload(git_state)
        if not update.get("required"):
            return jsonify({"success": True, "restarting": False, "message": "This computer is already current.", "app_update": update})

        safety_block = _app_update_safety_block_reason()
        if safety_block:
            return jsonify({"success": False, "retryable": True, "message": safety_block}), 409

        if not update.get("automatic_available"):
            if not update.get("interactive_available"):
                return jsonify({
                    "success": False,
                    "manual_required": True,
                    "message": "Automatic Update cannot safely resolve this Git state.",
                    "app_update": update,
                }), 409
            publish_result = publish_repository_update(SCRIPT_DIR)
            if not publish_result.get("success"):
                refreshed_update = get_app_update_payload(publish_result.get("state"))
                return jsonify({
                    "success": False,
                    "manual_required": True,
                    "message": publish_result.get("message") or "Automatic Update could not publish the local changes.",
                    "app_update": refreshed_update,
                }), 409
            git_state = publish_result.get("state") or get_git_version_state(SCRIPT_DIR)
            block_reason = _git_update_block_reason(git_state)
            with version_monitor_lock:
                version_monitor_state.update({
                    "last_checked_at": datetime.now().isoformat(),
                    "last_error": None,
                    "block_reason": block_reason,
                    "git": git_state,
                })
            update = get_app_update_payload(git_state)

        _schedule_app_update_restart()
        return jsonify({
            "success": True,
            "restarting": True,
            "message": "Update started. The app will restart automatically.",
            "app_update": update,
        }), 202
    except Exception as exc:
        logger.exception("Could not start app update")
        return jsonify({"success": False, "message": f"Could not start update: {exc}"}), 500


@app.route("/api/m6-posting", methods=["GET"])
@app.route("/api/m6-posting", methods=["POST"])
def api_m6_posting():
    try:
        if request.method == "POST":
            data = request.get_json(silent=True)
            enabled = set_m6_posting_enabled(data.get("enabled") if isinstance(data, dict) else None)
            log_automation_event("settings.m6_posting", "UPDATED", f"Post to M6 {'on' if enabled else 'off'}.", source="server.py")
        else:
            enabled = get_m6_posting_enabled()
        return jsonify({"success": True, "enabled": enabled})
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except M6PostingError as exc:
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/worker-settings", methods=["POST"])
def api_worker_settings():
    data = request.get_json(silent=True) or {}
    try:
        preferences = update_node_preferences(
            {
                "worker_mode": data.get("worker_mode"),
                "manual_workers": data.get("manual_workers"),
            }
        )
        if preferences.get("worker_mode") == "manual":
            update_crm_address_preferences(parallel_workers=preferences.get("manual_workers"))
        payload = get_node_runtime_payload()
        payload["message"] = (
            f"Worker mode set to Auto ({payload['worker_settings']['effective_workers']} recommended)."
            if preferences.get("worker_mode") == "auto"
            else f"Manual worker override set to {preferences.get('manual_workers')}."
        )
        return jsonify(payload)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 400


@app.route("/api/headless-mode", methods=["POST"])
def api_headless_mode():
    data = request.get_json(silent=True) or {}
    if not isinstance(data.get("headless"), bool):
        return jsonify({"success": False, "message": "Headless must be a boolean value."}), 400
    try:
        preferences = update_node_preferences({"headless": data["headless"]})
        enabled = bool(preferences.get("headless", True))
        payload = get_node_runtime_payload()
        payload["message"] = (
            "Headless mode is on. New automations will run in the background."
            if enabled
            else "Headless mode is off. New automations will use visible browser windows and leave them open for debugging."
        )
        return jsonify(payload)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 400


@app.route("/api/console", methods=["GET"])
def api_console():
    try:
        return jsonify(get_console_log_payload(request.args.get("lines", 300)))
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/slack/history/today", methods=["GET"])
def api_slack_history_today():
    try:
        now = datetime.now()
        rows = get_todays_slack_posts(now=now, limit=request.args.get("limit", 100))
        return jsonify(
            {
                "success": True,
                "date": now.date().isoformat(),
                "posts": rows,
                "count": len(rows),
            }
        )
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/queue", methods=["GET"])
def api_queue():
    try:
        return jsonify(get_automation_queue_payload()), 200
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/stock-issue-data", methods=["GET"])
def api_stock_issue_data():
    try:
        response = jsonify({"success": True, "rows": stock_issue_data.load_rows(STATE_DIR)})
        response.headers["Cache-Control"] = "no-store"
        return response
    except (OSError, ValueError) as exc:
        logger.warning("Could not load Stock Issue Data: %s", exc)
        return jsonify({"success": False, "message": "Could not load Stock Issue Data. Refresh to try again."}), 503


@app.route("/api/queue/<task_id>/cancel", methods=["POST"])
def api_queue_cancel_task(task_id):
    ok, msg = cancel_automation_queue_task(task_id)
    payload = get_automation_queue_payload()
    payload.update({"success": ok, "message": msg})
    return jsonify(payload), (200 if ok else 404)


@app.route("/api/queue/<task_id>/retry", methods=["POST"])
def api_queue_retry_task(task_id):
    ok, msg = retry_automation_queue_task(task_id)
    payload = get_automation_queue_payload()
    payload.update({"success": ok, "message": msg})
    return jsonify(payload), (200 if ok else 400)


@app.route("/api/queue/<task_id>/delete", methods=["POST"])
def api_queue_delete_task(task_id):
    ok, msg = delete_automation_queue_task(task_id)
    payload = get_automation_queue_payload()
    payload.update({"success": ok, "message": msg})
    return jsonify(payload), (200 if ok else 400)


@app.route("/api/queue/cancel-all", methods=["POST"])
def api_queue_cancel_all():
    ok, msg = cancel_all_automation_queue_tasks()
    payload = get_automation_queue_payload()
    payload.update({"success": ok, "message": msg})
    return jsonify(payload), 200


@app.route("/api/queue/clear-finished", methods=["POST"])
def api_queue_clear_finished():
    ok, msg = clear_finished_automation_queue_tasks()
    payload = get_automation_queue_payload()
    payload.update({"success": ok, "message": msg})
    return jsonify(payload), (200 if ok else 400)


@app.route("/api/queue/reorder", methods=["POST"])
def api_queue_reorder():
    data = request.get_json(silent=True) or {}
    ok, msg, payload = reorder_automation_queue(data.get("task_ids") or data.get("taskIds") or [])
    payload.update({"success": ok, "message": msg})
    return jsonify(payload), (200 if ok else 400)


@app.route("/automation/force-stop", methods=["POST", "GET"])
def automation_force_stop():
    ok, msg = force_stop_automation()
    return jsonify({"success": ok, "message": msg}), 200


def _resolve_chrome_executable():
    env_path = os.environ.get("CHROME_PATH")
    candidates = [
        env_path,
        shutil.which("chrome.exe"),
        shutil.which("chrome"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        os.path.join(os.environ.get("PROGRAMFILES", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ]
    for candidate in candidates:
        if candidate and os.path.exists(candidate):
            return candidate
    return None


def _salesforce_worker_count():
    return _saved_crm_automation_parallel_workers(default=1)


def _salesforce_home_url():
    return str(
        getattr(config_module, "SALESFORCE_HOME_URL", "")
        or "https://printfly.lightning.force.com/lightning/"
    ).strip()


def _normalize_salesforce_worker_slot(value):
    try:
        slot = int(value)
    except (TypeError, ValueError):
        raise ValueError("Choose a valid Salesforce worker.")
    worker_count = _salesforce_worker_count()
    if slot < 1 or slot > worker_count:
        raise ValueError(f"Salesforce worker must be between 1 and {worker_count}.")
    return slot


def _salesforce_worker_profile_path(worker_slot):
    from runtime_paths import GENERATED_PROFILES_DIR

    return os.path.join(
        GENERATED_PROFILES_DIR,
        "chrome_profile_crm_worker_pool",
        "sheet_scanner_crm",
        f"worker_{int(worker_slot)}",
    )


def _ensure_salesforce_worker_profile(worker_slot):
    profile_path = _salesforce_worker_profile_path(worker_slot)
    if os.path.isdir(profile_path):
        return profile_path
    if WORKERS_DIR not in sys.path:
        sys.path.insert(0, WORKERS_DIR)
    from crm_validate_address import _clone_profile_for_worker

    base_profile = resolve_existing_automation_profile_path(
        _resolve_profile_path(getattr(config_module, "CRM_PROFILE_DIR", "chrome_profile_crm"))
    )
    _temp_root, profile_path = _clone_profile_for_worker(
        base_profile,
        f"sheet_scanner_crm_{worker_slot}",
        worker_slot=worker_slot,
        pool_name="sheet_scanner_crm",
    )
    return profile_path


def _wait_for_salesforce_worker_profile_available(profile_path, timeout=8):
    deadline = time.monotonic() + max(0, float(timeout or 0))
    while is_chrome_profile_in_use(profile_path) and time.monotonic() < deadline:
        time.sleep(0.25)
    return not is_chrome_profile_in_use(profile_path)


def _load_salesforce_worker_setup_state():
    state = {"workers": {}}
    if not os.path.exists(SALESFORCE_WORKER_SETUP_STATE_FILE):
        return state
    try:
        with open(SALESFORCE_WORKER_SETUP_STATE_FILE, "r", encoding="utf-8-sig") as handle:
            loaded = json.load(handle)
        if isinstance(loaded, dict) and isinstance(loaded.get("workers"), dict):
            state["workers"] = loaded["workers"]
    except Exception as exc:
        logger.warning("Could not read %s: %s", SALESFORCE_WORKER_SETUP_STATE_FILE, exc)
    return state


def _update_salesforce_worker_setup_state(worker_slot, **changes):
    with salesforce_worker_setup_state_lock:
        state = _load_salesforce_worker_setup_state()
        key = str(int(worker_slot))
        row = dict(state["workers"].get(key) or {})
        row.update(changes)
        state["workers"][key] = row
        _write_json_file_atomic(SALESFORCE_WORKER_SETUP_STATE_FILE, state)
        return dict(row)


def _salesforce_worker_setup_payload():
    worker_count = _salesforce_worker_count()
    with salesforce_worker_setup_state_lock:
        state = _load_salesforce_worker_setup_state()
    workers = []
    for slot in range(1, worker_count + 1):
        profile_path = _salesforce_worker_profile_path(slot)
        saved = dict(state["workers"].get(str(slot)) or {})
        initialized = os.path.isdir(profile_path)
        in_use = initialized and is_chrome_profile_in_use(profile_path)
        last_success = saved.get("last_test_success")
        if not initialized:
            status = "not_initialized"
            status_label = "Not set up"
        elif in_use:
            status = "browser_open"
            status_label = "Browser open"
        elif last_success is True:
            status = "connected"
            status_label = "Connected"
        elif last_success is False:
            status = "login_required"
            status_label = "Login required"
        else:
            status = "not_tested"
            status_label = "Not tested"
        workers.append(
            {
                "worker": slot,
                "label": f"Worker {slot}",
                "initialized": initialized,
                "in_use": bool(in_use),
                "status": status,
                "status_label": status_label,
                "last_test_success": last_success if isinstance(last_success, bool) else None,
                "last_tested_at": saved.get("last_tested_at"),
                "message": str(saved.get("message") or ""),
            }
        )
    return {"success": True, "worker_count": worker_count, "workers": workers}


def _resolve_profile_path(profile_dir):
    profile_text = str(profile_dir or "").strip()
    if not profile_text:
        raise ValueError("Chrome profile directory is empty.")
    if os.path.isabs(profile_text):
        return resolve_automation_profile_path(os.path.normpath(profile_text))
    return resolve_automation_profile_path(os.path.normpath(os.path.join(SCRIPT_DIR, profile_text)))


def _chrome_profile_setup_targets():
    importlib.reload(config_module)
    sanmar_base_url = str(
        getattr(config_module, "SANMAR_URL", "") or "https://www.sanmar.com/"
    ).rstrip("/")
    sanmar_login_url = (
        sanmar_base_url if sanmar_base_url.lower().endswith("/login") else sanmar_base_url + "/login"
    )
    return {
        "paycom": {
            "label": "Paycom",
            "profile_path": _resolve_profile_path("chrome_profile"),
            "url": str(getattr(config_module, "PAYCOM_URL", "") or "https://www.paycomonline.net/"),
        },
        "crm": {
            "label": "CRM",
            "profile_path": _resolve_profile_path(getattr(config_module, "CRM_PROFILE_DIR", "chrome_profile_crm")),
            "url": "https://crm2.legacy.printfly.com/",
        },
        "slack": {
            "label": "Slack",
            "profile_path": _resolve_profile_path("slack_chrome_profile"),
            "url": str(getattr(config_module, "SLACK_CHANNEL_URL", "") or "https://app.slack.com/"),
        },
        "sanmar": {
            "label": "SanMar",
            "profile_path": _resolve_profile_path(getattr(config_module, "SANMAR_PROFILE_DIR", "chrome_profile_sanmar")),
            "url": sanmar_login_url,
        },
        "salesforce": {
            "label": "Salesforce",
            "profile_path": _resolve_profile_path(getattr(config_module, "CRM_PROFILE_DIR", "chrome_profile_crm")),
            "url": _salesforce_home_url(),
        },
    }


def open_sanmar_cart_browser():
    try:
        importlib.reload(config_module)
        profile_dir = getattr(config_module, "SANMAR_PROFILE_DIR", "chrome_profile_sanmar")
        cart_url = str(getattr(config_module, "SANMAR_CART_URL", "") or "https://www.sanmar.com/cart").strip()
        profile_path = _resolve_profile_path(profile_dir)
        result = open_and_prefill_setup_profile("sanmar", profile_path, cart_url)
        logger.info("%s Profile path: %s", result.message, profile_path)
        return True, result.message, {"profile_path": profile_path, "url": cart_url, "fields_filled": result.fields_filled}
    except ChromeProfileInUseError as e:
        return False, str(e), {}
    except Exception:
        logger.exception("Could not prepare SanMar cart setup profile")
        return False, "Could not prepare SanMar setup profile. Check the local server log.", {}


@app.route("/automation/chrome-profile-setup", methods=["POST"])
def automation_chrome_profile_setup():
    data = request.get_json(silent=True) or {}
    profile_key = str(data.get("profile") or "").strip().lower()
    targets = _chrome_profile_setup_targets()
    target = targets.get(profile_key)
    if not target:
        return jsonify({"success": False, "message": "Unknown Chrome profile setup target."}), 400

    profile_path = target["profile_path"]
    os.makedirs(profile_path, exist_ok=True)
    try:
        # Enroll Paycom device trust in native Chrome on every platform.
        # WebDriver setup can interfere with verification even for valid codes.
        # Reuse the exact persistent profile used by the Paycom workers.
        if profile_key == "paycom":
            chrome_exe = _resolve_chrome_executable()
            if not chrome_exe:
                raise RuntimeError("Google Chrome is not installed.")
            result = open_native_setup_profile(profile_key, profile_path, target["url"], chrome_exe)
            msg = (
                "Opened the dedicated Paycom profile in native Chrome. Complete login, select "
                "Remember this device, and solve verification manually."
            )
        else:
            result = open_and_prefill_setup_profile(profile_key, profile_path, target["url"])
            msg = result.message
    except ChromeProfileInUseError as e:
        return jsonify({"success": False, "message": str(e)}), 409
    except Exception:
        logger.exception("Could not prepare %s setup profile", target["label"])
        return jsonify({"success": False, "message": f"Could not prepare {target['label']} setup profile. Check the local server log."}), 500

    logger.info("%s Profile path: %s", msg, profile_path)
    return jsonify(
        {
            "success": True,
            "message": msg,
            "profile_path": profile_path,
            "url": target["url"],
            "fields_filled": result.fields_filled,
        }
    )


@app.route("/automation/credential-setup", methods=["POST"])
def automation_credential_setup():
    data = request.get_json(silent=True) or {}
    service = str(data.get("service") or "").strip().lower()
    try:
        credential_store_name = _launch_credential_setup_terminal(service)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"success": False, "message": str(exc)}), 501
    except Exception:
        logger.exception("Could not open the %s credential setup terminal", service or "unknown")
        return jsonify(
            {"success": False, "message": "Could not open the credential setup terminal. Check the local server log."}
        ), 500

    label = _chrome_profile_setup_targets().get(service, {}).get("label", service.title())
    message = f"Opened {label} credential setup for {credential_store_name}."
    return jsonify(
        {
            "success": True,
            "message": message,
            "service": service,
            "credential_store": credential_store_name,
        }
    )


@app.route("/api/salesforce-worker-setup", methods=["GET"])
def api_salesforce_worker_setup():
    return jsonify(_salesforce_worker_setup_payload())


@app.route("/api/salesforce-verification", methods=["GET"])
def api_salesforce_verification():
    requests = list_pending_salesforce_verification_requests()
    return jsonify({"success": True, "requests": requests, "request": requests[0] if requests else None})


@app.route("/api/salesforce-verification/submit", methods=["POST"])
def api_salesforce_verification_submit():
    data = request.get_json(silent=True) or {}
    try:
        verification_request = submit_salesforce_verification_code(
            data.get("request_id") or data.get("requestId"),
            data.get("code"),
        )
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    return jsonify(
        {
            "success": True,
            "message": "Salesforce verification code sent to the waiting worker.",
            "request": verification_request,
        }
    )


@app.route("/api/salesforce-verification/cancel", methods=["POST"])
def api_salesforce_verification_cancel():
    data = request.get_json(silent=True) or {}
    try:
        verification_request = cancel_salesforce_verification_request(
            data.get("request_id") or data.get("requestId")
        )
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    return jsonify(
        {
            "success": True,
            "message": "Salesforce verification was canceled for this worker.",
            "request": verification_request,
        }
    )


@app.route("/automation/salesforce-worker-setup", methods=["POST"])
def automation_salesforce_worker_setup():
    data = request.get_json(silent=True) or {}
    try:
        worker_slot = _normalize_salesforce_worker_slot(data.get("worker"))
        profile_path = _ensure_salesforce_worker_profile(worker_slot)
        result = open_and_prefill_setup_profile(
            "salesforce",
            profile_path,
            _salesforce_home_url(),
        )
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except ChromeProfileInUseError as exc:
        return jsonify({"success": False, "message": str(exc)}), 409
    except Exception:
        logger.exception("Could not prepare Salesforce Worker %s setup profile", data.get("worker"))
        return jsonify(
            {
                "success": False,
                "message": "Could not open the Salesforce worker setup profile. Check the local server log.",
            }
        ), 500

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    _update_salesforce_worker_setup_state(
        worker_slot,
        setup_opened_at=now,
        last_test_success=None,
        message="Complete Salesforce login and 2FA, then close the setup window and test the connection.",
    )
    message = (
        f"Opened Salesforce Worker {worker_slot} setup. Complete login and 2FA, "
        "then close that browser window and test the connection."
    )
    logger.info("%s Profile path: %s", message, profile_path)
    return jsonify(
        {
            "success": True,
            "worker": worker_slot,
            "message": message,
            "fields_filled": list(result.fields_filled),
        }
    )


@app.route("/automation/salesforce-worker-test", methods=["POST"])
def automation_salesforce_worker_test():
    data = request.get_json(silent=True) or {}
    try:
        worker_slot = _normalize_salesforce_worker_slot(data.get("worker"))
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400

    profile_path = _salesforce_worker_profile_path(worker_slot)
    if not os.path.isdir(profile_path):
        return jsonify(
            {
                "success": False,
                "connected": False,
                "worker": worker_slot,
                "message": f"Set up Salesforce Worker {worker_slot} before testing it.",
            }
        ), 400
    if not _wait_for_salesforce_worker_profile_available(profile_path):
        return jsonify(
            {
                "success": False,
                "connected": False,
                "worker": worker_slot,
                "message": (
                    f"Salesforce Worker {worker_slot} is still open or in use. "
                    "Close its setup browser and wait for any Sheets Scanner run to finish, then test again."
                ),
            }
        ), 409

    driver = None
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        if WORKERS_DIR not in sys.path:
            sys.path.insert(0, WORKERS_DIR)
        import crm_copyright_cancel as salesforce_worker

        driver = build_chrome_driver(
            profile_path,
            headless_mode=True,
            page_load_strategy="eager",
            page_load_timeout=max(30, int(getattr(config_module, "PROCESSOR_PAGE_LOAD_TIMEOUT", 30) or 30)),
            script_timeout=int(getattr(config_module, "PROCESSOR_ACTION_TIMEOUT", 15) or 15),
        )
        safe_get_with_partial_load(driver, _salesforce_home_url(), f"Salesforce Worker {worker_slot} test")
        login_page = bool(salesforce_worker._is_salesforce_login_page(driver))
        login_attempted = False
        # A worker profile can be signed out even after Setup has completed.
        # Exercise the same staged-login routine used by workers so a test can
        # submit Salesforce's username/password login stages (the current UI
        # can require two Login clicks) before judging the saved session.
        if login_page:
            login_attempted = True
            salesforce_worker._attempt_salesforce_login(driver, timeout=60)

        approval_required = bool(salesforce_worker._is_salesforce_login_approval_page(driver))
        verification_code_required = bool(salesforce_worker._is_salesforce_verification_code_page(driver))
        connected = bool(salesforce_worker._is_salesforce_authenticated_page(driver))
        if connected:
            message = f"Salesforce Worker {worker_slot} is connected to the Printfly Salesforce org."
        elif verification_code_required:
            message = (
                f"Salesforce Worker {worker_slot} requires a 6-digit verification code. "
                "Open Setup and complete verification for this worker."
            )
        elif approval_required:
            message = f"Salesforce Worker {worker_slot} requires 2FA approval."
        elif login_page:
            message = (
                f"Salesforce Worker {worker_slot} requires login. Open Setup and complete login and 2FA; "
                "the connection test will not submit credentials or generate a new code."
            )
        else:
            message = f"Salesforce Worker {worker_slot} did not reach the Printfly Salesforce org. Open Setup and sign in again."
        _update_salesforce_worker_setup_state(
            worker_slot,
            last_test_success=connected,
            last_tested_at=now,
            message=message,
        )
        return jsonify(
            {
                "success": connected,
                "connected": connected,
                "worker": worker_slot,
                "selected_saved_username": login_attempted,
                "filled_login_fields": login_attempted,
                "clicked_login_button": login_attempted,
                "approval_required": approval_required,
                "verification_code_required": verification_code_required,
                "message": message,
            }
        )
    except Exception as exc:
        logger.exception("Salesforce Worker %s connection test failed", worker_slot)
        message = f"Salesforce Worker {worker_slot} test failed: {type(exc).__name__}."
        _update_salesforce_worker_setup_state(
            worker_slot,
            last_test_success=False,
            last_tested_at=now,
            message=message,
        )
        return jsonify(
            {
                "success": False,
                "connected": False,
                "worker": worker_slot,
                "message": message,
            }
        ), 500
    finally:
        safe_driver_quit(driver, profile_path=profile_path)


@app.route("/api/config", methods=["GET"])
def api_config_get():
    try:
        return jsonify(get_config_ui_payload())
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/config", methods=["POST"])
def api_config_set():
    data = request.get_json(silent=True) or {}
    updates = data.get("values")
    ok, msg = update_config_values(updates)
    return jsonify({"success": ok, "message": msg}), (200 if ok else 500)


salesforce_template_store = default_template_store()
register_salesforce_template_routes(app, store=salesforce_template_store)


@app.route("/api/shipping-bypasser-mappings", methods=["GET"])
def api_shipping_bypasser_mappings_get():
    try:
        document = load_mapping_document()
        product_count, color_count = mapping_counts(document)
        return jsonify(
            {
                "success": True,
                "products": document["products"],
                "product_count": product_count,
                "color_count": color_count,
                "brand_rules": SHIPPING_BRAND_RULES,
            }
        )
    except Exception as exc:
        logger.exception("Could not load Shipping Bypasser mappings")
        return jsonify({"success": False, "message": str(exc)}), 500


@app.route("/api/shipping-bypasser-mappings", methods=["POST"])
def api_shipping_bypasser_mappings_set():
    data = request.get_json(silent=True) or {}
    products = data.get("products")
    try:
        document = save_mapping_products(products)
        product_count, color_count = mapping_counts(document)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("Could not save Shipping Bypasser mappings")
        return jsonify({"success": False, "message": str(exc)}), 500
    return jsonify(
        {
            "success": True,
            "message": (
                f"Shipping Bypasser mappings saved: {product_count} product(s), "
                f"{color_count} color mapping(s)."
            ),
            "products": document["products"],
            "product_count": product_count,
            "color_count": color_count,
        }
    )

def _build_local_work_status_payload():
    with state_lock:
        state = load_work_state()
    active = state.get("active_shift") or {}
    is_scheduled = bool(active.get("auto_clock_out_at")) and auto_clock_timer is not None
    auto_clock = _build_auto_clock_payload(state)
    return {
        "success": True,
        "capped": WORK_CLOCK_CAPPED,
        "cap_hours": WORK_CLOCK_CAP_HOURS,
        "break_minutes": WORK_CLOCK_BREAK_MINUTES,
        "default_daily_hours": WORK_CLOCK_DEFAULT_DAILY_HOURS,
        "auto_out_max_hours": WORK_CLOCK_AUTO_OUT_MAX_HOURS,
        "paycom_sync_enabled": WORK_CLOCK_SYNC_FROM_PAYCOM,
        "paycom_sync_before_clock_in": WORK_CLOCK_SYNC_BEFORE_CLOCK_IN,
        "paycom_sync_after_clock_out": WORK_CLOCK_SYNC_AFTER_CLOCK_OUT,
        "auto_timer_active": bool(auto_clock_timer),
        "auto_scheduled": is_scheduled,
        "auto_clock": auto_clock,
        "state": state,
    }


def get_work_status_payload():
    return _build_local_work_status_payload()

register_reorder_routes(
    app, enqueue_automation=enqueue_automation,
    run_reorder=run_crm_reorder_batch_queued, get_status=get_crm_reorder_status_payload,
)

register_work_routes(
    app,
    enqueue_automation=enqueue_automation,
    run_clock=run_clock,
    automation_test_catalog=AUTOMATION_TEST_CATALOG,
    run_automation_test_suite=run_automation_test_suite,
    run_slack=run_slack,
    is_trueish=_is_trueish,
    start_slack_lunch_break=start_slack_lunch_break,
    get_slack_lunch_payload=get_slack_lunch_payload,
    cancel_slack_lunch_break=cancel_slack_lunch_break,
    run_work=run_work,
    run_work_sync=run_work_sync,
    schedule_auto_clock_out_from_active_shift=schedule_auto_clock_out_from_active_shift,
    update_manual_auto_clock_out_schedule=update_manual_auto_clock_out_schedule,
    preview_work_hours_target=preview_work_hours_target,
    clear_auto_clock_out_schedule=clear_auto_clock_out_schedule,
    get_work_status_payload=get_work_status_payload,
    start_crm_run=start_crm_run,
    run_crm_run_queued=run_crm_run_queued,
    get_crm_status_payload=get_crm_status_payload,
    get_crm_state_payload=get_crm_state_payload,
    clear_crm_history=clear_crm_history,
    start_crm_address_run=start_crm_address_run,
    run_crm_address_run_queued=run_crm_address_run_queued,
    get_crm_address_status_payload=get_crm_address_status_payload,
    get_crm_address_state_payload=get_crm_address_state_payload,
    clear_crm_address_history=clear_crm_address_history,
    set_crm_address_filter=set_crm_address_filter,
    update_crm_address_preferences=update_crm_address_preferences,
    start_crm_order_goods_run=start_crm_order_goods_run,
    run_crm_order_goods_run_queued=run_crm_order_goods_run_queued,
    get_crm_order_goods_status_payload=get_crm_order_goods_status_payload,
    update_crm_order_goods_preferences=update_crm_order_goods_preferences,
    start_crm_shipping_bypasser_run=start_crm_shipping_bypasser_run,
    run_crm_shipping_bypasser_run_queued=run_crm_shipping_bypasser_run_queued,
    get_crm_shipping_bypasser_status_payload=get_crm_shipping_bypasser_status_payload,
    start_crm_push_back_run=start_crm_push_back_run,
    run_crm_push_back_run_queued=run_crm_push_back_run_queued,
    get_crm_push_back_status_payload=get_crm_push_back_status_payload,
    open_sanmar_cart_browser=open_sanmar_cart_browser,
    start_crm_product_separator_run=start_crm_product_separator_run,
    run_crm_product_separator_run_queued=run_crm_product_separator_run_queued,
    get_crm_product_separator_status_payload=get_crm_product_separator_status_payload,
    start_crm_auto_splitter_run=start_crm_auto_splitter_run,
    run_crm_auto_splitter_run_queued=run_crm_auto_splitter_run_queued,
    get_crm_auto_splitter_status_payload=get_crm_auto_splitter_status_payload,
    clear_crm_auto_splitter_history=clear_crm_auto_splitter_history,
    start_crm_mass_emailer_run=start_crm_mass_emailer_run,
    run_crm_mass_emailer_run_queued=run_crm_mass_emailer_run_queued,
    get_crm_mass_emailer_status_payload=get_crm_mass_emailer_status_payload,
    clear_crm_mass_emailer_history=clear_crm_mass_emailer_history,
    queue_crm_sheet_scanner_retry_order=queue_crm_sheet_scanner_retry_order,
    start_crm_processing_run=start_crm_processing_run,
    run_crm_processing_run_queued=run_crm_processing_run_queued,
    get_crm_processing_status_payload=get_crm_processing_status_payload,
    get_crm_processing_state_payload=get_crm_processing_state_payload,
    update_crm_processing_preferences=update_crm_processing_preferences,
)

register_system_routes(
    app,
    enqueue_automation=enqueue_automation,
    read_desktop_metrics=read_desktop_metrics,
    get_power_countdown_payload=get_power_countdown_payload,
    cancel_power_countdown=cancel_power_countdown,
    trigger_pc_shutdown=trigger_pc_shutdown,
    trigger_pc_sleep=trigger_pc_sleep,
    trigger_pc_restart=trigger_pc_restart,
    trigger_pc_restart_explorer=trigger_pc_restart_explorer,
    schedule_power_countdown=schedule_power_countdown,
    schedule_power_at_datetime=schedule_power_at_datetime,
    resolve_power_schedule_datetime=_resolve_power_schedule_datetime,
    safe_float=_safe_float,
    platform_capabilities=lambda: get_platform_snapshot().capabilities,
    cancel_scheduled_power_tasks=cancel_scheduled_power_tasks,
)

register_connectivity_routes(
    app,
    clipboard_runtime=clipboard_runtime,
    authenticate_peer_request=authenticate_clipboard_peer_request,
)


def create_tray_icon():
    img = Image.new("RGB", (64, 64), "black")
    draw = ImageDraw.Draw(img)
    draw.ellipse((8, 8, 56, 56), fill="green")
    return img


def _tray_auto_out_label(_item):
    return tray_auto_out_text


def _tray_auto_out_visible(_item):
    return bool(tray_auto_out_active)


def _tray_week_hours_label(_item):
    return tray_week_hours_text


def _tray_power_countdown_label(_item):
    payload = get_power_countdown_payload()
    if payload.get("active"):
        return f"System countdown: {payload.get('action_label')} in {payload.get('remaining_text')}"
    return "System countdown: not scheduled"


def _tray_power_countdown_visible(_item):
    payload = get_power_countdown_payload()
    return bool(payload.get("active"))


def _tray_power_cancel_enabled(_item):
    payload = get_power_countdown_payload()
    return bool(payload.get("active"))


def tray_open_control_panel(icon, item):
    del icon, item
    open_control_panel()


def _restart_server_process():
    try:
        create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        hidden_launcher = os.path.join(SCRIPT_DIR, "start_server_hidden.vbs")
        if os.name == "nt" and os.path.exists(hidden_launcher):
            subprocess.Popen(
                ["wscript.exe", hidden_launcher],
                cwd=SCRIPT_DIR,
                creationflags=create_no_window,
            )
            return True, "Server restart requested (hidden launcher)."

        if sys.platform == "darwin":
            launchd_target = f"gui/{os.getuid()}/com.workautomation.server"
            probe = subprocess.run(
                ["launchctl", "print", launchd_target],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if probe.returncode == 0:
                subprocess.Popen(
                    ["launchctl", "kickstart", "-k", launchd_target],
                    start_new_session=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return True, "macOS LaunchAgent restart requested."

        python_exe = _resolve_windowless_python() if os.name == "nt" else sys.executable
        sync_script = os.path.join(SCRIPT_DIR, "safe_sync.py")
        cmd = [python_exe, sync_script, "start"]
        process_options = {"cwd": SCRIPT_DIR, "creationflags": create_no_window}
        if os.name != "nt":
            process_options["start_new_session"] = True
        subprocess.Popen(cmd, **process_options)
        return True, "Safe Sync & Start restart requested."
    except Exception as e:
        return False, f"Server restart failed: {e}"


def tray_restart_server(icon, item):
    del item
    ok, msg = _restart_server_process()
    if not ok:
        notify_user("Server Restart Failed", msg)
        return
    notify_user("Server Restart", "Restarting server now.")
    cancel_auto_clock_out_timer()
    cancel_power_countdown(audit=False)
    cancel_slack_lunch_break(audit=False)
    close_desktop_metrics_runtime()
    icon.stop()
    os._exit(0)


def tray_sleep(icon, item):
    del icon, item
    cancel_power_countdown(audit=False)
    _run_async_with_notification("PC Sleep", trigger_pc_sleep)


def tray_restart(icon, item):
    del icon, item
    cancel_power_countdown(audit=False)
    _run_async_with_notification("PC Restart", trigger_pc_restart)


def tray_shutdown(icon, item):
    del icon, item
    cancel_power_countdown(audit=False)
    _run_async_with_notification("PC Shutdown", trigger_pc_shutdown)


def tray_cancel_power_countdown(icon, item):
    del icon, item
    ok, msg = cancel_power_countdown(audit=True)
    notify_user("Power Countdown Cancel", msg if ok else "Countdown cancel failed.")


def on_exit(icon, _item=None):
    cancel_auto_clock_out_timer()
    cancel_power_countdown(audit=False)
    cancel_slack_lunch_break(audit=False)
    close_desktop_metrics_runtime()
    clipboard_runtime.stop()
    icon.stop()
    os._exit(0)


def _acquire_server_singleton():
    """Hold a lifetime lock on macOS so launchd/update races leave one server."""
    global server_singleton_handle
    if sys.platform != "darwin":
        return True
    try:
        import fcntl

        lock_path = state_file("server.lock")
        os.makedirs(os.path.dirname(lock_path), exist_ok=True)
        handle = open(lock_path, "a+b")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return False
        server_singleton_handle = handle
        return True
    except Exception as exc:
        logger.error("Could not acquire the macOS server singleton lock: %s", exc)
        return False


def _stop_orphan_mac_server_processes():
    if sys.platform != "darwin":
        return 0
    try:
        import psutil

        server_path = os.path.realpath(os.path.abspath(__file__))
        current_pid = os.getpid()
        matches = []
        for process in psutil.process_iter(["pid", "cmdline"]):
            if process.pid == current_pid:
                continue
            command = list(process.info.get("cmdline") or [])
            if any(os.path.realpath(os.path.abspath(arg)) == server_path for arg in command if str(arg).endswith("server.py")):
                matches.append(process)
        for process in matches:
            process.terminate()
        _gone, alive = psutil.wait_procs(matches, timeout=5)
        for process in alive:
            process.kill()
        if matches:
            logger.warning("Stopped %s orphan macOS dashboard process(es).", len(matches))
        return len(matches)
    except Exception as exc:
        logger.warning("Could not stop orphan macOS dashboard processes: %s", exc)
        return 0


def _process_runs_this_server(process):
    """Return whether ``process`` launched this workspace's server.py.

    The Windows venv launcher commonly records only the relative argument
    ``server.py``. Resolve it against the process working directory instead of
    requiring the absolute workspace path to appear in the command line.
    """
    try:
        command = [str(arg or "") for arg in process.cmdline()]
        process_cwd = process.cwd()
    except Exception:
        return False

    expected = os.path.normcase(os.path.realpath(os.path.abspath(__file__)))
    for argument in command[1:]:
        clean = argument.strip().strip('"').strip("'")
        if os.path.basename(clean).lower() != "server.py":
            continue
        candidate = clean if os.path.isabs(clean) else os.path.join(process_cwd, clean)
        if os.path.normcase(os.path.realpath(os.path.abspath(candidate))) == expected:
            return True
    return False


def kill_existing_server(port=SERVER_PORT):
    try:
        import psutil

        candidate_pids = {
            connection.pid
            for connection in psutil.net_connections(kind="tcp")
            if connection.pid
            and connection.status == psutil.CONN_LISTEN
            and connection.laddr
            and connection.laddr.port == int(port)
        }
        for pid in candidate_pids:
            if pid == os.getpid():
                continue
            process = psutil.Process(pid)
            if not _process_runs_this_server(process):
                logger.error("Port %s is occupied by an unrelated process %s; it was not stopped.", port, pid)
                continue
            if os.name == "nt":
                # Do not use taskkill /T here. During an in-app restart, the
                # replacement server is launched as a descendant of the old
                # server. Killing the old process tree therefore kills the
                # replacement too and leaves the dashboard offline. Update
                # safety already prevents restarts while workers are active,
                # so only the listening server PID needs to be terminated.
                result = subprocess.run(
                    ["taskkill", "/F", "/PID", str(pid)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if result.returncode != 0 and psutil.pid_exists(pid):
                    detail = (result.stderr or result.stdout or "taskkill failed").strip()
                    raise RuntimeError(f"Could not stop previous server process {pid}: {detail}")
            else:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except psutil.TimeoutExpired:
                    process.kill()

        listeners = set(candidate_pids)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            listeners = {
                connection.pid
                for connection in psutil.net_connections(kind="tcp")
                if connection.pid
                and connection.status == psutil.CONN_LISTEN
                and connection.laddr
                and connection.laddr.port == int(port)
                and connection.pid != os.getpid()
            }
            if not listeners:
                return True
            time.sleep(0.1)
        raise RuntimeError(
            f"Previous dashboard listener(s) on port {port} did not exit: {sorted(listeners)}"
        )
    except Exception as e:
        logger.warning("Could not check for existing server: %s", e)
        return False

def _safe_sync_before_direct_start():
    """Make a direct server.py launch as safe as the OS startup launchers."""
    if str(os.environ.get("AUTOMATION_SAFE_SYNC_COMPLETED") or "").strip() == "1":
        return
    from safe_sync import sync_repository

    result = sync_repository(SCRIPT_DIR)
    message = str(result.get("message") or "").strip()
    if result.get("updated"):
        env = os.environ.copy()
        env["AUTOMATION_SAFE_SYNC_COMPLETED"] = "1"
        env.pop("AUTOMATION_VERSION_BLOCK_REASON", None)
        os.execve(sys.executable, [sys.executable, os.path.abspath(__file__)], env)
    if result.get("blocked"):
        os.environ["AUTOMATION_VERSION_BLOCK_REASON"] = message or "Safe Sync could not verify the latest version."
    else:
        os.environ["AUTOMATION_SAFE_SYNC_COMPLETED"] = "1"



if __name__ == "__main__":
    _safe_sync_before_direct_start()
    if not _acquire_server_singleton():
        logger.info("Another macOS dashboard server already owns the singleton lock; exiting duplicate process.")
        raise SystemExit(0)
    # The singleton lock makes a second dashboard instance impossible on macOS.
    # Do not enumerate and terminate listeners there: macOS can deny inspection
    # of another process, which previously made a healthy restart fail closed.
    # Windows still needs explicit listener cleanup because it has no singleton.
    if sys.platform != "darwin" and not kill_existing_server():
        raise SystemExit("Could not stop the previous dashboard server safely.")
    configure_server_logging()
    reload_runtime_config()
    maintenance = run_startup_maintenance(config_module)
    if maintenance.get("removed_files"):
        logger.info(
            "Pruned %s old/excess screenshot artifact(s), reclaiming %.2f MB.",
            maintenance["removed_files"],
            maintenance["removed_bytes"] / (1024 * 1024),
        )
    initialize_app_security()
    clipboard_runtime.start()
    ensure_crm_state_file()
    ensure_crm_processing_state_file()
    restore_automation_queue()
    restore_auto_clock_out_timer_from_state()
    _ensure_automation_queue_worker()
    start_version_monitor()

    logger.info("Paycom Automation Server starting on http://%s:%s", SERVER_BIND_HOST, SERVER_PORT)
    logger.info("Endpoints:")
    logger.info("  GET      http://<your-pc-ip>:%s/ui", SERVER_PORT)
    logger.info("  GET      http://<your-pc-ip>:%s/api/metrics", SERVER_PORT)
    logger.info("  GET      http://<your-pc-ip>:%s/api/server-runtime", SERVER_PORT)
    logger.info("  GET      http://<your-pc-ip>:%s/api/console", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/automation/force-stop", SERVER_PORT)
    logger.info("  GET/POST http://<your-pc-ip>:%s/api/config", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/clock/test/in", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/clock/test/out", SERVER_PORT)
    logger.info("  GET      http://<your-pc-ip>:%s/automation/test-options", SERVER_PORT)
    logger.info("  POST     http://<your-pc-ip>:%s/automation/test-suite", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/slack/in", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/slack/out", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/slack/lunch", SERVER_PORT)
    logger.info("  GET      http://<your-pc-ip>:%s/slack/lunch/status", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/slack/lunch/cancel", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/work/in", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/work/out", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/work/sync", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/work/schedule", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/work/update-schedule", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/work/cancel-schedule", SERVER_PORT)
    logger.info("  GET      http://<your-pc-ip>:%s/work/status", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/crm/process", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/crm/process/rush", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/crm/process/high-value", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/crm/process/free-ship", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/crm/process/all", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/crm/process/813", SERVER_PORT)
    logger.info("  GET      http://<your-pc-ip>:%s/crm/process/status", SERVER_PORT)
    logger.info("  POST     http://<your-pc-ip>:%s/crm/process/preferences", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/crm/order-goods", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/crm/order-goods/dry-run", SERVER_PORT)
    logger.info("  GET      http://<your-pc-ip>:%s/crm/order-goods/status", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/crm/shipping-bypasser", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/crm/shipping-bypasser/dry-run", SERVER_PORT)
    logger.info("  GET      http://<your-pc-ip>:%s/crm/shipping-bypasser/status", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/crm/shipping-bypasser/sanmar-cart/open", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/crm/auto-splitter", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/crm/auto-splitter/dry-run", SERVER_PORT)
    logger.info("  GET      http://<your-pc-ip>:%s/crm/auto-splitter/status", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/pc/sleep", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/pc/restart", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/pc/restart-explorer", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/pc/shutdown", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/pc/schedule", SERVER_PORT)
    logger.info("  POST/GET http://<your-pc-ip>:%s/pc/cancel-schedule", SERVER_PORT)
    logger.info("  GET      http://<your-pc-ip>:%s/pc/status", SERVER_PORT)

    threading.Thread(
        target=lambda: app.run(host=SERVER_BIND_HOST, port=SERVER_PORT, use_reloader=False),
        daemon=True,
    ).start()

    icon = pystray.Icon(
        "paycom_server",
        create_tray_icon(),
        "Paycom Server",
        menu=pystray.Menu(
            pystray.MenuItem("Open Control Panel", tray_open_control_panel, default=True),
            pystray.MenuItem(_tray_auto_out_label, None, enabled=False, visible=_tray_auto_out_visible),
            pystray.MenuItem(_tray_power_countdown_label, None, enabled=False, visible=_tray_power_countdown_visible),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Restart Server", tray_restart_server),
            pystray.MenuItem("Exit Server", on_exit),
        ),
    )

    tray_icon_ref = icon
    with state_lock:
        refresh_tray_status_from_state(load_work_state())
    icon.run()
