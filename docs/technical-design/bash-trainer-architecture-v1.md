# Bash Trainer — Architettura V1

**Stato:** architettura V1 approvata; implementazione autorizzata.
**Riferimenti:** specifica funzionale `bash-trainer-functional-specification-v1.0.md`, decisioni definitive fornite dal project owner e codice in `prototypes/terminal-poc/`.
**Ambito:** architettura e piano di implementazione V1 approvati; implementazione autorizzata.

## 1. Requisiti approvati

Queste decisioni sono vincolanti per la V1. Le decisioni definitive qui riportate precisano o, se in conflitto, prevalgono sulla specifica funzionale v1.0.

- Stack locale: Python, Streamlit, SQLite, FastAPI, xterm.js, Docker Desktop con backend WSL2; shell Ubuntu 24.04/Bash.
- Streamlit e FastAPI sono processi separati. Ogni tentativo dispone di un container indipendente.
- Esercizi in YAML indipendenti dal codice Python; ID univoco. Una variante didattica sostanziale ha un nuovo ID. `version` identifica la versione dello schema YAML.
- Il catalogo esplora automaticamente `exercises/` e tutte le sottocartelle. YAML invalido viene segnalato e ignorato senza impedire il caricamento degli altri. `metadata.enabled` controlla la selezione.
- Scheduler limitato a sequenziale e casuale. Niente adattività, punteggi o misurazione di competenze.
- Valutazioni `self_assessment`, `user_input` e `automatic`; nessuna ricostruzione dei comandi o memorizzazione di comandi/transcript.
- Un esito `FAILED` lascia aperto il tentativo e il container: l'utente può modificare il workspace e consegnare ancora. `SUCCESS` conclude il tentativo. Abbandono esplicito e chiusura scheda producono `ABANDONED`.
- Nessun ripristino della sessione terminale. Arresto anomalo produce `INTERRUPTED`; errore tecnico durante il funzionamento produce `ERROR`.
- Persistire l'esito prima di distruggere il container. Cleanup fallito non cambia l'esito e resta pendente per retry, anche al successivo avvio.
- Lo storico conserva soltanto aggregati per esercizio: quali esercizi sono stati affrontati, quando e se/quanto spesso sono stati completati. Non conserva il dettaglio delle singole consegne, non distingue ABANDONED e INTERRUPTED per lo scheduler e non e' un sistema di scoring/competenza.
- Setup YAML dichiarativo con sole operazioni allow-list. Immagine Docker unica, centralmente gestita. Esercizi e setup rispettano limiti globali.
- Limiti V1: tentativo 30 minuti; memoria 256 MB; CPU 1 core; 64 processi; workspace al massimo 100 file/10 MB; output terminale al massimo 1 MB per tentativo; workspace temporaneo 64 MB. Rete off, root filesystem read-only, utente non privilegiato, capabilities rimosse e no-new-privileges.
- Testo: confronto esatto e case-sensitive; normalizzazione di LF/CRLF; niente verifica binaria. Symlink ammessi solo se accessi e verifiche restano entro `/workspace`.

## 2. Scelte tecniche architetturali

Le scelte seguenti traducono i requisiti in componenti, flussi e contratti implementabili. I valori vincolanti sono quelli della sezione 1.

1. `AttemptService` è l'unico coordinatore del ciclo tentativo e delle transizioni persistenti; UI, valutatore e Docker manager non orchestrano tra loro.
2. FastAPI è un adapter locale per health e WebSocket PTY. Non implementa regole didattiche. Streamlit comunica con i servizi applicativi tramite un client HTTP locale; le due app condividono package applicativi e DB SQLite.
3. I limiti vivono in `ContainerPolicy` centralizzata e validata. YAML non può cambiarli, allargarli o impostare opzioni Docker.
4. Il valutatore ottiene osservazioni read-only del container via Docker Engine API, operata dal backend host; non aggiunge privilegi alla Bash e non esegue comandi di verifica forniti dall'esercizio.
5. SQLite è fonte persistente per tentativi/esiti; label Docker correlano risorse temporanee a `attempt_id`. I token terminali sono effimeri e non sono loggati o salvati in chiaro.
6. Eseguire il recovery all'avvio prima di accettare nuove sessioni: aggiornare tentativi incompleti e riprovare cleanup pendenti; rimuovere soltanto container con label/ownership Bash Trainer.
7. Mantenere `prototypes/terminal-poc/` invariato e autonomo. Portare nel progetto finale soltanto codice/adattatori necessari, con test e confini nuovi; non importare package dal POC.

