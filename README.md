# 🎓 Tracciatore Automatico Orario Lezioni - Laurea in Fisica (UniBo)

Sistema autonomo basato su **GitHub Actions** che interroga quotidianamente l'orario ufficiale del Corso di Laurea in Fisica dell'Università di Bologna (codice corso `9244`). La mattina molto presto (**06:30 ora italiana**) controlla se ci sono variazioni rispetto all'orario inviato il lunedì e, in caso di modifiche (cambio aula, cambio orario o lezioni annullate), ti avvisa immediatamente su **Telegram**.

---

## 📌 Corsi Monitorati (3° Anno - Canale M-Z)

1. **Meccanica Quantistica** (1° semestre)
2. **Fisica Nucleare e Subnucleare** (1° semestre)
3. **Fisica della Materia** (1° semestre)
4. **Laboratorio di Elettronica** (1° semestre)
5. **Attività Formativa e di Orientamento** (tirocinio / preparazione tesi)
6. **Astrofisica** (1° semestre)
7. **Data Science** (cod. 85302, mutuato da Scienza dei Materiali - 1° semestre)
8. **Elementi di Teoria della Relatività Generale** (2° semestre)
9. **Topics in Mathematical Methods and Models in Theoretical Physics** (2° semestre)

---

## ⚡ Caratteristiche Principali

- 🤖 **100% Autonomo**: Eseguito su GitHub Actions ogni mattina alle **06:30 italiane**.
- 📱 **Zero Spam di Notifiche**:
  - **Lunedì mattina**: invio della panoramica della settimana + immagine PNG del calendario settimanale (base di riferimento).
  - **Da martedì a domenica**: esecuzione silenziosa. Se non ci sono variazioni rispetto a lunedì, **nessuna notifica**.
  - **In caso di variazioni**: notifica immediata con vecchi e nuovi orari/aule evidenziati e link Google Maps.
- 🚨 **Rilevamento Intelligente rispetto a Lunedì**: Spostamenti di aula, anticipi/posticipi di orario e cancellazioni segnalati con massima evidenza (`<s>Vecchia Aula</s> ➜ Nuova Aula`).
- 🗺️ **Link Google Maps diretti**: Cliccando sull'aula nel messaggio Telegram si apre direttamente la posizione dell'edificio su Google Maps.
- 📊 **Griglia Settimanale ad Immagine (PNG)**: Calendario visuale a blocchi colorati per materia, inviato il lunedì mattina e aggiornato in caso di variazioni.
- 📢 **Avvisi di Virtuale (Moodle)**:
  - Notifica immediata su Telegram appena un professore pubblica un nuovo post nel forum avvisi del corso.
  - Testo pulito con emoji della materia, autore, data e link diretto per aprire l'avviso su Virtuale.
  - Sezione riepilogativa dedicata in coda al messaggio mattutino delle 06:30 con gli avvisi delle ultime 48 ore.
- 📥 **Tabelle e Calendario sempre aggiornati nel repository**:
  - `orario_lezioni.csv`: foglio di calcolo esportato (Excel / Google Sheets).
  - `orario_lezioni.ics`: calendario standard importabile su Google Calendar, Apple Calendar o Outlook.
  - `orario_lezioni.html`: pagina web visuale responsive.
  - `orario_oggi.md` e `orario_settimana.md`: riassunti in Markdown.

---

## ⚙️ Configurazione Secrets su GitHub

I secret da impostare in **Settings** > **Secrets and variables** > **Actions**:
1. `TELEGRAM_BOT_TOKEN`: Token del bot ottenuto da `@BotFather`.
2. `TELEGRAM_CHAT_ID`: Il tuo ID numerico Telegram (ottenibile da `@userinfobot`).
3. `VIRTUALE_RSS_FEEDS`: Stringa JSON con i link RSS dei corsi, ad esempio:
   ```json
   {
     "Meccanica Quantistica": "https://virtuale.unibo.it/mod/forum/rss.php?...",
     "Fisica Nucleare e Subnucleare": "https://virtuale.unibo.it/mod/forum/rss.php?...",
     "Laboratorio di Elettronica": "https://virtuale.unibo.it/mod/forum/rss.php?..."
   }
   ```

### 🔍 Come ottenere i link RSS da Virtuale (Moodle):
1. Accedi a [virtuale.unibo.it](https://virtuale.unibo.it) con le tue credenziali UniBo.
2. Entra nella pagina del corso (es. *Meccanica Quantistica*).
3. Apri il **Forum Annunci / Avvisi del docente**.
4. Cerca l'icona o la voce **Feed RSS** (nella colonna laterale di amministrazione del forum o nel menu delle opzioni) e fai click destro $\rightarrow$ **Copia indirizzo link**.
5. Inserisci il link nel Secret `VIRTUALE_RSS_FEEDS`.

---

## 📁 Struttura del Progetto

```text
├── .github/
│   └── workflows/
│       ├── orario_lezioni.yml     # Workflow mattutino (06:30) orario e variazioni
│       └── avvisi_virtuale.yml    # Workflow periodico diurno (ogni 2 ore) avvisi Virtuale
├── data/
│   ├── monday_schedule.json       # Orario inviato lunedì (base di confronto settimanale)
│   ├── previous_schedule.json     # Ultimo stato orari scaricato dall'API UniBo
│   ├── avvisi_virtuale_visti.json # Storico avvisi Virtuale già notificati
│   └── ultimo_invio.json          # Tracciamento orario delle notifiche inviate
├── config.json                    # Configurazione corso, canale M-Z e corsi seguiti
├── orario_tracker.py              # Script tracciamento orario e rendering grafico PNG
├── virtuale_tracker.py            # Modulo per download e notifica feed RSS Virtuale
├── requirements.txt               # Dipendenze Python (matplotlib)
├── orario_lezioni.csv             # Tabella orari esportata
├── orario_lezioni.ics             # File calendario iCal
├── orario_lezioni.html            # Tabella visuale responsive
├── orario_oggi.md                 # Markdown lezioni del giorno
└── orario_settimana.md            # Markdown settimana corrente
```
