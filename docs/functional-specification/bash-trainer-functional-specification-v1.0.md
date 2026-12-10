# Bash Trainer
## Specifica funzionale — Versione 1.0

**Stato:** Bozza funzionale concordata  
**Piattaforma:** Windows 11, Python, Streamlit, SQLite, Docker Desktop con backend WSL2  
**Ambiente didattico:** Ubuntu 24.04 / Bash  
**Obiettivo:** Apprendimento progressivo e autonomo della shell Bash.

---

# 1. Obiettivo del progetto

Bash Trainer è un'applicazione locale progettata per imparare e consolidare l'utilizzo della shell Bash attraverso esercizi pratici.

L'applicazione deve permettere all'utente di:

- apprendere comandi e funzionalità di Bash;
- esercitarsi in un ambiente Linux autentico;
- ripetere gli esercizi fino a padroneggiarli;
- ricevere una valutazione del risultato;
- consultare soluzioni e spiegazioni;
- monitorare i propri progressi nel tempo.

Il progetto ha finalità didattiche e personali. Non è richiesta una verifica formale delle competenze né un sistema di sorveglianza delle attività dell'utente.

## 1.1 Principi progettuali

1. **Semplicità:** evitare funzionalità complesse non necessarie all'apprendimento.
2. **Isolamento:** ogni esercizio deve essere eseguito in un ambiente temporaneo e indipendente.
3. **Ripetibilità:** ogni esercizio deve partire sempre dallo stesso stato iniziale.
4. **Indipendenza:** gli esercizi devono essere separati dal codice applicativo.
5. **Verifica proporzionata:** utilizzare verifiche automatiche solo quando semplici e affidabili.
6. **Evoluzione graduale:** predisporre l'architettura per funzionalità future senza implementarle prematuramente.
7. **Local-first:** applicazione e dati devono risiedere localmente, senza dipendenze da servizi cloud.

# 2. Ambiente tecnologico

L'ambiente di sviluppo e di esecuzione previsto è:

| Componente | Tecnologia |
|---|---|
| Sistema operativo host | Windows 11 |
| Linguaggio | Python |
| Interfaccia utente | Streamlit |
| Database | SQLite |
| Ambiente Linux | Docker Desktop / WSL2 |
| Distribuzione Linux | Ubuntu 24.04 |
| Shell | Bash |
| Definizione esercizi | YAML |

Docker Desktop è già installato e funzionante.

È stata verificata la possibilità di eseguire container Ubuntu con:
- utente non privilegiato;
- rete disabilitata;
- filesystem root in sola lettura;
- directory di lavoro temporanea scrivibile;
- capability Linux eliminate;
- limiti di memoria, CPU e processi.

La configurazione definitiva di sicurezza sarà oggetto della specifica tecnica.

# 3. Organizzazione funzionale

L'applicazione è articolata nei seguenti componenti logici.

## 3.1 Exercise Manager

Gestisce la libreria degli esercizi.

Responsabilità:
- individuare e caricare i file YAML;
- verificare la validità delle definizioni;
- mostrare titolo, descrizione e identificativo;
- verificare che l'esercizio sia abilitato;
- avviare un nuovo tentativo.

Ogni esercizio deve avere un identificativo univoco e stabile.

Formato identificativo: `BASH-NNNN`.

## 3.2 Exercise Scheduler

Seleziona l'esercizio da proporre.

Nella V1 deve supportare due modalità:
- sequenziale;
- casuale.

La modalità deve essere selezionabile dall'utente.

Il componente dovrà essere progettato in modo da consentire l'introduzione futura di un algoritmo adattivo basato sullo storico dei tentativi.

## 3.3 Docker Session Manager

Gestisce il ciclo di vita del container.

Responsabilità:
- creare il container;
- applicare la configurazione di sicurezza;
- predisporre l'ambiente iniziale;
- rendere disponibile una shell Bash interattiva;
- acquisire stdout, stderr, exit code e durata, quando disponibili;
- chiudere e distruggere il container al termine del tentativo.

Ogni tentativo deve utilizzare un container nuovo.

## 3.4 Exercise Evaluator

Valuta il risultato dell'esercizio.

Deve supportare tre modalità:

- `self_assessment`
- `user_input`
- `automatic`

Il valutatore non deve ricostruire o sorvegliare la sequenza dei comandi utilizzati.

## 3.5 Feedback Engine

Restituisce:
- messaggio di successo;
- messaggio di insuccesso;
- soluzione suggerita.

Nella V1 il feedback è statico ed è definito nel file YAML.