## 3. Analisi del POC e riuso previsto

| Componente POC | Evidenza disponibile | Riuso e modifiche V1 |
|---|---|---|
| Streamlit (`streamlit_app.py`) | Pagina, consegna dimostrativa, stato e pulsanti avvio/termina. | Riuso dei pattern UI. Sostituire stato demo con client dei casi d'uso e schermate selezione, tentativo, feedback e storico; niente accesso diretto a Docker/SQL. |
| xterm.js / custom component V2 | Terminale autentico, input/output, resize, WebSocket; prova browser reale di input, Ctrl+A/E. Ctrl+W e' riservato dal browser e puo' chiudere la scheda. | Riusare il componente, documentare i tasti browser. Evento di chiusura scheda richiede abbandono e distruzione best-effort; nessun reconnect/ripristino della shell in V1. |
| FastAPI (`backend/app.py`) | Health, API sessione, token, Origin check e bridge binario WebSocket/Docker attach. | Riusare come adapter, rifattorizzato per ricevere `attempt_id` e token breve. Collegamento, submit/valutazione e lifecycle restano separati. Gestire l'uscita/chiusura frontend come evento di abbandono idempotente. |
| Session Manager | Docker SDK, PTY Bash, immagine Ubuntu, rete off, root readonly, utente 1000, tmpfs, no caps, no-new-privileges, limiti e label. | Riusare la parte attach/PTY; separare creazione, setup, shell, osservazione read-only, stop/remove e recovery. Applicare policy V1 centralizzata (256 MB/64 processi/64 MB workspace, ecc.). |
| Docker/named pipe/PTY | Micro-spike e acceptance verificano bidirezionalità, input, Ctrl+C e reattach stessa shell. | Conferma tecnica del trasporto. Il reattach dimostrato non diventa funzionalità V1, in cui il ripristino non è previsto. |
| Lifecycle sessione | POC ha singola sessione in memoria; chiudere la scheda puo' lasciare container vivo e un nuovo start dare 409. | Sostituire con stati attempt operativi e chiusura scheda -> `ABANDONED`, con distruzione best-effort e retry cleanup durevole. Deadline 30 minuti; `INTERRUPTED` e' riservato ad arresti anomali effettivi del processo/sistema. |
| Sicurezza | Verifiche di policy runtime, token casuale, Origin e nessun host bind. | Rivedere policy ai limiti approvati; aggiungere quote verificabili workspace/output, timeout e isolamento dei check. Proteggere API Docker, disponibile al processo backend host. |
| Dipendenze/test | Requirements POC e lock npm separati; test PTY, API, isolamento, reconnect, AppTest. | Non copiare pin senza revisione. Aggiungere unit, repository SQLite, YAML, lifecycle/recovery e test browser. Nessun transcript nei test di produzione/log. |

Il POC non contiene catalogo YAML, setup dichiarativo, scheduler, valutazione didattica, feedback o persistenza SQLite. Tali funzioni vanno implementate, non considerate già provate.

## 4. Componenti e diagramma

```mermaid
flowchart LR
  Browser[Browser: Streamlit UI + xterm.js] -->|HTTP UI| ST[Processo Streamlit]
  Browser <-->|WebSocket PTY| FA[Processo FastAPI]
  ST -->|HTTP locale: query e comandi applicativi| FA
  FA --> AS[Application Services / AttemptService]
  AS --> EM[Exercise Manager]
  AS --> ES[Exercise Scheduler]
  AS --> EV[Exercise Evaluator]
  AS --> FB[Feedback Engine]
  AS --> DBM[Database Manager]
  AS --> DSM[Docker Session Manager]
  EM --> Y[(YAML exercises/)]
  DBM --> SQL[(SQLite)]
  DSM <-->|Docker SDK / named pipe| ENG[Docker Engine: Ubuntu 24.04 + Bash]
  EV -->|osservazione filesystem read-only| DSM
```

