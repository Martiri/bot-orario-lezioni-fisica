"""
Modulo per il monitoraggio degli avvisi dei docenti pubblicati sui forum di Virtuale (Moodle UniBo).
Legge i Feed RSS privati dei corsi, rileva i nuovi post e invia notifiche dedicate su Telegram,
oltre a fornire il riepilogo degli avvisi recenti per il messaggio mattutino dell'orario.
"""

import email.utils
import html as html_lib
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
    # Sostituisce ritorni a capo tipici di Moodle
    t = re.sub(r"<br\s*/?>", "\n", testo_html, flags=re.IGNORECASE)
    t = re.sub(r"</p>", "\n\n", t, flags=re.IGNORECASE)
    t = re.sub(r"</div>", "\n", t, flags=re.IGNORECASE)
    t = re.sub(r"</li>", "\n", t, flags=re.IGNORECASE)
    # Rimuove tutti i restanti tag HTML
    t = re.sub(r"<[^>]+>", "", t)
    # Decodifica entità HTML (&amp;, &lt;, &gt;, &quot;, &#039;, ecc.)
    t = html_lib.unescape(t)
    # Rimuove spazi e linee vuote consecutive eccessive
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _esc(testo: str) -> str:
    """Escape per messaggi Telegram con parse_mode=HTML."""
    return (str(testo or "")).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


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
            # Se fosse un URL singolo passato come stringa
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

    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            content = resp.read()
    except Exception as e:
        print(f"[WARN] Impossibile scaricare feed RSS ({url[:45]}...): {e}")
        return []

    try:
        root = ET.fromstring(content)
    except Exception as e:
        print(f"[WARN] XML non valido per il feed RSS: {e}")
        return []

    items = []
    # Namespaces comuni in Moodle RSS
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

        # Autore (può essere <author> o <dc:creator>)
        author = it.findtext("author")
        if not author:
            author = it.findtext("dc:creator", namespaces=ns)
        author = (author or "Docente del corso").strip()

        # Data pubblicazione
        pub_str = it.findtext("pubDate") or ""
        dt_pub = None
        if pub_str:
            try:
                dt_pub = email.utils.parsedate_to_datetime(pub_str)
            except Exception:
                pass

        if not dt_pub:
            dt_pub = datetime.now(timezone.utc)

        # Converti a fuso orario di Roma
        dt_rome = dt_pub.astimezone(ROME_TZ)

        # Testo descrizione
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

    # Ordina dal più recente al più vecchio
    items.sort(key=lambda x: x["data_dt"], reverse=True)
    return items


def costruisci_messaggio_avviso(avviso: dict, nome_materia: str) -> str:
    """Formatta un singolo avviso come messaggio Telegram HTML curato."""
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
    """Effettua una chiamata HTTP alle API di Telegram."""
    url = f"https://api.telegram.org/bot{bot_token}/{method}"
    body = urllib.parse.urlencode(fields).encode("utf-8")
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    req = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status == 200
    except Exception as e:
        print(f"[ERROR] Telegram {method}: {e}")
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

    feeds = load_virtuale_feeds()
    if not feeds:
        print("[INFO] Nessun feed RSS di Virtuale configurato.")
        print("[INFO] Per abilitare le notifiche, imposta il Secret VIRTUALE_RSS_FEEDS in formato JSON, es:")
        print('       {"Meccanica Quantistica": "https://virtuale.unibo.it/...", "Fisica Nucleare": "https://..."}')
        return

    print(f"[INFO] Trovati {len(feeds)} corsi con feed RSS configurato:")
    for nome, url in feeds.items():
        print(f"  * {nome} -> {url[:50]}...")

    storico = carica_avvisi_visti()
    is_first_run = (len(storico) == 0)
    print(f"[INFO] Storico avvisi memorizzati: {len(storico)} avvisi già noti.")

    nuovi_da_notificare = []

    for materia, url in feeds.items():
        print(f"\n[INFO] Controllo feed per '{materia}'...")
        items = fetch_rss_feed(url)
        print(f"  → Trovati {len(items)} post nel feed.")

        for item in items:
            item_id = item["id"]
            if item_id not in storico:
                # Nuovo avviso trovato!
                storico[item_id] = {
                    "materia": materia,
                    "titolo": item["titolo"],
                    "autore": item["autore"],
                    "link": item["link"],
                    "data_iso": item["data_iso"],
                    "first_seen": adesso_roma.isoformat(),
                }
                if not is_first_run:
                    nuovi_da_notificare.append({
                        "materia": materia,
                        "avviso": item
                    })

    if is_first_run:
        print("\n[INFO] Primo avvio: memorizzati tutti gli avvisi esistenti senza notificare per evitare spam iniziale.")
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
