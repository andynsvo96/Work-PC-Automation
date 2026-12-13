"""Sign in to CRM order and report pages with the OS-stored CRM credential."""

from dataclasses import dataclass
import re
from urllib.parse import parse_qs, urljoin, urlsplit

from selenium.common.exceptions import StaleElementReferenceException, TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import WebDriverWait

from config import CRM_LOGIN_URL
from credential_store import CRM_CREDENTIAL_TARGET, CredentialStoreError, read_credential


GATE_FORM = "form#pfGate"
PASSWORD_FORM = "form#pfLogin"
SUBMIT = "button[type='submit'], input[type='submit'], button:not([type])"
LEGACY_USERNAME = (
    "input[name='username' i], input[name='login'], input[name='email'], input[type='email'], "
    "input[autocomplete='username'], input#username, input#login"
)
LOGIN_TITLE = re.compile(r"(?:CRM2?\s*[-:|]?\s*)?(?:sign in(?: to Printfly)?|log in|login)", re.I)


class CrmLoginError(RuntimeError):
    """CRM sign-in could not be completed safely."""


@dataclass
class LoginForm:
    stage: str
    form: WebElement
    username: WebElement | None
    submit: WebElement | None
    password: WebElement | None = None


def _origin(url):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        return None
    port = parts.port if parts.port is not None else (443 if parts.scheme == "https" else 80)
    return parts.scheme, parts.hostname, port


def _trusted_url(url):
    if not isinstance(url, str):
        return False
    try:
        origin = _origin(url)
        return origin is not None and origin == _origin(CRM_LOGIN_URL)
    except ValueError:
        return False


def _visible(scope, selector):
    return (element for element in scope.find_elements(By.CSS_SELECTOR, selector) if element.is_displayed())


def _first_visible(scope, selector):
    return next(_visible(scope, selector), None)


def _login_form(driver):
    gate = _first_visible(driver, GATE_FORM)
    if gate is not None:
        return LoginForm("username", gate, _first_visible(gate, "input#pfGateUser"), _first_visible(gate, SUBMIT))

    form = _first_visible(driver, PASSWORD_FORM)
    if form is not None:
        return LoginForm(
            "password", form, _first_visible(form, "input#pfUser"),
            _first_visible(form, "button#pfSubmit[type='submit']"),
            _first_visible(form, "input#pfPassword[type='password']"),
        )

    for form in _visible(driver, "form"):
        password = _first_visible(form, "input[type='password']")
        if password is None:
            continue
        username = _first_visible(form, LEGACY_USERNAME)
        for submit in _visible(form, SUBMIT):
            label = submit.text or submit.get_dom_attribute("value") or submit.get_dom_attribute("aria-label") or ""
            if username is not None and label.strip().lower() in {"login", "log in", "sign in"}:
                return LoginForm("legacy", form, username, submit, password)
    return None


def _login_hint(driver, url):
    path = urlsplit(url).path.lower().rstrip("/")
    configured_path = urlsplit(CRM_LOGIN_URL).path.lower().rstrip("/")
    return bool(path and path in {configured_path, "/login", "/signin", "/auth/login"}) or bool(
        LOGIN_TITLE.fullmatch(driver.title.strip())
    )


def is_login_page(driver):
    """Recognize both CRM stages, even though both may use the same root path."""
    url = driver.current_url
    if not _trusted_url(url):
        return False
    if _login_hint(driver, url):
        return True
    candidates = f"{GATE_FORM}, {PASSWORD_FORM}, input[type='password']"
    return bool(driver.find_elements(By.CSS_SELECTOR, candidates)) and _login_form(driver) is not None


def _ready_form(driver, stages):
    if not _trusted_url(driver.current_url):
        raise CrmLoginError("The CRM sign-in page moved outside the configured CRM site.")
    controls = _login_form(driver)
    if controls is None or controls.stage not in stages:
        return None
    required = [controls.username, controls.submit]
    if controls.stage != "username":
        required.append(controls.password)
    return controls if all(element is not None and element.is_enabled() for element in required) else None