Streamlit e FastAPI sono distinti processi locali. Entrambi compongono gli stessi servizi Python tramite una composition root, ma hanno responsabilità d'ingresso differenti. FastAPI deve validare tentativo/token per il terminale; le azioni didattiche sono API/casi d'uso applicativi, non operazioni Docker esposte direttamente alla UI.

### Responsabilità

- **Exercise Manager:** discovery ricorsiva, parsing safe, validazione schema e regole, diagnostica per file, deduplicazione ID e catalogo di definizioni immutabili.
- **Exercise Scheduler:** modalità sequenziale (ordinamento deterministico) o casuale sugli esercizi enabled. Nessun punteggio o algoritmo adattivo.
- **Docker Session Manager:** applica policy centralizzata; crea nuovo container per tentativo; esegue setup allow-list prima della shell; avvia/collega PTY; espone letture workspace bounded; limita output/durata; ferma/rimuove e riconcilia risorse.
- **Exercise Evaluator:** valuta risposta utente o osservazioni filesystem tipizzate, ritorna `SUCCESS`/`FAILED` e identificativi dei check non soddisfatti. Non legge transcript né comandi.
- **Feedback Engine:** sceglie i testi statici YAML coerenti con esito/check; non determina il risultato.
- **Database Manager:** transazioni e repository per attempt, consultazione soluzione, esiti/durate/metriche aggregate e query statistiche; niente transcript.
- **AttemptService:** avvio, consegna reiterabile dopo FAILED, soluzione, abbandono, deadline, classificazione errore/interruzione, commit esito e cleanup/retry.
- **Streamlit:** schermate e view model; seleziona modalità, mostra consegna/terminal/risultato/storico e invia azioni.
- **FastAPI + xterm.js:** trasporto terminale PTY e segnali di disconnessione/chiusura. Non contiene logica di esercizi.

## 5. Contratti e flussi

Interfacce concettuali tipizzate; DTO di dominio, non oggetti Docker/SQLite passati alla UI:

```text
ExerciseCatalog.list_all() -> CatalogResult(exercises, diagnostics)
ExerciseScheduler.select(enabled_exercises, mode, history) -> Exercise
AttemptRepository.create(attempt) / transition(id, expected_state, new_state)
AttemptRepository.record_submission(id, result, submitted_at) -> Attempt
AttemptRepository.mark_cleanup_pending(id, error) / mark_cleanup_done(id)
ContainerPort.create(attempt_id, ContainerPolicy) -> ContainerRef
ContainerPort.apply_setup(ref, SetupPlan) -> None
ContainerPort.open_shell(ref) -> TerminalCredential
ContainerPort.inspect_workspace(ref, checks, quotas) -> WorkspaceObservation
ContainerPort.close_and_remove(ref) -> CleanupResult
Evaluator.evaluate(definition, observation, answer?) -> EvaluationResult
FeedbackEngine.for_result(definition, result) -> Feedback
```

### Avvio

1. UI chiede catalogo/mode; Exercise Scheduler sceglie un exercise enabled.
2. `AttemptService` scrive `STARTING` e `attempt_id` in SQLite prima di creare risorse.
3. Docker manager crea il container etichettato; setup validato e bounded viene applicato prima di rendere disponibile Bash.
4. Dopo container ID e stato `RUNNING` persistiti, FastAPI rilascia credenziale terminale temporanea; Streamlit mostra la consegna.

### Consegna e retry

1. La UI disabilita doppio submit localmente; il servizio applica transizione con controllo di stato/idempotency.
2. `self_assessment`: conferma dell'utente; `user_input`: confronto tipizzato; `automatic`: osservazione filesystem via Docker Manager.
3. Evaluator restituisce esito. Su `FAILED`, registrare la singola consegna fallita e lasciare attempt/container `RUNNING` per correggere e riconsegnare. Feedback statico è mostrato; nessun transcript viene raccolto.
4. Su `SUCCESS`, registrare esito e fine tentativo in SQLite; solo dopo commit iniziare cleanup. Rimuovere il container e segnare cleanup completato. Un cleanup fallito conserva `SUCCESS` e `CLEANUP_PENDING`.
5. Una consegna tecnica impossibile durante il funzionamento viene registrata `ERROR`, poi cleanup; non trasformarla in `FAILED`.

