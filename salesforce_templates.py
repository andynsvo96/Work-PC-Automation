"""Machine-local editable Salesforce email templates, separate from captures."""

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
import threading
from uuid import uuid4

from runtime_paths import STATE_DIR
from salesforce_email_html import clean_email_html


MAX_BODY_BYTES = 1_000_000
MAX_LIBRARY_BYTES = 32 * 1024 * 1024
EDITABLE_FIELDS = ("name", "subject", "body_html")
_WORKFLOW_TEMPLATE_LOCK = threading.RLock()
STOCK_SWAP_TEMPLATE_NAME = "[AUTO] Stock Swap"
STOCK_SWAP_TEMPLATE = {
    "id": "builtin_stock_swap",
    "name": STOCK_SWAP_TEMPLATE_NAME,
    "subject": "Order #[ORDER-NUMBER] - Stock Swap",
    "body_html": (
        "<p>Hello,</p><p>Due to stock availability, we have swapped the following item(s):</p>"
        "<p>[STOCK]</p><p>Your comparable replacement item(s):</p><p>[PRODUCT]</p>"
        "<p>Thank you for your understanding.</p>"
    ),
}
UNRESPONSIVE_CANCEL_TEMPLATE_NAME = "[AUTO] CANCEL - Unresponsive"
STOCK_ISSUE_ITEM_TEMPLATE_NAME = "[AUTO] STOCK - Item"
STOCK_ISSUE_COMBINED_TEMPLATE_NAME = "[AUTO] STOCK - Combined Reachout"
STOCK_REACHOUT_COPY = {
    "extension": ("Extension Required", "We’d like to ask for [BUSINESS-DAYS] to fulfill this item [AFFECTED-SIZES].",
                  ("[BUSINESS-DAYS]", "[AFFECTED-SIZES]")),
    "color": ("Suggest Different Color", "This item is currently out of stock [AFFECTED-SIZES]. "
              "We can offer the same style in [SUGGESTION].", ("[AFFECTED-SIZES]", "[SUGGESTION]")),
    "size": ("Suggest Different Size", "This item is currently out of stock [AFFECTED-SIZES]. "
             "We can offer [SUGGESTION] in the same style and color.", ("[AFFECTED-SIZES]", "[SUGGESTION]")),
    "item": ("Suggest Different Item", "This item is currently out of stock [AFFECTED-SIZES]. "
             "We can offer [SUGGESTION] instead.", ("[AFFECTED-SIZES]", "[SUGGESTION]")),
    "swap": ("Stock Swap", "We replaced [SWAPPED-UNITS] with [REPLACEMENT].",
             ("[SWAPPED-UNITS]", "[REPLACEMENT]")),
    "reply_suggestions": ("Suggestions", "Please let us know if the suggested options work for you.", ()),
    "reply_mixed": ("Suggestions and an extension",
                    "Please let us know if the suggested options and the additional time work for you.", ()),
    "reply_extension": ("An extension and a saved swap",
                        "Please let us know if the additional time would work for you.", ()),
}
_COPY_TOKEN = re.compile(r"\[[A-Z][A-Z0-9_-]*\]", re.IGNORECASE)
_ORIGINAL_COMBINED_REACHOUT_BODY = (
    "<p>Hello,</p>"
    "<p>We’re reaching out with a stock update for your RushOrderTees order.</p>"
    "<p>[STOCK-ISSUES]</p>"
    "<p>[CUSTOMER-REPLY]</p>"
    "<p>Thank you,<br>The RushOrderTees Team</p>"
)
STOCK_ISSUE_COMBINED_TEMPLATE = {
    "id": "builtin_stock_issue_combined",
    "name": STOCK_ISSUE_COMBINED_TEMPLATE_NAME,
    "subject": "RushOrderTees Order #[ORDER-NUMBER] - Stock Update",
    "body_html": (
        "<p>Thank you for placing your order with RushOrderTees!</p>"
        "<p>We’re reaching out about the availability of some items on your order. "
        "We’re sorry for the inconvenience and would like to help find a solution that works for you.</p>"
        "<p>[STOCK-ISSUES]</p>"
        "<p>[CUSTOMER-REPLY] You can reply to this email or call us at <strong>(800) 620-1233</strong>. "
        "If you’d like to talk through other options, we’re happy to help.</p>"
        "<p>Thank you for choosing RushOrderTees. We appreciate your business "
        "and look forward to hearing from you.</p>"
        '<p><img alt="RushOrderTees" '
        'src="https://printfly.file.force.com/file-asset-public/Image_20220312_122807png?oid=00D460000015Uu9" '
        'style="width: 252px; max-width: 100%; height: auto;"></p>'
    ),
}
ORDER_EMAIL_TEMPLATES = {
    "unresponsive_cancel": {
        "id": "builtin_unresponsive_cancel",
        "name": UNRESPONSIVE_CANCEL_TEMPLATE_NAME,
        "subject": "Order #[ORDER-NUMBER] - Unresponsive",
        "body_html": "<p>Placeholder: add your unresponsive cancellation email copy here.</p>",
    },
    "stock_issue_item": {
        "id": "builtin_stock_issue_item",
        "name": STOCK_ISSUE_ITEM_TEMPLATE_NAME,
        "subject": "Order #[ORDER-NUMBER] - Stock Issue",
        "body_html": (
            "<p>Placeholder introduction.</p><p>Current item: [STOCK]</p>"
            "<p>Suggested replacement: [PRODUCT]</p><p>Placeholder closing.</p>"
        ),
    },
    "stock_issue_combined": STOCK_ISSUE_COMBINED_TEMPLATE,
}


