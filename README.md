# Bash Trainer

Bash Trainer è un'applicazione locale per l'apprendimento quotidiano di Linux Bash.

## Obiettivi

- Organizzare esercizi Bash per argomento.
- Offrire un'interfaccia Python con Streamlit.
- Eseguire i comandi degli esercizi in container Linux isolati con Docker.
- Salvare localmente i risultati in SQLite.

Il backend locale Phase 7 espone una API FastAPI per i tentativi e un terminale WebSocket collegato alla sessione Docker dell'esercizio.

## Avvio backend locale

Installa le dipendenze runtime (`pip install -r requirements.txt`), verifica che Docker sia avviato e che l'immagine configurata sia già disponibile, quindi dalla root del progetto esegui:

```powershell
$env:PYTHONPATH = "$PWD/src"
python -m bash_trainer.presentation.terminal_api
```

Il backend avvia un singolo worker su `http://127.0.0.1:8765`. Il frontend locale autorizzato usa l'Origin `http://127.0.0.1:8501`.

Avvia sempre FastAPI prima di Streamlit. Il backend deve rimanere attivo per tutta la durata dell'esercizio.

`GET /health` controlla che l'API risponda. Il frontend usa gli endpoint locali `/api/exercises`, `/api/attempts`, `/api/terminal-token`, `/api/attempts/submit`, `/api/attempts/abandon` e `/api/attempts/{id}/solution`; token terminali e contenuto del PTY restano in memoria e non vengono salvati come cronologia.

Il browser invia l'abbandono esplicito tramite API; una disconnessione terminale avvia inoltre l'abbandono best-effort sul backend. Per aprire il WebSocket, il frontend passa il token come protocollo `bash-trainer-token.<token>` e include `bash-trainer` tra i protocolli offerti. Il token non viene inserito nell'URL.

## Avvio interfaccia

Installa anche le dipendenze runtime (`pip install -r requirements.txt`). In un secondo terminale, dalla root del progetto:

```powershell
$env:PYTHONPATH = "$PWD/src"
python -m bash_trainer.presentation.streamlit
```

Apri `http://127.0.0.1:8501`. Il catalogo iniziale si trova in `exercises/`. Gli esercizi automatici verificano i file nel container; user input e autovalutazione usano i rispettivi valutatori esistenti. Se un servizio o il container si blocca, chiudi i processi locali e riavvia API e interfaccia: i tentativi incompleti vengono trattati dalla procedura di recovery del backend.

## Build del terminale xterm.js

Il terminale usa le versioni xterm.js già adottate dal progetto. Una volta, dalla cartella del componente:

```powershell
cd src/bash_trainer/presentation/streamlit/terminal_component
npm ci
npm run build
```

Il build crea gli asset locali `terminal.js` e `terminal.css` usati dal componente Streamlit. Non serve un servizio web esterno.

## Tecnologie previste

- Python e Streamlit per l'interfaccia.
- Docker per l'esecuzione degli esercizi Bash.
- SQLite per la persistenza locale dei risultati.
