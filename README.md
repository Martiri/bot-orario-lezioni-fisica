# 🎓 Tracciatore Automatico Orario Lezioni - Laurea in Fisica (UniBo)

Sistema autonomo basato su **GitHub Actions** che interroga quotidianamente l'orario ufficiale del Corso di Laurea in Fisica dell'Università di Bologna (codice corso `9244`), rileva **qualsiasi modifica di aula o orario** rispetto al giorno precedente e invia una notifica ogni mattina alle **07:00 (ora italiana)** su **Telegram** con la tabella del giorno e la griglia settimanale a colori.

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

- 🤖 **100% Autonomo**: Eseguito su GitHub Actions ogni mattina alle 07:00 italiane.
- 📱 **Notifiche solo su Telegram**: Nessuna Issue GitHub, zero email di notifica nella tua casella di posta.
- 🚨 **Rilevamento Variazioni**: Spostamenti di aula, anticipi/posticipi di orario e cancellazioni segnalati con massima evidenza (`<s>Vecchia Aula</s> ➜ Nuova Aula`).
- 🗺️ **Link Google Maps diretti**: Cliccando sull'aula nel messaggio Telegram si apre direttamente la posizione dell'edificio su Google Maps.
- 📊 **Griglia Settimanale ad Immagine (PNG)**: Calendario visuale a blocchi colorati per materia, inviato il lunedì mattina e ogni volta che ci sono variazioni.
- 📥 **Tabelle e Calendario sempre aggiornati nel repository**:
  - `orario_lezioni.csv`: foglio di calcolo esportato (Excel / Google Sheets).
  - `orario_lezioni.ics`: calendario standard importabile su Google Calendar, Apple Calendar o Outlook.
  - `orario_lezioni.html`: pagina web visuale responsive.
  - `orario_oggi.md` e `orario_settimana.md`: riassunti in Markdown.

---

## ⚙️ Configurazione Telegram

I secret necessari in **Settings** > **Secrets and variables** > **Actions**:
- `TELEGRAM_BOT_TOKEN`: Token del bot ottenuto da `@BotFather`.
- `TELEGRAM_CHAT_ID`: Il tuo ID numerico Telegram (ottenibile da `@userinfobot`).

---

## 📁 Struttura del Progetto

```text
├── .github/
│   └── workflows/
│       └── orario_lezioni.yml     # Workflow programmato alle 07:00 italiane
├── data/
│   ├── previous_schedule.json     # Storico lezioni per rilevare modifiche
│   └── ultimo_invio.json          # Tracciamento orario dell'ultima notifica
├── config.json                    # Configurazione corso, canale M-Z e corsi seguiti
├── orario_tracker.py              # Script principale Python (con rendering grafico PNG)
├── requirements.txt               # matplotlib
├── orario_lezioni.csv             # Tabella orari esportata
├── orario_lezioni.ics             # File calendario iCal
├── orario_lezioni.html            # Tabella visuale responsive
├── orario_oggi.md                 # Markdown lezioni del giorno
└── orario_settimana.md            # Markdown settimana corrente
```
