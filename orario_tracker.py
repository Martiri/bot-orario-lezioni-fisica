import json
import os
import re
import csv
import sys
import time
import unicodedata
import urllib.request
import urllib.parse
from datetime import datetime, date, timedelta, timezone
from zoneinfo import ZoneInfo

# Percorsi file
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
DATA_DIR = os.path.join(BASE_DIR, "data")
PREVIOUS_SCHEDULE_FILE = os.path.join(DATA_DIR, "previous_schedule.json")

# File generati e scaricabili
OUTPUT_CSV = os.path.join(BASE_DIR, "orario_lezioni.csv")
OUTPUT_MD_OGGI = os.path.join(BASE_DIR, "orario_oggi.md")
OUTPUT_MD_SETTIMANA = os.path.join(BASE_DIR, "orario_settimana.md")
OUTPUT_MD_COMPLETO = os.path.join(BASE_DIR, "orario_completo.md")
OUTPUT_ICS = os.path.join(BASE_DIR, "orario_lezioni.ics")
OUTPUT_HTML = os.path.join(BASE_DIR, "orario_lezioni.html")

ROME_TZ = ZoneInfo("Europe/Rome")

GIORNI_SETTIMANA = {
    0: "Lunedì",
    1: "Martedì",
    2: "Mercoledì",
    3: "Giovedì",
    4: "Venerdì",
    5: "Sabato",
    6: "Domenica"
}

def load_config():
    """Carica la configurazione da config.json ed eventuali variabili d'ambiente."""
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        cfg = json.load(f)
        
    env_canale = os.getenv("CANALE")
    if env_canale:
        cfg["canale"] = env_canale.strip().upper()
        
    return cfg

def normalize_text(text: str) -> str:
    """Rimuove accenti e trasforma in minuscolo per confronti robusti."""
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c)).strip()

def extract_channel(title: str, cod_sdoppiamento: str = "") -> str:
    """Estrae l'eventuale canale (A-L o M-Z) dal titolo dell'insegnamento o dal codice sdoppiamento."""
    combined = f"{title or ''} {cod_sdoppiamento or ''}".upper()
    if "(A-L)" in combined or "A-L" in combined:
        return "A-L"
    elif "(M-Z)" in combined or "M-Z" in combined:
        return "M-Z"
    return "TUTTI"

def clean_course_name(title: str) -> str:
    """Pulisce il nome del corso togliendo tag di moduli e canali per una lettura agevole."""
    t = title or ""
    t = re.sub(r"/\s*\([0-9]+\)\s*Modulo\s*[0-9]+", "", t, flags=re.IGNORECASE)
    t = re.sub(r"/\s*\([A-Z]-[A-Z]\)", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s+", " ", t).strip()
    return t

def matches_target_courses(title: str, target_courses: list) -> bool:
    norm_title = normalize_text(title)
    for c in target_courses:
        if normalize_text(c) in norm_title:
            return True
    return False

def filter_by_channel(event_channel: str, user_channel: str) -> bool:
    if not user_channel or user_channel in ("ALL", "TUTTI"):
        return True
    if event_channel == "TUTTI":
        return True
    return event_channel == user_channel

def fetch_schedule(api_url: str, anno: int, curricula: str, start_date: str, end_date: str) -> list:
    """
    Interroga l'API UniBo a blocchi di 30 giorni.
    Include logica di retry automatico con backoff per gestire temporanei disservizi o rate-limit del server Plone.
    """
    start_dt = datetime.strptime(start_date, "%Y-%m-%d").date()
    end_dt = datetime.strptime(end_date, "%Y-%m-%d").date()
    
    all_events = []
    chunk_start = start_dt
    
    while chunk_start < end_dt:
        chunk_end = min(chunk_start + timedelta(days=30), end_dt)
        params = {
            "anno": str(anno),
            "curricula": curricula,
            "start": chunk_start.strftime("%Y-%m-%d"),
            "end": chunk_end.strftime("%Y-%m-%d")
        }
        query_str = urllib.parse.urlencode(params)
        url = f"{api_url}?{query_str}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (UniBoPhysicsScheduleTracker)"})
        
        chunk_success = False
        for attempt in range(1, 4):
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    if resp.status == 200:
                        data = json.loads(resp.read().decode("utf-8"))
                        all_events.extend(data)
                        chunk_success = True
                        break
            except Exception as e:
                print(f"[WARN] Tentativo {attempt}/3 fallito per blocco {chunk_start} -> {chunk_end}: {e}")
                time.sleep(1.5)
                
        if not chunk_success:
            print(f"[ERRORE] Impossibile scaricare blocco {chunk_start} -> {chunk_end} dopo 3 tentativi.")
            
        chunk_start = chunk_end + timedelta(days=1)
        time.sleep(0.2)
        
    return all_events

def parse_events(raw_events: list, target_courses: list, user_channel: str) -> list:
    """Filtra, pulisce e ordina le lezioni restituite dall'API."""
    parsed = []
    seen = set()
    
    for ev in raw_events:
        title = (ev.get("title") or "").strip()
        if not matches_target_courses(title, target_courses):
            continue
            
        channel = extract_channel(title, ev.get("cod_sdoppiamento") or "")
        if not filter_by_channel(channel, user_channel):
            continue
            
        start_str = ev.get("start", "")
        end_str = ev.get("end", "")
        if not start_str or not end_str:
            continue
            
        dt_start = datetime.fromisoformat(start_str)
        dt_end = datetime.fromisoformat(end_str)
        lesson_date = dt_start.strftime("%Y-%m-%d")
        time_str = f"{dt_start.strftime('%H:%M')} - {dt_end.strftime('%H:%M')}"
        
        aule_nomi = []
        aule_indirizzi = []
        for a in ev.get("aule", []):
            nome = a.get("des_risorsa") or a.get("des_edificio") or "Aula da definire"
            ind = a.get("des_indirizzo") or a.get("des_ubicazione") or ""
            aule_nomi.append(nome.strip())
            if ind:
                aule_indirizzi.append(ind.strip())
                
        aula_str = " / ".join(dict.fromkeys(aule_nomi)) if aule_nomi else "Aula da definire"
        indirizzo_str = " / ".join(dict.fromkeys(aule_indirizzi)) if aule_indirizzi else ""
        docente = (ev.get("docente") or "Non specificato").strip()
        note = (ev.get("note") or "").strip()
        cleaned_title = clean_course_name(title)
        
        lesson = {
            "id": f"{lesson_date}_{cleaned_title}_{channel}_{time_str}",
            "data": lesson_date,
            "giorno": GIORNI_SETTIMANA[dt_start.weekday()],
            "ora_inizio": dt_start.strftime("%H:%M"),
            "ora_fine": dt_end.strftime("%H:%M"),
            "orario": time_str,
            "corso": cleaned_title,
            "corso_completo": title,
            "canale": channel,
            "docente": docente,
            "aula": aula_str,
            "indirizzo": indirizzo_str,
            "note": note,
            "start_iso": start_str,
            "end_iso": end_str
        }
        
        if lesson["id"] not in seen:
            seen.add(lesson["id"])
            parsed.append(lesson)
            
    parsed.sort(key=lambda x: (x["data"], x["ora_inizio"], x["corso"]))
    return parsed