Il componente deve essere separato dal valutatore, così da consentire in futuro l'introduzione di feedback dinamico o basato su LLM.

## 3.6 Database Manager

Gestisce:
- storico dei tentativi;
- esiti;
- tempi;
- statistiche;
- informazioni necessarie alla selezione degli esercizi.

Il database utilizzato è SQLite.

# 4. Definizione degli esercizi

Gli esercizi devono essere descritti in file YAML indipendenti dal codice Python.

Ogni esercizio deve avere:
- identificativo;
- versione;
- metadati;
- consegna;
- eventuale preparazione dell'ambiente;
- modalità di valutazione;
- feedback.

## 4.1 Struttura YAML di riferimento

```yaml
id: BASH-0001
version: 1

metadata:
  category: readline
  enabled: true
  estimated_duration_seconds: 30
  tags:
    - keyboard
    - navigation

exercise:
  title: Raggiungere l'inizio della riga
  description: >
    Posiziona il cursore all'inizio della riga
    di comando senza cancellare il testo.

setup:
  filesystem: []

evaluation:
  mode: self_assessment

feedback:
  success: >
    Ottimo! Hai raggiunto l'inizio della riga.
  failure: >
    Non sei riuscito a completare l'esercizio.
  suggested_solution: >
    Premi Ctrl+A per raggiungere l'inizio
    della riga.
```

Lo schema definitivo dovrà essere validato dal sistema prima che un esercizio possa essere utilizzato.

## 4.2 Metadati

| Campo | Descrizione |
|---|---|
| `id` | Identificativo univoco |
| `version` | Versione della definizione |
| `category` | Categoria didattica |
| `enabled` | Abilitazione manuale |
| `estimated_duration_seconds` | Tempo indicativo |
| `tags` | Etichette descrittive |

Non viene utilizzata una classificazione fissa della difficoltà.

Il campo `enabled` rappresenta una scelta esplicita dell'utente:
- `true`: esercizio incluso nella selezione;
- `false`: esercizio escluso completamente.

L'algoritmo adattivo non deve modificare automaticamente questo campo.

## 4.3 Preparazione dell'ambiente: setup

La sezione `setup` è facoltativa.

Quando presente, descrive lo stato iniziale da predisporre nel container.

Nella V1 devono essere supportati:
- creazione di directory;
- creazione di file;
- assegnazione del contenuto iniziale dei file.

Esempio:

```yaml
setup:
  filesystem:
    - path: /workspace/documenti
      type: directory

    - path: /workspace/documenti/file1.txt
      type: file
      content: "Documento 1"

    - path: /workspace/documenti/file2.txt
      type: file
      content: "Documento 2"
```

La preparazione deve avvenire prima della disponibilità della shell.

Ogni esercizio deve partire da un ambiente pulito e indipendente.

Il setup non deve poter modificare risorse esterne al container.

# 5. Modalità di valutazione

## 5.1 Autovalutazione — self_assessment

Utilizzata quando il risultato è visibile all'utente, ma non è opportuno o necessario verificarlo automaticamente.

Esempi:
- spostamento del cursore;
- cancellazione di caratteri;
- utilizzo di scorciatoie;
- navigazione nella cronologia.

Configurazione:

```yaml
evaluation:
  mode: self_assessment
```

L'utente può:
- confermare il completamento;
- consultare la soluzione;
- abbandonare l'esercizio.

Il sistema registra la conferma dell'utente, senza effettuare controlli sull'interazione.

## 5.2 Risposta dell'utente — user_input

Utilizzata quando il risultato può essere verificato confrontando una risposta con un valore atteso.

Esempi:
- numero di file individuati;
- nome di una directory;
- risultato di un'operazione;
- risposta a una domanda.

Configurazione:

```yaml
evaluation:
  mode: user_input
  input:
    type: integer
    label: "Quanti file .txt hai trovato?"
    validation:
      expected: 5
```

Tipi iniziali di risposta:
- `integer`;
- `decimal`;
- `string`;
- `boolean`.

Per le stringhe devono essere previsti confronti esatti o normalizzati.

Il sistema confronta la risposta inserita con quella attesa e registra l'esito.

## 5.3 Verifica automatica — automatic

Utilizzata quando il risultato può essere verificato direttamente osservando lo stato finale del container.

Esempi:
- creazione di file e directory;
- cancellazione di file;
- copia e spostamento;
- modifica dei permessi;
- verifica dei contenuti.

Configurazione:

