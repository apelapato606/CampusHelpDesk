"""Delivery of staff-approved replies via n8n, and receipt verification via IMAP."""
import email
import imaplib
from email.header import decode_header, make_header
import httpx
from . import config as cfg, store


def subject_for(t: dict) -> str:
    return f"[{t['id']}] Reply to your enquiry - {t['topic'].title()}"


def body_for(t: dict) -> str:
    return (f"Dear {t['student_name'] or 'Student'},\n\nThank you for contacting the Campus Helpdesk.\n\n{t['final_answer']}\n\n"
            f"This reply was reviewed and approved by {t['approver']}.\nReference: {t['id']}\n\nRegards,\nCampus Helpdesk")


def deliver(t: dict) -> dict:
    """Hand the approved reply to n8n (which sends the real email). Without an n8n webhook configured we
    write a dry-run file instead - clearly marked, and it can NOT be verified as received."""
    payload = {"ticket_id": t["id"], "to": t["student_email"], "subject": subject_for(t), "body": body_for(t),
               "callback": f"{cfg.N8N_CALLBACK_BASE}/api/tickets/{t['id']}/email-status"}
    if cfg.N8N_APPROVED_WEBHOOK_URL:
        try:
            r = httpx.post(cfg.N8N_APPROVED_WEBHOOK_URL, json=payload, timeout=60)
            ok = r.status_code < 300
            return {"email_status": "handed_to_n8n" if ok else "failed", "email_detail": f"n8n HTTP {r.status_code}: {r.text[:200]}"}
        except Exception as e:
            return {"email_status": "failed", "email_detail": f"n8n unreachable: {e}"}
    outbox = cfg.DATA_DIR / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    path = outbox / f"{t['id']}.txt"
    path.write_text(f"TO: {payload['to']}\nSUBJECT: {payload['subject']}\n\n{payload['body']}\n", encoding="utf-8")
    return {"email_status": "dry_run", "email_detail": f"N8N_APPROVED_WEBHOOK_URL not set - wrote {path.name} (no email was sent)"}


def check_receipt(ticket_id: str) -> dict:
    """Independent proof of delivery: log in to the TEST inbox over IMAP and look for the message carrying the ticket id."""
    if not (cfg.IMAP_HOST and cfg.IMAP_USER and cfg.IMAP_PASSWORD):
        return {"configured": False, "found": False, "detail": "IMAP_HOST / IMAP_USER / IMAP_PASSWORD not set in .env"}
    m = None
    try:
        m = imaplib.IMAP4_SSL(cfg.IMAP_HOST)
        m.login(cfg.IMAP_USER, cfg.IMAP_PASSWORD)
        for folder in ("INBOX", '"[Gmail]/Spam"', "Junk"):
            if m.select(folder, readonly=True)[0] != "OK":
                continue
            typ, data = m.search(None, "SUBJECT", f'"[{ticket_id}]"')
            ids = data[0].split()
            if ids:
                typ, msg_data = m.fetch(ids[-1], "(RFC822.HEADER)")
                msg = email.message_from_bytes(msg_data[0][1])
                return {"configured": True, "found": True, "folder": folder,
                        "message_id": msg.get("Message-ID"), "from": str(make_header(decode_header(msg.get("From", "")))),
                        "date": msg.get("Date"), "subject": str(make_header(decode_header(msg.get("Subject", ""))))}
        return {"configured": True, "found": False, "detail": "No message with that ticket id in INBOX/Spam yet"}
    except Exception as e:
        return {"configured": True, "found": False, "detail": f"IMAP error: {e}"}
    finally:
        if m is not None:
            try:
                m.logout()
            except Exception:
                pass
