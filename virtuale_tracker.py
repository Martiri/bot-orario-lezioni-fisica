"""
Modulo per il monitoraggio degli avvisi dei docenti pubblicati sui forum di Virtuale (Moodle UniBo).
Supporta due modalità:
1. Lettura email inoltrate su Gmail/IMAP (da inoltro automatico Outlook UniBo)
2. Feed RSS privati di Moodle (se configurati)
Invia notifiche tempestive e curate su Telegram e fornisce il riepilogo
degli avvisi recenti per il messaggio mattutino dell'orario delle lezioni.
"""

import email
import email.header
import email.utils
import html as html_lib
import imaplib
import json
import os
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
DATA_DIR = os.path.join(BASE_DIR, "data")
FILE_AVVISI_VISTI = os.path.join(DATA_DIR, "avvisi_virtuale_visti.json")

ROME_TZ = ZoneInfo("Europe/Rome")

# Mappatura stile e emoji per materia (condivisa con orario_tracker)
STILE_CORSI = [
    ("meccanica quantistica", "Meccanica Quantistica", "⚛️"),
    ("nucleare", "Fisica Nucleare e Subnucleare", "☢️"),
    ("materia", "Fisica della Materia", "💎"),
    ("elettronica", "Laboratorio di Elettronica", "🔌"),
    ("orientamento", "Attività Formativa e di Orientamento", "🧭"),
    ("astrofisica", "Astrofisica", "🔭"),
    ("data science", "Data Science", "📊"),
    ("relativita", "Relatività Generale", "🌌"),
    ("mathematical methods", "Mathematical Methods", "📐"),
]
STILE_DEFAULT_EMOJI = "📘"

# Mappatura docenti del 3° anno di Fisica UniBo alle rispettive materie
DOCENTI_CORSI = [
    ("domenico di sante", "Data Science", "📊"),
    ("di sante", "Data Science", "📊"),
    ("francesco ravanini", "Meccanica Quantistica", "⚛️"),
    ("ravanini", "Meccanica Quantistica", "⚛️"),
    ("iacopo vivarelli", "Fisica Nucleare e Subnucleare", "☢️"),
    ("vivarelli", "Fisica Nucleare e Subnucleare", "☢️"),
    ("cesare franchini", "Fisica della Materia", "💎"),
    ("franchini", "Fisica della Materia", "💎"),
    ("gilda scioli", "Laboratorio di Elettronica", "🔌"),
    ("scioli", "Laboratorio di Elettronica", "🔌"),
    ("barbara lanzoni", "Astrofisica", "🔭"),
    ("lanzoni", "Astrofisica", "🔭"),
]

# Codici insegnamento UniBo (presenti nei messaggi di Virtuale)
CODICI_CORSI = {
    "84883": ("Fisica Nucleare e Subnucleare", "☢️"),
    "85302": ("Data Science", "📊"),
}

MAX_ANTEPRIMA_TESTO = 650


def normalize_text(text: str) -> str:
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c)).strip()


def get_emoji_corso(nome_corso: str) -> str:
    norm = normalize_text(nome_corso)
    for chiave, _, emoji in STILE_CORSI:
        if chiave in norm:
            return emoji
    return STILE_DEFAULT_EMOJI