### Abbandono e terminale

- Il pulsante Abbandona registra `ABANDONED` prima del cleanup. Visualizzare soluzione registra il fatto prima di mostrarla e non altera l'esito.
- La scheda browser chiusa invia un segnale best-effort `pagehide`/disconnessione; il backend registra `ABANDONED` e avvia la distruzione del container in modo idempotente. La regola funzionale resta `ABANDONED`; timeout e recovery riprovano la chiusura se la notifica browser non arriva. Non si riattacca una sessione da una pagina nuova.
- `Ctrl+W` resta shortcut del browser e può chiudere la scheda; non garantire intercettazione. xterm.js non registra i tasti. Ctrl+C digitato nel terminale è input PTY; Ctrl+C nella finestra del server arresta quel processo.

### Chiusura e classificazione

Un timeout massimo di 30 minuti chiude l'attivita' come `ABANDONED`. La chiusura scheda e' `ABANDONED` anche se il segnale viene osservato tramite disconnessione WebSocket invece che `pagehide`. `INTERRUPTED` e' riservato ad arresto anomalo effettivo del processo host o del sistema; eccezione tecnica osservata durante il funzionamento e' `ERROR`. Se l'esito didattico e' gia' stato scritto, un errore successivo di cleanup non cambia tale esito.

## 6. Verifica workspace senza elevare la shell

Shell Bash non-root, capabilities eliminate, `no-new-privileges`, root readonly; `/workspace` è l'unica area scrivibile. Il valutatore non diventa root nel container e non esegue un comando di verifica fornito nel YAML.

Scelta tecnica proposta: Docker Session Manager usa API Engine per esaminare esclusivamente i path assoluti normalizzati sotto `/workspace` (stat/metadata e stream file bounded); l'evaluator riceve snapshot tipizzato e opera senza side effect. Setup viene eseguito dal manager prima dell'apertura della shell con primitive allow-list (crea directory/file, contenuto, eventualmente mode consentito). Nessuna shell command nel YAML.

Protezione symlink: risolvere componenti e destinazione link dentro `/workspace`; rifiutare traversal e link che portano fuori. Non seguire link fuori dal workspace durante walk, conteggio file o lettura contenuti. Risorse di setup e osservazione rispettano 100 file/10 MB; rifiutare in sicurezza se superate. File testuali confrontati esattamente dopo sola normalizzazione CRLF/LF, case-sensitive. Niente confronto binario. Il confronto dei permessi usa mode bits Unix esatti, adottato come default conservativo.

Il processo backend host ha accesso Docker con privilegi elevati rispetto alla shell. Limitare FastAPI a loopback, token con scadenza legata al tentativo, Origin allow-list, schema e quote del protocollo; nessun socket Docker dentro container né bind host.

## 7. Stato, persistenza e cleanup

Stati runtime proposti: `STARTING`, `RUNNING`, `EVALUATING`, `CLEANUP_PENDING`, `COMPLETED`, `ABANDONED`, `INTERRUPTED`, `ERROR`. `FAILED` e' l'esito di una consegna e non chiude il tentativo; `SUCCESS` lo conclude. I dettagli delle singole consegne sono transienti e non entrano nello storico. I record operativi minimi rimangono solo quanto serve per tentativi aperti o cleanup pendenti; dopo cleanup si eliminano, aggiornando i soli aggregati per esercizio.

| Condizione al riavvio | Recovery |
|---|---|
| `STARTING` senza container | `INTERRUPTED`, poi chiusura record; controllare label in caso di creazione non confermata. |
| `RUNNING`/`EVALUATING` e crash effettivo di processo/sistema | Salvare `INTERRUPTED`, aggiornare l'aggregato come esercizio affrontato/non completato e rimuovere container etichettato. Non valutare o ripristinare shell. |
| Container per `ABANDONED` o `COMPLETED` ancora presente | Conservare esito e riprovare soltanto la rimozione; cleanup pending. |
| `CLEANUP_PENDING` | Retry idempotente; non cambiare esito per il successo/fallimento del cleanup. |
| Rimozione container fallita durante il run | Conservare l'esito già persistito; retry con backoff limitato durante il run e comunque al prossimo avvio. |

