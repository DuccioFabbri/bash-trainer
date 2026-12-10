# Bash Trainer - Terminal POC

## Scopo

Questo prototipo tecnico indipendente dimostra un terminale Bash interattivo nella pagina locale Streamlit. Non implementa la specifica funzionale dell'applicazione Bash Trainer.

## Architettura

- Streamlit mostra la consegna, lo stato della sessione e i pulsanti Avvia/Termina.
- Un custom component Streamlit V2 ospita xterm.js nel riquadro della stessa pagina.
- Il frontend invia input e dimensioni tramite WebSocket a FastAPI; riceve l'output come frame binari.
- FastAPI usa Docker SDK per Python e la named pipe locale Docker Desktop.
- Docker Engine crea la PTY Linux nel container Ubuntu. Bash e' il processo principale del container.
- L'attach Docker mantiene il flusso bidirezionale. La disconnessione chiude solo l'attach; il container con Bash resta attivo e puo' essere agganciato di nuovo.

La documentazione Docker Engine specifica TTY e attach come flusso raw bidirezionale; il micro-spike ha verificato la connessione effettiva da Python su Windows tramite Docker SDK e named pipe.

## Isolamento e gestione

Il container usa ubuntu:24.04, utente 1000:1000, rete none, root filesystem read-only, tmpfs per /workspace e /tmp, tutte le capabilities rimosse, no-new-privileges, massimo 128 processi, 512 MiB di memoria e 1 CPU.

Non vengono montate directory host e il socket Docker non e' esposto al container. Il log driver e' none: l'output della PTY e le righe di comando non vengono conservati nei log Docker. La cronologia Bash vive solo nel processo e nel filesystem temporaneo del container.

Il backend accetta WebSocket soltanto dall'Origin http://127.0.0.1:8501. La sessione usa un identificativo casuale e un token casuale, validato prima di collegare la shell. Entrambi i server ascoltano soltanto su 127.0.0.1.

Il backend consente una sola sessione alla volta. Il pulsante Termina arresta e rimuove il container. Alla partenza, il backend elimina esclusivamente eventuali container residui marcati con l'etichetta bash-trainer.poc.kind=terminal. Un container senza quell'etichetta non viene coinvolto.

## Dipendenze

Python 3.13 e' stato usato per il test. Le dipendenze runtime sono separate dal requirements.txt principale:

- docker 7.2.0
- FastAPI 0.166.0
- httpx 0.29.0
- Streamlit 1.68.0
- Uvicorn 0.56.0
- xterm.js 6.0.0
- @xterm/addon-fit 0.11.0
- Vite 8.4.2

Le versioni delle dipendenze Python sono bloccate nei requirements del POC; package-lock.json blocca le dipendenze npm. Le dipendenze Python sono installate nel virtualenv locale .venv. Le dipendenze frontend sono confinate in frontend/node_modules.

## File

- backend/app.py: API locale, autenticazione WebSocket e bridge tra Docker attach e browser.
- backend/session_manager.py: creazione, riconciliazione, stato e rimozione dei container.
- streamlit_app.py: pagina Streamlit e controlli della sessione.
- frontend/src/terminal.js: inizializzazione xterm.js, inoltro input/output e reconnect.
- frontend/src/terminal.css: stile del terminale.
- frontend/package.json: dipendenze npm del componente.
- requirements-poc.txt: dipendenze runtime Python del solo POC.
- requirements-test.txt: dipendenze usate dal test di accettazione.
- spike/pty_smoke.py: micro-spike isolato Docker SDK/PTY.
- tests/pty_acceptance.py: test end-to-end del backend e del container.

## Installazione locale

Da PowerShell, nella radice della repository. I comandi npm vanno eseguiti dalla directory `frontend`, dove si trova `package.json`:

    Set-Location prototypes/terminal-poc
    py -3.13 -m venv .venv
    .venv/Scripts/python.exe -m pip install -r requirements-poc.txt -r requirements-test.txt
    Set-Location frontend
    npm install
    npm run build
    Set-Location ..