def pulisci_html(testo_html: str) -> str:
    """Rimuove tag HTML preservando interruzioni di riga e decodificando entità speciali."""
    if not testo_html:
        return ""
    t = re.sub(r"<br\s*/?>", "\n", testo_html, flags=re.IGNORECASE)
    t = re.sub(r"</p>", "\n\n", t, flags=re.IGNORECASE)
    t = re.sub(r"</div>", "\n", t, flags=re.IGNORECASE)
    t = re.sub(r"</li>", "\n", t, flags=re.IGNORECASE)
    t = re.sub(r"<[^>]+>", "", t)
    t = html_lib.unescape(t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _esc(testo: str) -> str:
    """Escape per messaggi Telegram con parse_mode=HTML."""
    return (str(testo or "")).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def decode_mime_header(val: str) -> str:
    """Decodifica header MIME (Subject, From, ecc.) gestendo charset UTF-8/ISO-8859."""
    if not val:
        return ""
    try:
        decoded = email.header.decode_header(val)
        parts = []
        for content, enc in decoded:
            if isinstance(content, bytes):
                parts.append(content.decode(enc or "utf-8", errors="replace"))
            else:
                parts.append(str(content))
        return "".join(parts).strip()
    except Exception:
        return str(val).strip()


def extract_email_payload(msg) -> tuple[str, str]:
    """Estrae testo plain e html da un oggetto email.message.Message."""
    text_plain = ""
    text_html = ""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            cdisp = str(part.get("Content-Disposition", ""))
            if "attachment" in cdisp:
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/plain" and not text_plain:
                text_plain = decoded
            elif ctype == "text/html" and not text_html:
                text_html = decoded
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if msg.get_content_type() == "text/html":
                text_html = decoded
            else:
                text_plain = decoded
    return text_plain, text_html


def detect_materia_from_subject_or_text(subject: str, text: str, sender: str = "") -> tuple[str, str, str]:
    """
    Estrae (materia, titolo_avviso, autore) combinando oggetto, mittente e corpo.
    Gestisce:
    1. Codici corso (es. '84883-504843/2026: Re: ...')
    2. Notifiche forum con '[Nome Insegnamento] Titolo'
    3. Notifiche 'Nuovo messaggio da Nome Docente'
    """
    clean_subj = re.sub(r"^(?:(?:fwd|fw|re|i|inoltro):\s*)+", "", subject, flags=re.IGNORECASE).strip()
    clean_sender = re.sub(r"(?i)\s*(?:\(da\s+virtuale\)|\(tramite\s+virtuale\)|via\s+virtuale|<.*?>)", "", sender).strip()

    # 1. Controllo codici corso nell'oggetto
    for cod, (nome_bello, _) in CODICI_CORSI.items():
        if cod in clean_subj:
            return nome_bello, clean_subj, clean_sender or "Docente"

    # 2. Controllo [Materia] tra parentesi quadre
    m = re.match(r"^\[(.*?)\]\s*(.*)", clean_subj)
    if m:
        materia_raw = m.group(1).strip()
        titolo_raw = m.group(2).strip() or clean_subj
        for chiave, nome_bello, _ in STILE_CORSI:
            if chiave in normalize_text(materia_raw):
                return nome_bello, titolo_raw, clean_sender or "Docente"
        return materia_raw, titolo_raw, clean_sender or "Docente"

    # 3. Controllo associazione Docente -> Corso
    search_scope = normalize_text(clean_subj + " " + clean_sender)
    for chiave_doc, nome_corso, _ in DOCENTI_CORSI:
        if chiave_doc in search_scope:
            titolo = clean_subj
            autore_finale = clean_sender or chiave_doc.title()
            m_orig = re.search(r"(?i)da:\s*([^<\n\r]+?)(?:\s*\(da\s+virtuale\)|\s*\(tramite\s+virtuale\)|\s*<|\n|\r)", text)
            if m_orig and m_orig.group(1).strip():
                autore_finale = m_orig.group(1).strip()
            elif chiave_doc:
                autore_finale = chiave_doc.title()
            return nome_corso, titolo, autore_finale

    # 4. Controllo presenza nome corso nel testo o nel titolo
    full = normalize_text(clean_subj + " " + text[:500])
    for chiave, nome_bello, _ in STILE_CORSI:
        if chiave in full:
            return nome_bello, clean_subj, clean_sender or "Docente"

    return "Avviso Virtuale", clean_subj, clean_sender or "Docente"


def clean_moodle_email_body(text: str, html: str) -> tuple[str, str]:
    """
    Pulisce il corpo della mail di Virtuale rimuovendo disclaimer automatici
    ed estrae l'eventuale link diretto al post di Moodle.
    """
    raw_source = html or text
    link = ""
    m_link = re.search(r"https?://virtuale\.unibo\.it/[^\s\<\>\"\'\)]+", raw_source)
    if m_link:
        link = m_link.group(0).rstrip(".,;")

    if text.strip():
        t = text
    else:
        t = pulisci_html(html)

    # Rimuovi intestazione di inoltro Outlook ("________________________________ Da: ... Inviato: ... Oggetto: ...")
    t = re.sub(r"(?is)^.*?(?:da:|from:).*?(?:oggetto:|subject:).*?\n\s*", "", t)
    t = re.sub(r"^_{5,}\s*", "", t).strip()

    # Rimuovi piè di pagina automatico Moodle
    moodle_markers = [
        "---------------------------------------------------------------------",
        "Questa email contiene una copia del messaggio",
        "Questo messaggio ti è stato inviato perché sei iscritto al corso",
        "Questo messaggio è una notifica inviata automaticamente",
        "Visualizza questo post:",
        "Rispondi a questo post:",
        "Modifica le tue impostazioni relative ai messaggi:",
        "Se non desideri più ricevere questi messaggi",
    ]
    for marker in moodle_markers:
        if marker in t:
            t = t.split(marker)[0].strip()

    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t, link


def fetch_virtuale_from_gmail(user: str, app_password: str, imap_server: str = "imap.gmail.com", days_back: int = 7) -> list:
    """
    Legge la casella email (es. Gmail) via IMAP per cercare le notifiche inoltrate da Virtuale UniBo.
    Restituisce una lista di avvisi formattati pronti per la notifica.
    """
    if not (user and app_password):
        return []

    clean_user = user.strip()
    clean_pass = app_password.strip().replace(" ", "")

    print(f"[INFO] Connessione IMAP a {imap_server} per l'account {clean_user}...")
    try:
        mail = imaplib.IMAP4_SSL(imap_server, timeout=30)
        mail.login(clean_user, clean_pass)
        mail.select("INBOX", readonly=True)
    except Exception as e:
        print(f"[ERROR] Impossibile accedere alla casella IMAP ({clean_user}): {e}")
        return []

    msg_ids = []
    # Su Gmail usa ricerca rapida ottimizzata con X-GM-RAW
    if "gmail" in imap_server.lower():
        try:
            status, data = mail.search(None, f'X-GM-RAW "(virtuale.unibo.it OR from:unibo.it OR from:virtuale) newer_than:{days_back}d"')
            if status == "OK" and data and data[0]:
                msg_ids = data[0].split()
        except Exception as e:
            print(f"[WARN] Errore query X-GM-RAW: {e}")

    # Fallback ricerca standard IMAP per data
    if not msg_ids:
        since_date = (datetime.now() - timedelta(days=days_back)).strftime("%d-%b-%Y")
        status, data = mail.search(None, f'(SINCE "{since_date}")')
        if status == "OK" and data and data[0]:
            msg_ids = data[0].split()

    if not msg_ids:
        print("[INFO] Nessun messaggio recente relativo a Virtuale o UniBo trovato nella casella.")
        try:
            mail.logout()
        except Exception:
            pass
        return []

    print(f"[INFO] Trovate {len(msg_ids)} email candidate. Analisi dettagliata...")

    avvisi = []
    for num in reversed(msg_ids[-50:]):
        try:
            res, msg_data = mail.fetch(num, "(RFC822)")
            if res != "OK" or not msg_data or not msg_data[0]:
                continue
            raw_email = msg_data[0][1]
            msg = email.message_from_bytes(raw_email)

            subject = decode_mime_header(msg.get("Subject", ""))
            sender = decode_mime_header(msg.get("From", ""))
            msg_id = msg.get("Message-ID", "").strip() or f"hash_{hash(subject + sender)}"

            body_text, body_html = extract_email_payload(msg)
            combined_text = (subject + " " + sender + " " + body_text + " " + body_html).lower()

            sender_lower = sender.lower()
            body_lower = (body_text + " " + body_html).lower()
            subj_lower = subject.lower()

            # L'email deve necessariamente provenire da UniBo o riferirsi inequivocabilmente a Virtuale
            has_unibo_source = (
                "unibo.it" in sender_lower or
                "virtuale.unibo.it" in body_lower or
                "(da virtuale)" in sender_lower or
                "(tramite virtuale)" in sender_lower or
                "ricevuto su 'virtuale'" in body_lower or
                "ricevuto su \"virtuale\"" in body_lower or
                "forum di virtuale" in body_lower
            )

            is_virtuale = has_unibo_source and (
                "virtuale.unibo.it" in body_lower or
                "noreply.virtuale@unibo.it" in sender_lower or
                "virtuale@unibo.it" in sender_lower or
                "(da virtuale)" in sender_lower or
                "(tramite virtuale)" in sender_lower or
                "ricevuto su 'virtuale'" in body_lower or
                "ricevuto su \"virtuale\"" in body_lower or
                any(cod in subj_lower for cod in CODICI_CORSI) or
                (any(doc[0] in sender_lower for doc in DOCENTI_CORSI) and "unibo.it" in sender_lower)
            )
            if not is_virtuale:
                continue

            # Data pubblicazione
            date_str = msg.get("Date", "")
            dt_pub = None
            if date_str:
                try:
                    dt_pub = email.utils.parsedate_to_datetime(date_str)
                except Exception:
                    pass
            if not dt_pub:
                dt_pub = datetime.now(timezone.utc)
            dt_rome = dt_pub.astimezone(ROME_TZ)

            # Estrai materia, titolo e autore
            materia, titolo, autore = detect_materia_from_subject_or_text(subject, body_text, sender)

            # Pulisci testo e link
            testo_pulito, link = clean_moodle_email_body(body_text, body_html)

            avvisi.append({
                "id": f"mail_{msg_id}",
                "titolo": titolo or subject or "Avviso docente",
                "autore": autore,
                "link": link,
                "materia": materia,
                "data_dt": dt_rome,
                "data_iso": dt_rome.isoformat(),
                "data_str": dt_rome.strftime("%d/%m/%Y alle %H:%M"),
                "testo": testo_pulito,
            })
        except Exception as e:
            print(f"[WARN] Errore parsing messaggio email #{num}: {e}")

    try:
        mail.logout()
    except Exception:
        pass

    print(f"[INFO] Estratti {len(avvisi)} avvisi di Virtuale dalla casella di posta.")
    return avvisi


def load_virtuale_feeds() -> dict:
    """
    Carica i feed RSS configurati:
    1. Dalla variabile d'ambiente VIRTUALE_RSS_FEEDS (Secret di GitHub in formato JSON)
    2. Da config.json sotto la chiave 'virtuale_feeds'
    Restituisce un dizionario {nome_materia: url_rss}.
    """
    feeds = {}

    env_feeds = os.getenv("VIRTUALE_RSS_FEEDS", "").strip()
    if env_feeds:
        try:
            parsed = json.loads(env_feeds)
            if isinstance(parsed, dict):
                feeds.update(parsed)
            elif isinstance(parsed, list):
                for idx, url in enumerate(parsed, 1):
                    feeds[f"Corso {idx}"] = url
        except Exception as e:
            print(f"[WARN] Impossibile parsare VIRTUALE_RSS_FEEDS come JSON: {e}")
            if env_feeds.startswith("http"):
                feeds["Avvisi Virtuale"] = env_feeds

    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
                file_feeds = cfg.get("virtuale_feeds", {})
                if isinstance(file_feeds, dict):
                    for k, v in file_feeds.items():
                        if k not in feeds and v:
                            feeds[k] = v
        except Exception as e:
            print(f"[WARN] Errore lettura virtuale_feeds da config.json: {e}")

    return feeds


def carica_avvisi_visti() -> dict:
    """Carica lo storico degli avvisi già notificati da data/avvisi_virtuale_visti.json."""
    if os.path.exists(FILE_AVVISI_VISTI):
        try:
            with open(FILE_AVVISI_VISTI, "r", encoding="utf-8") as f:
                d = json.load(f)
                return d if isinstance(d, dict) else {}
        except Exception as e:
            print(f"[WARN] Errore lettura {FILE_AVVISI_VISTI}: {e}")
    return {}


def salva_avvisi_visti(storico: dict):
    """Salva lo storico degli avvisi visti su file."""
    os.makedirs(DATA_DIR, exist_ok=True)
    try:
        with open(FILE_AVVISI_VISTI, "w", encoding="utf-8") as f:
            json.dump(storico, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[WARN] Errore salvataggio {FILE_AVVISI_VISTI}: {e}")


def fetch_rss_feed(url: str) -> list:
    """
    Scarica ed esamina un feed RSS di Moodle, restituendo la lista dei post (item).
    Supporta i namespace standard di Moodle (dc:creator, content:encoded).
    """
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) UniBoVirtualeTracker/1.0"
        }
    )

    content = None
    for tentativo in range(1, 4):
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                content = resp.read()
                break
        except Exception as e:
            print(f"[WARN] Tentativo {tentativo}/3 fallito per feed RSS ({url[:45]}...): {e}")
            if tentativo < 3:
                import time as _t
                _t.sleep(2 * tentativo)
    if not content:
        return []

    # 1. Tentativo con feedparser (se installato) per supporto RSS/Atom/RDF universale
    try:
        import feedparser
        parsed = feedparser.parse(content)
        if parsed and getattr(parsed, "entries", None):
            channel_title = getattr(parsed.feed, "title", None) or "Virtuale UniBo"
            items = []
            for entry in parsed.entries:
                title = (getattr(entry, "title", None) or "Nuovo Avviso").strip()
                link = (getattr(entry, "link", None) or "").strip()
                guid = (getattr(entry, "id", None) or link or title).strip()
                author = (getattr(entry, "author", None) or "Docente del corso").strip()
                pub_str = getattr(entry, "published", None) or getattr(entry, "updated", None) or ""
                dt_pub = None
                if pub_str:
                    try:
                        dt_pub = email.utils.parsedate_to_datetime(pub_str)
                    except Exception:
                        pass
                if not dt_pub:
                    dt_pub = datetime.now(timezone.utc)
                dt_rome = dt_pub.astimezone(ROME_TZ)

                raw_desc = ""
                if getattr(entry, "content", None):
                    raw_desc = entry.content[0].get("value", "")
                if not raw_desc:
                    raw_desc = getattr(entry, "summary", "") or getattr(entry, "description", "") or ""
                testo_pulito = pulisci_html(raw_desc)

                items.append({
                    "id": guid,
                    "channel_title": channel_title,
                    "titolo": title,
                    "link": link,
                    "autore": author,
                    "data_dt": dt_rome,
                    "data_iso": dt_rome.isoformat(),
                    "data_str": dt_rome.strftime("%d/%m/%Y alle %H:%M"),
                    "testo": testo_pulito,
                })
            items.sort(key=lambda x: x["data_dt"], reverse=True)
            return items
    except ImportError:
        pass
    except Exception as e:
        print(f"[WARN] Parsing con feedparser non riuscito ({e}), uso fallback ElementTree...")

    # 2. Fallback standard library xml.etree.ElementTree
    try:
        root = ET.fromstring(content)
    except Exception as e:
        print(f"[WARN] XML non valido per il feed RSS: {e}")
        return []

    items = []
    ns = {
        "dc": "http://purl.org/dc/elements/1.1/",
        "content": "http://purl.org/rss/1.0/modules/content/",
        "atom": "http://www.w3.org/2005/Atom",
    }

    channel = root.find("channel")
    if channel is None:
        channel = root

    channel_title = channel.findtext("title") or "Virtuale UniBo"

    for it in channel.findall("item"):
        title = (it.findtext("title") or "Nuovo Avviso").strip()
        link = (it.findtext("link") or "").strip()
        guid = (it.findtext("guid") or link or title).strip()

        author = it.findtext("author")
        if not author:
            author = it.findtext("dc:creator", namespaces=ns)
        author = (author or "Docente del corso").strip()

        pub_str = it.findtext("pubDate") or ""
        dt_pub = None
        if pub_str:
            try:
                dt_pub = email.utils.parsedate_to_datetime(pub_str)
            except Exception:
                pass

        if not dt_pub:
            dt_pub = datetime.now(timezone.utc)

        dt_rome = dt_pub.astimezone(ROME_TZ)
        raw_desc = it.findtext("content:encoded", namespaces=ns) or it.findtext("description") or ""
        testo_pulito = pulisci_html(raw_desc)

        items.append({
            "id": guid,
            "channel_title": channel_title,
            "titolo": title,
            "link": link,
            "autore": author,
            "data_dt": dt_rome,
            "data_iso": dt_rome.isoformat(),
            "data_str": dt_rome.strftime("%d/%m/%Y alle %H:%M"),
            "testo": testo_pulito,
        })

    items.sort(key=lambda x: x["data_dt"], reverse=True)
    return items