def detect_schedule_changes(prev_lessons: list, curr_lessons: list, today_str: str, target_courses: list = None) -> list:
    """
    Rileva variazioni tra la precedente esecuzione e quella odierna:
    - Cambi di aula
    - Cambi di orario
    - Lezioni cancellate o anticipate/posticipate
    - Nuove lezioni inserite
    """
    if not prev_lessons:
        return []
        
    changes = []
    
    # Se specificato target_courses, filtriamo le lezioni precedenti per evitare
    # falsi allarmi di cancellazione nel caso in cui un corso sia stato rimosso dai seguiti
    filtered_prev = prev_lessons
    if target_courses:
        filtered_prev = [x for x in prev_lessons if matches_target_courses(x.get("corso", ""), target_courses)]
    
    # Mappiamo le lezioni future (da oggi compreso in poi)
    # Chiave univoca della lezione su base giornaliera
    prev_map = {
        f"{x['data']}_{normalize_text(x['corso'])}_{x['canale']}": x 
        for x in filtered_prev if x['data'] >= today_str
    }
    curr_map = {
        f"{x['data']}_{normalize_text(x['corso'])}_{x['canale']}": x 
        for x in curr_lessons if x['data'] >= today_str
    }
    
    # 1. Verifica modifiche o cancellazioni per lezioni precedentemente note
    for key, prev_item in prev_map.items():
        if key in curr_map:
            curr_item = curr_map[key]
            # Controllo cambio aula
            if prev_item["aula"] != curr_item["aula"]:
                changes.append({
                    "tipo": "CAMBIO_AULA",
                    "data": curr_item["data"],
                    "giorno": curr_item["giorno"],
                    "corso": curr_item["corso"],
                    "canale": curr_item["canale"],
                    "vecchio": prev_item["aula"],
                    "nuovo": curr_item["aula"],
                    "orario": curr_item["orario"],
                    "dettagli": f"Il {curr_item['data']} ({curr_item['giorno']}), '{curr_item['corso']}' ({curr_item['orario']}) ha cambiato aula: da '{prev_item['aula']}' a '{curr_item['aula']}'"
                })
            # Controllo cambio orario
            if prev_item["orario"] != curr_item["orario"]:
                changes.append({
                    "tipo": "CAMBIO_ORARIO",
                    "data": curr_item["data"],
                    "giorno": curr_item["giorno"],
                    "corso": curr_item["corso"],
                    "canale": curr_item["canale"],
                    "vecchio": prev_item["orario"],
                    "nuovo": curr_item["orario"],
                    "aula": curr_item["aula"],
                    "dettagli": f"Il {curr_item['data']} ({curr_item['giorno']}), '{curr_item['corso']}' ha cambiato orario: da '{prev_item['orario']}' a '{curr_item['orario']}' (Aula: {curr_item['aula']})"
                })
            # Controllo note/avvisi del docente
            if curr_item["note"] and curr_item["note"] != prev_item.get("note", ""):
                changes.append({
                    "tipo": "NUOVA_NOTA",
                    "data": curr_item["data"],
                    "giorno": curr_item["giorno"],
                    "corso": curr_item["corso"],
                    "canale": curr_item["canale"],
                    "vecchio": prev_item.get("note", ""),
                    "nuovo": curr_item["note"],
                    "dettagli": f"Avviso docente per '{curr_item['corso']}' del {curr_item['data']}: {curr_item['note']}"
                })
        else:
            # Lezione cancellata o spostata di data
            changes.append({
                "tipo": "CANCELLAZIONE",
                "data": prev_item["data"],
                "giorno": prev_item["giorno"],
                "corso": prev_item["corso"],
                "canale": prev_item["canale"],
                "vecchio": f"{prev_item['orario']} in {prev_item['aula']}",
                "nuovo": "NON PIÙ IN CALENDARIO",
                "dettagli": f"⚠️ LEZIONE ANNULLATA: '{prev_item['corso']}' del {prev_item['data']} ({prev_item['giorno']} {prev_item['orario']}) in {prev_item['aula']} non è più presente in calendario."
            })
            
    # 2. Controllo nuove lezioni comparse
    # Verifichiamo se il corso era già presente nello storico per evitare
    # decine di falsi allarmi di nuova lezione quando si aggiunge un intero insegnamento alla config
    prev_courses = {normalize_text(x["corso"]) for x in filtered_prev}
    for key, curr_item in curr_map.items():
        if key not in prev_map:
            if normalize_text(curr_item["corso"]) not in prev_courses:
                continue
            changes.append({
                "tipo": "NUOVA_LEZIONE",
                "data": curr_item["data"],
                "giorno": curr_item["giorno"],
                "corso": curr_item["corso"],
                "canale": curr_item["canale"],
                "vecchio": None,
                "nuovo": f"{curr_item['orario']} in {curr_item['aula']}",
                "dettagli": f"🆕 NUOVA LEZIONE: '{curr_item['corso']}' programmata per il {curr_item['data']} ({curr_item['giorno']} {curr_item['orario']}) in {curr_item['aula']}."
            })
            
    return changes

def export_csv(schedule: list, file_path: str):
    """Esporta la tabella in formato CSV UTF-8 (compatibile con Excel/Google Sheets)."""
    fields = ["Data", "Giorno", "Orario", "Insegnamento", "Canale", "Docente", "Aula", "Indirizzo", "Note"]
    with open(file_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(fields)
        for item in schedule:
            writer.writerow([
                item["data"],
                item["giorno"],
                item["orario"],
                item["corso"],
                item["canale"],
                item["docente"],
                item["aula"],
                item["indirizzo"],
                item["note"]
            ])

def export_markdown_table(schedule: list, title: str, file_path: str):
    """Esporta la tabella in formato Markdown leggibile in GitHub o viewer markdown."""
    lines = [f"# {title}\n"]
    if not schedule:
        lines.append("_Nessuna lezione programmata per questo periodo._\n")
    else:
        lines.append("| Data | Giorno | Orario | Insegnamento | Canale | Aula | Indirizzo | Docente | Note |")
        lines.append("| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :--- |")
        for item in schedule:
            note_str = item['note'] if item['note'] else "-"
            lines.append(f"| {item['data']} | {item['giorno']} | **{item['orario']}** | **{item['corso']}** | {item['canale']} | {item['aula']} | {item['indirizzo']} | {item['docente']} | {note_str} |")
        lines.append("\n")
    with open(file_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

def export_html_table(schedule: list, title: str, file_path: str):
    """Genera una tabella HTML responsive con filtri visivi."""
    rows = []
    for item in schedule:
        note_cell = f"<span class='note-text'>⚠️ {item['note']}</span>" if item['note'] else ""
        rows.append(f"""
        <tr>
            <td data-label="Data"><strong>{item['data']}</strong><br><span class="day-badge">{item['giorno']}</span></td>
            <td data-label="Orario"><span class="badge time">{item['orario']}</span></td>
            <td data-label="Insegnamento"><strong>{item['corso']}</strong></td>
            <td data-label="Canale"><span class="badge channel">{item['canale']}</span></td>
            <td data-label="Aula & Sede"><strong>{item['aula']}</strong><br><small class="text-muted">{item['indirizzo']}</small></td>
            <td data-label="Docente">{item['docente']}</td>
            <td data-label="Note">{note_cell}</td>
        </tr>
        """)
    html_content = f"""<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 24px; background: #f8f9fa; color: #212529; }}
  h1 {{ color: #bb2e29; margin-bottom: 4px; }}
  p.subtitle {{ color: #6c757d; margin-top: 0; }}
  .container {{ background: white; border-radius: 12px; box-shadow: 0 4px 12px rgba(0,0,0,0.08); padding: 20px; overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ padding: 12px 14px; text-align: left; border-bottom: 1px solid #e9ecef; }}
  th {{ background-color: #f1f3f5; font-weight: 600; color: #495057; }}
  tr:hover {{ background-color: #f8f9fa; }}
  .badge {{ padding: 4px 10px; border-radius: 6px; font-size: 0.85em; font-weight: 600; display: inline-block; }}
  .time {{ background: #e3f2fd; color: #0d47a1; }}
  .channel {{ background: #e8f5e9; color: #1b5e20; }}
  .day-badge {{ color: #495057; font-size: 0.9em; }}
  .text-muted {{ color: #6c757d; }}
  .note-text {{ color: #d9480f; font-weight: 500; font-size: 0.9em; }}
</style>
</head>
<body>
<h1>🎓 {title}</h1>
<p class="subtitle">Tracciamento orari Fisica UniBo (Bologna) - Generato in automatico via GitHub Actions</p>
<div class="container">
<table>
<thead>
<tr>
  <th>Data & Giorno</th><th>Orario</th><th>Insegnamento</th><th>Canale</th><th>Aula & Indirizzo</th><th>Docente</th><th>Note</th>
</tr>
</thead>
<tbody>
{''.join(rows)}
</tbody>
</table>
</div>
</body>
</html>"""
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(html_content)

def export_ics(schedule: list, file_path: str):
    """Genera file iCalendar (.ics) importabile direttamente su smartphone o Google Calendar."""
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//UniBo Physics Timetable Tracker//IT",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Orario Fisica UniBo",
        "X-WR-TIMEZONE:Europe/Rome"
    ]
    
    for item in schedule:
        dt_s = datetime.fromisoformat(item["start_iso"]).strftime("%Y%m%dT%H%M%S")
        dt_e = datetime.fromisoformat(item["end_iso"]).strftime("%Y%m%dT%H%M%S")
        summary = f"{item['corso']} [{item['canale']}]" if item['canale'] != 'TUTTI' else item['corso']
        location = f"{item['aula']}, {item['indirizzo']}".strip(", ")
        desc = f"Docente: {item['docente']}\\nAula: {item['aula']}\\nNote: {item['note']}"
        uid = f"{item['id']}@unibo-physics"
        
        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{uid}",
            f"DTSTAMP:{datetime.now(ROME_TZ).strftime('%Y%m%dT%H%M%SZ')}",
            f"DTSTART;TZID=Europe/Rome:{dt_s}",
            f"DTEND;TZID=Europe/Rome:{dt_e}",
            f"SUMMARY:{summary}",
            f"LOCATION:{location}",
            f"DESCRIPTION:{desc}",
            "END:VEVENT"
        ])
        
    lines.append("END:VCALENDAR")
    with open(file_path, "w", encoding="utf-8") as f:
        f.write("\r\n".join(lines))