def default_template_store():
    """Use the same machine-local library for Settings and every email worker."""
    return SalesforceTemplateStore(
        Path(STATE_DIR) / "salesforce_templates.json",
        Path(STATE_DIR) / "salesforce_email_templates_capture",
        include_stock_swap=True,
        include_order_email_templates=True,
    )


class TemplateLibraryError(ValueError):
    pass


class TemplateConflict(TemplateLibraryError):
    pass


class TemplateNotFound(TemplateLibraryError):
    pass


def _revision(template):
    values = {key: template[key] for key in ("id", *EDITABLE_FIELDS)}
    if "stock_reachout_copy" in template:
        values["stock_reachout_copy"] = template["stock_reachout_copy"]
    return sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _stock_reachout_copy(values):
    if not isinstance(values, dict) or values.keys() - STOCK_REACHOUT_COPY.keys():
        raise TemplateLibraryError("The combined stock wording contains an unrecognized field.")
    overrides = {}
    for key, (label, default, required) in STOCK_REACHOUT_COPY.items():
        if key not in values:
            continue
        value = values[key]
        if (not isinstance(value, str) or not value.strip() or len(value) > 1200
                or any(ord(char) < 32 and char != "\n" for char in value)):
            raise TemplateLibraryError(f"{label} needs plain text under 1,200 characters.")
        tokens = set(_COPY_TOKEN.findall(value))
        if tokens - set(required):
            raise TemplateLibraryError(f"{label} contains an unsupported placeholder.")
        if set(required) - tokens:
            raise TemplateLibraryError(f"{label} must keep {' and '.join(required)}.")
        value = value.strip()
        if value != default:
            overrides[key] = value
    return overrides


def fill_stock_reachout_copy(overrides, key, **values):
    """Substitute selected stock details into a plain-text sentence."""
    source = overrides.get(key, STOCK_REACHOUT_COPY[key][1])
    return _COPY_TOKEN.sub(lambda match: values[match[0][1:-1].lower().replace("-", "_")], source)