Prima di terminare il processo in modo normale, concludere gli attempt attivi come `ABANDONED` e fare cleanup best-effort. Solo un crash effettivo del processo/sistema produce `INTERRUPTED`. La chiusura browser confermata o inferita dalla disconnessione terminale e' `ABANDONED`. Il recovery seleziona container tramite label proprie `app`, `attempt_id`; non usare `docker prune` o cleanup globale. DB e label permettono retry anche se il primo cleanup fallisce. Se il DB non e' accessibile non dichiarare l'operazione conclusa e non cancellare container prima che l'esito richiesto sia persistito.

### Dati persistenti minimi

Lo storico durevole contiene esclusivamente aggregati utili alla futura selezione: per exercise ID, conteggio delle volte affrontato, prima/ultima data affrontata e numero/data dei completamenti. Non conserva singole submission, relativi esiti o tempi, risposte, transcript, ne' distinzione tra ABANDONED e INTERRUPTED. I dati tecnici minimi (attempt ID, container ID, stato di lifecycle, timestamp di scadenza, outcome gia' consolidato e stato cleanup) sono ammessi solo finche' servono a gestire tentativi attivi o cleanup pendenti; vanno eliminati quando il lifecycle e' concluso e non costituiscono uno storico analitico dei tentativi. Nessuno score, ranking o analisi delle prestazioni.

## 8. Dipendenze, package e configurazione

Direzione: `presentation/adapters -> application -> domain`; infrastructure implementa porte definite dall'applicazione. Dominio non importa Streamlit, FastAPI, Docker SDK o SQLite driver. Exercise Manager non importa evaluator; Scheduler dipende dal repository via interfaccia; Docker manager riceve DTO policy/setup e non importa YAML; Feedback riceve risultato/definizione validata. Composition root costruisce le implementazioni nei due processi.

Struttura proposta, indicativa e ancora da approvare:

```text
src/bash_trainer/
  domain/             exercises.py, attempts.py, evaluation.py
  application/        ports.py; services/attempts.py, catalog.py,
                      scheduler.py, statistics.py, recovery.py
  infrastructure/    exercises/yaml_catalog.py
                      database/sqlite.py
                      docker/session_manager.py, workspace.py
  presentation/       streamlit/; terminal_api/ (FastAPI)
  config.py           ContainerPolicy, percorsi, porte, timeouts
  bootstrap.py        composition root condivisa
exercises/            YAML ricorsivi, dati non eseguibili
data/                 SQLite runtime, escluso da Git
tests/                unit/, integration/, acceptance/
```

Configurazione: un `Settings` validato e unico contiene immagine/tag, porte locali, path DB, timeout e policy container. I limiti approvati sono default centralizzati; non sovrascrivibili da esercizi. Runtime Python e dev/test separati, versioni bloccate; npm package-lock per componente web. YAML validato con safe parser e schema versionato. SQLite standard library è proposta finché non emerge necessità di ORM. I package esatti e libreria schema YAML si fissano nel piano d'implementazione, senza aggiungere dipendenze premature.

## 9. Strategia di test

- **Unità dominio:** transizioni (FAILED ripetibile, SUCCESS terminale), scheduler sequenziale/random, modalità evaluation, normalizzazione newline/case, check e feedback.
- **YAML/catalogo:** discovery annidato, file invalido isolato con diagnostica, enabled, ID univoci, schema version e input/path malformati.
- **Setup e filesystem:** allow-list, idempotenza, 100 file/10 MB, symlink interni, traversal/link esterni, testo LF/CRLF e limiti 64 MB.
- **SQLite:** transazioni esito-before-cleanup, dati minimizzati, query aggregates, reopen e schema migration.
- **Lifecycle con fake ports:** FAILED mantiene shell; SUCCESS/ABANDONED persistono prima del destroy; cleanup fallito non cambia esito; 30 minuti; crash nei punti di confine; retry idempotente.
- **Docker integration:** policy effettiva non-root/rete off/root readonly/caps/processi/memoria/CPU; setup prima della shell; osservazione read-only; output <=1 MB; stop e container residui per label.
- **FastAPI/PTY:** Origin/token, token scaduto, attach unico, input/resize/Ctrl+C, pagehide best-effort, nessun endpoint per comandi/evaluation dal container, nessun logging del transcript.
- **UI/browser acceptance:** consegna fallita poi corretta, solution, abandon, chiusura tab -> ABANDONED, shortcut browser Ctrl+W, no session recovery, errore UI dopo riavvio backend.
- **Recovery Windows:** arresto controllato/anomalo, restart, tentativi `INTERRUPTED`, cleanup pending retried, container non appartenenti intatti.