Serve Docker Desktop avviato con backend Linux/WSL2 e l'immagine ubuntu:24.04 gia' disponibile. Il backend non esegue pull automatici.

## Avvio

Aprire due terminali PowerShell. In entrambi, entrare in prototypes/terminal-poc e usare il virtualenv del POC.

Terminale 1:

    .venv/Scripts/python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8765 --no-access-log

Terminale 2:

    .venv/Scripts/streamlit.exe run streamlit_app.py --server.address 127.0.0.1 --server.port 8501

Aprire http://127.0.0.1:8501. La shell usa Bash interattiva in Ubuntu 24.04. L'input inviato da xterm.js permette comandi consecutivi, readline, caratteri di controllo, input read e colori ANSI.

### Note sull'uso della tastiera e sulla sessione

La shell e' Bash interattiva, ma il browser puo' riservare alcune combinazioni di tasti. In particolare, `Ctrl+W` chiude la scheda del browser invece di cancellare la parola precedente in Bash. Evitare questa combinazione durante l'uso del terminale. Questa versione del POC non intercetta ne' rimappa `Ctrl+W`.

La chiusura della scheda interrompe il collegamento WebSocket ma non garantisce la chiusura della shell nel container. Aprendo una nuova scheda, Streamlit crea una nuova sessione senza il token della shell precedente; premendo **Avvia sessione** si puo' quindi ricevere `409 Conflict` perche' il backend consente una sola sessione alla volta. Per recuperare, premere `Ctrl+C` nella finestra PowerShell del backend FastAPI e riavviarlo con il comando sopra. Il riavvio arresta e rimuove la sessione del POC, oppure riconcilia eventuali container residui etichettati del POC. Poi ricaricare la pagina e avviare una nuova sessione. La cronologia e i file nel workspace temporaneo della shell precedente non vengono conservati.

Usare **Termina sessione** per arrestare e rimuovere normalmente il container. Interrompere i due server con `Ctrl+C` nelle rispettive finestre PowerShell. Se il backend viene terminato in modo anomalo, alla successiva partenza riconcilia i container residui marcati del POC.

## Test

Con il backend attivo, eseguire:

    .venv/Scripts/python.exe tests/pty_acceptance.py

Il test crea una sola sessione temporanea etichettata e la rimuove nel blocco finale. Verifica stato Docker, configurazione di isolamento, input/output PTY, persistenza di stato nella stessa shell, workspace, ANSI, read, freccia Up/storia, Backspace, Ctrl+C, riaggancio, rifiuto di un token WebSocket errato, stop e assenza di container residui.

Verificato il 10 dicembre 2026 con Python 3.13.11, Node 22.20.0, Docker SDK 7.2.0, Docker Desktop Engine 29.10.1 e immagine ubuntu:24.04.

Esiti: micro-spike superato; 16 controlli end-to-end superati; bundle Vite creato; compilazione sintattica Python superata; Streamlit AppTest senza eccezioni, con titolo e pulsanti attesi. Test manuale in browser eseguito: input da tastiera e `Ctrl+A`/`Ctrl+E` hanno funzionato; `Ctrl+W` ha chiuso la scheda, confermando il limite documentato sopra.

## Limiti conosciuti

- Una sola sessione e un solo utente locale.
- Un'interruzione temporanea del browser lascia viva la shell; l'output prodotto durante l'interruzione non viene riprodotto.
- Se il frontend viene rimontato, il buffer visibile di xterm.js puo' essere azzerato anche se la shell e' ancora attiva.
- Il POC non contiene SQLite, esercizi YAML, valutatore, statistiche o altre funzioni applicative.
- Il backend locale ha accesso all'API Docker del profilo corrente; per questo i suoi endpoint restano su loopback e la shell non riceve accesso all'Engine.