```yaml
evaluation:
  mode: automatic
  checks:
    - type: filesystem
      path: /workspace/backup
      condition: exists
      object_type: directory
```

Controlli inizialmente previsti:

| Condizione | Descrizione |
|---|---|
| `exists` | Il percorso esiste |
| `not_exists` | Il percorso non esiste |
| `contains_all` | Sono presenti tutti gli elementi richiesti |
| `contains_count` | È presente un numero atteso di elementi |
| `permissions` | I permessi corrispondono al valore atteso |
| `content_equals` | Il contenuto corrisponde a quello atteso |

Tutti i controlli previsti devono essere soddisfatti per ottenere un esito positivo.

Il valutatore deve poter indicare quali requisiti non sono stati rispettati.

I controlli devono essere eseguiti tramite operazioni sicure sul filesystem, senza eseguire comandi arbitrari forniti dai file YAML.

# 6. Feedback e consultazione della soluzione

Il feedback è definito nella sezione `feedback` del file YAML.

Campi:
- `success`;
- `failure`;
- `suggested_solution`.

La soluzione deve essere consultabile su richiesta, sia prima sia dopo la consegna.

La consultazione deve essere registrata nello storico del tentativo.

La consultazione della soluzione non deve trasformare un tentativo non completato in un successo.

Dopo aver consultato la soluzione, l'utente può:
- continuare l'esercizio;
- consegnare il risultato;
- abbandonare l'esercizio.

La soluzione non deve modificare automaticamente il contenuto del container.

# 7. Ciclo di vita di un esercizio

Ogni tentativo segue questo flusso:

1. Il trainer seleziona l'esercizio.
2. Mostra identificativo, titolo e consegna.
3. Crea un nuovo container.
4. Applica la configurazione di sicurezza.
5. Esegue il setup.
6. Rende disponibile la shell.
7. L'utente svolge l'esercizio.
8. L'utente può consultare la soluzione.
9. L'utente consegna oppure abbandona.
10. Il valutatore determina l'esito, quando previsto.
11. Il risultato viene registrato nel database.
12. Il container viene distrutto.

La distruzione del container deve avvenire soltanto dopo aver completato la valutazione e registrato il risultato.

## 7.1 Gestione delle interruzioni

In caso di interruzione anomala:
- il tentativo deve essere riconoscibile come ancora aperto;
- al successivo avvio il sistema deve individuare i tentativi rimasti aperti;
- tali tentativi devono essere registrati come `INTERRUPTED`;
- eventuali container residui devono essere eliminati.

Non deve essere conservato lo stato operativo del workspace.

## 7.2 Esiti possibili

| Esito | Significato |
|---|---|
| `SUCCESS` | Esercizio completato |
| `FAILED` | Risultato non corretto |
| `ABANDONED` | Interruzione volontaria |
| `INTERRUPTED` | Interruzione anomala |
| `ERROR` | Problema tecnico |

Un esercizio abbandonato o interrotto non deve essere considerato un fallimento didattico.

# 8. Selezione e ripetizione degli esercizi

## 8.1 Versione iniziale

L'utente può selezionare:
- modalità sequenziale;
- modalità casuale.

La selezione deve considerare esclusivamente gli esercizi abilitati.

La modalità sequenziale deve seguire un ordinamento stabile, basato sull'identificativo o su un ordinamento esplicitamente definito.

La modalità casuale deve estrarre gli esercizi fra quelli disponibili.

## 8.2 Evoluzione futura: selezione adattiva

Il sistema deve essere predisposto per introdurre una selezione basata sulle prestazioni individuali.

L'algoritmo futuro dovrà considerare:
- esiti dei tentativi;
- numero di fallimenti;
- durata effettiva;
- durata stimata;
- tempo trascorso dall'ultima esecuzione;
- numero di completamenti consecutivi.

Principi:
- esercizi falliti o interrotti devono essere riproposti più frequentemente;
- esercizi completati ma con tempi lunghi devono essere consolidati;
- esercizi completati rapidamente e ripetutamente devono essere riproposti a intervalli più lunghi;
- anche gli esercizi padroneggiati devono essere riproposti periodicamente;
- nessun esercizio deve essere escluso automaticamente.

La selezione adattiva non è richiesta nella V1.

# 9. Storico e statistiche

SQLite deve conservare lo storico completo dei tentativi.

Per ogni tentativo devono essere registrati almeno:

- identificativo del tentativo;
- identificativo dell'esercizio;
- versione dell'esercizio;
- data e ora di inizio;
- data e ora di fine;
- durata;
- esito;
- eventuale risposta dell'utente;
- consultazione della soluzione;
- informazioni tecniche disponibili.

