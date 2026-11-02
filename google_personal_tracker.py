"""
Modulo per l'integrazione 100% Cloud e gratuita con Google Calendar e Google Tasks.
Recupera gli impegni personali della giornata e i task in scadenza/attivi
utilizzando OAuth 2.0 (G_CLIENT_ID, G_CLIENT_SECRET, G_REFRESH_TOKEN) letti
esclusivamente dai GitHub Secrets in memoria.

Include Graceful Degradation: se i secret non sono configurati o le API Google
non sono raggiungibili, logga un warning e restituisce liste vuote senza mai
interrompere l'invio del report mattutino delle lezioni.
"""

import html as html_lib
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, date, time, timedelta
from zoneinfo import ZoneInfo

ROME_TZ = ZoneInfo("Europe/Rome")

TOKEN_URI = "https://oauth2.googleapis.com/token"
SCOPES = [
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/tasks.readonly",
]

# Parole chiave per escludere calendari importati di lezioni UniBo o festività automatiche
# (evita di duplicare le lezioni già mostrate nella sezione Orario Lezioni)
CALENDARI_ESCLUSI_KEYWORDS = (
    "unibo",
    "orario lezioni",
    "lezioni fisica",
    "holiday",
    "festività",
    "compleanni",
    "birthday",
    "week numbers",
    "numeri delle settimane",
)


def _esc(s: str) -> str:
    return html_lib.escape(str(s or ""), quote=True)


def _link_maps(luogo: str) -> str:
    """Rende cliccabile un luogo su Google Maps."""
    testo = _esc(luogo.strip())
    if not luogo or not luogo.strip():
        return ""
    q = urllib.parse.quote_plus(luogo.strip())
    return f'<a href="https://www.google.com/maps/search/?api=1&query={q}">{testo}</a>'


def credenziali_configurate() -> bool:
    """Restituisce True se i 3 secret OAuth di Google sono presenti nell'ambiente."""
    return bool(
        os.getenv("G_CLIENT_ID", "").strip()
        and os.getenv("G_CLIENT_SECRET", "").strip()
        and os.getenv("G_REFRESH_TOKEN", "").strip()
    )


