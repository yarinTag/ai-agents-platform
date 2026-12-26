"""Verify provider bytes and project only stable event metadata."""
from dataclasses import dataclass
import json
import re
from urllib.parse import parse_qs

from .identity_proofs import InvalidProof, require_slack_signature, require_telegram_secret
from .telegram_approval_cards import parse_callback


@dataclass(frozen=True)
class Event:
    event_id: str
    event_type: str
    channel_id: str
    message_id: str
    sender_id: str | None
    text: str = ""
    thread_id: str | None = None
    occurred_at: int | None = None


@dataclass(frozen=True)
class Handshake:
    challenge: str


@dataclass(frozen=True)
class IdentityProof:
    """Marker for the existing verifier. Never send these messages to the outbox."""
    evidence: tuple[str, str] | None = None


def _integer(value, *, signed=False):
    return type(value) is int and (-(2**63) if signed else 0) <= value < 2**63


def _personal_telegram_sender(message):
    sender = message.get("from")
    if (isinstance(sender, dict) and sender.get("is_bot") is False and _integer(sender.get("id"))
            and sender["id"] > 0 and not any(key in message for key in (
                "sender_chat", "forward_origin", "forward_date", "via_bot", "is_automatic_forward",
            ))):
        return str(sender["id"])
    return None


def _telegram(raw, headers, settings, now):
    require_telegram_secret(headers, settings)
    update = json.loads(raw)
    if "callback_query" in update:
        return parse_callback(update, settings[1], settings[0])
    message = update.get("message")
    if message is None:
        return None
    chat = message["chat"]
    if (not _integer(update["update_id"]) or not _integer(message["message_id"])
            or not _integer(chat["id"], signed=True) or not chat["id"] or not message["message_id"]
            or not _integer(message["date"]) or not now - 86400 <= message["date"] <= now + 300):
        raise InvalidProof("INVALID_EVENT")
    body = message.get("text")
    if isinstance(body, str) and (body == "/start" or body.startswith(("/start ", "/start@"))):
        return IdentityProof()
    return Event(str(update["update_id"]), "MESSAGE", str(chat["id"]), str(message["message_id"]),
                 _personal_telegram_sender(message), body if isinstance(body, str) else "")


def _slack(raw, headers, settings, now):
    require_slack_signature(raw, headers, settings, now)
    if headers.get("content-type", "").split(";", 1)[0].strip().lower() == "application/x-www-form-urlencoded":
        return _slack_form(parse_qs(raw.decode(), strict_parsing=True, max_num_fields=32), settings)
    return _slack_event(json.loads(raw), settings)


def _slack_form(form, settings):
    secret, team, app = settings
    if "payload" in form:
        from .slack_approval_cards import parse_callback as slack_callback
        payload, = form["payload"]
        return slack_callback(payload, team, app, secret)
    if form.get("team_id") != [team] or form.get("api_app_id") != [app]:
        raise InvalidProof("INVALID_PROOF")
    if form.get("command") == ["/platform-link"]:
        return IdentityProof()
    command, = form["command"]
    channel, = form["channel_id"]
    sender, = form["user_id"]
    receipt, = form["trigger_id"]
    if (not re.fullmatch(r"/[A-Za-z][A-Za-z0-9_-]{0,63}", command)
            or not re.fullmatch(r"[CGD][A-Z0-9]{7,30}", channel)
            or not re.fullmatch(r"[UW][A-Z0-9]{2,31}", sender)
            or not re.fullmatch(r"[A-Za-z0-9.]{1,120}", receipt)):
        raise InvalidProof("INVALID_EVENT")
    arguments, = form.get("text", [""])
    identifier = f"command:{receipt}"
    return Event(identifier, "COMMAND", channel, identifier, sender, f"{command} {arguments}".rstrip())


def _slack_event(envelope, settings):
    _, team, app = settings
    if envelope["type"] == "url_verification":
        challenge = envelope["challenge"]
        if not isinstance(challenge, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", challenge):
            raise InvalidProof("INVALID_EVENT")
        return Handshake(challenge)
    if envelope.get("team_id") != team or envelope.get("api_app_id") != app:
        raise InvalidProof("INVALID_PROOF")
    if envelope["type"] != "event_callback":
        return None
    event = envelope["event"]
    if event["type"] != "message" or event.get("subtype"):
        return None
    event_id, channel, message = envelope["event_id"], event["channel"], event["ts"]
    if (not re.fullmatch(r"Ev[A-Za-z0-9]{2,80}", event_id)
            or not re.fullmatch(r"[CGD][A-Z0-9]{7,30}", channel)
            or not re.fullmatch(r"[0-9]{1,16}\.[0-9]{1,9}", message)):
        raise InvalidProof("INVALID_EVENT")
    user = event.get("user")
    sender = user if (not event.get("bot_id") and isinstance(user, str) and re.fullmatch(r"[UW][A-Z0-9]{2,31}", user)) else None
    text = event.get("text")
    thread = event.get('thread_ts')
    if thread is not None and (not isinstance(thread, str) or not re.fullmatch(r'[0-9]{1,16}\.[0-9]{1,9}', thread)):
        raise InvalidProof('INVALID_EVENT')
    # The root message is handled by ordinary trigger intake. Only replies enter an owned thread.
    return Event(event_id, "MESSAGE", channel, message, sender, text if isinstance(text, str) else "",
                 thread_id=thread if thread != message else None)


def _github(raw, headers, settings, now):
    from .github_session_webhooks import project
    comment = project(raw, headers, settings, now)
    if comment is None:
        return None
    if comment.challenge is not None:
        return IdentityProof((comment.sender_id, comment.challenge))
    return Event(comment.comment_id, "MESSAGE", comment.repository_id, comment.comment_id, comment.sender_id,
                 comment.text, thread_id=comment.pull_number, occurred_at=comment.created_at)


INGRESS_ADAPTERS = {"telegram": _telegram, "slack": _slack, "github": _github}


def verify_event(provider, raw, headers, settings, now):
    try:
        adapter = INGRESS_ADAPTERS[provider]
        return adapter(raw, headers, settings, now)
    except InvalidProof:
        raise
    except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
        raise InvalidProof("INVALID_EVENT") from None



def project_slack_socket(kind, payload, settings):
    """Project data received on the authenticated installation socket."""
    from .slack_approval_cards import parse_callback
    secret, team, app = settings
    try:
        if kind == "events_api" and payload.get("type") == "event_callback":
            return _slack_event(payload, settings)
        if kind == "interactive":
            return parse_callback(json.dumps(payload), team, app, secret)
        if kind == "slash_commands":
            fields = ("team_id", "api_app_id", "command", "channel_id", "user_id", "trigger_id", "text")
            if any(field in payload and not isinstance(payload[field], str) for field in fields):
                raise InvalidProof("INVALID_EVENT")
            return _slack_form({field: [payload[field]] for field in fields if field in payload}, settings)
    except InvalidProof:
        raise
    except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
        raise InvalidProof("INVALID_EVENT") from None
    return None