def _validate_fields(values):
    if not isinstance(values, dict):
        raise TemplateLibraryError("Template must be an object.")
    result = {}
    for key, label, limit in (("name", "Template name", 200), ("subject", "Title", 500)):
        value = values.get(key)
        if not isinstance(value, str) or not value.strip():
            raise TemplateLibraryError(f"{label} is required.")
        if len(value) > limit or any(ord(char) < 32 for char in value):
            raise TemplateLibraryError(f"{label} must be one line, with at most {limit} characters.")
        try:
            value.encode("utf-8")
        except UnicodeError as exc:
            raise TemplateLibraryError(f"{label} contains invalid Unicode.") from exc
        result[key] = value
    body = values.get("body_html")
    if not isinstance(body, str) or not body.strip():
        raise TemplateLibraryError("Email body is required.")
    try:
        body_size = len(body.encode("utf-8"))
    except UnicodeError as exc:
        raise TemplateLibraryError("Email body contains invalid Unicode.") from exc
    if body_size > MAX_BODY_BYTES:
        raise TemplateLibraryError("Email body must be smaller than 1 MB.")
    result["body_html"] = clean_email_html(body)
    if "stock_reachout_copy" in values:
        result["stock_reachout_copy"] = _stock_reachout_copy(values["stock_reachout_copy"])
    return result