def _wait_for_form(driver, stages, timeout, message):
    try:
        return WebDriverWait(driver, timeout, ignored_exceptions=(StaleElementReferenceException,)).until(
            lambda browser: _ready_form(browser, stages)
        )
    except TimeoutException:
        raise CrmLoginError(message) from None


def _check_destination(driver, controls):
    url = driver.current_url
    if controls.submit.get_property("form") != controls.form:
        raise CrmLoginError("The CRM sign-in button is not associated with its login form.")
    action = controls.form.get_property("action")
    if controls.submit.get_dom_attribute("formaction") is not None:
        action = controls.submit.get_property("formAction")
    method = controls.submit.get_dom_attribute("formmethod") or controls.form.get_property("method")
    if not _trusted_url(url) or not _trusted_url(urljoin(url, action or "")):
        raise CrmLoginError("The CRM login form points outside the configured CRM site.")
    if controls.password is not None and method.lower() != "post":
        raise CrmLoginError("The CRM password form does not use a POST submission.")


def _fill(field, value):
    if field.get_property("value") == value:
        return
    if field.get_property("readOnly"):
        raise CrmLoginError("A read-only CRM login field does not match the stored account.")
    field.clear()
    field.send_keys(value)


def _submit(driver, controls, credential, *, continued=False):
    try:
        _check_destination(driver, controls)
        username = credential.username.strip()
        if controls.stage == "password":
            requested = parse_qs(urlsplit(driver.current_url).query, keep_blank_values=True).get("username", [])
            resolved = (controls.username.get_dom_attribute("value") or "").strip()
            expected = {username.casefold()}
            # Continue can redirect with CRM's resolved name in the query and the form.
            if continued and resolved:
                expected.add(resolved.casefold())
            if any(value.strip().casefold() not in expected for value in requested):
                raise CrmLoginError("CRM opened the password page for a different username.")
            if resolved and (continued or requested):
                username = resolved
        _fill(controls.username, username)
        if controls.password is not None:
            _fill(controls.password, credential.secret)
        try:
            controls.submit.click()
        except TimeoutException:
            # Chrome can time out loading the next page after submitting the form.
            pass
    except WebDriverException:
        raise CrmLoginError(f"Could not interact with the CRM {controls.stage} sign-in form.") from None


def _sign_in_completed(driver):
    url = driver.current_url
    if not _trusted_url(url):
        raise CrmLoginError("CRM sign-in redirected outside the configured CRM site.")
    return not is_login_page(driver) and driver.execute_script(
        "return document.readyState !== 'loading' && !!document.body && document.body.hasChildNodes();"
    )


def _wait_for_completion(driver, timeout, message):
    try:
        WebDriverWait(driver, timeout, ignored_exceptions=(StaleElementReferenceException,)).until(_sign_in_completed)
    except TimeoutException:
        raise CrmLoginError(message) from None


def login_if_needed(driver, *, timeout=20, manual_wait=0):
    """Submit each CRM stage once and wait for CRM to leave sign-in."""
    if not is_login_page(driver):
        return False

    try:
        controls = _wait_for_form(driver, {"username", "password", "legacy"}, timeout,
                                  "CRM sign-in did not show a usable login form.")
        credential = read_credential(CRM_CREDENTIAL_TARGET)
        if not credential.username.strip() or not credential.secret:
            raise CrmLoginError("The stored CRM credential needs both a username and a password.")
        continued = controls.stage == "username"
        if continued:
            _submit(driver, controls, credential)
            controls = _wait_for_form(driver, {"password"}, timeout,
                                      "CRM did not open the password page after Continue.")
        _submit(driver, controls, credential, continued=continued)
        _wait_for_completion(driver, timeout, "CRM stayed on sign-in after submitting the stored credential.")
    except (CredentialStoreError, CrmLoginError) as error:
        if not manual_wait:
            raise CrmLoginError(str(error)) from None
        print(f"{error} Complete CRM sign-in in Chrome within {manual_wait} seconds.")
        _wait_for_completion(driver, manual_wait, "CRM sign-in did not complete before the manual wait expired.")
    return True
