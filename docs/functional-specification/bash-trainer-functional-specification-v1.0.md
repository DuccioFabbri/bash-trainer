# Incarico Codex — Inizializzazione repository Bash Trainer

## Obiettivo

Inizializzare la struttura del progetto Bash Trainer e il relativo repository Git.

In questa fase NON deve essere sviluppato codice applicativo.

## 1. Cartella del progetto

Crea la seguente struttura:

```text
bash-trainer/
├── docs/
│   ├── functional-specification/
│   ├── technical-design/
│   └── decisions/
├── exercises/
│   ├── readline/
│   ├── filesystem/
│   └── permissions/
├── src/
├── tests/
├── data/
├── .gitignore
├── README.md
└── requirements.txt
```

## 2. Repository Git

Inizializza un repository Git locale nella cartella `bash-trainer`.

Configura il branch principale con il nome `main`.

Non configurare alcun repository remoto: verrà deciso successivamente.

## 3. File iniziali

Crea:

- `README.md`: descrizione sintetica del progetto, obiettivi e tecnologie previste.
- `requirements.txt`: inizialmente vuoto oppure contenente soltanto un commento che indica che le dipendenze saranno definite successivamente.
- `.gitignore`: escludere almeno:
  - ambienti virtuali Python;
  - file `.pyc` e directory `__pycache__`;
  - configurazioni locali e file `.env`;
  - database SQLite;
  - file temporanei;
  - cache;
  - file generati dagli strumenti di sviluppo.

Non inserire dipendenze applicative in questa fase.

## 4. Documentazione

Predisponi le cartelle per le specifiche funzionali, tecniche e per le decisioni progettuali.

Non inventare né generare documentazione funzionale o tecnica aggiuntiva.

La specifica funzionale V1 sarà fornita separatamente e dovrà essere salvata in:

`docs/functional-specification/functional-spec-v1.md`

## 5. Vincoli

- Non installare pacchetti Python.
- Non installare o modificare Docker, WSL o altre componenti del sistema.
- Non creare container.
- Non sviluppare codice applicativo.
- Non configurare repository remoti.
- Non modificare cartelle esterne alla directory del progetto.
- Non creare file di esempio non richiesti.

## 6. Verifiche finali

Al termine:

1. Mostra l'albero delle directory.
2. Mostra il risultato di `git status`.
3. Verifica che il branch corrente sia `main`.
4. Verifica che il repository sia inizializzato correttamente.
5. Elenca i file creati.

Non effettuare commit automatici: prima voglio verificare il risultato.