def costruisci_messaggio_avviso(avviso: dict, nome_materia: str = None) -> str:
    """Formatta un singolo avviso come messaggio Telegram HTML curato."""
    if not nome_materia:
        nome_materia = avviso.get("materia") or avviso.get("channel_title") or "Fisica"
    emoji = get_emoji_corso(nome_materia)

    righe = [
        f"📢 <b>Nuovo Avviso da Virtuale</b>",
        f"{emoji} <b>{_esc(nome_materia)}</b>",
        "",
        f"📌 <b>{_esc(avviso['titolo'])}</b>",
        f"👤 <i>{_esc(avviso['autore'])}</i> · 🕒 <i>{_esc(avviso['data_str'])}</i>",
        ""
    ]

    testo = avviso.get("testo", "").strip()
    if testo:
        if len(testo) > MAX_ANTEPRIMA_TESTO:
            testo = testo[:MAX_ANTEPRIMA_TESTO].rstrip() + "…"
        righe.append(f"<blockquote>{_esc(testo)}</blockquote>")
        righe.append("")

    if avviso.get("link"):
        righe.append(f'👉 <a href="{avviso["link"]}"><b>Apri l\'avviso su Virtuale</b></a>')
    else:
        righe.append('👉 <i>Consulta Virtuale per i dettagli</i>')

    return "\n".join(righe)