def build_issue_markdown(today_lessons, week_lessons, changes, is_first_run, now_dt):
    """Costruisce il titolo e il corpo formattato in Markdown per la Issue di GitHub."""
    date_str = now_dt.strftime("%d/%m/%Y")
    day_name = GIORNI_SETTIMANA[now_dt.weekday()]
    
    if changes:
        title = f"🚨 Variazione Orario/Aula — Fisica Triennale ({date_str})"
    elif today_lessons:
        title = f"📚 Orario Lezioni — {day_name} {date_str}"
    else:
        title = f"🗓️ Orario Lezioni — Settimana del {date_str}"
        
    lines = []
    lines.append(f"# 🎓 Orario Lezioni Fisica (UniBo) — {day_name} {date_str}\n")
    
    # 1. VARIAZIONI DI AULA O ORARIO
    if is_first_run:
        lines.append("> [!NOTE]")
        lines.append("> **Inizializzazione completata**: Il calendario è stato registrato. Da domani qualsiasi spostamento di aula o modifica di orario verrà evidenziato qui con massima priorità.\n")
    elif changes:
        lines.append("> [!WARNING]")
        lines.append(f"> ### 🚨 Rilevate {len(changes)} variazioni rispetto al calendario precedente!\n")
        for ch in changes:
            if ch["tipo"] == "CAMBIO_AULA":
                lines.append(f"- 🏛️ **CAMBIO AULA** — **{ch['corso']}** ({ch['data']}, {ch['giorno']} {ch['orario']}):")
                lines.append(f"  - Vecchia aula: ~~{ch['vecchio']}~~")
                lines.append(f"  - **Nuova aula**: **{ch['nuovo']}**")
            elif ch["tipo"] == "CAMBIO_ORARIO":
                lines.append(f"- ⏰ **CAMBIO ORARIO** — **{ch['corso']}** ({ch['data']}, {ch['giorno']}):")
                lines.append(f"  - Vecchio orario: ~~{ch['vecchio']}~~")
                lines.append(f"  - **Nuovo orario**: **{ch['nuovo']}** (Aula: {ch.get('aula', '-')})")
            elif ch["tipo"] == "CANCELLAZIONE":
                lines.append(f"- ❌ **ANNULLAMENTO**: {ch['dettagli']}")
            elif ch["tipo"] == "NUOVA_LEZIONE":
                lines.append(f"- 🆕 **NUOVA LEZIONE**: {ch['dettagli']}")
            elif ch["tipo"] == "NUOVA_NOTA":
                lines.append(f"- 📝 **AVVISO**: {ch['dettagli']}")
        lines.append("")
    else:
        lines.append("> [!TIP]")
        lines.append("> ✅ **Nessuna variazione**: Tutte le aule e gli orari sono confermati rispetto all'ultimo controllo.\n")
        
    # 2. LEZIONI DI OGGI
    lines.append(f"## 📅 Lezioni di Oggi ({day_name} {date_str})\n")
    if not today_lessons:
        lines.append("🏖️ *Nessuna lezione in programma per oggi.*\n")
    else:
        lines.append("| Orario | Insegnamento | Canale | Aula | Docente | Note |")
        lines.append("| :--- | :--- | :---: | :--- | :--- | :--- |")
        for l in today_lessons:
            chan = l['canale'] if l['canale'] != "TUTTI" else "Tutti"
            aula_info = l['aula']
            if l.get('indirizzo'):
                aula_info += f"<br><small>📍 {l['indirizzo']}</small>"
            note_info = l.get('note', '') or '-'
            lines.append(f"| **{l['orario']}** | **{l['corso']}** | `{chan}` | {aula_info} | {l['docente']} | {note_info} |")
        lines.append("")
        
    # 3. PROSSIME LEZIONI DELLA SETTIMANA
    lines.append("## 🗓️ Prossime Lezioni nei Prossimi 7 Giorni\n")
    if not week_lessons:
        lines.append("*Nessuna lezione in programma nei prossimi 7 giorni.*\n")
    else:
        lines.append("| Data | Giorno | Orario | Insegnamento | Canale | Aula |")
        lines.append("| :--- | :--- | :--- | :--- | :---: | :--- |")
        for l in week_lessons[:15]:
            chan = l['canale'] if l['canale'] != "TUTTI" else "Tutti"
            d_fmt = f"{l['data'][8:10]}/{l['data'][5:7]}"
            lines.append(f"| {d_fmt} | {l['giorno']} | {l['orario']} | {l['corso']} | `{chan}` | {l['aula']} |")
        if len(week_lessons) > 15:
            lines.append(f"| ... | ... | ... | *Altre {len(week_lessons)-15} lezioni nel file CSV* | | |")
        lines.append("")
        
    # 4. DOWNLOAD E TABELLE
    repo_name = os.getenv("GITHUB_REPOSITORY", "Martiri/bot-orario-lezioni-fisica")
    raw_base = f"https://raw.githubusercontent.com/{repo_name}/main"
    blob_base = f"https://github.com/{repo_name}/blob/main"
    owner = os.getenv("GITHUB_REPOSITORY_OWNER") or (repo_name.split("/")[0] if "/" in repo_name else "Martiri")

    lines.append("---")
    lines.append("### 📥 Tabelle e Calendari Scaricabili")
    lines.append(f"- 📅 **Calendario iCal (Google / Apple / Outlook)**: [📲 Scarica / Aggiungi `orario_lezioni.ics`]({raw_base}/orario_lezioni.ics)")
    lines.append(f"- 📊 **Tabella CSV (Excel / Sheets)**: [📥 Scarica `orario_lezioni.csv`]({raw_base}/orario_lezioni.csv) • [Visualizza su GitHub]({blob_base}/orario_lezioni.csv)")
    lines.append(f"- 🌐 **Pagina Web Interattiva**: [Visualizza `orario_lezioni.html`]({blob_base}/orario_lezioni.html)")
    lines.append(f"- 📄 **Elenco Testuale di Oggi**: [Visualizza `orario_oggi.md`]({blob_base}/orario_oggi.md)")
    lines.append(f"\n*Notifica generata automaticamente per @{owner} dal Tracciatore Orari Lezioni UniBo.*")
    
    return title, "\n".join(lines)

