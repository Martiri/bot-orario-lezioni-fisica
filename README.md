# 📚 Bot Orario Lezioni, Virtuale, Google Calendar & Tasks — Fisica UniBo (3° Anno)

Sistema di automazione **100% Cloud e gratuito** (basato su **GitHub Actions** + **cron-job.org**) che monitora l'orario delle lezioni del 3° anno di Fisica (Università di Bologna), gli avvisi dei docenti su **Virtuale (Moodle)**, gli impegni personali su **Google Calendar** e le scadenze su **Google Tasks**, inviando notifiche strutturate su **Telegram**.

> **Zero PC necessario:** Tutte le esecuzioni avvengono nel cloud su GitHub Actions. Anche la configurazione iniziale di Google può essere effettuata interamente da **telefono o browser web**.

---

## 📲 Struttura del Report Mattutino (ore 06:30)

Ogni mattina da lunedì a venerdì alle **06:30** (e nel weekend se hai impegni/scadenze o cambi d'orario), il bot invia un messaggio HTML organizzato in **4 sezioni**:

1. 📅 **Orario Lezioni di Oggi**: orari, pause caffè, aule con link diretto a **Google Maps**, docenti e note. Il lunedì mattina allega anche l'immagine PNG della griglia settimanale (negli altri giorni l'immagine viene allegata solo se ci sono cambi d'aula o d'orario rispetto a lunedì).
   - *Paracadute anti-manutenzione UniBo*: se alle 06:30 il sito `corsi.unibo.it` restituisce `503 Backend fetch failed`, il bot utilizza automaticamente la cache locale (`data/previous_schedule.json`) segnalandolo con una nota, così il report arriva comunque puntuale.
2. 🗓️ **Impegni Personali (Google Calendar)**: tutti gli eventi della giornata (`00:00–23:59` `Europe/Rome`) letti dai tuoi calendari attivi (escludendo automaticamente calendari di lezioni UniBo o festività per evitare doppioni).
3. ✅ **Task & Da Fare (Google Tasks)**: task scaduti (🔴), in scadenza oggi (🟠) e task aperti senza data (⬜).
4. 📢 **Avvisi Recenti da Virtuale (ultime 48h)**: riepilogo degli ultimi annunci pubblicati dai docenti con link diretto al post su Virtuale.

---

## 🔒 Visibilità Privata del Repository

Per tutelare la privacy dei tuoi orari e dello storico avvisi, il repository è impostato come **Privato** (GitHub offre 2.000 minuti/mese gratuiti su GitHub Actions per i repository privati):

```bash
gh repo edit Martiri/bot-orario-lezioni-fisica --visibility private --accept-visibility-change-consequences
```

---

## 📢 Configurazione Avvisi Virtuale (Moodle UniBo)

