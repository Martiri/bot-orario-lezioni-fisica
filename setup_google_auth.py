#!/usr/bin/env python3
"""
Script una-tantum per generare il G_REFRESH_TOKEN di Google (Calendar + Tasks in sola lettura)
e caricare automaticamente G_CLIENT_ID, G_CLIENT_SECRET e G_REFRESH_TOKEN nei GitHub Secrets
di Martiri/bot-orario-lezioni-fisica.

Funziona senza dipendenze esterne (usa la libreria standard Python) ed è compatibile sia con:
  1. Autenticazione rapida da browser locale (127.0.0.1)
  2. Autenticazione da Telefono / Browser remoto (copia-incolla dell'URL/codice)
"""

import http.server
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
import webbrowser

SCOPES = [
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/tasks.readonly",
]
AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URI = "https://oauth2.googleapis.com/token"
DEFAULT_REPO = "Martiri/bot-orario-lezioni-fisica"


def _leggi_client_credentials():
    """Legge Client ID e Client Secret da un file JSON scaricato o da input manuale."""
    print("=" * 68)
    print("  Configurazione OAuth 2.0 Google Calendar & Tasks (Sola Lettura)")
    print("=" * 68)
    print("\nHai scaricato il file JSON delle credenziali OAuth da Google Cloud?")
    print("  - Se sì, incolla il percorso del file (es. ~/Scaricati/client_secret_....json)")
    print("  - Altrimenti premi INVIO per incollare manualmente Client ID e Client Secret.")
    percorso = input("\nPercorso file JSON (o INVIO per manuale): ").strip()

    if percorso:
        percorso = os.path.expanduser(percorso.strip("'\""))
        if os.path.isfile(percorso):
            try:
                os.chmod(percorso, 0o600)
            except Exception:
                pass
            with open(percorso, "r", encoding="utf-8") as f:
                data = json.load(f)
            blocco = data.get("installed") or data.get("web") or data
            cid = blocco.get("client_id", "").strip()
            csec = blocco.get("client_secret", "").strip()
            if cid and csec:
                print("[OK] Client ID e Client Secret letti dal file JSON.")
                return cid, csec
        print("[WARN] File non valido o non trovato, passo all'inserimento manuale.")

    cid = input("Inserisci G_CLIENT_ID: ").strip()
    csec = input("Inserisci G_CLIENT_SECRET: ").strip()
    if not cid or not csec:
        print("[ERRORE] Client ID e Client Secret sono obbligatori.")
        sys.exit(1)
    return cid, csec


def _scambia_codice_per_token(client_id: str, client_secret: str, code: str, redirect_uri: str) -> dict:
    payload = urllib.parse.urlencode({
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }).encode("utf-8")

    req = urllib.request.Request(
        TOKEN_URI,
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _salva_su_github_secrets(client_id: str, client_secret: str, refresh_token: str):
    """Carica i 3 secret su GitHub Actions tramite gh secret set."""
    risp = input(f"\nVuoi caricare automaticamente i 3 secret su GitHub ({DEFAULT_REPO}) tramite 'gh secret set'? [S/n]: ").strip().lower()
    if risp in ("n", "no"):
        return False

    segreti = {
        "G_CLIENT_ID": client_id,
        "G_CLIENT_SECRET": client_secret,
        "G_REFRESH_TOKEN": refresh_token,
    }
    for nome, valore in segreti.items():
        try:
            proc = subprocess.run(
                ["gh", "secret", "set", nome, "--repo", DEFAULT_REPO],
                input=valore.encode("utf-8"),
                capture_output=True,
                check=True,
            )
            print(f"  ✓ Secret {nome} salvato su {DEFAULT_REPO}")
        except Exception as e:
            print(f"  ✗ Impossibile salvare {nome} con gh CLI: {e}")
            return False
    return True


def main():
    client_id, client_secret = _leggi_client_credentials()

    # Avvia un piccolo server locale su porta libera per catturare il redirect OAuth
    porta = 8765
    redirect_uri = f"http://localhost:{porta}"
    codice_catturato = {"code": None}

    class _OAuthHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if "code" in qs:
                codice_catturato["code"] = qs["code"][0]
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(
                    b"<html><body style='font-family:sans-serif;text-align:center;padding:40px;'>"
                    b"<h2>&#9989; Autorizzazione completata!</h2>"
                    b"<p>Puoi chiudere questa scheda e tornare al terminale.</p></body></html>"
                )
            else:
                self.send_response(400)
                self.end_headers()

        def log_message(self, format, *args):
            return

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
    }
    auth_url = f"{AUTH_URI}?{urllib.parse.urlencode(params)}"

    print("\n1. Apri questo link nel browser (anche su telefono) e autorizza l'accesso:\n")
    print(f"   {auth_url}\n")
    print("2. Modalità di completamento:")
    print("   - Se usi il browser su questo PC, il codice verrà catturato in automatico.")
    print("   - Se usi il TELEFONO, dopo il login il browser andrà su 'localhost:8765/?code=...':")
    print("     copia l'intero URL dalla barra degli indirizzi del telefono e incollalo qui.")

    scelta = input("\nPremi INVIO per aprire il browser qui, oppure incolla l'URL/codice dal telefono: ").strip()

    code = None
    if scelta:
        if "code=" in scelta:
            parsed = urllib.parse.urlparse(scelta)
            code = urllib.parse.parse_qs(parsed.query).get("code", [None])[0]
        else:
            code = scelta
    else:
        try:
            webbrowser.open(auth_url)
        except Exception:
            pass
        print(f"In attesa dell'autorizzazione su {redirect_uri} (premi Ctrl+C per incollare a mano)...")
        try:
            with http.server.HTTPServer(("127.0.0.1", porta), _OAuthHandler) as httpd:
                httpd.handle_request()
            code = codice_catturato["code"]
        except KeyboardInterrupt:
            incollato = input("\nIncolla l'URL di redirect o il valore di 'code': ").strip()
            if "code=" in incollato:
                parsed = urllib.parse.urlparse(incollato)
                code = urllib.parse.parse_qs(parsed.query).get("code", [None])[0]
            else:
                code = incollato

    if not code:
        print("[ERRORE] Nessun codice di autorizzazione ricevuto.")
        sys.exit(1)

    print("\nScambio del codice con il Refresh Token in corso...")
    token_data = _scambia_codice_per_token(client_id, client_secret, code, redirect_uri)
    refresh_token = token_data.get("refresh_token", "")

    if not refresh_token:
        print(f"[ERRORE] Google non ha restituito un refresh_token: {token_data}")
        sys.exit(1)

    print("\n" + "=" * 68)
    print("  ✅ REFRESH TOKEN GENERATO CON SUCCESSO!")
    print("=" * 68)

    caricato = _salva_su_github_secrets(client_id, client_secret, refresh_token)
    if not caricato:
        print("\nPuoi impostare i 3 secret manualmente su GitHub con questi comandi:")
        print(f"  gh secret set G_CLIENT_ID --repo {DEFAULT_REPO} --body '{client_id}'")
        print(f"  gh secret set G_CLIENT_SECRET --repo {DEFAULT_REPO} --body '{client_secret}'")
        print(f"  gh secret set G_REFRESH_TOKEN --repo {DEFAULT_REPO} --body '{refresh_token}'")
    else:
        print("\n🎉 Tutti i secret sono ora salvati nel Cloud su GitHub Actions!")
        print("Nessun file sensibile è stato salvato nel repository.")


if __name__ == "__main__":
    main()