class SalesforceTemplateStore:
    def __init__(self, path, capture_root=None, *, include_stock_swap=False, include_order_email_templates=False):
        self.path = Path(path)
        self.capture_root = Path(capture_root) if capture_root is not None else None
        self._lock = _WORKFLOW_TEMPLATE_LOCK if include_stock_swap or include_order_email_templates else threading.RLock()
        self.include_stock_swap = include_stock_swap
        self.include_order_email_templates = include_order_email_templates

    @staticmethod
    def _read_json(path):
        try:
            if path.stat().st_size > MAX_LIBRARY_BYTES:
                raise TemplateLibraryError("The local template library is too large.")
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except (json.JSONDecodeError, UnicodeError) as exc:
            raise TemplateLibraryError("The local template library contains invalid JSON. Restore it before editing.") from exc

    def _write(self, document, *, backup=False):
        content = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
        if len(content.encode("utf-8")) > MAX_LIBRARY_BYTES:
            raise TemplateLibraryError("The local template library would exceed 32 MB.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        pending = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                             dir=self.path.parent, prefix=self.path.name + ".",
                                             suffix=".tmp", delete=False) as stream:
                pending = Path(stream.name)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            if backup and self.path.exists():
                backup_path = self.path.with_suffix(self.path.suffix + ".bak")
                # Retain a complete previous version without moving the active file.
                with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=backup_path.name + ".",
                                                 suffix=".tmp", delete=False) as stream:
                    backup_pending = Path(stream.name)
                    try:
                        stream.write(self.path.read_bytes())
                        stream.flush()
                        os.fsync(stream.fileno())
                    except BaseException:
                        stream.close()
                        backup_pending.unlink(missing_ok=True)
                        raise
                try:
                    os.replace(backup_pending, backup_path)
                finally:
                    backup_pending.unlink(missing_ok=True)
            os.replace(pending, self.path)
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)

    def _initialize(self):
        if self.path.exists() or self.capture_root is None:
            return
        captures = sorted(self.capture_root.glob("*/email_templates.json"), reverse=True)
        if not captures:
            return
        snapshot = self._read_json(captures[0])
        if not isinstance(snapshot, dict) or not snapshot:
            raise TemplateLibraryError("The captured template library is invalid.")
        templates = []
        for name, entry in snapshot.items():
            if not isinstance(entry, dict) or entry.get("name", name) != name:
                raise TemplateLibraryError("The captured template names do not match their records.")
            if not name.startswith("[AUTO]"):
                continue
            fields = _validate_fields({**entry, "name": name})
            template_id = entry.get("salesforce_id") or "local_" + sha256(name.encode()).hexdigest()[:24]
            templates.append({"id": template_id, **fields})
        document = {"schema_version": 1, "templates": templates}
        self._validate_document(document)
        self._write(document)

    @staticmethod
    def _validate_document(document):
        if not isinstance(document, dict) or document.get("schema_version") != 1:
            raise TemplateLibraryError("The local template library has an unsupported format.")
        templates = document.get("templates")
        if not isinstance(templates, list) or len(templates) > 500:
            raise TemplateLibraryError("The local template library must contain a list of up to 500 templates.")
        ids, names = set(), {}
        for template in templates:
            if not isinstance(template, dict):
                raise TemplateLibraryError("A local template record is invalid.")
            template_id = template.get("id")
            if not isinstance(template_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", template_id):
                raise TemplateLibraryError("A local template ID is invalid.")
            fields = _validate_fields(template)
            name_key = fields["name"].strip().casefold()
            aliases = template.get("previous_names", [])
            if (not isinstance(aliases, list) or len(aliases) > 500
                    or any(not isinstance(value, str) or not value.strip() or len(value) > 200
                           or any(ord(char) < 32 for char in value) for value in aliases)):
                raise TemplateLibraryError("A local template's previous names are invalid.")
            keys = {name_key, *(value.strip().casefold() for value in aliases)}
            if template_id in ids or any(key in names for key in keys):
                raise TemplateLibraryError("Template IDs and names must be unique.")
            ids.add(template_id)
            names.update({key: template_id for key in keys})
        return document

    def _load(self):
        self._initialize()
        document = (self._validate_document(self._read_json(self.path)) if self.path.exists()
                    else {"schema_version": 1, "templates": []})
        defaults = {"stock_swap": STOCK_SWAP_TEMPLATE} if self.include_stock_swap else {}
        needs_write = False
        if self.include_order_email_templates:
            defaults.update(ORDER_EMAIL_TEMPLATES)
        if defaults:
            initialized = document.get("initialized_workflow_templates", [])
            if not isinstance(initialized, list) or any(not isinstance(key, str) for key in initialized):
                raise TemplateLibraryError("The template initialization history is invalid.")
            pending = [(key, template) for key, template in defaults.items() if key not in initialized]
            for key, template in pending:
                # Seed once. Edits, renames, and deliberate removal survive reloads.
                if not any(
                    item["id"] == template["id"] or template["name"].casefold() in {
                        item["name"].strip().casefold(),
                        *(name.strip().casefold() for name in item.get("previous_names", [])),
                    } for item in document["templates"]
                ):
                    document["templates"].append(dict(template))
            if pending:
                document["initialized_workflow_templates"] = [*initialized, *(key for key, _template in pending)]
                needs_write = True
        for template in document["templates"]:
            cleaned = clean_email_html(template["body_html"])
            if (self.include_order_email_templates
                    and template["id"] == STOCK_ISSUE_COMBINED_TEMPLATE["id"]
                    and cleaned == _ORIGINAL_COMBINED_REACHOUT_BODY):
                cleaned = STOCK_ISSUE_COMBINED_TEMPLATE["body_html"]
            if cleaned != template["body_html"]:
                template["body_html"] = cleaned
                template["updated_at"] = datetime.now(timezone.utc).isoformat()
                needs_write = True
        if needs_write:
            self._validate_document(document)
            self._write(document, backup=self.path.exists())
        return document

    @staticmethod
    def _public(template):
        result = {key: template[key] for key in ("id", *EDITABLE_FIELDS)} | {"revision": _revision(template)}
        names = (template["name"], *template.get("previous_names", []))
        if ("stock_reachout_copy" in template or template["id"] == STOCK_ISSUE_COMBINED_TEMPLATE["id"]
                or STOCK_ISSUE_COMBINED_TEMPLATE_NAME.casefold() in {name.strip().casefold() for name in names}):
            overrides = template.get("stock_reachout_copy", {})
            result["stock_reachout_copy"] = {key: overrides.get(key, default)
                                              for key, (_, default, _) in STOCK_REACHOUT_COPY.items()}
            result["stock_reachout_fields"] = [
                {"key": key, "label": label, "tokens": tokens, "reply": key.startswith("reply_")}
                for key, (label, _, tokens) in STOCK_REACHOUT_COPY.items()
            ]
        return result

    def list_templates(self):
        with self._lock:
            document = self._load()
            return [self._public(template) for template in sorted(
                document["templates"], key=lambda item: item["name"].casefold()
            )]

    def get_template(self, reference):
        """Resolve an exact ID/name; retained names keep workers bound after a rename."""
        if not isinstance(reference, str) or not reference.strip():
            raise TemplateNotFound("A local Salesforce template name is required.")
        key = reference.strip().casefold()
        with self._lock:
            document = self._load()
            matches = [template for template in document["templates"]
                       if reference == template["id"] or key in {
                           template["name"].strip().casefold(),
                           *(value.strip().casefold() for value in template.get("previous_names", [])),
                       }]
            if len(matches) != 1:
                raise TemplateNotFound(
                    f"Local Salesforce template {reference!r} was not found. "
                    "Review Settings > Salesforce Template on this computer before retrying."
                )
            return self._public(matches[0])

    def create_template(self, values):
        fields = _validate_fields(values)
        with self._lock:
            document = self._load()
            if len(document["templates"]) >= 500:
                raise TemplateLibraryError("The local template library can contain at most 500 templates.")
            if any(fields["name"].strip().casefold() in {
                    item["name"].strip().casefold(), *(name.strip().casefold() for name in item.get("previous_names", []))}
                   for item in document["templates"]):
                raise TemplateLibraryError("Another template already uses that name or used it before a rename.")
            now = datetime.now(timezone.utc).isoformat()
            # Copies receive a new identity and never inherit another template's aliases.
            template = {"id": "local_" + uuid4().hex, **fields, "created_at": now, "updated_at": now}
            document["templates"].append(template)
            self._validate_document(document)
            self._write(document, backup=True)
            return self._public(template)

    def delete_template(self, template_id, values):
        revision = values.get("revision") if isinstance(values, dict) else None
        if not isinstance(revision, str) or not revision:
            raise TemplateLibraryError("Reload the template before removing it; its revision is missing.")
        with self._lock:
            document = self._load()
            template = next((item for item in document["templates"] if item["id"] == template_id), None)
            if template is None:
                raise TemplateNotFound("Template was not found. Reload the template list.")
            if revision != _revision(template):
                raise TemplateConflict("This template changed since you opened it. Reload templates before removing it.")
            document["templates"] = [item for item in document["templates"] if item["id"] != template_id]
            self._write(document, backup=True)
            return self._public(template)

    def save_template(self, template_id, values):
        fields = _validate_fields(values)
        revision = values.get("revision")
        if not isinstance(revision, str) or not revision:
            raise TemplateLibraryError("Reload the template before saving; its revision is missing.")
        with self._lock:
            document = self._load()
            template = next((item for item in document["templates"] if item["id"] == template_id), None)
            if template is None:
                raise TemplateNotFound("Template was not found. Reload the template list.")
            if revision != _revision(template):
                raise TemplateConflict("This template changed since you opened it. Reload templates to review the latest version.")
            if any(item["id"] != template_id and fields["name"].strip().casefold() in {
                       item["name"].strip().casefold(), *(value.strip().casefold() for value in item.get("previous_names", []))}
                   for item in document["templates"]):
                raise TemplateLibraryError("Another template already uses that name or used it before a rename.")
            if any(template.get(key) != value for key, value in fields.items()):
                if template["name"].strip().casefold() != fields["name"].strip().casefold():
                    template["previous_names"] = list(dict.fromkeys([
                        *template.get("previous_names", []), template["name"],
                    ]))
                template.update(fields)
                template["updated_at"] = datetime.now(timezone.utc).isoformat()
                self._validate_document(document)
                self._write(document, backup=True)
            return self._public(template)