# ---------------------------------------------------------------------------
# Notifica Telegram: messaggio testuale curato + immagine settimanale (PNG)
# ---------------------------------------------------------------------------

REPO_SLUG = os.getenv("GITHUB_REPOSITORY", "Martiri/bot-orario-lezioni-fisica")
LINK_ORARIO_HTML = f"https://htmlpreview.github.io/?https://github.com/{REPO_SLUG}/blob/main/orario_lezioni.html"
LINK_ICS = f"https://raw.githubusercontent.com/{REPO_SLUG}/main/orario_lezioni.ics"
ULTIMO_INVIO_FILE = os.path.join(DATA_DIR, "ultimo_invio.json")
MONDAY_SCHEDULE_FILE = os.path.join(DATA_DIR, "monday_schedule.json")
NOTIFIED_CHANGES_FILE = os.path.join(DATA_DIR, "notified_changes_this_week.json")
WEEK_PNG = os.path.join(BASE_DIR, ".settimana.png")  # file temporaneo, non committato
ORA_MINIMA_ESECUZIONE = 6  # ora italiana minima (06:30)
MINUTO_MINIMO_ESECUZIONE = 30

MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio",
        "agosto", "settembre", "ottobre", "novembre", "dicembre"]
GIORNI_BREVI = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"]

# Stile per materia: (parola chiave normalizzata, nome breve, emoji, colore)
STILE_CORSI = [
    ("meccanica quantistica", "Meccanica Quantistica", "⚛️", "#5B5BD6"),
    ("nucleare", "Fisica Nucleare e Subnucleare", "☢️", "#E5484D"),
    ("materia", "Fisica della Materia", "💎", "#12A594"),
    ("elettronica", "Laboratorio di Elettronica", "🔌", "#F76B15"),
    ("orientamento", "Attività Formativa e di Orientamento", "🧭", "#8E8C99"),
    ("astrofisica", "Astrofisica", "🔭", "#3E63DD"),
    ("data science", "Data Science", "📊", "#D6409F"),
    ("relativita", "Relatività Generale", "🌌", "#6E56CF"),
    ("mathematical methods", "Mathematical Methods", "📐", "#AD7F58"),
]
STILE_DEFAULT = (None, None, "📘", "#30A46C")
PAROLE_MINUSCOLE = {"di", "da", "del", "della", "dei", "e", "ed", "in", "a", "al", "alla", "per", "con"}


def stile_corso(corso: str):
    norm = normalize_text(corso)
    for chiave, nome, emoji, colore in STILE_CORSI:
        if chiave in norm:
            return nome, emoji, colore
    return smart_title(corso), STILE_DEFAULT[2], STILE_DEFAULT[3]


def smart_title(testo: str) -> str:
    """'AULA VII PIANO (ACCESSO DA VIA X)' -> 'Aula VII Piano (Accesso da Via X)'."""
    if not testo:
        return ""
    out = []
    for i, parola in enumerate(testo.split()):
        nuda = parola.strip("()[],.-").lower()
        if re.fullmatch(r"[ivxlcdm]+", nuda) and len(nuda) <= 4 and nuda not in {"di", "mi", "ci", "dici"}:
            out.append(parola.upper())
        elif i > 0 and nuda in PAROLE_MINUSCOLE:
            out.append(parola.lower())
        else:
            out.append(re.sub(r"[A-Za-zÀ-ÿ]+", lambda m: m.group(0).capitalize(), parola, count=1)
                       if parola.isupper() or parola.islower() else parola)
    return " ".join(out)


def _esc(testo) -> str:
    return (str(testo or "")).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _link_maps(indirizzo: str, testo: str) -> str:
    if not indirizzo:
        return f"<b>{_esc(testo)}</b>"
    q = urllib.parse.quote_plus(indirizzo.split(" / ")[0])
    return f'<a href="https://www.google.com/maps/search/?api=1&amp;query={q}"><b>{_esc(testo)}</b></a>'


def _data_lunga(d: date) -> str:
    return f"{GIORNI_SETTIMANA[d.weekday()]} {d.day} {MESI[d.month - 1]}"


def _data_breve(data_iso: str) -> str:
    d = date.fromisoformat(data_iso)
    return f"{GIORNI_BREVI[d.weekday()].lower()} {d.day:02d}/{d.month:02d}"


def _riga_variazione(ch: dict) -> str:
    nome, emoji, _ = stile_corso(ch["corso"])
    quando = _data_breve(ch["data"])
    if ch["tipo"] == "CAMBIO_AULA":
        return (f"🏛️ <b>{_esc(nome)}</b> · {quando} {ch.get('orario', '')}\n"
                f"     <s>{_esc(smart_title(ch['vecchio']))}</s> ➜ <b>{_esc(smart_title(ch['nuovo']))}</b>")
    if ch["tipo"] == "CAMBIO_ORARIO":
        return (f"⏰ <b>{_esc(nome)}</b> · {quando}\n"
                f"     <s>{_esc(ch['vecchio'])}</s> ➜ <b>{_esc(ch['nuovo'])}</b>")
    if ch["tipo"] == "CANCELLAZIONE":
        return f"❌ <b>{_esc(nome)}</b> · {quando} — <b>annullata</b>\n     <s>{_esc(smart_title(ch['vecchio']))}</s>"
    if ch["tipo"] == "NUOVA_LEZIONE":
        return f"🆕 <b>{_esc(nome)}</b> · {quando}\n     {_esc(smart_title(ch['nuovo']))}"
    if ch["tipo"] == "NUOVA_NOTA":
        return f"📝 <b>{_esc(nome)}</b> · {quando}\n     <i>{_esc(ch['nuovo'])}</i>"
    return f"• {_esc(ch.get('dettagli', ''))}"


