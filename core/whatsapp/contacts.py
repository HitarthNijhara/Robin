"""macOS Contacts, READ-ONLY (CNContactStore): names → phone numbers, so "Agra Ka Petha" finds their WhatsApp
chat even when WhatsApp itself only knows the number. Permission is asked ONCE, in `robin setup whatsapp`; without it
this returns nothing. Tests never reach the real Contacts (the root conftest replaces `load_contacts`)."""

import sys

_CACHE: list[dict] | None = None


def permission() -> str:
    """'granted' / 'denied' / 'not_determined' / 'unavailable'. Never shows a dialog."""
    if sys.platform != "darwin":
        return "unavailable"
    try:
        import Contacts

        st = Contacts.CNContactStore.authorizationStatusForEntityType_(Contacts.CNEntityTypeContacts)
    except Exception:
        return "unavailable"
    return {0: "not_determined", 1: "denied", 2: "denied", 3: "granted", 4: "granted"}.get(int(st), "denied")


def request() -> bool:
    """Ask macOS for read access (shows the system dialog once). Only called from `robin setup whatsapp`."""
    if permission() == "granted":
        return True
    try:
        import threading

        import Contacts

        done, result = threading.Event(), {"ok": False}

        def handler(granted, error):
            result["ok"] = bool(granted)
            done.set()

        Contacts.CNContactStore.alloc().init().requestAccessForEntityType_completionHandler_(
            Contacts.CNEntityTypeContacts, handler)
        done.wait(60)
        return result["ok"]
    except Exception:
        return False


def load_contacts(refresh: bool = False) -> list[dict]:
    """[{"name": "Agra Ka Petha", "phones": ["+91…"]}] for every contact with a phone number ([] without
    permission). Cached for the session."""
    global _CACHE
    if _CACHE is not None and not refresh:
        return _CACHE
    if permission() != "granted":
        return []
    try:
        import Contacts

        keys = [Contacts.CNContactGivenNameKey, Contacts.CNContactFamilyNameKey, Contacts.CNContactNicknameKey,
                Contacts.CNContactOrganizationNameKey, Contacts.CNContactPhoneNumbersKey]
        req = Contacts.CNContactFetchRequest.alloc().initWithKeysToFetch_(keys)
        out: list[dict] = []

        def each(c, stop):
            phones = [str(p.value().stringValue()) for p in (c.phoneNumbers() or [])]
            if not phones:
                return
            name = " ".join(x for x in (str(c.givenName() or ""), str(c.familyName() or "")) if x).strip()
            for n in dict.fromkeys(x for x in (name, str(c.nickname() or ""), str(c.organizationName() or "")) if x):
                out.append({"name": n, "phones": phones})

        Contacts.CNContactStore.alloc().init().enumerateContactsWithFetchRequest_error_usingBlock_(req, None, each)
        _CACHE = out
    except Exception:
        _CACHE = []
    return _CACHE