Test unitari non richiedono Docker; integrazione Docker e browser sono espliciti e locali. Ogni test Docker usa label identificabili e rimuove soltanto proprie risorse.

## 10. Dettagli tecnici adottati

I seguenti dettagli applicano soluzioni conservative entro i requisiti approvati. Non richiedono approvazioni preventive separate. Se durante l'implementazione emerge una scelta che cambia sostanzialmente i requisiti o il perimetro, sospendere quel punto e chiedere chiarimento.

1. **Schema YAML:** schema version 1 stretto; safe parser; campi sconosciuti rifiutati; diagnostica per file; file invalidi ignorati senza bloccare gli altri.
2. **Storico:** soli aggregati per exercise ID: conteggio affrontati, prima/ultima data, numero/data di completamenti. Nessun dettaglio di consegne, risposte, esiti ABANDONED/INTERRUPTED distinti o metriche di performance.
3. **Sequenziale/random:** ordinamento stabile per ID; random uniforme. E' ammessa la ripetizione una volta esaurita la lista; nessun adattamento alla performance.
4. **Durata 30 minuti:** parte quando la shell e' pronta; deadline monotona supervisionata dal backend. La scadenza chiude come ABANDONED e avvia cleanup.
5. **Output 1 MB:** conteggio byte grezzi dall'attach, non persistiti. Al superamento chiudere la shell e classificare l'evento come ERROR tecnico, quindi cleanup.
6. **Quota workspace 100 file/10 MB:** conteggiare entry file/directory/symlink senza seguire link; sommare le dimensioni dei file regolari unici entro workspace. Rifiutare setup oltre quota; monitorare/verificare prima della valutazione e impedire crescita oltre i limiti.
7. **Permessi:** confrontare mode bits Unix esatti. Setup puo' impostare bit ordinari; rifiutare setuid/setgid/sticky.
8. **Symlink:** consentire link interni a /workspace; non seguire link esterni durante walk/lettura; rifiutare traversal e destinazioni che escano dal workspace.
9. **Chiusura scheda e classificazione:** pagehide e disconnessione WebSocket sono segnali best-effort di ABANDONED e avviano distruzione; non c'e' resume. INTERRUPTED e' riservato ai crash effettivi di processo/sistema; errori tecnici osservati durante il run sono ERROR.
10. **Immagine Docker:** una sola immagine/tag o digest centralizzato. Nessun pull implicito all'avvio del tentativo; immagine assente produce errore tecnico esplicito.
11. **SQLite:** database in data/bash-trainer.sqlite3, schema migration additive versionate e backup manuale documentato.
12. **Processi server:** due entrypoint locali dalla stessa virtualenv; FastAPI parte prima di Streamlit; nessun servizio Windows permanente. Entrambi mostrano chiaramente un backend non disponibile.

Questi dettagli sono adottati e non richiedono approvazione preventiva individuale. Se emerge una scelta che cambia sostanzialmente i requisiti o il perimetro, sospendere quel punto e chiedere chiarimento.
## 11. Piano incrementale di implementazione

Ogni fase ha deliverable circoscritti. Avanzare alla successiva dopo i criteri di accettazione; le dipendenze indicate sono obbligatorie.