Il modulo [`virtuale_tracker.py`](file:///home/franco/antigravity/git_hub/bot-orario-lezioni-fisica/virtuale_tracker.py) supporta due canali complementari (gira ogni 2 ore nei giorni feriali tra le 07:00 e le 19:00 tramite [`.github/workflows/avvisi_virtuale.yml`](file:///home/franco/antigravity/git_hub/bot-orario-lezioni-fisica/.github/workflows/avvisi_virtuale.yml)):

### Metodo 1: Inoltro Email da Outlook UniBo a Gmail (Attivo)
1. Su Outlook Web (`outlook.office.com` con account `@studio.unibo.it`), crea una regola che inoltri le email provenienti da `virtuale.unibo.it` (o con oggetto contenente i corsi) al tuo indirizzo Gmail.
2. Genera una **Password per le app** di Google (`https://myaccount.google.com/apppasswords`).
3. Configura i secret `EMAIL_ACCOUNT` e `EMAIL_APP_PASSWORD`.

### Metodo 2: Feed RSS Privati di Virtuale (`VIRTUALE_RSS_FEEDS`)
Se un docente abilita il feed RSS sul forum *Avvisi* del corso su Virtuale:
1. Entra nel corso su `virtuale.unibo.it` ➔ clicca sul forum **Avvisi**.
2. Clicca sull'icona dell'ingranaggio in alto a destra ➔ **Feed RSS di questa attività** e copia l'URL contenente il tuo token privato.
3. Salva i link nel secret `VIRTUALE_RSS_FEEDS` in formato JSON:
   ```json
   {
     "Meccanica Quantistica": "https://virtuale.unibo.it/rss/file.php/...",
     "Fisica Nucleare e Subnucleare": "https://virtuale.unibo.it/rss/file.php/..."
   }
   ```

---

## 🗓️ Setup Google Calendar & Google Tasks (100% Gratuito, Solo Lettura)

Il modulo [`google_personal_tracker.py`](file:///home/franco/antigravity/git_hub/bot-orario-lezioni-fisica/google_personal_tracker.py) richiede solo permessi **readonly** (`calendar.readonly` e `tasks.readonly`). Se i secret non sono configurati, il bot continua a funzionare normalmente inviando lezioni e avvisi Virtuale (*graceful degradation*).

### Passo 1: Creazione Credenziali su Google Cloud Console (una sola volta, anche da telefono)
1. Apri [Google Cloud Console](https://console.cloud.google.com/) e crea un nuovo progetto gratuito (es. `Bot-Orario-UniBo`).
2. Vai su **APIs & Services ➔ Library** e abilita queste due API gratuite:
   - **Google Calendar API**
   - **Google Tasks API**
3. Vai su **APIs & Services ➔ OAuth consent screen**:
   - Scegli **External**, inserisci un nome (es. `Bot Orario`) e la tua email.
   - **IMPORTANTE:** Nella schermata *OAuth consent screen*, clicca su **"PUBLISH APP" (Portala in stato "In production")**. *Nota: è gratuito al 100% e non richiede verifica da parte di Google per uso personale, ma evita che il Refresh Token scada dopo 7 giorni!*
4. Vai su **APIs & Services ➔ Credentials ➔ + CREATE CREDENTIALS ➔ OAuth client ID**:
   - Se vuoi fare tutto da **Telefono / Browser Web** (Metodo A sotto): scegli **Web application** e in *Authorized redirect URIs* aggiungi:
     `https://developers.google.com/oauthplayground`
   - Se vuoi usare lo script [`setup_google_auth.py`](file:///home/franco/antigravity/git_hub/bot-orario-lezioni-fisica/setup_google_auth.py) (Metodo B sotto): scegli **Desktop app** (o aggiungi `http://localhost:8765` ai redirect URI).
5. Copia il **Client ID** e il **Client Secret**.

---

### Passo 2: Ottenere il `G_REFRESH_TOKEN` (Scegli Metodo A da Telefono oppure Metodo B da PC)

#### 📱 Metodo A — 100% da Telefono / Browser Web (Senza PC)
1. Apri dal telefono o dal browser [Google OAuth 2.0 Playground](https://developers.google.com/oauthplayground/).
2. Clicca sull'icona dell'**ingranaggio ⚙️** in alto a destra:
   - Metti la spunta su **"Use your own OAuth credentials"**.
   - Incolla il tuo **OAuth Client ID** e **OAuth Client Secret** e chiudi il menu.
3. Nel **Step 1 (Select & authorize APIs)**, nella casella *Input your own scopes*, incolla esattamente:
   ```text
   https://www.googleapis.com/auth/calendar.readonly https://www.googleapis.com/auth/tasks.readonly
   ```
4. Clicca su **Authorize APIs** e accedi con il tuo account Google (se compare l'avviso "App non verificata", clicca su *Avanzate ➔ Vai a Bot Orario*).
5. Nel **Step 2 (Exchange authorization code for tokens)**, clicca su **Exchange authorization code for tokens**.
6. Copia il valore di **`refresh_token`** e salvalo insieme a Client ID e Client Secret nei **GitHub Secrets** (dalla pagina web del repo `Settings ➔ Secrets and variables ➔ Actions`).

#### 💻 Metodo B — Tramite Script Automatico (`setup_google_auth.py`)
Esegui una sola volta:
```bash
python3 setup_google_auth.py
```
Lo script aprirà il browser, genererà il `G_REFRESH_TOKEN` e caricherà automaticamente i 3 secret su GitHub tramite `gh secret set`.

---

## 🔑 Elenco Completo dei GitHub Secrets

Tutti i secret possono essere impostati da riga di comando con `gh secret set` oppure da web (`Settings ➔ Secrets and variables ➔ Actions`):

| Nome Secret | Obbligatorio | Descrizione |
| :--- | :---: | :--- |
| `TELEGRAM_BOT_TOKEN` | ✅ Sì | Token del bot Telegram fornito da `@BotFather` |
| `TELEGRAM_CHAT_ID` | ✅ Sì | Il tuo Chat ID numerico su Telegram |
| `EMAIL_ACCOUNT` | Consigliato | Indirizzo Gmail che riceve gli inoltri di Virtuale |
| `EMAIL_APP_PASSWORD` | Consigliato | Password per le app di Gmail (16 caratteri) |
| `VIRTUALE_RSS_FEEDS` | Opzionale | JSON `{"Materia": "URL_RSS"}` per eventuali feed RSS di Virtuale |
| `G_CLIENT_ID` | Opzionale | OAuth 2.0 Client ID di Google Cloud |
| `G_CLIENT_SECRET` | Opzionale | OAuth 2.0 Client Secret di Google Cloud |
| `G_REFRESH_TOKEN` | Opzionale | OAuth 2.0 Refresh Token per Google Calendar e Google Tasks |

### Comandi rapidi `gh secret set`:
```bash
gh secret set TELEGRAM_BOT_TOKEN --repo Martiri/bot-orario-lezioni-fisica
gh secret set TELEGRAM_CHAT_ID --repo Martiri/bot-orario-lezioni-fisica
gh secret set EMAIL_ACCOUNT --repo Martiri/bot-orario-lezioni-fisica
gh secret set EMAIL_APP_PASSWORD --repo Martiri/bot-orario-lezioni-fisica
gh secret set VIRTUALE_RSS_FEEDS --repo Martiri/bot-orario-lezioni-fisica
gh secret set G_CLIENT_ID --repo Martiri/bot-orario-lezioni-fisica
gh secret set G_CLIENT_SECRET --repo Martiri/bot-orario-lezioni-fisica
gh secret set G_REFRESH_TOKEN --repo Martiri/bot-orario-lezioni-fisica
```
---

## 🌐 URL del Calendario `.ics` per Telefono (GitHub Pages)

Il file [`orario_lezioni.ics`](file:///home/franco/antigravity/git_hub/bot-orario-lezioni-fisica/orario_lezioni.ics) viene aggiornato automaticamente sul branch `gh-pages` ad ogni esecuzione del workflow [`.github/workflows/orario_lezioni.yml`](file:///home/franco/antigravity/git_hub/bot-orario-lezioni-fisica/.github/workflows/orario_lezioni.yml) ed è servito tramite **GitHub Pages** all'indirizzo diretto:

```text
https://martiri.github.io/bot-orario-lezioni-fisica/orario_lezioni.ics
```

- **Nota sulla privacy**: Il codice sorgente, i log e lo storico del repository `Martiri/bot-orario-lezioni-fisica` restano **Privati**, mentre GitHub Pages espone unicamente il singolo file `orario_lezioni.ics` (con `Content-Type: text/calendar`) in modo che le app calendario (Google Calendar, Apple Calendar, DAVx⁵ / ICSx⁵ su Android) possano sincronizzarlo automaticamente senza errori di autenticazione.
- **Come iscriversi per averlo sul telefono**:
  - **Tramite Google Calendar** (sincronizzato automaticamente con l'app Google Calendar su Android/iOS): apri [Google Calendar da browser](https://calendar.google.com/calendar/u/0/r/settings/addbyurl) ➔ *Aggiungi calendario* ➔ **Da URL** ➔ incolla `https://martiri.github.io/bot-orario-lezioni-fisica/orario_lezioni.ics` ➔ clicca su *Aggiungi calendario*, poi attiva la spunta sul calendario nell'app del telefono.
  - **Tramite Apple Calendar (iOS)** o **ICSx⁵ (Android)**: aggiungi una nuova sottoscrizione calendario (CalDAV / Webcal) incollando direttamente l'URL sopra indicato.
