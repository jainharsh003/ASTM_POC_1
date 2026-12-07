"""Owner notification (brief action item 7): mock mailbox files, or MailHog / SMTP via config.
Messages contain the ticket number and account details only, never passwords or secrets."""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

from .config import AppConfig, NotificationConfig
from .models import AccountResult, Notification

log = logging.getLogger(__name__)


def build_owner_notification(result: AccountResult, ticket_number: str, config: AppConfig) -> Notification:
    account = result.account
    assert account is not None and result.expiry_date is not None and result.days_left is not None
    if account.owner_email:
        to, greeting, extra = account.owner_email, f"Hello {account.owner_name or account.owner_email},", ""
    else:
        to = config.notifications.no_owner_recipient
        greeting = "Hello IAM service account administrators,"
        reason = (f"its owner email '{account.invalid_owner_email}' is invalid"
                  if account.invalid_owner_email else "it has no owner recorded")
        extra = f"\nThis account was routed to you because {reason}. Please assign an owner.\n"

    when = (f"expired {-result.days_left} day(s) ago (on {result.expiry_date})" if result.days_left < 0
            else f"expires on {result.expiry_date} ({result.days_left} day(s) left)")
    link = (f"Ticket link:       {config.ticketing.portal_url.format(number=ticket_number)}\n"
            if config.ticketing.portal_url else "")
    body = (
        f"{greeting}\n\n"
        f"The password of service account {account.account_name} ({account.domain}) {when}.\n"
        f"A password-reset ticket has been raised with IAM automatically.\n{extra}\n"
        f"Ticket:            {ticket_number}\n"
        f"{link}"
        f"Priority:          {result.priority}\n"
        f"Assignment group:  {result.assignment_group}\n"
        f"Application:       {account.application or '-'}\n"
        f"Server:            {account.server or '-'}\n\n"
        f"No action is needed unless IAM contacts you.\n\n"
        f"-- {config.ticketing.footer}. This message contains no passwords or secrets.\n"
    )
    subject = f"[{ticket_number}] Password reset raised for {account.account_name} ({result.priority}, expires {result.expiry_date})"
    return Notification(to=to, subject=subject, body=body, account_name=account.account_name,
                        ticket_number=ticket_number)


class MockMailer:
    """Writes each message as an .eml file (opens in Outlook/any mail client); optionally also
    sends it through SMTP (MailHog listens on localhost:1025)."""

    def __init__(self, config: NotificationConfig) -> None:
        self.config = config
        self.mailbox = Path(config.mailbox_dir)

    def _message(self, n: Notification) -> EmailMessage:
        msg = EmailMessage()
        msg["From"] = self.config.sender
        msg["To"] = n.to
        msg["Subject"] = n.subject
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain="example.com")
        msg.set_content(n.body)
        return msg

    def send(self, notification: Notification) -> str:
        msg = self._message(notification)
        if self.config.smtp_host:
            with smtplib.SMTP(self.config.smtp_host, self.config.smtp_port, timeout=10) as smtp:
                smtp.send_message(msg)
            return f"smtp://{self.config.smtp_host}:{self.config.smtp_port}"
        self.mailbox.mkdir(parents=True, exist_ok=True)
        path = self.mailbox / f"{notification.ticket_number}_{notification.account_name}.eml"
        path.write_bytes(bytes(msg))
        return str(path)