| Fase | Obiettivo e moduli/file previsti | Test necessari | Criteri di accettazione | Dipende da |
|---|---|---|---|---|
| 0. Fondazioni | `src/bash_trainer/config.py`, `domain/` (Exercise, Attempt, EvaluationResult, enums/transizioni), struttura package, configurazione test/deps. | Test unitari transizioni e policy; validazione Settings. | Import puliti; FAILED non terminale; SUCCESS/ABANDONED/INTERRUPTED/ERROR terminali; limiti esatti centralizzati. | Decisioni tecniche della sezione 10 adottate; eventuali chiarimenti solo se muta il perimetro. |
| 1. Catalogo esercizi | `application/ports.py`, `application/services/catalog.py`, `infrastructure/exercises/yaml_catalog.py`, schema YAML, primi esercizi dati. | Discovery ricorsivo; valido/invalido/duplicato; enabled; path non validi. | Un YAML errato dà diagnostica e non blocca gli altri; ID univoco e versione schema controllata. | Fase 0. |
| 2. SQLite e storico | `domain/attempts.py`; `infrastructure/database/sqlite.py`, migrazione iniziale, repository e query aggregate. | CRUD, transazioni, foreign keys, reopen/migrazione, niente transcript/valori risposta. | Storico persistente minimo e query statistiche; tentativo può essere marcato prima di risorse Docker. | Fase 0. |
| 3. Scheduler | `application/services/scheduler.py`, porte/history DTO. | Sequenziale stabile, random uniforme con seed in test, disabled esclusi. | Selettore solo due modalità, nessuna nozione score/adattiva. | Fasi 1-2. |
| 4. Setup + Docker manager | `infrastructure/docker/session_manager.py`, `workspace.py`, ContainerPolicy; primitive setup allow-list e label. | Unit setup; integrazione Docker policy/quota/PTY/cleanup; symlink boundaries. | Nuovo container per attempt, Ubuntu 24.04, limiti approvati e nessun accesso host/rete; setup prima della shell. | Fase 0; schema setup deciso in Fase 1. |
| 5. Evaluator + feedback | `domain/evaluation.py`, `infrastructure/evaluation/checks.py`, `application/services/feedback.py`. | Tipi input, tre modalità, checks filesystem, newline, case, symlink, failure reasons. | Nessun comando arbitrario; FAILED correggibile; SUCCESS solo quando tutti check passano/conferma prevista. | Fasi 1 e 4. |
| 6. AttemptService + recovery | `application/services/attempts.py`, `recovery.py`; stati/cleanup repository. | Fake Docker/DB fault injection ad ogni confine, timeout 30m, retry cleanup, crash/reopen. | Esito commit prima destroy; FAILED mantiene container; cleanup pending preserva esito; recovery assegna correttamente ABANDONED/INTERRUPTED/ERROR senza resume. | Fasi 2-5. |
| 7. FastAPI terminal adapter | `presentation/terminal_api/`, token/Origin e bridge xterm ricavati selettivamente dal POC; entrypoint backend. | Test API/WS, PTY input-output/Ctrl+C, no transcript, token/Origin, pagehide. | Un token autorizza solo terminale del tentativo attivo; chiusura segnalata porta ad abandon best-effort; nessun riaggancio di sessione su nuova pagina. | Fasi 4 e 6. |
| 8. Streamlit UI MVP | `presentation/streamlit/` schermata scelta modalità/esercizio, tentativo/terminal, submit, solution, abandon, feedback. | AppTest e browser acceptance per tutti i percorsi essenziali. | Si può selezionare, esercitare, fallire/correggere/success, abbandonare e vedere feedback; i server restano separati. | Fasi 1, 3, 5-7. |
| 9. Storico, recovery acceptance e hardening | viste statistiche semplici, bootstrap dei due processi, istruzioni locali, test end-to-end Windows. | Restart/crash/cleanup pending; limiti risorse; regressione POC behavior e security checks. | Requisiti funzionali V1 verificati; nessun container residuo proprio non segnalato; nessun transcript; POC intatto. | Fasi 0-8. |

**MVP consigliato:** completare prima Fasi 0-6 e un singolo percorso UI essenziale della Fase 8 (`self_assessment` e un esercizio automatico), poi ampliare al resto delle modalità e storico/statistiche. Questo riduce il rischio sul lifecycle prima di investire nell'interfaccia, senza cambiare perimetro funzionale.

## 12. Sequenza e approvazioni

Il presente documento recepisce le decisioni definitive del project owner e sostituisce le precedenti proposte/opzioni non piu' valide. L'architettura V1 e' approvata e l'implementazione e' autorizzata. I dettagli tecnici conservativi della sezione 10 sono adottati; chiedere chiarimento soltanto se emerge una scelta che modifica sostanzialmente i requisiti o contraddice una decisione del project owner.
