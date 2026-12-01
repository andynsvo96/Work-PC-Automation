"""Confirm a new email timeline row without treating a Send click as delivery."""

from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import time

from runtime_paths import STATE_DIR, write_json_atomically as _write_receipt
from stock_issue_data import EMAIL_CONFIRMATION_DIRECTORY, REACHOUT_RECEIPT_FIELD, record_reachout
from stock_issue_data import find_reachout_conflict


logger = logging.getLogger(__name__)


ACTIVITY_SCRIPT = r"""
const subject = arguments[0];
function clean(value) { return String(value || '').replace(/\s+/g, ' ').trim(); }
function label(el) {
  if (!el) return '';
  const value = clean(el.innerText || el.textContent);
  if (value) return value;
  return el.shadowRoot ? clean(Array.from(el.shadowRoot.childNodes).map(label).join(' ')) : '';
}
function all(root, selector) {
  const result = Array.from(root.querySelectorAll(selector));
  if (root.shadowRoot) result.push(...all(root.shadowRoot, selector));
  for (const el of root.querySelectorAll('*')) {
    if (el.shadowRoot) result.push(...all(el.shadowRoot, selector));
  }
  return result;
}
const matches = [];
for (const row of new Set(all(document, 'li.row'))) {
  if (!row.getClientRects().length || row.closest('[aria-hidden="true"]')) continue;
  if (!all(row, '.timelineSubject, .subjectLink, .subjectText')
        .some(el => clean(el.textContent) === subject)) continue;
  const from = all(row, '.fromAddress')[0];
  const to = all(row, '.toAddress')[0];
  // Lightning component boundaries cannot be crossed by a compound CSS selector.
  if (from && to && all(row, '[icon-name="standard:email"]').length
      && all(from, 'a[href*="/005"]').length && label(to)) {
    matches.push({subject, sender: label(from), recipient: label(to)});
    continue;
  }
  // Salesforce also renders persisted EmailMessage records using the Aura timeline.
  const summary = all(row, '.summary').find(el => /sent an email to/i.test(clean(el.textContent)));
  if (summary) {
    const sender = all(summary, 'a[href^="mailto:"]')[0];
    const recipient = all(summary, '.outputLookupLink')[0];
    if (sender && recipient && clean(recipient.textContent)) {
      matches.push({subject, sender: clean(sender.textContent), recipient: clean(recipient.textContent)});
    }
  }
}
return matches;
"""


FAILURE_MARKER = 'Salesforce email confirmation stopped for order'
REFRESH_MARKER = 'Salesforce refresh used for order'


def refresh_warning(order_id):
    return f'{REFRESH_MARKER} #{order_id}: email Activity was missing after Send.'


class UnconfirmedEmailError(RuntimeError):
    pass


class EmailNotSentError(RuntimeError):
    """The receipt could not be reserved before the first Send click."""


def _receipt_path(order_id, subject, recipient, receipt_scope):
    if str(order_id) not in subject:
        raise UnconfirmedEmailError('Email subject does not contain the order number.')
    identity = [str(order_id), subject, recipient.lower()]
    if receipt_scope is not None:
        identity.insert(0, receipt_scope)
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    return Path(STATE_DIR) / EMAIL_CONFIRMATION_DIRECTORY / f'{key}.json'


def _load_receipt(path, order_id):
    try:
        previous = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(previous, dict):
            raise ValueError('Invalid receipt')
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise UnconfirmedEmailError(
            f'{FAILURE_MARKER} {order_id}: the previous email receipt cannot be read. '
            'Review Salesforce Activity before retrying; no email was resent.'
        ) from exc
    return previous


def _check_previous_receipt(previous, order_id):
    if previous is None:
        return None
    if previous.get('activity_verified') is True:
        result = {**previous, 'skipped': True}
        result.pop(REACHOUT_RECEIPT_FIELD, None)
        return result
    raise UnconfirmedEmailError(
        f'{FAILURE_MARKER} {order_id}: a previous email send attempt is unconfirmed. '
        'Review Salesforce Activity before retrying; no email was resent.'
    )


def _active_receipt(path, order_id, reviewed_request):
    previous = _load_receipt(path, order_id)
    if reviewed_request is not None and previous is not None and previous.get('activity_verified') is False:
        review = _load_receipt(path.with_suffix('.reviewed-unsent.json'), order_id)
        if (review and review.get('decision') == 'confirmed_unsent'
                and review.get('receipt') == previous and review.get('request') == reviewed_request):
            # Keep the original receipt and reserve the reviewed attempt separately.
            reviewed_path = path.with_suffix('.reviewed-retry.json')
            return reviewed_path, _load_receipt(reviewed_path, order_id), previous
    return path, previous, None


def previous_email_receipt(order_id, subject, recipient, *, receipt_scope):
    subject = ' '.join(str(subject).split())
    path = _receipt_path(order_id, subject, recipient, receipt_scope)
    return _check_previous_receipt(_load_receipt(path, order_id), order_id)