def _telegram_request(method: str, fields: dict, bot_token: str, chat_id: str) -> bool:
    """Effettua una chiamata HTTP alle API di Telegram con retry automatico."""
    url = f"https://api.telegram.org/bot{bot_token}/{method}"
    body = urllib.parse.urlencode(fields).encode("utf-8")
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    for tentativo in range(1, 4):
        req = urllib.request.Request(url, data=body, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status == 200
        except Exception as e:
            print(f"[WARN] Telegram {method} tentativo {tentativo}/3 fallito: {e}")
            if tentativo < 3:
                import time as _t
                _t.sleep(2 * tentativo)
    return False


def invia_nuovi_avvisi_telegram(nuovi_avvisi: list, bot_token: str, chat_id: str) -> int:
    """Invia su Telegram tutti i nuovi avvisi rilevati."""
    inviati = 0
    for el in nuovi_avvisi:
        avviso = el["avviso"]
        materia = el["materia"]
        testo_msg = costruisci_messaggio_avviso(avviso, materia)
        ok = _telegram_request("sendMessage", {
            "chat_id": chat_id,
            "text": testo_msg,
            "parse_mode": "HTML",
            "disable_web_page_preview": "false",
        }, bot_token, chat_id)
        if ok:
            inviati += 1
    return inviati


def ottieni_avvisi_recenti(ore: int = 48) -> list:
    """
    Restituisce gli avvisi memorizzati pubblicati nelle ultime N ore.
    Utilizzata da orario_tracker.py per inserire il riepilogo nel messaggio delle 06:30.
    """
    storico = carica_avvisi_visti()
    adesso = datetime.now(ROME_TZ)
    soglia = adesso - timedelta(hours=ore)

    recenti = []
    for item_id, info in storico.items():
        data_iso = info.get("data_iso")
        if not data_iso:
            continue
        try:
            dt = datetime.fromisoformat(data_iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=ROME_TZ)
            if dt >= soglia:
                recenti.append({
                    "materia": info.get("materia", "Fisica"),
                    "titolo": info.get("titolo", "Avviso"),
                    "autore": info.get("autore", ""),
                    "link": info.get("link", ""),
                    "data_dt": dt,
                    "data_str": dt.strftime("%d/%m %H:%M"),
                })
        except Exception:
            continue

    recenti.sort(key=lambda x: x["data_dt"], reverse=True)
    return recenti


def main():
    print("=" * 60)
    print("  Avvio Monitoraggio Avvisi Virtuale (Moodle UniBo)")
    adesso_roma = datetime.now(ROME_TZ)
    print(f"  Data e ora italiana: {adesso_roma.strftime('%d/%m/%Y %H:%M:%S')}")
    print("=" * 60)

    # 1. Rileva configurazione Email / IMAP (Gmail)
    email_user = os.getenv("EMAIL_ACCOUNT") or os.getenv("GMAIL_USER") or ""
    email_pass = os.getenv("EMAIL_APP_PASSWORD") or os.getenv("GMAIL_APP_PASSWORD") or ""
    imap_server = os.getenv("IMAP_SERVER") or "imap.gmail.com"

    # 2. Rileva configurazione RSS (se presente)
    feeds = load_virtuale_feeds()

    if not (email_user and email_pass) and not feeds:
        print("[INFO] Nessun canale di ricezione avvisi configurato (né Email IMAP né RSS).")
        print("[INFO] Per abilitare la ricezione via Gmail, imposta i secret:")
        print("       - EMAIL_ACCOUNT (es. tuo.indirizzo@gmail.com)")
        print("       - EMAIL_APP_PASSWORD (la password per le app di Google)")
        return

    storico = carica_avvisi_visti()
    is_first_run = (len(storico) == 0)
    print(f"[INFO] Storico avvisi memorizzati: {len(storico)} avvisi già noti.")

    nuovi_da_notificare = []

    # Esecuzione controllo via Email / IMAP
    if email_user and email_pass:
        print(f"\n[INFO] Controllo posta IMAP ({imap_server}) per {email_user}...")
        mail_items = fetch_virtuale_from_gmail(email_user, email_pass, imap_server=imap_server, days_back=7)
        for item in mail_items:
            item_id = item["id"]
            if item_id not in storico:
                storico[item_id] = {
                    "materia": item["materia"],
                    "titolo": item["titolo"],
                    "autore": item["autore"],
                    "link": item["link"],
                    "data_iso": item["data_iso"],
                    "first_seen": adesso_roma.isoformat(),
                }
                nuovi_da_notificare.append({
                    "materia": item["materia"],
                    "avviso": item
                })

    # Esecuzione controllo via RSS (se configurato)
    if feeds:
        print(f"\n[INFO] Controllo {len(feeds)} feed RSS configurati...")
        for materia, url in feeds.items():
            items = fetch_rss_feed(url)
            for item in items:
                item_id = item["id"]
                if item_id not in storico:
                    storico[item_id] = {
                        "materia": materia,
                        "titolo": item["titolo"],
                        "autore": item["autore"],
                        "link": item["link"],
                        "data_iso": item["data_iso"],
                        "first_seen": adesso_roma.isoformat(),
                    }
                    nuovi_da_notificare.append({
                        "materia": materia,
                        "avviso": item
                    })

    # Se è il primissimo avvio e sono stati trovati tantissimi avvisi storici vecchi,
    # memorizzali senza spammare decine di messaggi; se sono solo 1 o 2 (es. test), inviali subito.
    if is_first_run and len(nuovi_da_notificare) > 3:
        print(f"\n[INFO] Primo avvio: memorizzati {len(nuovi_da_notificare)} avvisi storici senza notificare per evitare spam.")
        salva_avvisi_visti(storico)
        return

    if not nuovi_da_notificare:
        print("\n[INFO] Nessun nuovo avviso trovato rispetto all'ultimo controllo.")
        salva_avvisi_visti(storico)
        return

    print(f"\n🚨 Trovati {len(nuovi_da_notificare)} NUOVI avvisi da notificare!")

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")

    if not (bot_token and chat_id):
        print("[WARN] TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID non configurati: stampo anteprima.")
        for el in nuovi_da_notificare:
            anteprima = costruisci_messaggio_avviso(el["avviso"], el["materia"])
            print("\n--- ANTEPRIMA TELEGRAM ---")
            print(anteprima)
            print("--------------------------")
    else:
        inviati = invia_nuovi_avvisi_telegram(nuovi_da_notificare, bot_token, chat_id)
        print(f"[INFO] Inviate con successo {inviati}/{len(nuovi_da_notificare)} notifiche Telegram.")

    salva_avvisi_visti(storico)
    print("[INFO] Storico avvisi aggiornato salvato con successo.")


if __name__ == "__main__":
    main()
