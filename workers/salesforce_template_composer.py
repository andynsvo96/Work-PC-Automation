"""Load the Settings JSON template into the active Salesforce email composer."""

from html import escape
from html.parser import HTMLParser
import ipaddress
import json
import re
from urllib.parse import urlsplit

from selenium.webdriver.support.ui import WebDriverWait

from salesforce_templates import default_template_store, TemplateLibraryError
from salesforce_email_html import clean_email_html


class TemplateComposerError(RuntimeError):
    pass


class _EmailHtml(HTMLParser):
    """Reject active browser content before displaying user-editable email HTML."""
    blocked = {
        "script", "iframe", "frame", "frameset", "object", "embed", "applet",
        "base", "meta", "link", "form", "input", "button", "textarea", "select", "svg", "math",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_style = False

    def handle_starttag(self, tag, attrs):
        if tag in self.blocked:
            raise TemplateComposerError(f"Email HTML contains unsupported active content: <{tag}>.")
        if tag == "style":
            self.in_style = True
        for name, value in attrs:
            value = value or ""
            if name.startswith("on") or name in {"srcdoc", "autofocus", "contenteditable", "formaction"}:
                raise TemplateComposerError(f"Email HTML contains an unsupported {name} attribute.")
            if name == "style":
                self._check_css(value)
            if name == "href" and value and not _safe_link(value):
                raise TemplateComposerError("An email hyperlink has an unsupported URL.")
            if name == "src" and (tag != "img" or not _public_image(value)):
                raise TemplateComposerError("Email images must use public HTTPS URLs.")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False

    @staticmethod
    def _check_css(value):
        if re.search(r"url\s*\(|@import|expression\s*\(|behavior\s*:|-moz-binding|\\", value, re.I):
            raise TemplateComposerError("Email styles cannot load resources or execute browser content.")

    def handle_data(self, data):
        if self.in_style:
            self._check_css(data)


def _safe_link(value):
    value = value.strip()
    if re.fullmatch(r"\[[A-Z][A-Z0-9_-]*\]", value) or value.startswith("#"):
        return True
    value = re.sub(r"[\x00-\x20]", "", value)
    try:
        return urlsplit(value).scheme.lower() in {"https", "http", "mailto", "tel"}
    except ValueError:
        return False


def _public_image(value):
    try:
        url = urlsplit(value)
        host = (url.hostname or "").lower().rstrip(".")
        if (url.scheme.lower() != "https" or url.username or url.password or "." not in host
                or re.search(r"(?:^|\.)(?:localhost|local|internal|lan|home)$", host)):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return (not host.startswith("[") and ":" not in host
                    and not re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*", host))
    except ValueError:
        return False


COMPOSER_SCRIPT = r"""
function walk(root, out=[]) {
  for (const node of root.querySelectorAll('*')) {
    out.push(node);
    if (node.shadowRoot) walk(node.shadowRoot, out);
  }
  return out;
}
function visible(node) {
  if (!node.getClientRects().length) return false;
  const style = node.ownerDocument.defaultView.getComputedStyle(node);
  return style.display !== 'none' && style.visibility !== 'hidden';
}
const fields = walk(document).filter(node => /^(INPUT|TEXTAREA)$/.test(node.tagName) && visible(node)
  && /subject/i.test([node.placeholder, node.name, node.getAttribute('aria-label')].join(' ')));
if (fields.length !== 1) return {error: 'Expected exactly one visible email subject field.'};
const subject = fields[0];
const composer = subject.closest('[role="dialog"],.slds-docked-composer,.modal-container');
if (!composer) return {error: 'The email subject is outside a Salesforce composer.'};
if (arguments.length) {
  const value = arguments[0], view = subject.ownerDocument.defaultView;
  const proto = subject.tagName === 'TEXTAREA' ? view.HTMLTextAreaElement.prototype : view.HTMLInputElement.prototype;
  subject.focus();
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(subject, value);
  subject.dispatchEvent(new view.InputEvent('input', {bubbles:true, inputType:'insertFromPaste', data:value}));
  subject.dispatchEvent(new view.Event('change', {bubbles:true}));
  subject.blur();
  if (subject.value !== value) return {error: 'The local template title did not remain in the email subject.'};
}
// Lightning can expose DOM wrappers that ChromeDriver cannot serialize as
// WebElements. Keep ownership in this page and return only native frame indexes.
function selectorPath(node) {
  const path = [];
  for (let target = node; target; target = target.getRootNode().host) {
    const pieces = [];
    for (let element = target; element; element = element.parentElement) {
      const siblings = element.parentNode.children;
      const index = Array.prototype.indexOf.call(siblings, element) + 1;
      pieces.unshift(`${element.localName}:nth-child(${index})`);
    }
    path.unshift(pieces.join(' > '));
  }
  return path;
}
const frames = [], indexes = new Set();
for (const frame of walk(composer).filter(node => node.tagName === 'IFRAME' && visible(node))) {
  const index = Array.from({length: window.length}, (_, index) => index)
    .find(index => window[index] === frame.contentWindow);
  const selectors = index === undefined ? selectorPath(frame) : [];
  const key = index === undefined ? JSON.stringify(selectors) : `index:${index}`;
  if (!indexes.has(key)) frames.push({index: index ?? null, selectors, title: frame.title || ''});
  indexes.add(key);
}
return {subject_value: subject.value, frames};
"""


EDITOR_SCRIPT = r"""
const editors = Object.values((window.CKEDITOR && window.CKEDITOR.instances) || {})
  .filter(editor => editor.status === 'ready' && !editor.readOnly && editor.container
    && editor.container.$.getClientRects().length);
return editors.map(editor => ({name: editor.name, mode: editor.mode, source: !!editor.commands.source}));
"""


VERIFY_SCRIPT = r"""
const editor = window.CKEDITOR.instances[arguments[0]];
const expected = new DOMParser().parseFromString(arguments[1], 'text/html');
const actual = editor.document.$;
const clean = value => String(value || '').replace(/\s+/g, ' ').trim();
function text(root) {
  if (root.nodeType === 3) return root.nodeValue;
  if (root.nodeType === 1 && /^(SCRIPT|STYLE)$/.test(root.tagName)) return '';
  const parts = Array.from(root.childNodes).map(text).join('');
  return root.nodeType === 1 && /^(P|DIV|LI|OL|UL|BR|BODY|TABLE|TR|TD|H[1-6])$/.test(root.tagName)
    ? ' ' + parts + ' ' : parts;
}
const links = doc => Array.from(doc.body.querySelectorAll('a')).map(node =>
  [node.getAttribute('href'), clean(node.textContent)]);
const images = doc => Array.from(doc.body.querySelectorAll('img')).map(node =>
  [node.getAttribute('src'), node.getAttribute('alt') || '']);
const bold = doc => Array.from(doc.body.querySelectorAll('b,strong')).map(node => clean(node.textContent));
const counts = doc => ['ol','ul','li'].map(tag => doc.body.querySelectorAll(tag).length);
return {
  text_matches: clean(text(expected.body)) === clean(text(actual.body)),
  links_match: JSON.stringify(links(expected)) === JSON.stringify(links(actual)),
  images_match: JSON.stringify(images(expected)) === JSON.stringify(images(actual)),
  bold_match: JSON.stringify(bold(expected)) === JSON.stringify(bold(actual)),
  lists_match: JSON.stringify(counts(expected)) === JSON.stringify(counts(actual)),
  body: clean(actual.body.innerText || actual.body.textContent), body_html: editor.getData()
};
"""


class _EditorContext:
    """Run scalar editor commands in its owned frame without WebDriver elements."""

    def __init__(self, driver, frame):
        self.driver = driver
        self.frame = frame
        self.window = driver.current_window_handle

    def execute_script(self, script, *args):
        if self.driver.current_window_handle != self.window:
            raise TemplateComposerError('The Salesforce email tab changed during template loading.')
        invocation = '(function(){\n' + script + '\n}).apply(null,' + json.dumps(args) + ')'
        expression = r'''(() => {
          const frame = FRAME;
          let target;
          if (frame.index !== null) target = window[frame.index];
          else {
            let root = document;
            for (const [index, selector] of frame.selectors.entries()) {
              const element = root.querySelector(selector);
              if (!element) throw new Error('The owned email editor frame is no longer present.');
              if (index === frame.selectors.length - 1) target = element.contentWindow;
              else root = element.shadowRoot;
            }
          }
          if (!target) throw new Error('The owned email editor frame is no longer present.');
          return target.eval(INVOCATION);
        })()'''.replace('FRAME', json.dumps(self.frame)).replace('INVOCATION', json.dumps(invocation))
        response = self.driver.execute_cdp_cmd('Runtime.evaluate', {
            'expression': expression, 'returnByValue': True,
        })
        if response.get('exceptionDetails'):
            details = response['exceptionDetails']
            reason = (details.get('exception') or {}).get('description') or details.get('text')
            raise TemplateComposerError(f'The Salesforce HTML editor command failed: {reason}')
        result = response.get('result') or {}
        if 'value' in result:
            return result['value']
        if result.get('type') == 'undefined':
            return None
        raise TemplateComposerError('The Salesforce HTML editor returned an unreadable result.')


def _enter_editor(driver, frames, timeout):
    """Inspect only frames owned by the one visible composer, including shadow DOM."""
    for frame in frames:
        title = frame['title']
        context = _EditorContext(driver, frame)
        if title == "CK Editor Container":
            editors = WebDriverWait(context, timeout).until(lambda browser: browser.execute_script(EDITOR_SCRIPT))
        else:
            WebDriverWait(context, timeout).until(lambda browser: browser.execute_script("return document.readyState === 'complete';"))
            editors = context.execute_script(EDITOR_SCRIPT)
        if len(editors) == 1:
            return context, editors[0]
        if len(editors) > 1:
            raise TemplateComposerError("The email composer contains multiple editable HTML editors.")
    raise TemplateComposerError("The Salesforce email HTML editor was not found in the active composer.")


def fill_template(driver, reference, *, store=None, timeout=15, replacements=None):
    """Read the current local template, paste its subject/HTML, and verify the draft.

    No template picker, clipboard, Salesforce save, or Send action is used here.
    Callers can supply literal placeholder values; HTML replacements are escaped
    as text. Workflow validation and send receipts remain with callers.
    """
    try:
        template = (store or default_template_store()).get_template(reference)
    except (TemplateLibraryError, OSError) as exc:
        raise TemplateComposerError(f"Could not load the local Salesforce template: {exc}") from exc
    # Also protect custom stores and older libraries that have not been opened in Settings.
    template = {**template, "body_html": clean_email_html(template["body_html"])}
    if replacements:
        # Replace in one pass so product text can never become another placeholder.
        pattern = re.compile("|".join(re.escape(token) for token in replacements))
        template["subject"] = pattern.sub(lambda match: str(replacements[match[0]]), template["subject"])
        template["body_html"] = pattern.sub(
            lambda match: escape(str(replacements[match[0]]), quote=True), template["body_html"])
    return fill_rendered_template(driver, template, timeout=timeout)


def validate_email_html(body_html):
    parser = _EmailHtml()
    parser.feed(body_html)
    parser.close()


def fill_rendered_template(driver, template, *, timeout=15):
    """Paste and verify a previously rendered template."""
    validate_email_html(template["body_html"])
    try:
        driver.switch_to.default_content()
        composer = driver.execute_script(COMPOSER_SCRIPT, template["subject"]) or {}
        if composer.get("error") or "subject_value" not in composer:
            raise TemplateComposerError(composer.get("error") or "The email composer was not found.")
        if composer["subject_value"] != template["subject"]:
            raise TemplateComposerError("The local template title did not remain in the email subject.")
        context, editor = _enter_editor(driver, composer.get("frames", []), timeout)
        name = editor["name"]
        if not editor["source"]:
            raise TemplateComposerError("The Salesforce email editor does not support HTML source mode.")
        context.execute_script("const e=window.CKEDITOR.instances[arguments[0]];if(e.mode!=='source')e.execCommand('source');", name)
        wait = WebDriverWait(context, timeout)
        wait.until(lambda browser: browser.execute_script(
            "const e=window.CKEDITOR.instances[arguments[0]];return e.mode==='source' && !!e.container.$.querySelector('textarea.cke_source');", name))
        exact = context.execute_script(r"""
          const e=window.CKEDITOR.instances[arguments[0]],source=e.container.$.querySelector('textarea.cke_source');
          const value=arguments[1];
          Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(source,value);
          source.dispatchEvent(new InputEvent('input',{bubbles:true,inputType:'insertFromPaste',data:value}));
          source.dispatchEvent(new Event('change',{bubbles:true}));return source.value===value;
        """, name, template["body_html"])
        if not exact:
            raise TemplateComposerError("The email HTML source paste did not match the local JSON.")
        context.execute_script("window.CKEDITOR.instances[arguments[0]].execCommand('source');", name)
        wait.until(lambda browser: browser.execute_script(
            "const e=window.CKEDITOR.instances[arguments[0]];return e.mode==='wysiwyg' && !!e.document;", name))
        context.execute_script("const e=window.CKEDITOR.instances[arguments[0]];e.updateElement();e.fire('change');e.fire('blur');", name)
        verified = context.execute_script(VERIFY_SCRIPT, name, template["body_html"]) or {}
        checks = ("text_matches", "links_match", "images_match", "bold_match", "lists_match")
        if not all(verified.get(key) for key in checks) or not verified.get("body"):
            failed = ", ".join(key for key in checks if not verified.get(key))
            raise TemplateComposerError(f"The pasted email HTML could not be verified ({failed or 'empty body'}).")
        return {"source": "local_json", "template": template["name"], "template_id": template["id"],
                "revision": template["revision"], "state": {"subject": template["subject"],
                "body": verified["body"], "body_html": verified["body_html"]}}
    except TemplateComposerError:
        raise
    except Exception as exc:
        raise TemplateComposerError(f"Could not paste the local Salesforce HTML template: {exc}") from exc
    finally:
        driver.switch_to.default_content()