def send_and_confirm(driver, order_id, subject, recipient, click_send, *, timeout=30,
                     prepare_retry=None, body=None, receipt_scope=None, reviewed_request=None, stock_issue=None):
    """Confirm Activity, refresh, then allow one validated resend within this run.

    Persist every attempt before clicking. A later run must never restart the
    two-attempt budget. A reviewed and verified-unsent receipt permits a single
    separately reserved attempt after checking Activity against the old baseline.
    """
    subject = ' '.join(str(subject).split())
    path = _receipt_path(order_id, subject, recipient, receipt_scope)
    path, saved, reviewed = _active_receipt(path, order_id, reviewed_request)
    previous = _check_previous_receipt(saved, order_id)
    if previous is not None:
        return previous
    if stock_issue is not None and not str(receipt_scope).startswith("stock_issue_reachout:"):
        find_reachout_conflict(STATE_DIR, str(order_id), stock_issue["items"], combined_only=True)
    check_started = time.perf_counter()
    baseline = driver.execute_script(ACTIVITY_SCRIPT, subject) or []
    baseline_seconds = time.perf_counter() - check_started
    if reviewed is not None and len(baseline) != reviewed.get('baseline_count'):
        raise UnconfirmedEmailError(
            f'{FAILURE_MARKER} {order_id}: matching Salesforce Activity changed since the original attempt. '
            'Review the current Activity; no email was resent.'
        )
    receipt = {'order_id': str(order_id), 'subject': subject, 'activity_verified': False,
               'send_attempts': 1, 'refreshes': 0, 'refresh_used': False, 'baseline_count': len(baseline)}
    if stock_issue is not None:
        receipt.update({'receipt_scope': receipt_scope, REACHOUT_RECEIPT_FIELD: stock_issue})
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write the first reservation once, before Send. Exclusive creation also
        # guards against two workers reserving the same email at the same time.
        with path.open('x', encoding='utf-8') as stream:
            json.dump(receipt, stream)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError as exc:
        raise UnconfirmedEmailError(
            f'{FAILURE_MARKER} {order_id}: another attempt already reserved this email.'
        ) from exc
    except OSError as exc:
        raise EmailNotSentError(
            f'Could not save the Salesforce email receipt for order {order_id} before Send ({exc}).'
        ) from exc
    polls = 0
    click_seconds = 0
    click_finished = check_started

    def stop(reason):
        message = (f'{FAILURE_MARKER} {order_id} after {receipt["send_attempts"]} send attempt(s): '
                   f'{reason} No further email will be sent automatically; review Salesforce Activity.')
        if receipt.get('refresh_warning'):
            message += ' ' + receipt['refresh_warning']
        receipt.update({'manual_review_required': True, 'retryable': False, 'message': message})
        try:
            _write_receipt(path, receipt)
        except OSError:
            # The earlier unconfirmed receipt still blocks any later run.
            pass
        raise UnconfirmedEmailError(message)

    def new_activity():
        nonlocal polls
        rows = driver.execute_script(ACTIVITY_SCRIPT, subject) or []
        polls += 1
        # Refresh can change sender/recipient labels without adding an email. Only
        # an increased count of outgoing rows with this exact subject confirms Send.
        return rows[-1] if len(rows) > len(baseline) else None

    def wait_for_activity():
        deadline = time.monotonic() + timeout
        while True:
            row = new_activity()
            if row is not None:
                return row
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.5)

    def confirmed(row, phase):
        finished = time.perf_counter()
        result = {**receipt, 'sent': True, 'send_clicked': True, 'activity_verified': True,
                  'activity': row, 'confirmation_phase': phase,
                  'timing': {'baseline_seconds': round(baseline_seconds, 4),
                             'click_seconds': round(click_seconds, 4),
                             'after_click_seconds': round(finished - click_finished, 4),
                             'total_seconds': round(finished - check_started, 4), 'polls': polls}}
        saved_result = result
        if stock_issue is not None:
            reachout = {**stock_issue, 'order_id': str(order_id),
                        'confirmed_at': datetime.now(timezone.utc).isoformat()}
            # Commit the report fields with the confirmation so recovery can
            # reconstruct the history even if the worker exits after this write.
            saved_result = {**result, REACHOUT_RECEIPT_FIELD: reachout}
        try:
            _write_receipt(path, saved_result)
        except OSError as exc:
            stop(f'Matching Salesforce email Activity appeared, but its confirmation receipt could not be saved ({exc}).')
        if stock_issue is not None:
            try:
                record_reachout(STATE_DIR, path.name, reachout)
            except (OSError, ValueError) as exc:
                logger.warning('Stock Issue Data will recover the saved email confirmation for order %s: %s', order_id, exc)
        return result

    try:
        for attempt in (1, 2):
            if attempt == 2:
                if prepare_retry is None or reviewed is not None:
                    stop('No new matching Salesforce email Activity appeared after Send and refresh.')
                draft = prepare_retry()
                state = draft.get('email_state') or draft
                if (draft.get('dry_run') is not True or draft.get('sent')
                        or ' '.join(str(state.get('subject') or '').split()) != subject
                        or (body is not None and ' '.join(str(state.get('body') or '').split())
                            != ' '.join(str(body).split()))):
                    stop('The rebuilt email did not retain the original subject and body; the second email was not sent.')
                # A delayed first send may appear while its replacement is prepared.
                row = new_activity()
                if row is not None:
                    return confirmed(row, 'before_resend')
                next_receipt = {**receipt, 'send_attempts': attempt}
                try:
                    _write_receipt(path, next_receipt)
                except OSError as exc:
                    stop(f'The second send could not be reserved ({exc}).')
                receipt = next_receipt
            click_started = time.perf_counter()
            if not click_send(driver):
                stop('Salesforce Send button was not confirmed.')
            click_finished = time.perf_counter()
            click_seconds += click_finished - click_started
            row = wait_for_activity()
            if row is not None:
                return confirmed(row, 'after_send')
            receipt['refreshes'] += 1
            receipt['refresh_used'] = True
            receipt['refresh_warning'] = refresh_warning(order_id)
            _write_receipt(path, receipt)
            driver.refresh()
            row = wait_for_activity()
            if row is not None:
                return confirmed(row, 'after_refresh')
        stop('No new matching Salesforce email Activity appeared after the second email and refresh check.')
    except UnconfirmedEmailError:
        raise
    except Exception as exc:
        stop(f'The send or confirmation check could not be completed ({exc}).')