Le statistiche devono consentire di ricavare:

- numero totale di tentativi;
- numero di completamenti;
- numero di fallimenti;
- numero di abbandoni;
- numero di interruzioni;
- tempo medio per esercizio;
- data dell'ultimo tentativo;
- andamento dei risultati nel tempo.

I dati storici devono essere conservati anche quando un esercizio viene disabilitato o modificato.

# 10. Sicurezza e isolamento

Ogni esercizio deve essere eseguito in un container temporaneo e indipendente.

Requisiti:
- rete disabilitata;
- utente non privilegiato;
- filesystem root in sola lettura;
- directory `/workspace` scrivibile;
- eliminazione delle Linux capabilities non necessarie;
- protezione contro l'acquisizione di privilegi;
- limiti di memoria;
- limiti CPU;
- limiti al numero di processi.

Il valutatore deve poter leggere lo stato del workspace senza concedere privilegi aggiuntivi alla shell dell'utente.

Nessun esercizio deve poter accedere ai file dell'host o alle risorse aziendali.

La configurazione definitiva dovrà essere verificata con test specifici di sicurezza.

# 11. Interfaccia utente

L'interfaccia deve essere semplice e orientata all'esercizio.

La schermata principale deve consentire:
- scelta della modalità di selezione;
- visualizzazione degli esercizi disponibili;
- avvio di un esercizio;
- accesso alle statistiche.

Durante un esercizio devono essere visibili:
- identificativo;
- titolo;
- consegna;
- terminale Bash;
- pulsante di consegna;
- pulsante per consultare la soluzione;
- pulsante di abbandono.

Dopo la consegna devono essere mostrati:
- esito;
- feedback;
- eventuali controlli non superati;
- soluzione suggerita.

L'interfaccia deve consentire di passare all'esercizio successivo.

# 12. Requisiti non funzionali

- L'applicazione deve funzionare localmente.
- Non deve richiedere connessioni cloud.
- Gli esercizi devono essere modificabili senza modificare il codice Python.
- Gli errori di caricamento YAML devono essere segnalati chiaramente.
- I dati storici devono essere persistenti.
- Il container deve essere eliminato anche in caso di chiusura dell'applicazione, per quanto tecnicamente possibile.
- L'applicazione deve gestire gli errori Docker senza perdere lo storico dei tentativi.
- Il codice deve essere modulare e testabile.

# 13. Funzionalità escluse dalla V1

Non rientrano nella prima versione:

- valutazione tramite LLM;
- suggerimenti dinamici;
- algoritmo adattivo di ripetizione;
- controllo delle sequenze di tasti;
- ricostruzione dei comandi digitati;
- classificazione automatica della difficoltà;
- sincronizzazione cloud;
- gestione multiutente;
- condivisione degli esercizi online;
- sistema di gamification.

Queste funzionalità potranno essere valutate in versioni successive.

# 14. Criteri generali di accettazione

La V1 sarà considerata funzionalmente completata quando:

1. È possibile caricare esercizi da file YAML.
2. È possibile validare e rifiutare definizioni non conformi.
3. È possibile selezionare esercizi in modalità sequenziale e casuale.
4. Gli esercizi disabilitati non vengono proposti.
5. Ogni tentativo crea un nuovo container isolato.
6. Il setup iniziale viene eseguito correttamente.
7. È possibile utilizzare una shell Bash autentica.
8. Sono operative tutte e tre le modalità di valutazione.
9. È possibile consultare la soluzione prima e dopo la consegna.
10. Sono registrati gli esiti e i tempi.
11. Il container viene eliminato dopo la conclusione del tentativo.
12. Le interruzioni anomale vengono riconosciute al successivo avvio.
13. Lo storico e le statistiche rimangono disponibili dopo la chiusura dell'applicazione.

---

# 15. Metodo di sviluppo

Lo sviluppo deve essere incrementale.

Ogni fase deve:
- avere obiettivi circoscritti;
- prevedere test automatici;
- essere verificata prima di iniziare la fase successiva;
- evitare modifiche non concordate all'ambiente host.

L'implementazione deve rispettare questa specifica. Eventuali modifiche architetturali o funzionali devono essere discusse prima di essere introdotte.

**Ruoli di progetto:**
- Project owner: utente.
- Architettura, tutoraggio e revisione: ChatGPT.
- Implementazione e supporto al codice: Codex.

**Fine specifica funzionale V1.0.**