def _minuti(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def make_change_id(ch: dict) -> str:
    """Chiave univoca per identificare una specifica variazione."""
    tipo = ch.get("tipo", "")
    data = ch.get("data", "")
    corso = normalize_text(ch.get("corso", ""))
    canale = ch.get("canale", "")
    vecchio = normalize_text(str(ch.get("vecchio", ""))[:30])
    nuovo = normalize_text(str(ch.get("nuovo", ""))[:30])
    return f"{tipo}_{data}_{corso}_{canale}_{vecchio}_{nuovo}"


def load_monday_schedule(week_start_str: str) -> list:
    """Carica l'orario di riferimento salvato il lunedì per la settimana corrente."""
    if os.path.exists(MONDAY_SCHEDULE_FILE):
        try:
            with open(MONDAY_SCHEDULE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and data.get("week_start") == week_start_str:
                    return data.get("lessons", [])
        except Exception as e:
            print(f"[WARN] Impossibile leggere {MONDAY_SCHEDULE_FILE}: {e}")
    return []


def save_monday_schedule(week_start_str: str, lessons: list, now_iso: str):
    """Salva l'orario di inizio settimana (lunedì) come riferimento per rilevare modifiche."""
    os.makedirs(DATA_DIR, exist_ok=True)
    try:
        with open(MONDAY_SCHEDULE_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "week_start": week_start_str,
                "saved_at": now_iso,
                "lessons": lessons
            }, f, indent=2, ensure_ascii=False)
        print(f"[INFO] Orario di riferimento di lunedì salvato in {MONDAY_SCHEDULE_FILE}")
    except Exception as e:
        print(f"[WARN] Errore salvataggio {MONDAY_SCHEDULE_FILE}: {e}")


def load_notified_changes(week_start_str: str) -> set:
    """Carica l'elenco delle variazioni già notificate durante la settimana corrente."""
    if os.path.exists(NOTIFIED_CHANGES_FILE):
        try:
            with open(NOTIFIED_CHANGES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and data.get("week_start") == week_start_str:
                    return set(data.get("notified_ids", []))
        except Exception as e:
            print(f"[WARN] Impossibile leggere {NOTIFIED_CHANGES_FILE}: {e}")
    return set()


def save_notified_changes(week_start_str: str, notified_ids: set):
    """Memorizza le variazioni notificate per evitare avvisi ripetuti."""
    os.makedirs(DATA_DIR, exist_ok=True)
    try:
        with open(NOTIFIED_CHANGES_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "week_start": week_start_str,
                "notified_ids": sorted(list(notified_ids))
            }, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[WARN] Errore salvataggio {NOTIFIED_CHANGES_FILE}: {e}")


def build_telegram_message(
    today_lessons,
    upcoming_lessons,
    changes,
    is_first_run,
    now_dt,
    canale,
    is_monday=False,
    is_variation_alert=False,
    used_cached_schedule=False,
    calendar_events=None,
    active_tasks=None,
) -> str:
    """
    Messaggio HTML mattutino strutturato in 4 sezioni:
      1. 📅 Orario Lezioni del Giorno (con link Google Maps)
      2. 🗓️ Impegni Personali (Google Calendar)
      3. ✅ Task & Da Fare (Google Tasks)
      4. 📢 Avvisi Recenti da Virtuale (ultime 48h)
    """
    oggi = now_dt.date()

    if is_variation_alert:
        righe = [
            "🚨 <b>Variazione Orario rispetto a Lunedì!</b>",
            f"<i>Fisica 3° anno · canale {_esc(canale)} · {_data_lunga(oggi)}</i>",
            ""
        ]
        righe.append(f"⚠️ <b>Dettaglio modifiche rilevate ({len(changes)}):</b>")
        for ch in changes[:10]:
            righe.append(_riga_variazione(ch))
        if len(changes) > 10:
            righe.append(f"<i>…e altre {len(changes) - 10} variazioni</i>")
        righe.append("")
    elif is_monday:
        righe = [
            f"📚 <b>Lunedì {oggi.day} {MESI[oggi.month - 1]} · Orario Settimanale</b>",
            f"<i>Fisica 3° anno · canale {_esc(canale)}</i>",
            ""
        ]
        if is_first_run:
            righe += ["ℹ️ <i>Calendario inizializzato: ogni mattina alle 06:30 controllo eventuali cambi di aula o orario rispetto all'orario iniziale.</i>", ""]
        elif changes:
            righe.append(f"🚨 <b>Variazioni rispetto allo storico precedente ({len(changes)})</b>")
            for ch in changes[:10]:
                righe.append(_riga_variazione(ch))
            righe.append("")
    else:
        righe = [
            f"📚 <b>{_data_lunga(oggi)}</b>",
            f"<i>Fisica 3° anno · canale {_esc(canale)}</i>",
            ""
        ]
        if changes:
            righe.append(f"🚨 <b>Variazioni ({len(changes)})</b>")
            for ch in changes[:10]:
                righe.append(_riga_variazione(ch))
            righe.append("")

    if used_cached_schedule:
        righe.append("⚠️ <i>Sito UniBo in manutenzione: orario letto dalla cache locale</i>")
        righe.append("")

    # 1. Sezione Orario Lezioni del Giorno
    if today_lessons:
        inizio, fine = today_lessons[0]["ora_inizio"], max(l["ora_fine"] for l in today_lessons)
        n = len(today_lessons)
        titolo_oggi = (
            f"📅 <b>Lezioni di Oggi (aggiornate) · {n} lezion{'e' if n == 1 else 'i'}</b>"
            if is_variation_alert
            else f"📅 <b>Orario Lezioni di Oggi · {n} lezion{'e' if n == 1 else 'i'}</b>"
        )
        righe.append(f"{titolo_oggi}  <i>({inizio} → {fine})</i>")
        righe.append("")
        precedente_fine = None
        for l in today_lessons:
            if precedente_fine and _minuti(l["ora_inizio"]) - _minuti(precedente_fine) >= 60:
                righe.append(f"☕ <i>pausa {precedente_fine}–{l['ora_inizio']}</i>")
                righe.append("")
            nome, emoji, _ = stile_corso(l["corso"])
            canale_txt = f" <i>[{l['canale']}]</i>" if l["canale"] not in ("TUTTI", canale) else ""
            righe.append(f"{emoji} <code>{l['ora_inizio']}–{l['ora_fine']}</code>  <b>{_esc(nome)}</b>{canale_txt}")
            righe.append(f"      📍 {_link_maps(l.get('indirizzo', ''), smart_title(l['aula']))}")
            righe.append(f"      👤 {_esc(l['docente'])}")
            if l.get("note"):
                righe.append(f"      ⚠️ <i>{_esc(l['note'])}</i>")
            righe.append("")
            precedente_fine = l["ora_fine"]
    elif not is_variation_alert:
        righe += ["🏖️ <b>Nessuna lezione oggi</b>", ""]

    # Prossimo giorno con lezioni (mostrato il lunedì o nei giorni senza lezioni)
    prossime = [l for l in upcoming_lessons if l["data"] > oggi.isoformat()]
    if prossime and (is_monday or not today_lessons):
        giorno = prossime[0]["data"]
        del_giorno = [l for l in prossime if l["data"] == giorno]
        d = date.fromisoformat(giorno)
        etichetta = "Domani" if d == oggi + timedelta(days=1) else _data_lunga(d)
        nomi_materie = list(dict.fromkeys(clean_course_name(l['corso']) for l in del_giorno))
        materie_txt = f"({', '.join(nomi_materie)})" if nomi_materie else ""
        righe.append(f"⏭️ <b>{etichetta}</b>: {len(del_giorno)} lezion{'e' if len(del_giorno) == 1 else 'i'} "
                     f"dalle {del_giorno[0]['ora_inizio']} {materie_txt}".strip())

    # 2. Sezione Impegni Personali (Google Calendar)
    if calendar_events:
        try:
            from google_personal_tracker import formatta_sezione_calendar_html
            righe.extend(formatta_sezione_calendar_html(calendar_events))
        except Exception as e:
            print(f"[WARN] Impossibile formattare sezione Google Calendar: {e}")

    # 3. Sezione Task & Da Fare (Google Tasks)
    if active_tasks:
        try:
            from google_personal_tracker import formatta_sezione_tasks_html
            righe.extend(formatta_sezione_tasks_html(active_tasks))
        except Exception as e:
            print(f"[WARN] Impossibile formattare sezione Google Tasks: {e}")

    # 4. Sezione Avvisi Recenti da Virtuale (ultime 48 ore)
    try:
        from virtuale_tracker import ottieni_avvisi_recenti, get_emoji_corso
        avvisi_recenti = ottieni_avvisi_recenti(ore=48)
        if avvisi_recenti:
            righe.append("")
            righe.append("📢 <b>Avvisi Recenti da Virtuale (ultime 48h)</b>")
            for avv in avvisi_recenti[:4]:
                em = get_emoji_corso(avv["materia"])
                titolo_link = f'<a href="{avv["link"]}"><b>{_esc(avv["titolo"])}</b></a>' if avv.get("link") else f'<b>{_esc(avv["titolo"])}</b>'
                doc_str = f" · <i>{_esc(avv['autore'])}</i>" if avv.get("autore") else ""
                righe.append(f"{em} {titolo_link} ({avv['data_str']}){doc_str}")
    except Exception as e:
        print(f"[WARN] Impossibile recuperare avvisi recenti da virtuale_tracker: {e}")

    righe.append("━━━━━━━━━━━━━━")
    righe.append(f'🗂 <a href="{LINK_ORARIO_HTML}">Orario completo</a> · 📅 <a href="{LINK_ICS}">Calendario .ics</a>')

    testo = "\n".join(righe)
    if len(testo) > 4000:
        testo = testo[:3900] + "\n<i>…messaggio troncato</i>"
    return testo


def render_week_png(schedule: list, week_start: date, today: date, changes: list, canale: str, file_path: str) -> bool:
    """Disegna la griglia settimanale stile calendario (colori per materia). True se generata."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import FancyBboxPatch
        import textwrap
    except ImportError:
        print("[WARN] matplotlib non installato: salto l'immagine settimanale.")
        return False

    giorni = [week_start + timedelta(days=i) for i in range(6)]
    lezioni = [l for l in schedule if giorni[0].isoformat() <= l["data"] <= giorni[-1].isoformat()]
    if not any(l["data"] == giorni[5].isoformat() for l in lezioni):
        giorni = giorni[:5]  # sabato solo se serve
    if not lezioni:
        return False

    variate = {(c["data"], normalize_text(c["corso"])) for c in changes if c["tipo"] != "CANCELLAZIONE"}
    h_min = min(8, min(_minuti(l["ora_inizio"]) // 60 for l in lezioni))
    h_max = max(18, -(-max(_minuti(l["ora_fine"]) for l in lezioni) // 60))

    BG, GRID, TXT, MUTED, ACCENT = "#F7F8FA", "#E3E5EA", "#1C2024", "#80838D", "#BB2E29"
    n = len(giorni)
    fig = plt.figure(figsize=(2.3 * n + 1.2, 0.62 * (h_max - h_min) + 1.9), dpi=170)
    fig.patch.set_facecolor(BG)
    ax = fig.add_axes([0.065, 0.03, 0.925, 0.80])
    ax.set_facecolor("white")
    ax.set_xlim(0, n)
    ax.set_ylim(h_max, h_min)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_xticks([])
    ax.set_yticks(range(h_min, h_max + 1))
    ax.set_yticklabels([f"{h:02d}:00" for h in range(h_min, h_max + 1)], fontsize=8.5, color=MUTED)
    ax.tick_params(axis="y", length=0, pad=6)
    for h in range(h_min, h_max + 1):
        ax.axhline(h, color=GRID, lw=0.8, zorder=0)
    for i in range(1, n):
        ax.axvline(i, color=GRID, lw=0.8, zorder=0)

    # Titolo e intestazioni dei giorni
    fine_sett = giorni[-1]
    periodo = (f"{giorni[0].day}–{fine_sett.day} {MESI[fine_sett.month - 1]} {fine_sett.year}"
               if giorni[0].month == fine_sett.month else
               f"{giorni[0].day} {MESI[giorni[0].month - 1]} – {fine_sett.day} {MESI[fine_sett.month - 1]} {fine_sett.year}")
    fig.text(0.065, 0.955, "Orario della settimana", fontsize=17, fontweight="bold", color=TXT, va="center")
    fig.text(0.065, 0.915, f"{periodo}  ·  Fisica 3° anno  ·  canale {canale}", fontsize=10, color=MUTED, va="center")
    for i, g in enumerate(giorni):
        is_oggi = g == today
        x = 0.065 + 0.925 * (i + 0.5) / n
        if is_oggi:
            ax.add_patch(plt.Rectangle((i, h_min), 1, h_max - h_min, color="#FFF4F2", zorder=0.5))
        fig.text(x, 0.855, f"{GIORNI_BREVI[g.weekday()]} {g.day:02d}/{g.month:02d}", ha="center", va="center",
                 fontsize=11, fontweight="bold", color="white" if is_oggi else TXT,
                 bbox=dict(boxstyle="round,pad=0.35", fc=ACCENT, ec="none") if is_oggi else None)

    # Corsie per lezioni sovrapposte nello stesso giorno
    for i, g in enumerate(giorni):
        del_giorno = sorted([l for l in lezioni if l["data"] == g.isoformat()], key=lambda l: l["ora_inizio"])
        corsie_fine = []
        assegnate = []
        for l in del_giorno:
            s = _minuti(l["ora_inizio"])
            for k, fine in enumerate(corsie_fine):
                if fine <= s:
                    corsie_fine[k] = _minuti(l["ora_fine"])
                    break
            else:
                k = len(corsie_fine)
                corsie_fine.append(_minuti(l["ora_fine"]))
            assegnate.append((l, k))
        n_corsie = max(1, len(corsie_fine))
        w = 1 / n_corsie

        for l, k in assegnate:
            nome, _, colore = stile_corso(l["corso"])
            y0 = _minuti(l["ora_inizio"]) / 60
            y1 = _minuti(l["ora_fine"]) / 60
            x0 = i + k * w + 0.035
            passata = g < today
            variata = (l["data"], normalize_text(l["corso"])) in variate
            ax.add_patch(FancyBboxPatch(
                (x0, y0 + 0.04), w - 0.07, (y1 - y0) - 0.08,
                boxstyle="round,pad=0,rounding_size=0.06", mutation_aspect=0.6,
                fc=colore, ec="#E5484D" if variata else "none", lw=2.6 if variata else 0,
                alpha=0.45 if passata else 1, zorder=2))
            larg = max(10, int(22 * w))
            testo_nome = "\n".join(textwrap.wrap(nome, larg)[:2])
            aula = smart_title(l["aula"]).split(" (")[0]
            testo_aula = "\n".join(textwrap.wrap(aula, larg + 2)[:2])
            cx = x0 + 0.035
            ax.text(cx, y0 + 0.14, testo_nome, fontsize=8.6, fontweight="bold", color="white",
                    va="top", ha="left", zorder=3, linespacing=1.15)
            n_righe_nome = testo_nome.count("\n") + 1
            y_info = y0 + 0.14 + 0.19 * n_righe_nome + 0.05
            if y_info < y1 - 0.2:
                ax.text(cx, y_info, f"{l['ora_inizio']}–{l['ora_fine']}", fontsize=7.6, color="white",
                        va="top", ha="left", zorder=3, alpha=0.95)
            if y_info + 0.22 < y1 - 0.2:
                ax.text(cx, y_info + 0.22, testo_aula, fontsize=7.2, color="white", va="top", ha="left",
                        zorder=3, alpha=0.9, linespacing=1.1)
            if variata:
                ax.text(x0 + w - 0.1, y0 + 0.12, "VARIATA", fontsize=6.5, fontweight="bold", color="#E5484D",
                        ha="right", va="top", zorder=4,
                        bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none"))

    fig.savefig(file_path, facecolor=BG)
    plt.close(fig)
    return True


def _telegram_request(method: str, fields: dict, file_field: str = None, file_path: str = None) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    url = f"https://api.telegram.org/bot{token}/{method}"
    if file_field:
        boundary = "----OrarioFisicaBoundary7MA4YWxkTrZu0gW"
        body = b""
        for k, v in fields.items():
            body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode("utf-8")
        with open(file_path, "rb") as f:
            contenuto = f.read()
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; "
                 f"filename=\"{os.path.basename(file_path)}\"\r\nContent-Type: image/png\r\n\r\n").encode("utf-8")
        body += contenuto + f"\r\n--{boundary}--\r\n".encode("utf-8")
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    else:
        body = urllib.parse.urlencode(fields).encode("utf-8")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}

    for tentativo in range(1, 4):
        req = urllib.request.Request(url, data=body, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status == 200
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", "ignore")[:300]
            print(f"[ERROR] Telegram {method} (tentativo {tentativo}/3): {e.code} {err_body}")
        except Exception as e:
            print(f"[ERROR] Telegram {method} (tentativo {tentativo}/3): {e}")
        if tentativo < 3:
            time.sleep(2 * tentativo)
    return False


def carica_ultimo_invio() -> dict:
    try:
        with open(ULTIMO_INVIO_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def main():
    cfg = load_config()
    os.makedirs(DATA_DIR, exist_ok=True)

    now_utc = datetime.now(timezone.utc)
    now_rome = now_utc.astimezone(ROME_TZ)
    today_str = now_rome.strftime("%Y-%m-%d")
    canale = cfg.get("canale", "ALL")
    github_event = os.getenv("GITHUB_EVENT_NAME", "local")
    forza = os.getenv("FORCE_SEND", "").lower() in ("1", "true", "yes")

    print("=" * 65)
    print(f"[INFO] Avvio tracciamento orari Fisica (UniBo)")
    print(f"[INFO] Orario trigger UTC   : {now_utc.strftime('%Y-%m-%d %H:%M:%S')} UTC")
    print(f"[INFO] Orario locale a Roma : {today_str} {now_rome.strftime('%H:%M:%S')} ({now_rome.tzname()})")
    print(f"[INFO] Evento trigger       : {github_event} (forza_invio={forza})")
    print(f"[INFO] Canale impostato     : {canale}")
    print("=" * 65)

    oggi = now_rome.date()
    is_monday = (oggi.weekday() == 0)

    # Guardia esecuzione: evita doppioni nello stesso giorno se non forzato
    ultimo = carica_ultimo_invio()
    if not forza:
        if github_event == "schedule" and now_rome.hour < 6:
            print(f"[INFO] Sono le {now_rome.strftime('%H:%M')}: attendo il cron mattutino (>= 06:00).")
            return
        if ultimo.get("ultima_esecuzione") == today_str:
            if is_monday or github_event == "schedule":
                print("[INFO] Esecuzione di oggi già completata: salto per evitare doppioni.")
                return

    # 1. Controllo e aggiornamento avvisi Virtuale
    try:
        import virtuale_tracker
        virtuale_tracker.main()
    except Exception as e:
        print(f"[WARN] Controllo Virtuale non riuscito: {e}")

    # 2. Recupero impegni Google Calendar e Google Tasks (graceful degradation)
    calendar_events = []
    active_tasks = []
    try:
        import google_personal_tracker
        calendar_events = google_personal_tracker.ottieni_impegni_oggi(now_rome)
        active_tasks = google_personal_tracker.ottieni_task_attivi(now_rome, max_items=10)
    except Exception as e:
        print(f"[WARN] Controllo Google Calendar/Tasks non riuscito (graceful degradation): {e}")

    # 3. Caricamento storico precedente delle lezioni
    previous_schedule = []
    is_first_run = True
    if os.path.exists(PREVIOUS_SCHEDULE_FILE):
        try:
            with open(PREVIOUS_SCHEDULE_FILE, "r", encoding="utf-8") as f:
                state_data = json.load(f)
                # Verifica compatibilità canale per evitare falsi positivi al cambio canale
                if isinstance(state_data, dict) and state_data.get("canale") == canale:
                    previous_schedule = state_data.get("lessons", [])
                    is_first_run = False
                elif isinstance(state_data, list):
                    previous_schedule = state_data
                    is_first_run = False
        except Exception as e:
            print(f"[WARN] Impossibile leggere {PREVIOUS_SCHEDULE_FILE}: {e}")
            is_first_run = True

    # Finestra di interrogazione: ultimi 7 giorni fino a +120 giorni (copre l'intero semestre)
    start_date = (now_rome.date() - timedelta(days=7)).strftime("%Y-%m-%d")
    end_date = (now_rome.date() + timedelta(days=120)).strftime("%Y-%m-%d")

    print(f"[INFO] Download orari dall'API principale ({start_date} -> {end_date})...")
    raw_events = fetch_schedule(
        api_url=cfg["api_url"],
        anno=cfg["anno_di_corso"],
        curricula=cfg["curricula"],
        start_date=start_date,
        end_date=end_date
    )
    print(f"[INFO] Ricevuti {len(raw_events)} eventi totali dal corso principale.")

    for extra in cfg.get("extra_sources", []):
        extra_url = extra.get("api_url")
        if extra_url:
            extra_nome = extra.get("nome", extra_url)
            print(f"[INFO] Download orari da sorgente extra: {extra_nome}...")
            extra_events = fetch_schedule(
                api_url=extra_url,
                anno=extra.get("anno_di_corso", 1),
                curricula=extra.get("curricula", "000-000"),
                start_date=start_date,
                end_date=end_date
            )
            print(f"[INFO] Ricevuti {len(extra_events)} eventi da {extra_nome}.")
            raw_events.extend(extra_events)

    print(f"[INFO] Totale complessivo eventi acquisiti: {len(raw_events)}.")
    used_cached_schedule = False
    if not raw_events:
        if previous_schedule:
            # Fallback su cache locale: se il sito UniBo è in manutenzione alle 06:30,
            # usa l'orario in cache per non far mancare il report mattutino su Telegram.
            print("[WARN] API UniBo momentaneamente offline (0 eventi): uso la cache locale (previous_schedule.json) come paracadute.")
            current_schedule = previous_schedule
            used_cached_schedule = True
        else:
            print("[ERRORE] Nessun evento scaricato dall'API UniBo e nessuna cache disponibile.")
            sys.exit(1)
    else:
        current_schedule = parse_events(raw_events, cfg["target_courses"], canale)
        print(f"[INFO] {len(current_schedule)} lezioni corrispondono ai corsi seguiti.")

    # Rilevamento variazioni
    changes = detect_schedule_changes(previous_schedule, current_schedule, today_str, target_courses=cfg.get("target_courses"))
    if changes:
        print(f"[AVVISO] Trovate {len(changes)} variazioni di orario o aula!")
        for ch in changes:
            print("  *", ch["dettagli"])
    else:
        print("[INFO] Nessuna variazione rilevata rispetto al calendario precedente.")

    # Generazione tabelle e file
    today_lessons = [l for l in current_schedule if l["data"] == today_str]
    week_end_str = (now_rome.date() + timedelta(days=7)).strftime("%Y-%m-%d")
    week_lessons = [l for l in current_schedule if today_str <= l["data"] <= week_end_str]

    if not used_cached_schedule:
        export_csv(current_schedule, OUTPUT_CSV)
        export_markdown_table(today_lessons, f"Lezioni di Oggi - {GIORNI_SETTIMANA[now_rome.weekday()]} {today_str}", OUTPUT_MD_OGGI)
        export_markdown_table(week_lessons, f"Orario della Settimana ({today_str} - {week_end_str})", OUTPUT_MD_SETTIMANA)
        export_markdown_table(current_schedule, "Calendario Completo Lezioni", OUTPUT_MD_COMPLETO)
        export_html_table(current_schedule, f"Orario Lezioni Fisica 3° Anno - Aggiornato al {today_str}", OUTPUT_HTML)
        export_ics(current_schedule, OUTPUT_ICS)
        print("[INFO] File CSV / ICS / HTML / Markdown generati.")

    # Riepilogo nella pagina del workflow (nessuna Issue, nessuna email)
    _, summary_md = build_issue_markdown(today_lessons, week_lessons, changes, is_first_run, now_rome)
    github_step_summary = os.getenv("GITHUB_STEP_SUMMARY")
    if github_step_summary:
        try:
            with open(github_step_summary, "a", encoding="utf-8") as f:
                f.write(f"\n{summary_md}\n")
        except Exception as e:
            print(f"[WARN] Impossibile scrivere su GITHUB_STEP_SUMMARY: {e}")

    # ---- Logica Notifiche: Lunedì, Mar-Ven e Weekend ----
    monday_date = oggi - timedelta(days=oggi.weekday())
    week_start_str = monday_date.isoformat()

    # Riferimento del lunedì
    monday_lessons = load_monday_schedule(week_start_str)
    if (is_monday or not monday_lessons) and not used_cached_schedule:
        save_monday_schedule(week_start_str, current_schedule, now_rome.isoformat())
        monday_lessons = current_schedule
    elif not monday_lessons:
        monday_lessons = current_schedule

    # Rilevamento variazioni rispetto all'orario inviato il lunedì (per tutte le lezioni future da oggi in poi)
    changes_from_monday = detect_schedule_changes(
        monday_lessons, current_schedule, today_str, target_courses=cfg.get("target_courses")
    )

    notified_ids = load_notified_changes(week_start_str)
    new_changes = [c for c in changes_from_monday if make_change_id(c) not in notified_ids]
    today_modified = [c for c in changes_from_monday if c["data"] == today_str]

    is_variation_alert = bool(new_changes or today_modified)
    is_feriale = oggi.weekday() <= 4
    has_urgent_tasks = any(t.get("stato_scadenza") in ("scaduto", "oggi") for t in active_tasks)

    # Decisione di invio:
    # 1. Lunedì: panoramica della settimana + immagine PNG del calendario
    # 2. Mar-Ven: report mattutino quotidiano alle 06:30 (testo senza PNG, salvo nuove variazioni)
    # 3. Sab-Dom: invia solo se ci sono impegni su Google Calendar oggi, task in scadenza oggi o variazioni orario
    if is_monday:
        invia_testo = True
        invia_png = True
        changes_to_show = changes_from_monday
    elif is_feriale:
        invia_testo = True
        invia_png = forza or bool(new_changes)
        changes_to_show = list({make_change_id(c): c for c in new_changes + today_modified}.values())
    else:
        invia_testo = forza or is_variation_alert or bool(calendar_events) or has_urgent_tasks
        invia_png = forza or bool(new_changes)
        changes_to_show = list({make_change_id(c): c for c in new_changes + today_modified}.values())

    # Settimana mostrata nell'immagine: quella corrente, o la prossima se è weekend
    is_weekend = now_rome.weekday() >= 5
    lunedi_img = oggi - timedelta(days=oggi.weekday())
    if is_weekend:
        lunedi_img += timedelta(days=7)

    upcoming = [l for l in current_schedule if l["data"] >= today_str]
    messaggio = build_telegram_message(
        today_lessons,
        upcoming,
        changes_to_show,
        is_first_run,
        now_rome,
        canale,
        is_monday=is_monday,
        is_variation_alert=(not is_monday and is_variation_alert),
        used_cached_schedule=used_cached_schedule,
        calendar_events=calendar_events,
        active_tasks=active_tasks,
    )

    print("\n--- ANTEPRIMA TELEGRAM ---\n")
    print(re.sub(r"<[^>]+>", "", messaggio))
    print("--------------------------\n")

    png_ok = False
    if invia_png:
        png_ok = render_week_png(current_schedule, lunedi_img, oggi, changes_to_show, canale, WEEK_PNG)
        print(f"[INFO] Immagine settimanale {'generata: ' + WEEK_PNG if png_ok else 'non generata (nessuna lezione)'}")

    tg_configurato = bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"))
    inviato = False

    if not invia_testo:
        print("[INFO] Weekend senza impegni/variazioni: silenzio, nessuna notifica inviata.")
    elif not tg_configurato:
        print("[INFO] TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID non configurati: solo anteprima.")
    else:
        chat_id = os.getenv("TELEGRAM_CHAT_ID")
        inviato = _telegram_request("sendMessage", {
            "chat_id": chat_id, "text": messaggio, "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        })
        if inviato and png_ok:
            fine = lunedi_img + timedelta(days=4)
            caption_img = (
                f"🗓 Calendario Settimana {lunedi_img.day:02d}/{lunedi_img.month:02d} – {fine.day:02d}/{fine.month:02d}"
                if is_monday or not is_variation_alert else
                f"🚨 Calendario Aggiornato {lunedi_img.day:02d}/{lunedi_img.month:02d} – {fine.day:02d}/{fine.month:02d}"
            )
            _telegram_request("sendPhoto", {
                "chat_id": chat_id, "disable_notification": "true",
                "caption": caption_img,
            }, "photo", WEEK_PNG)
        if not inviato:
            print("[ERRORE] Invio Telegram fallito.")
            sys.exit(1)
        print("[INFO] Notifica Telegram inviata con successo.")

        # Aggiorna variazioni notificate durante la settimana
        if not is_monday and new_changes:
            for c in new_changes:
                notified_ids.add(make_change_id(c))
            save_notified_changes(week_start_str, notified_ids)

    # Salvataggio dello stato (non sovrascrive lo storico se abbiamo usato la cache d'emergenza)
    if not used_cached_schedule:
        with open(PREVIOUS_SCHEDULE_FILE, "w", encoding="utf-8") as f:
            json.dump({"canale": canale, "last_updated": now_rome.isoformat(), "lessons": current_schedule},
                      f, indent=2, ensure_ascii=False)
        print(f"[INFO] Stato aggiornato salvato in {PREVIOUS_SCHEDULE_FILE}")

    ultimo["ultima_esecuzione"] = today_str
    if inviato:
        ultimo["ultimo_invio"] = now_rome.isoformat(timespec="seconds")
    with open(ULTIMO_INVIO_FILE, "w", encoding="utf-8") as f:
        json.dump(ultimo, f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