def _ottieni_access_token() -> str:
    """
    Ottiene un access token valido usando G_CLIENT_ID, G_CLIENT_SECRET e G_REFRESH_TOKEN.
    Usa google-auth se disponibile, altrimenti effettua il refresh OAuth2 standard via HTTPS.
    """
    client_id = os.getenv("G_CLIENT_ID", "").strip()
    client_secret = os.getenv("G_CLIENT_SECRET", "").strip()
    refresh_token = os.getenv("G_REFRESH_TOKEN", "").strip()

    if not (client_id and client_secret and refresh_token):
        return ""

    # Tentativo 1: libreria ufficiale google-auth
    try:
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request

        creds = Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri=TOKEN_URI,
            client_id=client_id,
            client_secret=client_secret,
            scopes=SCOPES,
        )
        creds.refresh(Request())
        if creds.token:
            return creds.token
    except ImportError:
        pass
    except Exception as e:
        print(f"[WARN] Refresh token tramite google-auth non riuscito ({e}), provo via HTTPS diretto...")

    # Tentativo 2: chiamata HTTPS diretta all'endpoint OAuth2 di Google
    payload = urllib.parse.urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }).encode("utf-8")

    req = urllib.request.Request(
        TOKEN_URI,
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return data.get("access_token", "")


def _google_api_get(url: str, access_token: str, params: dict = None) -> dict:
    """Esegue una richiesta GET autenticata alle API Google con retry leggero."""
    if params:
        query = urllib.parse.urlencode(params)
        url = f"{url}?{query}"

    ultima_eccezione = None
    for tentativo in range(1, 3):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            ultima_eccezione = e
            if tentativo < 2:
                import time as _t
                _t.sleep(1.5)
    raise ultima_eccezione


def _calendario_da_escludere(summary: str, cal_id: str) -> bool:
    """Esclude calendari di festività automatiche o orari lezioni UniBo importati."""
    testo = f"{summary or ''} {cal_id or ''}".lower()
    if "#holiday@group.v.calendar.google.com" in testo or "#contacts@group.v.calendar.google.com" in testo:
        return True
    for kw in CALENDARI_ESCLUSI_KEYWORDS:
        if kw in testo:
            return True
    return False


def ottieni_impegni_oggi(now_rome: datetime = None) -> list:
    """
    Recupera tutti gli eventi di oggi (00:00:00 -> 23:59:59 Europe/Rome)
    dai calendari attivi dell'utente su Google Calendar.

    Restituisce una lista di dizionari:
      - titolo: str
      - ora_inizio: str ("HH:MM" oppure "" se tutto il giorno)
      - ora_fine: str ("HH:MM" oppure "")
      - tutto_il_giorno: bool
      - luogo: str
      - calendario: str (vuoto se è il calendario principale)
      - link: str
    """
    if not credenziali_configurate():
        print("[INFO] Google Calendar: secret G_CLIENT_ID / G_CLIENT_SECRET / G_REFRESH_TOKEN non configurati (skip).")
        return []

    if now_rome is None:
        now_rome = datetime.now(ROME_TZ)
    oggi = now_rome.date()

    inizio_giornata = datetime.combine(oggi, time(0, 0, 0), tzinfo=ROME_TZ)
    fine_giornata = datetime.combine(oggi, time(23, 59, 59), tzinfo=ROME_TZ)

    try:
        access_token = _ottieni_access_token()
        if not access_token:
            print("[WARN] Google Calendar: impossibile ottenere access token.")
            return []

        # 1. Elenco dei calendari dell'utente
        cal_list_data = _google_api_get(
            "https://www.googleapis.com/calendar/v3/users/me/calendarList",
            access_token,
            params={"minAccessRole": "reader"},
        )
        calendari = cal_list_data.get("items", [])
        if not calendari:
            calendari = [{"id": "primary", "summary": "Principale", "primary": True, "selected": True}]

        eventi_estratti = []
        seen_ids = set()

        for cal in calendari:
            cal_id = cal.get("id", "")
            summary = cal.get("summaryOverride") or cal.get("summary") or ""
            is_primary = bool(cal.get("primary", False))
            is_selected = cal.get("selected", True)

            if not cal_id or not is_selected:
                continue
            if not is_primary and _calendario_da_escludere(summary, cal_id):
                continue

            encoded_cal_id = urllib.parse.quote(cal_id, safe="")
            try:
                ev_data = _google_api_get(
                    f"https://www.googleapis.com/calendar/v3/calendars/{encoded_cal_id}/events",
                    access_token,
                    params={
                        "timeMin": inizio_giornata.isoformat(),
                        "timeMax": fine_giornata.isoformat(),
                        "singleEvents": "true",
                        "orderBy": "startTime",
                        "maxResults": "50",
                    },
                )
            except Exception as e:
                print(f"[WARN] Google Calendar: impossibile leggere il calendario '{summary}': {e}")
                continue

            for item in ev_data.get("items", []):
                if item.get("status") == "cancelled":
                    continue

                titolo = (item.get("summary") or "Impegno senza titolo").strip()
                start_obj = item.get("start", {})
                end_obj = item.get("end", {})

                tutto_il_giorno = False
                ora_inizio = ""
                ora_fine = ""
                sort_key = "00:00"

                if "dateTime" in start_obj:
                    dt_start = datetime.fromisoformat(start_obj["dateTime"].replace("Z", "+00:00")).astimezone(ROME_TZ)
                    ora_inizio = dt_start.strftime("%H:%M")
                    sort_key = ora_inizio
                    if "dateTime" in end_obj:
                        dt_end = datetime.fromisoformat(end_obj["dateTime"].replace("Z", "+00:00")).astimezone(ROME_TZ)
                        ora_fine = dt_end.strftime("%H:%M")
                elif "date" in start_obj:
                    # Evento tutto il giorno: verifica che copra la data di oggi
                    start_d = start_obj["date"]
                    end_d = end_obj.get("date", start_d)
                    if start_d <= oggi.isoformat() < end_d or start_d == oggi.isoformat():
                        tutto_il_giorno = True
                        sort_key = "00:00"
                    else:
                        continue

                dedup_key = (titolo.lower(), ora_inizio, ora_fine, tutto_il_giorno)
                if dedup_key in seen_ids:
                    continue
                seen_ids.add(dedup_key)

                eventi_estratti.append({
                    "titolo": titolo,
                    "ora_inizio": ora_inizio,
                    "ora_fine": ora_fine,
                    "tutto_il_giorno": tutto_il_giorno,
                    "luogo": (item.get("location") or "").strip(),
                    "calendario": "" if is_primary else summary,
                    "link": item.get("htmlLink", ""),
                    "_sort": (0 if tutto_il_giorno else 1, sort_key, titolo.lower()),
                })

        eventi_estratti.sort(key=lambda x: x["_sort"])
        print(f"[INFO] Google Calendar: trovati {len(eventi_estratti)} impegni per oggi ({oggi.isoformat()}).")
        return eventi_estratti

    except Exception as e:
        print(f"[WARN] Google Calendar non disponibile (graceful degradation): {e}")
        return []


def ottieni_task_attivi(now_rome: datetime = None, max_items: int = 10) -> list:
    """
    Recupera i task non completati da Google Tasks:
      1. Scaduti (due < oggi)
      2. In scadenza oggi (due == oggi)
      3. Aperti senza data di scadenza (due assente)

    Restituisce una lista di dizionari:
      - titolo: str
      - note: str
      - scadenza_iso: str ("YYYY-MM-DD" o "")
      - scadenza_label: str (es. "Oggi", "Scaduto 01/11", "")
      - stato_scadenza: str ("scaduto" | "oggi" | "senza_data")
      - lista: str
    """
    if not credenziali_configurate():
        print("[INFO] Google Tasks: secret G_CLIENT_ID / G_CLIENT_SECRET / G_REFRESH_TOKEN non configurati (skip).")
        return []

    if now_rome is None:
        now_rome = datetime.now(ROME_TZ)
    oggi = now_rome.date()
    oggi_iso = oggi.isoformat()

    try:
        access_token = _ottieni_access_token()
        if not access_token:
            print("[WARN] Google Tasks: impossibile ottenere access token.")
            return []

        lists_data = _google_api_get(
            "https://tasks.googleapis.com/tasks/v1/users/@me/lists",
            access_token,
            params={"maxResults": "20"},
        )
        task_lists = lists_data.get("items", [])

        tasks_raccolti = []
        for tlist in task_lists:
            list_id = tlist.get("id", "")
            list_title = (tlist.get("title") or "").strip()
            if not list_id:
                continue

            try:
                tdata = _google_api_get(
                    f"https://tasks.googleapis.com/tasks/v1/lists/{urllib.parse.quote(list_id, safe='')}/tasks",
                    access_token,
                    params={
                        "showCompleted": "false",
                        "showHidden": "false",
                        "maxResults": "100",
                    },
                )
            except Exception as e:
                print(f"[WARN] Google Tasks: impossibile leggere la lista '{list_title}': {e}")
                continue

            for item in tdata.get("items", []):
                if item.get("status") == "completed" or item.get("deleted"):
                    continue
                titolo = (item.get("title") or "").strip()
                if not titolo:
                    continue

                due_raw = item.get("due", "")
                scadenza_iso = ""
                scadenza_label = ""
                stato_scadenza = "senza_data"
                priorita = 3

                if due_raw:
                    # Il campo 'due' delle API Google Tasks è in formato RFC 3339 (es. "2026-11-02T00:00:00.000Z")
                    scadenza_iso = due_raw[:10]
                    try:
                        d_due = date.fromisoformat(scadenza_iso)
                    except ValueError:
                        d_due = None

                    if d_due:
                        if d_due < oggi:
                            stato_scadenza = "scaduto"
                            scadenza_label = f"Scaduto {d_due.strftime('%d/%m')}"
                            priorita = 1
                        elif d_due == oggi:
                            stato_scadenza = "oggi"
                            scadenza_label = "Scade oggi"
                            priorita = 2
                        else:
                            # Task con scadenza futura: non lo mostriamo nel report giornaliero
                            continue

                tasks_raccolti.append({
                    "titolo": titolo,
                    "note": (item.get("notes") or "").strip(),
                    "scadenza_iso": scadenza_iso if scadenza_iso else oggi_iso,
                    "scadenza_label": scadenza_label,
                    "stato_scadenza": stato_scadenza,
                    "lista": list_title,
                    "_sort": (priorita, scadenza_iso or "9999-99-99", titolo.lower()),
                })

        tasks_raccolti.sort(key=lambda x: x["_sort"])
        print(f"[INFO] Google Tasks: trovati {len(tasks_raccolti)} task rilevanti (mostrati max {max_items}).")
        return tasks_raccolti[:max_items]

    except Exception as e:
        print(f"[WARN] Google Tasks non disponibile (graceful degradation): {e}")
        return []


def formatta_sezione_calendar_html(eventi: list) -> list:
    """Formatta la sezione HTML '🗓️ Impegni Personali (Google Calendar)' per Telegram."""
    if not eventi:
        return []

    righe = [
        "",
        f"🗓️ <b>Impegni Personali · {len(eventi)} impegn{'o' if len(eventi) == 1 else 'i'}</b>",
    ]
    for ev in eventi:
        if ev.get("tutto_il_giorno"):
            orario_txt = "<code>Tutto il giorno</code>"
        elif ev.get("ora_inizio") and ev.get("ora_fine"):
            orario_txt = f"<code>{ev['ora_inizio']}–{ev['ora_fine']}</code>"
        elif ev.get("ora_inizio"):
            orario_txt = f"<code>{ev['ora_inizio']}</code>"
        else:
            orario_txt = "<code>Oggi</code>"

        cal_tag = f" <i>[{_esc(ev['calendario'])}]</i>" if ev.get("calendario") else ""
        righe.append(f"📌 {orario_txt}  <b>{_esc(ev['titolo'])}</b>{cal_tag}")
        if ev.get("luogo"):
            righe.append(f"      📍 {_link_maps(ev['luogo'])}")

    return righe


def formatta_sezione_tasks_html(tasks: list) -> list:
    """Formatta la sezione HTML '✅ Task & Da Fare (Google Tasks)' per Telegram."""
    if not tasks:
        return []

    righe = [
        "",
        f"✅ <b>Task &amp; Da Fare · {len(tasks)} attiv{'o' if len(tasks) == 1 else 'i'}</b>",
    ]
    for t in tasks:
        stato = t.get("stato_scadenza", "senza_data")
        if stato == "scaduto":
            icona = "🔴"
            badge = f" · <b>{_esc(t['scadenza_label'])}</b>"
        elif stato == "oggi":
            icona = "🟠"
            badge = f" · <b>{_esc(t['scadenza_label'])}</b>"
        else:
            icona = "⬜"
            badge = ""

        righe.append(f"{icona} <b>{_esc(t['titolo'])}</b>{badge}")
        if t.get("note"):
            nota_breve = t["note"].replace("\n", " ").strip()
            if len(nota_breve) > 90:
                nota_breve = nota_breve[:87] + "…"
            righe.append(f"      <i>{_esc(nota_breve)}</i>")

    return righe


if __name__ == "__main__":
    now = datetime.now(ROME_TZ)
    print(f"Test Google Personal Tracker ({now.strftime('%d/%m/%Y %H:%M')})")
    ev = ottieni_impegni_oggi(now)
    tk = ottieni_task_attivi(now)
    for r in formatta_sezione_calendar_html(ev):
        print(r)
    for r in formatta_sezione_tasks_html(tk):
        print(r)
